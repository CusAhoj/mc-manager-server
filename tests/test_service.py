"""Tests for the combined bot+agent supervisor in run_service."""

from __future__ import annotations

from run_service import Supervisor


class FakeProc:
    """A stand-in for subprocess.Popen the supervision logic can drive."""

    def __init__(self):
        self._code: int | None = None
        self.terminated = False
        self.killed = False

    def finish(self, code: int = 0) -> None:
        self._code = code

    def poll(self):
        return self._code

    @property
    def returncode(self):
        return self._code

    def terminate(self):
        self.terminated = True
        self._code = -15  # the OS would reap it; model that it has stopped

    def kill(self):
        self.killed = True
        self._code = -9


def _make(**kwargs):
    spawned: list[tuple[list[str], FakeProc]] = []

    def spawn(argv):
        proc = FakeProc()
        spawned.append((argv, proc))
        return proc

    clock = {"t": 0.0}
    sup = Supervisor(
        [("bot", ["-m", "bot.main"]), ("agent", ["-m", "client.main"])],
        spawn=spawn,
        now=lambda: clock["t"],
        base_delay=5,
        max_delay=120,
        stable_seconds=60,
        log=lambda _m: None,
        **kwargs,
    )
    return sup, spawned, clock


def test_start_launches_every_child():
    sup, spawned, _ = _make()
    sup.start()
    assert len(spawned) == 2
    assert [argv for argv, _ in spawned] == [["-m", "bot.main"], ["-m", "client.main"]]


def test_running_children_are_left_alone():
    sup, spawned, clock = _make()
    sup.start()
    clock["t"] = 10
    sup.poll()
    assert len(spawned) == 2  # nothing restarted


def test_exit_triggers_restart_after_backoff_delay():
    sup, spawned, clock = _make()
    sup.start()
    spawned[0][1].finish(1)  # the bot dies

    sup.poll()  # t=0: schedule restart at t=5
    assert len(spawned) == 2
    clock["t"] = 4
    sup.poll()  # too early
    assert len(spawned) == 2
    clock["t"] = 5
    sup.poll()  # due: relaunch the bot
    assert len(spawned) == 3
    assert spawned[2][0] == ["-m", "bot.main"]


def test_backoff_grows_on_repeated_quick_failures():
    sup, spawned, clock = _make()
    sup.start()

    # First crash -> 5s delay.
    spawned[0][1].finish(1)
    sup.poll()
    clock["t"] = 5
    sup.poll()
    assert len(spawned) == 3

    # Second quick crash -> 10s delay (5 * 2**1).
    spawned[2][1].finish(1)
    clock["t"] = 6
    sup.poll()
    clock["t"] = 15
    sup.poll()  # not yet (restart at 6+10=16)
    assert len(spawned) == 3
    clock["t"] = 16
    sup.poll()
    assert len(spawned) == 4


def test_backoff_resets_after_a_stable_run():
    sup, spawned, clock = _make()
    sup.start()

    # Crash fast twice so the failure count climbs.
    spawned[0][1].finish(1)
    sup.poll()
    clock["t"] = 5
    sup.poll()
    spawned[2][1].finish(1)
    clock["t"] = 6
    sup.poll()
    clock["t"] = 16
    sup.poll()  # 4th spawn, started_at=16

    # Now it stays up well past the stable threshold, then exits.
    clock["t"] = 16 + 61
    spawned[3][1].finish(0)
    sup.poll()  # ran 61s >= 60 -> backoff resets to base (5s)
    clock["t"] = 16 + 61 + 5
    sup.poll()
    assert len(spawned) == 5


def test_stop_terminates_running_children():
    sup, spawned, _ = _make()
    sup.start()
    sup.stop(grace_seconds=0)
    assert spawned[0][1].terminated
    assert spawned[1][1].terminated


def test_poll_is_a_noop_after_stop():
    sup, spawned, clock = _make()
    sup.start()
    sup.stop(grace_seconds=0)
    spawned[0][1]._code = 1  # pretend it exited
    clock["t"] = 100
    sup.poll()
    assert len(spawned) == 2  # nothing relaunched once stopping
