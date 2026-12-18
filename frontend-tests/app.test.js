/**
 * User-experience tests for frontend/app.js.
 *
 * Each test loads the real frontend/index.html into jsdom, runs app.js against it,
 * and fakes the backend API with a mocked fetch.
 */
const fs = require("fs");
const path = require("path");

const html = fs.readFileSync(path.join(__dirname, "../frontend/index.html"), "utf8");
const API = "http://localhost:5000/api";

let app;
let routes;

// Shaped like the real /api/voices responses
const GTTS_VOICES = [
    { id: "en", name: "English (Google TTS)", lang: "en", default: true },
    { id: "es", name: "Spanish", lang: "es" },
    { id: "fr", name: "French", lang: "fr" },
];
// espeak lists voices alphabetically: Afrikaans first
const SYSTEM_VOICES = [
    { id: "gmw/af", name: "Afrikaans", lang: "af", default: false },
    { id: "gmw/en", name: "English (Great Britain)", lang: "en-gb", default: false },
    { id: "gmw/en-us", name: "English (America)", lang: "en-us", default: true },
    { id: "roa/fr", name: "French (France)", lang: "fr-fr", default: false },
    { id: "roa/fr-be", name: "French (Belgium)", lang: "fr-be", default: false },
];

function jsonResponse(body, status = 200) {
    return Promise.resolve({ ok: status >= 200 && status < 300, status, json: () => Promise.resolve(body) });
}

// Resolve pending promise chains (fetch -> json -> render) without real timers
async function flush() {
    for (let i = 0; i < 20; i++) await Promise.resolve();
}

function file(name, type = "", size = 2048) {
    return new File(["x".repeat(size)], name, { type });
}

async function switchEngine(engine) {
    $("#engine").value = engine;
    $("#engine").dispatchEvent(new Event("change"));
    await flush();
}

function pickVoice(id) {
    $("#voice").value = id;
    $("#voice").dispatchEvent(new Event("change"));
}

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

beforeEach(() => {
    jest.useFakeTimers();
    localStorage.clear();
    document.documentElement.innerHTML = html.replace(/<script[\s\S]*?<\/script>/g, "");

    routes = {
        [`${API}/health`]: () => jsonResponse({ status: "healthy", warnings: null }),
        [`${API}/voices?engine=gtts`]: () => jsonResponse({ voices: GTTS_VOICES }),
        [`${API}/voices?engine=system`]: () => jsonResponse({ voices: SYSTEM_VOICES }),
        [`${API}/jobs`]: () => jsonResponse({ jobs: [] }),
    };
    global.fetch = jest.fn((url) => {
        const handler = routes[url];
        return handler ? handler() : Promise.reject(new Error(`No mock for ${url}`));
    });
    window.open = jest.fn();
    jest.spyOn(console, "log").mockImplementation(() => {});
    jest.spyOn(console, "error").mockImplementation(() => {});

    jest.isolateModules(() => {
        app = require("../frontend/app.js");
    });
});

afterEach(() => {
    jest.clearAllTimers();
    jest.useRealTimers();
    jest.restoreAllMocks();
});

describe("page setup", () => {
    test("shows Document to Speech branding and supported formats", () => {
        expect(document.title).toBe("Document to Speech Converter");
        expect($("h1").textContent).toContain("Document to Speech");
        expect($("#dropZone").textContent).toMatch(/PDF, EPUB, MOBI, DOCX/);
    });

    test("initial state: convert disabled, no jobs", () => {
        expect($("#convertBtn").disabled).toBe(true);
        expect($("#jobsList").textContent).toContain("No jobs yet");
    });

    test("frontend format list matches the backend's supported formats", () => {
        const backendSrc = fs.readFileSync(
            path.join(__dirname, "../backend/converters/document_processor.py"), "utf8");
        const backendExts = [...backendSrc.matchAll(/_EXTENSIONS = \{([^}]*)\}/g)]
            .flatMap((m) => [...m[1].matchAll(/"(\w+)"/g)].map((x) => x[1]));
        expect([...app.SUPPORTED_EXTENSIONS].sort()).toEqual([...new Set(backendExts)].sort());
    });

    test("DOMContentLoaded checks API health, loads voices and polls health every 10s", async () => {
        document.dispatchEvent(new Event("DOMContentLoaded"));
        await flush();
        expect(fetch).toHaveBeenCalledWith(`${API}/health`, expect.any(Object));
        expect(fetch).toHaveBeenCalledWith(`${API}/voices?engine=gtts`);

        fetch.mockClear();
        jest.advanceTimersByTime(10000);
        expect(fetch).toHaveBeenCalledWith(`${API}/health`, expect.any(Object));
    });
});

describe("choosing files", () => {
    test("accepts every supported type by extension, even with no MIME type", () => {
        app.handleFiles([file("report.PDF", "application/pdf"), file("notes.md"), file("book.epub"), file("scan.jpeg", "image/jpeg")]);
        expect($$(".file-item-name").map((el) => el.textContent))
            .toEqual(["report.PDF", "notes.md", "book.epub", "scan.jpeg"]);
        expect($("#convertBtn").disabled).toBe(false);
    });

    test("rejects unsupported files with a message naming them, keeps the good ones", () => {
        app.handleFiles([file("setup.exe"), file("story.txt"), file("archive.zip")]);
        expect($$(".file-item-name").map((el) => el.textContent)).toEqual(["story.txt"]);
        expect($("#alert").textContent).toBe("Skipped unsupported file(s): setup.exe, archive.zip");
        expect($("#alert").className).toContain("alert-error");
    });

    test("only unsupported files: nothing is added and convert stays disabled", () => {
        app.handleFiles([file("virus.exe")]);
        expect($$(".file-item")).toHaveLength(0);
        expect($("#convertBtn").disabled).toBe(true);
    });

    test("error alerts disappear after 5 seconds", () => {
        app.handleFiles([file("virus.exe")]);
        expect($("#alert").classList.contains("show")).toBe(true);
        jest.advanceTimersByTime(5000);
        expect($("#alert").classList.contains("show")).toBe(false);
    });

    test("shows file sizes in MB", () => {
        app.handleFiles([file("big.txt", "", 1024 * 1024)]);
        expect($(".file-item-size").textContent).toBe("1.00 MB");
    });

    test("file names are shown as text, never interpreted as HTML", () => {
        app.handleFiles([file('<img src=x onerror="alert(1)">.txt')]);
        expect($(".file-item img")).toBeNull();
        expect($(".file-item-name").textContent).toBe('<img src=x onerror="alert(1)">.txt');
    });

    test("drag and drop adds files and highlights the drop zone while dragging", () => {
        const zone = $("#dropZone");
        zone.dispatchEvent(new Event("dragover", { cancelable: true }));
        expect(zone.classList.contains("dragover")).toBe(true);
        zone.dispatchEvent(new Event("dragleave"));
        expect(zone.classList.contains("dragover")).toBe(false);

        const drop = new Event("drop", { cancelable: true });
        drop.dataTransfer = { files: [file("dropped.html")] };
        zone.dispatchEvent(drop);
        expect($(".file-item-name").textContent).toBe("dropped.html");
        expect(zone.classList.contains("dragover")).toBe(false);
    });

    test("clicking the drop zone opens a file picker limited to supported types", () => {
        const clickSpy = jest.spyOn(HTMLInputElement.prototype, "click").mockImplementation(function () {
            expect(this.type).toBe("file");
            expect(this.multiple).toBe(true);
            expect(this.accept.split(",")).toEqual(expect.arrayContaining([".pdf", ".md", ".png", ".docx"]));
        });
        $("#dropZone").click();
        expect(clickSpy).toHaveBeenCalled();
    });

    test("Remove button removes exactly that file", () => {
        app.handleFiles([file("a.txt"), file("b.txt"), file("c.txt")]);
        $$(".remove-btn")[1].click();
        expect($$(".file-item-name").map((el) => el.textContent)).toEqual(["a.txt", "c.txt"]);
    });

    test("removing the last file disables convert", () => {
        app.handleFiles([file("a.txt")]);
        $(".remove-btn").click();
        expect($("#convertBtn").disabled).toBe(true);
    });

    test("Clear removes all files", () => {
        app.handleFiles([file("a.txt"), file("b.txt")]);
        $("#clearBtn").click();
        expect($$(".file-item")).toHaveLength(0);
        expect($("#convertBtn").disabled).toBe(true);
    });
});

describe("settings", () => {
    test("speed slider label follows the slider", () => {
        const slider = $("#speed");
        slider.value = "1.5";
        slider.dispatchEvent(new Event("input"));
        expect($("#speedValue").textContent).toBe("1.5x");
    });

    test("voices load from the API with English selected", async () => {
        await app.loadVoices();
        expect($$("#voice option").map((o) => o.textContent)).toEqual(["English (Google TTS)", "Spanish", "French"]);
        expect($("#voice").value).toBe("en");
    });

    test("offline engine defaults to English, not the alphabetically first voice", async () => {
        await app.loadVoices();
        await switchEngine("system");
        expect($("#voice").value).toBe("gmw/en-us");
    });

    test("switching engine keeps the language the user picked", async () => {
        await app.loadVoices();
        pickVoice("fr");
        await switchEngine("system");
        expect($("#voice").value).toBe("roa/fr");       // French, not Afrikaans or English

        await switchEngine("gtts");
        expect($("#voice").value).toBe("fr");           // and back again
    });

    test("prefers the exact language variant when switching back", async () => {
        await switchEngine("system");
        pickVoice("roa/fr-be");
        await switchEngine("gtts");
        expect($("#voice").value).toBe("fr");
        await switchEngine("system");
        expect($("#voice").value).toBe("roa/fr-be");    // remembered pick for this engine
    });

    test("a remembered voice from another language doesn't override the current language", async () => {
        await switchEngine("system");
        pickVoice("gmw/en");                            // English (GB) on system
        await switchEngine("gtts");
        pickVoice("es");                                // now Spanish
        await switchEngine("system");
        // The remembered GB pick is English but the current language is Spanish, and this
        // engine has no Spanish voice - so it uses the engine's default (US English)
        expect($("#voice").value).toBe("gmw/en-us");
    });

    test("language choice survives a page reload", async () => {
        await app.loadVoices();
        pickVoice("es");
        jest.isolateModules(() => { app = require("../frontend/app.js"); });
        await app.loadVoices();
        expect($("#voice").value).toBe("es");
    });

    test("voices without a lang tag are matched by name", async () => {
        routes[`${API}/voices?engine=system`] = () => jsonResponse({ voices: [
            { id: "TTS_DE", name: "Microsoft Hedda - German" },
            { id: "TTS_EN", name: "Microsoft David - English (United States)" },
        ] });
        await switchEngine("system");
        expect($("#voice").value).toBe("TTS_EN");
    });

    test("falls back to defaults when the API lists no voices", async () => {
        routes[`${API}/voices?engine=system`] = () => jsonResponse({ voices: [] });
        await switchEngine("system");
        expect($$("#voice option").map((o) => o.value)).toEqual(["default"]);
    });

    test("unknown engine with no voices falls back to the gTTS default", async () => {
        routes[`${API}/voices?engine=gtts`] = () => jsonResponse({ voices: [] });
        await app.loadVoices();
        expect($("#voice").value).toBe("en");
    });

    test("voice list still usable when the API is down", async () => {
        routes[`${API}/voices?engine=gtts`] = () => Promise.reject(new Error("offline"));
        await app.loadVoices();
        expect($("#voice").value).toBe("en");
    });

    test("works when browser storage is blocked", async () => {
        jest.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
        jest.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
        await app.loadVoices();
        pickVoice("fr");
        expect($("#voice").value).toBe("fr");
    });
});

describe("async info card", () => {
    test("the i button reveals and hides a plain-language explanation", () => {
        const btn = $("#asyncInfoBtn");
        const card = $("#asyncInfo");
        expect(card.hidden).toBe(true);
        expect(btn.getAttribute("aria-expanded")).toBe("false");

        btn.click();
        expect(card.hidden).toBe(false);
        expect(btn.getAttribute("aria-expanded")).toBe("true");
        expect(card.textContent).toMatch(/Asynchronous \(recommended\)/);
        expect(card.textContent).toMatch(/Synchronous:/);
        expect(card.textContent).toMatch(/Jobs/);

        btn.click();
        expect(card.hidden).toBe(true);
    });
});

describe("API status banner", () => {
    test("green banner when healthy", async () => {
        await expect(app.checkAPIHealth()).resolves.toBe(true);
        expect($("#apiStatusText").textContent).toBe("✅ API Connected");
    });

    test("yellow banner listing disabled features", async () => {
        routes[`${API}/health`] = () => jsonResponse({ status: "healthy", warnings: ["ffmpeg not installed", "tesseract not installed"] });
        await app.checkAPIHealth();
        expect($("#apiStatusText").textContent).toContain("some features disabled");
        expect($("#apiStatusText").textContent).toContain("ffmpeg not installed • tesseract not installed");
    });

    test("red banner and convert disabled when the API is unreachable", async () => {
        app.handleFiles([file("a.txt")]);
        routes[`${API}/health`] = () => Promise.reject(new Error("ECONNREFUSED"));
        await expect(app.checkAPIHealth()).resolves.toBe(false);
        expect($("#apiStatusText").textContent).toContain("API Unavailable");
        expect($("#convertBtn").disabled).toBe(true);
    });
});

describe("converting", () => {
    test("single file posts to /convert with the chosen settings", async () => {
        routes[`${API}/convert`] = () => jsonResponse({ job_id: "j1", status: "queued" }, 202);
        await app.loadVoices();
        pickVoice("fr");
        $("#speed").value = "1.3";
        app.handleFiles([file("a.txt")]);

        await app.convertFiles();
        await flush();

        const [url, opts] = fetch.mock.calls.find(([u]) => u === `${API}/convert`);
        expect(url).toBe(`${API}/convert`);
        expect(opts.body.get("engine")).toBe("gtts");
        expect(opts.body.get("voice")).toBe("fr");
        expect(opts.body.get("speed")).toBe("1.3");
        expect(opts.body.get("async")).toBe("true");
        // /api/convert reads request.files["file"] (not "files")
        expect(opts.body.getAll("file").map((f) => f.name)).toEqual(["a.txt"]);
        expect(opts.body.has("files")).toBe(false);

        expect($("#alert").textContent).toBe("1 file(s) queued for conversion");
        expect($$(".file-item")).toHaveLength(0);
        expect($("#jobs-tab").classList.contains("active")).toBe(true);
        expect(fetch).toHaveBeenCalledWith(`${API}/jobs`);
    });

    test("several files go to /batch", async () => {
        routes[`${API}/batch`] = () => jsonResponse({ job_ids: ["a", "b"], job_count: 2 }, 202);
        app.handleFiles([file("a.txt"), file("b.md")]);
        await app.convertFiles();
        const [, opts] = fetch.mock.calls.find(([u]) => u === `${API}/batch`);
        expect(opts.body.getAll("files").map((f) => f.name)).toEqual(["a.txt", "b.md"]);
        expect($("#alert").textContent).toBe("2 file(s) queued for conversion");
    });

    test("sync mode says the page is working, then shows the finished job", async () => {
        let resolve;
        routes[`${API}/convert`] = () => new Promise((r) => { resolve = r; });
        $("#async").checked = false;
        app.handleFiles([file("a.txt")]);

        const pending = app.convertFiles();
        await flush();
        expect($("#convertBtn").textContent).toMatch(/Converting/);
        expect($("#convertBtn").disabled).toBe(true);

        resolve({ ok: true, status: 200, json: () => Promise.resolve({ job_id: "s1", status: "completed" }) });
        await pending;
        expect($("#convertBtn").textContent).toBe("Convert");
        expect($("#alert").textContent).toMatch(/Conversion finished/);
        expect($("#jobs-tab").classList.contains("active")).toBe(true);
    });

    test("server error shows the message and lets the user retry", async () => {
        routes[`${API}/convert`] = () => jsonResponse({ error: "No readable text found in document" }, 500);
        app.handleFiles([file("blank.txt")]);
        await app.convertFiles();
        expect($("#alert").textContent).toBe("No readable text found in document");
        expect($$(".file-item")).toHaveLength(1);
        expect($("#convertBtn").disabled).toBe(false);
    });

    test("server error without a message gets a generic one", async () => {
        routes[`${API}/convert`] = () => jsonResponse({}, 400);
        app.handleFiles([file("a.txt")]);
        await app.convertFiles();
        expect($("#alert").textContent).toBe("Conversion failed");
    });

    test("connection failure explains how to start the API", async () => {
        routes[`${API}/convert`] = () => Promise.reject(new Error("Failed to fetch"));
        app.handleFiles([file("a.txt")]);
        await app.convertFiles();
        expect($("#alert").textContent).toContain("Connection error: Failed to fetch");
        expect($("#alert").textContent).toContain("./start.sh");
        expect($("#convertBtn").disabled).toBe(false);
    });

    test("a non-JSON error (e.g. upload too large) isn't reported as a connection problem", async () => {
        routes[`${API}/convert`] = () => Promise.resolve({
            ok: false, status: 413, json: () => Promise.reject(new SyntaxError("Unexpected token <")),
        });
        app.handleFiles([file("huge.pdf")]);
        await app.convertFiles();
        expect($("#alert").textContent).toBe("File is too large to upload.");
        expect($("#convertBtn").disabled).toBe(false);
    });

    test("other non-JSON errors show the HTTP status", async () => {
        routes[`${API}/convert`] = () => Promise.resolve({
            ok: false, status: 502, json: () => Promise.reject(new SyntaxError("bad")),
        });
        app.handleFiles([file("a.txt")]);
        await app.convertFiles();
        expect($("#alert").textContent).toBe("Server error (HTTP 502)");
    });

    test("does nothing with no files selected", async () => {
        await app.convertFiles();
        expect(fetch).not.toHaveBeenCalled();
    });
});

describe("frontend/backend contract", () => {
    test("upload field names match what the Flask endpoints read", () => {
        const backend = fs.readFileSync(path.join(__dirname, "../backend/app.py"), "utf8");
        const fieldFor = (route) => {
            const block = backend.split(`@app.route("/api/${route}"`)[1].split("@app.route")[0];
            return block.match(/if "(\w+)" not in request\.files/)[1];
        };
        expect(fieldFor("convert")).toBe("file");
        expect(fieldFor("batch")).toBe("files");
    });
});

describe("jobs tab", () => {
    const JOBS = [
        { job_id: "busy", filename: "book.epub", status: "processing", stage: "synthesizing",
          elapsed_seconds: 30, estimated_seconds: 120, created_at: "2026-01-02T10:01:00" },
        { job_id: "done", filename: "report.pdf", status: "completed", duration_seconds: 75,
          created_at: "2026-01-02T10:00:00" },
        { job_id: "bad", filename: "<b>x</b>.txt", status: "failed", error: "No readable <text>",
          created_at: "2026-01-01T09:00:00" },
        { job_id: "waiting", filename: "old.docx", status: "queued", resumed: true,
          created_at: "2026-01-01T08:00:00" },
    ];

    async function openJobsTab(jobs = JOBS) {
        routes[`${API}/jobs`] = () => jsonResponse({ jobs });
        $('[data-tab="jobs"]').click();
        await flush();
    }

    test("shows every job the server has, including earlier sessions", async () => {
        await openJobsTab();
        expect($$(".job-name").map((el) => el.textContent)).toEqual(["book.epub", "report.pdf", "<b>x</b>.txt", "old.docx"]);
        expect($$(".job-status").map((el) => el.textContent)).toEqual(["PROCESSING", "COMPLETED", "FAILED", "QUEUED"]);
    });

    test("running jobs show an ETA and a bar that reflects progress", async () => {
        await openJobsTab();
        const card = $("#job-busy");
        expect(card.querySelector(".progress-bar").style.width).toBe("25%");   // 30 of 120 s
        expect(card.querySelector(".job-eta").textContent).toBe("Converting text to speech - about 1 min 30 s left");
        expect(card.querySelector("[role=progressbar]").getAttribute("aria-valuenow")).toBe("25");
    });

    test("finished, failed and queued jobs", async () => {
        await openJobsTab();
        expect($("#job-done .progress-bar").style.width).toBe("100%");
        expect($("#job-done .job-eta").textContent).toBe("Done in 1 min 15 s");
        expect($("#job-bad .progress-bar").style.width).toBe("0%");
        expect($("#job-waiting .job-eta").textContent).toMatch(/Resumed after restart/);
    });

    test("progress bar moves as the job runs and refreshes itself", async () => {
        await openJobsTab();
        expect($("#job-busy .progress-bar").style.width).toBe("25%");

        routes[`${API}/jobs`] = () => jsonResponse({ jobs: [{ ...JOBS[0], elapsed_seconds: 90 }] });
        jest.advanceTimersByTime(app.JOBS_POLL_MS);
        await flush();
        expect($("#job-busy .progress-bar").style.width).toBe("75%");
        expect($("#job-busy .job-eta").textContent).toMatch(/about 30 s left/);
    });

    test("polling stops when everything is finished or the tab is closed", async () => {
        await openJobsTab([JOBS[1]]);
        expect(app.getState().polling).toBe(false);          // nothing active

        await openJobsTab();
        expect(app.getState().polling).toBe(true);
        $('[data-tab="convert"]').click();
        expect(app.getState().polling).toBe(false);
    });

    test("overlapping refreshes don't start a second polling loop", async () => {
        routes[`${API}/jobs`] = () => jsonResponse({ jobs: [JOBS[0]] });
        $('[data-tab="jobs"]').click();   // e.g. convert switches tab...
        $('[data-tab="jobs"]').click();   // ...while the user also clicks it
        await flush();

        const jobsCalls = () => fetch.mock.calls.filter(([u]) => u === `${API}/jobs`).length;
        const before = jobsCalls();
        jest.advanceTimersByTime(app.JOBS_POLL_MS);
        await flush();
        expect(jobsCalls() - before).toBe(1);  // one poll per interval, not two
    });

    test("a superseded refresh that fails doesn't overwrite the newer list", async () => {
        let rejectFirst;
        routes[`${API}/jobs`] = () => new Promise((_, reject) => { rejectFirst = reject; });
        const first = app.refreshJobs();
        routes[`${API}/jobs`] = () => jsonResponse({ jobs: [JOBS[1]] });
        await app.refreshJobs();
        rejectFirst(new Error("slow and failed"));
        await first;
        expect($(".job-name").textContent).toBe("report.pdf");
    });

    test("download button fetches the audio", async () => {
        await openJobsTab();
        const buttons = $$("[data-download-job]");
        expect(buttons).toHaveLength(1);
        buttons[0].click();
        expect(window.open).toHaveBeenCalledWith(`${API}/download/done`, "_blank");
    });

    test("names and errors are shown safely as text", async () => {
        await openJobsTab();
        expect($(".job-item b")).toBeNull();
        expect($("#job-bad").textContent).toContain("No readable <text>");
    });

    test("empty and unreachable states", async () => {
        await openJobsTab([]);
        expect($("#jobsList").textContent).toContain("No jobs yet");

        routes[`${API}/jobs`] = () => Promise.reject(new Error("offline"));
        await app.refreshJobs();
        expect($("#jobsList").textContent).toContain("Couldn't load jobs");
    });

    test("switching tabs", async () => {
        await openJobsTab();
        expect($("#jobs-tab").classList.contains("active")).toBe(true);
        expect($('[data-tab="jobs"]').classList.contains("active")).toBe(true);
        $('[data-tab="convert"]').click();
        expect($("#convert-tab").classList.contains("active")).toBe(true);
        expect($("#jobs-tab").classList.contains("active")).toBe(false);
    });
});

describe("progress maths", () => {
    test.each([
        [{ status: "processing", elapsed_seconds: 1 }, 5, "Reading document…"],
        [{ status: "processing", elapsed_seconds: 0, estimated_seconds: 100, stage: "synthesizing" }, 5, /about 1 min 40 s left/],
        [{ status: "processing", elapsed_seconds: 500, estimated_seconds: 100, stage: "finishing_audio" }, 95, "Finishing audio - almost done"],
        [{ status: "queued" }, 0, "Waiting in queue…"],
        [{ status: "completed" }, 100, "Done"],
    ])("%o", (job, percent, text) => {
        const result = app.jobProgress(job);
        expect(result.percent).toBe(percent);
        if (text instanceof RegExp) expect(result.text).toMatch(text);
        else expect(result.text).toBe(text);
    });

    test.each([[0, "0 s"], [59.4, "59 s"], [60, "1 min"], [125, "2 min 5 s"]])("formatDuration(%p)", (s, out) => {
        expect(app.formatDuration(s)).toBe(out);
    });
});

describe("API address", () => {
    test("uses the API port from config.js", async () => {
        window.DTS_CONFIG = { apiPort: 5001 };
        try {
            jest.isolateModules(() => {
                app = require("../frontend/app.js");
            });
            await app.loadVoices();
            expect(fetch).toHaveBeenCalledWith("http://localhost:5001/api/voices?engine=gtts");
        } finally {
            delete window.DTS_CONFIG;
        }
    });

    test("uses the host the page was served from", () => {
        // jsdom serves the test page from http://localhost/
        expect(fetch).not.toHaveBeenCalled();
        return app.loadVoices().then(() => {
            expect(fetch).toHaveBeenCalledWith(`http://${window.location.hostname}:5000/api/voices?engine=gtts`);
        });
    });
});

describe("escapeHtml", () => {
    test("escapes all HTML-significant characters", () => {
        expect(app.escapeHtml(`<a href="x" title='y'>&</a>`))
            .toBe("&lt;a href=&quot;x&quot; title=&#39;y&#39;&gt;&amp;&lt;/a&gt;");
    });
});
