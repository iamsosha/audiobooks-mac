"""Shared pipeline: text preparation for the language, plan, voicing, tagged MP3s, resuming after an interruption."""

from __future__ import annotations

import json
import re
import tempfile
import time
from pathlib import Path

from . import lang_en, lang_ru
from .audio import encode_mp3  # loudness and MP3 without ffmpeg
from .model import Book, Chapter, Para, note
from .textutil import safe_dirname, slugify



def language(code: str):
    return lang_ru if code == "ru" else lang_en


def prepare(book: Book) -> None:
    """Convert all of the book's text into a form that suits this language's narrator."""
    lang = language(book.lang)
    for c in book.chapters:
        c.intro = [x for x in (lang.normalize_title(t) for t in c.intro) if x]
        paras = []
        for p in c.paras:
            text = lang.normalize_title(p.text) if p.kind == "heading" else lang.normalize_text(p.text)
            if re.search(r"[A-Za-zА-Яа-яЁё]", text):
                paras.append(Para(p.kind, text))
        c.paras = paras
    book.chapters = [c for c in book.chapters if c.paras]
    for i, c in enumerate(book.chapters, 1):
        c.index = i
    from .textutil import matches_any

    service = lang_en.SKIP_NAMES + lang_ru.SKIP_NAMES
    for c in book.chapters:
        if c.chars < 2000 and not matches_any(c.title, service):  # a short "Acknowledgments" is normal
            book.notes.append(note("short_chapter", title=c.title, chars=c.chars))
    if len(book.chapters) < 3:
        book.notes.append(note("few_chapters", n=len(book.chapters)))


def skipped_text(s: dict) -> str:
    where = "at the start" if s["where"] == "start" else "at the end"
    what = {
        "pages": f"pages {s['value']}",
        "section": s["value"],
        "untitled": f"untitled section — {s['value']}",
        "book_title": "the book title and its epigraph",
        "notes_body": "footnotes and notes (a separate FB2 section)",
        "outside_toc": f"outside the table of contents — {s['value']}",
    }.get(s["kind"], s["value"])
    return f"{where}: {what}"


def note_text(n: dict) -> str:
    texts = {
        "no_headings": "No chapter headings found: the text couldn't be split into chapters automatically.",
        "no_chapters": "No chapters found in the book.",
        "no_toc": "The EPUB has no table of contents: chapters were taken from the book's files, check the plan.",
        "few_chapters": f"Only {n.get('n')} chapter(s) found. Check the plan: the split may be inaccurate.",
        "short_chapter": f"\"{n.get('title')}\" is a very short chapter ({n.get('chars')} characters). The split may be wrong here.",
        "captions_removed": f"Figure and table captions skipped: {n.get('n')}.",
        "hyphen_joins": f"Hyphenated words joined: {n.get('n')}.",
        "headers_removed": f"Running headers / page numbers removed: {n.get('n')}.",
    }
    return texts.get(n["code"], n["code"])


def estimate_minutes(chars: int, lang_code: str, speed: float = 1.0) -> float:
    return chars / language(lang_code).CHARS_PER_SECOND / speed / 60


def print_plan(book: Book, voice: str, speed: float) -> None:
    lang = language(book.lang)
    print(f"\nBook: {book.title}\nAuthor: {book.author}\nLanguage: {book.lang}, voice: {voice}\nCover: {'found' if book.cover else 'none'}\n")
    for s in book.skipped:
        print(f"Skipped {skipped_text(s)}")
    print()
    total = 0
    for c in book.chapters:
        total += c.chars
        text = " ".join(p.text for p in c.paras if p.kind == "text")
        where = f"  pp. {c.where}" if c.where else ""
        print(f"{c.index:>2}. {c.title[:70]:<70}{where}  {c.chars:>7} chars  ≈{estimate_minutes(c.chars, book.lang, speed):>4.0f} min")
        print(f"      start: {text[:90]}")
        print(f"      end:   …{text[-90:]}")
    total_min = estimate_minutes(total, book.lang, speed)
    print(
        f"\nTotal: {len(book.chapters)} file(s), about {total_min / 60:.1f} h of audio, "
        f"voicing will take about {max(1, round(total_min / lang.SPEEDUP_GUESS))} min."
    )
    for n in book.notes:
        print(f"WARNING: {note_text(n)}")


class Log:
    def __init__(self, path: Path | None):
        self.path = path

    def __call__(self, msg: str, console: bool = True) -> None:
        if console:
            print(msg, flush=True)
        if self.path:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")


class StopRequested(Exception):
    """The user pressed "Stop": the unfinished chapter is thrown away, finished ones stay."""


class ConsoleReporter:
    """Where to report progress. This one prints plain lines (convert.py); audiobooks.py supplies its own."""

    def __init__(self) -> None:
        self.log = Log(None)
        self.total_chars = 1
        self.done_chars = 0
        self.cur_chars = 0
        self._marks: set[int] = set()

    def attach(self, log: Log, out_dir: Path) -> None:
        self.log = log

    def begin(self, total_chars: int, count: int) -> None:
        self.total_chars = max(1, total_chars)

    def stage(self, msg: str) -> None:
        self.log(msg)

    def chapter_start(self, pos: int, count: int, chapter: Chapter, chars: int, eta: float, estimated: bool) -> None:
        self.cur_chars = chars
        self._marks = {25, 50, 75}
        self.log(f"Chapter {pos} of {count} \"{chapter.title}\", {fmt_minutes(eta)} left{' (estimate)' if estimated else ''}")

    def chapter_skipped(self, pos: int, count: int, chapter: Chapter, chars: int) -> None:
        self.done_chars += chars
        self.log(f"Chapter {pos} of {count} \"{chapter.title}\": already done, skipping.")

    def progress(self, frac: float) -> None:
        for mk in sorted(self._marks):
            if frac * 100 >= mk:
                self._marks.discard(mk)
                print(f"    {mk}%", flush=True)

    def saving(self) -> None:
        """The chapter is voiced; loudness is being evened out and the MP3 saved."""

    def chapter_done(self, chapter: Chapter, path: Path, took: float) -> None:
        self.done_chars += self.cur_chars
        self.log(f"    done in {fmt_minutes(took)}: {path.name}")

    def chapter_failed(self, chapter: Chapter, exc: BaseException) -> None:
        self.done_chars += self.cur_chars
        self.log(f"ERROR in chapter \"{chapter.title}\": {exc!r}. Skipping it and moving on.")

    def should_stop(self) -> bool:
        return False


def write_chapter_wav(engine, chapter: Chapter, paras: list[Para], wav_path: Path, on_progress, should_stop=lambda: False) -> None:
    import numpy as np
    import soundfile as sf

    from .engines import SAMPLE_RATE

    def silence(f, seconds: float) -> None:
        f.write(np.zeros(int(SAMPLE_RATE * seconds), dtype="float32"))

    def speak(f, text: str, tail_pause: float) -> None:
        for arr in engine.speak(text):
            f.write(arr)
            silence(f, 0.12)
            if should_stop():
                raise StopRequested
        silence(f, max(0.0, tail_pause - 0.12))

    def sentence(text: str) -> str:
        return text if text.endswith((".", "?", "!", "…")) else text + "."

    total = max(1, sum(len(p.text) for p in paras))
    done = 0
    with sf.SoundFile(str(wav_path), "w", SAMPLE_RATE, 1, "FLOAT") as f:
        silence(f, 0.5)
        for i, line in enumerate(chapter.intro):
            speak(f, sentence(line), 1.3 if i == len(chapter.intro) - 1 else 0.9)
        for p in paras:
            if p.kind == "heading":
                silence(f, 0.3)
                speak(f, sentence(p.text), 0.9)
            else:
                speak(f, p.text, 0.6)
            done += len(p.text)
            on_progress(done / total)
        silence(f, 0.8)


def tag_mp3(mp3_path: Path, book: Book, chapter: Chapter, total: int) -> None:
    from mutagen.id3 import APIC, ID3, TALB, TCON, TIT2, TPE1, TPE2, TRCK, ID3NoHeaderError

    try:
        tags = ID3(str(mp3_path))
    except ID3NoHeaderError:
        tags = ID3()
    tags.add(TIT2(encoding=3, text=chapter.title))
    tags.add(TALB(encoding=3, text=book.title))
    tags.add(TPE1(encoding=3, text=book.author))
    tags.add(TPE2(encoding=3, text=book.author))
    tags.add(TRCK(encoding=3, text=f"{chapter.index}/{total}"))
    tags.add(TCON(encoding=3, text="Audiobook"))
    if book.cover:
        tags.add(APIC(encoding=3, mime=book.cover_mime, type=3, desc="Cover", data=book.cover))
    tags.save(str(mp3_path), v2_version=3)  # ID3v2.3: best understood by iPhone and players


def preview_paras(chapter: Chapter, limit: int = 1200) -> list[Para]:
    out, n = [], 0
    for p in chapter.paras:
        out.append(p)
        n += len(p.text)
        if n >= limit:
            break
    return out


def fmt_minutes(seconds: float) -> str:
    return "under a minute" if seconds < 60 else f"~{round(seconds / 60)} min"


def parse_only(spec: str | None) -> set[int] | None:
    if not spec:
        return None
    out: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            out.update(range(int(a), int(b) + 1))
        elif part:
            out.add(int(part))
    return out


def file_name(c: Chapter, width: int) -> str:
    return f"{c.index:0{width}d}_{slugify(c.file_title)}.mp3"


_ENGINES: dict = {}


def get_engine(lang_code: str, voice: str, speed: float):
    """The voice is loaded once and then reused (audiobooks.py converts book after book in one session)."""
    from .engines import make_engine

    key = (lang_code, voice, speed)
    if key not in _ENGINES:
        _ENGINES[key] = make_engine(lang_code, voice, speed)
    return _ENGINES[key]


def output_dir(book: Book, opts) -> Path:
    return Path(opts.out).expanduser() / safe_dirname(book.title)


def run(book: Book, opts, voice: str, reporter: ConsoleReporter | None = None) -> int:
    rep = reporter or ConsoleReporter()
    lang = language(book.lang)
    out_dir = output_dir(book, opts)
    if opts.preview:
        out_dir = out_dir / "_preview"
    out_dir.mkdir(parents=True, exist_ok=True)
    log = Log(out_dir / "_convert.log")
    rep.attach(log, out_dir)
    chapters = book.chapters
    total = len(chapters)
    width = max(2, len(str(total)))

    manifest_path = out_dir / "_book.json"
    if not opts.preview:
        if manifest_path.exists():
            old = json.loads(manifest_path.read_text(encoding="utf-8"))
            if old.get("voice") != voice and not opts.force:
                rep.stage(f"This folder already has chapters voiced by {old.get('voice')}. To re-voice them with {voice}, add --force.")
                return 2
        manifest_path.write_text(
            json.dumps(
                {"title": book.title, "author": book.author, "lang": book.lang, "voice": voice, "speed": opts.speed,
                 "chapters": [{"index": c.index, "title": c.title, "file": file_name(c, width), "chars": c.chars} for c in chapters]},
                ensure_ascii=False, indent=2,
            ),
            encoding="utf-8",
        )

    only = parse_only(opts.only)
    if opts.preview and not only:
        only = {1}
    todo = [c for c in chapters if only is None or c.index in only]
    if not todo:
        rep.stage("No chapters to voice (check --only).")
        return 2

    def paras_of(c: Chapter) -> list[Para]:
        return preview_paras(c) if opts.preview else c.paras

    remaining = sum(sum(len(p.text) for p in paras_of(c)) for c in todo)
    rep.begin(remaining, len(todo))
    rep.stage(f"Loading voice {voice}...")
    engine = get_engine(book.lang, voice, opts.speed)
    rep.stage(f"Engine: {engine.name} ({engine.device}). Output folder: {out_dir}")

    import shutil

    for stale in out_dir.glob("audiobook_*"):  # leftovers of an interrupted run
        if stale.is_dir():
            shutil.rmtree(stale, ignore_errors=True)
    work = Path(tempfile.mkdtemp(prefix="audiobook_", dir=out_dir))
    errors: list[str] = []
    done_chars = 0
    synth_seconds = 0.0
    started_all = time.time()
    stopped = False

    for pos, c in enumerate(todo, 1):
        name = file_name(c, width)
        mp3_path = out_dir / (f"preview_{name}" if opts.preview else name)
        paras = paras_of(c)
        chars = sum(len(p.text) for p in paras)

        if rep.should_stop():
            stopped = True
            break
        if mp3_path.exists() and not opts.force and not opts.preview:
            rep.chapter_skipped(pos, len(todo), c, chars)
            remaining -= chars
            continue

        estimated = synth_seconds <= 0
        rate = lang.CHARS_PER_SECOND * lang.SPEEDUP_GUESS if estimated else done_chars / synth_seconds
        rep.chapter_start(pos, len(todo), c, chars, remaining / rate, estimated)

        t0 = time.time()
        wav_path = work / "chapter.wav"
        tmp_mp3 = work / "chapter.mp3"
        try:
            write_chapter_wav(engine, c, paras, wav_path, rep.progress, rep.should_stop)
            rep.saving()
            encode_mp3(wav_path, tmp_mp3)
            tag_mp3(tmp_mp3, book, c, total)
            tmp_mp3.replace(mp3_path)  # the file appears under its real name only once it is complete
        except StopRequested:
            stopped = True
            break
        except Exception as exc:  # one bad chapter must not stop the whole book
            rep.chapter_failed(c, exc)
            errors.append(c.title)
            remaining -= chars
            continue
        finally:
            for p in (wav_path, tmp_mp3):
                if p.exists():
                    p.unlink()

        took = time.time() - t0
        done_chars += chars
        synth_seconds += took
        remaining -= chars
        rep.chapter_done(c, mp3_path, took)
        try:
            engine.cleanup()
        except Exception:
            pass

    try:
        work.rmdir()
    except OSError:
        pass

    if stopped:
        rep.stage("Stopped. Finished chapters are saved; the next run continues from the first unfinished one.")
        return 3
    rep.stage(f"Done in {fmt_minutes(time.time() - started_all)}. Folder: {out_dir}")
    if errors:
        rep.stage(f"Chapters that failed: {len(errors)}: {', '.join(errors)}. Details in {out_dir / '_convert.log'}")
        return 1
    return 0
