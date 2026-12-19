#!/bin/bash

# Document-to-Speech Setup Script
# This script sets up the environment and optionally starts the application

set -e

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
cd "$SCRIPT_DIR"

echo "🎵 Document to Speech - Setup & Run"
echo "========================================"
echo ""

# Color output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Check Python: 3.10 - 3.12 (pydub needs the `audioop` module, removed in Python 3.13)
if ! command -v python3 &> /dev/null; then
    echo -e "${RED}❌ Python 3 not found${NC}"
    echo "   Please install Python 3.10, 3.11 or 3.12"
    exit 1
fi

PYTHON_VERSION=$(python3 --version 2>&1 | awk '{print $2}')
if ! python3 -c 'import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] < (3, 13) else 1)'; then
    echo -e "${RED}❌ Python $PYTHON_VERSION is not supported${NC}"
    echo "   Document to Speech needs Python 3.10, 3.11 or 3.12 (3.13+ removed a module pydub needs)."
    exit 1
fi
echo -e "${GREEN}✅ Python${NC} $PYTHON_VERSION"

# --- System tools ----------------------------------------------------------------
# ffmpeg (audio speed/volume/format) and tesseract (OCR for images and scanned PDFs)
# are programs, not Python packages, so pip can't install them. Detect the OS and use
# its package manager; sudo will ask for your password if needed.
system_tools_missing() {
    local missing=""
    { command -v ffmpeg >/dev/null 2>&1 && command -v ffprobe >/dev/null 2>&1; } || missing="$missing ffmpeg"
    command -v tesseract >/dev/null 2>&1 || missing="$missing tesseract"
    echo "$missing"
}

# Sets OS_NAME (for messages) and PKG (brew|apt|dnf|pacman|zypper|winget|choco|scoop|unknown)
detect_os() {
    OS_NAME="unknown"; OS_ID=""; PKG="unknown"
    case "$(uname -s)" in
        Darwin)
            OS_NAME="macOS $(sw_vers -productVersion 2>/dev/null)"
            PKG="brew" ;;
        Linux)
            if [ -r /etc/os-release ]; then
                . /etc/os-release
                OS_NAME="${PRETTY_NAME:-Linux}"
                OS_ID="$ID"
                case " $ID $ID_LIKE " in
                    *" ubuntu "*|*" debian "*) PKG="apt" ;;
                    *" fedora "*|*" rhel "*|*" centos "*) PKG="dnf" ;;
                    *" arch "*) PKG="pacman" ;;
                    *" suse "*|*" opensuse "*) PKG="zypper" ;;
                esac
            fi ;;
        MINGW*|MSYS*|CYGWIN*)
            OS_NAME="Windows ($(uname -s | cut -d_ -f1))"
            if command -v winget >/dev/null 2>&1; then PKG="winget"
            elif command -v choco >/dev/null 2>&1; then PKG="choco"
            elif command -v scoop >/dev/null 2>&1; then PKG="scoop"
            fi ;;
    esac
}

# Ubuntu keeps ffmpeg and tesseract in the "universe" repository, which some
# installs have disabled ("Package 'ffmpeg' has no installation candidate").
UNIVERSE_FILE="/etc/apt/sources.list.d/ubuntu-universe.sources"

apt_can_see_tools() {
    ! apt-cache policy ffmpeg 2>/dev/null | grep -q "Candidate: (none)" \
        && apt-cache policy ffmpeg 2>/dev/null | grep -q "Candidate:" \
        && apt-cache show tesseract-ocr >/dev/null 2>&1
}

ensure_ubuntu_universe() {
    [ "$OS_ID" = "ubuntu" ] || return 0
    apt_can_see_tools && return 0

    echo -e "${YELLOW}ℹ️  ffmpeg and tesseract are in Ubuntu's 'universe' repository, which is disabled"
    echo -e "   on this system. Enabling it (official Ubuntu repository; uses sudo)...${NC}"
    local deb822="/etc/apt/sources.list.d/ubuntu.sources"
    if [ -f "$deb822" ]; then
        # Ubuntu 24.04+ (deb822 format). add-apt-repository can't enable components
        # here (it only edits /etc/apt/sources.list), so add a separate, additive
        # file instead of rewriting ubuntu.sources. Delete it to undo.
        local content
        content=$(python3 "$SCRIPT_DIR/scripts/universe_sources.py" "$deb822")
        if [ -n "$content" ]; then
            printf '%s\n' "$content" | $SUDO tee "$UNIVERSE_FILE" >/dev/null
            echo -e "   Added ${UNIVERSE_FILE}"
        fi
    else
        # Older releases with a one-line sources.list: add-apt-repository works here
        command -v add-apt-repository >/dev/null 2>&1 || $SUDO apt-get install -y software-properties-common
        $SUDO add-apt-repository -y -n universe
    fi
}

install_system_tools() {
    SUDO=""
    [ "$(id -u 2>/dev/null || echo 1)" -ne 0 ] && command -v sudo >/dev/null 2>&1 && SUDO="sudo"

    case "$PKG" in
        brew)
            if ! command -v brew >/dev/null 2>&1; then
                echo -e "${RED}❌ Homebrew is not installed.${NC} Install it from https://brew.sh, then re-run ./SETUP.sh"
                return 1
            fi
            brew install ffmpeg tesseract ;;
        apt)
            ensure_ubuntu_universe
            # A broken third-party repo can make "update" fail; don't let that block the install
            $SUDO apt-get update || echo -e "${YELLOW}⚠️  'apt-get update' reported errors (often a third-party repository); continuing${NC}"
            if ! apt_can_see_tools; then
                echo -e "${RED}❌ apt still can't find ffmpeg/tesseract after enabling 'universe'.${NC}"
                echo "   Check: apt-cache policy ffmpeg   and the files in /etc/apt/sources.list.d/"
                return 1
            fi
            $SUDO apt-get install -y ffmpeg tesseract-ocr tesseract-ocr-eng ;;
        dnf)
            # Fedora ships ffmpeg-free by default; full ffmpeg needs RPM Fusion
            $SUDO dnf install -y ffmpeg-free tesseract tesseract-langpack-eng \
                || $SUDO dnf install -y ffmpeg tesseract tesseract-langpack-eng ;;
        pacman)
            $SUDO pacman -S --needed --noconfirm ffmpeg tesseract tesseract-data-eng ;;
        zypper)
            $SUDO zypper install -y ffmpeg tesseract-ocr tesseract-ocr-traineddata-english ;;
        winget)
            winget install -e --accept-source-agreements --accept-package-agreements Gyan.FFmpeg
            winget install -e --accept-source-agreements --accept-package-agreements UB-Mannheim.TesseractOCR
            echo -e "${YELLOW}ℹ️  Open a new terminal afterwards so Windows picks up the new PATH.${NC}" ;;
        choco)
            choco install -y ffmpeg tesseract ;;
        scoop)
            scoop install ffmpeg tesseract ;;
        *)
            echo -e "${RED}❌ Don't know how to install packages on $OS_NAME.${NC}"
            return 1 ;;
    esac
}

detect_os
echo -e "${GREEN}✅ Detected:${NC} $OS_NAME → package manager: $PKG"

MISSING=$(system_tools_missing)
if [ -z "$MISSING" ]; then
    echo -e "${GREEN}✅ ffmpeg and tesseract${NC} already installed"
else
    echo -e "${BLUE}🔧 Installing system tools:${NC}$MISSING"
    install_system_tools || true
    hash -r 2>/dev/null   # forget cached "command not found" lookups
    MISSING=$(system_tools_missing)
    if [ -n "$MISSING" ]; then
        echo -e "${RED}❌ Could not install:${NC}$MISSING  (on $OS_NAME, using $PKG)"
        echo "   See the installer output above for the reason. Fix it, then run ./SETUP.sh again."
        exit 1
    fi
    echo -e "${GREEN}✅ ffmpeg and tesseract${NC} installed"
fi

# Create virtual environment if it doesn't exist
if [ ! -d "venv" ]; then
    echo -e "${BLUE}📦 Creating virtual environment...${NC}"
    python3 -m venv venv
else
    echo -e "${GREEN}✅ Virtual environment${NC} already exists"
fi

# Activate virtual environment
echo -e "${BLUE}🔄 Activating virtual environment...${NC}"
source venv/bin/activate

# Install/upgrade dependencies from pyproject.toml (runtime deps + the "dev" test tools)
echo -e "${BLUE}📚 Installing Python dependencies...${NC}"
pip install -q -e ".[dev]"

# Frontend test tools (Jest) - needs Node.js
if command -v npm >/dev/null 2>&1; then
    echo -e "${BLUE}📚 Installing frontend test dependencies...${NC}"
    npm install --no-audit --no-fund --silent
else
    echo -e "${YELLOW}⚠️  npm${NC} not found - install Node.js to run frontend tests (required by the pre-commit hook)"
fi

# Enable the tracked pre-commit hook (tests + coverage must pass to commit)
if [ -d .git ]; then
    git config core.hooksPath .githooks
    echo -e "${GREEN}✅ Pre-commit hook${NC} enabled (tests + coverage run on every commit)"
fi

# --- Settings (.env) ---------------------------------------------------------------
# Every setting the program reads lives in .env (see backend/config.py). A new .env gets
# the defaults below; an existing one is never overwritten - settings it is missing (for
# example ones added by an update) are appended with their defaults. Edit .env to override.
ENV_DEFAULTS_TEXT=$(cat <<'ENV_DEFAULTS'
# Network
HOST=0.0.0.0
BACKEND_PORT=5000
FRONTEND_PORT=8080
# Where each job keeps its document and audio (relative to the project folder)
JOBS_DIR=jobs
# Logging: DEBUG, INFO, WARNING, ERROR or CRITICAL. LOG_FILE empty = console only
LOG_LEVEL=INFO
LOG_FILE=logs/document_to_speech.log
# Upload limit (MB per request)
MAX_UPLOAD_MB=100
# Conversion defaults and limits
DEFAULT_ENGINE=gtts
SPEED_MIN=0.5
SPEED_MAX=2.0
DEFAULT_SPEED=1.0
# Text goes to the TTS engine in pieces of this many characters
TTS_CHUNK_CHARS=1000
# A piece that fails (rate limit, network) is retried this many times, waiting
# BASE, 2x BASE, 4x BASE ... seconds (at most MAX) between tries
TTS_MAX_RETRIES=5
TTS_BACKOFF_BASE_SECONDS=2
TTS_BACKOFF_MAX_SECONDS=60
# Audio and OCR
OCR_SCALE=1.7
TARGET_LOUDNESS_DBFS=-20
SYSTEM_TTS_RATE=150
SYSTEM_TTS_VOLUME=0.9
ENV_DEFAULTS
)

if [ ! -f .env ]; then
    printf '%s\n' "$ENV_DEFAULTS_TEXT" > .env
    echo -e "${GREEN}✅ Settings${NC} written to .env with the defaults (edit it to override)"
else
    added=0
    while IFS= read -r line; do
        case "$line" in ''|'#'*) continue ;; esac
        if ! grep -q "^${line%%=*}=" .env; then
            printf '%s\n' "$line" >> .env
            added=$((added + 1))
        fi
    done <<< "$ENV_DEFAULTS_TEXT"
    if [ "$added" -gt 0 ]; then
        echo -e "${GREEN}✅ Settings${NC}: added $added missing default(s) to your existing .env"
    else
        echo -e "${GREEN}✅ Settings${NC} (.env) already up to date"
    fi
fi

echo ""
echo -e "${GREEN}✅ Setup complete!${NC}"
echo ""
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""
echo "🚀 Ready to start the application!"
echo ""
echo "Start the backend API and web UI together (opens your browser):"
echo -e "  ${BLUE}./start.sh${NC}"
echo ""
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""

# start.sh calls "SETUP.sh --no-start" when it finds missing tools
if [ "${1:-}" != "--no-start" ]; then
    read -p "Start it now? (y/n) " -n 1 -r
    echo
    if [[ $REPLY =~ ^[Yy]$ ]]; then
        exec ./start.sh
    fi
fi
