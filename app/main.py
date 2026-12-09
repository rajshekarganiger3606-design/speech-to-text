import asyncio
import json
import os
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Query, WebSocket
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import or_
from sqlalchemy.orm import Session
from starlette.websockets import WebSocketDisconnect

from . import models, schemas
from .db import Base, SessionLocal, engine, get_db
from .stt import LiveSession, get_transcriber

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC_DIR = os.path.join(BASE_DIR, "static")


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)  # create tables on first start
    # Load the model at startup so the first user doesn't wait for it.
    await asyncio.to_thread(get_transcriber)
    yield


app = FastAPI(title="Speech to Text", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


# ---------- Pages ----------
@app.get("/", include_in_schema=False)
def home():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


@app.get("/dashboard", include_in_schema=False)
def dashboard():
    return FileResponse(os.path.join(STATIC_DIR, "dashboard.html"))


@app.get("/health", include_in_schema=False)
def health():
    return {"status": "ok"}


# ---------- CRUD API ----------
@app.get("/api/transcriptions", response_model=schemas.TranscriptionPage)
def list_transcriptions(
    q: Optional[str] = Query(None, description="search in title and text"),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    query = db.query(models.Transcription)
    if q:
        like = f"%{q}%"
        query = query.filter(or_(models.Transcription.title.ilike(like), models.Transcription.text.ilike(like)))
    total = query.count()
    items = query.order_by(models.Transcription.created_at.desc(), models.Transcription.id.desc()).offset(skip).limit(limit).all()
    return {"total": total, "items": items}


@app.post("/api/transcriptions", response_model=schemas.TranscriptionOut, status_code=201)
def create_transcription(data: schemas.TranscriptionCreate, db: Session = Depends(get_db)):
    row = models.Transcription(**data.model_dump(), source="manual")
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _get_or_404(db: Session, tid: int) -> models.Transcription:
    row = db.get(models.Transcription, tid)
    if row is None:
        raise HTTPException(status_code=404, detail="Transcription not found")
    return row


@app.get("/api/transcriptions/{tid}", response_model=schemas.TranscriptionOut)
def read_transcription(tid: int, db: Session = Depends(get_db)):
    return _get_or_404(db, tid)


@app.put("/api/transcriptions/{tid}", response_model=schemas.TranscriptionOut)
def update_transcription(tid: int, data: schemas.TranscriptionUpdate, db: Session = Depends(get_db)):
    row = _get_or_404(db, tid)
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(row, field, value)
    db.commit()
    db.refresh(row)
    return row


@app.delete("/api/transcriptions/{tid}", status_code=204)
def delete_transcription(tid: int, db: Session = Depends(get_db)):
    row = _get_or_404(db, tid)
    db.delete(row)
    db.commit()


# ---------- Real-time transcription (WebSocket) ----------
@app.websocket("/ws/transcribe")
async def ws_transcribe(ws: WebSocket):
    """Protocol:
    client -> {"type":"start","mode":"auto|en|hi|hinglish|hi-en","title":"..."}
    client -> binary frames: 16 kHz mono int16 PCM audio
    client -> {"type":"stop"}
    server -> {"type":"ready"} | {"type":"partial","text":..} | {"type":"final","text":..}
              | {"type":"saved","id":..,"text":..} | {"type":"error","message":..}
    """
    await ws.accept()
    session: Optional[LiveSession] = None
    worker_task: Optional[asyncio.Task] = None
    title = "Untitled recording"
    send_lock = asyncio.Lock()

    async def send(payload: dict):
        async with send_lock:
            await ws.send_text(json.dumps(payload, ensure_ascii=False))

    try:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break

            if msg.get("bytes") is not None:
                if session is not None:
                    session.add_audio(msg["bytes"])
                continue

            text = msg.get("text")
            if not text:
                continue
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                continue

            if data.get("type") == "start" and session is None:
                mode = data.get("mode", "auto")
                if mode not in ("auto", "en", "hi", "hinglish", "hi-en"):
                    mode = "auto"
                title = (data.get("title") or "").strip()[:200] or title
                session = LiveSession(get_transcriber(), mode)
                worker_task = asyncio.create_task(session.worker(send))
                await send({"type": "ready"})

            elif data.get("type") == "stop":
                break
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        saved_id = None
        if session is not None:
            session.closed = True
            if worker_task:
                try:
                    await worker_task
                except Exception:
                    pass
            try:
                await session.flush(send)
            except Exception:
                pass
            if session.full_text:
                db = SessionLocal()
                try:
                    row = models.Transcription(
                        title=title,
                        text=session.full_text,
                        language=session.main_language,
                        duration_seconds=round(session.duration, 1),
                        source="live",
                    )
                    db.add(row)
                    db.commit()
                    db.refresh(row)
                    saved_id = row.id
                finally:
                    db.close()
                try:
                    await send({"type": "saved", "id": saved_id, "text": session.full_text})
                except Exception:
                    pass
        try:
            await ws.close()
        except Exception:
            pass
