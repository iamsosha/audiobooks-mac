"""English: preparing text for voicing (Kokoro)."""

from __future__ import annotations

import re

from .textutil import ROMAN, roman_to_int

CODE = "en"
DEFAULT_VOICE = "af_bella"
CHARS_PER_SECOND = 15.0  # how many characters the narrator speaks per second
SPEEDUP_GUESS = 12.0  # how many times faster than real time voicing runs (measured on an M5)
CHAPTER_WORD = "Chapter"

# Sections where the actual text of the book starts (besides numbered chapters)
CONTENT_NAMES = ("introduction", "prologue", "preface", "foreword", "epilogue", "conclusion", "afterword")
# Service sections: not voiced unless asked for
SKIP_NAMES = (
    "contents", "table of contents", "copyright", "dedication", "title page", "epigraph",
    "acknowledgment", "acknowledgments", "acknowledgement", "acknowledgements", "notes", "endnotes", "footnotes",
    "index", "bibliography", "references", "about the author", "about the authors", "also by", "glossary",
    "appendix", "further reading", "sources", "credits", "permissions", "a note on sources", "praise for",
)


def _is_caps(tok: str) -> bool:
    core = re.sub(r"[^A-Za-z]", "", tok)
    return len(core) >= 2 and core.isupper()


def fix_allcaps(text: str) -> str:
    """The first line of a chapter is printed in CAPITALS: the voice would spell it out letter by letter. Convert it to normal case."""
    toks = text.split(" ")
    out = list(toks)
    i = 0
    while i < len(toks):
        if not _is_caps(toks[i]):
            i += 1
            continue
        j = i
        count = 0
        # such a line can also contain "A", "I" and numbers ("IN LATE 1901, VLADIMIR...")
        while j < len(toks) and (_is_caps(toks[j]) or toks[j] in ("A", "I") or re.fullmatch(r"[\d$,.%']+", toks[j])):
            count += _is_caps(toks[j])
            j += 1
        if count >= 3:  # three or more words in a row: a whole sentence, not an abbreviation
            for k in range(i, j):
                w = toks[k].lower()
                prev = out[k - 1] if k > i else (toks[i - 1] if i > 0 else "")
                if k == i and (i == 0 or prev.endswith((".", "?", "!"))) or (k > i and out[k - 1].endswith((".", "?", "!"))):
                    w = w[:1].upper() + w[1:]
                if w == "i":
                    w = "I"
                out[k] = w
        i = j
    return " ".join(out)


def normalize_text(text: str) -> str:
    """Bring the text into a form that is easy to voice."""
    t = text
    t = t.replace(" ", " ").replace("­", "")  # non-breaking space, soft hyphen
    t = t.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    t = re.sub(r"https?://\S+|www\.\S+", "", t)  # links are not voiced
    t = re.sub(r"\[\d+(?:\s*[,–-]\s*\d+)*\]", "", t)  # footnote markers like [12]
    t = re.sub(r"(?:\.\s){2,}\.", "...", t).replace("…", "...")
    t = re.sub(r"\be\.g\.,?", "for example,", t)
    t = re.sub(r"\bi\.e\.,?", "that is,", t)
    t = re.sub(r"\bvs\.", "versus", t)
    t = re.sub(r"\bMr\.", "Mister", t)
    t = re.sub(r"\bMrs\.", "Missus", t)
    t = re.sub(r"\bDr\.", "Doctor", t)
    t = t.replace("&", " and ").replace("%", " percent").replace("§", "section ")
    t = re.sub(r"(?<=\d)\s?[–—-]\s?(?=\d)", " to ", t)  # ranges: 1990-2000
    t = re.sub(r"(?<=\w) - (?=\w)", "-", t)  # "3 - D" -> "3-D" (hyphens look like this after PDF extraction)
    t = fix_allcaps(re.sub(r"\s+", " ", t).strip())
    return re.sub(r"\s+", " ", t).strip()


def normalize_title(title: str) -> str:
    """Titles: Roman numerals are read as numbers, "Chapter 7" -> "Chapter seven"."""
    from num2words import num2words

    def fix(tok: str) -> str:
        core = tok.strip(".,:;")
        if len(core) >= 2 and ROMAN.match(core):
            return tok.replace(core, num2words(roman_to_int(core)))
        return tok

    t = " ".join(fix(x) for x in title.split(" "))
    t = re.sub(r"^(Chapter|Part|Book)\s+(\d+)\b", lambda m: f"{m.group(1)} {num2words(int(m.group(2)))}", t)
    return normalize_text(t)
