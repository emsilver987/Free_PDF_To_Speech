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

const OPTIONS = {
    engines: [
        { id: "gtts", label: "Google TTS (Online, High Quality)" },
        { id: "system", label: "System TTS (Offline, Fast)" },
    ],
    default_engine: "gtts",
    speed: { min: 0.5, max: 2.0, step: 0.1, default: 1.0 },
    max_upload_mb: 100,
    supported_formats: ["pdf", "epub", "txt", "md", "html", "docx", "png", "jpeg", "jpg"],
};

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
        [`${API}/options`]: () => jsonResponse(OPTIONS),
        [`${API}/voices?engine=gtts`]: () => jsonResponse({ voices: GTTS_VOICES }),
        [`${API}/voices?engine=system`]: () => jsonResponse({ voices: SYSTEM_VOICES }),
        [`${API}/jobs`]: () => jsonResponse({ jobs: [] }),
    };
    global.fetch = jest.fn((url) => {
        const handler = routes[url];
        return handler ? handler() : Promise.reject(new Error(`No mock for ${url}`));
    });
    window.open = jest.fn();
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

    test("DOMContentLoaded checks API health, loads options and voices, polls health every 10s", async () => {
        document.dispatchEvent(new Event("DOMContentLoaded"));
        await flush();
        expect(fetch).toHaveBeenCalledWith(`${API}/health`, expect.any(Object));
        expect(fetch).toHaveBeenCalledWith(`${API}/options`);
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

describe("options from the backend", () => {
    test("there is no async checkbox or info card any more", () => {
        expect($("#async")).toBeNull();
        expect($("#asyncInfo")).toBeNull();
    });

    test("engines, speed slider, file picker and hint come from /options", async () => {
        routes[`${API}/options`] = () => jsonResponse({
            ...OPTIONS,
            engines: [{ id: "gtts", label: "Only Google" }],
            speed: { min: 0.8, max: 1.6, step: 0.2, default: 1.2 },
            max_upload_mb: 25,
            supported_formats: ["pdf", "txt"],
        });
        await app.loadOptions();
        expect($$("#engine option").map((o) => o.textContent)).toEqual(["Only Google"]);
        expect([$("#speed").min, $("#speed").max, $("#speed").step, $("#speed").value]).toEqual(["0.8", "1.6", "0.2", "1.2"]);
        expect($("#speedValue").textContent).toBe("1.2x");
        expect($("#limitsHint").textContent).toContain("up to 25 MB");

        app.handleFiles([file("a.pdf"), file("b.epub")]);   // epub no longer supported
        expect($$(".file-item-name").map((el) => el.textContent)).toEqual(["a.pdf"]);
    });

    test("keeps the chosen engine when options reload, else uses the default", async () => {
        await app.loadOptions();
        $("#engine").value = "system";
        await app.loadOptions();
        expect($("#engine").value).toBe("system");

        routes[`${API}/options`] = () => jsonResponse({ ...OPTIONS, engines: [OPTIONS.engines[0]] });
        await app.loadOptions();
        expect($("#engine").value).toBe("gtts");
    });

    test("falls back to built-in defaults when /options is unreachable", async () => {
        routes[`${API}/options`] = () => Promise.reject(new Error("offline"));
        await app.loadOptions();
        expect(app.getState().options).toBe(app.FALLBACK_OPTIONS);
        expect($$("#engine option").map((o) => o.value)).toEqual(["gtts", "system"]);
    });

    test("falls back when /options answers with an error status", async () => {
        routes[`${API}/options`] = () => jsonResponse({}, 500);
        await app.loadOptions();
        expect(app.getState().options).toBe(app.FALLBACK_OPTIONS);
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
    const queuedJob = (name, id = "j1") => ({ filename: name, job_id: id, duplicate: false, status: "queued", message: "Queued" });

    async function ready() {
        await app.loadOptions();
        await app.loadVoices();
    }

    test("posts every file to /convert under `files` with the chosen settings", async () => {
        routes[`${API}/convert`] = () => jsonResponse({ jobs: [queuedJob("a.txt")], queued: 1 }, 202);
        await ready();
        pickVoice("fr");
        $("#speed").value = "1.3";
        app.handleFiles([file("a.txt"), file("b.md")]);

        await app.convertFiles();
        await flush();

        const [, opts] = fetch.mock.calls.find(([u]) => u === `${API}/convert`);
        expect(opts.method).toBe("POST");
        expect(opts.body.get("engine")).toBe("gtts");
        expect(opts.body.get("voice")).toBe("fr");
        expect(opts.body.get("speed")).toBe("1.3");
        expect(opts.body.has("async")).toBe(false);
        expect(opts.body.has("file")).toBe(false);
        expect(opts.body.getAll("files").map((f) => f.name)).toEqual(["a.txt", "b.md"]);
        expect(fetch.mock.calls.some(([u]) => u === `${API}/batch`)).toBe(false);

        expect($("#alert").className).toContain("alert-success");
        expect($("#alert").textContent).toBe("1 file(s) queued for conversion.");
        expect($$(".file-item")).toHaveLength(0);
        expect($("#jobs-tab").classList.contains("active")).toBe(true);
        expect(fetch).toHaveBeenCalledWith(`${API}/jobs`);
    });

    test("a duplicate that is queued or processing tells the user to wait (warning, not success)", async () => {
        const message = "a.txt is already being converted - please wait for it to finish before submitting it again.";
        routes[`${API}/convert`] = () => jsonResponse({
            jobs: [{ filename: "a.txt", job_id: "j9", duplicate: true, status: "processing", message }], queued: 0 }, 200);
        await ready();
        app.handleFiles([file("a.txt")]);
        await app.convertFiles();
        expect($("#alert").className).toContain("alert-warning");
        expect($("#alert").textContent).toBe(message);
        expect($("#jobs-tab").classList.contains("active")).toBe(true);
    });

    test("a duplicate that is only waiting in the queue is also a wait warning", async () => {
        const message = "a.txt is already being converted. Please wait.";
        routes[`${API}/convert`] = () => jsonResponse({
            jobs: [{ filename: "a.txt", job_id: "j9", duplicate: true, status: "queued", message }], queued: 0 }, 200);
        await ready();
        app.handleFiles([file("a.txt")]);
        await app.convertFiles();
        expect($("#alert").className).toContain("alert-warning");
    });

    test("a duplicate that already completed is an info message pointing at the Jobs tab", async () => {
        const message = "a.txt was already converted with these settings - download it from the Jobs tab.";
        routes[`${API}/convert`] = () => jsonResponse({
            jobs: [{ filename: "a.txt", job_id: "j9", duplicate: true, status: "completed", message }], queued: 0 }, 200);
        await ready();
        app.handleFiles([file("a.txt")]);
        await app.convertFiles();
        expect($("#alert").className).toContain("alert-info");
        expect($("#alert").textContent).toBe(message);
    });

    test("mixed results are summarised in one alert, warning wins", async () => {
        routes[`${API}/convert`] = () => jsonResponse({
            jobs: [
                queuedJob("a.txt", "1"),
                queuedJob("b.txt", "2"),
                { filename: "c.txt", job_id: "3", duplicate: true, status: "processing", message: "c.txt: wait." },
                { filename: "d.txt", job_id: "4", duplicate: true, status: "completed", message: "d.txt: done." },
            ], queued: 2 }, 202);
        await ready();
        app.handleFiles([file("a.txt"), file("b.txt"), file("c.txt"), file("d.txt")]);
        await app.convertFiles();
        expect($("#alert").className).toContain("alert-warning");
        expect($("#alert").textContent).toBe("2 file(s) queued for conversion. c.txt: wait. d.txt: done.");
    });

    test("falls back to the server's message when it lists no jobs", async () => {
        routes[`${API}/convert`] = () => jsonResponse({ message: "Nothing new." }, 200);
        await ready();
        app.handleFiles([file("a.txt")]);
        await app.convertFiles();
        expect($("#alert").textContent).toBe("Nothing new.");
        routes[`${API}/convert`] = () => jsonResponse({}, 200);
        app.handleFiles([file("a.txt")]);
        await app.convertFiles();
        expect($("#alert").textContent).toBe("Nothing to convert.");
    });

    test("the button is disabled while the request is in flight", async () => {
        let resolve;
        routes[`${API}/convert`] = () => new Promise((r) => { resolve = r; });
        await ready();
        app.handleFiles([file("a.txt")]);
        const pending = app.convertFiles();
        await flush();
        expect($("#convertBtn").disabled).toBe(true);
        resolve({ ok: true, status: 202, json: () => Promise.resolve({ jobs: [queuedJob("a.txt")] }) });
        await pending;
        expect($("#convertBtn").textContent).toBe("Convert");
    });

    test("server error shows the message and lets the user retry", async () => {
        routes[`${API}/convert`] = () => jsonResponse({ error: "Speed must be a number between 0.5 and 2.0" }, 400);
        await ready();
        app.handleFiles([file("blank.txt")]);
        await app.convertFiles();
        expect($("#alert").textContent).toBe("Speed must be a number between 0.5 and 2.0");
        expect($("#alert").className).toContain("alert-error");
        expect($$(".file-item")).toHaveLength(1);
        expect($("#convertBtn").disabled).toBe(false);
    });

    test("server error without a message gets a generic one", async () => {
        routes[`${API}/convert`] = () => jsonResponse({}, 400);
        await ready();
        app.handleFiles([file("a.txt")]);
        await app.convertFiles();
        expect($("#alert").textContent).toBe("Conversion failed");
    });

    test("connection failure explains how to start the API", async () => {
        routes[`${API}/convert`] = () => Promise.reject(new Error("Failed to fetch"));
        await ready();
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
        await ready();
        app.handleFiles([file("huge.pdf")]);
        await app.convertFiles();
        expect($("#alert").textContent).toBe("File is too large to upload.");
        expect($("#convertBtn").disabled).toBe(false);
    });

    test("other non-JSON errors show the HTTP status", async () => {
        routes[`${API}/convert`] = () => Promise.resolve({
            ok: false, status: 502, json: () => Promise.reject(new SyntaxError("bad")),
        });
        await ready();
        app.handleFiles([file("a.txt")]);
        await app.convertFiles();
        expect($("#alert").textContent).toBe("Server error (HTTP 502)");
    });
});

describe("validation before submitting", () => {
    const posted = () => fetch.mock.calls.some(([u]) => u === `${API}/convert`);

    beforeEach(async () => {
        await app.loadOptions();
        await app.loadVoices();
    });

    async function expectBlocked(message) {
        await app.convertFiles();
        expect($("#alert").textContent).toMatch(message);
        expect($("#alert").className).toContain("alert-error");
        expect(posted()).toBe(false);
    }

    test("valid form passes", () => {
        app.handleFiles([file("a.txt")]);
        expect(app.validateSubmission()).toBeNull();
    });

    test("no files", async () => {
        await expectBlocked(/at least one file/);
    });

    test("empty (0-byte) files are blocked by name", async () => {
        app.handleFiles([file("ok.txt"), file("empty.txt", "", 0)]);
        await expectBlocked(/Empty file\(s\) can't be converted: empty\.txt/);
    });

    test("total size over the limit is blocked", async () => {
        routes[`${API}/options`] = () => jsonResponse({ ...OPTIONS, max_upload_mb: 1 });
        await app.loadOptions();
        app.handleFiles([file("a.txt", "", 700 * 1024), file("b.txt", "", 700 * 1024)]);
        await expectBlocked(/total 1\.4 MB, over the 1 MB upload limit/);
    });

    test("total size exactly at the limit is allowed", async () => {
        routes[`${API}/options`] = () => jsonResponse({ ...OPTIONS, max_upload_mb: 1 });
        await app.loadOptions();
        app.handleFiles([file("a.txt", "", 1024 * 1024)]);
        expect(app.validateSubmission()).toBeNull();
    });

    test("a file type the backend doesn't support is blocked even if it got into the selection", () => {
        app.handleFiles([file("a.txt")]);
        app.getState().selectedFiles.push(file("sneaky.exe"));
        expect(app.validateSubmission()).toMatch(/Unsupported file type: sneaky\.exe/);
    });

    test("duplicate files in the selection are ignored with a note", () => {
        const a = file("a.txt");
        app.handleFiles([a]);
        app.handleFiles([a, file("b.txt")]);
        expect($$(".file-item-name").map((el) => el.textContent)).toEqual(["a.txt", "b.txt"]);
        expect($("#alert").textContent).toBe("Ignored duplicate file(s): a.txt");
        expect($("#alert").className).toContain("alert-info");
    });

    test("duplicates within one drop are also ignored; only duplicates adds nothing", () => {
        const a = file("a.txt");
        app.handleFiles([a, a]);
        expect($$(".file-item")).toHaveLength(1);
        app.handleFiles([a]);
        expect($$(".file-item")).toHaveLength(1);
    });

    test("same name but different content is not a duplicate", () => {
        app.handleFiles([file("a.txt", "", 100), file("a.txt", "", 200)]);
        expect($$(".file-item")).toHaveLength(2);
    });

    test("unsupported and duplicate notes are combined", () => {
        const a = file("a.txt");
        app.handleFiles([a]);
        app.handleFiles([a, file("x.exe")]);
        expect($("#alert").textContent).toBe("Skipped unsupported file(s): x.exe. Ignored duplicate file(s): a.txt");
    });

    test("engine must be one of the backend's engines", async () => {
        app.handleFiles([file("a.txt")]);
        $("#engine").innerHTML = '<option value="bogus">bogus</option>';
        await expectBlocked(/Choose a TTS engine/);
    });

    test("a voice must be selected and exist in the loaded list", async () => {
        app.handleFiles([file("a.txt")]);
        $("#voice").innerHTML = "";
        await expectBlocked(/Choose a voice/);
        $("#voice").innerHTML = '<option value="zz">zz</option>';
        await expectBlocked(/Choose a voice/);
    });

    test.each([["0.4"], ["2.5"], ["abc"], [""]])("speed %p is rejected", async (value) => {
        app.handleFiles([file("a.txt")]);
        Object.defineProperty($("#speed"), "value", { value, configurable: true });
        await expectBlocked(/Speed must be a number between 0\.5 and 2/);
    });

    test("speed at the limits is accepted", () => {
        app.handleFiles([file("a.txt")]);
        $("#speed").value = "0.5";
        expect(app.validateSubmission()).toBeNull();
        $("#speed").value = "2";
        expect(app.validateSubmission()).toBeNull();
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

    test("shows which part is being converted and any rate-limit notice", async () => {
        const notice = "Google TTS rate limit reached - retrying in 8 s (attempt 2 of 6)";
        await openJobsTab([{ ...JOBS[0], chunks_done: 2, chunks_total: 12, notice }]);
        expect($("#job-busy .job-eta").textContent)
            .toBe("Waiting out a rate limit (part 3 of 12) - about 1 min 30 s left");
        expect($("#job-busy .job-notice").textContent).toBe(notice);
    });

    test("part counter never exceeds the total and no notice box without a notice", async () => {
        await openJobsTab([{ ...JOBS[0], chunks_done: 12, chunks_total: 12, notice: null }]);
        expect($("#job-busy .job-eta").textContent).toContain("(part 12 of 12)");
        expect($("#job-busy .job-notice")).toBeNull();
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

describe("job buttons", () => {
    const base = { created_at: "2026-01-02T10:00:00" };
    const JOBS = [
        { ...base, job_id: "busy", filename: "book.epub", status: "processing", stage: "synthesizing",
          elapsed_seconds: 30, estimated_seconds: 120 },
        { ...base, job_id: "wait", filename: "next.txt", status: "queued" },
        { ...base, job_id: "done", filename: "report.pdf", status: "completed", duration_seconds: 75 },
        { ...base, job_id: "bad", filename: "bad.txt", status: "failed", error: "boom" },
        { ...base, job_id: "off", filename: "stopped.md", status: "cancelled" },
        { ...base, job_id: "stopping", filename: "slow.pdf", status: "processing", cancel_requested: true,
          elapsed_seconds: 10, estimated_seconds: 100 },
    ];

    const buttons = (id) => $$(`#job-${id} .job-actions button`).map((b) => b.textContent);

    async function openJobsTab(jobs = JOBS) {
        routes[`${API}/jobs`] = jest.fn(() => jsonResponse({ jobs }));
        $('[data-tab="jobs"]').click();
        await flush();
    }

    const click = async (id, kind) => {
        $(`#job-${id} [data-job-action="${kind}"]`).click();
        await flush();
    };

    beforeEach(() => {
        window.confirm = jest.fn(() => true);
    });

    test("each state offers the actions that make sense for it", async () => {
        await openJobsTab();
        expect(buttons("busy")).toEqual(["Cancel"]);
        expect(buttons("wait")).toEqual(["Cancel"]);
        expect(buttons("done")).toEqual(["Download", "Delete"]);
        expect(buttons("bad")).toEqual(["Retry", "Delete"]);
        expect(buttons("off")).toEqual(["Retry", "Delete"]);
    });

    test("a job that is being cancelled shows it and can't be cancelled twice", async () => {
        await openJobsTab();
        expect(buttons("stopping")).toEqual(["Cancelling…"]);
        expect($("#job-stopping [data-job-action]").disabled).toBe(true);
        expect($("#job-stopping .job-eta").textContent).toContain("Cancelling");
    });

    test("a cancelled job is labelled as such", async () => {
        await openJobsTab();
        expect($("#job-off .job-status").textContent).toBe("CANCELLED");
        expect($("#job-off .job-status").className).toContain("status-cancelled");
        expect($("#job-off .job-eta").textContent).toBe("Cancelled");
        expect(app.jobProgress({ status: "cancelled" })).toEqual({ percent: 0, text: "Cancelled" });
    });

    test("cancel POSTs to the job, confirms, and refreshes the list", async () => {
        routes[`${API}/jobs/busy/cancel`] = () => jsonResponse({ job_id: "busy", status: "processing" });
        await openJobsTab();
        routes[`${API}/jobs`].mockClear();
        await click("busy", "cancel");

        expect(fetch).toHaveBeenCalledWith(`${API}/jobs/busy/cancel`, { method: "POST" });
        expect($("#alert").className).toContain("alert-success");
        expect($("#alert").textContent).toBe("Cancel requested.");
        expect(routes[`${API}/jobs`]).toHaveBeenCalled();
        expect(window.confirm).not.toHaveBeenCalled();         // cancelling needs no confirmation
    });

    test("retry POSTs to the job and refreshes the list", async () => {
        routes[`${API}/jobs/bad/retry`] = () => jsonResponse({ job_id: "bad", status: "queued" }, 202);
        await openJobsTab();
        routes[`${API}/jobs`].mockClear();
        await click("bad", "retry");

        expect(fetch).toHaveBeenCalledWith(`${API}/jobs/bad/retry`, { method: "POST" });
        expect($("#alert").textContent).toBe("Job queued to run again.");
        expect(routes[`${API}/jobs`]).toHaveBeenCalled();
    });

    test("delete asks first, then sends DELETE and refreshes", async () => {
        routes[`${API}/jobs/done`] = () => jsonResponse({ deleted: "done" });
        await openJobsTab();
        routes[`${API}/jobs`].mockClear();
        await click("done", "delete");

        expect(window.confirm).toHaveBeenCalledWith("Delete report.pdf and its audio? This can't be undone.");
        expect(fetch).toHaveBeenCalledWith(`${API}/jobs/done`, { method: "DELETE" });
        expect($("#alert").textContent).toBe("Job deleted.");
        expect(routes[`${API}/jobs`]).toHaveBeenCalled();
    });

    test("declining the delete confirmation changes nothing", async () => {
        window.confirm = jest.fn(() => false);
        await openJobsTab();
        fetch.mockClear();
        await click("done", "delete");
        expect(fetch).not.toHaveBeenCalled();
        expect($("#alert").className).not.toContain("show");
    });

    test("a refused action shows the server's reason and still refreshes", async () => {
        routes[`${API}/jobs/busy/cancel`] = () => jsonResponse({ error: "Only queued or running jobs can be cancelled" }, 409);
        await openJobsTab();
        routes[`${API}/jobs`].mockClear();
        await click("busy", "cancel");
        expect($("#alert").className).toContain("alert-error");
        expect($("#alert").textContent).toBe("Only queued or running jobs can be cancelled");
        expect(routes[`${API}/jobs`]).toHaveBeenCalled();
    });

    test("a refusal without a JSON body gets a generic message", async () => {
        routes[`${API}/jobs/bad/retry`] = () => Promise.resolve({ ok: false, status: 502, json: () => Promise.reject(new Error("html")) });
        await openJobsTab();
        await click("bad", "retry");
        expect($("#alert").textContent).toBe("Could not retry the job (HTTP 502)");
    });

    test("an unreachable API is explained", async () => {
        await openJobsTab();
        await click("bad", "retry");            // no mock for the retry URL -> fetch rejects
        expect($("#alert").className).toContain("alert-error");
        expect($("#alert").textContent).toContain("Connection error");
    });

    test("an unknown action does nothing", async () => {
        await openJobsTab();
        fetch.mockClear();
        await app.runJobAction("done", "explode");
        expect(fetch).not.toHaveBeenCalled();
    });

    test("job and file names with markup can't break the buttons", async () => {
        await openJobsTab([{ ...base, job_id: 'x"y', filename: '"><img src=x>.txt', status: "failed", error: "e" }]);
        expect($(".job-item img")).toBeNull();
        expect($('[data-job-action="delete"]').dataset.jobName).toBe('"><img src=x>.txt');
    });
});

describe("play sample", () => {
    let audios;

    function sampleResponse() {
        return Promise.resolve({ ok: true, status: 200, blob: () => Promise.resolve(new Blob(["mp3"])) });
    }

    beforeEach(async () => {
        audios = [];
        global.Audio = jest.fn(function (url) {
            this.url = url;
            this.listeners = {};
            this.addEventListener = (name, fn) => { this.listeners[name] = fn; };
            this.pause = jest.fn();
            this.play = jest.fn(() => Promise.resolve());
            audios.push(this);
        });
        URL.createObjectURL = jest.fn(() => "blob:sample");
        URL.revokeObjectURL = jest.fn();
        routes[`${API}/sample?engine=gtts&voice=en&speed=1`] = jest.fn(sampleResponse);
        document.dispatchEvent(new Event("DOMContentLoaded"));
        await flush();
    });

    const press = async () => { $("#sampleBtn").click(); await flush(); };

    test("sits next to the voice list", () => {
        expect($(".voice-row #voice")).not.toBeNull();
        expect($(".voice-row #sampleBtn").textContent).toBe("▶ Play sample");
    });

    test("fetches the sample for the chosen engine, voice and speed, and plays it", async () => {
        await press();
        expect(fetch).toHaveBeenCalledWith(`${API}/sample?engine=gtts&voice=en&speed=1`);
        expect(audios).toHaveLength(1);
        expect(audios[0].url).toBe("blob:sample");
        expect(audios[0].play).toHaveBeenCalled();
        expect($("#sampleBtn").textContent).toBe("■ Stop");
        expect($("#sampleBtn").disabled).toBe(false);
    });

    test("uses the current voice and speed", async () => {
        routes[`${API}/sample?engine=gtts&voice=es&speed=1.5`] = jest.fn(sampleResponse);
        pickVoice("es");
        $("#speed").value = "1.5";
        await press();
        expect(fetch).toHaveBeenCalledWith(`${API}/sample?engine=gtts&voice=es&speed=1.5`);
    });

    test("the button is disabled while the sample loads", async () => {
        let release;
        routes[`${API}/sample?engine=gtts&voice=en&speed=1`] = () => new Promise((r) => { release = r; });
        $("#sampleBtn").click();
        await flush();
        expect($("#sampleBtn").disabled).toBe(true);
        expect($("#sampleBtn").textContent).toBe("Loading sample…");
        release(await sampleResponse());
        await flush();
        expect($("#sampleBtn").disabled).toBe(false);
    });

    test("pressing it again stops the sample", async () => {
        await press();
        await press();
        expect(audios[0].pause).toHaveBeenCalled();
        expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:sample");
        expect($("#sampleBtn").textContent).toBe("▶ Play sample");
        expect(fetch.mock.calls.filter(([u]) => String(u).includes("/sample"))).toHaveLength(1);
    });

    test("it resets itself when the sample ends", async () => {
        await press();
        audios[0].listeners.ended();
        expect($("#sampleBtn").textContent).toBe("▶ Play sample");
        expect(URL.revokeObjectURL).toHaveBeenCalled();
    });

    test("changing the voice or engine stops a playing sample", async () => {
        await press();
        pickVoice("es");
        expect(audios[0].pause).toHaveBeenCalled();
        expect($("#sampleBtn").textContent).toBe("▶ Play sample");

        routes[`${API}/sample?engine=gtts&voice=es&speed=1`] = jest.fn(sampleResponse);
        await press();
        await switchEngine("system");
        expect(audios[1].pause).toHaveBeenCalled();
    });

    test("invalid settings are caught before asking the server", async () => {
        Object.defineProperty($("#speed"), "value", { value: "9", configurable: true });   // jsdom clamps range inputs
        fetch.mockClear();
        await press();
        expect(fetch).not.toHaveBeenCalled();
        expect($("#alert").className).toContain("alert-error");
        expect($("#alert").textContent).toContain("Speed must be a number between 0.5 and 2");
    });

    test("a server error is shown with its reason", async () => {
        routes[`${API}/sample?engine=gtts&voice=en&speed=1`] = () => jsonResponse({ error: "Google TTS request failed" }, 502);
        await press();
        expect($("#alert").textContent).toBe("Google TTS request failed");
        expect(audios).toHaveLength(0);
        expect($("#sampleBtn").textContent).toBe("▶ Play sample");
        expect($("#sampleBtn").disabled).toBe(false);
    });

    test("a non-JSON server error gets a generic message", async () => {
        routes[`${API}/sample?engine=gtts&voice=en&speed=1`] = () =>
            Promise.resolve({ ok: false, status: 500, json: () => Promise.reject(new Error("html")) });
        await press();
        expect($("#alert").textContent).toBe("Couldn't load a sample (HTTP 500)");
    });

    test("a blocked or failed playback is reported and the button recovers", async () => {
        global.Audio = jest.fn(function () {
            this.addEventListener = jest.fn();
            this.pause = jest.fn();
            this.play = jest.fn(() => Promise.reject(new Error("autoplay blocked")));
        });
        await press();
        expect($("#alert").textContent).toBe("Couldn't play the sample: autoplay blocked");
        expect($("#sampleBtn").textContent).toBe("▶ Play sample");
        expect(URL.revokeObjectURL).toHaveBeenCalled();
    });

    test("an unreachable API is reported", async () => {
        delete routes[`${API}/sample?engine=gtts&voice=en&speed=1`];
        await press();
        expect($("#alert").textContent).toContain("Couldn't play the sample");
        expect($("#sampleBtn").disabled).toBe(false);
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
