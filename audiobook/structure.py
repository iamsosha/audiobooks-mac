"""Дерево разделов книги (FB2, EPUB) -> список файлов-глав.

Решает две вещи:
  1. что пропустить (копирайт, оглавление, благодарности, сноски...);
  2. как резать: длинная глава (больше max_chars) делится на свои подразделы (например, параграфы §),
     короткая остаётся одним файлом.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import lang_en, lang_ru
from .model import Chapter, Para, skip
from .textutil import matches_any

SHORT_PREFIX = re.compile(r"^((?:Глава|Часть|Книга|Раздел|Chapter|Part|Book)\s+[\w]+)\.?", re.IGNORECASE)


@dataclass
class Node:
    title: str
    paras: list[Para] = field(default_factory=list)  # текст до первого подраздела
    children: list[Node] = field(default_factory=list)

    @property
    def chars(self) -> int:
        return sum(len(p.text) for p in self.paras) + sum(len(self.title) + c.chars for c in self.children)

    def flatten(self) -> list[Para]:
        out = list(self.paras)
        for c in self.children:
            if c.title:
                out.append(Para("heading", c.title))
            out.extend(c.flatten())
        return out


def _short(title: str) -> str:
    m = SHORT_PREFIX.match(title)
    return (m.group(1) + ".") if m else title


def _units(node: Node, prefix: str, intro_before: list[str], max_chars: int) -> list[Chapter]:
    """Глава -> один или несколько файлов."""
    titled = [c for c in node.children if c.title]
    if node.chars <= max_chars or len(titled) < 2:
        title = f"{prefix} {node.title}".strip() if prefix else node.title
        return [Chapter(title, title, [*intro_before, node.title] if node.title else intro_before, node.flatten())]

    # Режем по подразделам. Текст до первого подраздела (и эпиграф) уходит в начало первого файла,
    # подраздел без названия приклеивается к предыдущему.
    out: list[Chapter] = []
    pending = list(node.paras)
    child_prefix = f"{prefix} {_short(node.title)}".strip()
    first = True
    for c in node.children:
        if not c.title:
            if out:
                out[-1].paras.extend(c.flatten())
            else:
                pending.extend(c.flatten())
            continue
        intro = [*intro_before, node.title] if first else []
        parts = _units(c, child_prefix, intro, max_chars)
        if pending:
            parts[0].paras[:0] = pending
            pending = []
        out.extend(parts)
        first = False
    return out


def build_chapters(top: list[Node], lang_code: str, opts, max_chars: int) -> tuple[list[Chapter], list[dict]]:
    """Возвращает (файлы-главы, описание пропущенного)."""
    skip_names = lang_en.SKIP_NAMES + lang_ru.SKIP_NAMES
    content_seen = False
    back_started = False  # после первого служебного раздела в конце всё остальное тоже служебное
    skipped: list[dict] = []
    chosen: list[Node] = []
    for n in top:
        label = n.title or "—"
        text = " ".join(p.text for p in n.flatten())
        if back_started:
            if opts.include_back_matter:
                chosen.append(n)
            else:
                skipped.append(skip("end", "section", label))
            continue
        if not n.title and not content_seen and ("©" in text or n.chars < 1500):
            if opts.include_front_matter:
                chosen.append(n)
            else:
                skipped.append(skip("start", "untitled", text[:60] + "…"))
            continue
        if matches_any(n.title, skip_names):
            where = "end" if content_seen else "start"
            back_started = content_seen
            if (opts.include_back_matter and content_seen) or (opts.include_front_matter and not content_seen):
                chosen.append(n)
            else:
                skipped.append(skip(where, "section", label))
            continue
        content_seen = True
        chosen.append(n)

    chapters: list[Chapter] = []
    for n in chosen:
        if n.chars == 0:
            continue
        chapters.extend(_units(n, "", [], max_chars))
    for c in chapters:
        if c.title and not c.file_title:
            c.file_title = c.title
    return [c for c in chapters if c.paras], skipped
