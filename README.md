# Document to Speech Converter

Convert PDFs, ebooks, Word/OpenDocument files, web pages, Markdown, plain text, and images to high-quality audio with a modern web UI and powerful REST API. Supports multiple TTS engines, batch processing, and async job management.

## ✨ Features

### 🖥️ Modern Web UI
- Drag-and-drop upload for documents, ebooks, web pages, and images
- Real-time TTS engine & voice selection
- Speed control (0.5x - 2.0x)
- Batch file processing
- Live job status with progress bar and estimated time remaining
- Jobs (and their audio) persist between sessions
- One-click audio download

### 🔌 REST API
- Single & batch file conversion endpoints
- Async job queue for large documents; unfinished jobs resume after a restart
- Voice listing by engine
- Job status polling
- Direct audio file downloads
- JSON responses for easy integration

### ⚙️ Multiple TTS Engines
- **Google TTS** - Online, high quality, 15+ languages
- **System TTS** - Offline, fast, Windows/macOS/Linux compatible
- **Pluggable architecture** - Ready for ElevenLabs, Coqui, etc.

### 📄 Supported File Types

| Type | Extensions | How text is extracted |
|------|-----------|-----------------------|
| PDF & ebooks | `.pdf` `.epub` `.mobi` `.fb2` `.xps` | PyMuPDF, with OCR fallback for scanned/image-only pages |
| Word & office | `.docx` `.odt` `.rtf` | python-docx / odfpy / striprtf (tables read in place) |
| Web & Markdown | `.html` `.htm` `.md` `.markdown` | Visible prose only — scripts, styles, navigation, and code blocks are skipped |
| Plain text | `.txt` | Read directly (UTF-8, falls back to Windows-1252) |
| Images | `.png` `.jpg` `.jpeg` `.tif` `.tiff` `.bmp` `.gif` `.webp` | Tesseract OCR (multi-page TIFFs supported) — requires Tesseract installed |

### 🎵 Audio Processing
- Speed adjustment (0.5x - 2.0x)
- Volume normalization
- Multiple output formats (MP3, WAV, M4B)
- Chapter splitting support
- Audio metadata retrieval

---

## 🚀 Quick Start

### Prerequisites
- Python 3.8+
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
- ✅ Create a Python virtual environment and install all dependencies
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
pip install -r requirements-dev.txt   # first time, or after requirements change
```

**Windows — Command Prompt:**
```bat
python -m venv venv
venv\Scripts\activate.bat
pip install -r requirements-dev.txt
```

**Windows — PowerShell:**
```powershell
python -m venv venv
venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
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
venv/bin/python -m pip install --force-reinstall pip -r requirements-dev.txt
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
| `FRONTEND_PORT=8090 ./start.sh` | Serve the UI on another port if 8080 is taken |

> **Which link do I open?** The web UI (port 8080). The `Running on http://...:5000`
> lines Flask prints are the **backend API**. Opening one shows a JSON health status
> with a link to the UI, not the app itself.

The UI talks to the API on whatever host it was loaded from, so you can also open
`http://<your-computer's-IP>:8080` from a phone or another computer on your network.

**Manual startup** (two terminals, venv active in both):
```bash
python run.py                                    # Terminal 1: backend API on :5000
python -m http.server 8080 --directory frontend  # Terminal 2: web UI on :8080
```

### Troubleshooting Startup

**"Port ... is already in use"?**
- Port 5000: Document to Speech (or another app) is already running. Stop it first.
- Port 8080: another program uses it. Run `FRONTEND_PORT=8090 ./start.sh`.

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
3. **Process**: Click "Convert" to start processing
4. **Monitor**: Check the Jobs tab for real-time status
5. **Download**: Get your audio file when ready

### REST API

See [API.md](./API.md) for complete endpoint documentation.

#### Convert a Single File
```bash
curl -X POST http://localhost:5000/api/convert \
  -F "file=@document.pdf" \
  -F "engine=gtts" \
  -F "voice=en" \
  -F "speed=1.2" \
  -F "async=true"
```

#### Batch Processing
```bash
curl -X POST http://localhost:5000/api/batch \
  -F "files=@report.pdf" \
  -F "files=@notes.md" \
  -F "files=@scan.png" \
  -F "engine=gtts" \
  -F "speed=1.0"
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
├── job.json        # status, settings, progress and timings
├── report.pdf      # the original document you uploaded
└── report.mp3      # the finished audio (named after the document)
```

- The **Jobs** tab lists everything in `jobs/`, including conversions from earlier sessions.
- Jobs that were still queued, or interrupted mid-conversion, **resume automatically**
  when the server starts again.
- The ETA starts from typical speeds and then learns from conversions finished on your
  machine, so it gets more accurate the more you use it.
- To free up space, delete a job's folder (or all of `jobs/`) while the app is stopped.

---

## 🧪 Testing

| Suite | Location | Tool | Minimum coverage | Config |
|-------|----------|------|------------------|--------|
| Backend | `tests/` | [pytest](https://docs.pytest.org/) + [pytest-cov](https://pytest-cov.readthedocs.io/) | 80% (lines + branches of `backend/`) | `pyproject.toml` |
| Frontend | `frontend-tests/` | [Jest](https://jestjs.io/) + jsdom | 60% (statements, branches, functions, lines of `frontend/`) | `package.json` |

**Backend** (virtual environment active):
```bash
pip install -r requirements-dev.txt   # once (SETUP.sh does this)
pytest                                # all tests + coverage report
pytest --cov-report=html              # browsable report in htmlcov/index.html
```

**Frontend** (requires [Node.js](https://nodejs.org/)):
```bash
npm install                           # once (SETUP.sh does this)
npm test                              # all tests + coverage; HTML report in coverage-frontend/
```

Neither suite needs network, ffmpeg, or Tesseract: speech synthesis, OCR, and (for the
frontend) the backend API are mocked. The frontend tests load the real `index.html`
and drive it like a user would: adding/removing files, converting, reading job status.

### Pre-commit hook

A tracked hook in `.githooks/pre-commit` runs **both** suites before every commit,
prints how long each took (plus the slowest backend tests), and blocks the commit if
any test fails or either suite is under its coverage threshold. `SETUP.sh`
enables it; to enable it manually (once per clone):

```bash
git config core.hooksPath .githooks
```

In an emergency you can skip it with `git commit --no-verify`.

---

## 📁 Project Structure

```
.
├── backend/                          # Flask API server
│   ├── app.py                       # Main API application
│   ├── converters/
│   │   ├── document_processor.py   # Picks an extractor per file type
│   │   ├── pdf_processor.py        # PDF/ebook extraction + OCR
│   │   ├── pipeline.py             # Extract → speak → post-process
│   │   ├── tts_engine.py           # TTS abstraction layer
│   │   └── audio_processor.py      # Speed, volume, format conversion
│   ├── frontend_server.py          # Serves the UI + its config.js (used by start.sh)
│   └── tasks/
│       └── job_queue.py            # Persistent jobs, background queue, ETA
├── frontend/
│   ├── index.html                  # Modern web UI (no build required)
│   └── app.js                      # UI behaviour
├── frontend-tests/                  # Jest suite (run: npm test)
├── examples/                        # Integration examples & scripts
├── legacy/                          # Original simple scripts
├── jobs/                            # One folder per job: document, audio, status (git-ignored)
├── tests/                           # pytest suite (run: pytest)
├── .githooks/pre-commit             # Runs both test suites + coverage before each commit
├── requirements.txt                # Python dependencies
├── requirements-dev.txt            # + pytest, pytest-cov
├── pyproject.toml                  # pytest & coverage config (80% minimum)
├── package.json                    # Jest config (60% minimum)
├── SETUP.sh                        # Quick setup script
├── start.sh                        # Starts backend + UI, opens browser
├── API.md                          # REST API documentation
└── README.md                       # This file
```

---

## 🔧 Configuration

### Environment Variables

```bash
export FLASK_ENV=production
export FLASK_HOST=0.0.0.0
export FLASK_PORT=5000
export MAX_FILE_SIZE=100  # MB
```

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
pip install -r requirements.txt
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
```bash
# Run in debug mode for detailed logs
python backend/app.py --debug
```

### Slow Conversion
- Use `system` TTS for offline mode
- Set speed to 1.2-1.5x
- Use async mode for files >10MB

---

## 📚 Documentation

- **[API.md](./API.md)** - Complete REST API reference
- **[examples/](./examples/)** - Integration examples & scripts
- **[legacy/](./legacy/)** - Original simple CLI scripts

---

## 🛣️ Roadmap

### Completed ✅
- Web UI with drag-and-drop upload
- REST API with async job queue
- Multiple TTS engines
- Audio post-processing
- Batch file conversion

### Coming Soon 🔜
- [ ] ElevenLabs TTS integration (ultra-high quality voices)
- [ ] Coqui TTS support (open-source neural voices)
- [ ] Cloud storage integration (AWS S3, Google Drive)
- [ ] Podcast platform publishing
- [ ] Advanced text preprocessing & cleanup
- [ ] Conversation history & analytics
- [ ] Docker containerization
- [ ] Webhook notifications
- [ ] Authentication & multi-user support
- [ ] Chapter management & metadata

---

## 💡 Examples

### Python Integration
```python
import requests

# Single file conversion
response = requests.post(
    "http://localhost:5000/api/convert",
    files={"file": open("document.pdf", "rb")},
    data={
        "engine": "gtts",
        "voice": "en",
        "speed": 1.2,
        "async": True
    }
)

job_id = response.json()["job_id"]
print(f"Job queued: {job_id}")
```

### JavaScript Integration
```javascript
const formData = new FormData();
formData.append("file", pdfFile);
formData.append("engine", "gtts");
formData.append("speed", 1.2);
formData.append("async", true);

const response = await fetch("http://localhost:5000/api/convert", {
  method: "POST",
  body: formData
});

const job = await response.json();
console.log(`Job ID: ${job.job_id}`);
```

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
