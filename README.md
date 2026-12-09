# Speech to Text (real-time, Hindi + English)

A web app where you speak into your microphone and see the text appear live.
It understands Hindi, English, and a mix of both. Every recording is saved in a
SQL database, and a dashboard lets you view, search, edit, create and delete them.

## What it uses (and why)

| Part | Choice | Why |
|---|---|---|
| Backend | Python + **FastAPI** | Simple, fast, built-in WebSocket support |
| Speech-to-text | **faster-whisper** (open-source Whisper), self-hosted | Free, no API key, supports Hindi/English |
| Database | **PostgreSQL** (SQLite for quick local runs) via SQLAlchemy | Relational, as requested |
| Frontend | Plain HTML + JavaScript | No build step, easy to read |
| Deploy | Docker | Runs on Render, Railway, Fly.io, a VPS, etc. |

## How it works (simple version)

```
Browser mic ──► AudioWorklet (16 kHz PCM) ──► WebSocket /ws/transcribe ──► Whisper
     ▲                                                                       │
     └──────────── partial + final text, sent back as JSON ◄─────────────────┘
                                         │
                              on Stop: saved to the database
```

1. The browser records the mic and sends small audio chunks over a WebSocket.
2. The server keeps them in a buffer. Roughly every 1.2 s it transcribes the buffer
   and sends a **partial** (grey, may still change) result.
3. When you pause for ~0.8 s, it sends a **final** (black, locked) result and
   starts a new buffer.
4. When you click Stop, the full text is saved to the `transcriptions` table.

## Run it locally

You need Python 3.10+.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open <http://localhost:8000>. The first start downloads the Whisper model (~500 MB for
`small`), so wait a minute. Use `WHISPER_MODEL=base` for a smaller, faster, less accurate model.

No model yet? Try the UI with a fake engine: `STT_BACKEND=mock uvicorn app.main:app`.

### With Docker + PostgreSQL

```bash
docker compose up --build
```

Open <http://localhost:8000>.

## Settings (environment variables)

| Name | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./data/app.db` | Any SQLAlchemy URL, e.g. `postgresql://user:pass@host/db` |
| `WHISPER_MODEL` | `small` | `tiny`, `base`, `small`, `medium`, `large-v3` |
| `WHISPER_DEVICE` | `cpu` | `cuda` for an NVIDIA GPU |
| `WHISPER_COMPUTE_TYPE` | `int8` | `float16` on GPU |
| `STT_BACKEND` | `whisper` | `mock` for a fake engine |

## Language modes

- **Hindi + English**: Hindi words in Devanagari, English words in Latin letters.
- **Hinglish**: everything in Roman letters ("kal meeting hai").
- **Auto-detect**, **Hindi only**, **English only**.

## API

Interactive docs at `/docs`.

| Method | URL | What it does |
|---|---|---|
| GET | `/api/transcriptions?q=&skip=&limit=` | List / search |
| POST | `/api/transcriptions` | Create |
| GET | `/api/transcriptions/{id}` | Read one |
| PUT | `/api/transcriptions/{id}` | Update |
| DELETE | `/api/transcriptions/{id}` | Delete |
| WS | `/ws/transcribe` | Live transcription |

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

## Deploy

1. Push this repo to GitHub.
2. Create a **PostgreSQL** database on your host and copy its URL.
3. Create a **Docker web service** from the repo and set `DATABASE_URL` to that URL.
4. The host gives you an `https://` link. HTTPS is required for microphone access.

Whisper `small` needs about 1-2 GB of RAM. On a small free plan, set
`WHISPER_MODEL=base` (build arg `WHISPER_MODEL=base` and the env var).

## Known limits (honest notes)

- Whisper is not a true streaming model. "Real-time" here means re-transcribing a
  short rolling buffer, so partial text can change as you keep talking.
- Whisper picks one main language per chunk, so a very fast mid-sentence switch can
  be imperfect. The Hindi + English mode helps a lot.
- Pause detection is a simple volume check. Loud background noise can confuse it
  (tune `SPEECH_RMS_THRESHOLD`).
- There is no login: anyone with the link sees all transcriptions. Add auth before
  using real data.
- Runs one transcription at a time per CPU; many simultaneous users need a bigger
  machine or GPU.

## Ideas for next steps

User login, export to TXT/CSV, speaker labels, a streaming-native model, and
word-level timestamps.
