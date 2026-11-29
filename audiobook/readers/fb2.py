"""FB2: an XML book. Sections with titles give the chapter structure; footnotes are stored separately and are not voiced."""

from __future__ import annotations

import base64
import re
from pathlib import Path

from ..model import Book, note, skip
from ..structure import Node, build_chapters
from ..textutil import detect_lang, short_title

NS = "{http://www.gribuser.ru/xml/fictionbook/2.0}"
XLINK = "{http://www.w3.org/1999/xlink}href"
SKIP_INLINE = {"image"}


def _local(el) -> str:
    from lxml import etree

    return etree.QName(el).localname if isinstance(el.tag, str) else ""


def _is_note_ref(el) -> bool:
    """Footnote reference: <a type="note">[12]</a> or <sup>12</sup>."""
    tag = _local(el)
    text = "".join(el.itertext()).strip()
    if tag == "a" and (el.get("type") == "note" or re.fullmatch(r"[\[{(]?\d+[\]})]?|\*+", text)):
        return True
    return tag == "sup" and bool(re.fullmatch(r"[\[{(]?\d+[\]})]?|\*+", text))


def _inline(el) -> str:
    """Paragraph text with all emphasis, but without footnote references."""
    parts = [el.text or ""]
    for ch in el:
        if not (_is_note_ref(ch) or _local(ch) in SKIP_INLINE):
            parts.append(_inline(ch))
        parts.append(ch.tail or "")
    text = re.sub(r"\s+", " ", "".join(parts)).strip()
    return re.sub(r"\s+([.,;:!?…»)])", r"\1", text)


def _title(el) -> str:
    t = el.find(NS + "title")
    if t is None:
        return ""
    lines = [_inline(p) for p in t if _local(p) == "p"]
    lines = [x for x in lines if x]
    # «Глава 1» + «Название» -> «Глава 1. Название»
    return " ".join(x if x.endswith((".", "!", "?", "…", ":")) or i == len(lines) - 1 else x + "." for i, x in enumerate(lines))


def _blocks(el, out: list) -> None:
    from ..model import Para

    for ch in el:
        tag = _local(ch)
        if tag in ("title", "section", "image", "table", "empty-line", ""):
            continue
        if tag == "p":
            text = _inline(ch)
            if text:
                out.append(Para("text", text))
        elif tag == "subtitle":
            text = _inline(ch)
            if text:
                out.append(Para("heading", text))
        elif tag == "text-author":
            text = _inline(ch)
            if text:
                out.append(Para("text", text))
        elif tag == "poem":
            for st in ch.iter(NS + "stanza"):
                lines = [_inline(v) for v in st if _local(v) == "v"]
                lines = [x if x.endswith((".", ",", "!", "?", "…", ";", ":", "–")) else x + "," for x in lines if x]
                if lines:
                    out.append(Para("text", " ".join(lines).rstrip(",") + "."))
        elif tag in ("epigraph", "cite", "annotation", "stanza"):
            _blocks(ch, out)


def _node(section) -> Node:
    n = Node(_title(section))
    _blocks(section, n.paras)
    n.children = [_node(s) for s in section if _local(s) == "section"]
    return n


def read_fb2(path: Path, opts) -> Book:
    from lxml import etree

    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True, recover=True)
    root = etree.parse(str(path), parser).getroot()
    ti = root.find(f"{NS}description/{NS}title-info")

    title = opts.title or short_title((ti.findtext(NS + "book-title") if ti is not None else "") or path.stem)
    authors = []
    for a in ti.findall(NS + "author") if ti is not None else []:
        name = " ".join(x for x in (a.findtext(NS + "first-name"), a.findtext(NS + "last-name")) if x)
        if name:
            authors.append(name.strip())
    author = opts.author or ", ".join(authors) or "Unknown"

    bodies = [b for b in root.findall(NS + "body") if b.get("name") not in ("notes", "comments", "footnotes")]
    top: list[Node] = []
    for body in bodies:
        top.extend(_node(s) for s in body if _local(s) == "section")

    sample = " ".join(p.text for n in top[:5] for p in n.flatten()[:20])
    lang_code = opts.lang if opts.lang in ("en", "ru") else ((ti.findtext(NS + "lang") if ti is not None else "") or detect_lang(sample))
    lang_code = "ru" if lang_code.startswith("ru") else "en"

    chapters, skipped = build_chapters(top, lang_code, opts, opts.max_chars)
    if any(b.find(NS + "title") is not None or b.find(NS + "epigraph") is not None for b in bodies):
        skipped.insert(0, skip("start", "book_title"))
    if len(root.findall(NS + "body")) > len(bodies):
        skipped.append(skip("end", "notes_body"))

    cover, mime = None, "image/jpeg"
    img = root.find(f"{NS}description/{NS}title-info/{NS}coverpage/{NS}image")
    if img is not None:
        ref = (img.get(XLINK) or "").lstrip("#")
        for b in root.findall(NS + "binary"):
            if b.get("id") == ref:
                try:
                    cover = base64.b64decode(b.text or "")
                    mime = b.get("content-type") or mime
                except ValueError:
                    cover = None
    notes = []
    if not chapters:
        notes.append(note("no_chapters"))
    return Book(title, author, lang_code, chapters, cover=cover, cover_mime=mime, skipped=skipped, notes=notes)
