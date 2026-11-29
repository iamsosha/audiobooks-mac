"""Voice engines. Each has the same interface: speak(text) -> chunks of audio (numpy, 24 kHz, mono)."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from pathlib import Path

# If an operation is not supported on the Mac GPU, it quietly falls back to the CPU.
os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")

SAMPLE_RATE = 24000
PROJECT_DIR = Path(__file__).resolve().parent.parent
KOKORO_CACHE = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub" / "models--hexgrad--Kokoro-82M"

# Offline mode: the Kokoro model is already on disk, so the Hugging Face library does not go online
# to check for updates. If the model is missing (a new Mac), allow it to be downloaded once.
if KOKORO_CACHE.exists():
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"


class KokoroEngine:
    """English. Runs on the Mac GPU (MPS)."""

    name = "Kokoro"

    def __init__(self, voice: str, speed: float = 1.0):
        import torch
        from kokoro import KPipeline

        self.device = "mps" if torch.backends.mps.is_available() else "cpu"
        self.pipe = KPipeline(lang_code=voice[0], repo_id="hexgrad/Kokoro-82M", device=self.device)
        self.voice = voice
        self.speed = speed

    def speak(self, text: str) -> Iterator:
        import numpy as np

        for _gs, _ps, audio in self.pipe(text, voice=self.voice, speed=self.speed, split_pattern=r"\n+"):
            if audio is None:
                continue
            yield (audio.detach().cpu().numpy() if hasattr(audio, "detach") else np.asarray(audio)).astype("float32")

    def cleanup(self) -> None:
        import torch

        if torch.backends.mps.is_available():
            torch.mps.empty_cache()


def split_for_tts(text: str, limit: int) -> list[str]:
    """Split text into pieces no longer than limit at sentence boundaries (and long sentences at commas)."""
    sentences = re.split(r"(?<=[.!?…])\s+", text)
    pieces: list[str] = []
    for s in sentences:
        while len(s) > limit:
            cut = max(s.rfind(sep, 0, limit) for sep in (", ", "; ", ": ", " – ", " "))
            cut = cut if cut > limit // 3 else limit
            pieces.append(s[: cut + 1].strip())
            s = s[cut + 1 :].strip()
        if s:
            pieces.append(s)
    chunks: list[str] = []
    for p in pieces:
        if chunks and len(chunks[-1]) + 1 + len(p) <= limit:
            chunks[-1] += " " + p
        else:
            chunks.append(p)
    return chunks


class SileroEngine:
    """Russian. Runs on the CPU and is very fast. Places word stress and the letter «ё» by itself."""

    name = "Silero"
    MODEL = "v5_6_ru"
    MAX_CHARS = 800

    def __init__(self, voice: str, speed: float = 1.0):
        import torch

        cache = PROJECT_DIR / ".silero"  # Silero keeps its list of models next to it
        cache.mkdir(exist_ok=True)
        old_cwd = os.getcwd()
        os.chdir(cache)
        try:
            from silero import silero_tts

            self.model, _example = silero_tts(language="ru", speaker=self.MODEL)
        finally:
            os.chdir(old_cwd)
        self.device = "cpu"
        self.voice = voice
        self.speed = speed  # Silero has no speed setting: keep 1.0
        torch.set_grad_enabled(False)

    def speak(self, text: str) -> Iterator:
        for chunk in split_for_tts(text, self.MAX_CHARS):
            if not re.search(r"[а-яё]", chunk.lower()):
                continue
            audio = self.model.apply_tts(
                text=chunk, speaker=self.voice, sample_rate=SAMPLE_RATE,
                put_accent=True, put_yo=True, put_stress_homo=True, put_yo_homo=True,
            )
            yield audio.numpy().astype("float32")

    def cleanup(self) -> None:
        pass


def make_engine(lang: str, voice: str, speed: float):
    return SileroEngine(voice, speed) if lang == "ru" else KokoroEngine(voice, speed)
