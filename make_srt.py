#!/usr/bin/env python3
"""make_srt.py — build per-clip SRT subtitles from clip.py output.

Reads <outdir>/_work/transcript.json (word/segment timestamps from
faster-whisper) and <outdir>/submission-sheet.csv (clip start/end), and
writes <outdir>/clip_XX.srt for each clip.

Entries come from the real transcript segments overlapping each clip.
If a clip has no speech, the SRT holds one 0–2s entry with the hook text —
that text is genuinely burned onto the video for the first 2 seconds, so
the subtitle matches what is on screen. Nothing is invented.

Usage:
    python make_srt.py <clip.py output folder>
"""

import csv
import json
import sys
from pathlib import Path


def fmt(t):
    t = max(0.0, float(t))
    ms = int(round((t - int(t)) * 1000))
    s = int(t)
    return f"{s // 3600:02d}:{(s % 3600) // 60:02d}:{s % 60:02d},{ms:03d}"


def wrap(text, width=42):
    words = text.split()
    lines, cur = [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > width:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    return lines


def main():
    if len(sys.argv) != 2:
        print("usage: make_srt.py <clip.py output folder>", file=sys.stderr)
        return 2
    outdir = Path(sys.argv[1])
    tpath = outdir / "_work" / "transcript.json"
    csv_path = outdir / "submission-sheet.csv"
    if not csv_path.exists():
        print(f"no submission-sheet.csv in {outdir}", file=sys.stderr)
        return 1
    segments = []
    if tpath.exists():
        try:
            segments = json.loads(tpath.read_text()).get("segments", [])
        except (json.JSONDecodeError, OSError):
            segments = []

    made = 0
    with open(csv_path, newline="") as f:
        for row in csv.DictReader(f):
            s, e = float(row["start"]), float(row["end"])
            entries = []
            for seg in segments:
                ss, ee = float(seg["start"]), float(seg["end"])
                if ee <= s or ss >= e:
                    continue
                text = seg["text"].strip()
                if text:
                    entries.append((max(ss, s) - s, min(ee, e) - s, text))
            if not entries:
                entries = [(0.0, 2.0, row.get("suggested_title", "Watch this"))]
            srt_path = outdir / (Path(row["clip"]).stem + ".srt")
            with open(srt_path, "w") as out:
                for i, (a, b, text) in enumerate(entries, 1):
                    out.write(f"{i}\n{fmt(a)} --> {fmt(b)}\n")
                    out.write("\n".join(wrap(text)) + "\n\n")
            made += 1
    print(f"Wrote {made} SRT file(s) in {outdir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
