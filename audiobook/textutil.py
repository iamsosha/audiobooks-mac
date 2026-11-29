"""Мелочи, общие для всех языков."""

from __future__ import annotations

import re

ROMAN = re.compile(r"^(?=[IVXLCDM]+$)M{0,3}(CM|CD|D?C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})$")


def roman_to_int(s: str) -> int:
    vals = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
    total = 0
    for i, ch in enumerate(s):
        v = vals[ch]
        total += -v if i + 1 < len(s) and vals[s[i + 1]] > v else v
    return total


def norm_name(s: str) -> str:
    """Название раздела для сравнения со списками: строчные буквы, без знаков, ё = е."""
    s = s.lower().replace("ё", "е")
    return re.sub(r"\s+", " ", re.sub(r"[^a-zа-я ]", " ", s)).strip()


def matches_any(title: str, names: tuple[str, ...]) -> bool:
    n = norm_name(title)
    return bool(n) and len(n) < 45 and any(n == x or n.startswith(x + " ") for x in names)


def detect_lang(sample: str) -> str:
    cyr = len(re.findall(r"[А-Яа-яЁё]", sample))
    lat = len(re.findall(r"[A-Za-z]", sample))
    return "ru" if cyr > lat else "en"


def slugify(text: str, limit: int = 60) -> str:
    """Имя файла из названия: только буквы, цифры и дефисы; обрезаем по границе слова."""
    s = re.sub(r"[^\w]+", "-", text, flags=re.UNICODE).strip("-")
    if len(s) > limit:
        cut = s[:limit]
        s = cut[: cut.rfind("-")] if "-" in cut else cut
    return s or "chapter"


def safe_dirname(text: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "", text).strip() or "book"


def short_title(title: str, limit: int = 60) -> str:
    """Длинное название книги («X. От Y к Z») -> «X» для имени папки и альбома."""
    title = title.strip()
    if len(title) <= limit:
        return title
    for sep in (":", ". "):
        if sep in title:
            return title.split(sep, 1)[0].strip()
    return title[:limit].rsplit(" ", 1)[0]
