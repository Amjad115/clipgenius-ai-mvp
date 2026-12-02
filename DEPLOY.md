# Deploy ClipGenius AI MVP to Render (free tier) — exact steps

> **2 Dec 2026 — Render now asks for a card:** the live Render flow
> demanded a credit card at deploy time (temporary $1 authorisation) even
> for the $0 Free plan, so this route is BLOCKED unless a card is added.
> The no-card route is now **SnapDeploy — see [SNAPDEPLOY.md](SNAPDEPLOY.md)**.
> Everything below is kept for reference in case a card is ever added.

$0. No card. No paid services. Do NOT skip the verify step.

## What is already done (2 Dec 2026)

The `mvp/` folder is Render-ready: `requirements.txt` (pinned),
`Dockerfile` (Python 3.12 + ffmpeg + DejaVu fonts + faster-whisper "tiny"
model baked in at build time), `render.yaml` (free web service, Docker,
health check `/`), and `app.py` adapted for hosting (reads `$PORT`, binds
`0.0.0.0`, caps uploads at 10 minutes when it detects Render via the
`RENDER` env var that Render sets automatically).

## Step 1 — Put the folder on GitHub (free account)

On your own computer, in a terminal, from this folder:

```bash
cd ~/workspace/your_files/clipgenius-ai/mvp
git init
git add app.py make_srt.py clip.py requirements.txt Dockerfile render.yaml .dockerignore .gitignore DEPLOY.md README.md run.sh
git commit -m "ClipGenius AI MVP — Render-ready"
git branch -M main
```

Then create the repo on github.com (free account — sign up with your email
if you don't have one; do NOT pay for anything):
- github.com → New repository → name it `clipgenius-ai-mvp` → Public →
  Create repository. Do NOT add a README/license there (the folder has them).
- Back in the terminal (replace `<username>` with your GitHub username):

```bash
git remote add origin https://github.com/<username>/clipgenius-ai-mvp.git
git push -u origin main
```

If git asks you to sign in, use your GitHub username + a personal access
token as the password (GitHub no longer accepts account passwords for push).
`jobs/` (test job files) is excluded by `.gitignore` and never pushed.

## Step 2 — Create a free Render account (no card)

- Go to https://render.com → Sign up (use "GitHub" sign-in — easiest, since
  the repo is on GitHub — or email).
- ⚠️ **Correction 2 Dec 2026:** Render's guides say the free tier needs no
  card, but the live flow demanded one at deploy time (temporary $1
  authorisation) — that is why this route is blocked. If you ever add a
  card, it is your decision only; the plan itself stays $0/month.

## Step 3 — Create the web service

- Render dashboard → **New +** → **Web Service** → connect the
  `clipgenius-ai-mvp` repo.
- Render detects `render.yaml` and fills everything in: Name
  `clipgenius-ai-mvp`, Runtime Docker, Plan **Free**, Dockerfile
  `./Dockerfile`, Health check `/`.
- Check the plan says **Free** before you click **Deploy**. If it ever
  asks for a card, STOP — the free plan does not need one.
- Click **Deploy web service**. The first build takes several minutes:
  it installs Python packages, ffmpeg, and downloads the ~75 MB speech
  model into the image. Wait for "Live" (green).

## Step 4 — Verify it works (do this before sharing the link)

- Open the URL Render gives you (looks like
  `https://clipgenius-ai-mvp.onrender.com`).
- Upload the same test video used for the local test:
  `day1-3-free-ways-earn-online.mp4` (32 seconds, your own Day 1 Short).
  Settings: 2 clips, 15 seconds, auto-pick.
- Expect it to take longer than the local test (the free tier is slow —
  0.1 CPU; a 32-second video should finish in a few minutes). You should
  get 2 clips of 15 seconds each, 720×1280, with subtitles to download.
- If the page takes ~1 minute to load the first time, that is the free
  tier waking up from sleep (see limits below) — wait and reload once.

## Step 5 — Share it

- The URL is public: anyone with the link can upload (single-user MVP,
  no login). Share it only with people you trust until logins are added.

## Known limits on Render free tier (honest, from Render's own free plan)

- **Sleeps after 15 minutes with no traffic.** First visit after sleep
  takes ~1 minute to wake up. This is normal on free.
- **512 MB RAM / 0.1 CPU.** Transcription is slow. The app enforces a
  **10-minute maximum video** on Render (local limit is 60 minutes).
  Keep test videos short — under 2 minutes is best for the first checks.
- **No persistent disk.** Uploads and clips live in the container only.
  Download your clips in the same session — they vanish when the service
  restarts or redeploys.
- **750 instance-hours/month** — enough for one free service running
  all month.
- **5 GB bandwidth/month** — fine for short clips; don't use it to serve
  large files to many people.
- **Builds use the Dockerfile.** If you change the engine later, copy
  the new `clip.py` into this folder (it is a verbatim copy of
  `~/workspace/your_files/video-clipper-system/clip.py`), commit, push —
  Render rebuilds automatically.

## If the deploy fails

- Read the deploy log on Render first — it names the failing step.
- Common causes: a typo in `render.yaml` (re-check the file), the model
  download timing out (re-deploy — it retries), or the health check failing
  because the app didn't start (check the log for a Python error).
- Do NOT upgrade to a paid plan to "fix" a build error. Ask for the exact
  log lines instead.
