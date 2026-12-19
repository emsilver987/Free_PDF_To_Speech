import pytest

from backend.converters.backoff import backoff_delay, call_with_backoff


def test_delay_doubles_and_is_capped():
    no_jitter = lambda: 0.0
    assert [backoff_delay(n, 2, 60, no_jitter) for n in range(7)] == [2, 4, 8, 16, 32, 60, 60]


def test_jitter_adds_at_most_a_quarter_but_never_exceeds_the_cap():
    assert backoff_delay(0, 2, 60, lambda: 1.0) == pytest.approx(2.5)
    assert backoff_delay(5, 2, 60, lambda: 1.0) == 60


def run(func, retries=3, **kwargs):
    sleeps = []
    result = call_with_backoff(func, retry_on=(ConnectionError,), max_retries=retries, base_seconds=1,
                               max_seconds=10, sleep=sleeps.append, jitter=lambda: 0.0, **kwargs)
    return result, sleeps


def test_success_needs_no_retry():
    assert run(lambda: "ok") == ("ok", [])


def test_retries_with_exponential_waits_then_succeeds():
    attempts = []

    def flaky():
        attempts.append(1)
        if len(attempts) < 4:
            raise ConnectionError("429")
        return "done"

    retries = []
    result, sleeps = run(flaky, on_retry=lambda attempt, delay, error: retries.append((attempt, delay)))
    assert result == "done"
    assert sleeps == [1, 2, 4]
    assert retries == [(1, 1), (2, 2), (3, 4)]


def test_gives_up_after_max_retries_and_reraises():
    calls = []

    def always_fails():
        calls.append(1)
        raise ConnectionError("down")

    sleeps = []
    with pytest.raises(ConnectionError):
        call_with_backoff(always_fails, retry_on=(ConnectionError,), max_retries=2, base_seconds=1,
                          max_seconds=10, sleep=sleeps.append, jitter=lambda: 0.0)
    assert len(calls) == 3          # first try + 2 retries
    assert sleeps == [1, 2]


def test_other_errors_are_not_retried():
    calls = []

    def wrong():
        calls.append(1)
        raise ValueError("bad language")

    with pytest.raises(ValueError):
        run(wrong)
    assert len(calls) == 1


def test_no_retry_exceptions_means_no_retries():
    with pytest.raises(ConnectionError):
        call_with_backoff(lambda: (_ for _ in ()).throw(ConnectionError()), retry_on=(), max_retries=3,
                          base_seconds=1, max_seconds=1, sleep=lambda s: None)
