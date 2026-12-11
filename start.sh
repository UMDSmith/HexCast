#!/usr/bin/env bash
# Hexcast launcher (Mac and Linux): checks Python, sets up the environment, keeps
# dependencies up to date (even after an update), then starts the server.
# On a Mac, double-click start.command instead - it runs this file.
# (Kept to what the bash 3.2 that ships with macOS understands.)
set -euo pipefail
cd "$(dirname "$0")"
HEXCAST_DIR="$(pwd)"

# A download can lose the launchers' "may run" mark (then a double-click on start.command says
# "you do not have appropriate access privileges"). Started as `bash start.sh` this still runs,
# and puts the mark back so the double-click works from now on.
chmod +x "$HEXCAST_DIR/start.sh" "$HEXCAST_DIR/start.command" 2>/dev/null || true

MAC=0
[ "$(uname -s)" = "Darwin" ] && MAC=1

# The official macOS installer the launcher fetches when a Mac has no usable Python.
MAC_PYTHON_PKG="https://www.python.org/ftp/python/3.14.11/python-3.14.11-macos11.pkg"
# Ready-made ffmpeg / ffprobe for macOS (signed builds; "arm64" = Apple silicon, "amd64" = Intel).
MAC_FFMPEG_URL="https://ffmpeg.martin-riedl.de/redirect/latest/macos"

echo
echo "  ============================================"
echo "    Hexcast  -  setup and launcher"
echo "  ============================================"
echo

py_ok() {
    "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)' >/dev/null 2>&1
}

# 1. Find a usable Python (3.10+). Sets PYCMD.
find_python() {
    PYCMD=""
    local c p
    if [ "$MAC" = "1" ]; then
        # python.org's installer first (it brings the folder-picker window too), then Homebrew.
        for c in /Library/Frameworks/Python.framework/Versions/Current/bin/python3 \
                 /Library/Frameworks/Python.framework/Versions/3.*/bin/python3 \
                 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
            if [ -x "$c" ] && py_ok "$c"; then PYCMD="$c"; return 0; fi
        done
    fi
    for c in python3 python; do
        p="$(command -v "$c" 2>/dev/null || true)"
        [ -n "$p" ] || continue
        # On a Mac /usr/bin/python3 is a placeholder: running it pops up "install the
        # command line developer tools". Leave it alone unless those tools are there.
        if [ "$MAC" = "1" ] && [ "$p" = "/usr/bin/python3" ] && ! xcode-select -p >/dev/null 2>&1; then
            continue
        fi
        if py_ok "$p"; then PYCMD="$p"; return 0; fi
    done
    return 1
}

# Mac: fetch python.org's installer and open it; the person clicks through it.
install_python_mac() {
    local tmp pkg
    echo "  Python is not on this Mac yet. Downloading the official installer"
    echo "  from python.org (about 75 MB) ..."
    echo
    tmp="$(mktemp -d)"
    pkg="$tmp/python-for-hexcast.pkg"
    if curl -fL --connect-timeout 15 --progress-bar -o "$pkg" "$MAC_PYTHON_PKG"; then
        echo
        echo "  The Python installer is opening."
        echo "    1. Click Continue, Continue, Agree, Install."
        echo "    2. Type your Mac password when it asks."
        echo "    3. Click Close when it says the installation was successful."
        echo "  Hexcast carries on by itself once the installer is closed ..."
        open -W "$pkg" || true
        rm -rf "$tmp"
    else
        rm -rf "$tmp"
        echo
        echo "  [X] The download did not work. Opening the Python download page instead:"
        echo "        https://www.python.org/downloads/macos/"
        echo "      Download the \"macOS 64-bit universal2 installer\", run it, then"
        echo "      double-click start.command again."
        open "https://www.python.org/downloads/macos/" >/dev/null 2>&1 || true
        exit 1
    fi
}

if ! find_python; then
    if [ "$MAC" = "1" ]; then
        install_python_mac
        if ! find_python; then
            echo
            echo "  [X] Python is still not installed. Run the installer to the end,"
            echo "      then double-click start.command again."
            exit 1
        fi
    else
        echo "  [X] Python 3.10 or newer was not found."
        echo "      Install it with your package manager, e.g.:"
        echo "        Ubuntu/Debian:  sudo apt install python3 python3-venv"
        echo "        Fedora:         sudo dnf install python3"
        echo "      Then run ./start.sh again."
        exit 1
    fi
fi

echo "  [1/3] Python found: $("$PYCMD" --version 2>&1)"

# 2. Create the virtual environment the first time (and again if the Python it was made
#    with is gone - an uninstalled or replaced Python leaves a .venv that cannot start).
if [ -d ".venv" ] && ! .venv/bin/python -c 'pass' >/dev/null 2>&1; then
    echo "  The Python this was set up with is gone - setting up again..."
    rm -f ".venv/requirements.lock"
    "$PYCMD" -m venv --clear .venv
elif [ ! -d ".venv" ]; then
    echo "  [2/3] Setting up for the first time - this only happens once..."
    "$PYCMD" -m venv .venv
else
    echo "  [2/3] Environment ready."
fi
VENVPY=".venv/bin/python"

# 3. Install/update dependencies whenever requirements.txt changes.
NEEDINSTALL=0
if [ ! -f ".venv/requirements.lock" ] || ! cmp -s requirements.txt ".venv/requirements.lock"; then
    NEEDINSTALL=1
fi
if [ "$NEEDINSTALL" = "1" ]; then
    echo "  [3/3] Installing components - this can take a couple of minutes the first time..."
    "$VENVPY" -m pip install --upgrade pip
    "$VENVPY" -m pip install -r requirements.txt
    cp -f requirements.txt ".venv/requirements.lock"
else
    echo "  [3/3] Components up to date."
fi

# 4. Safety net: confirm the key packages import; repair once if not.
if ! "$VENVPY" -c "import fastapi, uvicorn, httpx, websockets, watchdog" >/dev/null 2>&1; then
    echo "  Some components are missing - repairing..."
    "$VENVPY" -m pip install -r requirements.txt
    cp -f requirements.txt ".venv/requirements.lock"
    if ! "$VENVPY" -c "import fastapi, uvicorn, httpx, websockets, watchdog" >/dev/null 2>&1; then
        echo "  [X] Components still not working. Please send the messages above for help."
        exit 1
    fi
fi

# 5. Mac only: ffmpeg, and a Hexcast icon on the desktop. Neither stops Hexcast if it fails.
if [ "$MAC" = "1" ]; then
    TOOLS="$HEXCAST_DIR/.venv/mac-tools"
    # Homebrew's folders too: a double-clicked launcher does not always have them on its PATH.
    export PATH="$TOOLS:$PATH:/opt/homebrew/bin:/usr/local/bin"

    # ffmpeg + ffprobe (thumbnails, gif conversion, the audio badge, music tags). Used if
    # already installed; otherwise fetched once into this folder. HEXCAST_NO_FFMPEG=1 skips it.
    if [ -z "${HEXCAST_NO_FFMPEG:-}" ] && { ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; }; then
        case "$(uname -m)" in
            arm64) FFARCH="arm64" ;;
            *)     FFARCH="amd64" ;;
        esac
        echo "  Getting ffmpeg (thumbnails, GIF conversion) - one time, about 60 MB..."
        mkdir -p "$TOOLS"
        FFOK=1
        for tool in ffmpeg ffprobe; do
            if curl -fsSL --connect-timeout 10 --max-time 600 -o "$TOOLS/$tool.zip" \
                    "$MAC_FFMPEG_URL/$FFARCH/release/$tool.zip" \
               && unzip -oq "$TOOLS/$tool.zip" "$tool" -d "$TOOLS" \
               && chmod +x "$TOOLS/$tool" \
               && "$TOOLS/$tool" -version >/dev/null 2>&1; then
                :
            else
                FFOK=0
                rm -f "$TOOLS/$tool"
            fi
            rm -f "$TOOLS/$tool.zip"
        done
        if [ "$FFOK" = "1" ]; then
            echo "  ffmpeg ready."
        else
            echo "  Could not get ffmpeg just now - Hexcast works without it (no thumbnails or"
            echo "  GIF conversion) and tries again next time."
        fi
    fi

    # The first time (and again if this folder is moved): a Hexcast icon on the desktop that
    # starts it with a double-click. Made once - delete the icon and it stays gone.
    MARK=".venv/shortcut.done"
    if [ ! -f "$MARK" ] || [ "$(cat "$MARK" 2>/dev/null)" != "$HEXCAST_DIR" ]; then
        ICON="$HOME/Desktop/Hexcast.command"
        if [ -d "$HOME/Desktop" ] \
           && printf '#!/bin/bash\n# Starts Hexcast. Made by start.sh - safe to delete.\nexec /bin/bash %q\n' "$HEXCAST_DIR/start.sh" > "$ICON" 2>/dev/null \
           && chmod +x "$ICON" 2>/dev/null; then
            printf '%s\n' "$HEXCAST_DIR" > "$MARK"
            echo "  Added a Hexcast icon to your desktop - next time, just double-click it."
        fi
    fi
fi

echo
echo "  Starting Hexcast - leave this window open while you stream."
echo "  Control panel:  http://localhost:4747/"
echo "  Add Twitch, Music, Games and more from the + tab of the control panel."
if [ "$MAC" = "1" ]; then
    echo "  To stop Hexcast: close this window (or press Control + C)."
fi
echo
exec "$VENVPY" hexcast.py
