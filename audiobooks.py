#!/usr/bin/env python3
"""Audiobooks — terminal app. Book (EPUB / FB2 / PDF) -> one MP3 per chapter, all on this Mac.

Start: double-click «Audiobooks.command» (or `uv run python audiobooks.py`).
No server, no ports, no internet: everything happens in this Terminal window.

Flow: book -> language -> where to save -> which chapters -> confirm -> voicing.
Keys, one per action: Enter = accept / confirm, `..` = back one step, q = quit / cancel / stop.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import select
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import warnings
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
warnings.filterwarnings("ignore")  # технические предупреждения библиотек не показываем
logging.disable(logging.WARNING)

from audiobook import lang_en, lang_ru  # noqa: E402
from audiobook.pipeline import (  # noqa: E402
    ConsoleReporter,
    Log,
    estimate_minutes,
    file_name,
    language,
    output_dir,
    parse_only,
    prepare,
    run,
)
from audiobook.readers import SUPPORTED, read_book  # noqa: E402

DEFAULT_OUT = HERE / "output"
SETTINGS = HERE / ".settings.json"  # запоминаем последнюю папку для результатов
VOICES = {"en": lang_en.DEFAULT_VOICE, "ru": lang_ru.DEFAULT_VOICE}
VOICE_NAMES = {"af_bella": "Bella", "eugene": "Eugene"}
LANG_NAMES = {"en": "English", "ru": "Russian"}

TTY = sys.stdout.isatty()
BOLD, DIM, GREEN, YELLOW, RED, CYAN, RESET = (
    ("\033[1m", "\033[2m", "\033[32m", "\033[33m", "\033[31m", "\033[36m", "\033[0m") if TTY else ("",) * 7
)


# ----------------------------------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------------------------------


def flush_keys() -> None:
    """Выбросить нажатия, сделанные до вопроса (например, во время озвучки), чтобы они не ответили за тебя."""
    if sys.stdin.isatty():
        import termios

        try:
            termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
        except termios.error:
            pass


def ask(prompt: str) -> str:
    flush_keys()
    try:
        return input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        print("\nBye!")
        sys.exit(0)


def key_label(key: str) -> str:
    return "Enter" if key == "" else key


def option(key: str, text: str) -> None:
    """Одна строка меню: клавиша и что она делает."""
    print(f"   {BOLD}{key_label(key):<6}{RESET} {text}")


def wrong_key(keys: list[str]) -> None:
    print(f"   {YELLOW}Type one of:{RESET}  " + "  ".join(f"{BOLD}{key_label(k)}{RESET}" for k in keys))


def choose(options: list[tuple[str, str]]) -> str:
    """Показать варианты (клавиша, описание) и ждать ровно одну из этих клавиш. Пустая клавиша = Enter."""
    for key, text in options:
        option(key, text)
    keys = [k for k, _ in options]
    while True:
        ans = ask("   > ")
        if ans in keys:
            return ans
        wrong_key(keys)


def minutes(m: float) -> str:
    if m < 1:
        return "under a minute"
    if m < 90:
        return f"{round(m)} min"
    return f"{m / 60:.1f} h"


def short(path: Path) -> str:
    """~/… вместо длинного /Users/имя/…"""
    s = str(path)
    home = str(Path.home())
    return "~" + s[len(home):] if s.startswith(home) else s


def parse_path(raw: str) -> Path:
    try:  # Terminal вставляет перетащенный путь с «\ » вместо пробелов или в кавычках
        raw = shlex.split(raw)[0]
    except (ValueError, IndexError):
        raw = raw.strip("'\"")
    return Path(raw).expanduser()


def settings() -> dict:
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(**kw) -> None:
    data = settings()
    data.update(kw)
    try:
        SETTINGS.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


QUIET_TEST = os.environ.get("AUDIOBOOKS_TEST") == "1"  # только для автотестов: не открывать окна Finder


def reveal(path: Path, select_file: bool = False) -> None:
    """Показать папку (или выделить файл) в Finder."""
    if not QUIET_TEST:
        subprocess.run(["open", "-R", str(path)] if select_file else ["open", str(path)], check=False)


def osascript(script: str) -> str | None:
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def make_opts(lang: str, back: bool, out: Path, only: str | None = None) -> argparse.Namespace:
    return argparse.Namespace(
        lang=lang, title=None, author=None, voice=None, speed=1.0, out=str(out), start_at="intro",
        max_chars=50000, include_front_matter=False, include_back_matter=back, plan=False,
        preview=False, only=only, force=False,
    )


BACK = "back"  # ответ «вернуться на шаг назад»
_BOOKS: dict = {}  # уже прочитанные варианты книги: назад-вперёд не перечитывает файл


def load(path: Path, lang: str, back: bool):
    key = (str(path), lang, back)
    if key not in _BOOKS:
        if TTY:
            print(f"{DIM}Reading the book…{RESET}", end="\r", flush=True)
        book = read_book(path, make_opts(lang, back, DEFAULT_OUT))
        prepare(book)
        if TTY:
            print("\r\033[K", end="")
        _BOOKS[key] = book
    return _BOOKS[key]


def extras_of(book) -> list[str]:
    """Служебные разделы в конце, которые можно добавить по желанию."""
    return [s["value"] for s in book.skipped if s["where"] == "end" and s["kind"] == "section"]


def selected(book, only: str | None) -> list:
    picked = parse_only(only)
    return [c for c in book.chapters if picked is None or c.index in picked]


def installed_languages() -> list[str]:
    """Голоса, которые установлены (их выбирают при установке: ./install.sh или audiobooks --add-language)."""
    from importlib import metadata

    def has(package: str) -> bool:  # по записи об установке: оставшаяся папка с моделью — не в счёт
        try:
            metadata.version(package)
            return True
        except metadata.PackageNotFoundError:
            return False

    return [lang for lang, package in (("en", "kokoro"), ("ru", "silero")) if has(package)]


def is_back(ans: str) -> bool:
    return ans.strip() == ".."


def back_hint() -> None:
    option("..", f"{DIM}back to the previous step{RESET}")


# ----------------------------------------------------------------------------------------------
# Steps 1-5: book, language, folder, chapters, confirm. From step 2 on, «b» goes one step back.
# ----------------------------------------------------------------------------------------------


def step_book() -> Path | None:
    """Путь к книге или None, если пользователь решил выйти (q)."""
    print(f"\n{BOLD}1. Book{RESET}")
    print("   Drag the book file (EPUB, FB2 or PDF) into this window and press Enter,")
    print("   or press Enter to choose it in Finder.")
    option("q", f"{DIM}quit{RESET}")
    while True:
        raw = ask("   > ")
        if raw == "q":
            return None
        if raw:
            path = parse_path(raw)
        else:
            picked = osascript('POSIX path of (choose file with prompt "Choose a book (EPUB, FB2 or PDF)" '
                               "default location (path to downloads folder))")
            if not picked:
                print("   No file chosen.")
                continue
            path = Path(picked)
        if not path.exists():
            print(f"   {RED}Can't find this file:{RESET} {path}")
            continue
        if path.suffix.lower() not in SUPPORTED:
            print(f"   {RED}This format isn't supported.{RESET} Use EPUB, FB2 or PDF.")
            continue
        return path


def step_language(path: Path):
    book = load(path, "auto", False)
    print(f"   {GREEN}✓{RESET} {BOLD}{book.title}{RESET} — {book.author}")
    detected = book.lang
    letters = {"en": "e", "ru": "r"}
    available = installed_languages()
    if not available:
        raise SystemExit("No voices are installed. Run ./install.sh in the audiobook-tool folder.")
    default = detected if detected in available else available[0]
    order = [default] + [c for c in available if c != default]  # найденный язык первым, на Enter
    keys = {("" if code == default else letters[code]): code for code in order}
    print(f"\n{BOLD}2. Language{RESET} {DIM}— the book looks {LANG_NAMES[detected]}{RESET}")
    if detected not in available:
        print(f"   {YELLOW}The {LANG_NAMES[detected]} voice isn't installed.{RESET} "
              f"Add it with: {BOLD}audiobooks --add-language {detected}{RESET}")
    ans = choose([(k, f"{LANG_NAMES[c]}  {DIM}(voice {VOICE_NAMES.get(VOICES[c])}){RESET}") for k, c in keys.items()]
                 + [("..", f"{DIM}back to the previous step{RESET}")])
    if is_back(ans):
        return BACK
    book = load(path, keys[ans], False)
    print(f"   {GREEN}✓{RESET} {LANG_NAMES[book.lang]}")
    return book


def step_folder(book):
    last = Path(settings().get("out") or DEFAULT_OUT)
    print(f"\n{BOLD}3. Where to save{RESET} {DIM}— a folder named after the book is created inside{RESET}")
    option("", short(last))
    option("f", f"choose another folder in Finder  {DIM}(or drag a folder into this window){RESET}")
    back_hint()
    while True:
        raw = ask("   > ")
        if is_back(raw):
            return BACK
        if not raw:
            folder = last
        elif raw == "f":
            picked = osascript('POSIX path of (choose folder with prompt "Where to save the audiobook?")')
            if not picked:
                print("   No folder chosen.")
                continue
            folder = Path(picked)
        else:
            folder = parse_path(raw)
        if folder.exists() and not folder.is_dir():
            print(f"   {RED}That's a file, not a folder.{RESET} Try again.")
            continue
        if not folder.exists():
            print(f"   {short(folder)} doesn't exist.")
            if choose([("", "create it when voicing starts"), ("..", "choose another folder")]) == "..":
                print(f"   Drag a folder here, press Enter for {short(last)}, or type f.")
                continue
        target = output_dir(book, make_opts(book.lang, False, folder))
        note = f" {DIM}(will be created){RESET}" if not folder.exists() else ""
        print(f"   {GREEN}✓{RESET} {short(target)}{note}")
        return folder


def step_chapters(path: Path, book):
    """(книга, выбор глав или None = все) или BACK."""
    lang = book.lang
    extras = extras_of(book)
    full = load(path, lang, True) if extras else book
    hours = minutes(estimate_minutes(sum(c.chars for c in book.chapters), lang))
    while True:
        print(f"\n{BOLD}4. What to voice{RESET}")
        if any(s["where"] == "start" for s in book.skipped):
            print(f"   {DIM}Always skipped at the start: cover, title page, contents, copyright, dedication.{RESET}")
        menu = [("", f"the whole book — {len(book.chapters)} files, ≈ {hours} of audio")]
        if extras:
            names = ", ".join(extras[:4]) + ("…" if len(extras) > 4 else "")
            full_hours = minutes(estimate_minutes(sum(c.chars for c in full.chapters), lang))
            menu.append(("e", f"the whole book + extras ({names}) — {len(full.chapters)} files, ≈ {full_hours}"))
        menu += [("c", "choose chapters"), ("..", f"{DIM}back to the previous step{RESET}")]
        ans = choose(menu)
        if is_back(ans):
            return BACK
        if ans == "":
            print(f"   {GREEN}✓{RESET} The whole book")
            return book, None
        if ans == "e":
            print(f"   {GREEN}✓{RESET} The whole book + extras")
            return full, None
        picked = choose_chapters(full)
        if picked is not BACK:
            return picked
        # «..» в списке глав: снова показываем меню шага 4


def choose_chapters(book):
    print()
    for c in book.chapters:
        where = f"  {DIM}pp. {c.where}{RESET}" if c.where else ""
        print(f"   {c.index:>3}. {c.title}{where}  {DIM}{minutes(estimate_minutes(c.chars, book.lang))}{RESET}")
    print(f"\n   Type the chapter numbers, e.g. {BOLD}1-3, 5{RESET}")
    option("", "all of them")
    back_hint()
    while True:
        raw = ask("   > ").replace(" ", "")
        if is_back(raw):
            return BACK
        if not raw:
            return book, None
        try:
            picked = parse_only(raw) or set()
        except ValueError:
            picked = set()
        valid = {c.index for c in book.chapters}
        if picked and picked <= valid:
            print(f"   {GREEN}✓{RESET} {len(picked)} chapter(s): {raw}")
            return book, raw
        print(f"   {YELLOW}Use numbers from 1 to {len(book.chapters)}, like 1-3, 5.{RESET}")


def step_confirm(book, folder: Path, only: str | None, auto: bool = False) -> str:
    """«start», «back» или «cancel». auto=True (флаг --yes): не спрашивать, сразу начинать."""
    opts = make_opts(book.lang, False, folder, only)
    out = output_dir(book, opts)
    width = max(2, len(str(len(book.chapters))))
    chosen = selected(book, only)
    todo = [c for c in chosen if not (out / file_name(c, width)).exists()]
    audio = estimate_minutes(sum(c.chars for c in chosen), book.lang)
    work = estimate_minutes(sum(c.chars for c in todo), book.lang) / language(book.lang).SPEEDUP_GUESS

    print(f"\n{BOLD}5. Ready{RESET}")
    print(f"   Book:      {book.title} — {book.author}")
    print(f"   Voice:     {VOICE_NAMES.get(VOICES[book.lang])} ({LANG_NAMES[book.lang]})")
    print(f"   Chapters:  {len(chosen)} {'(all)' if only is None else f'({only})'} — ≈ {minutes(audio)} of audio")
    print(f"   Save to:   {short(out)}")
    if todo and len(todo) < len(chosen):
        print(f"   {GREEN}Already done: {len(chosen) - len(todo)} of them — they'll be skipped.{RESET}")
    if not todo:
        print(f"   {GREEN}Everything you chose is already done.{RESET}")
        reveal(out)
        if auto:
            return "cancel"
        print()
        return BACK if choose([("", "finish"), ("..", "back — choose other chapters")]) == ".." else "cancel"
    print(f"   Time:      {'' if work < 1 else '≈ '}{minutes(work)}")
    if auto:
        return "start"
    print()
    ans = choose([("", "start"), ("..", f"{DIM}back to the previous step{RESET}"), ("q", "cancel")])
    return {"": "start", "..": BACK, "q": "cancel"}[ans]


# ----------------------------------------------------------------------------------------------
# Step 6: voicing, with a live progress bar and q to stop
# ----------------------------------------------------------------------------------------------


class KeyWatcher:
    """Слушает клавиатуру во время озвучки: q — остановиться. Enter нажимать не нужно."""

    def __init__(self, on_stop) -> None:
        self.on_stop = on_stop
        self.fd = None

    def __enter__(self):
        if not sys.stdin.isatty():
            return self
        import termios
        import tty

        self.fd = sys.stdin.fileno()
        self.old = termios.tcgetattr(self.fd)
        tty.setcbreak(self.fd)  # клавиши приходят сразу и не печатаются на экране
        self.alive = True
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()
        return self

    def _loop(self) -> None:
        while self.alive:
            ready, _, _ = select.select([self.fd], [], [], 0.2)
            if not ready:
                continue
            if os.read(self.fd, 1) == b"q":
                self.on_stop()

    def __exit__(self, *exc) -> None:
        if self.fd is None:
            return
        import termios

        self.alive = False
        self.thread.join(1)
        termios.tcsetattr(self.fd, termios.TCSAFLUSH, self.old)


class LiveReporter(ConsoleReporter):
    """Строка на каждую главу, под ней живой прогресс-бар и подсказка «q — стоп»."""

    def __init__(self) -> None:
        super().__init__()
        self.stop = False
        self.created: list[Path] = []  # MP3, сделанные в этом запуске
        self.opened = False
        self.last_stage = ""
        self.count = 0
        self.pos = 0
        self.frac = 0.0
        self.phase = ""
        self.eta = 0.0
        self.eta_at = 0.0
        self.estimated = True
        self.skipped = 0
        self.in_progress = False  # идёт ли сейчас глава (для сообщения при остановке)
        self.live = False
        self._drawn = 0.0
        self._lock = threading.RLock()

    def request_stop(self) -> None:
        if not self.stop:
            self.stop = True
            self.draw(force=True)

    # --- events from the converter ---
    def attach(self, log: Log, out_dir: Path) -> None:
        self.log = lambda msg, console=True: log(msg, console=False)  # подробности — в _convert.log

    def begin(self, total_chars: int, count: int) -> None:
        super().begin(total_chars, count)
        self.count = count

    def stage(self, msg: str) -> None:
        self.last_stage = msg
        self.log(msg)

    def chapter_skipped(self, pos, count, chapter, chars) -> None:
        super().chapter_skipped(pos, count, chapter, chars)
        self.skipped += 1

    def chapter_start(self, pos, count, chapter, chars, eta, estimated) -> None:
        super().chapter_start(pos, count, chapter, chars, eta, estimated)
        if self.skipped:
            self.say(f"{DIM}✓ {self.skipped} chapter(s) already done — skipping them{RESET}")
            self.skipped = 0
        self.pos, self.frac, self.phase = pos, 0.0, "voicing"
        self.in_progress = True
        self.eta, self.eta_at, self.estimated = eta, time.time(), estimated
        self.say(f"{CYAN}▶{RESET} {BOLD}Chapter {pos} of {count}:{RESET} {chapter.title}")
        self.draw(force=True)

    def progress(self, frac: float) -> None:
        self.frac = frac
        self.draw()

    def saving(self) -> None:
        self.frac, self.phase = 1.0, "saving MP3…"
        self.draw(force=True)

    def chapter_done(self, chapter, path: Path, took: float) -> None:
        super().chapter_done(chapter, path, took)
        self.in_progress = False
        self.created.append(path)
        self.say(f"  {GREEN}✓ Saved{RESET} {path.name}  {DIM}({minutes(took / 60)}){RESET}")
        if not self.opened:  # первый готовый файл: сразу показываем его в Finder, можно слушать
            self.opened = True
            reveal(path, select_file=True)
            self.say(f"  {DIM}Opened in Finder — you can listen while the rest is being voiced.{RESET}")

    def chapter_failed(self, chapter, exc) -> None:
        super().chapter_failed(chapter, exc)
        self.in_progress = False
        self.say(f"  {RED}✗ Failed, skipped{RESET} {DIM}(details in _convert.log){RESET}")

    def should_stop(self) -> bool:
        return self.stop

    # --- drawing: one line per event, plus two live lines (bar + hint) at the bottom ---
    def _clear_live(self) -> None:
        if TTY and self.live:
            sys.stdout.write("\r\033[K\033[1A\r\033[K")  # стереть подсказку и строку с баром
            self.live = False

    def say(self, text: str) -> None:
        with self._lock:
            self._clear_live()
            print(text, flush=True)

    def draw(self, force: bool = False) -> None:
        if not TTY or (not force and time.time() - self._drawn < 0.2):
            return
        with self._lock:
            self._drawn = time.time()
            width = shutil.get_terminal_size((80, 20)).columns
            bar_w = max(10, min(30, width - 50))
            filled = int(bar_w * self.frac)
            bar = "█" * filled + "░" * (bar_w - filled)
            left = max(0.0, self.eta - (time.time() - self.eta_at)) / 60
            book_eta = "almost done" if left < 1 else f"~{minutes(left)} left in total" + (" (estimate)" if self.estimated else "")
            line = f"  {bar} {round(self.frac * 100):3d}%  {self.phase}  {DIM}· {book_eta}{RESET}"
            hint = (f"  {YELLOW}Stopping after the current sentence…{RESET}" if self.stop
                    else f"  {DIM}Press {RESET}{BOLD}q{RESET}{DIM} to stop{RESET}")
            if self.live:
                sys.stdout.write("\r\033[K\033[1A\r\033[K")
            sys.stdout.write(line + "\n" + hint)
            sys.stdout.flush()
            self.live = True

    def finish(self) -> None:
        with self._lock:
            self._clear_live()
            sys.stdout.flush()


APP_FILES = {"_book.json", "_convert.log", ".DS_Store"}  # служебные файлы, которые создаёт само приложение


def remove_if_no_audio(out: Path) -> bool:
    """Если в папке книги не осталось ни одного MP3 и в ней только наши служебные файлы — удаляем папку целиком.
    Чужие файлы (что-то, что пользователь положил туда сам) — повод папку не трогать."""
    if not out.is_dir() or any(out.glob("*.mp3")):
        return False
    for item in out.iterdir():
        ours = item.name in APP_FILES or (item.is_dir() and (item.name == "_preview" or item.name.startswith("audiobook_")))
        if not ours:
            return False
    shutil.rmtree(out, ignore_errors=True)
    return not out.exists()


def step_voice(book, folder: Path, only: str | None, remember: bool = False) -> int:
    """Озвучка. Возвращает код: 0 — готово, 1 — часть глав с ошибкой, 2 — не удалось начать, 130 — остановлено."""
    opts = make_opts(book.lang, False, folder, only)
    out = output_dir(book, opts)
    rep = LiveReporter()

    # Какие папки появятся из-за этого запуска (папка книги и, может быть, выбранная папка с родителями).
    # Если потом всё удалить, их тоже убираем — файловая система остаётся как была до старта.
    new_dirs: list[Path] = []
    d = out
    while not d.exists():
        new_dirs.append(d)
        d = d.parent
    prev_out = settings().get("out")
    if remember:
        save_settings(out=str(folder))

    def undo_folders() -> list[Path]:
        """Убрать папки, созданные этим запуском, если в них ничего не осталось. Возвращает удалённые."""
        if out not in new_dirs or not remove_if_no_audio(out):
            return []
        removed = [out]
        for extra in new_dirs[1:]:  # от самой глубокой к верхней; rmdir удаляет только пустые
            try:
                extra.rmdir()
            except OSError:
                break
            removed.append(extra)
        if remember and not folder.exists():  # запомненная «последняя папка» исчезла — возвращаем прежнюю
            save_settings(out=prev_out)
        return removed

    def report_removed(removed: list[Path]) -> None:
        for r in removed:
            print(f"  {DIM}removed folder {short(r)}{RESET}")

    def on_ctrl_c(_sig, _frame):
        if rep.stop:
            raise KeyboardInterrupt
        rep.request_stop()

    print(f"\n{BOLD}6. Voicing{RESET}  {DIM}(loading the voice… press q to stop at any time){RESET}")
    old = signal.signal(signal.SIGINT, on_ctrl_c)
    started = time.time()
    try:
        with KeyWatcher(rep.request_stop):
            code = run(book, opts, VOICES[book.lang], rep)
    finally:
        rep.finish()
        signal.signal(signal.SIGINT, old)
    took = minutes((time.time() - started) / 60)

    if code == 2:
        print(f"{RED}Couldn't start:{RESET} {rep.last_stage}")
        report_removed(undo_folders())
        return 2
    if code == 3:
        print(f"\n{YELLOW}■ Stopped after {took}.{RESET}"
              + (" The chapter in progress was discarded." if rep.in_progress else ""))
        if not rep.created:
            print("Nothing was finished in this run.")
            removed = undo_folders()
            if removed:
                print("✓ Removed the folders this run created — everything is as it was before.")
                report_removed(removed)
            return 130
        n = len(rep.created)
        print(f"{n} file(s) were finished in this run.")
        if choose([("", "keep them"), ("d", "delete them")]) == "":
            print(f"{GREEN}✓ Kept {n} file(s).{RESET} Next time you open this book, it continues from where you stopped.")
        else:
            for p in rep.created:
                p.unlink(missing_ok=True)
            removed = undo_folders()
            if removed:
                print(f"✓ Deleted {n} file(s) and the folders this run created — everything is as it was before.")
                report_removed(removed)
            else:
                left = len(list(out.glob("*.mp3")))
                print(f"✓ Deleted {n} file(s) made in this run. {left} file(s) from earlier runs stay in {short(out)}")
        return 130

    ready = len(list(out.glob("*.mp3")))
    print(f"\n{GREEN}{BOLD}✓ Done in {took}.{RESET} {ready} file(s) in {short(out)}")
    if code == 1:
        print(f"{YELLOW}Some chapters failed — details in {short(out / '_convert.log')}{RESET}")
    reveal(out)
    return code


# ----------------------------------------------------------------------------------------------


def preset_folder(raw: str) -> Path:
    folder = parse_path(raw)
    if folder.exists() and not folder.is_dir():
        raise SystemExit(f"audiobooks: --out {raw}: that's a file, not a folder")
    return folder  # папка создаётся только когда начнётся озвучка


def preset_chapters(book, spec: str) -> str | None:
    """«all» -> None (вся книга); «1-3,5» -> проверенная строка."""
    spec = spec.replace(" ", "")
    if spec.lower() == "all":
        return None
    try:
        picked = parse_only(spec) or set()
    except ValueError:
        picked = set()
    if not picked or not picked <= {c.index for c in book.chapters}:
        raise SystemExit(f"audiobooks: --chapters {spec}: use numbers from 1 to {len(book.chapters)} "
                         f"(see them with --list)")
    return spec


def wizard(preset: argparse.Namespace | None = None) -> str | int:
    """Шаги 1-6 для одной книги. Ответы из параметров командной строки пропускают свои шаги
    (но если вернуться к такому шагу через «..», он спросит как обычно).
    Возвращает «quit», «cancel» или код завершения озвучки."""
    pre = vars(preset).copy() if preset else {}
    step, path = (2, Path(pre["book"]).expanduser()) if pre.get("book") else (1, None)
    book = folder = chosen_book = only = None
    remember = False  # запомнить папку как «последнюю» (только если выбрана на шаге 3, не через --out)
    while True:
        if step == 1:
            path = step_book()
            if path is None:
                return "quit"
            step = 2
        elif step == 2:
            if pre.get("lang"):
                lang = pre.pop("lang")
                if lang not in installed_languages():
                    raise SystemExit(f"audiobooks: the {LANG_NAMES[lang]} voice isn't installed. "
                                     f"Add it with: audiobooks --add-language {lang}")
                book = load(path, lang, False)
                print(f"   {GREEN}✓{RESET} {BOLD}{book.title}{RESET} — {book.author}")
                print(f"\n{BOLD}2. Language{RESET}  {GREEN}✓{RESET} {LANG_NAMES[book.lang]} {DIM}(--lang){RESET}")
            else:
                r = step_language(path)
                if r is BACK:
                    step = 1
                    continue
                book = r
            if not book.chapters:
                print(f"   {RED}Couldn't find any chapters in this book.{RESET} Choose another one.")
                step = 1
                continue
            step = 3
        elif step == 3:
            if pre.get("out"):
                folder = preset_folder(pre.pop("out"))
                target = output_dir(book, make_opts(book.lang, False, folder))
                note = " will be created" if not folder.exists() else ""
                print(f"\n{BOLD}3. Where to save{RESET}  {GREEN}✓{RESET} {short(target)} {DIM}(--out{note}){RESET}")
                remember = False
                step = 4
                continue
            r = step_folder(book)
            step = 2 if r is BACK else 4
            if r is not BACK:
                folder, remember = r, True
        elif step == 4:
            if pre.get("chapters") or pre.get("extras"):
                extras_wanted = pre.pop("extras", False)
                given = pre.pop("chapters", None)
                spec = given or "all"
                extras = extras_of(book)
                chosen_book = load(path, book.lang, True) if extras_wanted and extras else book
                only = preset_chapters(chosen_book, spec)
                what = "the whole book" if only is None else f"chapters {only}"
                if extras_wanted:
                    what += " + extras" if extras else f" {DIM}(this book has no extras){RESET}"
                flags = " ".join(f for f, used in (("--chapters", given), ("--extras", extras_wanted)) if used)
                print(f"\n{BOLD}4. What to voice{RESET}  {GREEN}✓{RESET} {what} {DIM}({flags}){RESET}")
                step = 5
                continue
            r = step_chapters(path, book)
            if r is BACK:
                step = 3
                continue
            chosen_book, only = r
            step = 5
        elif step == 5:
            r = step_confirm(chosen_book, folder, only, auto=bool(pre.pop("yes", False)))
            if r is BACK:
                step = 4
            elif r == "start":
                return step_voice(chosen_book, folder, only, remember)
            else:
                print("Cancelled.")
                return "cancel"


def list_chapters(path: Path, lang: str | None, extras: bool) -> None:
    book = load(path, lang or "auto", False)
    if extras:
        book = load(path, book.lang, True)
    print(f"{BOLD}{book.title}{RESET} — {book.author}  {DIM}({LANG_NAMES[book.lang]}){RESET}")
    for c in book.chapters:
        where = f"  {DIM}pp. {c.where}{RESET}" if c.where else ""
        print(f"  {c.index:>3}. {c.title}{where}  {DIM}{minutes(estimate_minutes(c.chars, book.lang))}{RESET}")
    if not extras and extras_of(book):
        print(f"{DIM}Extras not shown ({', '.join(extras_of(book))}); add --extras to include them.{RESET}")


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="audiobooks",
        description="Turn a book (EPUB, FB2, PDF) into MP3 files, one per chapter. Everything runs on this Mac.\n"
                    "Every option skips its own question; anything you leave out is asked interactively.",
        epilog="examples:\n"
               "  audiobooks                                   ask everything step by step\n"
               "  audiobooks book.epub                         start with this book\n"
               "  audiobooks book.epub --list                  show chapter numbers and exit\n"
               "  audiobooks book.epub --lang ru --out ~/Books --chapters 1-3 --yes\n"
               "  audiobooks --add-language ru                  install the Russian voice\n"
               "\nkeys while it runs: Enter = accept · .. = back one step · q = quit / cancel / stop voicing",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("book", nargs="?", help="the book file (EPUB, FB2 or PDF)")
    ap.add_argument("--lang", choices=["en", "ru"], help="language of the book (default: detected)")
    ap.add_argument("--out", metavar="FOLDER", help="where to save; a folder named after the book is created inside")
    ap.add_argument("--chapters", metavar="LIST", help='which chapters: "1-3,5" or "all"')
    ap.add_argument("--extras", action="store_true", help="also voice back matter (appendix, acknowledgments, notes…)")
    ap.add_argument("--yes", "-y", action="store_true", help="start without the final confirmation")
    ap.add_argument("--list", action="store_true", help="print the chapter list with numbers and exit")
    ap.add_argument("--add-language", choices=["en", "ru"], metavar="en|ru",
                    help="install another voice (English or Russian) and exit")
    args = ap.parse_args()
    if args.book:
        p = Path(args.book).expanduser()
        if not p.exists():
            ap.error(f"can't find {args.book}")
        if p.suffix.lower() not in SUPPORTED:
            ap.error(f"{args.book}: unsupported format (use EPUB, FB2 or PDF)")
    elif args.list:
        ap.error("--list needs a book")
    return args


def main() -> int:
    args = parse_args()
    if args.add_language:
        return subprocess.run(["bash", str(HERE / "install.sh"), "--add", args.add_language]).returncode
    if args.list:
        list_chapters(Path(args.book).expanduser(), args.lang, args.extras)
        return 0
    print(f"{BOLD}Audiobooks{RESET} {DIM}— book → MP3 by chapter, right on this Mac{RESET}")

    if args.book:  # запуск с книгой в командной строке: одна книга и выход, как у обычной команды
        if args.chapters:  # проверяем номера глав сразу, до любых вопросов и папок
            book = load(Path(args.book).expanduser(), args.lang or "auto", False)
            if args.extras and extras_of(book):
                book = load(Path(args.book).expanduser(), book.lang, True)
            preset_chapters(book, args.chapters)
        try:
            result = wizard(args)
        except KeyboardInterrupt:
            print("\nCancelled.")
            return 130
        return result if isinstance(result, int) else 0

    while True:  # без книги (двойной клик или просто «audiobooks»): книга за книгой
        _BOOKS.clear()
        try:
            result = wizard()
        except KeyboardInterrupt:
            print("\nCancelled.")
            result = "cancel"
        except Exception as exc:
            print(f"{RED}Something went wrong:{RESET} {exc}")
            result = "cancel"
        if result == "quit":
            print("Bye! You can close this window.")
            return 0
        print(f"\n{DIM}{'─' * 40}{RESET}")
        if choose([("", "convert another book"), ("q", "quit")]) == "q":
            print("Bye! You can close this window.")
            return 0


if __name__ == "__main__":
    sys.exit(main())
