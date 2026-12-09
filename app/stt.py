"""Speech-to-text engines + the "streaming" logic.

Two engines:
- WhisperTranscriber: real, open-source, self-hosted (faster-whisper). Handles
  Hindi, English and ~100 other languages.
- MockTranscriber: fake engine used for tests and for trying the UI without
  downloading a model.  Pick with the STT_BACKEND env var.

How "real-time" works (simple version):
  The browser sends small chunks of microphone audio over a WebSocket.
  We keep them in a buffer. About every 1.2 seconds we transcribe the buffer
  and send a *partial* result (text that may still change). When the speaker
  pauses for ~0.8 s, we transcribe once more, send a *final* result, and
  start a fresh buffer.
"""
import asyncio
import os
import re
from typing import Awaitable, Callable, List, Optional, Tuple

import numpy as np

SAMPLE_RATE = 16000  # Whisper expects 16 kHz mono audio

# Tunable knobs (env vars let you change them without editing code)
PARTIAL_EVERY_SEC = float(os.getenv("PARTIAL_EVERY_SEC", "1.2"))
SILENCE_SEC = float(os.getenv("SILENCE_SEC", "0.8"))
MAX_SEGMENT_SEC = float(os.getenv("MAX_SEGMENT_SEC", "20"))
SPEECH_RMS_THRESHOLD = float(os.getenv("SPEECH_RMS_THRESHOLD", "0.012"))

# Prompts nudge Whisper toward mixed Hindi + English speech.
HINGLISH_PROMPT = "Namaste, aap kaise hain? Main theek hoon. Hello, how are you? Meeting kal subah hai."
HI_EN_PROMPT = "नमस्ते, आप कैसे हैं? Hello, how are you? मीटिंग कल सुबह है, okay?"


def enhance_text(text: str) -> str:
    """Clean Whisper output without changing the language or meaning."""
    text = re.sub(r"\s+", " ", text or "").strip()
    if not text:
        return ""

    # Collapse repeated tokens emitted during a shaky final transcription.
    words = text.split()
    cleaned = []
    for word in words:
        if len(cleaned) >= 1 and word.casefold() == cleaned[-1].casefold():
            continue
        cleaned.append(word)
    text = " ".join(cleaned).strip()

    if text and text[0].isalpha():
        text = text[0].upper() + text[1:]
    if text[-1] not in ".!?।!?\"'":
        text += "."
    return text


class BaseTranscriber:
    def transcribe(self, audio: np.ndarray, mode: str = "auto") -> Tuple[str, str]:
        """audio: float32 mono 16 kHz in [-1, 1]. Returns (text, language_code)."""
        raise NotImplementedError


class MockTranscriber(BaseTranscriber):
    def transcribe(self, audio, mode="auto"):
        seconds = len(audio) / SAMPLE_RATE
        return enhance_text(f"mock transcript of {seconds:.1f}s audio"), "en"


class WhisperTranscriber(BaseTranscriber):
    def __init__(self):
        # Imported here so tests / mock mode don't need the package installed.
        from faster_whisper import WhisperModel

        size = os.getenv("WHISPER_MODEL", "small")  # tiny, base, small, medium, large-v3
        device = os.getenv("WHISPER_DEVICE", "cpu")
        compute = os.getenv("WHISPER_COMPUTE_TYPE", "int8")
        self.model = WhisperModel(size, device=device, compute_type=compute)

    def transcribe(self, audio, mode="auto"):
        """mode:
        auto     -> Whisper detects the language itself
        en       -> force English
        hi       -> force Hindi (Devanagari output)
        hinglish -> Hindi+English mix written in Roman letters
        hi-en    -> Hindi+English mix, Hindi in Devanagari, English in Latin
        """
        language = None
        prompt = None
        if mode == "en":
            language = "en"
        elif mode == "hi":
            language = "hi"
        elif mode == "hinglish":
            language, prompt = "hi", HINGLISH_PROMPT
        elif mode == "hi-en":
            language, prompt = "hi", HI_EN_PROMPT

        segments, info = self.model.transcribe(
            audio,
            language=language,
            task="transcribe",
            beam_size=5,
            best_of=5,
            temperature=0.0,
            vad_filter=True,  # skips silence, avoids "hallucinated" text
            initial_prompt=prompt,
            condition_on_previous_text=False,
        )
        text = " ".join(s.text.strip() for s in segments).strip()
        return enhance_text(text), info.language


_transcriber: Optional[BaseTranscriber] = None


def get_transcriber() -> BaseTranscriber:
    """Load the engine once and reuse it (loading a model is slow)."""
    global _transcriber
    if _transcriber is None:
        backend = os.getenv("STT_BACKEND", "whisper").lower()
        _transcriber = MockTranscriber() if backend == "mock" else WhisperTranscriber()
    return _transcriber


class LiveSession:
    """Holds the audio buffer + text for ONE websocket connection."""

    def __init__(self, transcriber: BaseTranscriber, mode: str = "auto"):
        self.transcriber = transcriber
        self.mode = mode
        self.buf = np.zeros(0, dtype=np.float32)
        self.finals: List[str] = []
        self.languages: List[str] = []
        self.total_samples = 0
        self._silence = 0  # samples of silence at the end of buf
        self._has_speech = False
        self._last_partial_len = 0
        self.closed = False

    def add_audio(self, pcm16_bytes: bytes) -> None:
        pcm = np.frombuffer(pcm16_bytes, dtype=np.int16).astype(np.float32) / 32768.0
        if pcm.size == 0:
            return
        self.buf = np.concatenate([self.buf, pcm])
        self.total_samples += pcm.size
        rms = float(np.sqrt(np.mean(pcm**2)))
        if rms >= SPEECH_RMS_THRESHOLD:
            self._has_speech = True
            self._silence = 0
        else:
            self._silence += pcm.size

    async def _run_model(self, audio: np.ndarray) -> Tuple[str, str]:
        # Run in a thread so the event loop keeps receiving audio meanwhile.
        return await asyncio.to_thread(self.transcriber.transcribe, audio, self.mode)

    async def _finalize(self, send) -> None:
        audio, self.buf = self.buf, np.zeros(0, dtype=np.float32)
        self._silence, self._has_speech, self._last_partial_len = 0, False, 0
        text, lang = await self._run_model(audio)
        if text:
            self.finals.append(text)
            self.languages.append(lang)
            await send({"type": "final", "text": text, "language": lang})
        await send({"type": "partial", "text": ""})

    async def worker(self, send: Callable[[dict], Awaitable[None]]) -> None:
        """Background loop: decides when to send partial / final results."""
        while not self.closed:
            await asyncio.sleep(0.25)
            if not self._has_speech:
                # Only silence so far: keep the buffer from growing forever.
                if len(self.buf) > SAMPLE_RATE * 2:
                    self.buf = self.buf[-SAMPLE_RATE:]
                continue
            n = len(self.buf)
            if self._silence >= SILENCE_SEC * SAMPLE_RATE or n >= MAX_SEGMENT_SEC * SAMPLE_RATE:
                await self._finalize(send)
            elif n - self._last_partial_len >= PARTIAL_EVERY_SEC * SAMPLE_RATE:
                self._last_partial_len = n
                text, _ = await self._run_model(self.buf.copy())
                if text:
                    await send({"type": "partial", "text": text})

    async def flush(self, send) -> None:
        """Called when the user presses Stop: transcribe whatever is left."""
        if self._has_speech and len(self.buf) > 0:
            await self._finalize(send)

    @property
    def full_text(self) -> str:
        return " ".join(self.finals).strip()

    @property
    def duration(self) -> float:
        return self.total_samples / SAMPLE_RATE

    @property
    def main_language(self) -> Optional[str]:
        if self.mode in ("hinglish", "hi-en"):
            return "hi+en"
        if self.mode in ("hi", "en"):
            return self.mode
        if not self.languages:
            return None
        return max(set(self.languages), key=self.languages.count)
