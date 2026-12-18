# Document to Speech Converter

Convert PDFs, ebooks, Word/OpenDocument files, web pages, Markdown, plain text, and images to high-quality audio with a modern web UI and powerful REST API. Supports multiple TTS engines, batch processing, and async job management.

## ✨ Features

### 🖥️ Modern Web UI
- Drag-and-drop upload for documents, ebooks, web pages, and images
- Real-time TTS engine & voice selection
- Speed control (0.5x - 2.0x)
- Batch file processing
- Live job status tracking
- One-click audio download

### 🔌 REST API
- Single & batch file conversion endpoints
- Async job queue for large documents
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
- FFmpeg (audio processing)
- Tesseract OCR (for images and scanned PDFs)

### Installation

```bash
# Clone and navigate
git clone https://github.com/emsilver987/Free_PDF_To_Speech.git
cd Free_PDF_To_Speech

# Run one-time setup (installs dependencies, creates directories)
chmod +x SETUP.sh
./SETUP.sh
```

> On Windows, `SETUP.sh` won't run natively — follow the Windows steps in
> [Virtual Environment](#-virtual-environment) below instead.

The setup script will:
- ✅ Create a Python virtual environment
- ✅ Install all dependencies
- ✅ Create runtime directories (uploads/, outputs/, jobs/)
- ✅ Check for system dependencies (ffmpeg, tesseract)
- ✅ Show startup instructions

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

The application needs **TWO terminals** running simultaneously.

**Option 1: Using the provided startup scripts**

Terminal 1 (Backend API):
```bash
./start.sh
# Runs on http://localhost:5000
```

Terminal 2 (Frontend Web UI):
```bash
./start-frontend.sh
# Runs on http://localhost:8080
```

**Option 2: Manual startup**

Terminal 1 (Backend API):
```bash
source venv/bin/activate
python run.py
# API runs on http://localhost:5000
```

Terminal 2 (Frontend):
```bash
source venv/bin/activate
python -m http.server 8080 --directory frontend
# UI runs on http://localhost:8080
```

Then **open your browser to:** `http://localhost:8080`

### Troubleshooting Startup

**"API Unavailable" error in UI?**
- Make sure backend is running: `python run.py` in Terminal 1
- Check that http://localhost:5000/api/health returns a response
- Both terminals must be active simultaneously

**"Permission denied" on SETUP.sh?**
```bash
chmod +x SETUP.sh
./SETUP.sh
```

**Windows users:**
The `.sh` scripts don't run natively. Activate the venv (see
[Virtual Environment](#-virtual-environment)) in two terminals, then run
`python run.py` in one and `python -m http.server 8080 --directory frontend` in the other.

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
curl http://localhost:5000/api/jobs/{job_id}
```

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
│   └── tasks/
│       └── job_queue.py            # Async job processing
├── frontend/
│   ├── index.html                  # Modern web UI (no build required)
│   └── app.js                      # UI behaviour
├── frontend-tests/                  # Jest suite (run: npm test)
├── examples/                        # Integration examples & scripts
├── legacy/                          # Original simple scripts
├── uploads/                         # Temporary uploads
├── outputs/                         # Generated audio files
├── jobs/                            # Job metadata & history
├── tests/                           # pytest suite (run: pytest)
├── .githooks/pre-commit             # Runs both test suites + coverage before each commit
├── requirements.txt                # Python dependencies
├── requirements-dev.txt            # + pytest, pytest-cov
├── pyproject.toml                  # pytest & coverage config (80% minimum)
├── package.json                    # Jest config (60% minimum)
├── SETUP.sh                        # Quick setup script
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
