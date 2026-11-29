#!/usr/bin/env python3
"""Book-to-audio converter: one chapter (or one section of a long chapter) = one MP3.

Formats: EPUB, FB2, PDF. Languages: English (voice Bella, Kokoro) and Russian (voice eugene, Silero).
The language is detected automatically; you can set --lang en or --lang ru. Everything is local, nothing goes online.

Examples:
  uv run python convert.py book.fb2 --plan        # only show how the book will be split
  uv run python convert.py book.fb2 --preview     # voice 1-2 minutes of the start as a check
  uv run python convert.py book.fb2               # voice the whole book (an interrupted run resumes)
  uv run python convert.py book.pdf --only 3      # only the third file
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # project folder that holds the audiobook package

from audiobook import lang_en, lang_ru  # noqa: E402
from audiobook.pipeline import prepare, print_plan, run  # noqa: E402
from audiobook.readers import SUPPORTED, read_book  # noqa: E402

DEFAULT_VOICES = {"en": lang_en.DEFAULT_VOICE, "ru": lang_ru.DEFAULT_VOICE}


def main() -> int:
    ap = argparse.ArgumentParser(description="Book -> MP3 by chapter (offline)")
    ap.add_argument("book", help=f"path to the book file ({', '.join(SUPPORTED)})")
    ap.add_argument("--lang", choices=["auto", "en", "ru"], default="auto", help="language of the book (default: detected)")
    ap.add_argument("--title", help="book title (default: from the file)")
    ap.add_argument("--author", help="author (default: from the file)")
    ap.add_argument("--voice", help="voice (default: Bella for English, eugene for Russian)")
    ap.add_argument("--speed", type=float, default=1.0, help="speech speed, English only (1.0 = normal)")
    ap.add_argument("--out", default=str(Path.home() / "Audiobooks"), help="where to put the book's folder")
    ap.add_argument("--start-at", choices=["intro", "chapter1"], default="intro",
                    help="PDF: intro = from the introduction (default); chapter1 = from the first numbered chapter")
    ap.add_argument("--max-chars", type=int, default=50000,
                    help="a chapter longer than this (≈1 h of audio) is split into its subsections, e.g. § sections")
    ap.add_argument("--include-front-matter", action="store_true", help="don't cut the front matter at the start of the book")
    ap.add_argument("--include-back-matter", action="store_true", help="also voice acknowledgments, notes, index and the like")
    ap.add_argument("--plan", action="store_true", help="only show how the book will be split into files, without voicing")
    ap.add_argument("--preview", action="store_true", help="voice 1-2 minutes from the start of one chapter (default: the first)")
    ap.add_argument("--only", help="voice only these files, by number, e.g. 1,3 or 2-4")
    ap.add_argument("--force", action="store_true", help="re-voice files that are already done")
    opts = ap.parse_args()

    src = Path(opts.book).expanduser()
    if not src.exists():
        print(f"File not found: {src}")
        return 2
    if src.suffix.lower() not in SUPPORTED:
        print(f"The {src.suffix} format isn't supported. Supported: {', '.join(SUPPORTED)}")
        return 2

    book = read_book(src, opts)
    prepare(book)
    voice = opts.voice or DEFAULT_VOICES[book.lang]
    print_plan(book, voice, opts.speed)
    if opts.plan:
        return 0
    if not book.chapters:
        print("No chapters found to voice.")
        return 2
    print()
    return run(book, opts, voice)


if __name__ == "__main__":
    sys.exit(main())
