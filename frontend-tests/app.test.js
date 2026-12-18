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

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

beforeEach(() => {
    jest.useFakeTimers();
    document.documentElement.innerHTML = html.replace(/<script[\s\S]*?<\/script>/g, "");

    routes = {
        [`${API}/health`]: () => jsonResponse({ status: "healthy", warnings: null }),
        [`${API}/voices?engine=gtts`]: () => jsonResponse({ voices: [{ id: "en", name: "English" }, { id: "fr", name: "French" }] }),
        [`${API}/voices?engine=system`]: () => jsonResponse({ voices: [] }),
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

    test("voices load from the API", async () => {
        await app.loadVoices();
        expect($$("#voice option").map((o) => [o.value, o.textContent]))
            .toEqual([["en", "English"], ["fr", "French"]]);
    });

    test("changing engine reloads voices, falling back to defaults when the API lists none", async () => {
        $("#engine").value = "system";
        $("#engine").dispatchEvent(new Event("change"));
        await flush();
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
        expect($("#voice option").textContent).toBe("English (Default)");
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
        routes[`${API}/jobs/j1`] = () => jsonResponse({ filename: "a.txt", status: "queued", created_at: "2026-01-01T00:00:00" });
        await app.loadVoices();
        $("#voice").value = "fr";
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
        expect(opts.body.getAll("files").map((f) => f.name)).toEqual(["a.txt"]);

        expect($("#alert").textContent).toBe("1 file(s) queued for conversion");
        expect($$(".file-item")).toHaveLength(0);
        // Async mode jumps straight to the Jobs tab
        expect($("#jobs-tab").classList.contains("active")).toBe(true);
        expect(app.getState().jobs).toEqual(["j1"]);
    });

    test("several files go to /batch", async () => {
        routes[`${API}/batch`] = () => jsonResponse({ job_ids: ["a", "b"], job_count: 2 }, 202);
        routes[`${API}/jobs/a`] = routes[`${API}/jobs/b`] = () => jsonResponse({ filename: "x", status: "queued", created_at: "2026-01-01" });
        app.handleFiles([file("a.txt"), file("b.md")]);
        await app.convertFiles();
        expect(fetch.mock.calls.some(([u]) => u === `${API}/batch`)).toBe(true);
        expect(app.getState().jobs).toEqual(["a", "b"]);
    });

    test("sync mode stays on the Convert tab", async () => {
        routes[`${API}/convert`] = () => jsonResponse({ job_id: "s1", status: "completed" });
        $("#async").checked = false;
        app.handleFiles([file("a.txt")]);
        await app.convertFiles();
        expect($("#convert-tab").classList.contains("active")).toBe(true);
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
        expect($("#alert").textContent).toContain("python run.py");
        expect($("#convertBtn").disabled).toBe(false);
    });

    test("does nothing with no files selected", async () => {
        await app.convertFiles();
        expect(fetch).not.toHaveBeenCalled();
    });
});

describe("jobs tab", () => {
    beforeEach(() => {
        routes[`${API}/jobs/done`] = () => jsonResponse({ filename: "report.pdf", status: "completed", started_at: "2026-01-01T10:00:00" });
        routes[`${API}/jobs/busy`] = () => jsonResponse({ filename: "book.epub", status: "processing", created_at: "2026-01-01T10:01:00" });
        routes[`${API}/jobs/bad`] = () => jsonResponse({ filename: "<b>x</b>.txt", status: "failed", error: "No readable <text>", created_at: "2026-01-01" });
    });

    test("shows every job, not just the last one", async () => {
        app.setJobs(["done", "busy", "bad"]);
        await app.refreshJobs();
        expect($$(".job-name").map((el) => el.textContent)).toEqual(["report.pdf", "book.epub", "<b>x</b>.txt"]);
        expect($$(".job-status").map((el) => el.textContent)).toEqual(["COMPLETED", "PROCESSING", "FAILED"]);
    });

    test("progress bars reflect status", async () => {
        app.setJobs(["done", "busy", "bad"]);
        await app.refreshJobs();
        expect($$(".progress-bar").map((el) => el.style.width)).toEqual(["100%", "50%", "0%"]);
    });

    test("completed jobs have a working Download button", async () => {
        app.setJobs(["done", "busy"]);
        await app.refreshJobs();
        const buttons = $$("[data-download-job]");
        expect(buttons).toHaveLength(1);
        buttons[0].click();
        expect(window.open).toHaveBeenCalledWith(`${API}/download/done`, "_blank");
    });

    test("failed jobs show their error safely as text", async () => {
        app.setJobs(["bad"]);
        await app.refreshJobs();
        expect($(".job-item b")).toBeNull();
        expect($(".job-item").textContent).toContain("No readable <text>");
    });

    test("one job failing to load doesn't hide the others", async () => {
        app.setJobs(["done", "missing", "busy"]);
        await app.refreshJobs();
        expect($$(".job-name").map((el) => el.textContent)).toEqual(["report.pdf", "book.epub"]);
    });

    test("switching to the Jobs tab refreshes the list", async () => {
        app.setJobs(["done"]);
        $('[data-tab="jobs"]').click();
        await flush();
        expect($("#jobs-tab").classList.contains("active")).toBe(true);
        expect($('[data-tab="jobs"]').classList.contains("active")).toBe(true);
        expect($(".job-name").textContent).toBe("report.pdf");

        $('[data-tab="convert"]').click();
        expect($("#convert-tab").classList.contains("active")).toBe(true);
        expect($("#jobs-tab").classList.contains("active")).toBe(false);
    });
});

describe("escapeHtml", () => {
    test("escapes all HTML-significant characters", () => {
        expect(app.escapeHtml(`<a href="x" title='y'>&</a>`))
            .toBe("&lt;a href=&quot;x&quot; title=&#39;y&#39;&gt;&amp;&lt;/a&gt;");
    });
});
