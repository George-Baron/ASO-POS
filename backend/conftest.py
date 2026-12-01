"""Tests run on a fixed day. Many of them need "today" to fall inside the sample fiscal period (November 2026), and some read
today's date when their module is imported, so the clock is frozen once, before anything is collected, and the real calendar
cannot decide whether a test passes. Time still moves forward from this starting point (``tick=True``)."""

import time

from freezegun import freeze_time
from rest_framework.throttling import SimpleRateThrottle

_clock = freeze_time("2026-11-20 10:00:00", tick=True)
_clock.start()
# freezegun swaps the throttle's class-level timer for a plain function, which Python then binds as a method.
SimpleRateThrottle.timer = staticmethod(time.time)


def pytest_unconfigure(config):
    _clock.stop()
