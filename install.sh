#!/bin/bash
# Audiobooks installer.
#
#   ./install.sh            install: asks which voices you want (English, Russian or both)
#   ./install.sh --add ru   add a voice later (en or ru); the same as: audiobooks --add-language ru
#
# Needs: macOS and an internet connection (only during installation). No Homebrew, no admin password.
set -euo pipefail

cd "$(dirname "$0")"
DIR="$(pwd)"
LANGS_FILE="$DIR/.languages"   # which voices are installed, e.g. "en ru"
BIN_DIR="$HOME/.local/bin"
COMMAND="$BIN_DIR/audiobooks"

if [ -t 1 ]; then B=$'\033[1m'; D=$'\033[2m'; G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; N=$'\033[0m'; else B= D= G= Y= R= N=; fi
say()  { printf '%s\n' "$*"; }
ok()   { printf '   %s✓%s %s\n' "$G" "$N" "$*"; }
fail() { printf '%s%s%s\n' "$R" "$*" "$N" >&2; exit 1; }
option() { printf '   %s%-6s%s %s\n' "$B" "$1" "$N" "$2"; }

# One key per answer, like the app: returns the key typed ("" = Enter).
choose() {  # choose "|e|r|q" "Enter  e  r  q"  -> prints the chosen key ("" = Enter)
  local allowed="|$1|" ans
  while true; do
    read -r -p "   > " ans || exit 1
    if [[ "$allowed" == *"|$ans|"* ]]; then printf '%s' "$ans"; return; fi
    printf '   %sType one of:%s  %s\n' "$Y" "$N" "$2" >&2
  done
}

# ---------------------------------------------------------------------------------------------
say "${B}Audiobooks — installer${N}"
[ "$(uname -s)" = "Darwin" ] || fail "This tool is made for macOS."
[ "$(uname -m)" = "arm64" ] || say "${Y}Note:${N} this Mac has an Intel chip. Everything works, but voicing is several times slower."

ADD=""
if [ "${1:-}" = "--add" ]; then
  ADD="${2:-}"
  [ "$ADD" = "en" ] || [ "$ADD" = "ru" ] || fail "Usage: ./install.sh --add en|ru"
fi

# 1. uv — the tool that installs Python and the libraries into this folder only.
UV="$(command -v uv || true)"
[ -z "$UV" ] && [ -x "$BIN_DIR/uv" ] && UV="$BIN_DIR/uv"
if [ -z "$UV" ]; then
  say ""
  say "${B}1. uv${N} ${D}— installs Python and the libraries just for this project${N}"
  say "   uv isn't installed. The official installer from astral.sh puts it in ~/.local/bin."
  option "Enter" "install uv"
  option "q" "quit"
  [ "$(choose '|q' 'Enter  q')" = "q" ] && exit 0
  curl -LsSf https://astral.sh/uv/install.sh | sh
  UV="$BIN_DIR/uv"
  UV_JUST_INSTALLED=1   # uv's installer has already added ~/.local/bin to the shell's PATH
  [ -x "$UV" ] || fail "uv didn't install. See https://docs.astral.sh/uv/ and run ./install.sh again."
fi
ok "uv: $("$UV" --version)"

# 2. Which voices.
installed=""
if [ -f "$LANGS_FILE" ]; then
  installed="$(cat "$LANGS_FILE")"
elif [ -x "$DIR/.venv/bin/python" ]; then  # older installs: look at what's actually there
  installed="$("$DIR/.venv/bin/python" -c '
from importlib import metadata
def has(p):
    try:
        metadata.version(p); return True
    except metadata.PackageNotFoundError:
        return False
print(" ".join(l for l, p in (("en", "kokoro"), ("ru", "silero")) if has(p)))' 2>/dev/null || true)"
fi

if [ -n "$ADD" ]; then
  name="English"; [ "$ADD" = "ru" ] && name="Russian"
  if [[ " $installed " == *" $ADD "* ]]; then ok "The $name voice is already installed."; exit 0; fi
  langs="$(echo "$installed $ADD" | xargs)"
else
  say ""
  say "${B}2. Voices${N} ${D}— you can add the other one later with: audiobooks --add-language en|ru${N}"
  say "   ${D}The app itself is under 1 MB; ~90% of the size is the voices (AI models and the engine they run on).${N}"
  option "Enter" "English and Russian  ${D}(about 1.5 GB)${N}"
  option "e" "English only  ${D}(Bella, about 1.3 GB)${N}"
  option "r" "Russian only  ${D}(Eugene, about 1 GB)${N}"
  option "q" "quit"
  case "$(choose '|e|r|q' 'Enter  e  r  q')" in
    "") langs="en ru" ;;
    e)  langs="en" ;;
    r)  langs="ru" ;;
    q)  exit 0 ;;
  esac
fi

extras=()
for l in $langs; do extras+=(--extra "$l"); done

# 3. Python + libraries (into .venv inside this folder).
say ""
say "${B}3. Libraries${N} ${D}— Python and the libraries for: ${langs}. This takes a few minutes the first time.${N}"
"$UV" sync --quiet "${extras[@]}"
ok "Libraries installed"

# 4. Voice models: download once by saying a test phrase (after this, everything works offline).
say ""
say "${B}4. Voice models${N} ${D}— downloaded once${N}"
for l in $langs; do
  if [ "$l" = "en" ]; then
    "$UV" run --no-sync python -c 'import sys, warnings; warnings.filterwarnings("ignore"); sys.path.insert(0, "."); from audiobook.engines import KokoroEngine; e = KokoroEngine("af_bella"); n = sum(len(a) for a in e.speak("Hello. The English voice is ready.")); assert n > 0' 2>/dev/null \
      || fail "The English voice didn't load. Check the internet connection and run ./install.sh again."
    ok "English voice (Bella)"
  else
    "$UV" run --no-sync python -c 'import sys, warnings; warnings.filterwarnings("ignore"); sys.path.insert(0, "."); from audiobook.engines import SileroEngine; e = SileroEngine("eugene"); n = sum(len(a) for a in e.speak("Привет. Русский голос готов.")); assert n > 0' 2>/dev/null \
      || fail "The Russian voice didn't load. Check the internet connection and run ./install.sh again."
    ok "Russian voice (Eugene)"
  fi
done
echo "$langs" > "$LANGS_FILE"

# 5. The `audiobooks` command and the double-click launcher.
say ""
say "${B}5. Command${N}"
mkdir -p "$BIN_DIR"
if [ -e "$COMMAND" ] && ! grep -q "audiobooks.py" "$COMMAND" 2>/dev/null; then
  say "   ${Y}$COMMAND already exists and isn't ours — leaving it alone.${N} Start the app with Audiobooks.command."
else
  cat > "$COMMAND" <<EOF
#!/bin/bash
# audiobooks — book (EPUB, FB2, PDF) -> MP3 by chapter. Runs in the current Terminal window.
# The app lives in $DIR; this file only starts it. Delete this file to remove the command.
exec "$UV" run --quiet --no-sync --project "$DIR" python "$DIR/audiobooks.py" "\$@"
EOF
  chmod +x "$COMMAND"
  ok "audiobooks command → $COMMAND"
  case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) if [ -n "${UV_JUST_INSTALLED:-}" ]; then
         say "   ${Y}Note:${N} open a new Terminal window to use the audiobooks command."
       else
         say "   ${Y}Note:${N} $BIN_DIR isn't on your PATH yet. Open a new Terminal window, or add this line to ~/.zshrc:"
         say "      export PATH=\"\$HOME/.local/bin:\$PATH\""
       fi ;;
  esac
fi
chmod +x "$DIR/Audiobooks.command"
ok "Double-click launcher: Audiobooks.command"

say ""
say "${G}${B}Done.${N} Voices: ${langs}."
say "Start it: double-click ${B}Audiobooks.command${N}, or type ${B}audiobooks${N} in any Terminal window (${B}audiobooks --help${N} for options)."
