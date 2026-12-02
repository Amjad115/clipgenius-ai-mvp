# Deploy ClipGenius AI MVP to SnapDeploy (free tier) — exact steps

$0. No card. No paid services. Do NOT skip the verify step.

Why SnapDeploy: Render's free tier turned out to demand a credit card at
deploy time (temporary $1 authorisation), even for the $0 plan. SnapDeploy's
own free-tier docs (snapdeploy.dev/docs/free-tier, read 2 Dec 2026) say
plainly: **no credit card, no expiry** — sign up with email or GitHub and
deploy. That is the whole reason for this route.

## What is already done (2 Dec 2026)

The `mvp/` folder is SnapDeploy-ready:

- `Dockerfile` — **single-stage** (one `FROM`). SnapDeploy's FastAPI guide
  says a committed Dockerfile "is used as written, with a two-stage limit
  on Small containers" — one stage is inside that limit, so it complies.
  Base image `python:3.12-slim` is multi-arch; builds run on ARM64 and all
  pinned packages have ARM64 wheels. ffmpeg + DejaVu fonts installed;
  faster-whisper "tiny" model baked in at build time.
- **Model cache moved into the app folder:** `HF_HOME=/app/.hf-cache`.
  SnapDeploy runs the app as a non-root user, who could not read the model
  from root's `~/.cache`. The model now lives in `/app/.hf-cache` and
  `/app` is made readable/writable for any user (`chmod -R a+rwX /app`),
  so job uploads and clip output work too. Harmless on Render as well.
- `app.py` — reads `$PORT` (SnapDeploy sets it, 8000 by default), binds
  `0.0.0.0`, has a `/health` route (SnapDeploy's health check tries
  `/health` first, then `/`). Upload cap: **10 minutes on SnapDeploy** —
  see the env var below, it is a REQUIRED step, not optional.
- `requirements.txt` lists `fastapi`, so SnapDeploy also recognises the
  project as FastAPI — but the committed Dockerfile takes precedence and
  is used as written, so the app file being `app.py` (not `main.py`) is
  fine. No WebSocket server library is in the dependencies, so the free
  tier's "WebSockets need Always-On" rule does not bite.

## Step 0 — Push the updated files to GitHub (browser task does this)

The repo https://github.com/Amjad115/clipgenius-ai-mvp already exists
(11 files). These files changed locally for SnapDeploy and must be pushed
**before** deploying (every push to the linked branch rebuilds, and
rebuilds count against the deploy limit — so push once, then deploy once):

- `app.py` (changed — `MAX_DURATION_MINUTES` env override)
- `Dockerfile` (changed — `HF_HOME`, `chmod`, comments)
- `SNAPDEPLOY.md` (new — this file)
- `DEPLOY.md` (changed — short note pointing here)
- `README.md` (changed — deploy section mentions SnapDeploy)

Nothing else changed. `render.yaml` is Render-only and is ignored by
SnapDeploy. `jobs/` is excluded by `.gitignore` and is never pushed.

## Step 1 — Create a free SnapDeploy account (no card)

- Go to https://snapdeploy.dev → Sign up with **GitHub** (his account is
  Amjad115 — easiest, since the repo is on GitHub) or email.
- The free tier asks for NO credit card. Do not enter card details
  anywhere. Do NOT buy a $1 Sprint Pack or Always-On — this deploy stays
  $0.

## Step 2 — Create the container

- Dashboard → Deploy from GitHub → pick repository `Amjad115/clipgenius-ai-mvp`,
  branch `main`.
- Name the container `clipgenius-ai-mvp`. (The URL will be
  `https://clipgenius-ai-mvp.containers.snapdeploy.app`. If that name is
  already taken on the platform, add a suffix, e.g. `clipgenius-ai`.)
- Size: **Small** — 512 MB RAM, 0.25 vCPU. That is the only free size;
  Medium/Large need Always-On. Confirm it says Small/free, $0.
- Dockerfile: the committed `Dockerfile` is used as written. **No start
  command needs setting** — the Dockerfile's CMD already runs
  `uvicorn app:app --host 0.0.0.0 --port $PORT`. Leave the port at the
  default (8000); the app binds whatever `$PORT` the platform sets.
- **Environment variable (REQUIRED — do not skip):** add
  `MAX_DURATION_MINUTES` = `10`. SnapDeploy sets no host marker like
  Render's `RENDER`, so without this the app would allow 60-minute
  uploads, which a 512 MB container cannot safely transcribe. The home
  page will show "max 10 min" once this is set.
- Health check: if the deploy form asks for a health check path, enter
  `/health` (the app answers `{"ok": true}`). The platform also tries `/`
  on its own.

## Step 3 — Deploy

- Click **Deploy**. The first build takes a few minutes (typically 1–5;
  up to 60 allowed): it installs Python packages, ffmpeg, and downloads
  the ~75 MB speech model into the image. Wait for the container to show
  as running/healthy.
- **Deploy budget: 10 deploys a day, and 5 per rolling 12 hours — failed
  attempts count.** Read the build log before retrying a failed deploy;
  do not redeploy carelessly or the limit will block the next attempt for
  hours.

## Step 4 — Verify it works (do this before sharing the link)

- Open the URL SnapDeploy gives you (looks like
  `https://clipgenius-ai-mvp.containers.snapdeploy.app`).
- Upload the same test video used for the local test:
  `day1-3-free-ways-earn-online.mp4` (32 seconds, your own Day 1 Short).
  Settings: 2 clips, 15 seconds, auto-pick.
- Expect it to take longer than the local test (the free tier is 0.25
  CPU; a 32-second video should finish in a few minutes). You should get
  2 clips of 15 seconds each, 720×1280, with subtitles to download.
- If the page first answers with a **503 wake page**, that is the free
  tier waking up from sleep — open it in a browser and wait about 60
  seconds; the page reloads by itself. Scripts and monitors do NOT wake
  it; only a browser visit does.

## Step 5 — Share it

- The URL is public: anyone with the link can upload (single-user MVP,
  no login). Share it only with people you trust until logins are added.

## Known limits on SnapDeploy free tier (honest, from SnapDeploy's own docs)

- **100 container-hours a month, per account, shared across containers.**
  Sleeping time does NOT count. A container awake ~3 hours a day fits;
  awake all day does not (that would be ~240 hours). If the hours run
  out, containers cannot start until the monthly refresh.
- **Sleeps after about 15 minutes with no traffic.** First browser visit
  after sleep takes ~60 seconds to wake (503 wake page, then reload).
- **512 MB RAM / 0.25 vCPU.** Transcription is slow. The app enforces a
  **10-minute maximum video** via the `MAX_DURATION_MINUTES=10` env var.
  Keep test videos short — under 2 minutes is best for the first checks.
- **No persistent disk.** The filesystem resets on wake, restart and
  redeploy. Uploads and clips live in the container only. Download your
  clips in the same session — they vanish when the container sleeps.
- **10 deploys/day (5 per rolling 12 hours); failed attempts count.**
- **No custom domain, no WebSockets on free** (both need Always-On,
  from $12/month — do not buy). The app uses neither.
- **Traffic:** 100 requests a minute per IP; above that the address gets
  HTTP 429 for 10 minutes.
- **Up to 4 containers per account.** This deploy uses one.
- **After ~14 days without a visit, deploy or change,** the idle hosting
  slot is released (nothing you own is removed); the next wake rebuilds
  it and takes a little longer, under 2 minutes.
- **If you do not sign in for 15 days,** deploy-on-push is paused and
  you get an email — reconnect GitHub to turn it back on.
- **Every push to the linked branch rebuilds and redeploys** — and counts
  against the deploy limit. Push deliberately, not on every small edit.

## If the deploy fails

- Read the build log on SnapDeploy first — it names the failing step.
- Common causes: the model download timing out (re-deploy — it retries,
  but remember the deploy limit), the health check failing because the
  app didn't start (check the log for a Python error), or the
  `MAX_DURATION_MINUTES` env var missing (the app still runs, but the
  home page will say "max 60 min" instead of "max 10 min" — fix it in
  the dashboard's environment variables and redeploy).
- Do NOT upgrade to a paid plan or buy a Sprint Pack to "fix" a build
  error. Ask for the exact log lines instead.
