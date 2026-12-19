"""Retry a call with exponential backoff (for rate limits and flaky networks)"""

import logging
import random
import time

logger = logging.getLogger(__name__)

JITTER_FRACTION = 0.25  # up to +25% so repeated retries don't hit the server in lockstep


def backoff_delay(attempt, base_seconds, max_seconds, jitter=None):
    """Seconds to wait before retry number `attempt` (0 = first retry): base * 2**attempt, capped.

    jitter() returns a number in [0, 1); default random.random.
    """
    jitter = jitter or random.random
    delay = min(max_seconds, base_seconds * (2 ** attempt))
    return min(max_seconds, delay * (1 + JITTER_FRACTION * jitter()))


def call_with_backoff(func, *, retry_on, max_retries, base_seconds, max_seconds,
                      on_retry=None, sleep=None, jitter=None):
    """Call func(); if it raises one of `retry_on`, wait (exponentially longer each time) and retry.

    Gives up and re-raises after max_retries retries. Exceptions not in retry_on
    propagate immediately. on_retry(attempt, delay, error), if given, runs before each wait.
    sleep and jitter default to time.sleep and random.random (injectable for tests).
    """
    sleep = sleep or time.sleep
    attempt = 0
    while True:
        try:
            return func()
        except retry_on as error:
            if attempt >= max_retries:
                raise
            delay = backoff_delay(attempt, base_seconds, max_seconds, jitter)
            attempt += 1
            logger.warning("Attempt %d failed (%s); retrying in %.1f s (retry %d of %d)",
                           attempt, error, delay, attempt, max_retries)
            if on_retry:
                on_retry(attempt, delay, error)
            sleep(delay)
