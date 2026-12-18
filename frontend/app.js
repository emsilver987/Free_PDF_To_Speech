const API_BASE = "http://localhost:5000/api";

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
let jobs = [];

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

async function loadVoices() {
    const engine = engineSelect.value;
    try {
        const response = await fetch(`${API_BASE}/voices?engine=${engine}`);
        const data = await response.json();
        
        if (data.voices && data.voices.length > 0) {
            voiceSelect.innerHTML = data.voices.map(v => 
                `<option value="${v.id}">${v.name}</option>`
            ).join("");
        } else {
            // Fallback: use sensible defaults
            const defaults = {
                gtts: [{ id: "en", name: "English (Google TTS)" }],
                system: [{ id: "default", name: "System Default" }]
            };
            voiceSelect.innerHTML = (defaults[engine] || defaults.gtts)
                .map(v => `<option value="${v.id}">${v.name}</option>`)
                .join("");
        }
    } catch (e) {
        console.error("Failed to load voices:", e);
        // Fallback on error
        voiceSelect.innerHTML = `<option value="en">English (Default)</option>`;
    }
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

    selectedFiles.forEach(file => {
        formData.append("files", file);
    });

    try {
        convertBtn.disabled = true;
        const endpoint = selectedFiles.length === 1 ? "/convert" : "/batch";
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

        const data = await response.json();
        console.log("Response:", data);

        if (response.ok || response.status === 202) {
            showAlert(`${selectedFiles.length} file(s) queued for conversion`, "success");
            jobs = [...jobs, ...(Array.isArray(data.job_ids) ? data.job_ids : [data.job_id])];
            selectedFiles = [];
            updateFileList();
            
            if (asyncCheckbox.checked) {
                document.querySelector('[data-tab="jobs"]').click();
            }
        } else {
            const errorMsg = data.error || data.message || "Conversion failed";
            console.error("Error response:", data);
            showAlert(errorMsg, "error");
            convertBtn.disabled = false;  // files are still selected, let the user retry
        }
    } catch (e) {
        console.error("Fetch error:", e);
        showAlert(`Connection error: ${e.message}. Is the API running? (python run.py)`, "error");
        convertBtn.disabled = false;
    }
}

async function refreshJobs() {
    if (jobs.length === 0) {
        jobsList.innerHTML = '<p style="color: #999; text-align: center;">No jobs yet</p>';
        return;
    }

    // Build every job card first, then swap them in together (previously each
    // card replaced the last, so only the final job was ever visible)
    const cards = [];
    for (const jobId of jobs) {
        try {
            const response = await fetch(`${API_BASE}/jobs/${jobId}`);
            const job = await response.json();
            
            const statusClass = `status-${job.status}`;
            const progress = job.status === "processing" ? 50 : 
                           job.status === "completed" ? 100 : 0;
            
            const jobEl = document.createElement("div");
            jobEl.className = "job-item";
            jobEl.id = `job-${jobId}`;
            jobEl.innerHTML = `
                <div class="job-header">
                    <div class="job-name">${escapeHtml(job.filename)}</div>
                    <span class="job-status ${statusClass}">${job.status.toUpperCase()}</span>
                </div>
                <div class="job-meta">
                    Started: ${new Date(job.started_at || job.created_at).toLocaleString()}
                </div>
                <div class="job-progress">
                    <div class="progress-bar" style="width: ${progress}%"></div>
                </div>
                ${job.status === "completed" ? `
                    <div class="job-actions">
                        <button class="btn-primary btn-small" data-download-job="${escapeHtml(jobId)}">Download</button>
                    </div>
                ` : ''}
                ${job.status === "failed" ? `
                    <div class="job-meta" style="color: #ff4757; margin-top: 8px;">${escapeHtml(job.error)}</div>
                ` : ''}
            `;
            
            cards.push(jobEl);
        } catch (e) {
            console.error(`Failed to load job ${jobId}:`, e);
        }
    }
    jobsList.replaceChildren(...cards);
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
        checkAPIHealth, initializeUI, escapeHtml, SUPPORTED_EXTENSIONS,
        getState: () => ({ selectedFiles, jobs }),
        setJobs: (ids) => { jobs = ids; },
    };
}
