# ClipGenius AI MVP — Docker runtime (Render free tier and SnapDeploy
# free tier; same image works on both).
# Build context = this folder. No persistent disk on either free tier, so
# jobs live in the container's ephemeral filesystem (download clips same
# session).
# Single-stage Dockerfile (one FROM): SnapDeploy's Small containers allow
# at most two stages, so this complies. Base image is multi-arch, and the
# builds run on ARM64 — python:3.12-slim and all pinned packages have
# ARM64 wheels. Nothing here is x86-only.

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/app/.hf-cache
# HF_HOME inside /app (not the default ~/.cache): the faster-whisper model
# is baked into /app/.hf-cache at build time. SnapDeploy runs the app as a
# non-root user, who could not read root's ~/.cache — this keeps the model
# readable at runtime on any host.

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
# HF_HOME (set above) puts it in /app/.hf-cache, readable at runtime.
RUN python -c "from faster_whisper import WhisperModel; WhisperModel('tiny', device='cpu', compute_type='int8')"

# SnapDeploy runs the app as a non-root user; Render runs as root. Make
# /app (model cache + jobs dir) readable and writable by any user so job
# uploads, clip output and model-cache reads work on either host.
RUN chmod -R a+rwX /app

# Render and SnapDeploy both set $PORT at runtime (SnapDeploy: 8000 by
# default); the app binds 0.0.0.0 and reads it.
EXPOSE 8765
CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT:-8765}"]
