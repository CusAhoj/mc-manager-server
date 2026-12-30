"""Run the Discord bot and the client agent together on one computer.

    python -m run_service

Use this when a single machine both hosts the bot (the controller) and is a
device you want to control from Discord. It starts ``bot.main`` and
``client.main`` as child processes and keeps them running, restarting either
one with backoff if it stops. Stop everything with Ctrl+C.

The same command is what the autostart entry runs in "both" mode, so there is
one thing to launch by hand and one thing that starts at login.
"""

from __future__ import annotations

import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from shared.config import get_config_dir  # noqa: E402

# (name, arguments passed after the Python interpreter)
CHILDREN: list[tuple[str, list[str]]] = [
    ("bot", ["-m", "bot.main"]),
    ("agent", ["-m", "client.main"]),
]

BASE_RESTART_DELAY = 5
MAX_RESTART_DELAY = 120
# A child that stays up at least this long is considered healthy, so its
# backoff resets. This keeps a crash-looping misconfiguration from hammering
# Discord while still recovering quickly from the occasional blip.
STABLE_SECONDS = 60


class Supervisor:
    """Keeps a fixed set of child processes alive, with per-child backoff.

    The spawn callable and clock are injected so the supervision logic can be
    tested without launching real processes.
    """

    def __init__(
        self,
        children: Iterable[tuple[str, list[str]]],
        *,
        spawn: Callable[[list[str]], object],
        now: Callable[[], float] = time.monotonic,
        base_delay: float = BASE_RESTART_DELAY,
        max_delay: float = MAX_RESTART_DELAY,
        stable_seconds: float = STABLE_SECONDS,
        log: Callable[[str], None] = print,
    ):
        self._children = list(children)
        self._argv = dict(self._children)
        self._spawn = spawn
        self._now = now
        self._base = base_delay
        self._max = max_delay
        self._stable = stable_seconds
        self._log = log

        self._proc: dict[str, object | None] = {}
        self._started_at: dict[str, float] = {}
        self._fails: dict[str, int] = {}
        self._restart_at: dict[str, float] = {}
        self._stopping = False

    def start(self) -> None:
        for name, _ in self._children:
            self._launch(name)

    def _launch(self, name: str) -> None:
        self._log(f"[supervisor] starting {name}: python {' '.join(self._argv[name])}")
        self._proc[name] = self._spawn(self._argv[name])
        self._started_at[name] = self._now()
        self._restart_at.pop(name, None)

    def poll(self) -> None:
        """One supervision tick: reap exits, schedule and perform restarts."""
        if self._stopping:
            return
        now = self._now()
        for name, _ in self._children:
            proc = self._proc.get(name)

            if proc is not None:
                if proc.poll() is None:
                    continue  # still running
                # The child just exited: record it and schedule a restart.
                ran = now - self._started_at.get(name, now)
                if ran >= self._stable:
                    self._fails[name] = 0
                self._fails[name] = self._fails.get(name, 0) + 1
                delay = min(self._base * (2 ** (self._fails[name] - 1)), self._max)
                self._restart_at[name] = now + delay
                self._proc[name] = None
                self._log(
                    f"[supervisor] {name} exited (code {proc.returncode}) after "
                    f"{ran:.0f}s; restarting in {delay:.0f}s "
                    f"(failure #{self._fails[name]})"
                )
                continue

            # Awaiting restart.
            restart_at = self._restart_at.get(name)
            if restart_at is not None and now >= restart_at:
                self._launch(name)

    def stop(self, grace_seconds: float = 10.0) -> None:
        """Ask every running child to stop, then kill any that linger."""
        self._stopping = True
        for name, _ in self._children:
            proc = self._proc.get(name)
            if proc is not None and proc.poll() is None:
                self._log(f"[supervisor] stopping {name}")
                proc.terminate()

        deadline = self._now() + grace_seconds
        for name, _ in self._children:
            proc = self._proc.get(name)
            if proc is None:
                continue
            while proc.poll() is None and self._now() < deadline:
                time.sleep(0.2)
            if proc.poll() is None:
                self._log(f"[supervisor] force-killing {name}")
                proc.kill()


def _default_spawn(argv: list[str]) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, *argv], cwd=str(ROOT))  # noqa: S603


def _preflight() -> int | None:
    config_file = get_config_dir() / "config.yaml"
    if not config_file.exists():
        print(
            "No configuration found. Run the setup wizard first:\n"
            "    python -m installer.setup_wizard",
            file=sys.stderr,
        )
        return 1
    return None


def main() -> int:
    pre = _preflight()
    if pre is not None:
        return pre

    supervisor = Supervisor(CHILDREN, spawn=_default_spawn)
    supervisor.start()

    stopping = {"flag": False}

    def _handle(_signum, _frame) -> None:
        stopping["flag"] = True

    signal.signal(signal.SIGINT, _handle)
    try:
        signal.signal(signal.SIGTERM, _handle)
    except (ValueError, AttributeError):  # pragma: no cover - platform dependent
        pass

    print("Running the bot and the agent. Press Ctrl+C to stop both.")
    try:
        while not stopping["flag"]:
            supervisor.poll()
            time.sleep(1)
    finally:
        supervisor.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
