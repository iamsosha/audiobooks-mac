"""Читатели форматов: каждый превращает файл в общую модель Book."""

from __future__ import annotations

from pathlib import Path

from ..model import Book

SUPPORTED = (".pdf", ".fb2", ".epub")


def read_book(path: Path, opts) -> Book:
    ext = path.suffix.lower()
    if ext == ".pdf":
        from .pdf import read_pdf

        return read_pdf(path, opts)
    if ext == ".fb2":
        from .fb2 import read_fb2

        return read_fb2(path, opts)
    if ext == ".epub":
        from .epub import read_epub

        return read_epub(path, opts)
    raise ValueError(f"Формат {ext} пока не поддерживается. Умею: {', '.join(SUPPORTED)}")
