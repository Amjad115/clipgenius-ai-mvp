#!/usr/bin/env python3
"""ClipGenius AI MVP — web UI over the existing clip.py engine.

Single-user, no login. Upload a video you own (or have permission to
process), the app runs the real clip.py engine as a subprocess, and you
download real 720x1280 clips with subtitles. Nothing here is simulated:
job states, stages and log lines all come from the actual engine run.

Run with the venv python:
    ~/workspace/.venv-yt-dlp/bin/python -m uvicorn app:app --host 0.0.0.0 --port 8765
or:
    ./run.sh

Storage: uploads and clips live under ./jobs/<job-id>/ and are kept until
you delete them (Delete button on each job).
"""

import csv
import html
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse

BASE = Path(__file__).resolve().parent
JOBS_DIR = BASE / "jobs"
# In the Docker image clip.py is vendored next to app.py; locally it lives
# in the video-clipper-system folder. Prefer the vendored copy.
ENGINE = BASE / "clip.py"
if not ENGINE.exists():
    ENGINE = Path.home() / "workspace" / "your_files" / "video-clipper-system" / "clip.py"
# The python running this app (venv python locally, container python on Render).
PY = Path(sys.executable)
MAKE_SRT = BASE / "make_srt.py"

MAX_UPLOAD_MB = 500
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
MAX_DURATION_S = 3600          # 60 minutes, MVP limit (CPU time)
ON_RENDER = bool(os.environ.get("RENDER"))  # Render sets RENDER=true itself
if ON_RENDER:
    # Free tier: 512 MB RAM / 0.1 CPU. Transcription is the RAM/CPU hog,
    # so hosted runs cap uploads at 10 minutes. Local runs keep 60 min.
    MAX_DURATION_S = 600
# Generic override for any small host: set MAX_DURATION_MINUTES in the
# deploy form's environment variables. SnapDeploy sets no host marker
# like RENDER, so on SnapDeploy this var is REQUIRED — set it to 10
# (512 MB RAM / 0.25 CPU). It wins over the Render default above.
_max_min = os.environ.get("MAX_DURATION_MINUTES")
if _max_min:
    try:
        MAX_DURATION_S = max(60, int(_max_min) * 60)
    except ValueError:
        pass
MIN_DURATION_S = 10
ALLOWED_EXT = {".mp4", ".mov", ".webm"}


def find_yt_dlp():
    """yt-dlp binary: pip install on PATH (container) or the venv (local)."""
    for cand in (shutil.which("yt-dlp"),
                 os.path.expanduser("~/workspace/.venv-yt-dlp/bin/yt-dlp")):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return "yt-dlp"


YT_DLP = find_yt_dlp()

YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com",
                 "youtu.be", "youtube-nocookie.com", "www.youtube-nocookie.com"}


def youtube_video_info(url):
    """Fetch (title, duration_seconds) for a YouTube link. Raises ValueError."""
    proc = subprocess.run(
        [YT_DLP, "--no-check-certificates", "--no-playlist",
         "--extractor-args", "youtube:player_client=android",
         "--dump-single-json", "--no-download", url],
        capture_output=True, text=True, timeout=90)
    if proc.returncode != 0 or not proc.stdout.strip():
        raise ValueError("Could not read that link — it may be private, removed, or not a YouTube video.")
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise ValueError("Could not read that link — YouTube did not return video details.")
    if data.get("is_live"):
        raise ValueError("That link is a live stream, which cannot be clipped this way — paste the finished recording instead.")
    duration = data.get("duration")
    if duration is None:
        raise ValueError("Could not read that video's length — try the finished recording link.")
    return (data.get("title") or "YouTube video"), float(duration)


def download_video(url, dest_dir):
    """Download best ≤720p video to dest_dir/source.<ext>. Returns the path. Raises ValueError."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    tmpl = str(dest_dir / "source.%(ext)s")
    proc = subprocess.run(
        [YT_DLP, "--no-check-certificates", "--no-playlist",
         "--extractor-args", "youtube:player_client=android",
         "-f", "bv*[height<=720][ext=mp4]+ba[ext=m4a]/b[height<=720][ext=mp4]/b[height<=720]",
         "--merge-output-format", "mp4",
         "-o", tmpl, url],
        capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        raise ValueError("Download failed — the video may be unavailable, or YouTube blocked the download. Try uploading the file instead.")
    for name in sorted(os.listdir(dest_dir)):
        if name.startswith("source."):
            return dest_dir / name
    raise ValueError("Download finished but no video file was found.")

JOBS_DIR.mkdir(exist_ok=True)

app = FastAPI(title="ClipGenius AI — MVP")

# In-memory only: running subprocess handles, for cancel. All real job
# state lives on disk in jobs/<id>/job.json.
_processes = {}
_queue = []
_queue_lock = threading.Lock()


# ---------------------------------------------------------------- helpers

def esc(s):
    return html.escape(str(s), quote=True)


def job_dir(job_id):
    return JOBS_DIR / job_id


def job_json_path(job_id):
    return job_dir(job_id) / "job.json"


def load_job(job_id):
    p = job_json_path(job_id)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text())
    except (json.JSONDecodeError, OSError):
        return None


def save_job(job):
    p = job_json_path(job["id"])
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(job, indent=1))
    tmp.replace(p)


def valid_job_id(job_id):
    return bool(re.fullmatch(r"[A-Za-z0-9_-]{8,40}", job_id or ""))


def ffprobe_info(path):
    """Return (duration, width, height, has_audio) or raise ValueError."""
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-show_entries", "stream=width,height,codec_name,codec_type",
         "-of", "json", str(path)],
        capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise ValueError("ffprobe could not read this file — it may not be a valid video.")
    data = json.loads(proc.stdout)
    duration = float(data["format"]["duration"])
    video = next((s for s in data["streams"] if s.get("width")), None)
    if video is None:
        raise ValueError("No video stream found in this file.")
    has_audio = any(s.get("codec_type") == "audio" for s in data["streams"])
    return duration, int(video["width"]), int(video["height"]), has_audio


def parse_ranges(text, duration):
    """Parse '10-40, 65-95' into [(10.0, 40.0), ...]. Raises ValueError."""
    out = []
    for part in (text or "").split(","):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)", part)
        if not m:
            raise ValueError(f"Bad time range: '{part}'. Use START-END in seconds, e.g. 10-40.")
        s, e = float(m.group(1)), float(m.group(2))
        if e <= s:
            raise ValueError(f"Bad time range: '{part}' — end must be after start.")
        if s >= duration:
            raise ValueError(f"Bad time range: '{part}' — start is past the end of the video.")
        e = min(e, duration)
        if e - s < 5:
            raise ValueError(f"Bad time range: '{part}' — clips must be at least 5 seconds.")
        out.append((s, e))
    return out


def stage_from_line(line):
    if line.startswith("Downloading"):
        return "downloading"
    if "Transcribing with faster-whisper" in line:
        return "transcribing"
    if line.startswith("Transcript:"):
        return "picking moments"
    if re.match(r"Clip \d+:", line):
        return "rendering clips"
    if line.startswith("Done."):
        return "finishing"
    return None
# ---------------------------------------------------------------- worker

def run_job(job_id):
    """Run clip.py for one job. Called from the worker thread."""
    job = load_job(job_id)
    if not job:
        return
    jdir = job_dir(job_id)
    outdir = jdir / "output"
    settings = job["settings"]

    if job.get("source_url") and not job.get("source_name"):
        # Link job: download the video first, then clip it like an upload.
        job["status"] = "processing"
        job["stage"] = "downloading"
        job["started_at"] = time.time()
        save_job(job)
        try:
            path = download_video(job["source_url"], jdir)
        except ValueError as exc:
            job["status"] = "failed"
            job["stage"] = "failed"
            job["error"] = str(exc)
            job["finished_at"] = time.time()
            save_job(job)
            return
        except subprocess.TimeoutExpired:
            job["status"] = "failed"
            job["stage"] = "failed"
            job["error"] = "Download timed out — try a shorter video, or upload the file instead."
            job["finished_at"] = time.time()
            save_job(job)
            return
        job["source_name"] = path.name
        job["size_mb"] = round(path.stat().st_size / 1024 / 1024, 1)
        job["log"].append(f"Downloaded {path.name} ({job['size_mb']} MB).")
        try:
            duration, width, height, has_audio = ffprobe_info(path)
        except ValueError as exc:
            job["status"] = "failed"
            job["stage"] = "failed"
            job["error"] = str(exc)
            job["finished_at"] = time.time()
            save_job(job)
            return
        if duration > MAX_DURATION_S:
            job["status"] = "failed"
            job["stage"] = "failed"
            job["error"] = (f"Video is {duration / 60:.0f} minutes — the limit here is "
                            f"{MAX_DURATION_S // 60} minutes.")
            job["finished_at"] = time.time()
            save_job(job)
            return
        if not has_audio:
            job["status"] = "failed"
            job["stage"] = "failed"
            job["error"] = ("This video has no audio track, so moments cannot be picked by speech. "
                            "Upload a file with audio instead.")
            job["finished_at"] = time.time()
            save_job(job)
            return
        job["duration"] = round(duration, 1)
        job["width"] = width
        job["height"] = height
        job["has_audio"] = has_audio
        save_job(job)

    source = jdir / job["source_name"]

    job["status"] = "processing"
    job["stage"] = "starting"
    job["started_at"] = time.time()
    job["log"] = job.get("log", []) + ["Starting the clipper engine..."]
    save_job(job)

    cmd = [str(PY), "-u", str(ENGINE), "--file", str(source),
           "--out", str(outdir), "--count", str(settings["count"]),
           "--length", str(settings["length"])]
    if settings.get("keywords"):
        cmd += ["--keywords", settings["keywords"]]
    for s, e in settings.get("ranges", []):
        cmd += ["--range", str(s), str(e)]
    if settings.get("hook"):
        cmd += ["--hook", settings["hook"]]

    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1, start_new_session=True)
    except OSError as exc:
        job["status"] = "failed"
        job["stage"] = "failed"
        job["error"] = f"Could not start the engine: {exc}"
        job["finished_at"] = time.time()
        save_job(job)
        return
    _processes[job_id] = proc

    clips_rendered = 0
    try:
        for line in proc.stdout:
            line = line.rstrip("\n")
            if not line.strip():
                continue
            job = load_job(job_id) or job
            if job.get("status") == "cancelled":
                break
            job["log"].append(line)
            job["log"] = job["log"][-300:]
            st = stage_from_line(line)
            if st:
                job["stage"] = st
            m = re.match(r"Clip (\d+):", line)
            if m:
                clips_rendered = max(clips_rendered, int(m.group(1)))
            save_job(job)
        proc.wait()
    finally:
        _processes.pop(job_id, None)

    job = load_job(job_id) or job
    if job.get("status") == "cancelled":
        job["stage"] = "cancelled"
        job["finished_at"] = time.time()
        save_job(job)
        return
    if proc.returncode != 0:
        job["status"] = "failed"
        job["stage"] = "failed"
        tail = "\n".join(job["log"][-8:])
        job["error"] = ("The clipper engine stopped with an error "
                        f"(exit code {proc.returncode}). Last output:\n{tail}")
        job["finished_at"] = time.time()
        save_job(job)
        return

    # Engine succeeded: build SRT subtitles, then read the results.
    job["stage"] = "making subtitles"
    save_job(job)
    srt = subprocess.run([str(PY), str(MAKE_SRT), str(outdir)],
                         capture_output=True, text=True, timeout=120)
    if srt.returncode != 0:
        job["status"] = "failed"
        job["stage"] = "failed"
        job["error"] = f"Subtitle step failed: {srt.stderr[-500:]}"
        job["finished_at"] = time.time()
        save_job(job)
        return

    clips = []
    csv_path = outdir / "submission-sheet.csv"
    transcript = {}
    tpath = outdir / "_work" / "transcript.json"
    if tpath.exists():
        try:
            transcript = json.loads(tpath.read_text())
        except (json.JSONDecodeError, OSError):
            transcript = {}
    segments = transcript.get("segments", [])
    if csv_path.exists():
        with open(csv_path, newline="") as f:
            for row in csv.DictReader(f):
                s, e = float(row["start"]), float(row["end"])
                excerpt = " ".join(
                    seg["text"].strip() for seg in segments
                    if float(seg["end"]) > s and float(seg["start"]) < e)
                clips.append({
                    "file": row["clip"],
                    "thumbnail": row.get("thumbnail", ""),
                    "start": row["start"], "end": row["end"],
                    "duration": row["duration"],
                    "title": row.get("suggested_title", ""),
                    "caption": row.get("suggested_caption", ""),
                    "excerpt": excerpt[:400],
                })
    job["clips"] = clips
    job["status"] = "done"
    job["stage"] = "done"
    job["log"].append(f"Done. {len(clips)} clip(s) ready.")
    job["finished_at"] = time.time()
    save_job(job)


def worker():
    while True:
        job_id = None
        with _queue_lock:
            if _queue:
                job_id = _queue.pop(0)
        if job_id is None:
            time.sleep(1)
            continue
        run_job(job_id)


threading.Thread(target=worker, daemon=True).start()

# ---------------------------------------------------------------- HTML

CSS = """
body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;max-width:860px;
margin:0 auto;padding:24px 16px;color:#1a1a2e;background:#f7f7fb}
h1{font-size:28px;margin:0 0 4px}h2{font-size:20px;margin:28px 0 8px}
p{line-height:1.55}.card{background:#fff;border:1px solid #ddd;border-radius:12px;
padding:20px;margin:16px 0}.note{background:#fff8e1;border:1px solid #f0d48a;
border-radius:8px;padding:12px 14px}.err{background:#fdecea;border:1px solid #f5b5b0;
border-radius:8px;padding:12px 14px}.ok{background:#e8f5e9;border:1px solid #a5d6a7;
border-radius:8px;padding:12px 14px}
label{display:block;font-weight:600;margin:14px 0 4px}
input[type=text],input[type=number],select{width:100%;padding:10px;border:1px solid #bbb;
border-radius:8px;font-size:15px;box-sizing:border-box}
input[type=file]{margin:8px 0}
button,.btn{background:#5b4bd6;color:#fff;border:0;border-radius:8px;padding:12px 20px;
font-size:16px;cursor:pointer;text-decoration:none;display:inline-block}
button.danger{background:#b3261e}.btn.ghost{background:#eee;color:#222}
table{width:100%;border-collapse:collapse}td,th{border-bottom:1px solid #eee;
padding:10px 6px;text-align:left;vertical-align:top}
.log{background:#111;color:#d6ffd6;font-family:monospace;font-size:13px;white-space:pre-wrap;
border-radius:8px;padding:14px;max-height:320px;overflow:auto}
.thumb{width:120px;border-radius:8px}.muted{color:#666;font-size:14px}
.pill{display:inline-block;padding:2px 10px;border-radius:20px;font-size:13px;
background:#e3e3f5}.pill.done{background:#c8e6c9}.pill.failed{background:#ffcdd2}
.pill.processing{background:#fff9c4}
"""

HEADER = ("<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
          "<meta name='viewport' content='width=device-width, initial-scale=1'>"
          "<title>ClipGenius AI — MVP</title><style>" + CSS + "</style></head><body>"
          "<h1>🎬 ClipGenius AI <span class='muted'>(MVP)</span></h1>"
          "<p class='muted'>Turn a long video into short vertical clips. Free, local, no account.</p>")


FOOTER = "</body></html>"


def page(body):
    return HEADER + body + FOOTER


def job_row(job):
    status = job.get("status", "?")
    pill = f"<span class='pill {esc(status)}'>{esc(status)}</span>"
    created = time.strftime("%d %b %H:%M", time.localtime(job.get("created_at", 0)))
    clips = len(job.get("clips", []))
    extra = f" — {clips} clip(s)" if clips else ""
    return (f"<tr><td>{esc(job.get('filename', ''))}</td><td>{created}</td>"
            f"<td>{pill}{esc(extra)}</td>"
            f"<td><a href='/jobs/{esc(job['id'])}'>Open</a></td></tr>")


# ---------------------------------------------------------------- routes

@app.get("/health")
def health():
    return {"ok": True, "app": "clipgenius-mvp"}


@app.get("/", response_class=HTMLResponse)
def home(error: str = ""):
    jobs = []
    for d in sorted(JOBS_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if d.is_dir():
            j = load_job(d.name)
            if j:
                jobs.append(j)
    err = f"<div class='err'>{esc(error)}</div>" if error else ""
    rows = "".join(job_row(j) for j in jobs) or \
        "<tr><td colspan='4' class='muted'>No jobs yet — upload your first video below.</td></tr>"
    body = f"""
{err}
<div class='card'>
<h2 style='margin-top:0'>Upload a video</h2>
<div class='note'><b>Only upload videos you own or have permission to process.</b>
Clips are made from your video only — nothing is posted anywhere, and no clip
is guaranteed to earn or go viral.</div>
<form action='/upload' method='post' enctype='multipart/form-data'>
<label>Video file (MP4, MOV or WebM — max {MAX_UPLOAD_MB} MB, max {MAX_DURATION_S // 60} min)</label>
<input type='file' name='video' accept='.mp4,.mov,.webm' required>
<label>How many clips? (1–5)</label>
<input type='number' name='count' value='2' min='1' max='5' required>
<label>Clip length</label>
<select name='length'><option value='15'>15 seconds</option>
<option value='30' selected>30 seconds</option><option value='60'>60 seconds</option></select>
<label>Keywords to hunt for (optional, comma-separated — e.g. client, first, free)</label>
<input type='text' name='keywords' placeholder='leave empty to auto-pick the liveliest moments'>
<label>Exact time ranges (optional — overrides auto-pick; e.g. 10-40, 65-95)</label>
<input type='text' name='ranges' placeholder='START-END in seconds, comma-separated'>
<label>Hook text for the first 2 seconds (optional — default: first words spoken)</label>
<input type='text' name='hook' placeholder='leave empty for automatic hook'>
<br><br><button type='submit'>Upload &amp; make clips</button>
</form>
</div>
<div class='card'>
<h2 style='margin-top:0'>Or paste a YouTube link</h2>
<div class='note'><b>Only paste videos you own or have permission to clip.</b>
The video is downloaded first (same {MAX_DURATION_S // 60}-minute limit), then clipped the same way.</div>
<form action='/from-url' method='post'>
<label>YouTube video link (a finished video or Short — not a live stream)</label>
<input type='text' name='url' placeholder='https://www.youtube.com/watch?v=...' required>
<label>How many clips? (1–5)</label>
<input type='number' name='count' value='2' min='1' max='5' required>
<label>Clip length</label>
<select name='length'><option value='15'>15 seconds</option>
<option value='30' selected>30 seconds</option><option value='60'>60 seconds</option></select>
<label>Keywords to hunt for (optional, comma-separated)</label>
<input type='text' name='keywords' placeholder='leave empty to auto-pick the liveliest moments'>
<br><br><button type='submit'>Download &amp; make clips</button>
</form>
</div>
<div class='card'>
<h2 style='margin-top:0'>Your jobs</h2>
<table><tr><th>Video</th><th>Started</th><th>Status</th><th></th></tr>{rows}</table>
<p class='muted'>Files are kept on this machine until you delete them
(Delete button on a job's page). Single-user MVP — no login. If you open
this through a shared link, anyone with the link can upload.</p>
</div>
"""
    return page(body)

@app.post("/upload")
async def upload(video: UploadFile = File(...), count: int = Form(2),
                 length: int = Form(30), keywords: str = Form(""),
                 ranges: str = Form(""), hook: str = Form("")):
    ext = Path(video.filename or "").suffix.lower()
    if ext not in ALLOWED_EXT:
        return RedirectResponse(url="/?error=" + _q(
            f"That file type ({ext or 'unknown'}) is not supported. Use MP4, MOV or WebM."),
            status_code=303)
    if count < 1 or count > 5:
        return RedirectResponse(url="/?error=" + _q("Number of clips must be 1–5."),
                                status_code=303)
    if length not in (15, 30, 60):
        return RedirectResponse(url="/?error=" + _q("Clip length must be 15, 30 or 60 seconds."),
                                status_code=303)

    job_id = uuid.uuid4().hex[:12]
    jdir = job_dir(job_id)
    jdir.mkdir(parents=True, exist_ok=True)
    source_name = "source" + ext
    dest = jdir / source_name
    size = 0
    try:
        with open(dest, "wb") as out:
            while True:
                chunk = await video.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    dest.unlink(missing_ok=True)
                    return RedirectResponse(url="/?error=" + _q(
                        f"File is over the {MAX_UPLOAD_MB} MB limit."), status_code=303)
                out.write(chunk)
    except OSError as exc:
        return RedirectResponse(url="/?error=" + _q(f"Could not save the upload: {exc}"),
                                status_code=303)

    try:
        duration, width, height, has_audio = ffprobe_info(dest)
    except ValueError as exc:
        dest.unlink(missing_ok=True)
        return RedirectResponse(url="/?error=" + _q(str(exc)), status_code=303)
    if duration < MIN_DURATION_S:
        dest.unlink(missing_ok=True)
        return RedirectResponse(url="/?error=" + _q(
            f"Video is only {duration:.0f} seconds — it must be at least {MIN_DURATION_S} seconds."),
            status_code=303)
    if duration > MAX_DURATION_S:
        dest.unlink(missing_ok=True)
        return RedirectResponse(url="/?error=" + _q(
            f"Video is {duration / 60:.0f} minutes — the MVP limit is {MAX_DURATION_S // 60} minutes."),
            status_code=303)

    try:
        range_list = parse_ranges(ranges, duration)
    except ValueError as exc:
        dest.unlink(missing_ok=True)
        return RedirectResponse(url="/?error=" + _q(str(exc)), status_code=303)
    if range_list and not has_audio:
        pass  # ranges work without audio; clip.py allows it
    if not range_list and not has_audio:
        dest.unlink(missing_ok=True)
        return RedirectResponse(url="/?error=" + _q(
            "This video has no audio track, so moments cannot be picked by speech. "
            "Use exact time ranges instead."), status_code=303)

    job = {
        "id": job_id,
        "filename": video.filename,
        "source_name": source_name,
        "size_mb": round(size / 1024 / 1024, 1),
        "duration": round(duration, 1),
        "width": width, "height": height, "has_audio": has_audio,
        "settings": {"count": count, "length": length,
                     "keywords": keywords.strip(), "ranges": range_list,
                     "hook": hook.strip()},
        "status": "queued", "stage": "waiting in queue",
        "log": [f"Uploaded {video.filename} ({size / 1024 / 1024:.1f} MB, "
                f"{duration:.0f}s, {width}x{height})."],
        "error": "", "clips": [],
        "created_at": time.time(), "started_at": None, "finished_at": None,
    }
    save_job(job)
    with _queue_lock:
        _queue.append(job_id)
    return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)


@app.post("/from-url")
async def from_url(url: str = Form(""), count: int = Form(2),
                   length: int = Form(30), keywords: str = Form("")):
    url = (url or "").strip()
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if parsed.scheme not in ("http", "https") or host not in YOUTUBE_HOSTS:
        return RedirectResponse(url="/?error=" + _q(
            "That does not look like a YouTube video link. Paste a youtube.com or youtu.be link."),
            status_code=303)
    if count < 1 or count > 5:
        return RedirectResponse(url="/?error=" + _q("Number of clips must be 1–5."),
                                status_code=303)
    if length not in (15, 30, 60):
        return RedirectResponse(url="/?error=" + _q("Clip length must be 15, 30 or 60 seconds."),
                                status_code=303)
    try:
        title, duration = youtube_video_info(url)
    except ValueError as exc:
        return RedirectResponse(url="/?error=" + _q(str(exc)), status_code=303)
    except subprocess.TimeoutExpired:
        return RedirectResponse(url="/?error=" + _q(
            "YouTube took too long to answer — try the link again, or upload the file instead."),
            status_code=303)
    if duration < MIN_DURATION_S:
        return RedirectResponse(url="/?error=" + _q(
            f"That video is only {duration:.0f} seconds — it must be at least {MIN_DURATION_S} seconds."),
            status_code=303)
    if duration > MAX_DURATION_S:
        return RedirectResponse(url="/?error=" + _q(
            f"That video is {duration / 60:.0f} minutes — the limit here is {MAX_DURATION_S // 60} minutes."),
            status_code=303)

    job_id = uuid.uuid4().hex[:12]
    jdir = job_dir(job_id)
    jdir.mkdir(parents=True, exist_ok=True)
    job = {
        "id": job_id,
        "filename": title,
        "source_name": "",
        "source_url": url,
        "size_mb": 0,
        "duration": round(duration, 1),
        "width": 0, "height": 0, "has_audio": True,
        "settings": {"count": count, "length": length,
                     "keywords": keywords.strip(), "ranges": [],
                     "hook": ""},
        "status": "queued", "stage": "waiting in queue",
        "log": [f"Link added: {title} ({duration:.0f}s). Downloading the video first..."],
        "error": "", "clips": [],
        "created_at": time.time(), "started_at": None, "finished_at": None,
    }
    save_job(job)
    with _queue_lock:
        _queue.append(job_id)
    return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)


def _q(s):
    from urllib.parse import quote
    return quote(s)

@app.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_page(job_id: str):
    if not valid_job_id(job_id):
        return HTMLResponse(page("<div class='err'>Unknown job.</div>"), status_code=404)
    job = load_job(job_id)
    if not job:
        return HTMLResponse(page("<div class='err'>Unknown job.</div>"), status_code=404)
    if job["status"] == "done":
        return RedirectResponse(url=f"/jobs/{job_id}/results", status_code=303)
    js = """
<script>
const JOB = "__JOBID__";
async function tick() {
  try {
    const r = await fetch("/api/jobs/" + JOB);
    const j = await r.json();
    document.getElementById("stage").textContent = j.stage || j.status;
    document.getElementById("status").textContent = j.status;
    const el = document.getElementById("log");
    el.textContent = (j.log || []).join("\\n");
    el.scrollTop = el.scrollHeight;
    const t0 = j.started_at || j.created_at;
    document.getElementById("elapsed").textContent =
      Math.max(0, Math.round(Date.now() / 1000 - t0)) + "s";
    if (j.status === "done") { window.location.href = "/jobs/" + JOB + "/results"; return; }
    if (j.status === "failed" || j.status === "cancelled") {
      document.getElementById("cancel").style.display = "none";
      if (j.error) {
        const e = document.getElementById("errbox");
        e.style.display = "block"; e.textContent = j.error;
      }
    }
  } catch (e) { /* keep polling */ }
  setTimeout(tick, 2000);
}
tick();
</script>
"""
    js = js.replace("__JOBID__", job_id)
    body = f"""
<div class='card'>
<h2 style='margin-top:0'>Processing: {esc(job['filename'])}</h2>
<p>Status: <b id='status'>{esc(job['status'])}</b> &nbsp;·&nbsp;
Stage: <b id='stage'>{esc(job['stage'])}</b> &nbsp;·&nbsp;
Elapsed: <b id='elapsed'>0s</b></p>
<p class='muted'>This is real progress from the clipper engine — transcription,
moment-picking, then rendering each clip. A 30-second video usually takes
1–3 minutes. Do not close this page; you can come back to it from the home page.</p>
<div class='log' id='log'>{(chr(10).join(esc(x) for x in job.get('log', [])))}</div>
<div class='err' id='errbox' style='display:none;margin-top:12px'></div>
<p style='margin-top:16px'>
<span id='cancel'><form action='/jobs/{esc(job_id)}/cancel' method='post'
style='display:inline'><button type='submit' class='danger'>Cancel job</button></form></span>
<a class='btn ghost' href='/'>← Back to home</a></p>
</div>
{js}
"""
    return page(body)


@app.get("/jobs/{job_id}/results", response_class=HTMLResponse)
def results_page(job_id: str):
    if not valid_job_id(job_id):
        return HTMLResponse(page("<div class='err'>Unknown job.</div>"), status_code=404)
    job = load_job(job_id)
    if not job:
        return HTMLResponse(page("<div class='err'>Unknown job.</div>"), status_code=404)
    if job["status"] != "done":
        return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)
    cards = []
    for i, c in enumerate(job.get("clips", []), 1):
        fname = c["file"]
        base = Path(fname).stem
        thumb = c.get("thumbnail", "")
        thumb_html = (f"<img class='thumb' src='/jobs/{esc(job_id)}/file/{esc(thumb)}' alt='thumbnail'>"
                      if thumb else "<span class='muted'>no thumbnail</span>")
        cards.append(f"""
<div class='card'>
<h3 style='margin-top:0'>Clip {i}: {esc(c['title'])}</h3>
{thumb_html}
<table>
<tr><td><b>Time</b></td><td>{esc(c['start'])}s – {esc(c['end'])}s ({esc(c['duration'])}s)</td></tr>
<tr><td><b>Suggested caption</b></td><td>{esc(c['caption'])}</td></tr>
<tr><td><b>What is said</b></td><td>{esc(c['excerpt'] or '(no speech in this clip)')}</td></tr>
<tr><td><b>Picked because</b></td><td>{esc(picked_reason(job))}</td></tr>
</table>
<p><a class='btn' href='/jobs/{esc(job_id)}/file/{esc(fname)}' download>⬇ Download {esc(fname)}</a>
<a class='btn ghost' href='/jobs/{esc(job_id)}/file/{esc(base)}.srt' download>⬇ Subtitles (.srt)</a></p>
</div>""")
    body = f"""
<div class='ok'><b>Done — {len(job.get('clips', []))} clip(s) ready</b> from
{esc(job['filename'])} ({esc(job['duration'])}s). Clips are vertical 720×1280 with
captions burned in. Post them yourself — this tool never posts anywhere.</div>
{''.join(cards)}
<div class='card'>
<p><a class='btn ghost' href='/jobs/{esc(job_id)}/file/submission-sheet.md'>Submission sheet (.md)</a>
<a class='btn ghost' href='/jobs/{esc(job_id)}/file/submission-sheet.csv'>Submission sheet (.csv)</a></p>
<form action='/jobs/{esc(job_id)}/delete' method='post' style='display:inline'
onsubmit="return confirm('Delete this job and all its files?')">
<button type='submit' class='danger'>Delete this job</button></form>
<a class='btn ghost' href='/'>← Make more clips</a></div>
"""
    return page(body)


def picked_reason(job):
    s = job.get("settings", {})
    if s.get("ranges"):
        return "You chose these exact time ranges."
    if s.get("keywords"):
        return (f"Transcript pick — the engine scored each {s['length']}s window by "
                f"keyword hits for “{s['keywords']}” plus how much speech it holds.")
    return ("Transcript pick — the engine scored each "
            f"{s.get('length', 30)}s window by how much speech it holds "
            "(no keywords given).")


@app.get("/api/jobs/{job_id}")
def api_job(job_id: str):
    if not valid_job_id(job_id):
        raise HTTPException(status_code=404, detail="unknown job")
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="unknown job")
    return JSONResponse({k: job.get(k) for k in (
        "id", "filename", "status", "stage", "log", "error",
        "started_at", "created_at", "clips")})


@app.get("/jobs/{job_id}/file/{name}")
def job_file(job_id: str, name: str):
    if not valid_job_id(job_id) or not re.fullmatch(r"[A-Za-z0-9_.\-]+", name or ""):
        raise HTTPException(status_code=404, detail="not found")
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="unknown job")
    outdir = job_dir(job_id) / "output"
    path = (outdir / name).resolve()
    if not str(path).startswith(str(outdir.resolve())) or not path.is_file():
        raise HTTPException(status_code=404, detail="not found")
    return FileResponse(path, filename=name)


@app.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    if not valid_job_id(job_id):
        raise HTTPException(status_code=404, detail="unknown job")
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="unknown job")
    proc = _processes.get(job_id)
    if proc is not None and proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
    with _queue_lock:
        if job_id in _queue:
            _queue.remove(job_id)
    job["status"] = "cancelled"
    job["stage"] = "cancelled"
    job["log"].append("Cancelled by you.")
    job["finished_at"] = time.time()
    save_job(job)
    return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)


@app.post("/jobs/{job_id}/delete")
def delete_job(job_id: str):
    if not valid_job_id(job_id):
        raise HTTPException(status_code=404, detail="unknown job")
    proc = _processes.get(job_id)
    if proc is not None and proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
    with _queue_lock:
        if job_id in _queue:
            _queue.remove(job_id)
    import shutil
    shutil.rmtree(job_dir(job_id), ignore_errors=True)
    return RedirectResponse(url="/", status_code=303)


if __name__ == "__main__":
    # Lets the app run directly: `python app.py`. Render and SnapDeploy
    # both set $PORT; locally it defaults to 8765. Always binds 0.0.0.0
    # (required in Docker).
    import uvicorn
    port = int(os.environ.get("PORT", "8765"))
    uvicorn.run(app, host="0.0.0.0", port=port)
