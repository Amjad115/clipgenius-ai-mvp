#!/bin/bash
# ClipGenius AI MVP — start the web app.
# Run from this folder:  ./run.sh
# Stop with Ctrl+C. The app listens on http://localhost:${PORT:-8765}
cd "$(dirname "$0")"
exec ~/workspace/.venv-yt-dlp/bin/python -m uvicorn app:app --host 0.0.0.0 --port "${PORT:-8765}"
