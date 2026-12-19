# Document-to-Speech API

The web UI is the normal way to use this program; this page documents the REST API behind
it. Every conversion is queued and processed by a single background worker, one job at a
time, in the order submitted.

## Base URL

```
http://localhost:5000/api
```

The port comes from `BACKEND_PORT` in `.env` (defaults in `.env.example`) (`start.sh` picks the next free port if it is taken).

## Why clients poll

Converting a long document takes minutes: text is read, split into chunks, each chunk is
sent to the TTS engine (and retried when it is rate limited), and the audio is joined and
post-processed. An HTTP request can't be held open that long, so `POST /api/convert`
answers immediately with a job id and the client asks `GET /api/jobs` every couple of
seconds for `status`, `stage`, `chunks_done`/`chunks_total` and the time estimate until
the job is `completed`. Jobs live on disk, so they also survive a server restart.

## Endpoints

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/health` | Server status, whether ffmpeg/tesseract are installed, supported formats |
| GET | `/api/options` | Everything the UI needs to build its form: engines, speed limits, upload limit, formats |
| GET | `/api/voices?engine=` | Voices of a TTS engine |
| POST | `/api/convert` | Queue one or more documents for conversion |
| GET | `/api/jobs` | Every job on disk, newest first (includes earlier sessions) |
| GET | `/api/jobs/<job_id>` | One job's status and progress |
| POST | `/api/jobs/<job_id>/cancel` | Stop a queued or running job |
| POST | `/api/jobs/<job_id>/retry` | Run a failed or cancelled job again |
| DELETE | `/api/jobs/<job_id>` | Delete a finished job with its document and audio |
| GET | `/api/sample` | A few seconds of speech to preview an engine, voice and speed |
| GET | `/api/download/<job_id>` | The finished audio file |

`GET /` returns the health payload plus a link to the web UI.

---

### GET /api/options

```json
{
  "engines": [
    { "id": "gtts", "label": "Google TTS (Online, High Quality)" },
    { "id": "system", "label": "System TTS (Offline, Fast)" }
  ],
  "default_engine": "gtts",
  "speed": { "min": 0.5, "max": 2.0, "step": 0.1, "default": 1.0 },
  "max_upload_mb": 100,
  "supported_formats": ["docx", "epub", "pdf", "txt", "..."]
}
```

The limits come from `.env` (`SPEED_MIN`, `SPEED_MAX`, `DEFAULT_SPEED`, `MAX_UPLOAD_MB`,
`DEFAULT_ENGINE`). The UI reads this once at start-up and validates input against it before uploading.

### GET /api/voices?engine=gtts

`engine` is optional (default: `DEFAULT_ENGINE`). An unknown engine returns `400`.

```json
{
  "engine": "gtts",
  "voices": [
    { "id": "en", "name": "English (Google TTS)", "lang": "en", "default": true },
    { "id": "es", "name": "Spanish", "lang": "es" }
  ]
}
```

### POST /api/convert

`multipart/form-data`:

| Field | Required | Description |
|-------|----------|-------------|
| `files` | yes | One or more documents (repeat the field for several) |
| `engine` | no | Engine id from `/api/options` (default: `DEFAULT_ENGINE`) |
| `voice` | no | Voice id from `/api/voices` for that engine; empty or `default` = the engine's default |
| `speed` | no | A number within the `speed` limits from `/api/options` (default: `DEFAULT_SPEED`) |

Validation happens before anything is queued: **if any file or parameter is invalid,
nothing is queued** and the response is `400` with `{"error": "..."}`. Rejected: no files,
an unsupported file type, an empty file, a non-numeric / `nan` / `inf` / out-of-range
speed, an unknown engine, a voice the engine doesn't have. An upload over `MAX_UPLOAD_MB`
(whole request) returns `413`.

**Duplicates are not processed twice.** Before queuing, the jobs folder is checked for the
same file *content* converted with the same engine, voice and speed. Each file in the response
has a `duplicate` flag and the `status` of the job it refers to:

| `duplicate` | `status` | Meaning |
|-------------|----------|---------|
| `false` | `queued` | A new job was created |
| `true` | `queued` or `processing` | The same conversion is already waiting or running. Nothing new was queued; the client should tell the user to wait for it to finish before submitting again |
| `true` | `completed` | The same conversion already finished and its audio is still on disk. Nothing was processed again; download it with the returned `job_id` |

A previous *failed* job doesn't count: submitting again retries it. Changing the engine,
voice or speed is a different conversion and is queued. A job whose folder was deleted by
hand no longer counts either.

**Response** — `202` if at least one job was queued, otherwise `200`:

```json
{
  "jobs": [
    { "filename": "report.pdf", "job_id": "uuid-1", "duplicate": false, "status": "queued",
      "message": "report.pdf was added to the queue." },
    { "filename": "notes.md", "job_id": "uuid-2", "duplicate": true, "status": "processing",
      "message": "notes.md is already being converted with these settings. Please wait for it to finish before submitting it again." }
  ],
  "queued": 1,
  "message": "1 file(s) queued for conversion. 1 file(s) skipped because they are already queued or converted."
}
```

### GET /api/jobs and GET /api/jobs/{job_id}

`/api/jobs` returns `{"jobs": [...]}`; each job looks like:

```json
{
  "job_id": "uuid",
  "filename": "report.pdf",
  "source_file": "report.pdf",
  "engine": "gtts",
  "voice": "en",
  "speed": 1.0,
  "status": "processing",
  "stage": "synthesizing",
  "chunks_done": 3,
  "chunks_total": 12,
  "notice": "Google TTS (Online, High Quality) is rate limiting requests - retrying in 8 s (retry 2 of 5)",
  "text_chars": 11840,
  "estimated_seconds": 74.2,
  "elapsed_seconds": 21.5,
  "created_at": "2026-12-19T11:30:00",
  "started_at": "2026-12-19T11:30:02",
  "completed_at": null,
  "duration_seconds": null,
  "output_file": null,
  "error": null,
  "resumed": false
}
```

- `status`: `queued`, `processing`, `completed`, `failed` or `cancelled` (`error` says why a job failed).
- `cancel_requested`: true while a running job has been asked to stop and is finishing its current part.
- `retries`: how many times the job was run again with `/retry`.
- `stage` (while processing): `extracting`, `synthesizing`, `finishing_audio`.
- `chunks_done` / `chunks_total`: progress through the text pieces while synthesizing.
- `notice`: set only while a piece is being retried after a rate limit or network error;
  cleared as soon as it goes through.
- `estimated_seconds` is the estimated total time; after the first chunk it is based on
  the measured speed of this very document. `elapsed_seconds` is measured by the server.
- `resumed`: the job was restarted after a server restart.

An unknown id returns `404`.

### POST /api/jobs/{job_id}/cancel

Stops a job. A **queued** job is cancelled at once (`status: "cancelled"`). A **running** job
is asked to stop: it returns immediately with `cancel_requested: true` and halts before its
next part, or as soon as a rate-limit wait ends, so it can take a few seconds (a part that is
already being sent to the TTS engine finishes first). If the audio is already being post-processed
the job simply completes. A job that already finished returns `409`.

### POST /api/jobs/{job_id}/retry

Runs a `failed` or `cancelled` job again, in place: same job id, folder and settings, `status`
back to `queued`, `retries` incremented. Returns `202` with the job. Any other state returns
`409`, and so does a job whose identical conversion was submitted again in the meantime (use
that job instead).

### DELETE /api/jobs/{job_id}

Removes a `completed`, `failed` or `cancelled` job: its record, its folder, the document and
the audio. `{"deleted": "<job_id>"}` on success. A `queued` or `processing` job returns `409`
(cancel it first). Once deleted, the same file can be converted again.

Unknown job ids return `404` for all three.

### GET /api/sample

Query parameters `engine`, `voice` and `speed`, validated exactly like `/api/convert` (`400`
on invalid input). Returns a short spoken sentence in the voice's language as `audio/mpeg`
(`audio/wav` without ffmpeg). Samples are cached in memory per engine, voice and speed, and
a rate-limited sample retries only once; a failure returns `502`.

### GET /api/download/{job_id}

The finished MP3 as an attachment, named after the document (`report.pdf` → `report.mp3`).
`400` if the job isn't completed, `404` if the job or file doesn't exist.

(With ffmpeg missing, audio is delivered as the engine produced it, e.g. WAV for the
system engine; see `/api/health`.)

---

## How a conversion works

1. **Extract** the text (PDF/ebook via PyMuPDF with OCR fallback, Office, HTML/Markdown, images via OCR).
2. **Chunk** it at paragraph, then sentence, then word boundaries into pieces of at most `TTS_CHUNK_CHARS` characters.
3. **Synthesize** each chunk. A chunk that fails with a rate limit or network error is retried up to `TTS_MAX_RETRIES` times, waiting `TTS_BACKOFF_BASE_SECONDS`, then double that, and so on (capped at `TTS_BACKOFF_MAX_SECONDS`, plus up to 25% random jitter). If it still fails the job fails with a message naming the chunk.
4. **Join** the audio parts, then adjust speed and normalize volume (needs ffmpeg) and export MP3.

## Errors

Errors are JSON with an `error` field:

```json
{ "error": "Speed must be a number between 0.5 and 2.0, got 'abc'" }
```

| Status | Meaning |
|--------|---------|
| `200` | OK (for `/convert`: nothing new was queued, see each job's `duplicate` and `status`) |
| `202` | At least one job was queued |
| `400` | Invalid input or job not ready |
| `404` | Unknown job or file |
| `409` | The job is in the wrong state for that action (e.g. deleting a running job) |
| `413` | Upload larger than `MAX_UPLOAD_MB` |
| `502` | The TTS engine failed while making a sample |
| `500` | Unexpected server error (details in `logs/document_to_speech.log`) |

## Example

```bash
curl -X POST http://localhost:5000/api/convert \
  -F "files=@report.pdf" -F "files=@notes.md" \
  -F "engine=gtts" -F "voice=en" -F "speed=1.2"

curl http://localhost:5000/api/jobs/<job_id>
curl -OJ http://localhost:5000/api/download/<job_id>
```
