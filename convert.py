#!/usr/bin/env python3
"""Конвертер книги в аудио: одна глава (или параграф длинной главы) = один MP3.

Форматы: PDF, FB2 (EPUB следующим шагом). Языки: английский (голос Bella, Kokoro) и русский (голос eugene, Silero).
Язык определяется сам; можно указать --lang en или --lang ru. Всё локально, в интернет ничего не уходит.

Примеры:
  uv run python convert.py book.fb2 --plan        # только показать, как книга разрежется
  uv run python convert.py book.fb2 --preview     # озвучить 1-2 минуты начала для проверки
  uv run python convert.py book.fb2               # озвучить всю книгу (прерванную — продолжит)
  uv run python convert.py book.pdf --only 3      # только третий файл
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # папка проекта, где лежит пакет audiobook

from audiobook import lang_en, lang_ru  # noqa: E402
from audiobook.pipeline import prepare, print_plan, run  # noqa: E402
from audiobook.readers import SUPPORTED, read_book  # noqa: E402

DEFAULT_VOICES = {"en": lang_en.DEFAULT_VOICE, "ru": lang_ru.DEFAULT_VOICE}


def main() -> int:
    ap = argparse.ArgumentParser(description="Книга -> MP3 по главам (локально)")
    ap.add_argument("book", help=f"путь к файлу книги ({', '.join(SUPPORTED)})")
    ap.add_argument("--lang", choices=["auto", "en", "ru"], default="auto", help="язык книги (по умолчанию определяется сам)")
    ap.add_argument("--title", help="название книги (по умолчанию из файла)")
    ap.add_argument("--author", help="автор (по умолчанию из файла)")
    ap.add_argument("--voice", help="голос (по умолчанию: Bella для английского, eugene для русского)")
    ap.add_argument("--speed", type=float, default=1.0, help="скорость речи, только для английского (1.0 = обычная)")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent / "output"), help="куда класть папку с книгой")
    ap.add_argument("--start-at", choices=["intro", "chapter1"], default="intro",
                    help="PDF: intro — с введения (по умолчанию); chapter1 — с первой пронумерованной главы")
    ap.add_argument("--max-chars", type=int, default=50000,
                    help="глава длиннее этого (≈1 ч звука) делится на свои подразделы, например параграфы §")
    ap.add_argument("--include-front-matter", action="store_true", help="не отрезать служебное в начале книги")
    ap.add_argument("--include-back-matter", action="store_true", help="озвучить благодарности, примечания, указатель и т. п.")
    ap.add_argument("--plan", action="store_true", help="только показать, как книга разрежется на файлы, без озвучки")
    ap.add_argument("--preview", action="store_true", help="озвучить 1-2 минуты начала одной главы (по умолчанию первой)")
    ap.add_argument("--only", help="озвучить только эти файлы по порядку, например 1,3 или 2-4")
    ap.add_argument("--force", action="store_true", help="переозвучить уже готовые файлы")
    opts = ap.parse_args()

    src = Path(opts.book).expanduser()
    if not src.exists():
        print(f"Не нахожу файл: {src}")
        return 2
    if src.suffix.lower() not in SUPPORTED:
        print(f"Формат {src.suffix} пока не поддерживается. Умею: {', '.join(SUPPORTED)}")
        return 2

    book = read_book(src, opts)
    prepare(book)
    voice = opts.voice or DEFAULT_VOICES[book.lang]
    print_plan(book, voice, opts.speed)
    if opts.plan:
        return 0
    if not book.chapters:
        print("Не нашёл глав для озвучки.")
        return 2
    print()
    return run(book, opts, voice)


if __name__ == "__main__":
    sys.exit(main())
