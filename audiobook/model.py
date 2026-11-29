"""Shared book model: the format readers (PDF, FB2, EPUB) build it, and from then on it is the same for all."""

from __future__ import annotations

from dataclasses import dataclass, field


def skip(where: str, kind: str, value: str = "") -> dict:
    """What was skipped. where: start/end; kind: pages, section, untitled, book_title, notes_body, outside_toc."""
    return {"where": where, "kind": kind, "value": value}


def note(code: str, **params) -> dict:
    """A warning for the plan, stored as a code plus values; pipeline.note_text() turns it into a message."""
    return {"code": code, **params}


@dataclass
class Para:
    kind: str  # "heading" (subheading) or "text" (paragraph)
    text: str


@dataclass
class Chapter:
    title: str  # title for tags and the chapter list in the player
    file_title: str  # the file name is made from this
    intro: list[str]  # what the narrator says at the start of the file (titles), one line each with a pause between them
    paras: list[Para] = field(default_factory=list)
    where: str = ""  # pages of the source book, for example "6–10" (PDF only)
    kind: str = "chapter"  # "intro" (introduction and the like), "numbered", "chapter", "back"
    index: int = 0  # file sequence number

    @property
    def chars(self) -> int:
        return sum(len(p.text) for p in self.paras)


@dataclass
class Book:
    title: str
    author: str
    lang: str  # "en" or "ru"
    chapters: list[Chapter]
    cover: bytes | None = None
    cover_mime: str = "image/jpeg"
    skipped: list[dict] = field(default_factory=list)  # what was skipped: skip(...)
    notes: list[dict] = field(default_factory=list)  # warnings about how well the book was split: note(...)
