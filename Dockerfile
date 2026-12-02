# ClipGenius AI MVP — Render free tier (Docker runtime)
# Build context = this folder. No persistent disk on free Render, so jobs
# live in the container's ephemeral filesystem (download clips same session).

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# ffmpeg + ffprobe (the engine shells out to both) and DejaVu fonts:
# clip.py hard-codes /usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf
# for drawtext captions, and libass renders the .ass subtitles in DejaVu Sans.
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py make_srt.py clip.py ./

# Bake the faster-whisper "tiny" model in at build time so cold starts
# don't re-download it (clip.py default --model is "tiny"; model files
# come from Hugging Face hub Systran/faster-whisper-tiny, ~75 MB).
RUN python -c "from faster_whisper import WhisperModel; WhisperModel('tiny', device='cpu', compute_type='int8')"

# Render sets $PORT at runtime; the app binds 0.0.0.0 and reads it.
EXPOSE 8765
CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT:-8765}"]
