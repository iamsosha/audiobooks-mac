"""Russian: preparing text for voicing (Silero).

Silero reads only Russian letters and simple punctuation: no digits, no Latin letters, no quotation marks.
So all of these are turned into Russian words: numbers with the right case and gender,
abbreviations spelled out in full, English words in Russian letters.
"""

from __future__ import annotations

import re
from functools import lru_cache

from .textutil import ROMAN, roman_to_int

CODE = "ru"
DEFAULT_VOICE = "eugene"
CHARS_PER_SECOND = 13.0
SPEEDUP_GUESS = 40.0  # measured on an M5: 70x on a short text; take it with a margin
CHAPTER_WORD = "Глава"

CONTENT_NAMES = (
    "введение", "вступление", "предисловие", "пролог", "от автора", "эпилог", "заключение", "послесловие",
)
SKIP_NAMES = (
    "содержание", "оглавление", "сноски", "примечания", "примечание", "комментарии", "благодарности",
    "благодарность", "библиография", "список литературы", "литература", "использованная литература",
    "указатель", "именной указатель", "предметный указатель", "об авторе", "об авторах", "от издательства",
    "аннотация", "выходные данные", "приложение", "приложения", "иллюстрации", "notes",
)

# ------------------------------------------------------------------------------------------
# Morphology: gender and case of the word after a number
# ------------------------------------------------------------------------------------------

CASES = {
    "nomn": "nominative", "gent": "genitive", "gen2": "genitive", "datv": "dative", "accs": "accusative",
    "acc2": "accusative", "ablt": "instrumental", "loct": "prepositional", "loc2": "prepositional", "voct": "nominative",
}
GENDERS = {"masc": "m", "femn": "f", "neut": "n"}
PREP_GENT = {
    "из", "от", "до", "около", "более", "менее", "свыше", "без", "для", "после", "кроме", "у", "против", "среди",
    "вместо", "порядка", "больше", "меньше", "ото", "изо", "накануне", "вокруг", "мимо",
}
PREP_DATV = {"к", "ко", "согласно", "благодаря", "вопреки"}
PREP_LOCT = {"о", "об", "обо", "при"}


@lru_cache(maxsize=1)
def _morph():
    """Russian dictionary. Installed together with the Russian voice; without it, numbers are read in their basic form."""
    try:
        import pymorphy3
    except ImportError:
        return None
    return pymorphy3.MorphAnalyzer()


@lru_cache(maxsize=20000)
def _noun(word: str):
    if _morph() is None:
        return None
    for p in _morph().parse(word.lower())[:4]:
        if p.tag.POS == "NOUN":
            return p
    return None


@lru_cache(maxsize=20000)
def _is_adj(word: str) -> bool:
    if _morph() is None:
        return False
    return any(p.tag.POS in ("ADJF", "PRTF", "NUMR") for p in _morph().parse(word.lower())[:2])


def _words_after(s: str, pos: int, n: int = 3) -> list[str]:
    return re.findall(r"[А-Яа-яЁё]+", s[pos : pos + 80])[:n]


def _word_before(s: str, pos: int) -> str:
    m = re.search(r"([А-Яа-яЁёA-Za-z]+)[^А-Яа-яЁёA-Za-z\d]*$", s[max(0, pos - 40) : pos])
    return m.group(1).lower() if m else ""


def _following_noun(words: list[str]):
    """The noun right after a number, or after one or two adjectives («5 новых книг»)."""
    for w in words:
        noun = _noun(w)
        if noun is not None:
            return noun
        if not _is_adj(w):
            return None
    return None


def _n2w(n, **kw) -> str:
    from num2words import num2words

    try:
        return num2words(n, lang="ru", **kw)
    except Exception:
        kw.pop("case", None)
        kw.pop("plural", None)
        try:
            return num2words(n, lang="ru", **kw)
        except Exception:
            return num2words(n, lang="ru")


def ordinal(n: int, case: str = "nominative", gender: str = "m", plural: bool = False) -> str:
    return _n2w(n, to="ordinal", case=case, gender=gender, plural=plural)


def cardinal_in_context(num: str, s: str, start: int, end: int) -> str:
    if re.search(r"[.,]\d", num):
        return _n2w(float(num.replace(",", ".")))
    n = int(num)
    prev = _word_before(s, start)
    noun = _following_noun(_words_after(s, end))
    case, gender = "nominative", "m"
    if noun is not None:
        gender = GENDERS.get(noun.tag.gender, "m")
        c = noun.tag.case
        if c in ("datv", "ablt", "loct", "loc2"):
            case = CASES[c]
        elif c in ("gent", "gen2"):
            case = "genitive" if prev in PREP_GENT else "nominative"
        elif c in ("accs", "acc2"):
            case = "accusative"
    elif prev in PREP_GENT:
        case = "genitive"
    elif prev in PREP_DATV:
        case = "dative"
    elif prev in PREP_LOCT:
        case = "prepositional"
    return _n2w(n, case=case, gender=gender)


def agree(word: str, n: float) -> str:
    """A word in the form that agrees with the number: процент -> «5 процентов», «2 процента»."""
    if _morph() is None:
        return word
    p = _morph().parse(word)[0]
    if isinstance(n, float) and not n.is_integer():
        f = p.inflect({"gent", "sing"})
        return f.word if f else word
    f = p.make_agree_with_number(int(n))
    return f.word if f else word


# ------------------------------------------------------------------------------------------
# Rules for numbers
# ------------------------------------------------------------------------------------------

YEAR_FORMS = {
    "год": ("nominative", False), "года": ("genitive", False), "году": ("prepositional", False),
    "годом": ("instrumental", False), "годе": ("prepositional", False), "годы": ("nominative", True),
    "годов": ("genitive", True), "годам": ("dative", True), "годами": ("instrumental", True),
    "годах": ("prepositional", True),
}
CENTURY_FORMS = {
    "век": ("nominative", False), "века": ("genitive", False), "веке": ("prepositional", False),
    "веком": ("instrumental", False), "веку": ("dative", False), "веков": ("genitive", True),
    "векам": ("dative", True), "веками": ("instrumental", True), "веках": ("prepositional", True),
}
MONTHS = "января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря"
SUFFIX_FORMS = {  # ordinals with a suffix: «5-й», «1990-х», «2-я»
    "х": ("genitive", "m", True), "ых": ("genitive", "m", True), "их": ("genitive", "m", True),
    "е": ("nominative", "m", True), "ые": ("nominative", "m", True), "ие": ("nominative", "m", True),
    "й": ("nominative", "m", False), "ый": ("nominative", "m", False), "ий": ("nominative", "m", False),
    "ой": ("nominative", "m", False), "го": ("genitive", "m", False), "ого": ("genitive", "m", False),
    "его": ("genitive", "m", False), "му": ("dative", "m", False), "ому": ("dative", "m", False),
    "ему": ("dative", "m", False), "м": ("prepositional", "m", False), "ом": ("prepositional", "m", False),
    "ем": ("prepositional", "m", False), "я": ("nominative", "f", False), "ая": ("nominative", "f", False),
    "яя": ("nominative", "f", False), "ю": ("accusative", "f", False), "ую": ("accusative", "f", False),
}
UNIT_ABBR = {
    "млн": "миллион", "млрд": "миллиард", "трлн": "триллион", "тыс.": "тысяча", "тыс": "тысяча",
    "руб.": "рубль", "руб": "рубль", "долл.": "доллар", "км": "километр", "кг": "килограмм", "чел.": "человек",
}


def _period_noun(m, forms: dict, abbr_one: str, abbr_many: str, noun_sing: tuple[str, str], noun_plur: tuple[str, str]):
    """Years and centuries: «в 1990 году», «1970-х годов», «XX веке», «1990–2000 гг.»."""
    s = m.string
    first, second, noun = m.group(1), m.group(2), m.group(3).lower()
    prev = _word_before(s, m.start())
    if noun in (abbr_one, abbr_one.rstrip(".")):
        case, plural = ("prepositional", False) if prev in ("в", "во") else ("genitive", False)
        noun_word = noun_sing[0] if case == "prepositional" else noun_sing[1]
    elif noun in (abbr_many, abbr_many.rstrip(".")):
        case, plural = ("prepositional", True) if prev in ("в", "во") else ("genitive", True)
        noun_word = noun_plur[0] if case == "prepositional" else noun_plur[1]
    else:
        case, plural = forms[noun]
        if case == "prepositional" and prev in PREP_DATV | {"по"}:
            case = "dative"
        noun_word = m.group(3)
    # «вышло в 1967 г.» at the end of a sentence: the abbreviation dot also ends the sentence
    rest = s[m.end() :].lstrip()
    end = "." if noun.endswith(".") and (not rest or rest[:1].isupper()) else ""
    if second:
        plural = True if noun in (abbr_many, abbr_many.rstrip(".")) else plural
        return f"{ordinal(int(first), case, 'm', plural)} – {ordinal(int(second), case, 'm', plural)} {noun_word}{end}"
    return f"{ordinal(int(first), case, 'm', plural)} {noun_word}{end}"


def _numbers(t: str) -> str:
    # 10 000 -> 10000
    t = re.sub(r"(?<=\d)[   ](?=\d{3}\b)", "", t)
    # $5 -> 5 долларов; 5 % -> 5 процентов; 5 млн -> 5 миллионов
    t = re.sub(r"\$\s?(\d+(?:[.,]\d+)?)", r"\1 долл.", t)

    def unit(m):
        num, abbr = m.group(1), m.group(2)
        value = float(num.replace(",", ".")) if re.search(r"[.,]\d", num) else int(num)
        return f"{num} {agree(UNIT_ABBR[abbr], value)}"

    abbr_re = "|".join(re.escape(a) for a in sorted(UNIT_ABBR, key=len, reverse=True))
    t = re.sub(rf"(\d+(?:[.,]\d+)?)\s?({abbr_re})(?![А-Яа-яЁё])", unit, t)
    t = re.sub(
        r"(\d+(?:[.,]\d+)?)\s?%",
        lambda m: f"{m.group(1)} {agree('процент', float(m.group(1).replace(',', '.')) if re.search(r'[.,]', m.group(1)) else int(m.group(1)))}",
        t,
    )

    sfx = r"(?:\s?[-–]\s?(?:х|ых|их|е|ые|ие|й|го|м|му))?"
    year_nouns = "|".join(sorted(YEAR_FORMS, key=len, reverse=True))
    t = re.sub(
        rf"(?<![\w.])(\d{{1,4}}){sfx}(?:\s?[–—-]\s?(\d{{1,4}}){sfx})?\s+({year_nouns}|гг\.|г\.)(?![А-Яа-яЁё])",
        lambda m: _period_noun(m, YEAR_FORMS, "г.", "гг.", ("году", "года"), ("годах", "годов")),
        t,
    )
    century_nouns = "|".join(sorted(CENTURY_FORMS, key=len, reverse=True))
    t = re.sub(
        rf"(?<![\w.])(\d{{1,2}}){sfx}(?:\s?[–—-]\s?(\d{{1,2}}){sfx})?\s+({century_nouns}|вв\.|в\.)(?![А-Яа-яЁё])",
        lambda m: _period_noun(m, CENTURY_FORMS, "в.", "вв.", ("веке", "века"), ("веках", "веков")),
        t,
    )

    def month(m):
        prev = _word_before(m.string, m.start())
        case = "genitive" if prev in PREP_GENT | {"с", "со"} else ("dative" if prev in PREP_DATV else "nominative")
        return f"{ordinal(int(m.group(1)), case, 'n')} {m.group(2)}"

    t = re.sub(rf"(?<![\w.])(\d{{1,2}})\s+({MONTHS})", month, t)

    def suffix(m):
        case, gender, plural = SUFFIX_FORMS[m.group(2)]
        return ordinal(int(m.group(1)), case, gender, plural)

    sfx_alt = "|".join(sorted(SUFFIX_FORMS, key=len, reverse=True))
    t = re.sub(rf"(\d+)\s?[-–]\s?({sfx_alt})(?![А-Яа-яЁё])", suffix, t)
    t = re.sub(r"№\s?", "номер ", t)
    t = re.sub(r"§\s?", "параграф ", t)
    # ranges «5–7» -> «5 – 7», then each number on its own
    t = re.sub(r"(?<=\d)\s?[–—-]\s?(?=\d)", " – ", t)
    t = re.sub(r"\d+(?:[.,]\d+)?", lambda m: cardinal_in_context(m.group(0), m.string, m.start(), m.end()), t)
    return t


# ------------------------------------------------------------------------------------------
# Roman numerals, abbreviations, Latin script, acronyms
# ------------------------------------------------------------------------------------------

ROMAN_CONTEXT = r"(?=\s*(?:[-–]\s*[IVXLC]+\s+)?(?:век|века|веке|веком|веку|веков|веках|вв?\.|тысячелети|съезд|том|тома|части|часть|глава|главы|созыв|династи))"


def _roman(t: str) -> str:
    # «XX век», «XIX–XX вв.» -> Arabic numerals, then the century rules handle them
    t = re.sub(rf"\b([IVXLC]{{1,7}})\b{ROMAN_CONTEXT}", lambda m: str(roman_to_int(m.group(1))) if ROMAN.match(m.group(1)) else m.group(1), t)
    t = re.sub(r"\b([IVXLC]{1,7})(\s?[–-]\s?)([IVXLC]{1,7})\b(?=\s+(?:век|вв?\.))",
               lambda m: f"{roman_to_int(m.group(1))}{m.group(2)}{roman_to_int(m.group(3))}" if ROMAN.match(m.group(1)) and ROMAN.match(m.group(3)) else m.group(0), t)
    # «Пётр I», «Людовик XIV» -> «Пётр первый»
    t = re.sub(r"\b([А-ЯЁ][а-яё]+) ([IVX]{1,5})\b(?![A-Za-z])",
               lambda m: f"{m.group(1)} {ordinal(roman_to_int(m.group(2)))}" if ROMAN.match(m.group(2)) else m.group(0), t)
    return t


ABBREVIATIONS = [
    (r"\bт\.\s?е\.", "то есть"), (r"\bт\.\s?д\.", "так далее"), (r"\bт\.\s?п\.", "тому подобное"),
    (r"\bт\.\s?н\.", "так называемый"), (r"\bт\.\s?к\.", "так как"), (r"\bи\s+др\.", "и другие"),
    (r"\bи\s+пр\.", "и прочее"), (r"\bсм\.", "смотри"), (r"\bср\.", "сравни"), (r"\bнапр\.", "например"),
    (r"\bим\.", "имени"), (r"\bсв\.", "святого"), (r"\bок\.", "около"), (r"\bг-н\b", "господин"),
    (r"\bг-жа\b", "госпожа"), (r"\bстр\.", "страница"), (r"\bгл\.", "глава"),
    (r"(?<!\d )(?<!\d)\bтыс\.", "тысяч"), (r"\bпер\.", "перевод"), (r"\bред\.", "редакция"), (r"\bизд\.", "издание"), (r"\bанг?л\.", "английский"),
    (r"\bлат\.", "латинский"), (r"\bфр\.", "французский"), (r"\bнем\.", "немецкий"), (r"\bгреч\.", "греческий"),
]

EN_WORDS = {  # common English words in Russian texts
    "design": "дизайн", "self": "селф", "management": "менеджмент", "manager": "менеджер", "mind": "майнд",
    "worker": "воркер", "life": "лайф", "coaching": "коучинг", "coach": "коуч", "startup": "стартап",
    "online": "онлайн", "offline": "офлайн", "digital": "диджитал", "marketing": "маркетинг", "story": "стори",
    "storytelling": "сторителлинг", "storyselling": "сторисейлинг", "burnout": "бёрнаут", "care": "кэр",
    "experience": "экспириенс", "customer": "кастомер", "user": "юзер", "social": "сошал", "media": "медиа",
    "hard": "хард", "soft": "софт", "skills": "скиллз", "skill": "скилл", "flow": "флоу", "the": "зе",
    "and": "энд", "of": "оф", "to": "ту", "in": "ин", "is": "из", "it": "ит", "you": "ю", "me": "ми", "my": "май",
    "work": "ворк", "balance": "бэланс", "time": "тайм", "mindfulness": "майндфулнесс", "wellbeing": "веллбиинг",
    "lifestyle": "лайфстайл", "self-help": "селф-хелп", "personal": "персонал", "brand": "брэнд", "branding": "брэндинг",
    "smart": "смарт", "agile": "эджайл", "performance": "перформанс", "feedback": "фидбэк", "team": "тим",
    "deadline": "дедлайн", "e-mail": "имейл", "email": "имейл", "google": "гугл", "apple": "эппл",
    "facebook": "фейсбук", "instagram": "инстаграм", "youtube": "ютуб", "netflix": "нетфликс", "iphone": "айфон",
    "tiktok": "тикток", "uber": "убер", "amazon": "амазон", "microsoft": "майкрософт", "ok": "окей", "okay": "окей",
    "new": "нью", "age": "эйдж", "high": "хай", "tech": "тек", "fake": "фейк", "news": "ньюз", "lean": "лин",
}
EN_LETTERS = {
    "a": "эй", "b": "би", "c": "си", "d": "ди", "e": "и", "f": "эф", "g": "джи", "h": "эйч", "i": "ай", "j": "джей",
    "k": "кей", "l": "эл", "m": "эм", "n": "эн", "o": "оу", "p": "пи", "q": "кью", "r": "ар", "s": "эс", "t": "ти",
    "u": "ю", "v": "ви", "w": "дабл-ю", "x": "экс", "y": "уай", "z": "зед",
}
EN_RULES = [
    ("tion", "шн"), ("sion", "жн"), ("ture", "чер"), ("ough", "о"), ("igh", "ай"), ("sch", "ск"), ("tch", "ч"),
    ("sh", "ш"), ("ch", "ч"), ("ph", "ф"), ("th", "т"), ("wh", "у"), ("ck", "к"), ("qu", "кв"), ("ee", "и"),
    ("ea", "и"), ("oo", "у"), ("ou", "ау"), ("ow", "оу"), ("ai", "ей"), ("ay", "ей"), ("ey", "ей"), ("oi", "ой"),
    ("oy", "ой"), ("au", "о"), ("aw", "о"), ("ew", "ью"), ("ce", "се"), ("ci", "си"), ("cy", "си"), ("ge", "дже"),
    ("gi", "джи"), ("j", "дж"), ("x", "кс"), ("w", "у"), ("c", "к"), ("q", "к"),
    ("a", "а"), ("b", "б"), ("d", "д"), ("e", "е"), ("f", "ф"), ("g", "г"), ("h", "х"), ("i", "и"), ("k", "к"),
    ("l", "л"), ("m", "м"), ("n", "н"), ("o", "о"), ("p", "п"), ("r", "р"), ("s", "с"), ("t", "т"), ("u", "у"),
    ("v", "в"), ("y", "и"), ("z", "з"),
]


def _translit_word(word: str) -> str:
    low = word.lower()
    if low in EN_WORDS:
        return EN_WORDS[low]
    letters = re.sub(r"[^A-Za-z]", "", word)
    # acronym without vowels or very short: spelled out letter by letter («CX» -> «си экс»)
    if letters.isupper() and (len(letters) <= 3 or not re.search(r"[AEIOUY]", letters)):
        return " ".join(EN_LETTERS[ch] for ch in letters.lower())
    out, i = "", 0
    if low.startswith("y"):
        out, i = "й", 1
    while i < len(low):
        for src, dst in EN_RULES:
            if low.startswith(src, i):
                out += dst
                i += len(src)
                break
        else:
            i += 1
    if low.endswith("e") and len(low) > 3 and out.endswith("е"):
        out = out[:-1]  # silent final e: «life» -> «лиф», not «лифе»
    return out


def _latin(t: str) -> str:
    def word(m):
        return "-".join(_translit_word(p) for p in m.group(0).split("-") if p)

    return re.sub(r"[A-Za-z]+(?:['’][A-Za-z]+)?(?:-[A-Za-z]+)*", word, t)


RU_LETTERS = {
    "б": "бэ", "в": "вэ", "г": "гэ", "д": "дэ", "ж": "жэ", "з": "зэ", "к": "ка", "л": "эл", "м": "эм", "н": "эн",
    "п": "пэ", "р": "эр", "с": "эс", "т": "тэ", "ф": "эф", "х": "ха", "ц": "цэ", "ч": "чэ", "ш": "ша", "щ": "ща",
    "а": "а", "е": "е", "ё": "ё", "и": "и", "о": "о", "у": "у", "ы": "ы", "э": "э", "ю": "ю", "я": "я", "й": "й",
}
RU_ACRONYMS = {"США": "сэ шэ а", "ЕС": "е эс", "ЕГЭ": "е гэ э", "РФ": "эр эф", "СМИ": "сми", "ИИ": "и и"}


def _acronyms(t: str) -> str:
    def acr(m):
        w = m.group(0)
        if w in RU_ACRONYMS:
            return RU_ACRONYMS[w]
        if not re.search(r"[АЕЁИОУЫЭЮЯ]", w):  # cannot be pronounced as a word without vowels: spell it out letter by letter
            return " ".join(RU_LETTERS.get(ch, ch) for ch in w.lower())
        return w.lower()

    return re.sub(r"\b[А-ЯЁ]{2,6}\b", acr, t)


# ------------------------------------------------------------------------------------------
# Main entry point
# ------------------------------------------------------------------------------------------


def normalize_text(text: str) -> str:
    t = text.replace(" ", " ").replace("­", "").replace(" ", " ").replace(" ", " ")
    t = re.sub(r"https?://\S+|www\.\S+", "", t)
    t = re.sub(r"\[\d+(?:\s*[,–-]\s*\d+)*\]|\{\d+\}", "", t)  # footnote markers [12]
    t = re.sub(r"(?<=[А-Яа-яЁё.,!?»])\*+", "", t)  # asterisk footnote markers
    t = re.sub(r"\.\s?\.\s?\.", "…", t)
    for pat, rep in ABBREVIATIONS:
        t = re.sub(pat, rep, t)
    t = _roman(t)
    t = _numbers(t)
    t = _latin(t)
    t = _acronyms(t)
    # Silero only understands . , ! ? : ; – - … : everything else is replaced
    t = re.sub(r"[«»\"“”„‟'‘’`]", " ", t)
    t = re.sub(r"\s*[(\[]\s*", ", ", t)
    t = re.sub(r"\s*[)\]]\s*", ", ", t)
    t = t.replace("—", " – ").replace("―", " – ").replace("−", " минус ")
    t = t.replace("&", " и ").replace("+", " плюс ").replace("=", " равно ").replace("/", " ")
    t = re.sub(r"[^А-Яа-яЁё0-9.,!?:;…–\- ]", " ", t)
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"\s+([.,!?:;…])", r"\1", t)
    t = re.sub(r"([,;:])(?:\s*[,;:])+", r"\1", t)  # «, ,» -> «,»
    t = re.sub(r"[,;:]\s*([.!?…])", r"\1", t)  # «, .» -> «.»
    t = re.sub(r"^[\s,.;:–-]+", "", t)
    return t.strip()


TITLE_WORDS = {"глава": "f", "часть": "f", "книга": "f", "лекция": "f", "раздел": "m", "том": "m", "параграф": "m"}


def normalize_title(title: str) -> str:
    """Chapter titles read aloud: «Глава 1. Название» -> «Глава первая. Название», «§ 15» -> «Параграф пятнадцатый»."""
    t = title.strip()
    t = re.sub(r"^§\s*(\d+)\.?", lambda m: f"Параграф {ordinal(int(m.group(1)))}.", t)

    def word_num(m):
        word, num = m.group(1), m.group(2)
        n = int(num) if num.isdigit() else roman_to_int(num)
        return f"{word} {ordinal(n, 'nominative', TITLE_WORDS[word.lower()])}."

    t = re.sub(r"^(Глава|Часть|Книга|Лекция|Раздел|Том)\s+(\d+|[IVXLC]+)\b\.?", word_num, t, flags=re.IGNORECASE)
    return normalize_text(t)
