"""Runtime tuning that shortens the worst case of the input path.

Everything here targets the tail, not the median. The median is already a
fraction of a millisecond and there is nothing left to win there; what a player
notices instead is the occasional note that lands a frame late, and that is a
scheduling problem: the input thread has to wake, take the GIL and be chosen by
Windows while a game holds the CPU. These settings make that wake-up cheaper.

Every call is best effort. On a platform that cannot do it, or if the call
fails, it does nothing and the program keeps working.
"""

from __future__ import annotations

import ctypes
import gc
import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

logger = logging.getLogger(__name__)

#: How long the interpreter may hold the GIL before a waiting thread gets it.
#: The 5 ms default is the worst case for every hop between the MIDI callback
#: and the key being sent, and there are several such hops.
SWITCH_INTERVAL_SECONDS = 0.0005

#: ``SetThreadPriority`` levels. A thread that spends its life blocked is
#: harmless at the top of the scale, and wakes ahead of a busy game when it is
#: not.
THREAD_PRIORITY_HIGHEST = 2
THREAD_PRIORITY_TIME_CRITICAL = 15

#: The timer period held while running, in milliseconds. Windows otherwise
#: coalesces timers towards a 15.6 ms tick, which is a long time for a process
#: waiting on an input event.
TIMER_PERIOD_MS = 1

_WINDOWS = sys.platform == "win32"


def _system_library(name: str) -> Any:
    """Open a system DLL.

    A seam, and the only one in this module: the tests replace it rather than
    letting a test run change the scheduling of the whole machine.
    """
    return ctypes.WinDLL(name, use_last_error=True)


def tune_python() -> None:
    """Lower the GIL switch interval and freeze startup garbage.

    ``gc.freeze`` moves everything allocated so far -- imports, configuration,
    the engine -- into the permanent generation, so a collection can never walk
    it while a note is being translated.
    """
    sys.setswitchinterval(SWITCH_INTERVAL_SECONDS)
    gc.collect()
    gc.freeze()


def boost_current_thread(priority: int = THREAD_PRIORITY_TIME_CRITICAL) -> bool:
    """Ask Windows to schedule the calling thread ahead of normal work.

    Returns whether Windows accepted the change. Nothing depends on the answer.
    """
    if not _WINDOWS:
        return False
    try:
        kernel32 = _system_library("kernel32")
        kernel32.GetCurrentThread.restype = ctypes.c_void_p
        kernel32.SetThreadPriority.argtypes = (ctypes.c_void_p, ctypes.c_int)
        kernel32.SetThreadPriority.restype = ctypes.c_int
        return bool(kernel32.SetThreadPriority(kernel32.GetCurrentThread(), priority))
    except (OSError, AttributeError):
        logger.debug("Could not raise this thread's priority", exc_info=True)
        return False


@contextmanager
def high_resolution_timer() -> Iterator[None]:
    """Hold the system timer at :data:`TIMER_PERIOD_MS` for the duration of the block."""
    if not _WINDOWS:
        yield
        return
    try:
        winmm = _system_library("winmm")
        raised = winmm.timeBeginPeriod(TIMER_PERIOD_MS) == 0
    except (OSError, AttributeError):
        logger.debug("Could not raise the system timer resolution", exc_info=True)
        yield
        return
    try:
        yield
    finally:
        if raised:
            winmm.timeEndPeriod(TIMER_PERIOD_MS)
