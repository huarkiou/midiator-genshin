"""Runtime tuning: it does its one job, and it never touches the real system.

Every test replaces the module's seam -- the DLL lookup -- and the interpreter
calls it makes, so a test run changes neither the scheduling of this process nor
the timer resolution of the machine. ``gc.freeze`` is permanent, so letting a
test call it would silently alter every test that ran after.
"""

from __future__ import annotations

import gc
import sys

import pytest

from midiator import realtime
from midiator.realtime import (
    SWITCH_INTERVAL_SECONDS,
    THREAD_PRIORITY_HIGHEST,
    TIMER_PERIOD_MS,
    boost_current_thread,
    high_resolution_timer,
    tune_python,
)


class Calls:
    """Records what it was called with, so a test can assert on it."""

    def __init__(self, result: object = None) -> None:
        self.arguments: list[tuple[object, ...]] = []
        self._result = result

    def __call__(self, *args: object) -> object:
        self.arguments.append(args)
        return self._result


class FakeFunction:
    """Stands in for a ctypes function, which accepts ``restype``/``argtypes``."""

    def __init__(self, result: object = None) -> None:
        self.calls = Calls(result)
        self.restype: object = None
        self.argtypes: object = None

    def __call__(self, *args: object) -> object:
        return self.calls(*args)


class FakeLibrary:
    """A stand-in DLL exposing the few functions a test needs."""

    def __init__(self, **functions: FakeFunction) -> None:
        for name, function in functions.items():
            setattr(self, name, function)


def return_library(**functions: FakeFunction):
    """A ``_system_library`` replacement that hands back ``functions``."""
    return lambda name: FakeLibrary(**functions)


class TestTunePython:
    def test_sets_the_switch_interval_and_then_freezes_the_collector(self, monkeypatch) -> None:
        calls = Calls()
        monkeypatch.setattr(sys, "setswitchinterval", calls)
        monkeypatch.setattr(gc, "collect", calls)
        monkeypatch.setattr(gc, "freeze", calls)

        tune_python()

        assert calls.arguments == [(SWITCH_INTERVAL_SECONDS,), (), ()]


class TestThreadPriority:
    def test_raises_the_calling_thread_and_reports_success(self, monkeypatch) -> None:
        get_thread = FakeFunction(0xFFFF)
        set_priority = FakeFunction(1)
        monkeypatch.setattr(
            realtime,
            "_system_library",
            return_library(GetCurrentThread=get_thread, SetThreadPriority=set_priority),
        )

        assert boost_current_thread(THREAD_PRIORITY_HIGHEST) is True
        assert set_priority.calls.arguments == [(0xFFFF, THREAD_PRIORITY_HIGHEST)]

    def test_reports_a_refusal_without_raising(self, monkeypatch) -> None:
        monkeypatch.setattr(
            realtime,
            "_system_library",
            return_library(GetCurrentThread=FakeFunction(1), SetThreadPriority=FakeFunction(0)),
        )

        assert boost_current_thread() is False

    def test_survives_a_library_that_will_not_open(self, monkeypatch) -> None:
        def explode(name: str) -> FakeLibrary:
            raise OSError(name)

        monkeypatch.setattr(realtime, "_system_library", explode)

        assert boost_current_thread() is False

    def test_does_nothing_off_windows(self, monkeypatch) -> None:
        def unreachable(name: str) -> FakeLibrary:
            pytest.fail(f"opened {name} on a platform that cannot have it")

        monkeypatch.setattr(realtime, "_WINDOWS", False)
        monkeypatch.setattr(realtime, "_system_library", unreachable)

        assert boost_current_thread() is False


class TestHighResolutionTimer:
    def test_holds_the_timer_for_the_block(self, monkeypatch) -> None:
        begin = FakeFunction(0)
        end = FakeFunction(0)
        monkeypatch.setattr(
            realtime,
            "_system_library",
            return_library(timeBeginPeriod=begin, timeEndPeriod=end),
        )

        entered = False
        with high_resolution_timer():
            entered = True

        assert entered
        assert begin.calls.arguments == [(TIMER_PERIOD_MS,)]
        assert end.calls.arguments == [(TIMER_PERIOD_MS,)]

    def test_releases_the_timer_when_the_block_raises(self, monkeypatch) -> None:
        end = FakeFunction(0)
        monkeypatch.setattr(
            realtime,
            "_system_library",
            return_library(timeBeginPeriod=FakeFunction(0), timeEndPeriod=end),
        )

        with pytest.raises(RuntimeError, match="boom"), high_resolution_timer():
            raise RuntimeError("boom")

        assert end.calls.arguments == [(TIMER_PERIOD_MS,)]

    def test_does_not_release_a_timer_it_could_not_raise(self, monkeypatch) -> None:
        end = FakeFunction(0)
        monkeypatch.setattr(
            realtime,
            "_system_library",
            return_library(timeBeginPeriod=FakeFunction(1), timeEndPeriod=end),
        )

        with high_resolution_timer():
            pass

        assert end.calls.arguments == []

    def test_survives_a_library_that_will_not_open(self, monkeypatch) -> None:
        def explode(name: str) -> FakeLibrary:
            raise OSError(name)

        monkeypatch.setattr(realtime, "_system_library", explode)

        with high_resolution_timer():
            pass

    def test_does_nothing_off_windows(self, monkeypatch) -> None:
        def unreachable(name: str) -> FakeLibrary:
            pytest.fail(f"opened {name} on a platform that cannot have it")

        monkeypatch.setattr(realtime, "_WINDOWS", False)
        monkeypatch.setattr(realtime, "_system_library", unreachable)

        with high_resolution_timer():
            pass
