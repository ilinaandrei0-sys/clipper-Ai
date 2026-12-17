# CLIPPER AI — MVP 2.0

## Pornire simplă cu Docker
Ai nevoie de Docker Desktop pe calculator:
`docker compose up --build`
Apoi deschizi `http://localhost:8000`.

## Ce face
- verifică formatul unui link YouTube și identifică video ID-ul;
- primește fișierul video încărcat de utilizator;
- transcrie local cu faster-whisper (modelul `small`, limba română);
- caută momente cu indicii textuale de umor, surpriză, emoție și replici puternice;
- selectează până la 10 momente separate;
- generează clipuri verticale 1080x1920, cu subtitrări arse în imagine;
- oferă MP4 pentru descărcare.

## Limitări importante
- Linkul YouTube nu este descărcat automat. Un link public nu acordă automat acces la fișierul media; folosește un fișier furnizat de titular sau o sursă autorizată.
- Selecția momentelor este o euristică pe transcript, nu un model care înțelege perfect contextul, umorul sau viralitatea. Trebuie verificată.
- Zoom-urile pe vorbitor, efectele sonore și animațiile avansate nu sunt implementate în această versiune.
- Pentru utilizare publică sunt necesare hosting, securizare, limite de upload, autentificare și stocare persistentă.
- Whisper descarcă modelul la prima rulare; prima analiză poate dura și necesită resurse CPU/RAM.
- Nu introduce parole, cookie-uri sau tokenuri YouTube/FarmOS.

## Fără Docker (Python 3.11+)
Instalează FFmpeg și apoi:
`pip install -r requirements-ai.txt`
`uvicorn app:app --host 0.0.0.0 --port 8000`
Deschide `http://localhost:8000`.
