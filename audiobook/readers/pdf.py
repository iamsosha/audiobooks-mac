"""PDF: chapters by headings (font size), without running headers, page numbers and footnotes."""

from __future__ import annotations

import collections
import re
from pathlib import Path

from .. import lang_en, lang_ru
from ..model import Book, Chapter, Para, note, skip
from ..textutil import ROMAN, detect_lang, matches_any, norm_name, roman_to_int, short_title

_WORDS: set[str] | None = None


def _dictionary() -> set[str]:
    """macOS system dictionary: needed to tell a drop cap ("A DEMOCRAT'S") from a word ("ALMOST")."""
    global _WORDS
    if _WORDS is None:
        path = Path("/usr/share/dict/words")
        try:
            _WORDS = {w.strip().lower() for w in path.read_text(errors="ignore").splitlines()} if path.exists() else set()
        except OSError:
            _WORDS = set()
    return _WORDS


def join_dropcap(cap: str, rest: str) -> str:
    """A drop cap (the big first letter of a paragraph) comes as a separate piece: decide whether to join it to the word."""
    m = re.match(r"[A-Za-z]+", rest)
    first = m.group(0) if m else ""
    words = _dictionary()
    if cap.upper() in ("A", "I") and len(first) >= 3 and words:
        # "A" + "DEMOCRAT'S" -> "A DEMOCRAT'S", but "A" + "LMOST" -> "ALMOST"
        if first.lower() in words and (cap + first).lower() not in words:
            return cap + " " + rest
    return cap + rest


def _is_superscript(span: dict, body: float) -> bool:
    """Small digits above the line: footnote numbers. They are not voiced."""
    return bool(span["text"].strip()) and (span["size"] < body * 0.85 or (span["flags"] & 1 and span["size"] <= body * 1.1))


def _block_text(block: dict, body: float, stats: collections.Counter) -> tuple[str, bool]:
    """Text of a block (paragraph) and whether it is a subheading."""
    line_spans = []
    sizes = []
    for ln in block.get("lines", []):
        spans = [s for s in ln["spans"] if not _is_superscript(s, body)]
        line_spans.append(spans)
        sizes += [s["size"] for s in spans if s["text"].strip()]
    if not sizes:
        return "", False
    is_heading = min(sizes) >= body * 1.25

    out = ""
    first_line = True
    for spans in line_spans:
        if first_line and not is_heading and len(spans) > 1:
            cap = spans[0]
            if len(cap["text"].strip()) == 1 and cap["text"].strip().isalpha() and cap["flags"] & 16:
                rest = "".join(s["text"] for s in spans[1:]).strip()
                out = join_dropcap(cap["text"].strip(), rest)
                stats["dropcaps"] += 1
                first_line = False
                continue
        text = "".join(s["text"] for s in spans).strip()
        if not text:
            continue
        first_line = False
        if out.endswith("-") and len(out) > 1 and out[-2].isalpha() and text[:1].islower():
            out = out[:-1] + text  # hyphenated word: "govern-" + "ment"
            stats["hyphen_joins"] += 1
        else:
            out = f"{out} {text}" if out else text
    return re.sub(r"\s+", " ", out).strip(), is_heading


def _body_font_size(doc) -> float:
    cnt: collections.Counter = collections.Counter()
    for i in range(0, doc.page_count, max(1, doc.page_count // 40)):  # a sample of pages: faster and good enough
        for b in doc[i].get_text("dict")["blocks"]:
            for ln in b.get("lines", []):
                for s in ln["spans"]:
                    cnt[round(s["size"], 1)] += len(s["text"].strip())
    return cnt.most_common(1)[0][0] if cnt else 10.0


def _page_blocks(doc, body: float, stats: collections.Counter) -> list[list[tuple[str, bool]]]:
    """For each page: a list of (text, is subheading) without running headers and page numbers."""
    pages: list[list[dict]] = []
    for pno in range(doc.page_count):
        page = doc[pno]
        h = page.rect.height
        items = []
        for b in page.get_text("dict", sort=True)["blocks"]:
            if b["type"] != 0:
                continue
            text, is_heading = _block_text(b, body, stats)
            if not text:
                continue
            in_margin = b["bbox"][3] < 0.07 * h or b["bbox"][1] > 0.93 * h
            items.append({"text": text, "heading": is_heading, "margin": in_margin})
        pages.append(items)

    # running headers/footers: text in the top/bottom margin repeated on many pages (digits are ignored)
    freq: collections.Counter = collections.Counter()
    for items in pages:
        for key in {re.sub(r"\d+", "#", it["text"].lower()) for it in items if it["margin"] and not it["heading"]}:
            freq[key] += 1
    threshold = max(5, int(0.25 * len(pages)))
    result = []
    for items in pages:
        kept = []
        for it in items:
            key = re.sub(r"\d+", "#", it["text"].lower())
            if not it["heading"] and it["margin"] and (freq[key] >= threshold or re.fullmatch(r"[\divxlc\s.-]{1,8}", it["text"].lower())):
                stats["headers_removed"] += 1
                continue
            kept.append((it["text"], it["heading"]))
        result.append(kept)
    return result


def _cover(doc) -> bytes | None:
    """If the first page has no text but has an image, it is the cover."""
    import pymupdf as fitz

    page = doc[0]
    if len(page.get_text().strip()) < 20 and page.get_images():
        zoom = 600 / page.rect.width
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        return pix.tobytes("jpeg")
    return None


def read_pdf(path: Path, opts) -> Book:
    import pymupdf as fitz

    doc = fitz.open(path)
    stats: collections.Counter = collections.Counter()
    sample = " ".join(doc[i].get_text()[:2000] for i in range(0, doc.page_count, max(1, doc.page_count // 10)))
    lang_code = opts.lang if opts.lang in ("en", "ru") else detect_lang(sample)
    lang = lang_ru if lang_code == "ru" else lang_en
    content_names = lang_en.CONTENT_NAMES + lang_ru.CONTENT_NAMES
    skip_names = lang_en.SKIP_NAMES + lang_ru.SKIP_NAMES

    body = _body_font_size(doc)
    pages = _page_blocks(doc, body, stats)
    notes: list[dict] = []

    meta_title = (doc.metadata or {}).get("title") or path.stem.replace("_", " ")
    title = opts.title or short_title(meta_title)
    author = opts.author or (doc.metadata or {}).get("author") or "Unknown"

    chapters: list[Chapter] = []
    cur: Chapter | None = None
    first_start_page: int | None = None
    back_start_page: int | None = None

    def start_chapter(ch: Chapter, pno: int) -> None:
        nonlocal cur
        if cur is not None:
            cur.where = f"{cur.where}–{pno}"
        ch.where = str(pno + 1)
        cur = ch
        chapters.append(ch)

    for pno, items in enumerate(pages):
        if not items:
            continue
        first_text, first_is_heading = items[0]

        # start of a back-matter section at the end of the book
        if cur is not None and matches_any(first_text, skip_names) and (first_is_heading or len(items) <= 3):
            if not opts.include_back_matter:
                back_start_page = pno + 1
                break
            start_chapter(Chapter(first_text.strip(), first_text.strip(), [first_text.strip()], kind="back"), pno)
            items = items[1:]

        # chapter start: «7» + «Foreign Aid», or «Introduction» / «Введение» and the like
        start: Chapter | None = None
        consumed = 0
        if first_is_heading:
            ft = first_text.strip()
            num_match = re.fullmatch(r"(?:(?:Chapter|Глава)\s+)?(\d{1,2}|[IVXLC]{1,6})\.?", ft, flags=re.IGNORECASE)
            if num_match and len(items) > 1 and items[1][1] and (num_match.group(1).isdigit() or ROMAN.match(num_match.group(1))):
                raw = num_match.group(1)
                num = int(raw) if raw.isdigit() else roman_to_int(raw)
                name = items[1][0].strip()
                start = Chapter(
                    f"{lang.CHAPTER_WORD} {num}: {name}", name, [f"{lang.CHAPTER_WORD} {num}. {name}"], kind="numbered"
                )
                consumed = 2
            elif norm_name(ft) in content_names:
                sub = items[1][0].strip() if len(items) > 1 and items[1][1] else ""
                full = f"{ft}: {sub}" if sub else ft
                start = Chapter(full, full, [full], kind="intro")
                consumed = 2 if sub else 1

        if start is not None:
            start_chapter(start, pno)
            if first_start_page is None:
                first_start_page = pno + 1
            items = items[consumed:]

        if cur is None:
            continue  # still in the front of the book (cover, contents, dedication...)

        first_on_page = True
        for text, is_heading in items:
            if not re.search(r"[A-Za-zА-Яа-яЁё]", text):
                continue
            if re.match(r"^(FIGURE|TABLE|Figure|Table|Рис\.|Рисунок|Таблица)\s*\d+(\.\d+)?\b", text) and len(text) < 200:
                stats["captions_removed"] += 1  # figure captions are useless when listening
                continue
            if is_heading:
                text = re.sub(r"(?<=[A-Za-zА-Яа-яЁё?!.])\d+$", "", text)  # footnote number stuck to a subheading
                cur.paras.append(Para("heading", text))
                first_on_page = False
                continue
            # a paragraph that started on the previous page and continues on this one is joined
            if (
                first_on_page
                and cur.paras
                and cur.paras[-1].kind == "text"
                and not cur.paras[-1].text.rstrip().endswith((".", "?", "!", '"', "'", "”", "’", "»", ":", "…", ")"))
                and text[:1].islower()
            ):
                cur.paras[-1].text += " " + text
                stats["page_joins"] += 1
            else:
                cur.paras.append(Para("text", text))
            first_on_page = False

    end_page = (back_start_page - 1) if back_start_page else doc.page_count
    if cur is not None:
        cur.where = f"{cur.where}–{end_page}"

    skipped: list[dict] = []
    if first_start_page is None:
        notes.append(note("no_headings"))
    elif first_start_page > 1:
        skipped.append(skip("start", "pages", f"1–{first_start_page - 1}"))

    if opts.start_at == "chapter1":
        first_numbered = next((i for i, c in enumerate(chapters) if c.kind == "numbered"), None)
        if first_numbered:
            skipped = [s for s in skipped if s["where"] != "start"]
            first_page = chapters[first_numbered].where.split("–")[0]
            skipped.insert(0, skip("start", "pages", f"1–{int(first_page) - 1}"))
            chapters = chapters[first_numbered:]
    if back_start_page:
        skipped.append(skip("end", "pages", f"{back_start_page}–{doc.page_count}"))

    chapters = [c for c in chapters if c.paras]
    if stats["captions_removed"]:
        notes.append(note("captions_removed", n=stats["captions_removed"]))
    if stats["hyphen_joins"]:
        notes.append(note("hyphen_joins", n=stats["hyphen_joins"]))
    if stats["headers_removed"]:
        notes.append(note("headers_removed", n=stats["headers_removed"]))

    return Book(title, author, lang_code, chapters, cover=_cover(doc), skipped=skipped, notes=notes)
