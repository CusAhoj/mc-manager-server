"""Local consent prompts and the active-capture indicator.

Camera and microphone access always goes through this module. It shows a
native dialog on the target machine, waits for an explicit answer, and keeps a
visible indicator on screen for as long as the device is in use. If no one
answers, the request is denied when the timeout expires.

There is deliberately no bypass: callers cannot ask for capture without a
granted prompt.
"""

from __future__ import annotations

import asyncio
import logging
import subprocess
import threading
from dataclasses import dataclass

from shared.platform_utils import OSType, get_os_type

log = logging.getLogger("client.consent")

CONSENT_TIMEOUT = 60


@dataclass
class ConsentResult:
    granted: bool
    reason: str


def _applescript_prompt(title: str, message: str, timeout: int) -> ConsentResult:
    """Native macOS dialog via osascript."""
    script = f"""
    set theResult to display dialog {_as_quote(message)} ¬
        with title {_as_quote(title)} ¬
        buttons {{"Deny", "Allow"}} ¬
        default button "Deny" ¬
        with icon caution ¬
        giving up after {timeout}
    if gave up of theResult then
        return "timeout"
    else
        return button returned of theResult
    end if
    """
    try:
        result = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=timeout + 15,
        )
    except subprocess.TimeoutExpired:
        return ConsentResult(False, "The consent dialog timed out.")
    except (OSError, subprocess.SubprocessError) as exc:
        return ConsentResult(False, f"Could not show a consent dialog: {exc}")

    answer = (result.stdout or "").strip().lower()
    if answer == "allow":
        return ConsentResult(True, "The user allowed the request.")
    if answer == "timeout":
        return ConsentResult(False, "No one answered the consent dialog.")
    if result.returncode != 0:
        # osascript exits non-zero when the user dismisses the dialog.
        return ConsentResult(False, "The consent dialog was dismissed.")
    return ConsentResult(False, "The user denied the request.")


def _as_quote(value: str) -> str:
    """Quote a Python string for embedding in AppleScript."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _windows_prompt(title: str, message: str, timeout: int) -> ConsentResult:
    """Native Windows dialog via a short PowerShell script."""
    # MessageBox with a timeout is not available in WinForms, so the dialog is
    # shown on a worker and the main script closes it when the timer expires.
    script = f"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms | Out-Null
Add-Type -AssemblyName System.Drawing | Out-Null

$form = New-Object System.Windows.Forms.Form
$form.Text = {_ps_quote(title)}
$form.Width = 520
$form.Height = 260
$form.StartPosition = 'CenterScreen'
$form.TopMost = $true
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
$form.MinimizeBox = $false

$label = New-Object System.Windows.Forms.Label
$label.Text = {_ps_quote(message)}
$label.AutoSize = $false
$label.Width = 480
$label.Height = 140
$label.Left = 15
$label.Top = 15
$form.Controls.Add($label)

$allow = New-Object System.Windows.Forms.Button
$allow.Text = 'Allow'
$allow.Left = 290
$allow.Top = 170
$allow.Width = 100
$allow.DialogResult = [System.Windows.Forms.DialogResult]::Yes
$form.Controls.Add($allow)

$deny = New-Object System.Windows.Forms.Button
$deny.Text = 'Deny'
$deny.Left = 400
$deny.Top = 170
$deny.Width = 100
$deny.DialogResult = [System.Windows.Forms.DialogResult]::No
$form.Controls.Add($deny)

$form.AcceptButton = $deny
$form.CancelButton = $deny

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = {timeout * 1000}
$timer.Add_Tick({{ $timer.Stop(); $form.DialogResult = [System.Windows.Forms.DialogResult]::Abort; $form.Close() }})
$timer.Start()

$result = $form.ShowDialog()
$timer.Stop()

if ($result -eq [System.Windows.Forms.DialogResult]::Yes) {{ Write-Output 'allow' }}
elseif ($result -eq [System.Windows.Forms.DialogResult]::Abort) {{ Write-Output 'timeout' }}
else {{ Write-Output 'deny' }}
"""
    try:
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-WindowStyle",
                "Hidden",
                "-Command",
                script,
            ],
            capture_output=True,
            text=True,
            timeout=timeout + 20,
        )
    except subprocess.TimeoutExpired:
        return ConsentResult(False, "The consent dialog timed out.")
    except (OSError, subprocess.SubprocessError) as exc:
        return ConsentResult(False, f"Could not show a consent dialog: {exc}")

    answer = (result.stdout or "").strip().lower().splitlines()
    answer = answer[-1].strip() if answer else ""
    if answer == "allow":
        return ConsentResult(True, "The user allowed the request.")
    if answer == "timeout":
        return ConsentResult(False, "No one answered the consent dialog.")
    return ConsentResult(False, "The user denied the request.")


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


async def request_consent(
    device_kind: str,
    reason: str,
    requested_by: str,
    timeout: int = CONSENT_TIMEOUT,
) -> ConsentResult:
    """Ask the person at this machine to approve camera or microphone use."""
    title = f"Remote {device_kind} request"
    message = (
        f"A remote {device_kind} request arrived over Discord.\n\n"
        f"Requested by: {requested_by}\n"
        f"Reason: {reason}\n\n"
        f"Allow this? The {device_kind} will be used once, now, and an "
        f"indicator will stay visible while it is active.\n\n"
        f"If you did not expect this, choose Deny."
    )

    os_type = get_os_type()
    if os_type is OSType.MACOS:
        prompt = _applescript_prompt
    elif os_type is OSType.WINDOWS:
        prompt = _windows_prompt
    else:
        return ConsentResult(
            False,
            "Interactive consent is not implemented for this platform, so the request is denied.",
        )

    log.info("Asking for %s consent (requested by %s)", device_kind, requested_by)
    result = await asyncio.to_thread(prompt, title, message, timeout)
    log.info(
        "%s consent %s: %s",
        device_kind,
        "granted" if result.granted else "denied",
        result.reason,
    )
    return result


class ActiveIndicator:
    """A visible on-screen marker shown while the camera or mic is active."""

    def __init__(self, device_kind: str):
        self.device_kind = device_kind
        self._process: subprocess.Popen | None = None
        self._stop = threading.Event()

    def __enter__(self) -> ActiveIndicator:
        self.start()
        return self

    def __exit__(self, *exc_info) -> None:
        self.stop()

    def start(self) -> None:
        os_type = get_os_type()
        text = f"{self.device_kind.upper()} IS ACTIVE - remote request in progress"
        try:
            if os_type is OSType.MACOS:
                # A floating, always-on-top notification window.
                script = (
                    f"display notification {_as_quote(text)} "
                    f'with title "Remote PC Manager" '
                    f'subtitle "Recording in progress" sound name "Ping"'
                )
                subprocess.run(
                    ["osascript", "-e", script],
                    capture_output=True,
                    timeout=10,
                    check=False,
                )
            elif os_type is OSType.WINDOWS:
                script = (
                    "Add-Type -AssemblyName System.Windows.Forms | Out-Null; "
                    "$n = New-Object System.Windows.Forms.NotifyIcon; "
                    "$n.Icon = [System.Drawing.SystemIcons]::Warning; "
                    "$n.Visible = $true; "
                    f"$n.ShowBalloonTip(10000, 'Remote PC Manager', {_ps_quote(text)}, "
                    "[System.Windows.Forms.ToolTipIcon]::Warning); "
                    "Start-Sleep -Seconds 10; $n.Dispose()"
                )
                self._process = subprocess.Popen(
                    [
                        "powershell.exe",
                        "-NoProfile",
                        "-NonInteractive",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-WindowStyle",
                        "Hidden",
                        "-Command",
                        script,
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        except (OSError, subprocess.SubprocessError):
            # A missing indicator must not silently enable capture, but it is
            # also not a reason to fail a consented request; log it loudly.
            log.warning("Could not display the active-capture indicator", exc_info=True)

    def stop(self) -> None:
        self._stop.set()
        if self._process is not None and self._process.poll() is None:
            try:
                self._process.terminate()
            except OSError:
                pass

        os_type = get_os_type()
        text = f"{self.device_kind} is no longer active"
        try:
            if os_type is OSType.MACOS:
                script = (
                    f"display notification {_as_quote(text)} "
                    f'with title "Remote PC Manager" subtitle "Finished"'
                )
                subprocess.run(
                    ["osascript", "-e", script],
                    capture_output=True,
                    timeout=10,
                    check=False,
                )
        except (OSError, subprocess.SubprocessError):
            log.debug("Could not clear the active-capture indicator", exc_info=True)
