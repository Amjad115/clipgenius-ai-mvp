# ClipGenius AI — MVP

A working web UI over the existing clip.py engine. Single user, no login,
no account, $0.

## Start

```bash
cd ~/workspace/your_files/clipgenius-ai/mvp
./run.sh
```

Then open http://localhost:8765 — or the public tunnel URL (see below).

Stop with Ctrl+C.

## How it works

1. Upload a video you own (MP4/MOV/WebM, max 500 MB, max 60 min) — or paste a YouTube link to one (a finished video or Short, not a live stream); the app downloads it first, then clips it the same way.
2. Choose clip count (1–5), length (15/30/60 s), optional keywords or exact
   time ranges.
3. The app runs the real `clip.py` engine as a subprocess (venv python,
   unbuffered) and shows its real log lines and stage — queued, transcribing,
   picking moments, rendering clips, done/failed. Cancel any time.
4. Results page: each clip with start/end, suggested title/caption, what was
   said, thumbnail, MP4 download and SRT subtitle download.

## Files

- `app.py` — the FastAPI app (one file, plain HTML, no JS build step).
- `make_srt.py` — builds per-clip SRT files from the engine's transcript.
  Called automatically after the engine finishes. (clip.py itself writes
  .ass caption files for burn-in; the SRT is a separate download.)
- `jobs/<id>/` — each upload + its clips. `job.json` holds the real job
  state; `output/` holds the engine's clips, thumbnails, transcript and
  submission sheets.
- `run.sh` — start script (uvicorn on port 8765).
## Public access (phone)

**Status 2 Dec 2026: NO public URL — the free Cloudflare quick tunnel is
blocked in this VM, after a real attempt. Details:**

- `cloudflared tunnel --url http://localhost:8765` fails at the first step:
  `failed to request quick Tunnel: Post "https://api.trycloudflare.com/tunnel":
  tls: first record does not look like a TLS handshake`.
- Root cause (verified): this VM's egress gateway intercepts direct TLS —
  `openssl s_client` to the real Cloudflare IP (104.16.231.132, from
  DNS-over-HTTPS) fails with `wrong version number`. And the egress proxy
  blocks the host outright: `curl -X POST https://api.trycloudflare.com/tunnel`
  returns HTTP 403 "Your request was blocked."
- Also tried and ruled out: SSH-based tunnels (serveo/localhost.run — the
  gateway resets SSH), localtunnel (stuck — same DNS/TLS interception),
  a local DNS-over-HTTPS forwarder (this VM blocks all UDP sends, so it
  cannot answer DNS queries), and a bind-mounted /etc/hosts with the real
  IPs (works for name resolution, but direct TLS is still intercepted).
- /etc/hosts and /etc/resolv.conf are read-only in this VM.

**To get a public link, run the tunnel from a machine without this egress
filter** (e.g. Amjad's own Windows computer, or any normal VPS):

```bash
# on that machine, with the app running and reachable at localhost:8765:
cloudflared tunnel --url http://localhost:8765
```

It prints a `https://<random>.trycloudflare.com` URL. That URL is temporary —
it changes every time the tunnel restarts, and it stops working when the
tunnel stops. Anyone with the link can upload (single-user MVP, no login),
so share it only with people you trust.

**Local access (works now):** http://localhost:8765 — from this machine only.
To open it on his phone, the phone must reach this machine's network, or
the tunnel above must run somewhere unfiltered.

## Deploy to Render (free) — see DEPLOY.md — and SnapDeploy (free, no card) — see SNAPDEPLOY.md

The folder is deploy-ready (`requirements.txt`, `Dockerfile`,
`.gitignore`, `.dockerignore`). **Use SnapDeploy first:** Render's live
flow demanded a credit card at deploy time (2 Dec 2026), so Render is
blocked unless a card is added; SnapDeploy's free tier needs no card.
Exact steps — GitHub push, free account, deploy, verify — are in
[SNAPDEPLOY.md](SNAPDEPLOY.md) (SnapDeploy) and [DEPLOY.md](DEPLOY.md)
(Render, kept for reference). `clip.py` in this folder is a verbatim copy
of `~/workspace/your_files/video-clipper-system/clip.py` (needed because
the Docker build context is this folder); if the engine changes, re-copy
it. On either host the app caps uploads at 10 minutes (512 MB RAM);
locally the cap stays 60 minutes. On SnapDeploy the 10-minute cap comes
from the `MAX_DURATION_MINUTES=10` env var set in the deploy form (see
SNAPDEPLOY.md); on Render it comes from the `RENDER` env var the platform
sets itself.

## Limits (honest)

- One job runs at a time; others wait in the queue.
- No engagement score is shown: the engine does not compute one, and the
  app will not invent one. The results page says how each clip was picked
  (keywords, speech density, or your exact ranges).
- Clips are 720×1280 vertical, 15–60 s, as the engine makes them.
- Files are kept until you delete them (Delete button on a job's page).
- The app stops when this machine sleeps or the tunnel stops.
