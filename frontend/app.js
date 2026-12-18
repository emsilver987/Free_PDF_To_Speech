// Talk to the backend on whichever host served this page, so the UI also works when
// opened from another device on the network (e.g. http://192.168.1.87:8080).
// config.js (served by backend/frontend_server.py) gives the API port when 5000 was taken.
const API_HOST = (window.location.protocol.startsWith("http") && window.location.hostname) || "localhost";
const API_PORT = (window.DTS_CONFIG && window.DTS_CONFIG.apiPort) || 5000;
const API_BASE = `http://${API_HOST}:${API_PORT}/api`;

// Keep in sync with SUPPORTED_EXTENSIONS in backend/converters/document_processor.py
const SUPPORTED_EXTENSIONS = [
    "pdf", "epub", "mobi", "fb2", "xps",
    "docx", "odt", "rtf",
    "txt", "md", "markdown", "html", "htm",
    "png", "jpg", "jpeg", "tif", "tiff", "bmp", "gif", "webp"
];

// Escape user/server-provided text (file names, error messages) before putting it in HTML
function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, c => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    })[c]);
}

let selectedFiles = [];
const JOBS_POLL_MS = 2000;
let jobsPollTimer = null;
let jobsRefreshId = 0;  // overlapping refreshes: only the newest one keeps polling

// Elements
const dropZone = document.getElementById("dropZone");
const fileInput = document.createElement("input");
const fileList = document.getElementById("fileList");
const convertBtn = document.getElementById("convertBtn");
const clearBtn = document.getElementById("clearBtn");
const engineSelect = document.getElementById("engine");
const voiceSelect = document.getElementById("voice");
const speedRange = document.getElementById("speed");
const speedValue = document.getElementById("speedValue");
const asyncCheckbox = document.getElementById("async");
const jobsList = document.getElementById("jobsList");
const alert = document.getElementById("alert");

// Setup
fileInput.type = "file";
fileInput.multiple = true;
fileInput.accept = SUPPORTED_EXTENSIONS.map(ext => "." + ext).join(",");

// Event listeners
dropZone.addEventListener("click", () => fileInput.click());
dropZone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropZone.classList.add("dragover");
});
dropZone.addEventListener("dragleave", () => dropZone.classList.remove("dragover"));
dropZone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropZone.classList.remove("dragover");
    handleFiles(Array.from(e.dataTransfer.files));
});

fileInput.addEventListener("change", (e) => {
    handleFiles(Array.from(e.target.files));
});

convertBtn.addEventListener("click", convertFiles);
clearBtn.addEventListener("click", () => {
    selectedFiles = [];
    fileList.innerHTML = "";
    convertBtn.disabled = true;
    updateFileList();
});

// Buttons inside the file and job lists are re-rendered, so listen on the containers
fileList.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-remove-index]");
    if (btn) removeFile(Number(btn.dataset.removeIndex));
});
jobsList.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-download-job]");
    if (btn) downloadJob(btn.dataset.downloadJob);
});

engineSelect.addEventListener("change", loadVoices);
voiceSelect.addEventListener("change", () => {
    rememberVoice(engineSelect.value, voiceSelect.value);
    setLanguage(languageOf(currentVoices.find(v => v.id === voiceSelect.value)));
});

// "i" button next to the async checkbox toggles a plain-language explanation
const asyncInfoBtn = document.getElementById("asyncInfoBtn");
const asyncInfo = document.getElementById("asyncInfo");
asyncInfoBtn.addEventListener("click", () => {
    const open = asyncInfo.hidden;
    asyncInfo.hidden = !open;
    asyncInfoBtn.setAttribute("aria-expanded", String(open));
});
speedRange.addEventListener("input", (e) => {
    speedValue.textContent = parseFloat(e.target.value).toFixed(1) + "x";
});

// Tab switching
document.querySelectorAll(".tab-btn").forEach(btn => {
    btn.addEventListener("click", () => {
        const tabName = btn.dataset.tab;
        document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
        document.querySelectorAll(".tab-content").forEach(c => c.classList.remove("active"));
        btn.classList.add("active");
        document.getElementById(tabName + "-tab").classList.add("active");
        
        if (tabName === "jobs") {
            refreshJobs();
        } else {
            stopJobsPolling();
        }
    });
});

function handleFiles(files) {
    const isSupported = f => SUPPORTED_EXTENSIONS.includes(f.name.split(".").pop().toLowerCase());
    const supported = files.filter(isSupported);
    const rejected = files.filter(f => !isSupported(f));
    if (rejected.length > 0) {
        showAlert(`Skipped unsupported file(s): ${rejected.map(f => f.name).join(", ")}`, "error");
    }
    if (supported.length === 0) {
        return;
    }
    selectedFiles = [...selectedFiles, ...supported];
    updateFileList();
}

function updateFileList() {
    fileList.innerHTML = selectedFiles.map((file, idx) => `
        <div class="file-item">
            <div>
                <div class="file-item-name">${escapeHtml(file.name)}</div>
                <div class="file-item-size">${(file.size / 1024 / 1024).toFixed(2)} MB</div>
            </div>
            <button class="remove-btn" data-remove-index="${idx}">Remove</button>
        </div>
    `).join("");

    convertBtn.disabled = selectedFiles.length === 0;
}

function removeFile(idx) {
    selectedFiles.splice(idx, 1);
    updateFileList();
}

// Voice selection rules:
//  - The chosen LANGUAGE carries across engines: switching Google TTS -> Offline keeps
//    French as French, English as English (never the alphabetically-first voice).
//  - Within an engine, a specific voice the user picked is remembered.
//  - With nothing chosen yet, English is the default.
const DEFAULT_LANGUAGE = "en";
let currentVoices = [];

function storageGet(key) {
    try { return localStorage.getItem(key); } catch (e) { return null; }
}

function storageSet(key, value) {
    try { localStorage.setItem(key, value); } catch (e) { /* storage unavailable */ }
}

let selectedLanguage = storageGet("dts.language") || DEFAULT_LANGUAGE;

function setLanguage(lang) {
    if (!lang) return;
    selectedLanguage = lang;
    storageSet("dts.language", lang);
}

function rememberVoice(engine, voiceId) {
    storageSet(`dts.voice.${engine}`, voiceId);
}

// Normalised language tag of a voice ("en_US" -> "en-us"); falls back to the name
function languageOf(voice) {
    if (!voice) return null;
    if (voice.lang) return voice.lang.toLowerCase().replace(/_/g, "-");
    if (/english/i.test(voice.name || "")) return "en";
    return null;
}

const baseLanguage = (lang) => (lang || "").split("-")[0];

function chooseVoice(voices, engine, language) {
    const base = baseLanguage(language);
    const sameLanguage = voices.filter(v => baseLanguage(languageOf(v)) === base);
    const saved = voices.find(v => v.id === storageGet(`dts.voice.${engine}`));

    return (saved && sameLanguage.includes(saved) && saved)  // user's pick, same language
        || sameLanguage.find(v => languageOf(v) === language) // exact variant, e.g. en-us
        || sameLanguage.find(v => v.default)                  // engine's preferred voice for it
        || sameLanguage[0]                                    // any voice in that language
        || voices.find(v => v.default)                        // language unavailable: English
        || voices[0];
}

async function loadVoices() {
    const engine = engineSelect.value;
    let voices;
    try {
        const response = await fetch(`${API_BASE}/voices?engine=${encodeURIComponent(engine)}`);
        const data = await response.json();
        voices = data.voices && data.voices.length > 0 ? data.voices : null;
    } catch (e) {
        console.error("Failed to load voices:", e);
    }
    if (!voices) {
        // Fallback: sensible English defaults
        const defaults = {
            gtts: [{ id: "en", name: "English (Google TTS)", default: true }],
            system: [{ id: "default", name: "System Default (English when available)", default: true }],
        };
        voices = defaults[engine] || defaults.gtts;
    }
    currentVoices = voices;
    voiceSelect.innerHTML = voices.map(v =>
        `<option value="${escapeHtml(v.id)}">${escapeHtml(v.name)}</option>`
    ).join("");
    voiceSelect.value = chooseVoice(voices, engine, selectedLanguage).id;
}

async function convertFiles() {
    if (selectedFiles.length === 0) return;

    const formData = new FormData();
    formData.append("engine", engineSelect.value);
    // Voice is optional - only add if selected
    const voice = voiceSelect.value;
    if (voice) {
        formData.append("voice", voice);
    }
    formData.append("speed", speedRange.value);
    formData.append("async", asyncCheckbox.checked);

    // /api/convert takes one file in "file"; /api/batch takes several in "files"
    const single = selectedFiles.length === 1;
    selectedFiles.forEach(file => {
        formData.append(single ? "file" : "files", file);
    });

    const waitForResult = single && !asyncCheckbox.checked;
    try {
        convertBtn.disabled = true;
        if (waitForResult) {
            convertBtn.textContent = "Converting… please keep this page open";
        }
        const endpoint = single ? "/convert" : "/batch";
        const url = `${API_BASE}${endpoint}`;
        
        console.log("Converting files...");
        console.log(`POST ${url}`);
        console.log(`Files: ${selectedFiles.map(f => f.name).join(', ')}`);
        console.log(`Engine: ${engineSelect.value}`);
        console.log(`Speed: ${speedRange.value}`);
        
        const response = await fetch(url, {
            method: "POST",
            body: formData
        });

        console.log(`Response status: ${response.status}`);

        // Error pages (e.g. from a proxy) may not be JSON; that's not a connection failure
        let data;
        try {
            data = await response.json();
        } catch (parseError) {
            data = { error: response.status === 413
                ? "File is too large to upload."
                : `Server error (HTTP ${response.status})` };
        }
        console.log("Response:", data);

        if (response.ok || response.status === 202) {
            showAlert(response.status === 202 || !single
                ? `${selectedFiles.length} file(s) queued for conversion`
                : "Conversion finished - download it from the Jobs tab", "success");
            selectedFiles = [];
            updateFileList();
            // Show the job(s): progress for queued ones, the download for finished ones
            document.querySelector('[data-tab="jobs"]').click();
        } else {
            const errorMsg = data.error || data.message || "Conversion failed";
            console.error("Error response:", data);
            showAlert(errorMsg, "error");
            convertBtn.disabled = false;  // files are still selected, let the user retry
        }
    } catch (e) {
        console.error("Fetch error:", e);
        showAlert(`Connection error: ${e.message}. Is the API running? (./start.sh)`, "error");
        convertBtn.disabled = false;
    } finally {
        convertBtn.textContent = "Convert";
    }
}

function formatDuration(seconds) {
    const s = Math.max(0, Math.round(seconds));
    if (s < 60) return `${s} s`;
    const m = Math.floor(s / 60);
    return s % 60 ? `${m} min ${s % 60} s` : `${m} min`;
}

const STAGE_LABELS = {
    extracting: "Reading document…",
    synthesizing: "Converting text to speech",
    finishing_audio: "Finishing audio…",
};

// Progress bar width and status line for a job, from the server's estimate
function jobProgress(job) {
    if (job.status === "completed") {
        return { percent: 100, text: job.duration_seconds != null
            ? `Done in ${formatDuration(job.duration_seconds)}` : "Done" };
    }
    if (job.status === "failed") {
        return { percent: 0, text: "Failed" };
    }
    if (job.status !== "processing") {
        return { percent: 0, text: job.resumed ? "Resumed after restart - waiting to start…" : "Waiting in queue…" };
    }
    const elapsed = job.elapsed_seconds || 0;
    if (!job.estimated_seconds) {
        return { percent: 5, text: STAGE_LABELS.extracting };
    }
    // Never show 100% until the server says it's done
    const percent = Math.min(95, Math.max(5, (elapsed / job.estimated_seconds) * 100));
    const remaining = job.estimated_seconds - elapsed;
    const label = STAGE_LABELS[job.stage] || STAGE_LABELS.synthesizing;
    const eta = remaining > 1 ? `about ${formatDuration(remaining)} left` : "almost done";
    return { percent, text: `${label.replace(/…$/, "")} - ${eta}` };
}

function renderJob(job) {
    const { percent, text } = jobProgress(job);
    const jobEl = document.createElement("div");
    jobEl.className = "job-item";
    jobEl.id = `job-${job.job_id}`;
    jobEl.innerHTML = `
        <div class="job-header">
            <div class="job-name">${escapeHtml(job.filename)}</div>
            <span class="job-status status-${escapeHtml(job.status)}">${escapeHtml(job.status.toUpperCase())}</span>
        </div>
        <div class="job-meta">
            Added ${escapeHtml(new Date(job.created_at).toLocaleString())}
        </div>
        <div class="job-progress" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(percent)}">
            <div class="progress-bar" style="width: ${percent}%"></div>
        </div>
        <div class="job-eta">${escapeHtml(text)}</div>
        ${job.status === "completed" ? `
            <div class="job-actions">
                <button class="btn-primary btn-small" data-download-job="${escapeHtml(job.job_id)}">Download</button>
            </div>
        ` : ''}
        ${job.status === "failed" ? `
            <div class="job-meta" style="color: #ff4757; margin-top: 8px;">${escapeHtml(job.error)}</div>
        ` : ''}
    `;
    return jobEl;
}

function stopJobsPolling() {
    clearTimeout(jobsPollTimer);
    jobsPollTimer = null;
}

// Load every job the server knows about (including earlier sessions) and keep
// refreshing while any are still queued or running and the Jobs tab is open
async function refreshJobs() {
    stopJobsPolling();
    const refreshId = ++jobsRefreshId;
    let jobs;
    try {
        const response = await fetch(`${API_BASE}/jobs`);
        jobs = (await response.json()).jobs || [];
        if (refreshId !== jobsRefreshId) return;  // a newer refresh superseded this one
    } catch (e) {
        if (refreshId !== jobsRefreshId) return;
        console.error("Failed to load jobs:", e);
        jobsList.innerHTML = '<p style="color: #999; text-align: center;">Couldn\'t load jobs - is the API running?</p>';
        return;
    }

    if (jobs.length === 0) {
        jobsList.innerHTML = '<p style="color: #999; text-align: center;">No jobs yet</p>';
    } else {
        jobsList.replaceChildren(...jobs.map(renderJob));
    }

    const active = jobs.some(j => j.status === "queued" || j.status === "processing");
    const jobsTabOpen = document.getElementById("jobs-tab").classList.contains("active");
    if (active && jobsTabOpen) {
        jobsPollTimer = setTimeout(refreshJobs, JOBS_POLL_MS);
    }
}

function downloadJob(jobId) {
    window.open(`${API_BASE}/download/${jobId}`, "_blank");
}

function showAlert(message, type) {
    alert.textContent = message;
    alert.className = `alert show alert-${type}`;
    setTimeout(() => alert.classList.remove("show"), 5000);
}

// Check API health
async function checkAPIHealth() {
    const statusEl = document.getElementById('apiStatus');
    const statusText = document.getElementById('apiStatusText');
    
    try {
        const response = await fetch(`${API_BASE}/health`, { 
            method: 'GET',
            headers: { 'Content-Type': 'application/json' }
        });
        
        if (response.ok) {
            const data = await response.json();
            statusEl.style.display = 'block';
            
            if (data.warnings && data.warnings.length > 0) {
                // Warnings - degraded mode
                statusEl.style.background = '#fff3cd';
                statusEl.style.color = '#856404';
                statusEl.style.border = '1px solid #ffeaa7';
                statusText.innerHTML = `⚠️ API Connected (some features disabled)<br><small>${data.warnings.join(' • ')}</small>`;
            } else {
                // All good
                statusEl.style.background = '#d4edda';
                statusEl.style.color = '#155724';
                statusEl.style.border = '1px solid #c3e6cb';
                statusText.textContent = '✅ API Connected';
            }
            
            convertBtn.disabled = selectedFiles.length === 0;
            return true;
        }
    } catch (e) {
        statusEl.style.display = 'block';
        statusEl.style.background = '#f8d7da';
        statusEl.style.color = '#721c24';
        statusEl.style.border = '1px solid #f5c6cb';
        statusText.textContent = `❌ API Unavailable (${API_BASE}) - Make sure backend is running: python run.py`;
        convertBtn.disabled = true;
        return false;
    }
}

// Initial setup
function initializeUI() {
    checkAPIHealth();
    loadVoices();
    
    // Recheck health every 10 seconds
    setInterval(checkAPIHealth, 10000);
}

// Load voices when page loads
document.addEventListener('DOMContentLoaded', initializeUI);

// Expose internals to the Jest tests (no effect in the browser)
if (typeof module !== "undefined" && module.exports) {
    module.exports = {
        handleFiles, removeFile, loadVoices, convertFiles, refreshJobs,
        checkAPIHealth, initializeUI, escapeHtml, formatDuration, jobProgress,
        SUPPORTED_EXTENSIONS, JOBS_POLL_MS,
        getState: () => ({ selectedFiles, polling: jobsPollTimer !== null }),
    };
}
