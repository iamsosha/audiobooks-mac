"""Движки озвучки. У каждого одинаковый интерфейс: speak(текст) -> кусочки звука (numpy, 24 кГц, моно)."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from pathlib import Path

# Если какая-то операция не умеет работать на GPU Mac, она тихо уйдёт на процессор.
os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")

SAMPLE_RATE = 24000
PROJECT_DIR = Path(__file__).resolve().parent.parent
KOKORO_CACHE = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub" / "models--hexgrad--Kokoro-82M"

# Офлайн-режим: модель Kokoro уже на диске, поэтому библиотека Hugging Face не ходит в интернет
# проверять обновления. Если модели нет (новый Mac), разрешаем один раз скачать её.
if KOKORO_CACHE.exists():
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"


class KokoroEngine:
    """Английский. Работает на GPU Mac (MPS)."""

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
    """Режем текст на куски не длиннее limit по границам предложений (а длинные предложения — по запятым)."""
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
    """Русский. Работает на процессоре и очень быстро. Сам ставит ударения и букву ё."""

    name = "Silero"
    MODEL = "v5_6_ru"
    MAX_CHARS = 800

    def __init__(self, voice: str, speed: float = 1.0):
        import torch

        cache = PROJECT_DIR / ".silero"  # Silero хранит рядом свой список моделей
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
        self.speed = speed  # у Silero нет настройки скорости: оставляем 1.0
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
