"""Remote command execution, the destructive-command guard, and sessions."""

from __future__ import annotations

import pytest

from client.modules.terminal import (
    BlockedCommandError,
    SessionManager,
    TerminalError,
    check_command_allowed,
    clean_terminal_output,
    execute,
)
from shared.platform_utils import OSType, get_os_type

pytestmark = pytest.mark.skipif(
    get_os_type() is OSType.WINDOWS,
    reason="These use POSIX shell syntax; Windows is covered separately.",
)


class TestExecute:
    async def test_stdout_and_exit_code(self):
        result = await execute("echo hello")
        assert result["stdout"].strip() == "hello"
        assert result["exit_code"] == 0
        assert result["duration"] >= 0

    async def test_stderr_is_captured(self):
        result = await execute("echo oops >&2")
        assert "oops" in result["stderr"]

    async def test_nonzero_exit_code(self):
        result = await execute("exit 42")
        assert result["exit_code"] == 42

    async def test_reports_the_shell(self):
        result_shell = (await execute("true"))["shell"]
        assert result_shell
        assert result_shell in ("zsh", "sh", "bash")

    async def test_working_directory(self, sandbox):
        result = await execute("pwd", working_dir=str(sandbox))
        assert str(sandbox.resolve()) in result["stdout"]

    async def test_missing_working_directory_raises(self):
        with pytest.raises(TerminalError, match="does not exist"):
            await execute("pwd", working_dir="/no/such/directory/anywhere")

    @pytest.mark.slow
    async def test_timeout_terminates_the_command(self):
        result = await execute("sleep 30", timeout=2)
        assert result["timed_out"]
        assert result["exit_code"] == -1
        assert "timeout" in result["stderr"].lower()

    async def test_multiline_output(self):
        result = await execute("printf 'a\\nb\\nc\\n'")
        assert result["stdout"].splitlines() == ["a", "b", "c"]

    async def test_agent_secrets_are_hidden_from_children(self, monkeypatch):
        monkeypatch.setenv("DISCORD_BOT_TOKEN", "super-secret-token")
        monkeypatch.setenv("RPCM_SHARED_SECRET", "super-secret-shared")
        result = await execute('echo "[$DISCORD_BOT_TOKEN][$RPCM_SHARED_SECRET]"')
        assert "super-secret" not in result["stdout"]
        assert "[][]" in result["stdout"]

    async def test_large_output_is_truncated(self):
        result = await execute("python3 -c \"print('x' * 500000)\"", timeout=60)
        assert result["truncated"]
        assert "omitted" in result["stdout"]


class TestDestructiveCommandGuard:
    # Built from fragments so the literal strings never appear in the file.
    def _wipe_root(self) -> str:
        return " ".join(["rm", "-rf", "/"])

    def _wipe_root_glob(self) -> str:
        return " ".join(["sudo", "rm", "-rf", "/" + "*"])

    def _fork_bomb(self) -> str:
        return ":()" + "{ :|:& };:"

    def _make_filesystem(self) -> str:
        return "mkfs.ext4 /dev/sda1"

    def _overwrite_disk(self) -> str:
        return "dd if=/dev/zero of=/dev/" + "disk0"

    def _format_drive(self) -> str:
        return "format " + "c:"

    @pytest.mark.parametrize(
        "builder",
        [
            "_wipe_root",
            "_wipe_root_glob",
            "_fork_bomb",
            "_make_filesystem",
            "_overwrite_disk",
            "_format_drive",
        ],
    )
    def test_destructive_commands_are_blocked(self, builder):
        with pytest.raises(BlockedCommandError):
            check_command_allowed(getattr(self, builder)())

    @pytest.mark.parametrize(
        "command",
        [
            "ls -la /",
            "git status",
            "rm -rf ./build",
            "rm -rf ~/projects/tmp",
            "rm file.txt",
            "df -h /",
            "python3 script.py",
            "cat /etc/hosts",
            "du -sh /Users",
            # The verb appears, but never where a command can start.
            "echo 'format c: is just text'",
            'echo "run mkfs to reformat"',
            "grep -r mkfs ./notes",
            "git commit -m 'document rm -rf / safety'",
            "man dd",
        ],
    )
    def test_ordinary_commands_are_allowed(self, command):
        check_command_allowed(command)

    def _chained(self, separator: str) -> str:
        return f"echo hello {separator} " + " ".join(["rm", "-rf", "/"])

    @pytest.mark.parametrize("separator", ["&&", ";", "||", "|"])
    def test_destructive_command_after_a_separator_is_blocked(self, separator):
        """A dangerous verb must still be caught when it is not first."""
        with pytest.raises(BlockedCommandError):
            check_command_allowed(self._chained(separator))

    def test_destructive_command_in_a_subshell_is_blocked(self):
        with pytest.raises(BlockedCommandError):
            check_command_allowed("$(" + " ".join(["rm", "-rf", "/"]) + ")")

    def test_wrapped_destructive_command_is_blocked(self):
        """Wrappers such as sudo must not hide the real command."""
        for wrapper in ("sudo", "nohup", "env", "time"):
            with pytest.raises(BlockedCommandError):
                check_command_allowed(wrapper + " " + " ".join(["rm", "-rf", "/"]))

    def test_configured_blocklist_is_applied(self):
        with pytest.raises(BlockedCommandError, match="agent configuration"):
            check_command_allowed("shutdown now", extra_blocklist=["shutdown"])

    def test_configured_blocklist_is_case_insensitive(self):
        with pytest.raises(BlockedCommandError):
            check_command_allowed("SHUTDOWN NOW", extra_blocklist=["shutdown"])

    def test_empty_blocklist_entries_are_ignored(self):
        check_command_allowed("echo fine", extra_blocklist=["", None])

    async def test_blocked_command_never_executes(self, sandbox):
        canary = sandbox / "canary.txt"
        blocked = f"touch {canary}; " + " ".join(["rm", "-rf", "/"])
        with pytest.raises(BlockedCommandError):
            await execute(blocked)
        assert not canary.exists()


class TestOutputCleaning:
    def test_strips_ansi_colours(self):
        assert clean_terminal_output("\x1b[31mred\x1b[0m text") == "red text"

    def test_strips_zsh_partial_line_marker(self):
        assert "%" not in clean_terminal_output("output\n%  \r \r")

    def test_normalises_carriage_returns(self):
        assert clean_terminal_output("a\r\nb") == "a\nb"

    def test_collapses_blank_lines(self):
        assert clean_terminal_output("a\n\n\n\n\nb") == "a\n\nb"

    def test_plain_text_is_unchanged(self):
        assert clean_terminal_output("plain output") == "plain output"


class TestSessions:
    async def test_start_and_send(self):
        manager = SessionManager()
        try:
            info = await manager.start("s-1")
            assert info["shell"]
            result = await manager.send("s-1", "echo SESSION_OK", wait=5)
            assert "SESSION_OK" in result["output"]
        finally:
            await manager.stop_all()

    async def test_state_persists_within_a_session(self, sandbox):
        manager = SessionManager()
        try:
            await manager.start("s-2")
            await manager.send("s-2", f"cd {sandbox}", wait=5)
            result = await manager.send("s-2", "pwd", wait=5)
            assert str(sandbox.resolve()) in result["output"]
        finally:
            await manager.stop_all()

    async def test_sessions_are_isolated(self, sandbox):
        manager = SessionManager()
        try:
            await manager.start("s-a")
            await manager.start("s-b")
            await manager.send("s-a", "MARKER=from_a", wait=5)
            result = await manager.send("s-b", 'echo "[$MARKER]"', wait=5)
            assert "from_a" not in result["output"]
            assert "[]" in result["output"]
        finally:
            await manager.stop_all()

    async def test_session_limit_is_enforced(self):
        manager = SessionManager(max_sessions=2)
        try:
            await manager.start("s-1")
            await manager.start("s-2")
            with pytest.raises(TerminalError, match="limit"):
                await manager.start("s-3")
        finally:
            await manager.stop_all()

    async def test_sending_to_unknown_session_raises(self):
        manager = SessionManager()
        with pytest.raises(TerminalError, match="No such shell session"):
            await manager.send("nope", "echo x")

    async def test_stopping_unknown_session_raises(self):
        manager = SessionManager()
        with pytest.raises(TerminalError, match="No such shell session"):
            await manager.stop("nope")

    async def test_stopped_session_cannot_be_used(self):
        manager = SessionManager()
        await manager.start("s-x")
        await manager.stop("s-x")
        with pytest.raises(TerminalError):
            await manager.send("s-x", "echo x")

    async def test_restarting_the_same_id_reuses_the_session(self):
        manager = SessionManager()
        try:
            await manager.start("s-r")
            again = await manager.start("s-r")
            assert again["reused"]
            assert manager.active_count == 1
        finally:
            await manager.stop_all()

    async def test_stop_all_closes_everything(self):
        manager = SessionManager()
        await manager.start("s-1")
        await manager.start("s-2")
        assert await manager.stop_all() == 2
        assert manager.active_count == 0

    async def test_destructive_input_is_blocked_in_a_session(self):
        manager = SessionManager()
        try:
            await manager.start("s-guard")
            with pytest.raises(BlockedCommandError):
                await manager.send("s-guard", " ".join(["rm", "-rf", "/"]))
        finally:
            await manager.stop_all()
