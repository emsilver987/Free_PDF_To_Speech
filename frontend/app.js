// Talk to the backend on whichever host served this page, so the UI also works when
// opened from another device on the network (e.g. http://192.168.1.87:8080).
// config.js (served by backend/frontend_server.py) gives the API port when 5000 was taken.
const API_HOST = (window.location.protocol.startsWith("http") && window.location.hostname) || "localhost";
const API_PORT = (window.DTS_CONFIG && window.DTS_CONFIG.apiPort) || 5000;
const API_BASE = `http://${API_HOST}:${API_PORT}/api`;

// Used only until /api/options answers (or if it can't be reached). The backend is the
// source of truth for engines, speed range, upload limit and supported formats.
const FALLBACK_OPTIONS = {
    engines: [
        { id: "gtts", label: "Google TTS (Online, High Quality)" },
        { id: "system", label: "System TTS (Offline, Fast)" },
    ],
    defaultEngine: "gtts",
    speed: { min: 0.5, max: 2.0, step: 0.1, default: 1.0 },
    maxUploadMb: 100,
    extensions: [
        "pdf", "epub", "mobi", "fb2", "xps",
        "docx", "odt", "rtf",
        "txt", "md", "markdown", "html", "htm",
        "png", "jpg", "jpeg", "tif", "tiff", "bmp", "gif", "webp"
    ],
};
let options = FALLBACK_OPTIONS;

// A job that still needs (or is getting) the worker; mirrors JobStatus.is_active in the backend
const isActive = status => status === "queued" || status === "processing";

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
const sampleBtn = document.getElementById("sampleBtn");
const speedRange = document.getElementById("speed");
const speedValue = document.getElementById("speedValue");
const jobsList = document.getElementById("jobsList");
const alert = document.getElementById("alert");
const limitsHint = document.getElementById("limitsHint");
const limitsHintDefault = limitsHint.textContent;

// Setup
fileInput.type = "file";
fileInput.multiple = true;
fileInput.accept = options.extensions.map(ext => "." + ext).join(",");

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
    const download = e.target.closest("[data-download-job]");
    if (download) return downloadJob(download.dataset.downloadJob);
    const action = e.target.closest("[data-job-action]");
    if (action) runJobAction(action.dataset.jobId, action.dataset.jobAction, action.dataset.jobName);
});
sampleBtn.addEventListener("click", playSample);

engineSelect.addEventListener("change", () => { stopSample(); loadVoices(); });
voiceSelect.addEventListener("change", () => {
    stopSample();
    rememberVoice(engineSelect.value, voiceSelect.value);
    setLanguage(languageOf(currentVoices.find(v => v.id === voiceSelect.value)));
});

speedRange.addEventListener("input", () => showSpeed());

function showSpeed() {
    speedValue.textContent = parseFloat(speedRange.value).toFixed(1) + "x";
}

// Fill the engine list, speed slider, file picker and hint from the backend's /options
function applyOptions(next) {
    options = next;
    const previousEngine = engineSelect.value;
    engineSelect.innerHTML = options.engines.map(e =>
        `<option value="${escapeHtml(e.id)}">${escapeHtml(e.label)}</option>`
    ).join("");
    engineSelect.value = options.engines.some(e => e.id === previousEngine)
        ? previousEngine : options.defaultEngine;

    speedRange.min = options.speed.min;
    speedRange.max = options.speed.max;
    speedRange.step = options.speed.step;
    speedRange.value = options.speed.default;
    showSpeed();

    fileInput.accept = options.extensions.map(ext => "." + ext).join(",");
    limitsHint.textContent = `${limitsHintDefault} - up to ${options.maxUploadMb} MB per upload`;
}

async function loadOptions() {
    try {
        const response = await fetch(`${API_BASE}/options`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = await response.json();
        applyOptions({
            engines: data.engines,
            defaultEngine: data.default_engine,
            speed: data.speed,
            maxUploadMb: data.max_upload_mb,
            extensions: data.supported_formats,
        });
    } catch (e) {
        console.error("Failed to load options, using built-in defaults:", e);
        applyOptions(FALLBACK_OPTIONS);
    }
}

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

const fileKey = f => `${f.name}|${f.size}|${f.lastModified}`;

function handleFiles(files) {
    const isSupported = f => options.extensions.includes(f.name.split(".").pop().toLowerCase());
    const supported = files.filter(isSupported);
    const rejected = files.filter(f => !isSupported(f));

    const known = new Set(selectedFiles.map(fileKey));
    const fresh = [];
    const duplicates = [];
    for (const f of supported) {
        if (known.has(fileKey(f))) {
            duplicates.push(f);
        } else {
            known.add(fileKey(f));
            fresh.push(f);
        }
    }

    const notes = [];
    if (rejected.length > 0) {
        notes.push(`Skipped unsupported file(s): ${rejected.map(f => f.name).join(", ")}`);
    }
    if (duplicates.length > 0) {
        notes.push(`Ignored duplicate file(s): ${duplicates.map(f => f.name).join(", ")}`);
    }
    if (notes.length > 0) {
        showAlert(notes.join(". "), rejected.length > 0 ? "error" : "info");
    }
    if (fresh.length === 0) {
        return;
    }
    selectedFiles = [...selectedFiles, ...fresh];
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

// Returns a message describing the first problem with the current form, or null if it's valid
function validateSubmission() {
    if (selectedFiles.length === 0) return "Choose at least one file to convert.";

    const unsupported = selectedFiles.filter(f => !options.extensions.includes(f.name.split(".").pop().toLowerCase()));
    if (unsupported.length > 0) {
        return `Unsupported file type: ${unsupported.map(f => f.name).join(", ")}`;
    }
    const empty = selectedFiles.filter(f => f.size === 0);
    if (empty.length > 0) {
        return `Empty file(s) can't be converted: ${empty.map(f => f.name).join(", ")}`;
    }
    const totalMb = selectedFiles.reduce((sum, f) => sum + f.size, 0) / 1024 / 1024;
    if (totalMb > options.maxUploadMb) {
        return `The selected files total ${totalMb.toFixed(1)} MB, over the ${options.maxUploadMb} MB upload limit. `
            + "Remove some files and convert them in smaller groups.";
    }

    return validateSettings();
}

// Engine, voice and speed: needed both to convert and to play a sample
function validateSettings() {
    if (!options.engines.some(e => e.id === engineSelect.value)) {
        return "Choose a TTS engine.";
    }
    if (!voiceSelect.value || !currentVoices.some(v => v.id === voiceSelect.value)) {
        return "Choose a voice.";
    }
    const speed = Number(speedRange.value);
    if (speedRange.value === "" || !Number.isFinite(speed)
            || speed < options.speed.min || speed > options.speed.max) {
        return `Speed must be a number between ${options.speed.min} and ${options.speed.max}.`;
    }
    return null;
}

// One alert for a whole submission: queued files, files already running (wait!), files already done
function summarizeOutcomes(data) {
    const jobs = data.jobs || [];
    const queued = jobs.filter(j => !j.duplicate);
    const running = jobs.filter(j => j.duplicate && isActive(j.status));
    const done = jobs.filter(j => j.duplicate && !isActive(j.status));

    const parts = [];
    if (queued.length > 0) parts.push(`${queued.length} file(s) queued for conversion.`);
    [...running, ...done].forEach(j => parts.push(j.message));

    const type = running.length > 0 ? "warning" : queued.length > 0 ? "success" : "info";
    return { type, text: parts.join(" ") || data.message || "Nothing to convert." };
}

async function convertFiles() {
    const problem = validateSubmission();
    if (problem) {
        showAlert(problem, "error");
        return;
    }

    const formData = new FormData();
    formData.append("engine", engineSelect.value);
    formData.append("voice", voiceSelect.value);
    formData.append("speed", speedRange.value);
    selectedFiles.forEach(file => formData.append("files", file));

    try {
        convertBtn.disabled = true;
        const response = await fetch(`${API_BASE}/convert`, { method: "POST", body: formData });

        // Error pages (e.g. from a proxy) may not be JSON; that's not a connection failure
        let data;
        try {
            data = await response.json();
        } catch (parseError) {
            data = { error: response.status === 413
                ? "File is too large to upload."
                : `Server error (HTTP ${response.status})` };
        }

        if (response.ok) {
            const { type, text } = summarizeOutcomes(data);
            showAlert(text, type);
            selectedFiles = [];
            updateFileList();
            // Show the job(s): progress for queued ones, the download for finished ones
            document.querySelector('[data-tab="jobs"]').click();
        } else {
            showAlert(data.error || data.message || "Conversion failed", "error");
            convertBtn.disabled = false;  // files are still selected, let the user retry
        }
    } catch (e) {
        console.error("Fetch error:", e);
        showAlert(`Connection error: ${e.message}. Is the API running? (./start.sh)`, "error");
        convertBtn.disabled = false;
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
    rate_limited: "Waiting out a rate limit…",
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
    if (job.status === "cancelled") {
        return { percent: 0, text: "Cancelled" };
    }
    if (job.cancel_requested) {
        return { percent: job.status === "processing" ? 5 : 0, text: "Cancelling - stopping after the current part…" };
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
    const label = (job.notice && STAGE_LABELS.rate_limited) || STAGE_LABELS[job.stage] || STAGE_LABELS.synthesizing;
    const part = job.chunks_total ? ` (part ${Math.min(job.chunks_total, (job.chunks_done || 0) + 1)} of ${job.chunks_total})` : "";
    const eta = remaining > 1 ? `about ${formatDuration(remaining)} left` : "almost done";
    return { percent, text: `${label.replace(/…$/, "")}${part} - ${eta}` };
}

// Buttons for what can be done with a job in its current state
function renderJobActions(job) {
    const id = escapeHtml(job.job_id);
    const name = escapeHtml(job.filename);
    const action = (kind, label, cls, disabled = false) =>
        `<button class="${cls} btn-small" data-job-action="${kind}" data-job-id="${id}" data-job-name="${name}"${disabled ? " disabled" : ""}>${label}</button>`;

    const buttons = [];
    if (job.status === "completed") {
        buttons.push(`<button class="btn-primary btn-small" data-download-job="${id}">Download</button>`);
    }
    if (isActive(job.status)) {
        buttons.push(job.cancel_requested
            ? action("cancel", "Cancelling…", "btn-danger", true)
            : action("cancel", "Cancel", "btn-danger"));
    } else {
        if (job.status === "failed" || job.status === "cancelled") {
            buttons.push(action("retry", "Retry", "btn-secondary"));
        }
        buttons.push(action("delete", "Delete", "btn-danger"));
    }
    return `<div class="job-actions">${buttons.join("")}</div>`;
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
        ${job.notice && job.status === "processing" ? `<div class="job-notice">${escapeHtml(job.notice)}</div>` : ''}
        ${job.status === "failed" ? `
            <div class="job-meta" style="color: #ff4757; margin-top: 8px;">${escapeHtml(job.error)}</div>
        ` : ''}
        ${renderJobActions(job)}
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

    const active = jobs.some(j => isActive(j.status));
    const jobsTabOpen = document.getElementById("jobs-tab").classList.contains("active");
    if (active && jobsTabOpen) {
        jobsPollTimer = setTimeout(refreshJobs, JOBS_POLL_MS);
    }
}

const JOB_ACTIONS = {
    cancel: { method: "POST", path: id => `/jobs/${id}/cancel`, done: "Cancel requested." },
    retry: { method: "POST", path: id => `/jobs/${id}/retry`, done: "Job queued to run again." },
    delete: { method: "DELETE", path: id => `/jobs/${id}`, done: "Job deleted." },
};

// Cancel, retry or delete a job, then refresh the list
async function runJobAction(jobId, kind, jobName = "") {
    const action = JOB_ACTIONS[kind];
    if (!action) return;
    if (kind === "delete"
            && !window.confirm(`Delete ${jobName || "this job"} and its audio? This can't be undone.`)) {
        return;
    }
    try {
        const response = await fetch(`${API_BASE}${action.path(jobId)}`, { method: action.method });
        let data = {};
        try { data = await response.json(); } catch (parseError) { /* no body */ }
        if (response.ok) {
            showAlert(action.done, "success");
        } else {
            showAlert(data.error || `Could not ${kind} the job (HTTP ${response.status})`, "error");
        }
    } catch (e) {
        showAlert(`Connection error: ${e.message}. Is the API running? (./start.sh)`, "error");
    }
    refreshJobs();
}

// --- "Play sample": hear the chosen engine, voice and speed before converting -------------
const SAMPLE_LABEL = "▶ Play sample";
let sampleAudio = null;
let sampleUrl = null;

function stopSample() {
    if (sampleAudio) {
        sampleAudio.pause();
        sampleAudio = null;
    }
    if (sampleUrl) {
        URL.revokeObjectURL(sampleUrl);
        sampleUrl = null;
    }
    sampleBtn.textContent = SAMPLE_LABEL;
}

async function playSample() {
    if (sampleAudio) {          // the button reads "Stop" while a sample plays
        stopSample();
        return;
    }
    const problem = validateSettings();
    if (problem) {
        showAlert(problem, "error");
        return;
    }

    const query = new URLSearchParams({
        engine: engineSelect.value, voice: voiceSelect.value, speed: speedRange.value,
    });
    sampleBtn.disabled = true;
    sampleBtn.textContent = "Loading sample…";
    try {
        const response = await fetch(`${API_BASE}/sample?${query}`);
        if (!response.ok) {
            let message;
            try { message = (await response.json()).error; } catch (parseError) { /* not JSON */ }
            showAlert(message || `Couldn't load a sample (HTTP ${response.status})`, "error");
            return;
        }
        sampleUrl = URL.createObjectURL(await response.blob());
        sampleAudio = new Audio(sampleUrl);
        sampleAudio.addEventListener("ended", stopSample);
        await sampleAudio.play();
        sampleBtn.textContent = "■ Stop";
    } catch (e) {
        stopSample();
        showAlert(`Couldn't play the sample: ${e.message}`, "error");
    } finally {
        sampleBtn.disabled = false;
        if (!sampleAudio) sampleBtn.textContent = SAMPLE_LABEL;
    }
}

function downloadJob(jobId) {
    window.open(`${API_BASE}/download/${jobId}`, "_blank");
}

let alertTimer = null;

function showAlert(message, type) {
    alert.textContent = message;
    alert.className = `alert show alert-${type}`;
    clearTimeout(alertTimer);
    alertTimer = setTimeout(() => alert.classList.remove("show"), 5000);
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
async function initializeUI() {
    checkAPIHealth();
    await loadOptions();  // engines decide which voice list to load
    loadVoices();
    
    // Recheck health every 10 seconds
    setInterval(checkAPIHealth, 10000);
}

// Load voices when page loads
document.addEventListener('DOMContentLoaded', initializeUI);

// Expose internals to the Jest tests (no effect in the browser)
if (typeof module !== "undefined" && module.exports) {
    module.exports = {
        handleFiles, removeFile, loadVoices, loadOptions, convertFiles, validateSubmission,
        refreshJobs, runJobAction, playSample, stopSample, checkAPIHealth, initializeUI,
        escapeHtml, formatDuration, jobProgress,
        FALLBACK_OPTIONS, JOBS_POLL_MS,
        getState: () => ({ selectedFiles, options, polling: jobsPollTimer !== null }),
    };
}
