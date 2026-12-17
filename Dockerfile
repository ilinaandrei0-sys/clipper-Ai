FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libgomp1 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements-ai.txt .
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements-ai.txt
COPY app.py .
COPY static ./static
ENV CLIPPER_DATA=/data WHISPER_MODEL=small WHISPER_DEVICE=cpu WHISPER_COMPUTE=int8
EXPOSE 8000
CMD ["sh","-c","uvicorn app:app --host 0.0.0.0 --port ${PORT:-8000}"]
