"""Remote command execution and interactive shell sessions.

Commands run as the user account that owns the agent process, with that
account's privileges - the agent never elevates. A small blocklist refuses
commands that would destroy the machine outright; it is a guardrail against
mistakes, not a security boundary, because anyone who can reach this agent
already holds the shared secret.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shlex
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from shared.platform_utils import (
    OSType,
    get_default_shell,
    get_interactive_shell,
    get_os_type,
)

log = logging.getLogger("client.terminal")

DEFAULT_TIMEOUT = 60
MAX_OUTPUT_CHARS = 200_000

# A destructive verb only counts where a command can actually start: at the
# beginning of the input, or just after a separator or subshell opener.
# Without this anchor, `echo "format c: is just text"` would be refused.
# Wrappers that take a command as their argument are stepped over, so
# `sudo rm -rf /` is still caught.
_COMMAND_POSITION = (
    r"(?:^|[;&|(`\n]|\$\()\s*"
    r"(?:(?:sudo|doas|nohup|time|env|command|exec|builtin)\s+)*"
)

# Bodies of the commands that would irrecoverably destroy the machine.
# Matched against a whitespace-normalised, lowercased form of the input.
_DESTRUCTIVE_BODIES = [
    # Recursive deletion of a filesystem root. The lookahead keeps this from
    # matching a real path such as /home/user, while still firing when the
    # command is followed by a separator or a closing subshell paren.
    r"rm\s+(?:-[a-z]*\s+)*-[a-z]*[rf][a-z]*\s+(?:-[a-z]+\s+)*/\s*(?=$|[;&|)`\n])",
    r"rm\s+(?:-[a-z]*\s+)*-[a-z]*[rf][a-z]*\s+(?:-[a-z]+\s+)*/\*",
    r"rm\s+-rf\s+--no-preserve-root",
    # Reformatting or overwriting a block device.
    r"mkfs(?:\.\w+)?\b",
    r"dd\b[^|;&]*\bof=/dev/(?:disk|sd|nvme|rdisk)",
    r"format\s+[a-z]:",
    r"diskpart\b.*\bclean\b",
    r"cipher\s+/w",
    # Fork bomb.
    r":\(\)\s*\{\s*:\|\s*:&\s*\}\s*;\s*:",
    # Windows mass deletion.
    r"del\b.*\s/[sf]\b.*\s[a-z]:\\\*",
    r"remove-item\s+.*[a-z]:\\\s*-recurse",
    # Immediate forced shutdown.
    r"shutdown\s+.*\b/f\b.*\b/t\s+0",
]

_DESTRUCTIVE_PATTERNS = [re.compile(_COMMAND_POSITION + body) for body in _DESTRUCTIVE_BODIES]


class TerminalError(RuntimeError):
    pass


class BlockedCommandError(TerminalError):
    pass


def _normalise(command: str) -> str:
    return re.sub(r"\s+", " ", command.strip().lower())


def check_command_allowed(command: str, extra_blocklist: list[str] | None = None) -> None:
    """Raise BlockedCommandError for commands that would destroy the machine."""
    normalised = _normalise(command)

    for pattern in _DESTRUCTIVE_PATTERNS:
        if pattern.search(normalised):
            raise BlockedCommandError(
                "This command is blocked because it would irreversibly destroy "
                "the system or its storage. If you really need it, run it "
                "physically at the machine."
            )

    for blocked in extra_blocklist or []:
        if blocked and _normalise(blocked) in normalised:
            raise BlockedCommandError(
                f"This command matches a blocked pattern in the agent configuration: {blocked!r}"
            )


def _resolve_working_dir(working_dir: str | None) -> str | None:
    if not working_dir:
        return None
    path = Path(working_dir).expanduser()
    if not path.is_dir():
        raise TerminalError(f"Working directory does not exist: {working_dir}")
    return str(path)


# Interactive shells emit colour codes, cursor moves and bracketed-paste
# toggles that render as noise in a Discord embed.
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][B0]")
# zsh marks a line that lacked a trailing newline with a reverse-video '%'
# followed by padding and carriage returns.
_ZSH_PARTIAL_RE = re.compile(r"%\s*\r\s*\r")


def clean_terminal_output(text: str) -> str:
    """Strip escape sequences and shell artefacts from interactive output."""
    text = _ANSI_RE.sub("", text)
    text = _ZSH_PARTIAL_RE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Collapse the blank lines those substitutions leave behind.
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip("\n")


def _truncate(text: str) -> tuple[str, bool]:
    if len(text) <= MAX_OUTPUT_CHARS:
        return text, False
    half = MAX_OUTPUT_CHARS // 2
    return (
        text[:half]
        + f"\n\n... [{len(text) - MAX_OUTPUT_CHARS:,} characters omitted] ...\n\n"
        + text[-half:],
        True,
    )


async def execute(
    command: str,
    timeout: int = DEFAULT_TIMEOUT,
    working_dir: str | None = None,
    extra_blocklist: list[str] | None = None,
) -> dict:
    """Run a one-shot shell command and return its full result."""
    check_command_allowed(command, extra_blocklist)
    cwd = _resolve_working_dir(working_dir)

    shell_prefix = get_default_shell()
    shell_name = Path(shell_prefix[0]).name
    argv = [*shell_prefix, command]

    started = time.monotonic()
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
            env=_child_env(),
        )
    except (OSError, ValueError) as exc:
        raise TerminalError(f"Could not start the shell: {exc}") from exc

    timed_out = False
    try:
        stdout_data, stderr_data = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except TimeoutError:
        timed_out = True
        _kill_process_tree(process.pid)
        try:
            stdout_data, stderr_data = await asyncio.wait_for(process.communicate(), timeout=5)
        except (TimeoutError, ProcessLookupError):
            stdout_data, stderr_data = b"", b""

    duration = time.monotonic() - started
    stdout = stdout_data.decode("utf-8", errors="replace")
    stderr = stderr_data.decode("utf-8", errors="replace")

    if timed_out:
        stderr += f"\n[agent] Command exceeded its {timeout}s timeout and was terminated."

    stdout, stdout_truncated = _truncate(stdout)
    stderr, stderr_truncated = _truncate(stderr)

    return {
        "stdout": stdout,
        "stderr": stderr,
        "exit_code": -1 if timed_out else (process.returncode or 0),
        "duration": duration,
        "shell": shell_name,
        "working_dir": cwd or os.getcwd(),
        "timed_out": timed_out,
        "truncated": stdout_truncated or stderr_truncated,
    }


def _child_env() -> dict[str, str]:
    """Environment for spawned shells, with the agent's own secrets removed."""
    env = dict(os.environ)
    for key in ("DISCORD_BOT_TOKEN", "RPCM_SHARED_SECRET"):
        env.pop(key, None)
    return env


def _kill_process_tree(pid: int) -> None:
    """Terminate a process and its children."""
    try:
        import psutil

        parent = psutil.Process(pid)
        children = parent.children(recursive=True)
        for child in children:
            try:
                child.terminate()
            except psutil.Error:
                continue
        parent.terminate()
        _, alive = psutil.wait_procs([parent, *children], timeout=3)
        for process in alive:
            try:
                process.kill()
            except psutil.Error:
                continue
    except Exception:  # noqa: BLE001 - cleanup must never raise
        log.debug("Could not kill process tree for pid %s", pid, exc_info=True)


@dataclass
class InteractiveSession:
    """A long-lived shell with buffered output.

    Sessions are isolated per id and expire on idle, so two devices or two
    users can never share one shell.
    """

    session_id: str
    process: asyncio.subprocess.Process
    shell_name: str
    idle_timeout: int
    created_at: float = field(default_factory=time.time)
    last_used: float = field(default_factory=time.time)
    _buffer: list[str] = field(default_factory=list)
    _reader_task: asyncio.Task | None = None
    _closed: bool = False

    @property
    def is_expired(self) -> bool:
        return (time.time() - self.last_used) > self.idle_timeout

    @property
    def is_running(self) -> bool:
        return not self._closed and self.process.returncode is None

    def touch(self) -> None:
        self.last_used = time.time()

    def drain(self) -> str:
        output = "".join(self._buffer)
        self._buffer.clear()
        text, _ = _truncate(clean_terminal_output(output))
        return text


class SessionManager:
    """Owns every interactive shell session on this device."""

    def __init__(self, max_sessions: int = 3, default_idle_timeout: int = 300):
        self._sessions: dict[str, InteractiveSession] = {}
        self._max_sessions = max_sessions
        self._default_idle_timeout = default_idle_timeout
        self._lock = asyncio.Lock()

    async def start(self, session_id: str, idle_timeout: int | None = None) -> dict:
        async with self._lock:
            await self._reap_expired()

            existing = self._sessions.get(session_id)
            if existing is not None and existing.is_running:
                existing.touch()
                return {
                    "shell": existing.shell_name,
                    "cwd": os.path.expanduser("~"),
                    "reused": True,
                    "session_id": session_id,
                }

            if len(self._sessions) >= self._max_sessions:
                raise TerminalError(
                    f"This device already has {len(self._sessions)} open "
                    f"sessions (limit {self._max_sessions}). Close one with "
                    f"/terminal_stop."
                )

            argv = get_interactive_shell()
            shell_name = Path(argv[0]).name
            try:
                process = await asyncio.create_subprocess_exec(
                    *argv,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    cwd=os.path.expanduser("~"),
                    env=_child_env(),
                )
            except (OSError, ValueError) as exc:
                raise TerminalError(f"Could not start an interactive shell: {exc}") from exc

            session = InteractiveSession(
                session_id=session_id,
                process=process,
                shell_name=shell_name,
                idle_timeout=idle_timeout or self._default_idle_timeout,
            )
            session._reader_task = asyncio.create_task(self._pump(session))
            self._sessions[session_id] = session

            # Give the shell a moment to print its banner or first prompt.
            await asyncio.sleep(0.6)
            session.drain()

            return {
                "shell": shell_name,
                "cwd": os.path.expanduser("~"),
                "reused": False,
                "session_id": session_id,
            }

    async def send(self, session_id: str, text: str, wait: float = 10.0) -> dict:
        session = self._sessions.get(session_id)
        if session is None:
            raise TerminalError(
                "No such shell session on this device. Open one with /terminal_start."
            )
        if not session.is_running:
            self._sessions.pop(session_id, None)
            raise TerminalError("The shell session has already exited.")

        check_command_allowed(text)
        session.touch()
        session.drain()

        if session.process.stdin is None:
            raise TerminalError("The session's stdin is not writable.")

        try:
            session.process.stdin.write((text.rstrip("\n") + "\n").encode())
            await session.process.stdin.drain()
        except (BrokenPipeError, ConnectionResetError) as exc:
            await self.stop(session_id)
            raise TerminalError("The shell session closed its input.") from exc

        # Poll for output so a fast command returns promptly rather than
        # always blocking for the whole wait window.
        deadline = time.monotonic() + wait
        settled_at: float | None = None
        while time.monotonic() < deadline:
            await asyncio.sleep(0.2)
            if not session.is_running:
                break
            if session._buffer:
                if settled_at is None:
                    settled_at = time.monotonic()
                elif time.monotonic() - settled_at > 0.6:
                    # Output has stopped arriving; assume the command finished.
                    break
            else:
                settled_at = None

        closed = not session.is_running
        if closed:
            self._sessions.pop(session_id, None)

        return {
            "output": session.drain(),
            "session_closed": closed,
            "session_id": session_id,
            "shell": session.shell_name,
        }

    async def stop(self, session_id: str) -> dict:
        session = self._sessions.pop(session_id, None)
        if session is None:
            raise TerminalError("No such shell session on this device.")
        await self._terminate(session)
        return {"session_id": session_id, "stopped": True}

    async def stop_all(self) -> int:
        sessions = list(self._sessions.values())
        self._sessions.clear()
        for session in sessions:
            await self._terminate(session)
        return len(sessions)

    async def _terminate(self, session: InteractiveSession) -> None:
        session._closed = True
        if session._reader_task is not None:
            session._reader_task.cancel()
        if session.process.returncode is None:
            _kill_process_tree(session.process.pid)
            try:
                await asyncio.wait_for(session.process.wait(), timeout=5)
            except TimeoutError:
                try:
                    session.process.kill()
                except ProcessLookupError:
                    pass

    async def _pump(self, session: InteractiveSession) -> None:
        """Continuously read the shell's output into the session buffer."""
        stdout = session.process.stdout
        if stdout is None:
            return
        try:
            while True:
                chunk = await stdout.read(4096)
                if not chunk:
                    break
                session._buffer.append(chunk.decode("utf-8", errors="replace"))
                # Bound memory if a command floods output.
                if sum(len(part) for part in session._buffer) > MAX_OUTPUT_CHARS * 2:
                    joined = "".join(session._buffer)[-MAX_OUTPUT_CHARS:]
                    session._buffer = [joined]
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a dead pump must not kill the agent
            log.debug("Session %s output pump failed", session.session_id, exc_info=True)
        finally:
            session._closed = True

    async def _reap_expired(self) -> None:
        expired = [
            sid
            for sid, session in self._sessions.items()
            if session.is_expired or not session.is_running
        ]
        for sid in expired:
            session = self._sessions.pop(sid, None)
            if session is not None:
                log.info("Reaping expired shell session %s", sid)
                await self._terminate(session)

    async def housekeeping(self) -> None:
        async with self._lock:
            await self._reap_expired()

    @property
    def active_count(self) -> int:
        return len(self._sessions)


def open_target(target: str) -> dict:
    """Open an application, file or URL with the OS handler."""
    os_type = get_os_type()
    expanded = os.path.expanduser(target)

    if os_type is OSType.MACOS:
        path = Path(expanded)
        if path.exists():
            argv = ["open", str(path)]
            method = "open <path>"
        elif target.startswith(("http://", "https://")):
            argv = ["open", target]
            method = "open <url>"
        else:
            argv = ["open", "-a", target]
            method = "open -a <application>"
    elif os_type is OSType.WINDOWS:
        path = Path(expanded)
        if path.exists():
            os.startfile(str(path))  # type: ignore[attr-defined]  # noqa: S606
            return {"method": "os.startfile", "target": str(path), "launched": True}
        argv = ["cmd", "/c", "start", "", target]
        method = "start <target>"
    else:
        argv = ["xdg-open", expanded]
        method = "xdg-open"

    try:
        subprocess.Popen(  # noqa: S603 - argv is a list, not a shell string
            argv,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            start_new_session=True,
            env=_child_env(),
        )
    except (OSError, ValueError) as exc:
        raise TerminalError(f"Could not open {target!r}: {exc}") from exc

    note = None
    if os_type is OSType.MACOS and method == "open -a <application>":
        note = (
            "macOS matched this by application name. If nothing appeared, "
            "check the exact name in /Applications."
        )

    return {"method": method, "target": target, "launched": True, "note": note}


def close_app(name: str, force: bool = False) -> dict:
    """Close an application by process or bundle name."""
    import psutil

    lowered = name.lower().strip()
    if not lowered:
        raise TerminalError("An application name is required.")

    # Never let the agent terminate itself.
    own_pid = os.getpid()
    try:
        own_tree = {own_pid, *(p.pid for p in psutil.Process(own_pid).parents())}
    except psutil.Error:
        own_tree = {own_pid}

    matched = []
    for proc in psutil.process_iter(["pid", "name", "exe"]):
        try:
            info = proc.info
            proc_name = (info.get("name") or "").lower()
            exe = (info.get("exe") or "").lower()
            if info["pid"] in own_tree:
                continue
            if lowered in proc_name or (exe and lowered in Path(exe).name.lower()):
                matched.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue

    if not matched:
        raise TerminalError(f"No running process matches {name!r}.")

    terminated = []
    for proc in matched:
        try:
            entry = {"pid": proc.pid, "name": proc.name()}
            if force:
                proc.kill()
            else:
                proc.terminate()
            terminated.append(entry)
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied:
            terminated.append(
                {"pid": proc.pid, "name": "(access denied)", "error": "access denied"}
            )

    gone, alive = psutil.wait_procs(matched, timeout=5)
    if alive and not force:
        for proc in alive:
            try:
                proc.kill()
            except psutil.Error:
                continue

    return {
        "terminated": terminated,
        "method": "kill" if force else "terminate",
        "matched_count": len(matched),
    }


def quote(value: str) -> str:
    """Shell-quote a value for the current platform."""
    if get_os_type() is OSType.WINDOWS:
        return "'" + value.replace("'", "''") + "'"
    return shlex.quote(value)
