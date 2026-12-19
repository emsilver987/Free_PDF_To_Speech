# Document to Speech Converter

Convert PDFs, ebooks, Word/OpenDocument files, web pages, Markdown, plain text, and images to high-quality audio with a modern web UI and powerful REST API. Supports multiple TTS engines, multi-file uploads, and a persistent job queue that never converts the same file twice.

## ✨ Features

### 🖥️ Modern Web UI
- Drag-and-drop upload for documents, ebooks, web pages, and images
- Engine, voice and speed selection; every input is validated in the browser before upload,
  using the limits the backend reports (`/api/options`)
- Several files at once
- Live job status: progress bar, "part X of Y", time remaining, and a visible notice while a
  rate-limited part is being retried
- Tells you to wait if you submit a file that is already converting, and reuses the audio
  of a file that was already converted (nothing is processed twice)
- Jobs (and their audio) persist between sessions
- One-click audio download

### 🔌 REST API
- One `/api/convert` endpoint for one or many files; every conversion is queued
- A single background worker processes jobs one at a time, in order; unfinished jobs resume after a restart
- Input validation (speed range, engine, voice, file type, empty files) before anything is queued
- Duplicate detection against the jobs folder (same content + engine + voice + speed)
- Voice listing by engine, job status polling, direct audio downloads
- JSON responses throughout

### ⚙️ Multiple TTS Engines
- **Google TTS** - Online, high quality, multiple languages
- **System TTS** - Offline, fast, Windows/macOS/Linux compatible
- **Text cleanup** - before reading aloud, page numbers, running headers/footers, citation
  brackets like `[12]`, footnote marks and hyphenation breaks are removed, and (English only)
  abbreviations like "e.g." and "Dr." are spelled out; turn it off with `TEXT_CLEANUP=false`
- **Chunked synthesis** - text is split at paragraph/sentence boundaries before it is sent
  to the engine, so long books work
- **Rate-limit handling** - a chunk that is rate limited (or hits a network error) is retried
  with exponential backoff before the job gives up
- **Resume from where it stopped** - finished audio parts are kept, so a job that fails at part
  90 of 100 (or is interrupted by a restart) only redoes the missing parts

### 📄 Supported File Types

| Type | Extensions | How text is extracted |
|------|-----------|-----------------------|
| PDF & ebooks | `.pdf` `.epub` `.mobi` `.fb2` `.xps` | PyMuPDF, with OCR fallback for scanned/image-only pages |
| Word & office | `.docx` `.odt` `.rtf` | python-docx / odfpy / striprtf (tables read in place) |
| Web & Markdown | `.html` `.htm` `.md` `.markdown` | Visible prose only — scripts, styles, navigation, and code blocks are skipped |
| Plain text | `.txt` | Read directly (UTF-8, falls back to Windows-1252) |
| Images | `.png` `.jpg` `.jpeg` `.tif` `.tiff` `.bmp` `.gif` `.webp` | Tesseract OCR (multi-page TIFFs supported) — requires Tesseract installed |

### 🎵 Audio Processing
- Speed adjustment (0.5x - 2.0x by default)
- Volume normalization
- MP3 output

---

## 🚀 Quick Start

### Prerequisites
- **Python 3.10, 3.11 or 3.12** (developed on 3.12; 3.13+ is not supported because pydub needs
  the `audioop` module that Python 3.13 removed)
- FFmpeg and Tesseract OCR: **`SETUP.sh` installs these for you** (via Homebrew,
  apt, dnf, pacman or zypper; it may ask for your password)

### Installation

```bash
# Clone and navigate
git clone https://github.com/emsilver987/Free_PDF_To_Speech.git
cd Free_PDF_To_Speech

# Run one-time setup (installs system tools + Python dependencies)
chmod +x SETUP.sh
./SETUP.sh
```

> On Windows, `SETUP.sh` won't run natively — follow the Windows steps in
> [Virtual Environment](#-virtual-environment) below instead.

The setup script will:
- ✅ Install ffmpeg and tesseract with your system's package manager (stops with clear
  instructions if it can't)
- ✅ Create a Python virtual environment and install the dependencies from `pyproject.toml`
- ✅ Create your `.env` from `.env.example` if it doesn't exist (an existing `.env` is never touched)
- ✅ Install the test tools and enable the pre-commit hook
- ✅ Offer to start the app

If `./start.sh` ever finds ffmpeg or tesseract missing, it offers to run `SETUP.sh` for you.

> **Ubuntu note:** ffmpeg and tesseract live in Ubuntu's `universe` repository. If it's
> disabled, `SETUP.sh` enables it by adding `/etc/apt/sources.list.d/ubuntu-universe.sources`
> (your existing `ubuntu.sources` is left untouched; delete the new file to undo).

### 🐍 Virtual Environment

All Python dependencies live in a virtual environment in `venv/`. **Activate it in every
new terminal** before running the backend or installing packages. Your prompt will show
`(venv)` when it's active.

**Linux / macOS** (bash or zsh):
```bash
python3 -m venv venv          # first time only
source venv/bin/activate
pip install -e ".[dev]"            # first time, or after pyproject.toml changes
```

**Windows — Command Prompt:**
```bat
python -m venv venv
venv\Scripts\activate.bat
pip install -e ".[dev]"
```

**Windows — PowerShell:**
```powershell
python -m venv venv
venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```
If PowerShell says running scripts is disabled, allow local scripts for your user once,
then activate again:
```powershell
Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned
```

**Leaving the environment** (all platforms): `deactivate`

**Moved or renamed the project folder?** A venv stores its absolute path, so after a
move `pip`, `flask`, and `activate` stop working (errors like
`cannot execute: required file not found` or `bad interpreter`). Repair it in place
without deleting anything:
```bash
python3 -m venv venv                                   # rewrites activate scripts
venv/bin/python -m pip install --force-reinstall pip -e ".[dev]"
```
(On Windows use `python` and `venv\Scripts\python`.)

### Starting the Application

One command starts the backend API and the web UI, waits until the API is healthy,
and opens the UI in your browser:

```bash
./start.sh
```

```
================================================================
  ✅ Document to Speech is running

  👉 Web UI (open this):  http://localhost:8080
     Backend API:         http://localhost:5000/api
     API health check:    http://localhost:5000/api/health
================================================================
```

Press **Ctrl+C** to stop both servers. Output from each server is prefixed with
`[backend]` or `[frontend]`.

| Option | Effect |
|--------|--------|
| `./start.sh --no-browser` | Don't open a browser (e.g. over SSH) |
| `FRONTEND_PORT=8090 ./start.sh` | Serve the UI on another port for this run (or set `FRONTEND_PORT` in `.env`) |

> **Which link do I open?** The web UI (port 8080). The `Running on http://...:5000`
> lines Flask prints are the **backend API**. Opening one shows a JSON health status
> with a link to the UI, not the app itself.

The UI talks to the API on whatever host it was loaded from, so you can also open
`http://<your-computer's-IP>:8080` from a phone or another computer on your network.

**Manual startup** (two terminals, venv active in both):
```bash
python run.py                          # Terminal 1: backend API (BACKEND_PORT in .env, default 5000)
python -m backend.frontend_server      # Terminal 2: web UI (FRONTEND_PORT in .env, default 8080)
```

### Troubleshooting Startup

**"Port ... is already in use"?**
- Port 5000: Document to Speech (or another app) is already running. Stop it first.
- Port 8080: another program uses it. Run `FRONTEND_PORT=8090 ./start.sh`.
- `start.sh` already moves to the next free port on its own and tells you when it does.

**"API Unavailable" banner in the UI?**
- Check that http://localhost:5000/api/health returns a response.
- If you started the servers manually, make sure `python run.py` is still running.

**"Permission denied" on SETUP.sh?**
```bash
chmod +x SETUP.sh
./SETUP.sh
```

**Windows users:**
`start.sh` needs a bash shell: run it from Git Bash, or use the **manual startup**
steps above in two Command Prompt/PowerShell windows (with the venv activated, see
[Virtual Environment](#-virtual-environment)).

---

## 📖 Usage

### Web UI

1. **Upload files**: Drag documents, ebooks, web pages, or images into the drop zone, or click to browse
2. **Configure**: Select TTS engine, voice, and playback speed
3. **Convert**: Click "Convert". The files are validated first (type, size, empty files,
   speed, engine, voice), then queued
4. **Monitor**: The Jobs tab shows each job's progress, "part X of Y" and time remaining.
   It polls the server every 2 seconds while anything is queued or running, because a
   conversion takes minutes and the upload request returns immediately
5. **Download**: Get your audio file when ready

**Submitting the same file twice:** if a file with the same content and settings is already
queued or converting, the UI tells you to wait for it to finish and nothing new is queued.
If it was already converted, nothing is processed again — download the existing audio
from the Jobs tab. Changing the engine, voice or speed counts as a different conversion.

### REST API

See [API.md](./API.md) for complete endpoint documentation.

#### Convert One or Many Files
```bash
curl -X POST http://localhost:5000/api/convert \
  -F "files=@report.pdf" \
  -F "files=@notes.md" \
  -F "engine=gtts" \
  -F "voice=en" \
  -F "speed=1.2"
```

#### Check Job Status
```bash
curl http://localhost:5000/api/jobs/{job_id}   # one job (includes progress/ETA fields)
curl http://localhost:5000/api/jobs            # every job, newest first
```

### 💾 Jobs Persist Between Sessions

Every conversion gets its own folder in `jobs/` (at the project root, git-ignored):

```
jobs/<job_id>/
├── job.json        # status, settings, progress, timings and a fingerprint of the conversion
├── report.pdf      # the original document you uploaded
├── report.mp3      # the finished audio (named after the document)
└── parts/          # only while unfinished: the audio parts completed so far (see below)
```

- Audio is made in parts. The finished ones are kept in `parts/` for as long as the job is
  unfinished or failed; running or restarting the job reuses them and synthesizes only what is
  missing (the Jobs tab shows how many parts were reused). They are only reused if the text,
  voice, engine and `TTS_CHUNK_CHARS` are unchanged, and are deleted once the audio is joined.
- The **Jobs** tab lists everything in `jobs/`, including conversions from earlier sessions.
- Jobs that were still queued, or interrupted mid-conversion, **resume automatically**
  when the server starts again.
- The ETA starts from typical speeds and then learns from conversions finished on your
  machine, so it gets more accurate the more you use it.
- The `fingerprint` (file content + engine + voice + speed) is how duplicate submissions are
  recognised, so renaming a file doesn't make it a new conversion.
- To free up space, delete a job's folder (or all of `jobs/`) while the app is stopped.

---

## 🧪 Testing

| Suite | Location | Tool | Minimum coverage | Config |
|-------|----------|------|------------------|--------|
| Backend | `tests/` | [pytest](https://docs.pytest.org/) + [pytest-cov](https://pytest-cov.readthedocs.io/) | 80% (lines + branches of `backend/`) | `pyproject.toml` |
| Frontend | `frontend-tests/` | [Jest](https://jestjs.io/) + jsdom | 60% (statements, branches, functions, lines of `frontend/`) | `package.json` |

**Backend** (virtual environment active):
```bash
pip install -e ".[dev]"            # once (SETUP.sh does this)
pytest                                # all tests + coverage report
pytest --cov-report=html              # browsable report in htmlcov/index.html
```

**Frontend** (requires [Node.js](https://nodejs.org/)):
```bash
npm install                           # once (SETUP.sh does this)
npm test                              # all tests + coverage; HTML report in coverage-frontend/
```

Neither suite needs network: speech synthesis, OCR, and (for the frontend) the backend API
are mocked, and the backend suite fails any test that tries to reach the real Google TTS
service. The frontend tests load the real `index.html`
and drive it like a user would: adding/removing files, converting, reading job status.

### Pre-commit hook

A tracked hook in `.githooks/pre-commit` runs **both** suites before every commit,
prints how long each took (plus the slowest backend tests), and blocks the commit if
any test fails or either suite is under its coverage threshold. `SETUP.sh`
enables it; to enable it manually (once per clone):

```bash
git config core.hooksPath .githooks
```

Never bypass the hook (`--no-verify`): fix the failing test or coverage drop instead.

---

## 📁 Project Structure

```
.
├── backend/                          # Flask API server (a Python package)
│   ├── app.py                       # create_app() factory + the REST endpoints
│   ├── config.py                    # Settings, read from .env / the environment
│   ├── logging_config.py            # Console + rotating-file logging
│   ├── converters/
│   │   ├── document_processor.py   # Picks an extractor per file type
│   │   ├── pdf_processor.py        # PDF/ebook extraction + OCR
│   │   ├── text_cleanup.py         # Removes page furniture, citations, footnote marks
│   │   ├── chunking.py             # Splits text at natural boundaries
│   │   ├── backoff.py              # Exponential-backoff retries
│   │   ├── tts_engine.py           # Engines (Google, system) + chunked synthesis
│   │   ├── audio_processor.py      # Joins parts; speed, volume, MP3 export
│   │   └── pipeline.py             # Extract → chunk → speak → post-process
│   ├── frontend_server.py          # Serves the UI + its config.js (used by start.sh)
│   └── tasks/
│       └── job_queue.py            # Persistent jobs, worker, duplicate check, ETA, resume
├── frontend/
│   ├── index.html                  # Web UI (no build required)
│   └── app.js                      # UI behaviour and input validation
├── frontend-tests/                  # Jest suite (run: npm test)
├── tests/                           # pytest suite (run: pytest)
├── jobs/                            # One folder per job: document, audio, status (git-ignored)
├── logs/                            # Rotating log file (git-ignored)
├── .env.example                     # Default settings (tracked); SETUP.sh copies it to .env
├── .env                             # Your settings (git-ignored; read at runtime)
├── .githooks/pre-commit             # Runs both test suites + coverage before each commit
├── pyproject.toml                  # Dependencies, pytest & coverage config (80% minimum)
├── package.json                    # Jest config (60% minimum)
├── run.py                          # Starts the backend API
├── SETUP.sh                        # One-time setup
├── start.sh                        # Starts backend + UI, opens browser
├── API.md                          # REST API documentation
└── README.md                       # This file
```

---

## 🔧 Configuration

### Settings (`.env`)

The defaults live in the tracked `.env.example`. `SETUP.sh` copies it to your own `.env` (git-ignored,
so it's the place for anything private) the first time and never overwrites it afterwards. At
start-up `backend/config.py` reads `.env.example`, then `.env`, then real environment variables,
each overriding the last, so a key missing from an older `.env` falls back to its default. Nothing
is repeated in the code. Edit `.env` and restart to change a value; the comments in the file
explain each one. One-off override: `FRONTEND_PORT=8090 ./start.sh`. An invalid value stops the
server at start-up with a message naming it.

| Setting | Default | Meaning |
|---------|---------|---------|
| `HOST` | `0.0.0.0` | Interface both servers listen on |
| `BACKEND_PORT` / `FRONTEND_PORT` | `5000` / `8080` | Preferred ports (`start.sh` moves on if taken) |
| `JOBS_DIR` | `jobs` | Where jobs are stored (relative to the project folder) |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `LOG_FILE` | `logs/document_to_speech.log` | Rotating log file; empty = console only |
| `MAX_UPLOAD_MB` | `100` | Upload limit per request |
| `DEFAULT_ENGINE` | `gtts` | Engine used when none is given |
| `SPEED_MIN` / `SPEED_MAX` / `DEFAULT_SPEED` | `0.5` / `2.0` / `1.0` | Allowed speed range (the UI slider follows it) |
| `TEXT_CLEANUP` | `true` | Clean extracted text before reading it aloud (see below) |
| `TTS_CHUNK_CHARS` | `1000` | Size of the text pieces sent to the TTS engine |
| `TTS_MAX_RETRIES` | `5` | Retries per piece on a rate limit or network error |
| `TTS_BACKOFF_BASE_SECONDS` | `2` | First wait; doubles each retry (2, 4, 8, 16, 32 s) |
| `TTS_BACKOFF_MAX_SECONDS` | `60` | Longest single wait |
| `OCR_SCALE` | `1.7` | Render scale for OCR of scanned pages |
| `TARGET_LOUDNESS_DBFS` | `-20` | Volume normalization target |
| `SYSTEM_TTS_RATE` / `SYSTEM_TTS_VOLUME` | `150` / `0.9` | System voice speed (words/min) and volume |

### Text cleanup

With `TEXT_CLEANUP=true` the extracted text is tidied before it is chunked and spoken. PDFs and
ebooks keep their page boundaries through extraction, which is how running headers and footers
(a short line at the top or bottom of at least 40% of the pages, and at least 3) are found.
Removed: those headers/footers, page numbers (`12`, `- 12 -`, `Page 12 of 340`, roman numerals on
their own at a page edge), citation brackets (`[12]`, `[1, 2]`, `[3-5]`), superscript footnote marks
after words, and hyphenation breaks (`exam-` / `ple` becomes `example`). For English voices
`e.g.`, `i.e.`, `etc.`, `vs.`, `Dr.`, `Mr.`, `Mrs.`, `Ms.`, `Prof.` and `Fig.` are spelled out.
Rules are deliberately narrow, and if cleanup would leave nothing the original text is used. How
much was removed is logged. Switching the setting counts as a different conversion, so a file
converted with cleanup on is converted again (not reused) after you turn it off.

### Logging

Both servers log to the console (prefixed `[backend]` / `[frontend]` by `start.sh`) and to
`logs/document_to_speech.log` (5 MB files, 3 kept). Each retry, failed job and rejected
request is logged with its reason.

### TTS Engine Configuration

**Google TTS** (default):
- Requires internet connection
- Best for high-quality audio
- Supports 15+ languages
- No API key needed

**System TTS** (offline):
- No internet required
- Faster processing
- Good for quick conversions
- Windows/macOS/Linux compatible

---

## 🐛 Troubleshooting

### Module Import Errors
Make sure the virtual environment is activated (see
[Virtual Environment](#-virtual-environment)), then reinstall dependencies:
```bash
pip install -e ".[dev]"
```

### "Couldn't find ffmpeg"
```bash
# macOS
brew install ffmpeg

# Ubuntu/Debian
sudo apt install ffmpeg

# Windows: Download from https://ffmpeg.org/download.html
```

### "Tesseract not found" (images / OCR)
```bash
# macOS
brew install tesseract

# Ubuntu/Debian
sudo apt install tesseract-ocr

# Windows: https://github.com/UB-Mannheim/tesseract/wiki
```

### API Returns 500 Errors
Check `logs/document_to_speech.log` (the full traceback is there), or run with
`LOG_LEVEL=DEBUG python run.py --debug`.

### A job fails with "rate limiting requests" / "request failed"
Google TTS throttled or couldn't be reached. Each piece is already retried with growing
waits; if it still fails, raise `TTS_MAX_RETRIES` / `TTS_BACKOFF_MAX_SECONDS` in `.env`,
lower `TTS_CHUNK_CHARS`, or use the offline `system` engine. Submitting the file again
retries it (failed jobs aren't treated as duplicates).

### Slow Conversion
- Use `system` TTS for offline mode (much faster than Google TTS)

---

## 📚 Documentation

- **[API.md](./API.md)** - Complete REST API reference

---

## 🛣️ Roadmap

### Completed ✅
- Web UI with drag-and-drop upload
- REST API with a persistent, single-worker job queue
- Multiple TTS engines
- Audio post-processing
- Multi-file conversion
- Chunked synthesis with exponential backoff on rate limits
- Input validation (backend and UI) and duplicate-conversion detection
- Settings in `.env`, application factory, logging

### Coming Soon 🔜
- [ ] ElevenLabs TTS integration (ultra-high quality voices)
- [ ] Coqui TTS support (open-source neural voices)
- [ ] Cloud storage integration (AWS S3, Google Drive)
- [ ] Podcast platform publishing
- [ ] Advanced text preprocessing & cleanup (headers/footers, page numbers, footnotes)
- [ ] Conversation history & analytics
- [ ] Docker containerization
- [ ] Webhook notifications
- [ ] Authentication & multi-user support
- [ ] Chapter management & metadata

---

## 🤝 Contributing

Contributions welcome! Feel free to:
- Report bugs
- Suggest features
- Submit pull requests
- Improve documentation

---

## 📄 License

MIT License - See [LICENSE](./LICENSE) file

---

## 🙏 Credits

Built on top of:
- [PyMuPDF](https://pymupdf.readthedocs.io/) - PDF & ebook processing
- [Beautiful Soup](https://www.crummy.com/software/BeautifulSoup/) & [Python-Markdown](https://python-markdown.github.io/) - HTML/Markdown text
- [python-docx](https://python-docx.readthedocs.io/), [odfpy](https://github.com/eea/odfpy), [striprtf](https://github.com/joshy/striprtf) - Office documents
- [gTTS](https://gtts.readthedocs.io/) - Google Text-to-Speech
- [pyttsx3](https://pyttsx3.readthedocs.io/) - Offline TTS
- [pydub](https://github.com/jiaaro/pydub) - Audio processing
- [pytesseract](https://github.com/madmaze/pytesseract) - OCR

---

## 📞 Support

- **Issues**: Open a GitHub issue for bugs or features
- **Discussions**: Check discussions for questions
- **Docs**: See [API.md](./API.md) for detailed endpoint docs
