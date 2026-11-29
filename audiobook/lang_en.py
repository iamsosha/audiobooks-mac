"""Английский: подготовка текста к озвучке (Kokoro)."""

from __future__ import annotations

import re

from .textutil import ROMAN, roman_to_int

CODE = "en"
DEFAULT_VOICE = "af_bella"
CHARS_PER_SECOND = 15.0  # сколько знаков диктор произносит за секунду
SPEEDUP_GUESS = 12.0  # во сколько раз озвучка быстрее реального времени (замерено на M5)
CHAPTER_WORD = "Chapter"

# Разделы, с которых начинается настоящий текст книги (кроме пронумерованных глав)
CONTENT_NAMES = ("introduction", "prologue", "preface", "foreword", "epilogue", "conclusion", "afterword")
# Служебные разделы: не озвучиваем, пока не попросят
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
    """Первая строка главы напечатана ЗАГЛАВНЫМИ: озвучка прочла бы её по буквам. Переводим в обычный регистр."""
    toks = text.split(" ")
    out = list(toks)
    i = 0
    while i < len(toks):
        if not _is_caps(toks[i]):
            i += 1
            continue
        j = i
        count = 0
        # внутри такой строки могут быть и «A», «I», и числа («IN LATE 1901, VLADIMIR...»)
        while j < len(toks) and (_is_caps(toks[j]) or toks[j] in ("A", "I") or re.fullmatch(r"[\d$,.%']+", toks[j])):
            count += _is_caps(toks[j])
            j += 1
        if count >= 3:  # три и больше слов подряд: это целое предложение, а не аббревиатура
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
    """Приводим текст к виду, удобному для озвучки."""
    t = text
    t = t.replace(" ", " ").replace("­", "")  # неразрывный пробел, мягкий перенос
    t = t.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    t = re.sub(r"https?://\S+|www\.\S+", "", t)  # ссылки не озвучиваем
    t = re.sub(r"\[\d+(?:\s*[,–-]\s*\d+)*\]", "", t)  # сноски вида [12]
    t = re.sub(r"(?:\.\s){2,}\.", "...", t).replace("…", "...")
    t = re.sub(r"\be\.g\.,?", "for example,", t)
    t = re.sub(r"\bi\.e\.,?", "that is,", t)
    t = re.sub(r"\bvs\.", "versus", t)
    t = re.sub(r"\bMr\.", "Mister", t)
    t = re.sub(r"\bMrs\.", "Missus", t)
    t = re.sub(r"\bDr\.", "Doctor", t)
    t = t.replace("&", " and ").replace("%", " percent").replace("§", "section ")
    t = re.sub(r"(?<=\d)\s?[–—-]\s?(?=\d)", " to ", t)  # диапазоны: 1990-2000
    t = re.sub(r"(?<=\w) - (?=\w)", "-", t)  # «3 - D» -> «3-D» (так выглядят дефисы после извлечения из PDF)
    t = fix_allcaps(re.sub(r"\s+", " ", t).strip())
    return re.sub(r"\s+", " ", t).strip()


def normalize_title(title: str) -> str:
    """Названия: римские цифры читаем как числа, «Chapter 7» -> «Chapter seven»."""
    from num2words import num2words

    def fix(tok: str) -> str:
        core = tok.strip(".,:;")
        if len(core) >= 2 and ROMAN.match(core):
            return tok.replace(core, num2words(roman_to_int(core)))
        return tok

    t = " ".join(fix(x) for x in title.split(" "))
    t = re.sub(r"^(Chapter|Part|Book)\s+(\d+)\b", lambda m: f"{m.group(1)} {num2words(int(m.group(2)))}", t)
    return normalize_text(t)
