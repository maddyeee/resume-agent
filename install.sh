#!/usr/bin/env bash
# Resume Agent installer for Mac and Linux. (Windows: install.bat, which runs install.ps1.)
#
#   bash install.sh              list what is missing, ask once, install it, start the app
#   bash install.sh --yes        the same, without the question
#   bash install.sh --dry-run    print exactly what would run and change nothing (no log file either)
#   bash install.sh --prefix DIR test install: uv, Python, the .venv, TinyTeX and the shortcut all go under DIR
#   bash install.sh --no-start   do not open the app at the end
#
# What it installs, in order, each only when it is missing (so running it again is safe, and is also how the
# app is updated): uv -> Python and this app's packages in .venv -> Claude Code -> TinyTeX (LaTeX) and the few
# LaTeX packages the templates need -> then it walks you through signing in to Claude and trusting this
# folder, puts a "Resume Agent" shortcut on the Desktop, and starts the app.
#
# Versions come from install/manifest.toml and nowhere else. Everything is installed for the current user;
# no administrator password is asked for. Your data is never read, moved or deleted by this script: it does
# not open the two data folders at all. What it did is written to install.log.
#
# --prefix notes: Claude Code can only be installed per user (its installer has no folder option), so under
# --prefix it is used if already present and otherwise skipped; signing in, the trust prompt and starting the
# app are skipped too. To make the app use a test install: RESUME_AGENT_PREFIX=DIR (see ra/tools.py).
#
# Written for the bash 3.2 that ships with macOS: no associative arrays, no mapfile.

set -u

START_DIR="$(pwd)"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT" || exit 1
MANIFEST="$ROOT/install/manifest.toml"
LOG="$ROOT/install.log"

DRY=0; YES=0; PREFIX=""; NO_START=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run)   DRY=1 ;;
    --yes|-y)    YES=1 ;;
    --no-start)  NO_START=1 ;;
    --prefix)    shift; PREFIX="${1:-}"; [ -n "$PREFIX" ] || { echo "--prefix needs a folder"; exit 2; } ;;
    --prefix=*)  PREFIX="${1#--prefix=}" ;;
    -h|--help)   sed -n '2,/^$/p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *)           echo "Unknown option: $1 (try --help)"; exit 2 ;;
  esac
  shift
done
if [ -n "$PREFIX" ]; then
  case "$PREFIX" in /*) ;; *) PREFIX="$START_DIR/$PREFIX" ;; esac
fi

case "$(uname -s)" in
  Darwin) MAC=1 ;;
  Linux)  MAC=0 ;;
  *) echo "This installer is for Mac and Linux. On Windows, double-click install.bat."; exit 1 ;;
esac
[ -f "$MANIFEST" ] || { echo "install/manifest.toml is missing; download the whole folder again."; exit 1; }

# ---------------------------------------------------------------- small helpers
say() { printf '%s\n' "$*"; if [ "$DRY" = 0 ]; then printf '%s\n' "$*" >>"$LOG"; fi; }
q()   { printf '%q' "$1"; }                       # quote a path for a command line (folders with spaces)
have() { command -v "$1" >/dev/null 2>&1; }

# manifest SECTION KEY -> the value without quotes; a list ["a", "b"] comes back as: a b
manifest() {
  awk -v want="[$1]" -v key="$2" '
    /^[[:space:]]*\[/ { section = $0; gsub(/[[:space:]]/, "", section); next }
    section == want && match($0, "^[[:space:]]*" key "[[:space:]]*=") {
      value = substr($0, RLENGTH + 1)
      gsub(/\[/, " ", value); gsub(/\]/, " ", value); gsub(/"/, "", value); gsub(/,/, " ", value)
      gsub(/^[[:space:]]+/, "", value); gsub(/[[:space:]]+$/, "", value); gsub(/[[:space:]]+/, " ", value)
      print value; exit
    }' "$MANIFEST"
}

# version_ge A B: true when A is the same as or newer than B (1.2.3 style)
version_ge() {
  local IFS=. i x y
  local a=($1) b=($2)
  for i in 0 1 2; do
    x="${a[$i]:-0}"; y="${b[$i]:-0}"; x="${x%%[!0-9]*}"; y="${y%%[!0-9]*}"
    if [ "${x:-0}" -gt "${y:-0}" ]; then return 0; fi
    if [ "${x:-0}" -lt "${y:-0}" ]; then return 1; fi
  done
  return 0
}

# run COMMAND: show it, then run it (output goes to the screen and to install.log). --dry-run only shows it.
run() {
  if [ "$DRY" = 1 ]; then say "   would run: $1"; return 0; fi
  say "   \$ $1"
  ( set -o pipefail; eval "$1" ) 2>&1 | tee -a "$LOG"
  return "${PIPESTATUS[0]}"
}

# run_tty COMMAND: the same for a step that needs your keyboard and screen (signing in), so it is not piped.
run_tty() {
  if [ "$DRY" = 1 ]; then say "   would run: $1"; return 0; fi
  say "   \$ $1"
  eval "$1"
}

FAILED=""
step() { say ""; say "== $1"; }
good() { say "   ok: $1"; }
fail() { say "   PROBLEM: $1"; FAILED="${FAILED}   - $1"$'\n'; }

# ---------------------------------------------------------------- what to install (install/manifest.toml)
UV_VERSION="$(manifest uv version)"
PY_VERSION="$(manifest python version)"
CLAUDE_VERSION="$(manifest claude_code version)"
CLAUDE_MIN="$(manifest claude_code min_version)"
TEX_VERSION="$(manifest tinytex version)"
TEX_BUNDLE="$(manifest tinytex bundle)"
TEX_PACKAGES="$(manifest tinytex packages)"
TEX_FILES="$(manifest tinytex files)"
for value in "$UV_VERSION" "$PY_VERSION" "$CLAUDE_VERSION" "$CLAUDE_MIN" "$TEX_VERSION" "$TEX_BUNDLE" "$TEX_PACKAGES" "$TEX_FILES"; do
  [ -n "$value" ] || { echo "install/manifest.toml could not be read (a value is empty)."; exit 1; }
done

# ---------------------------------------------------------------- where things go
if [ -n "$PREFIX" ]; then
  VENV="$PREFIX/venv"
  DESKTOP="$PREFIX/Desktop"
  TEX_PARENT="$PREFIX"
  UV_ENV="UV_PYTHON_INSTALL_DIR=$(q "$PREFIX/python") UV_CACHE_DIR=$(q "$PREFIX/cache") "
else
  VENV="$ROOT/.venv"
  DESKTOP="$HOME/Desktop"
  if [ "$MAC" = 0 ] && have xdg-user-dir; then DESKTOP="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"; fi
  if [ "$MAC" = 1 ]; then TEX_PARENT="$HOME/Library"; else TEX_PARENT="$HOME"; fi
  UV_ENV=""
fi
if [ "$MAC" = 1 ]; then TEX_ROOT="$TEX_PARENT/TinyTeX"; else TEX_ROOT="$TEX_PARENT/.TinyTeX"; fi
VENV_PY="$VENV/bin/python"
if [ "$MAC" = 1 ]; then SHORTCUT="$DESKTOP/Resume Agent.command"; else SHORTCUT="$DESKTOP/resume-agent.desktop"; fi

# One download command per tool, exactly as that tool's own instructions give it (curl), or wget where
# there is no curl (some Linux systems).
fetch() {   # fetch "CURL FLAGS" URL
  if have curl; then printf 'curl %s %s' "$1" "$2"; else printf 'wget -qO- %s' "$2"; fi
}

# ---------------------------------------------------------------- is it already here? (each prints a path, or nothing)
find_uv() {
  if [ -n "$PREFIX" ]; then
    if [ -x "$PREFIX/bin/uv" ]; then echo "$PREFIX/bin/uv"; fi
    return 0
  fi
  if have uv; then command -v uv
  elif [ -x "$HOME/.local/bin/uv" ]; then echo "$HOME/.local/bin/uv"
  elif [ -n "${XDG_BIN_HOME:-}" ] && [ -x "$XDG_BIN_HOME/uv" ]; then echo "$XDG_BIN_HOME/uv"; fi
}

venv_ok() { [ -x "$VENV_PY" ] && "$VENV_PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; }

find_claude() {
  if have claude; then command -v claude; elif [ -x "$HOME/.local/bin/claude" ]; then echo "$HOME/.local/bin/claude"; fi
}

claude_version() { "$1" --version 2>/dev/null | sed -n 's/^\([0-9][0-9.]*\).*/\1/p' | head -1; }

find_pdflatex() {
  local hit
  for hit in "$TEX_ROOT"/bin/*/pdflatex; do
    if [ -x "$hit" ]; then echo "$hit"; return 0; fi
  done
  if [ -n "$PREFIX" ]; then return 0; fi          # a test install only counts what is inside its own folder
  if have pdflatex; then command -v pdflatex; return 0; fi
  for hit in "$HOME"/Library/TinyTeX/bin/*/pdflatex "$HOME"/.TinyTeX/bin/*/pdflatex /Library/TeX/texbin/pdflatex; do
    if [ -x "$hit" ]; then echo "$hit"; return 0; fi
  done
}

# missing_tex_files PDFLATEX -> the template files this LaTeX cannot find (nothing printed = complete)
missing_tex_files() {
  local bin file out=""
  bin="$(dirname "$1")"
  for file in $TEX_FILES; do
    if [ -z "$("$bin/kpsewhich" "$file" 2>/dev/null)" ]; then out="$out $file"; fi
  done
  echo "${out# }"
}

signed_in() {   # asked without any API key in the way, exactly as the app asks
  [ -n "$1" ] && env -u ANTHROPIC_API_KEY -u ANTHROPIC_AUTH_TOKEN "$1" auth status >/dev/null 2>&1
}

folder_trusted() { venv_ok && "$VENV_PY" -m web.system --check trusted >/dev/null 2>&1; }

shortcut_ok() {   # there, and pointing at this folder (a moved folder gets a fresh shortcut)
  [ -f "$SHORTCUT" ] || return 1
  grep -qF "$(q "$ROOT/start.command")" "$SHORTCUT" 2>/dev/null || grep -qF "$ROOT/start.command" "$SHORTCUT" 2>/dev/null
}

# ---------------------------------------------------------------- 1. look, list, ask once
if [ "$DRY" = 0 ]; then
  if [ -n "$PREFIX" ]; then mkdir -p "$PREFIX" || { echo "Cannot create $PREFIX"; exit 1; }; fi
  { echo; echo "=================================================================="
    echo "Resume Agent installer  $(date '+%Y-%m-%d %H:%M:%S')  $(uname -sm)"
    echo "options: yes=$YES prefix=${PREFIX:-none} no-start=$NO_START"; } >>"$LOG"
fi

say "Resume Agent setup"
say "Folder: $ROOT"
[ "$DRY" = 1 ] && say "(--dry-run: nothing will be changed; the commands below are what a real run would use)"
[ -n "$PREFIX" ] && say "(--prefix: a test install under $PREFIX)"
say ""

if ! have curl && ! have wget; then say "This needs curl or wget to download things. Install one of them and run this again."; exit 1; fi
if ! have perl; then say "Note: LaTeX (TinyTeX) needs perl, which is missing here; that step will fail until it is installed."; fi

UV="$(find_uv)"
CLAUDE="$(find_claude)"
PDFLATEX="$(find_pdflatex)"
NEED=0
plan() { say "$(printf '  %-9s %s' "$1" "$2")"; if [ "$1" = "[install]" ]; then NEED=$((NEED + 1)); fi; }

if [ -n "$UV" ]; then plan "[ok]" "uv, which installs Python and packages ($UV)"
else plan "[install]" "uv $UV_VERSION, which installs Python and packages (from astral.sh)"; fi

if venv_ok; then plan "[ok]" "Python for this app ($VENV)"
else plan "[install]" "Python $PY_VERSION for this app only, in $VENV"; fi
plan "[update]" "the app's own packages and the 'ra' command"

if [ -z "$CLAUDE" ]; then
  if [ -n "$PREFIX" ]; then plan "[skip]" "Claude Code is not installed, and it cannot be installed into a test folder"
  else plan "[install]" "Claude Code $CLAUDE_VERSION (from claude.ai)"; fi
elif version_ge "$(claude_version "$CLAUDE")" "$CLAUDE_MIN"; then plan "[ok]" "Claude Code $(claude_version "$CLAUDE")"
else plan "[install]" "a newer Claude Code (this one is $(claude_version "$CLAUDE"); $CLAUDE_MIN or newer is needed)"; fi

if [ -z "$PDFLATEX" ]; then plan "[install]" "LaTeX: TinyTeX $TEX_VERSION, about 100 MB, in $TEX_ROOT (from github.com/rstudio/tinytex-releases)"
else
  TEX_MISSING="$(missing_tex_files "$PDFLATEX")"
  if [ -z "$TEX_MISSING" ]; then plan "[ok]" "LaTeX ($PDFLATEX)"
  else plan "[install]" "LaTeX packages missing from $PDFLATEX: $TEX_MISSING"; fi
fi

if [ -n "$PREFIX" ]; then plan "[skip]" "signing in to Claude and trusting this folder (not part of a test install)"
else
  if signed_in "$CLAUDE"; then plan "[ok]" "signed in to Claude"
  else plan "[you]" "sign in to Claude: a browser page opens, and you need a paid Claude plan (Pro or Max)"; fi
  if folder_trusted; then plan "[ok]" "this folder is trusted by Claude Code"
  else plan "[you]" "tell Claude Code you trust this folder (one question, asked once)"; fi
fi

if shortcut_ok; then plan "[ok]" "Desktop shortcut ($SHORTCUT)"
else plan "[install]" "a \"Resume Agent\" shortcut: $SHORTCUT"; fi

say ""
say "Everything is installed for you only: nothing system-wide, no administrator password."
say "Your resume data in this folder is not touched."
if [ "$DRY" = 0 ] && [ "$YES" = 0 ] && [ "$NEED" -gt 0 ]; then
  if [ ! -t 0 ]; then say "Nobody can answer the question here. Run it again with --yes to go ahead."; exit 1; fi
  printf 'Install what is missing now? [Y/n] '
  read -r answer
  case "$answer" in n|N|no|No|NO) say "Nothing was changed."; exit 0 ;; esac
fi

# ---------------------------------------------------------------- 2. uv (brings its own Python)
step "uv"
if [ -n "$UV" ]; then good "already here ($UV)"
else
  # Official: curl -LsSf https://astral.sh/uv/install.sh | sh ; a version goes in the URL.
  # Source: https://docs.astral.sh/uv/getting-started/installation/#standalone-installer
  UV_URL="https://astral.sh/uv/$UV_VERSION/install.sh"
  if [ -n "$PREFIX" ]; then
    # A test install must not touch shell profiles: UV_UNMANAGED_INSTALL. Source: https://docs.astral.sh/uv/reference/installer/
    run "$(fetch -LsSf "$UV_URL") | env UV_UNMANAGED_INSTALL=$(q "$PREFIX/bin") sh"
  else
    run "$(fetch -LsSf "$UV_URL") | sh"
  fi
  UV="$(find_uv)"
  if [ "$DRY" = 1 ]; then
    if [ -n "$PREFIX" ]; then UV="$PREFIX/bin/uv"; else UV="$HOME/.local/bin/uv"; fi
  elif [ -n "$UV" ]; then good "installed ($UV)"
  else fail "uv could not be installed. Check the internet connection and run the installer again."; fi
fi

# ---------------------------------------------------------------- 3. Python and the app's packages
step "Python and the app's packages"
PACKAGES_OK=0
if [ -z "$UV" ]; then fail "skipped: this step needs uv"
else
  if venv_ok; then good "Python is already here ($VENV)"
  elif [ -e "$VENV" ] && [ "$DRY" = 0 ]; then
    fail "$VENV exists but its Python does not work (or is older than 3.11). Move that folder to the Trash and run the installer again."
  else
    # Official: uv venv --python 3.x ("if unavailable, uv will download Python for you").
    # Source: https://docs.astral.sh/uv/pip/environments/
    run "${UV_ENV}$(q "$UV") venv --python $PY_VERSION $(q "$VENV")"
  fi
  if [ "$DRY" = 1 ] || venv_ok; then
    # Editable install of this folder: it creates the `ra` command. Run every time: this is the update path.
    # Source: https://docs.astral.sh/uv/pip/environments/ (--python picks the environment to install into)
    if run "${UV_ENV}$(q "$UV") pip install --python $(q "$VENV_PY") -e ."; then
      if [ "$DRY" = 1 ]; then PACKAGES_OK=1
      elif "$VENV/bin/ra" --help >/dev/null 2>&1; then PACKAGES_OK=1; good "packages are in place and the 'ra' command works"
      else fail "the packages were installed but the 'ra' command does not start"; fi
    else fail "the app's packages could not be installed (see install.log)"; fi
  fi
fi

# ---------------------------------------------------------------- 4. Claude Code
step "Claude Code"
if [ -z "$CLAUDE" ] && [ -n "$PREFIX" ]; then say "   skipped: Claude Code installs per user, not into a test folder"
elif [ -z "$CLAUDE" ]; then
  # Official native installer; a version number after `bash -s` installs that version.
  # Source: https://code.claude.com/docs/en/setup#install-a-specific-version
  run "$(fetch -fsSL https://claude.ai/install.sh) | bash -s $CLAUDE_VERSION"
  CLAUDE="$(find_claude)"
  if [ "$DRY" = 1 ]; then CLAUDE="$HOME/.local/bin/claude"
  elif [ -n "$CLAUDE" ]; then good "installed: $(claude_version "$CLAUDE") ($CLAUDE)"
  else fail "Claude Code could not be installed. Check the internet connection and run the installer again."; fi
elif version_ge "$(claude_version "$CLAUDE")" "$CLAUDE_MIN"; then good "already here: $(claude_version "$CLAUDE") ($CLAUDE)"
else
  # Source: https://code.claude.com/docs/en/setup#update-manually
  run "$(q "$CLAUDE") update"
  if [ "$DRY" = 1 ]; then :
  elif version_ge "$(claude_version "$CLAUDE")" "$CLAUDE_MIN"; then good "updated: $(claude_version "$CLAUDE")"
  else fail "Claude Code is still older than $CLAUDE_MIN. Run 'claude update' yourself, then run the installer again."; fi
fi

# ---------------------------------------------------------------- 5. LaTeX (TinyTeX) and the template packages
step "LaTeX"
if [ -n "$PDFLATEX" ]; then good "already here ($PDFLATEX)"
else
  # Official: curl -sL "https://tinytex.yihui.org/install-bin-unix.sh" | sh   (Linux: wget -qO- ... | sh)
  # Source: https://yihui.org/tinytex/#installation
  # TINYTEX_VERSION and TINYTEX_INSTALLER choose the release and the bundle: https://github.com/rstudio/tinytex-releases#releases
  # TINYTEX_DIR (test installs only) is read by the script itself: https://tinytex.yihui.org/install-bin-unix.sh
  TEX_SET="TINYTEX_VERSION=$TEX_VERSION TINYTEX_INSTALLER=$TEX_BUNDLE"
  if [ -n "$PREFIX" ]; then TEX_SET="$TEX_SET TINYTEX_DIR=$(q "$PREFIX")"; fi
  if [ "$MAC" = 1 ]; then
    # On a Mac that script ends by asking for an administrator password, only to put LaTeX on PATH. This app
    # finds LaTeX by itself (ra/tools.py), so that one request is turned down: for this command alone, `sudo`
    # is a stand-in that says no. Nothing else changes, and no password is ever asked for.
    NO_SUDO="${TMPDIR:-/tmp}"; NO_SUDO="${NO_SUDO%/}/resume-agent-no-sudo"
    run "mkdir -p $(q "$NO_SUDO") && printf '#!/bin/sh\nexit 1\n' > $(q "$NO_SUDO/sudo") && chmod +x $(q "$NO_SUDO/sudo")"
    run "$(fetch -sL '"https://tinytex.yihui.org/install-bin-unix.sh"') | env PATH=$(q "$NO_SUDO"):\"\$PATH\" $TEX_SET sh"
    say "   (If the lines above mention an administrator password or PATH: ignore them. Nothing more is needed.)"
  else
    run "$(fetch -sL '"https://tinytex.yihui.org/install-bin-unix.sh"') | env $TEX_SET sh"
  fi
  PDFLATEX="$(find_pdflatex)"
  if [ "$DRY" = 1 ]; then :
  elif [ -n "$PDFLATEX" ] && "$PDFLATEX" --version >/dev/null 2>&1; then good "installed ($PDFLATEX)"
  else PDFLATEX=""; fail "LaTeX could not be installed. It is the biggest download; run the installer again and it carries on from this step."; fi
fi

if [ "$DRY" = 1 ] && [ -z "$PDFLATEX" ]; then
  # Source: https://yihui.org/tinytex/#maintenance (tlmgr install)
  say "   would run: $(q "$TEX_ROOT")/bin/*/tlmgr install $TEX_PACKAGES    (only if a file from the manifest is missing)"
elif [ -n "$PDFLATEX" ]; then
  TEX_MISSING="$(missing_tex_files "$PDFLATEX")"
  TLMGR="$(dirname "$PDFLATEX")/tlmgr"
  if [ -z "$TEX_MISSING" ]; then good "every LaTeX package the templates need is there"
  else
    case "$PDFLATEX" in
      *TinyTeX*)
        # Source: https://yihui.org/tinytex/#maintenance (tlmgr install)
        run "$(q "$TLMGR") install $TEX_PACKAGES"
        TEX_MISSING="$(missing_tex_files "$PDFLATEX")"
        if [ "$DRY" = 1 ]; then :
        elif [ -z "$TEX_MISSING" ]; then good "LaTeX packages added"
        else fail "LaTeX is still missing: $TEX_MISSING. Run the installer again; if it keeps failing, send install.log."; fi ;;
      *)
        fail "your own LaTeX ($PDFLATEX) is missing: $TEX_MISSING. This installer does not change a LaTeX it did not install. Add them with: tlmgr install $TEX_PACKAGES" ;;
    esac
  fi
fi

# ---------------------------------------------------------------- 6. things only you can do: sign in, trust this folder
step "Sign in to Claude"
if [ -n "$PREFIX" ]; then say "   skipped (test install)"
elif [ -z "$CLAUDE" ]; then fail "skipped: Claude Code is not installed"
elif signed_in "$CLAUDE"; then good "already signed in"
elif [ "$DRY" = 0 ] && [ ! -t 0 ]; then fail "not signed in. Run this yourself in a terminal: claude auth login"
else
  say "   A browser page opens. Sign in with your own Claude account (a paid plan: Pro or Max), then come back here."
  # Source: https://code.claude.com/docs/en/cli-reference (claude auth status exits 0 when signed in; claude auth login)
  run_tty "$(q "$CLAUDE") auth login"
  if [ "$DRY" = 1 ]; then :
  elif signed_in "$CLAUDE"; then good "signed in"
  else fail "still not signed in. Run 'claude auth login' in a terminal, then start the app."; fi
fi

step "Trust this folder"
if [ -n "$PREFIX" ]; then say "   skipped (test install)"
elif [ -z "$CLAUDE" ] || [ "$PACKAGES_OK" = 0 ]; then say "   skipped for now: the app's first screen shows how"
elif folder_trusted; then good "already trusted"
elif [ "$DRY" = 0 ] && [ ! -t 0 ]; then fail "this folder is not trusted yet. Run 'claude' in $ROOT and answer yes"
else
  say "   Claude Code only uses a folder's permission list after you say you trust the folder."
  say "   Nobody can answer that for you, so Claude Code opens now and asks:"
  say "     1. Choose \"Yes, I trust this folder\" (it may first ask about colours: pick any)."
  say "     2. Then type /exit and press Return to come back here."
  if [ "$DRY" = 0 ] && [ "$YES" = 0 ]; then printf '   Press Return to open Claude Code. '; read -r _; fi
  # Source: https://code.claude.com/docs/en/permissions#project-allow-rules-and-workspace-trust
  run_tty "cd $(q "$ROOT") && $(q "$CLAUDE")"
  if [ "$DRY" = 1 ]; then :
  elif folder_trusted; then good "trusted"
  else fail "this folder is not trusted yet. The app's first screen shows how to do it."; fi
fi

# ---------------------------------------------------------------- 7. Desktop shortcut
step "Desktop shortcut"
if shortcut_ok; then good "already here ($SHORTCUT)"
elif [ ! -d "$DESKTOP" ] && [ -z "$PREFIX" ]; then say "   skipped: there is no Desktop folder at $DESKTOP. Start the app with $ROOT/start.command"
elif [ "$DRY" = 1 ]; then say "   would write: $SHORTCUT  (a two-line file that runs $ROOT/start.command)"
else
  mkdir -p "$DESKTOP"
  if [ "$MAC" = 1 ]; then
    printf '#!/bin/bash\n# Resume Agent: double-click to start. Made by the installer; safe to delete.\nexec %q "$@"\n' "$ROOT/start.command" >"$SHORTCUT"
  else
    printf '[Desktop Entry]\nType=Application\nName=Resume Agent\nComment=%s\nExec="%s"\nPath=%s\nTerminal=true\n' \
      "$ROOT/start.command" "$ROOT/start.command" "$ROOT" >"$SHORTCUT"
  fi
  chmod +x "$SHORTCUT" "$ROOT/start.command" 2>/dev/null
  if shortcut_ok; then good "made: $SHORTCUT"; else fail "the Desktop shortcut could not be written to $SHORTCUT"; fi
fi

# ---------------------------------------------------------------- 8. what is the state now, and start
say ""
say "== Result"
if [ -n "$PREFIX" ]; then CHECK="RESUME_AGENT_PREFIX=$(q "$PREFIX") $(q "$VENV_PY") -m web.system"
else CHECK="$(q "$VENV_PY") -m web.system"; fi
if [ "$DRY" = 1 ]; then
  say "   would run: $CHECK          (lists what works and what still needs you)"
  say "   would run: $CHECK --pdf    (builds a small test PDF, to prove LaTeX really works)"
  say "   Dry run finished. Nothing was changed."
  [ -n "$PREFIX" ] || [ "$NO_START" = 1 ] || say "   A real run would end by starting the app: $ROOT/start.command"
  exit 0
fi
if venv_ok && [ "$PACKAGES_OK" = 1 ]; then
  run "$CHECK"                                   # prints one line per requirement; its exit code is not a failure here
  if [ -n "$PDFLATEX" ]; then
    run "$CHECK --pdf" || fail "LaTeX is installed but could not build a test PDF (the reason is just above, and in install.log)"
  fi
fi
if [ -n "$FAILED" ]; then
  say ""
  say "Some steps need another try:"
  say "${FAILED%$'\n'}"
  say "Running the installer again is safe: it only does what is still missing."
  say "If it keeps failing, send the file install.log (in this folder) to whoever gave you the app."
fi
if [ -n "$PREFIX" ]; then
  say ""
  say "Test install finished under $PREFIX. To try the app's tools against it:"
  say "   RESUME_AGENT_PREFIX=$(q "$PREFIX") $(q "$VENV/bin/ra") --help"
elif [ "$PACKAGES_OK" = 1 ] && [ "$NO_START" = 0 ]; then
  say ""
  say "Starting Resume Agent. From now on, use the \"Resume Agent\" shortcut on your Desktop."
  say "(If the app was already open, close its window and start it again to use the update.)"
  # On a Mac the shortcut is opened, in its own Terminal window: the installer wrote that file itself, so
  # macOS does not ask about it the way it can for a file that came out of a download.
  if [ "$MAC" = 1 ] && shortcut_ok; then open "$SHORTCUT"
  else "$VENV_PY" "$ROOT/start.py"; fi
fi
[ -z "$FAILED" ]
