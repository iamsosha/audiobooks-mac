# Audiobooks

> [!IMPORTANT]
> This project uses open source voice models, not for commercial use.

Turn an e-book into an audiobook: one MP3 per chapter, ready for iPhone. Everything runs on your Mac — no cloud, no subscriptions, no internet after installation.

- **Formats:** EPUB, FB2, PDF
- **Languages:** English (voice Bella, [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M)) and Russian (voice Eugene, [Silero](https://github.com/snakers4/silero-models)) — install one or both
- **Output:** a folder named after the book with `01_…mp3`, `02_…mp3`, … — mono, 24 kHz, 64 kbps, even loudness, tagged with title, author, chapter, track number and cover
- **Skips the clutter:** cover, title page, contents, copyright, footnote markers; back matter (appendix, acknowledgments, notes) only if you ask

## Requirements

- macOS. Apple Silicon (M1 or newer) recommended; Intel Macs work, but English voicing is several times slower.
- Disk space: about **1.5 GB** for both languages, **1.3 GB** English only, **1 GB** Russian only — 88% of it is the voice models, the rest is the project itself.
- Internet during installation only.
- No Homebrew and no admin password needed.

## Install

```bash
git clone https://github.com/iamsosha/audiobooks-mac.git
cd audiobooks-mac
./install.sh
```

The installer:
1. Installs [uv](https://docs.astral.sh/uv/) if you don't have it (asks first). uv puts Python and all libraries **inside this folder** (`.venv`), so nothing else on your Mac changes.
2. Asks which voices you want: **Enter** = English and Russian, **e** = English only, **r** = Russian only.
3. Downloads the voice models once (it says a short test phrase with each voice).
4. Creates the `audiobooks` command (`~/.local/bin/audiobooks`) and makes `Audiobooks.command` double-clickable.

Add the other language later at any time:

```bash
audiobooks --add-language ru     # or: --add-language en
```

### What macOS may ask you

- **«Terminal would like to access files in your Downloads folder»** (or Desktop / Documents) — the first time the app reads a book from there or saves there. Click **Allow**. You can change it later in System Settings → Privacy & Security → Files and Folders → Terminal. Full Disk Access is *not* needed.
- **«Audiobooks.command can't be opened»** — only if you downloaded the project as a ZIP instead of `git clone`. Right-click the file → **Open** → **Open**, once. (Or just use the `audiobooks` command.)
- Nothing else: no microphone, camera, screen recording or accessibility access, and no incoming network connections.

## Use

Start it either way:
- double-click **`Audiobooks.command`** in Finder, or
- type **`audiobooks`** in any Terminal window.

Then answer a few questions:

1. **Book** — drag the book file into the window and press Enter, or press Enter to pick it in Finder.
2. **Language** — Enter takes the detected language; the other installed one has its own letter (`e` English / `r` Russian).
3. **Where to save** — Enter takes the last folder (the first time: `Audiobooks` in your home folder); `f` picks another in Finder (or drag a folder in). A folder named after the book is created inside, when voicing starts.
4. **What to voice** — Enter = the whole book; `e` = the whole book + extras (shown only if the book has them); `c` = choose chapters (type numbers like `1-3, 5`).
5. **Ready** — check the summary; Enter starts, `q` cancels.
6. **Voicing** — one line and a progress bar per chapter. As soon as the first file is saved, Finder opens on it so you can listen right away.

When it's done, copy the MP3s to your iPhone (AirDrop → *Files*, or drag into BookPlayer / Apple Books).

### Keys

One key per action, everywhere:

| Key | Action |
|---|---|
| **Enter** | accept the default / confirm |
| **`..`** | back one step (like `cd ..`) |
| **`q`** | quit, cancel, or stop voicing |
| a letter | a choice shown next to it in the list |

### Stopping and resuming

Press **`q`** while voicing to stop. The chapter in progress is thrown away; then **Enter** keeps the files finished in this run and **`d`** deletes them — deleting puts everything back as it was before the run (including folders it created). Files from earlier runs and anything you put there yourself are never touched. Running the same book again skips the chapters that are already done.

### Command-line options

Every option skips its own question; anything you leave out is asked as usual.

```bash
audiobooks book.epub                                         # start with this book
audiobooks book.epub --list                                  # show chapter numbers and exit
audiobooks book.epub --lang ru --out ~/Books --chapters 1-3 --yes
```

| Option | What it sets |
|---|---|
| `book` | the book file (EPUB, FB2 or PDF), relative to the folder you're in |
| `--lang en` / `--lang ru` | language (otherwise detected) |
| `--out FOLDER` | where to save; a folder named after the book is created inside |
| `--chapters 1-3,5` / `--chapters all` | which chapters (numbers as in `--list`) |
| `--extras` | also voice back matter |
| `--yes` / `-y` | start without the final confirmation |
| `--list` | print the chapter list and exit |
| `--add-language en\|ru` | install another voice |
| `--help` / `-h` | show all options |

Exit codes: 0 done, 1 some chapters failed or a bad option, 2 bad arguments, 130 stopped.

## Good to know

- Speed on an M-series Mac: English ≈ 12× real time (a 12-hour book takes about an hour), Russian ≈ 40–70× (a few minutes).
- Long chapters (over ~1 hour of audio) are split into their sub-sections, e.g. one file per «§».
- Russian text is prepared for reading aloud: numbers in the right grammatical form («в 1990 году» → «в тысяча девятьсот девяностом году»), abbreviations, Roman numerals, English words transliterated.
- A detailed log is in `_convert.log` inside each book's folder.
- Keep the project folder at a normal path (like `~/audiobooks`). In a very deeply nested folder the English voice can fail to load (`Error processing file …/espeak-ng-data/phontab`): its pronunciation component only accepts paths up to about 160 characters.

## Uninstall

Delete the project folder and `~/.local/bin/audiobooks`. The English voice model is cached in `~/.cache/huggingface/hub/models--hexgrad--Kokoro-82M` (about 320 MB) — delete it too. If the installer installed uv for you and you don't need it: `rm ~/.local/bin/uv ~/.local/bin/uvx`.

## Licenses

The Silero voice models (Russian) are for **non-commercial use only**; Kokoro (English) is Apache 2.0. Fine for personal audiobooks — check the model licenses before anything else.
