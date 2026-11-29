"""EPUB: chapters come from the table of contents (TOC), text order from the spine (reading order).

Everything before the first TOC entry (cover, title page, dedication) counts as front matter.
Footnote references ([1], ¹) are removed, and footnote blocks inside chapters are not voiced.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

from ..model import Book, Para, note, skip
from ..structure import Node, build_chapters
from ..textutil import detect_lang, norm_name, short_title

BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "dt", "dd", "blockquote", "pre", "div", "section", "aside", "figure", "table"}
HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
NOTE_TEXT = re.compile(r"^\s*[\[{(]?\s*(\d{1,4}|[*†‡]+)\s*[\]})]?\s*$")
NOTE_CLASS = re.compile(r"footnote|endnote|_idfootnote|note-?ref|noteref|fnref|sup", re.IGNORECASE)


@dataclass
class Block:
    kind: str  # "heading" / "text" / "note" (footnote text)
    text: str


@dataclass
class TocEntry:
    title: str
    file: str
    anchor: str
    children: list[TocEntry]


def _clean_refs(soup) -> None:
    """Remove footnote references and the footnote blocks themselves, images and scripts."""
    for el in soup.find_all(["script", "style", "img", "svg", "figure", "table"]):
        el.decompose()
    for el in soup.find_all(True):
        if el.decomposed if hasattr(el, "decomposed") else False:
            continue
        etype = (el.get("epub:type") or el.get("type") or "").lower() if el.attrs else ""
        cls = " ".join(el.get("class") or []) if el.attrs else ""
        if el.name == "aside" or "footnote" in etype or "endnote" in etype or re.search(r"(^|\s)(_idfootnote|footnote|endnote)s?($|\s)", cls, re.IGNORECASE):
            if el.name not in ("a", "sup", "span"):
                el["data-note"] = "1"  # footnote text: not read inside chapters, read in the "Notes" section
                continue
        if el.name in ("a", "sup", "span") and (
            "noteref" in etype or (NOTE_TEXT.match(el.get_text()) and (el.name != "span" or NOTE_CLASS.search(cls)))
        ):
            el.decompose()


def _text(el) -> str:
    for br in el.find_all("br"):
        br.replace_with("\n")
    raw = el.get_text()
    lines = [re.sub(r"\s+", " ", x).strip() for x in raw.split("\n")]
    lines = [x for x in lines if x]
    if len(lines) > 1:  # poems and lines split by <br>: each line gets a short pause
        lines = [x if x.endswith((".", ",", "!", "?", "…", ";", ":", "–", "—")) else x + "," for x in lines]
        text = " ".join(lines).rstrip(",")
    else:
        text = lines[0] if lines else ""
    return re.sub(r"\s+([.,;:!?…»)])", r"\1", text)


def _blocks(soup) -> list[tuple[Block, set[str]]]:
    """The document's paragraphs in order + ids of elements met before/inside each paragraph (for TOC anchors)."""
    out: list[tuple[Block, set[str]]] = []
    body = soup.body or soup
    pending_ids: set[str] = set()

    def visit(el):
        nonlocal pending_ids
        if not getattr(el, "name", None):
            return
        if el.get("id"):
            pending_ids.add(el["id"])
        has_block_child = any(getattr(c, "name", None) in BLOCK_TAGS for c in el.children)
        if el.name in BLOCK_TAGS and not has_block_child:
            for d in el.find_all(id=True):
                pending_ids.add(d["id"])
            text = _text(el)
            if text:
                in_note = el.get("data-note") == "1" or el.find_parent(attrs={"data-note": "1"}) is not None
                kind = "note" if in_note else ("heading" if el.name in HEADING_TAGS else "text")
                out.append((Block(kind, text), pending_ids))
                pending_ids = set()
            return
        for c in el.children:
            visit(c)

    visit(body)
    if pending_ids and out:
        out[-1][1].update(pending_ids)
    return out


def _toc(book) -> list[TocEntry]:
    def conv(items) -> list[TocEntry]:
        res = []
        for it in items:
            if isinstance(it, tuple):
                sec, kids = it
                href = getattr(sec, "href", "") or ""
                title = sec.title or ""
                children = conv(kids)
            else:
                href, title, children = it.href or "", it.title or "", []
            file, _, anchor = unquote(href).partition("#")
            res.append(TocEntry(re.sub(r"\s+", " ", title).strip(), file, anchor, children))
        return res

    return conv(book.toc)


def _cover(book) -> tuple[bytes | None, str]:
    import ebooklib

    candidates = list(book.get_items_of_type(ebooklib.ITEM_COVER))
    meta = book.get_metadata("OPF", "cover")
    if meta:
        cid = meta[0][1].get("content") if isinstance(meta[0][1], dict) else None
        item = book.get_item_with_id(cid) if cid else None
        if item is not None:
            candidates.insert(0, item)
    candidates += [i for i in book.get_items_of_type(ebooklib.ITEM_IMAGE) if "cover" in i.get_name().lower()]
    for item in candidates:
        if item is not None and getattr(item, "media_type", "").startswith("image/"):
            return item.get_content(), item.media_type
    return None, "image/jpeg"


def read_epub(path: Path, opts) -> Book:
    import warnings

    from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
    from ebooklib import epub

    warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
    warnings.filterwarnings("ignore", category=UserWarning, module="ebooklib")
    warnings.filterwarnings("ignore", category=FutureWarning, module="ebooklib")
    book = epub.read_epub(str(path), options={"ignore_ncx": False})

    def meta(name: str) -> str:
        v = book.get_metadata("DC", name)
        return (v[0][0] or "").strip() if v else ""

    title = opts.title or short_title(meta("title") or path.stem)
    authors = [a[0].strip() for a in book.get_metadata("DC", "creator") if a and a[0]]
    author = opts.author or ", ".join(authors) or "Unknown"

    # All of the book's text in reading order: (file name, paragraph, anchor ids)
    stream: list[tuple[str, Block, set[str]]] = []
    file_start: dict[str, int] = {}
    for idref, _linear in book.spine:
        item = book.get_item_with_id(idref)
        if item is None:
            continue
        name = item.get_name()
        soup = BeautifulSoup(item.get_content(), "lxml")
        _clean_refs(soup)
        file_start.setdefault(name, len(stream))
        for blk, ids in _blocks(soup):
            stream.append((name, blk, ids))
    file_start["__end__"] = len(stream)

    def resolve(entry: TocEntry) -> int | None:
        # TOC paths are relative to the TOC; compare by the end of the path
        target = posixpath.normpath(entry.file) if entry.file else ""
        cands = [f for f in file_start if f != "__end__" and (f == target or f.endswith("/" + target) or target.endswith("/" + f) or posixpath.basename(f) == posixpath.basename(target))]
        if not cands:
            return None
        start = file_start[cands[0]]
        if not entry.anchor:
            return start
        for i in range(start, len(stream)):
            if stream[i][0] != cands[0]:
                break
            if entry.anchor in stream[i][2]:
                return i
        return start

    toc = _toc(book)
    flat: list[tuple[int, TocEntry, int]] = []  # (position, entry, level)

    def collect(items, level):
        for e in items:
            pos = resolve(e)
            if pos is not None:
                flat.append((pos, e, level))
            collect(e.children, level + 1)

    collect(toc, 0)
    notes: list[dict] = []
    skipped: list[dict] = []
    top: list[Node] = []

    if len(flat) >= 2:
        flat.sort(key=lambda x: x[0])
        positions = [p for p, _, _ in flat] + [len(stream)]
        nodes_by_id: dict[int, Node] = {}
        for k, (pos, entry, _level) in enumerate(flat):
            node = Node(entry.title)
            blocks = [b for _, b, _ in stream[pos : positions[k + 1]]]
            # the first chapter heading usually repeats the TOC entry: do not read it twice
            if blocks and blocks[0].kind == "heading" and _same(blocks[0].text, entry.title):
                blocks = blocks[1:]
            node.paras = _paras(blocks, entry.title)
            nodes_by_id[id(entry)] = node

        def build(items) -> list[Node]:
            res = []
            for e in items:
                n = nodes_by_id.get(id(e))
                if n is None:
                    res.extend(build(e.children))
                    continue
                n.children = build(e.children)
                res.append(n)
            return res

        top = build(toc)
        if flat[0][0] > 0:
            front = " ".join(b.text for _, b, _ in stream[: flat[0][0]])
            skipped.append(skip("start", "outside_toc", front[:70] + "…"))
    else:
        # no TOC: each book file is its own section, titled by its first heading
        notes.append(note("no_toc"))
        files = [f for f in file_start if f != "__end__"]
        for i, f in enumerate(files):
            end = file_start[files[i + 1]] if i + 1 < len(files) else len(stream)
            blocks = [b for _, b, _ in stream[file_start[f] : end]]
            head = blocks[0].text if blocks and blocks[0].kind == "heading" else ""
            top.append(Node(head, _paras(blocks[1:] if head else blocks, head)))

    # «1. Название» -> «Глава 1. Название» (so the narrator says «Глава первая»)
    word = "Глава" if _lang_of(opts, book, stream) == "ru" else "Chapter"

    def numbered(nodes: list[Node], depth: int = 0) -> None:
        for n in nodes:
            m = re.match(r"^(\d{1,3})\.\s+(\S.*)$", n.title)
            if m and depth == 0:
                n.title = f"{word} {m.group(1)}. {m.group(2)}"
            numbered(n.children, depth + 1)

    numbered(top)

    lang_code = _lang_of(opts, book, stream)
    chapters, sk = build_chapters(top, lang_code, opts, opts.max_chars)
    skipped.extend(sk)
    cover, mime = _cover(book)
    if not chapters:
        notes.append(note("no_chapters"))
    return Book(title, author, lang_code, chapters, cover=cover, cover_mime=mime, skipped=skipped, notes=notes)


def _paras(blocks: list[Block], title: str) -> list[Para]:
    """Footnote texts are kept only in the notes section itself (which is voiced only when selected)."""
    from .. import lang_en, lang_ru
    from ..textutil import matches_any

    keep_notes = matches_any(title, lang_en.SKIP_NAMES + lang_ru.SKIP_NAMES)
    return [Para("text" if b.kind == "note" else b.kind, b.text) for b in blocks if b.kind != "note" or keep_notes]


def _same(a: str, b: str) -> bool:
    na, nb = norm_name(a), norm_name(b)
    return bool(na) and (na == nb or na in nb or nb in na)


def _lang_of(opts, book, stream) -> str:
    if opts.lang in ("en", "ru"):
        return opts.lang
    v = book.get_metadata("DC", "language")
    code = (v[0][0] or "").lower() if v else ""
    if code:
        return "ru" if code.startswith("ru") else "en"
    return detect_lang(" ".join(b.text for _, b, _ in stream[:200]))
