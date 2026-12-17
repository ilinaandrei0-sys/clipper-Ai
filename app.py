
import os, re, uuid, json, shutil, subprocess, threading
from pathlib import Path
from urllib.parse import urlparse
from fastapi import FastAPI, UploadFile, File, HTTPException, Form
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.staticfiles import StaticFiles

DATA = Path(os.getenv("CLIPPER_DATA", "data")).resolve()
UPLOADS, OUTPUTS, JOBS = DATA/"uploads", DATA/"outputs", DATA/"jobs"
for folder in (UPLOADS, OUTPUTS, JOBS): folder.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="CLIPPER AI", version="2.0.0")
app.mount("/static", StaticFiles(directory="static"), name="static")

def run(cmd, timeout=7200):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout)[-1800:])
    return p.stdout

def ffmpeg():
    path = shutil.which("ffmpeg")
    if not path: raise HTTPException(503, "FFmpeg nu este instalat pe server.")
    return path

@app.get("/", response_class=HTMLResponse)
def index():
    return Path("static/index.html").read_text(encoding="utf-8")

@app.get("/api/health")
def health():
    return {"ok": True, "ffmpeg": bool(shutil.which("ffmpeg")),
            "transcription": "local faster-whisper optional",
            "youtube_ingest": "requires user-provided authorized video file"}

@app.post("/api/upload")
async def upload(video: UploadFile = File(...)):
    if not video.content_type or not video.content_type.startswith("video/"):
        raise HTTPException(400, "Încarcă un fișier video.")
    ext = Path(video.filename or "source.mp4").suffix.lower() or ".mp4"
    if ext not in {".mp4",".mov",".mkv",".webm",".m4v"}:
        raise HTTPException(400, "Format acceptat: MP4, MOV, MKV, WEBM.")
    vid = uuid.uuid4().hex
    target = UPLOADS/f"{vid}{ext}"
    size = 0
    with target.open("wb") as out:
        while chunk := await video.read(1024*1024):
            size += len(chunk)
            if size > 2*1024*1024*1024:
                target.unlink(missing_ok=True)
                raise HTTPException(413, "Fișierul depășește 2 GB.")
            out.write(chunk)
    return {"video_id": vid, "filename": video.filename, "size_bytes": size}

@app.post("/api/youtube-check")
def youtube_check(url: str = Form(...)):
    # Only validate and retain a YouTube reference; never scrape/download protected streams.
    p = urlparse(url.strip())
    host = (p.hostname or "").lower()
    if host not in {"youtube.com","www.youtube.com","m.youtube.com","youtu.be","www.youtube-nocookie.com"}:
        raise HTTPException(400, "Introdu un link YouTube valid.")
    video_id = None
    if host == "youtu.be": video_id = p.path.strip("/").split("/")[0]
    else:
        from urllib.parse import parse_qs
        video_id = parse_qs(p.query).get("v", [None])[0]
        if not video_id and p.path.startswith("/shorts/"): video_id = p.path.split("/")[2]
    if not video_id or not re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video_id):
        raise HTTPException(400, "Nu am putut identifica ID-ul videoclipului.")
    return {"valid": True, "video_id": video_id,
            "message": "Link recunoscut. Pentru editare, încarcă fișierul video pe care ai dreptul să îl procesezi."}

def transcribe_media(source: Path):
    try:
        from faster_whisper import WhisperModel
    except Exception:
        raise RuntimeError("Lipsește faster-whisper. Instalează dependența opțională: pip install faster-whisper")
    model_name = os.getenv("WHISPER_MODEL", "small")
    model = WhisperModel(model_name, device=os.getenv("WHISPER_DEVICE", "cpu"),
                         compute_type=os.getenv("WHISPER_COMPUTE", "int8"))
    segments, info = model.transcribe(str(source), language="ro", vad_filter=True,
                                      word_timestamps=True, beam_size=5)
    result=[]
    for s in segments:
        words=[]
        if s.words:
            for w in s.words:
                words.append({"start":float(w.start),"end":float(w.end),"text":w.word.strip()})
        result.append({"start":float(s.start),"end":float(s.end),"text":s.text.strip(),"words":words})
    return result

def score_segment(text):
    t = text.lower()
    score = 0
    # Heuristic signals only; transcript context is used, not guaranteed virality.
    signals = {
      "emotion": ["incredibil","nu-mi vine","nu pot să cred","m-am enervat","mi-a fost frică","am plâns","șocant","nebunie"],
      "humor": ["ha ha","haha","râde","glumă","amuzant","prostie","banc","m-a bufnit râsul"],
      "surprise": ["niciodată","brusc","dintr-o dată","secret","adevărul","de fapt","surpriză","nimeni nu știe"],
      "strong": ["cel mai","groaznic","genial","uriaș","enorm","regret","greșeala","problemă","bani","milion"]
    }
    for terms in signals.values():
        if any(x in t for x in terms): score += 1.5
    if "?" in text: score += 0.6
    if "!" in text: score += 0.5
    if 45 <= len(text) <= 260: score += 0.8
    if len(text) > 25: score += 0.4
    return score

def pick_highlights(segments, count=5, clip_len=35):
    candidates=[]
    for i,s in enumerate(segments):
        start=max(0, s["start"]-3)
        end=s["end"]+8
        # Expand around adjacent speech until target duration.
        j=i+1
        while j<len(segments) and end-start < clip_len:
            end=segments[j]["end"]+3
            j+=1
        dur=min(clip_len, max(8, end-start))
        candidates.append({"start":start,"duration":dur,"score":score_segment(s["text"]),
                           "hook":s["text"][:150],"reason":"Replică expresivă / întrebare / cuvinte cu impact"})
    candidates.sort(key=lambda x:x["score"], reverse=True)
    chosen=[]
    for c in candidates:
        if all(abs(c["start"]-x["start"]) > 0.65*clip_len for x in chosen):
            chosen.append(c)
        if len(chosen)>=count: break
    return chosen

def make_srt(segments, start, duration, path):
    lines=[]; n=1; end_limit=start+duration
    for s in segments:
        a=max(s["start"],start); b=min(s["end"],end_limit)
        if b<=a: continue
        text=s["text"].replace("-->","")
        def ts(sec):
            ms=int((sec-int(sec))*1000); sec=int(sec)
            h,rem=divmod(sec,3600); m,ss=divmod(rem,60)
            return f"{h:02}:{m:02}:{ss:02},{ms:03}"
        lines += [str(n),f"{ts(a-start)} --> {ts(b-start)}",text,""]
        n+=1
    path.write_text("\n".join(lines),encoding="utf-8")

def render_clip(source, clip, style, segments, clip_id):
    ff=ffmpeg()
    start=float(clip["start"]); duration=float(clip["duration"])
    out=OUTPUTS/f"{clip_id}.mp4"
    vf="scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1"
    if style=="PODCAST PRO": vf += ",eq=contrast=1.05:saturation=1.06"
    elif style=="AGRESIV": vf += ",eq=contrast=1.15:saturation=1.18"
    srt=OUTPUTS/f"{clip_id}.srt"
    make_srt(segments,start,duration,srt)
    # Burn readable captions when transcript exists.
    if srt.exists() and srt.stat().st_size:
        safe=str(srt).replace("\\","/").replace(":","\\:")
        style_arg="FontName=Arial,FontSize=17,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=3,Shadow=1,Alignment=2,MarginV=130"
        vf += f",subtitles='{safe}':force_style='{style_arg}'"
    run([ff,"-y","-ss",str(start),"-i",str(source),"-t",str(duration),"-vf",vf,
         "-c:v","libx264","-preset","veryfast","-crf","21","-c:a","aac","-b:a","160k",
         "-movflags","+faststart",str(out)])
    return out

def process_job(job_id, video_id, style, count):
    jobfile=JOBS/f"{job_id}.json"
    try:
        srcs=list(UPLOADS.glob(f"{video_id}.*"))
        if not srcs: raise RuntimeError("Fișierul sursă nu a fost găsit.")
        segments=transcribe_media(srcs[0])
        if not segments: raise RuntimeError("Nu am detectat vorbire în videoclip.")
        picks=pick_highlights(segments,count=count)
        clips=[]
        for item in picks:
            cid=uuid.uuid4().hex
            render_clip(srcs[0],item,style,segments,cid)
            clips.append({"clip_id":cid,"start":round(item["start"],1),
                          "duration":round(item["duration"],1),"score":round(item["score"],1),
                          "hook":item["hook"],"reason":item["reason"],
                          "download_url":f"/api/download/{cid}"})
        jobfile.write_text(json.dumps({"status":"done","clips":clips},ensure_ascii=False),encoding="utf-8")
    except Exception as e:
        jobfile.write_text(json.dumps({"status":"error","error":str(e)},ensure_ascii=False),encoding="utf-8")

@app.post("/api/analyze/{video_id}")
def analyze(video_id:str, style:str="VIRAL", count:int=5):
    if style not in {"VIRAL","PODCAST PRO","AGRESIV"}: raise HTTPException(400,"Stil invalid.")
    if count<1 or count>10: raise HTTPException(400,"Alege între 1 și 10 clipuri.")
    if not shutil.which("ffmpeg"): raise HTTPException(503,"FFmpeg nu este instalat.")
    if not list(UPLOADS.glob(f"{video_id}.*")): raise HTTPException(404,"Videoclip negăsit.")
    try:
        import faster_whisper  # noqa
    except Exception:
        raise HTTPException(503,"Transcrierea AI nu este instalată. Rulează: pip install -r requirements-ai.txt")
    jid=uuid.uuid4().hex
    (JOBS/f"{jid}.json").write_text(json.dumps({"status":"processing"}),encoding="utf-8")
    threading.Thread(target=process_job,args=(jid,video_id,style,count),daemon=True).start()
    return {"job_id":jid,"status":"processing"}

@app.get("/api/jobs/{job_id}")
def job_status(job_id:str):
    p=JOBS/f"{job_id}.json"
    if not p.exists(): raise HTTPException(404,"Job negăsit.")
    return json.loads(p.read_text(encoding="utf-8"))

@app.get("/api/download/{clip_id}")
def download(clip_id:str):
    p=OUTPUTS/f"{clip_id}.mp4"
    if not p.exists(): raise HTTPException(404,"Clip negăsit.")
    return FileResponse(p,media_type="video/mp4",filename=f"clipper-{clip_id}.mp4")
