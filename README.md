# Foreli

An AI-powered personal prediction system. This is an in-progress, incremental
build. Implemented so far: an interactive dashboard (Overview, Tasks,
Predictions) backed by a real FastAPI + SQLite backend and a transparent
prediction engine.

## What exists today

- `index.html` — premium dark-purple landing page.
- `login.html` / `register.html` — authentication pages (server-side auth).
  The optional quiz stores city, commute mode and time, work type, sleep and stress.
  Travel estimates use commute details, work type and the available weather forecast.
- `dashboard.html` — interactive dashboard: Overview + Tasks + Predictions,
  plus **tomorrow's weather** and a **travel risk indicator**.
- `backend/engine.py` — rule-based + statistical prediction engine.
- `backend/auth.py` — PBKDF2 password hashing + SQLite-backed sessions +
  optional SMTP email for password reset.
- `backend/weather.py` — OpenWeatherMap forecast (requires
  `FORELI_WEATHER_API_KEY`; gracefully degraded if unset).
- `backend/accident_risk.py` — transparent heuristic travel-risk indicator
  (profile + weather based; not professional advice).
- `backend/` — FastAPI app with SQLite persistence (no in-memory demo data).
- `assets/` — frontend CSS and JS.

**Per-user data:** every task, prediction, and profile is scoped to the
signed-in user. Accounts do not see each other's data.

## How predictions work

| Signal | What it checks |
| --- | --- |
| Daily workload | Remaining booked time split at midnight, plus estimated work due that day without a booking. Thresholds are 8 and 12 hours. |
| Weekly workload | Booked time falling within the next 168 hours plus unscheduled work due in that interval. Thresholds are 40 and 60 hours. |
| Conflicts | Every overlapping pair of work windows, including overnight bookings. Missing starts are inferred from deadline and duration and marked as estimates. |
| Delays | Overdue work, deadlines too close for planned work, and unplanned high-priority tasks left untouched for a week. |
| Missed deadlines | Estimated late rate for the next completed task with a deadline, once at least three valid outcomes exist. |
| Slowdown | Completions in the past seven days compared with the prior week. With four weeks of observed history the reference is the median of the three prior weeks. |

Use **Scheduled start** and **Estimated time** on a task to describe a booking.
Weather uses the city's UTC offset from OpenWeatherMap. The travel card shares
that forecast, identifies profile-only estimates, and withholds a score when
commuting details are missing or the user has no regular commute. This rule
score is a planning aid only. It cannot estimate accident probabilities.

### Measuring performance

**Predictions → Prediction analytics** shows how many alerts of each type
users rated accurate among all ratings, including partial and inaccurate.
Missing ratings remain unscored. These ratings measure agreement and cannot
tell us how many events the rules missed.

**Deadline replay** scores one outcome at a time in completion order, holding
out all outcomes with the same timestamp together. After three observations,
the initial probability uses one prior late and one prior on-time outcome.
Both the full history and the most recent 30 observations use this smoothing.
After 20 scored outcomes the recent window is selected only when its average
Brier score improves by more than one estimated standard error of the paired
score differences. This is a switching heuristic, with no confidence guarantee.
The dashboard compares accuracy at a 50% cutoff and Brier score (mean
squared probability error, lower is better) against the cumulative baseline.
The adaptive estimate can perform worse on individual histories.

Replay uses the current saved deadlines and completions. Edits, deletions or
missing history can change results. These are retrospective measurements.
Real deployment performance requires observed outcomes.

## Live preview

- **Static site (GitHub Pages):** <https://addy123452.github.io/foreli/>
  The landing page and UI are live. The interactive app (register / login /
  dashboard) requires the backend to be deployed separately — see *Deployment*.
  Login pages show a "static preview" notice when hosted without the API.

## Requirements

- Python 3.11+ with `fastapi` and `uvicorn` (see `backend/requirements.txt`).

## Install

```powershell
cd C:\Users\adity\Downloads\foreli
python -m pip install -r backend\requirements.txt
```

## Run the backend

```powershell
cd C:\Users\adity\Downloads\foreli
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Then open one of:

- <http://127.0.0.1:8000/> — landing page
- <http://127.0.0.1:8000/dashboard> — dashboard

Access the app through the backend URL (same origin) so the session cookie
works: <http://127.0.0.1:8000/login.html>.

## API endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/health` | Health check |
| GET | `/api/stats` | Aggregate dashboard counts |
| GET | `/api/tasks` | List tasks (`q`, `status`, `priority` query filters) |
| POST | `/api/tasks` | Create a task |
| GET | `/api/tasks/{id}` | Get one task |
| PATCH | `/api/tasks/{id}` | Update a task (partial) |
| DELETE | `/api/tasks/{id}` | Delete a task |
| POST | `/api/tasks/{id}/toggle` | Toggle done ↔ todo |
| GET | `/api/predictions` | List predictions (`status=active\|resolved\|all`) |
| POST | `/api/predictions/refresh` | Re-generate predictions from current tasks |
| GET | `/api/predictions/analytics` | Per-type ratings and chronological deadline replay |
| GET | `/api/predictions/{id}` | Get one prediction |

## Data

SQLite database file: `backend/foreli.db` (auto-created on first start).
Schema is managed by an explicit migration list in `backend/db.py` using
`PRAGMA user_version`.

Timestamps are stored as naive local ISO 8601 strings (server and browser share
the same machine). A later milestone will migrate to UTC + timezone.

**Per-user scoping:** Task, prediction and profile queries use the signed-in account.
Rows from before the user scoping migrations may have no owner. Those rows
are excluded until an administrator verifies and restores their ownership.
Back up the database before making any such changes.

## Verify

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/health
python -m backend.engine_smoke_test
python -m backend.test_phase6_routing
python -m backend.test_phase7_live
python -m pip install httpx
python -m unittest discover -v
python -m backend.simulate_deadlines
```

The comparison in GitHub Actions runs the same 31 deterministic task scenarios
against commit `33ffb37` and the current engine. Run it locally with
`python -m backend.compare_predictions PATH_TO_ORIGINAL_CHECKOUT`.
The simulation uses 400 seeded histories of 120 completions with stable or
changing late rates. Neither check measures actual user accuracy.
The Chrome smoke test uses a disposable database and requires Playwright and
Chrome. Run `python tests/browser_smoke.py` from the project root.

## Authentication

- Passwords are hashed with PBKDF2-HMAC-SHA256 (per-user salt); sessions are
  random tokens stored in SQLite and sent as an **HttpOnly** cookie.
- `/api/tasks*`, `/api/predictions*`, and `/api/stats` require a valid session
  (401 otherwise). `GET /api/health` and the auth routes are public.
- Register at `/register.html`, sign in at `/login.html`. The dashboard redirects
  to login when unauthenticated and after sign-out.

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/auth/register` | Create account + session |
| POST | `/api/auth/login` | Sign in + session |
| POST | `/api/auth/logout` | End session |
| GET | `/api/auth/me` | Current user (401 if not signed in) |
| POST | `/api/auth/profile` | Save/update quiz/profile data (requires session) |
| GET | `/api/auth/profile` | Get user profile (requires session) |
| GET | `/api/weather/status` | Weather configuration status |
| GET | `/api/weather/forecast?city={city}` | Tomorrow's forecast (requires session) |
| GET | `/api/accident-risk/` | Travel risk indicator (requires session) |

**Password reset:** `POST /api/auth/forgot` generates a single-use, 30-minute
token (stored hashed) and `POST /api/auth/reset` sets a new password and signs
out all existing sessions. When SMTP env vars (`FORELI_SMTP_HOST`, etc.) are
set, the reset link is sent by email. Otherwise the link is written to the
server log and shown locally at `/forgot.html`. Email verification
is not implemented.

## Environment variables

See `.env.example`. Backend (server-side only): `FORELI_CORS_ORIGINS`,
`FORELI_COOKIE_SECURE`, optional `FORELI_DB_PATH`, optional
`FORELI_WEATHER_API_KEY` (OpenWeatherMap). Frontend (public): set the API
origin in `assets/js/config.js` (`window.FORELI_API_BASE`). Never put secrets in
frontend files.

## Deployment (Vercel)

Foreli is a static frontend plus a separate FastAPI/SQLite backend.

- **Frontend → Vercel:** deploy the repo root as a static site. `vercel.json`
  adds rewrites for `/login`, `/register`, `/dashboard`. Before deploying, set
  `window.FORELI_API_BASE` in `assets/js/config.js` to the deployed backend URL.
- **Backend → separate host:** the FastAPI app uses a local SQLite file and a
  long-running server, so **it cannot run as standard Vercel serverless functions
  with persistent data**. Host it where persistent disk exists (Render, Railway,
  Fly.io, or a VPS), set `FORELI_CORS_ORIGINS` to the Vercel URL and
  `FORELI_COOKIE_SECURE=1` (HTTPS), and mount a volume for `backend/foreli.db`.
- **Checklist:**
  1. Set `FORELI_CORS_ORIGINS` and `FORELI_COOKIE_SECURE=1` on the backend host.
  2. Mount persistent storage for the SQLite DB (or migrate to Postgres).
  3. (Optional) Set `FORELI_SMTP_HOST`/`FORELI_SMTP_PORT`/`FORELI_SMTP_USER`/
     `FORELI_SMTP_PASS`/`FORELI_SMTP_FROM` for password-reset email delivery.
     Without these, reset links are logged server-side only.
  4. Set `window.FORELI_API_BASE` in `assets/js/config.js`.
  5. Deploy the frontend to Vercel and the backend to the persistent host.
  6. Verify `/api/health`, register, login, and a protected request.

## One-container deploy (Render / Railway / Fly.io)

The `Dockerfile` builds a single container that runs the FastAPI backend **and**
serves the static frontend from the same origin, so the whole app works at one
URL (no separate frontend host needed).

- **Render:** `render.yaml` is a ready blueprint — create a new Blueprint, point
  it at this repo, and deploy. A **persistent disk** mounted at `/data` is required
  so `backend/foreli.db` survives restarts (on ephemeral free plans, data resets).
- **Railway / Fly.io:** use the `Dockerfile` / `Procfile`, mount a volume at
  `/data`, and set `FORELI_DB_PATH=/data/foreli.db`.
- **Environment:** set `FORELI_COOKIE_SECURE=1` (HTTPS). If you host the frontend
  separately (e.g. GitHub Pages), also set `FORELI_CORS_ORIGINS` to that origin
  and point `assets/js/config.js` at this backend URL. For password-reset email,
  set `FORELI_SMTP_HOST`, `FORELI_SMTP_PORT`, `FORELI_SMTP_USER`,
  `FORELI_SMTP_PASS`, and `FORELI_SMTP_FROM`.
