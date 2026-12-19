"""Chunk-level resume: finished audio parts survive a failure or restart"""

import json
import time
from pathlib import Path

import pytest
from gtts import gTTSError

from backend.converters import pipeline
from backend.converters import tts_engine as tts_module
from backend.converters.tts_engine import INFLIGHT, MANIFEST, TTSEngine, TTSError
from backend.tasks import job_queue as jq_module
from backend.tasks.job_queue import JobQueue

# Five sentences of ~38 characters: with TTS_CHUNK_CHARS=50 each one is its own chunk
SENTENCES = [f"Sentence number {i} is right here, ok." for i in range(1, 6)]
TEXT = " ".join(SENTENCES)


class FlakyGTTS:
    """gTTS stand-in: records every request, and fails for any text in `bad`"""

    calls = []
    bad = set()

    def __init__(self, text, lang, slow):
        self.text = text
        FlakyGTTS.calls.append(text)

    def save(self, path):
        if self.text in FlakyGTTS.bad:
            raise gTTSError("429 (Too Many Requests)")
        Path(path).write_bytes(f"<{self.text}>".encode())


@pytest.fixture(autouse=True)
def flaky_gtts(monkeypatch):
    FlakyGTTS.calls, FlakyGTTS.bad = [], set()
    monkeypatch.setattr(tts_module, "gTTS", FlakyGTTS)
    return FlakyGTTS


@pytest.fixture
def tts(make_settings):
    return TTSEngine(make_settings(TTS_CHUNK_CHARS="50", TTS_MAX_RETRIES="1"))


def audio_of(sentences):
    return "".join(f"<{s}>" for s in sentences).encode()


def part(parts, index):
    return parts / f"part_{index:05d}.mp3"


# --- resuming after a failure ----------------------------------------------------------------

def test_a_failed_run_keeps_its_finished_parts_and_the_next_run_only_does_the_rest(tts, tmp_path):
    parts = tmp_path / "parts"
    FlakyGTTS.bad = {SENTENCES[2]}                       # chunk 3 of 5 keeps failing
    with pytest.raises(TTSError, match="gave up on part 3 of 5"):
        tts.synthesize(TEXT, "gtts", "en", tmp_path, parts_dir=parts)

    assert sorted(p.name for p in parts.iterdir() if p.is_file()) == [
        MANIFEST, "part_00001.mp3", "part_00002.mp3"]
    assert part(parts, 1).read_bytes() == audio_of(SENTENCES[:1])

    FlakyGTTS.calls, FlakyGTTS.bad = [], set()           # the network is back
    progress = []
    out = tts.synthesize(TEXT, "gtts", "en", tmp_path, parts_dir=parts,
                         on_progress=lambda **info: progress.append(info))

    assert FlakyGTTS.calls == SENTENCES[2:]              # only chunks 3-5 were synthesized
    assert Path(out).read_bytes() == audio_of(SENTENCES)   # joined in the right order
    assert not parts.exists()                            # success cleans up
    assert progress[0]["chunks_done"] == 2 and progress[0]["chunks_resumed"] == 2
    assert progress[0]["chars_done"] == progress[0]["chars_resumed"] == len(SENTENCES[0]) + len(SENTENCES[1])
    assert [p["chunks_done"] for p in progress] == [2, 3, 4, 5]
    assert progress[-1]["chars_done"] == sum(map(len, SENTENCES))


def test_a_clean_run_reports_nothing_resumed_and_leaves_no_parts(tts, tmp_path):
    progress = []
    out = tts.synthesize(TEXT, "gtts", "en", tmp_path, parts_dir=tmp_path / "parts",
                         on_progress=lambda **info: progress.append(info))
    assert Path(out).read_bytes() == audio_of(SENTENCES)
    assert progress[0]["chars_resumed"] == progress[0]["chunks_resumed"] == 0
    assert not (tmp_path / "parts").exists()
    assert [p.name for p in tmp_path.iterdir()] == [Path(out).name]


def test_a_single_chunk_document_works_with_a_parts_folder(tts, tmp_path):
    out = tts.synthesize("One short sentence.", "gtts", "en", tmp_path, parts_dir=tmp_path / "parts")
    assert Path(out).read_bytes() == b"<One short sentence.>"
    assert not (tmp_path / "parts").exists()


# --- stale parts are never reused ------------------------------------------------------------------

def test_every_input_of_the_plan_changes_its_key(make_settings):
    gtts, system = TTSEngine(make_settings())._engine("gtts"), TTSEngine(make_settings())._engine("system")
    key = lambda engine=gtts, voice="en", chunk="1000", chunks=("a", "b"): TTSEngine(  # noqa: E731
        make_settings(TTS_CHUNK_CHARS=chunk))._plan_key(engine, voice, list(chunks))
    base = key()
    assert base == key() == key(voice="en")
    assert len({base, key(engine=system), key(voice="fr"), key(chunk="80"),
                key(chunks=("a", "c")), key(chunks=("a",)), key(chunks=("ab",))}) == 7
    assert key(voice=None) == key(voice="default")


def test_changed_text_resynthesizes_everything(tts, tmp_path):
    parts = tmp_path / "parts"
    FlakyGTTS.bad = {SENTENCES[2]}
    with pytest.raises(TTSError):
        tts.synthesize(TEXT, "gtts", "en", tmp_path, parts_dir=parts)
    FlakyGTTS.calls, FlakyGTTS.bad = [], set()
    new_sentences = [s.replace("right here", "over there") for s in SENTENCES]
    out = tts.synthesize(" ".join(new_sentences), "gtts", "en", tmp_path, parts_dir=parts)
    assert FlakyGTTS.calls == new_sentences                    # nothing reused
    assert Path(out).read_bytes() == audio_of(new_sentences)   # and no old audio leaked in


def test_changed_voice_resynthesizes_everything(tts, tmp_path):
    parts = tmp_path / "parts"
    FlakyGTTS.bad = {SENTENCES[2]}
    with pytest.raises(TTSError):
        tts.synthesize(TEXT, "gtts", "en", tmp_path, parts_dir=parts)
    FlakyGTTS.calls, FlakyGTTS.bad = [], set()
    tts.synthesize(TEXT, "gtts", "fr", tmp_path, parts_dir=parts)
    assert FlakyGTTS.calls == SENTENCES


def test_changed_chunk_size_resynthesizes_everything(make_settings, tmp_path):
    parts = tmp_path / "parts"
    FlakyGTTS.bad = {SENTENCES[2]}
    with pytest.raises(TTSError):
        TTSEngine(make_settings(TTS_CHUNK_CHARS="50", TTS_MAX_RETRIES="0")).synthesize(
            TEXT, "gtts", "en", tmp_path, parts_dir=parts)
    FlakyGTTS.calls, FlakyGTTS.bad = [], set()
    TTSEngine(make_settings(TTS_CHUNK_CHARS="100")).synthesize(TEXT, "gtts", "en", tmp_path, parts_dir=parts)
    assert len(FlakyGTTS.calls) == 3                      # 5 sentences in chunks of up to 100 chars


def test_a_corrupt_manifest_means_start_fresh(tts, tmp_path):
    parts = tmp_path / "parts"
    parts.mkdir()
    (parts / MANIFEST).write_text("{not json")
    part(parts, 1).write_bytes(b"stale")
    out = tts.synthesize(TEXT, "gtts", "en", tmp_path, parts_dir=parts)
    assert FlakyGTTS.calls == SENTENCES
    assert Path(out).read_bytes() == audio_of(SENTENCES)


def seed(tts, parts, voice="en"):
    """A parts folder holding a valid manifest for TEXT (as an interrupted run would leave)"""
    from backend.converters.chunking import split_text

    chunks = split_text(TEXT, tts.settings.tts_chunk_chars)
    parts.mkdir(parents=True, exist_ok=True)
    (parts / MANIFEST).write_text(json.dumps({"key": tts._plan_key(tts._engine("gtts"), voice, chunks)}))


# --- half-written parts ------------------------------------------------------------------------------

def test_a_half_written_part_is_never_reused(tts, tmp_path):
    parts = tmp_path / "parts"
    seed(tts, parts)
    (parts / INFLIGHT).mkdir()
    (parts / INFLIGHT / "part_00001.mp3").write_bytes(b"HALF")      # died while writing part 1
    part(parts, 2).write_bytes(b"")                                  # and an empty one
    out = tts.synthesize(TEXT, "gtts", "en", tmp_path, parts_dir=parts)
    assert FlakyGTTS.calls == SENTENCES                              # all five were (re)done
    assert b"HALF" not in Path(out).read_bytes()


def test_a_chunk_that_dies_mid_write_is_not_promoted_to_a_part(make_settings, tmp_path, monkeypatch):
    parts = tmp_path / "parts"

    def dies_halfway(self, text, voice, output_file):
        Path(output_file).write_bytes(b"PARTIAL")
        raise RuntimeError("process killed")

    monkeypatch.setattr(tts_module.GoogleTTS, "synthesize_chunk", dies_halfway)
    with pytest.raises(RuntimeError):
        TTSEngine(make_settings(TTS_CHUNK_CHARS="50")).synthesize(TEXT, "gtts", "en", tmp_path, parts_dir=parts)
    assert not part(parts, 1).exists()
    assert (parts / INFLIGHT / "part_00001.mp3").read_bytes() == b"PARTIAL"


def test_the_inflight_folder_is_cleared_when_resuming(tts, tmp_path):
    parts = tmp_path / "parts"
    seed(tts, parts)
    (parts / INFLIGHT).mkdir()
    (parts / INFLIGHT / "junk.mp3").write_bytes(b"x")
    tts.synthesize(TEXT, "gtts", "en", tmp_path, parts_dir=parts)
    assert not parts.exists()


# --- temporary mode is unchanged -----------------------------------------------------------------------

def test_without_a_parts_folder_a_failure_leaves_nothing_behind(tts, tmp_path):
    FlakyGTTS.bad = {SENTENCES[2]}
    with pytest.raises(TTSError):
        tts.synthesize(TEXT, "gtts", "en", tmp_path)
    assert list(tmp_path.iterdir()) == []


# --- through the job queue --------------------------------------------------------------------------------

@pytest.fixture
def conversion(monkeypatch):
    monkeypatch.setattr(pipeline.AudioProcessor, "process_audio", lambda self, path, speed: path)


def wait_for(queue, job_id, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = queue.get_job(job_id)
        if job["status"] in ("completed", "failed"):
            return job
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def queue_settings(make_settings):
    return make_settings(TTS_CHUNK_CHARS="50", TTS_MAX_RETRIES="0", TEXT_CLEANUP="false")


def test_a_failed_job_keeps_its_parts_and_a_rerun_reuses_them(tmp_path, make_settings, conversion):
    settings = queue_settings(make_settings)
    q = JobQueue(tmp_path / "jobs", settings, resume=False)
    result = q.submit(__import__("io").BytesIO(TEXT.encode()), "doc.txt", "doc.txt", "gtts", "en", 1.0)
    job_id = result["job_id"]
    FlakyGTTS.bad = {SENTENCES[3]}                         # fails on chunk 4
    assert wait_for(q, job_id)["status"] == "failed"
    parts = q.job_dir(job_id) / "parts"
    assert sorted(p.name for p in parts.glob("part_*")) == [f"part_0000{i}.mp3" for i in (1, 2, 3)]

    # the parent's retry feature re-runs the same job in place: simulate that here
    FlakyGTTS.calls, FlakyGTTS.bad = [], set()
    q.update_job(job_id, {"status": "queued", "error": None})
    q.queue.put(job_id)
    done = wait_for(q, job_id)
    while done["status"] != "completed":
        done = wait_for(q, job_id)
    assert FlakyGTTS.calls == SENTENCES[3:]
    assert (done["resumed_parts"], done["chars_resumed"]) == (3, sum(map(len, SENTENCES[:3])))
    assert (q.job_dir(job_id) / "doc.mp3").read_bytes() == audio_of(SENTENCES)
    assert not parts.exists()


def test_a_job_interrupted_by_a_restart_resumes_from_its_parts(tmp_path, make_settings, conversion):
    settings = queue_settings(make_settings)
    jobs = tmp_path / "jobs"
    first = JobQueue(jobs, settings, resume=False)
    job_id = first.submit(__import__("io").BytesIO(TEXT.encode()), "doc.txt", "doc.txt",
                          "gtts", "en", 1.0)["job_id"]
    FlakyGTTS.bad = {SENTENCES[2]}
    assert wait_for(first, job_id)["status"] == "failed"

    # the server died mid-job: processing on disk, a half-written part and raw output lying around
    folder = first.job_dir(job_id)
    first.update_job(job_id, {"status": "processing", "error": None})
    (folder / "parts" / INFLIGHT).mkdir(exist_ok=True)
    (folder / "parts" / INFLIGHT / "part_00003.mp3").write_bytes(b"HALF")
    (folder / "speech_old.mp3").write_bytes(b"raw")

    FlakyGTTS.calls, FlakyGTTS.bad = [], set()
    restarted = JobQueue(jobs, settings)                   # resumes pending jobs
    done = wait_for(restarted, job_id)
    assert done["status"] == "completed" and done["resumed"] is True
    assert FlakyGTTS.calls == SENTENCES[2:]
    assert done["resumed_parts"] == 2
    assert (folder / "doc.mp3").read_bytes() == audio_of(SENTENCES)
    assert sorted(p.name for p in folder.iterdir()) == ["doc.mp3", "doc.txt", "job.json"]


def test_restart_cleanup_keeps_finished_parts_but_not_half_written_ones(tmp_path):
    folder = tmp_path
    (folder / "parts" / INFLIGHT).mkdir(parents=True)
    (folder / "parts" / INFLIGHT / "part_00002.mp3").write_bytes(b"x")
    (folder / "parts" / "part_00001.mp3").write_bytes(b"done")
    (folder / "parts" / MANIFEST).write_text("{}")
    (folder / ".parts-abc").mkdir()
    (folder / "speech_x.mp3").write_bytes(b"x")
    (folder / "doc.txt").write_text("source")

    JobQueue._remove_partial_output(folder)
    assert sorted(p.name for p in folder.rglob("*") if p.is_file()) == ["doc.txt", MANIFEST, "part_00001.mp3"]
    assert not (folder / ".parts-abc").exists()
    JobQueue._remove_partial_output(tmp_path / "empty")      # a folder with nothing to clean is fine


# --- estimates when part of the work was already done ---------------------------------------------------------

def test_eta_ignores_resumed_characters_when_measuring_speed(tmp_path, make_settings, monkeypatch):
    from datetime import timedelta

    clock = [jq_module._now()]
    monkeypatch.setattr(jq_module, "_now", lambda: clock[0])
    seen = []

    def convert(file_path, engine, voice, speed, output_dir, settings, on_progress):
        on_progress("extracting")
        on_progress("synthesizing", text_chars=1000, chunks_done=2, chunks_total=4, chars_done=500,
                    chars_resumed=500, chunks_resumed=2)
        seen.append(q.get_job("j"))
        clock[0] += timedelta(seconds=10)                  # 250 more characters took 10 s
        on_progress("synthesizing", text_chars=1000, chunks_done=3, chunks_total=4, chars_done=750,
                    chars_resumed=500, chunks_resumed=2)
        seen.append(q.get_job("j"))
        out = Path(output_dir) / "speech.mp3"
        out.write_bytes(b"a")
        return str(out)

    monkeypatch.setattr(jq_module, "convert_document", convert)
    q = JobQueue(tmp_path / "jobs", make_settings(), resume=False)
    folder = q.job_dir("j")
    folder.mkdir(parents=True)
    (folder / "doc.txt").write_text("x")
    q.save_job({"job_id": "j", "filename": "doc.txt", "source_file": "doc.txt", "engine": "gtts",
                "voice": None, "speed": 1.0, "status": "queued", "created_at": "2026-01-01T00:00:00"})
    q.run_job("j")

    start, mid = seen
    assert (start["chars_resumed"], start["resumed_parts"]) == (500, 2)
    # nothing measured yet: the default speed (250 chars/s) applied to the 500 characters still to do
    assert start["estimated_seconds"] == pytest.approx(500 / 250 + jq_module.FIXED_OVERHEAD_SECONDS)
    # 250 chars in 10 s = 25 chars/s; 250 left -> 10 s more (the resumed 500 don't inflate the speed)
    assert mid["estimated_seconds"] == pytest.approx(10 + 10 + jq_module.FIXED_OVERHEAD_SECONDS)
    final = q.get_job("j")
    assert final["status"] == "completed" and final["chars_resumed"] == 500


def test_learned_speed_only_counts_characters_synthesized_in_that_run(tmp_path, make_settings):
    q = JobQueue(tmp_path / "jobs", make_settings(), resume=False)
    q.save_job({"job_id": "resumed", "status": "completed", "engine": "gtts", "text_chars": 1000,
                "chars_resumed": 500, "synthesis_seconds": 10, "completed_at": "2026-01-02T00:00:00"})
    q.save_job({"job_id": "fully-resumed", "status": "completed", "engine": "gtts", "text_chars": 400,
                "chars_resumed": 400, "synthesis_seconds": 0.01, "completed_at": "2026-01-03T00:00:00"})
    assert q.chars_per_second("gtts") == 50          # (1000 - 500) / 10; the fully resumed job is ignored
