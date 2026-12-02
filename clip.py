#!/usr/bin/env python3
"""clip.py — free video clipper.

Turns a video (your own, or footage a campaign gave you) into ready-to-post
vertical clips: 720x1280, 15-60 seconds, captions burned in, hook text in the
first 2 seconds, plus a thumbnail and a submission sheet per clip.

Costs $0. Uses only yt-dlp, faster-whisper (local transcription) and ffmpeg.
No paid tools, no accounts, no VPN, no auto-posting, no earnings promises.

Run it with the venv python:
    ~/workspace/.venv-yt-dlp/bin/python clip.py --help

Examples:
    # Two 15-second clips, auto-picked, from your own video:
    ~/workspace/.venv-yt-dlp/bin/python clip.py \
        --file ~/workspace/your_files/amjad-earns-online/day4-first-online-client.mp4 \
        --out clips-day4 --count 2 --length 15

    # From a public URL, picking moments that mention "client" or "first":
    ~/workspace/.venv-yt-dlp/bin/python clip.py \
        --url https://www.youtube.com/watch?v=VIDEO_ID \
        --out clips --keywords "client,first" --count 3 --length 30

    # Exact ranges you choose yourself (start end, seconds):
    ~/workspace/.venv-yt-dlp/bin/python clip.py \
        --file video.mp4 --out clips --range 10 40 --range 65 95

Rules (see README.md): clip only videos you own or footage a campaign
provided. Never download copyrighted content without permission. Posting
stays manual — this tool never posts anywhere.
"""

import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys


def _find_yt_dlp():
    """yt-dlp binary: pip install on PATH (container) or the venv (local)."""
    for cand in (shutil.which("yt-dlp"),
                 os.path.expanduser("~/workspace/.venv-yt-dlp/bin/yt-dlp")):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return "yt-dlp"


YT_DLP = _find_yt_dlp()
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

MIN_CLIP = 15
MAX_CLIP = 60


def run(cmd, check=True):
    """Run a command, return CompletedProcess. Print the command on failure."""
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if check and proc.returncode != 0:
        print(f"FAILED: {' '.join(cmd)}", file=sys.stderr)
        print(proc.stderr[-2000:], file=sys.stderr)
        sys.exit(1)
    return proc


def ffprobe(path):
    proc = run(["ffprobe", "-v", "error", "-show_entries",
                "format=duration", "-show_entries", "stream=width,height,codec_name,codec_type",
                "-of", "json", path])
    data = json.loads(proc.stdout)
    duration = float(data["format"]["duration"])
    video = next(s for s in data["streams"] if s.get("width"))
    has_audio = any(s.get("codec_type") == "audio" for s in data["streams"])
    return duration, int(video["width"]), int(video["height"]), has_audio


def download(url, outdir):
    """Download a public video with yt-dlp. Returns the local file path."""
    os.makedirs(outdir, exist_ok=True)
    tmpl = os.path.join(outdir, "source.%(ext)s")
    run([YT_DLP, "--no-check-certificates", "--no-playlist",
         "--extractor-args", "youtube:player_client=android",
         "-f", "bv*[height<=1080]+ba/b[height<=1080]",
         "-o", tmpl, url])
    for name in sorted(os.listdir(outdir)):
        if name.startswith("source."):
            return os.path.join(outdir, name)
    print("Download finished but no source file was found.", file=sys.stderr)
    sys.exit(1)


def transcribe(video, model, workdir):
    """Transcribe locally with faster-whisper. Returns (words, segments).

    words: list of dicts {start, end, word}. segments: list of dicts
    {start, end, text}. Saves transcript.json in workdir.
    """
    from faster_whisper import WhisperModel
    import numpy as np

    print(f"Transcribing with faster-whisper ({model}) — local, free...")
    # Extract the audio to raw PCM first: faster-whisper's built-in decoder
    # (PyAV) is broken in this venv — av.open() rejects the metadata_errors
    # argument — so feed it samples directly and skip its decoder entirely.
    raw = os.path.join(workdir, "audio.raw")
    run(["ffmpeg", "-y", "-v", "error", "-i", video, "-vn", "-ac", "1",
         "-ar", "16000", "-f", "s16le", "-acodec", "pcm_s16le", raw])
    with open(raw, "rb") as f:
        samples = np.frombuffer(f.read(), dtype=np.int16).astype(np.float32) / 32768.0
    if samples.size == 0:
        return [], []
    whisper = WhisperModel(model, device="cpu", compute_type="int8")
    segments, _info = whisper.transcribe(samples, word_timestamps=True)
    words = []
    segs = []
    for seg in segments:
        segs.append({"start": seg.start, "end": seg.end, "text": seg.text.strip()})
        for w in (seg.words or []):
            words.append({"start": w.start, "end": w.end, "word": w.word})
    with open(os.path.join(workdir, "transcript.json"), "w") as f:
        json.dump({"segments": segs, "words": words}, f, indent=1)
    return words, segs

def words_to_ass(words, start, end):
    """Build ASS text for words inside [start, end), times relative to start.

    PlayResX/Y are set to 720x1280 (the output size) so Fontsize 28 renders
    at a true 28pt. An SRT through the subtitles filter renders enormous
    here: libass assumes a 384x288 canvas for SRT and scales the font up,
    and original_size does not stop it (tested 1 Dec 2026).
    """
    in_range = [w for w in words if w["end"] > start and w["start"] < end]
    header = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 720\nPlayResY: 1280\n"
        "ScaledBorderAndShadow: yes\n\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
        "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,DejaVu Sans,28,&H00FFFFFF,&H000000FF,&H00000000,"
        "&H00000000,0,0,0,0,100,100,0,0,3,2,0,2,10,10,40,1\n\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, "
        "Effect, Text\n"
    )
    if not in_range:
        return header
    # Group words into captions: max ~42 chars, max ~4 seconds each.
    lines = []
    cur = []
    cur_len = 0
    cur_start = None
    for w in in_range:
        text = w["word"].strip()
        if not text:
            continue
        if cur_start is None:
            cur_start = max(0.0, w["start"] - start)
        if cur and (cur_len + len(text) + 1 > 42 or w["start"] - start - cur_start > 4.0):
            lines.append((cur_start, max(0.0, cur[-1]["end"] - start), " ".join(x["word"].strip() for x in cur)))
            cur = []
            cur_len = 0
            cur_start = max(0.0, w["start"] - start)
        cur.append(w)
        cur_len += len(text) + 1
    if cur:
        lines.append((cur_start, max(0.0, cur[-1]["end"] - start), " ".join(x["word"].strip() for x in cur)))

    def fmt(t):
        t = max(0.0, t)
        cs = int(round((t - int(t)) * 100))
        s = int(t)
        return f"{s // 3600}:{(s % 3600) // 60:02d}:{s % 60:02d}.{cs:02d}"

    def esc(text):
        return text.replace("\\", "").replace("{", "").replace("}", "")

    out = [header]
    for s, e, text in lines:
        if e <= s:
            e = s + 0.5
        out.append(f"Dialogue: 0,{fmt(s)},{fmt(e)},Default,,0,0,0,,{esc(text)}\n")
    return "".join(out)


def score_windows(words, duration, length, keywords, count):
    """Pick the best non-overlapping windows of `length` seconds.

    Score = keyword hits (heavily weighted) + speech density. Windows slide
    in 1-second steps. Returns a list of (start, end), best first, non-overlapping.
    """
    kw = [k.strip().lower() for k in keywords.split(",") if k.strip()] if keywords else []
    step = 1.0
    cands = []
    t = 0.0
    while t < duration - 5:
        end = min(t + length, duration)
        if end - t < 12:
            break
        span = [w for w in words if w["end"] > t and w["start"] < end]
        text = " ".join(w["word"] for w in span).lower()
        hits = sum(text.count(k) for k in kw) if kw else 0
        density = len(span) / max(1.0, end - t)  # words per second
        score = hits * 20 + min(len(span), 40) + min(density, 3.0)
        cands.append((score, t, end))
        t += step
    cands.sort(reverse=True)
    picked = []
    for score, s, e in cands:
        if all(e <= p[0] or s >= p[1] for p in picked):
            picked.append((s, e))
            if len(picked) >= count:
                break
    picked.sort()
    return [(s, e) for s, e in picked]


def loudness_windows(video, duration, length, count):
    """Fallback when there is no usable transcript: find loud parts.

    Uses ffmpeg silencedetect to find non-silent intervals, then volumedetect
    to rank them by mean volume. Returns a list of (start, end).
    """
    proc = run(["ffmpeg", "-i", video, "-af",
                "silencedetect=noise=-35dB:d=0.5", "-f", "null", "-"],
               check=False)
    text = proc.stderr
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", text)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", text)]
    intervals = []
    prev = 0.0
    for s, e in zip(starts, ends):
        if s > prev:
            intervals.append((prev, s))
        prev = e
    if prev < duration:
        intervals.append((prev, duration))
    if not intervals:
        intervals = [(0.0, duration)]

    ranked = []
    for s, e in intervals:
        if e - s < 3:
            continue
        mid = (s + e) / 2
        cs = max(0.0, mid - length / 2)
        ce = min(duration, cs + length)
        cs = max(0.0, ce - length)
        proc = run(["ffmpeg", "-ss", str(cs), "-t", str(ce - cs), "-i", video,
                    "-af", "volumedetect", "-f", "null", "-"], check=False)
        m = re.search(r"mean_volume: (-?[\d.]+) dB", proc.stderr)
        db = float(m.group(1)) if m else -60.0
        ranked.append((db, cs, ce))
    ranked.sort(reverse=True)
    picked = []
    for db, s, e in ranked:
        if all(e <= p[0] or s >= p[1] for p in picked):
            picked.append((s, e))
            if len(picked) >= count:
                break
    picked.sort()
    return [(s, e) for s, e in picked]


def safe_hook(text):
    """Make text safe for ffmpeg drawtext: plain words only, short enough
    to fit a 720px frame at fontsize 34 (about 28 characters).
    NOTE: apostrophes are stripped — a single quote inside the drawtext
    text breaks ffmpeg's filtergraph parsing ("No such filter: '0'",
    hit 2 Dec 2026 on a hook containing "It's")."""
    text = (text or "").replace("'", "")
    text = re.sub(r"[^A-Za-z0-9 .,!?&-]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    words = text.split()
    out = []
    for w in words:
        if sum(len(x) + 1 for x in out) + len(w) > 28:
            break
        out.append(w)
    return " ".join(out) or "Watch this"


def drawtext_escape(text):
    return text.replace("\\", "\\\\").replace("'", "\\'").replace(":", "\\:").replace("%", "\\%")


def render_clip(source, start, end, caps_path, hook, out_path, width, height):
    """Cut one vertical clip with burned-in captions and a 2-second hook."""
    filters = []
    if width > height:
        filters.append("crop=ih*9/16:ih,scale=720:1280")
    else:
        filters.append("scale=720:1280")
    if caps_path and os.path.getsize(caps_path) > 0:
        # .ass with PlayRes 720x1280 (see words_to_ass): renders Fontsize 28
        # at a true 28pt. The subtitles filter on SRT renders it enormous.
        filters.append("ass='%s'" % caps_path)
    if hook:
        filters.append(
            "drawtext=fontfile=%s:text='%s':fontsize=34:fontcolor=yellow:"
            "box=1:boxcolor=black@0.6:boxborderw=12:x=(w-text_w)/2:y=h*0.12:"
            "enable='between(t,0,2)'" % (FONT_BOLD, drawtext_escape(hook)))
    vf = ",".join(filters)
    run(["ffmpeg", "-y", "-ss", str(start), "-t", str(end - start), "-i", source,
         "-vf", vf, "-c:v", "libx264", "-crf", "20", "-preset", "fast",
         "-c:a", "aac", "-b:a", "128k", out_path])


def make_thumbnail(source, at, out_path, width, height):
    filters = []
    if width > height:
        filters.append("crop=ih*9/16:ih")
    filters.append("scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920")
    run(["ffmpeg", "-y", "-ss", str(at), "-i", source, "-frames:v", "1",
         "-vf", ",".join(filters), "-q:v", "3", out_path])


def has_videodb_key():
    """True if a VIDEO_DB_API_KEY exists in a .env nearby. Never prints it."""
    for path in (".env", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")):
        if os.path.exists(path):
            with open(path, errors="ignore") as f:
                for line in f:
                    if line.strip().startswith("VIDEO_DB_API_KEY=") and len(line.strip()) > 20:
                        return True
    return False

def main():
    ap = argparse.ArgumentParser(
        description="Free video clipper: video in, vertical clips out. $0, no accounts.")
    ap.add_argument("--file", help="Local video file (your own, or campaign footage).")
    ap.add_argument("--url", help="Public video URL (YouTube etc.) — downloaded with yt-dlp.")
    ap.add_argument("--out", required=True, help="Output folder for clips.")
    ap.add_argument("--count", type=int, default=3, help="How many clips (default 3).")
    ap.add_argument("--length", type=int, default=30,
                    help="Clip length in seconds, 15-60 (default 30).")
    ap.add_argument("--keywords", default="",
                    help="Comma-separated words to hunt for, e.g. 'client,first,free'.")
    ap.add_argument("--range", action="append", nargs=2, type=float, metavar=("START", "END"),
                    help="Exact clip range in seconds. Repeat for more clips.")
    ap.add_argument("--loudness", action="store_true",
                    help="Pick moments by loudness instead of the transcript.")
    ap.add_argument("--model", default="tiny",
                    help="Whisper model: tiny (fast) or small (better). Default tiny.")
    ap.add_argument("--hook", default="",
                    help="Hook text for the first 2 seconds. Default: first words spoken.")
    args = ap.parse_args()

    if bool(args.file) == bool(args.url):
        ap.error("Give exactly one of --file or --url.")
    if not (MIN_CLIP <= args.length <= MAX_CLIP):
        ap.error(f"--length must be {MIN_CLIP}-{MAX_CLIP} seconds.")

    outdir = args.out
    os.makedirs(outdir, exist_ok=True)
    workdir = os.path.join(outdir, "_work")
    os.makedirs(workdir, exist_ok=True)

    if args.url:
        print(f"Downloading (public video only): {args.url}")
        source = download(args.url, workdir)
    else:
        source = args.file
        if not os.path.exists(source):
            print(f"File not found: {source}", file=sys.stderr)
            sys.exit(1)
    print(f"Source: {source}")

    duration, width, height, has_audio = ffprobe(source)
    print(f"Source: {duration:.1f}s, {width}x{height}"
          + ("" if has_audio else ", NO AUDIO TRACK"))
    if not has_audio and not args.range:
        print("No audio track found — moments cannot be picked by speech or "
              "loudness. Use --range START END to cut exact ranges.",
              file=sys.stderr)
        sys.exit(1)

    # ---- pick the moments ----
    ranges = []
    words = None
    if args.range:
        for s, e in args.range:
            s = max(0.0, s)
            e = min(duration, e)
            if e - s > args.length:
                e = s + args.length
            if e - s < 5:
                print(f"Skipping range {s}-{e}: too short.", file=sys.stderr)
                continue
            ranges.append((s, e))
        if not ranges:
            print("No usable ranges given.", file=sys.stderr)
            sys.exit(1)
    else:
        words, segs = transcribe(source, args.model, workdir)
        print(f"Transcript: {len(segs)} segments, {len(words)} words.")
        if args.loudness or not words:
            if not words:
                print("No speech found — falling back to loudness.")
            ranges = loudness_windows(source, duration, args.length, args.count)
        else:
            ranges = score_windows(words, duration, args.length, args.keywords, args.count)
        if not ranges:
            print("No moments found. Try --loudness or a different --length.",
                  file=sys.stderr)
            sys.exit(1)

    # ---- render ----
    rows = []
    for i, (s, e) in enumerate(ranges, 1):
        clip_name = f"clip_{i:02d}.mp4"
        clip_path = os.path.join(outdir, clip_name)
        caps_path = os.path.join(workdir, f"clip_{i:02d}.ass")
        ass = words_to_ass(words, s, e) if words else ""
        with open(caps_path, "w") as f:
            f.write(ass)
        first_words = ""
        if words:
            span = [w["word"].strip() for w in words if w["end"] > s and w["start"] < e]
            first_words = " ".join(span[:8])
        hook = safe_hook(args.hook or first_words)
        print(f"Clip {i}: {s:.1f}s - {e:.1f}s  hook: \"{hook}\"")
        render_clip(source, s, e, caps_path, hook, clip_path, width, height)
        thumb = os.path.join(outdir, f"clip_{i:02d}-thumb.jpg")
        make_thumbnail(source, min(s + 2, e - 1), thumb, width, height)
        title = hook
        caption = first_words if first_words else hook
        rows.append({
            "clip": clip_name, "thumbnail": os.path.basename(thumb),
            "source": os.path.basename(source),
            "start": f"{s:.1f}", "end": f"{e:.1f}",
            "duration": f"{e - s:.1f}",
            "suggested_title": title, "suggested_caption": caption,
            "campaign": "",
        })

    # ---- submission sheet ----
    md_path = os.path.join(outdir, "submission-sheet.md")
    with open(md_path, "w") as f:
        f.write("# Submission sheet\n\n")
        f.write("Fill in the campaign name, post each clip yourself, then submit the\n")
        f.write("post link to the campaign within 30 minutes (Content Rewards rule).\n")
        f.write("No clip here is approved or guaranteed to earn — approval and views decide.\n\n")
        f.write("| Clip | Source | Time | Suggested title | Campaign |\n")
        f.write("|---|---|---|---|---|\n")
        for r in rows:
            f.write(f"| {r['clip']} | {r['source']} | {r['start']}s-{r['end']}s | "
                    f"{r['suggested_title']} | |\n")
        f.write("\n## Per clip\n\n")
        for r in rows:
            f.write(f"### {r['clip']} ({r['start']}s-{r['end']}s, {r['duration']}s)\n\n")
            f.write(f"- Thumbnail: {r['thumbnail']}\n")
            f.write(f"- Suggested caption: {r['suggested_caption']}\n")
            f.write(f"- Campaign: (fill in)\n\n")
    csv_path = os.path.join(outdir, "submission-sheet.csv")
    with open(csv_path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    if has_videodb_key():
        print("\nNote: a VIDEO_DB_API_KEY is present in .env. The VideoDB path "
              "(upload / search / clip on their servers) is described in "
              "~/workspace/your_files/video-db-skills/skills/video-clips/SKILL.md. "
              "This run used the free local path, and the key was not printed.")
    else:
        print("\nNote: no VideoDB key found — the free local path was used. "
              "VideoDB is optional, never required.")

    print(f"\nDone. {len(rows)} clip(s) in {outdir}/")
    print("Clips: " + ", ".join(r["clip"] for r in rows))
    print("Sheet: submission-sheet.md / submission-sheet.csv")
    print("Post each clip yourself, then submit the link to the campaign.")


if __name__ == "__main__":
    main()
