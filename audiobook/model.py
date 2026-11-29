"""Общая модель книги: её строят читатели форматов (PDF, FB2, EPUB), дальше она одинакова для всех."""

from __future__ import annotations

from dataclasses import dataclass, field


def skip(where: str, kind: str, value: str = "") -> dict:
    """Что пропущено. where: start/end; kind: pages, section, untitled, book_title, notes_body, outside_toc."""
    return {"where": where, "kind": kind, "value": value}


def note(code: str, **params) -> dict:
    """Предупреждение для плана. Текст на нужном языке собирают терминал и приложение."""
    return {"code": code, **params}


@dataclass
class Para:
    kind: str  # "heading" (подзаголовок) или "text" (абзац)
    text: str


@dataclass
class Chapter:
    title: str  # название для тегов и списка глав в плеере
    file_title: str  # из него делается имя файла
    intro: list[str]  # что диктор произносит в начале файла (названия), по строке с паузой между ними
    paras: list[Para] = field(default_factory=list)
    where: str = ""  # страницы исходной книги, например «6–10» (только для PDF)
    kind: str = "chapter"  # "intro" (введение и т. п.), "numbered", "chapter", "back"
    index: int = 0  # порядковый номер файла

    @property
    def chars(self) -> int:
        return sum(len(p.text) for p in self.paras)


@dataclass
class Book:
    title: str
    author: str
    lang: str  # "en" или "ru"
    chapters: list[Chapter]
    cover: bytes | None = None
    cover_mime: str = "image/jpeg"
    skipped: list[dict] = field(default_factory=list)  # что пропущено: skip(...)
    notes: list[dict] = field(default_factory=list)  # предупреждения о качестве разбивки: note(...)
