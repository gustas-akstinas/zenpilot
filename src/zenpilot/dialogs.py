"""Native dialogs: questions only the person at the computer can answer, whatever the MCP client.

MCP elicitation would be the protocol-native way, but Claude Desktop doesn't support it.
On macOS text is passed as osascript arguments, never spliced into the script. On Linux it uses
zenity or kdialog, and notify-send for notifications. On Windows a fixed PowerShell script shows a
Windows Forms dialog, reading the text from an environment variable. With none of them (or no
display) every question is unanswered; available() tells callers so, rather than "nobody was there".
"""

import base64
import json
import os
import shutil
import subprocess
import sys

# Claude's MCP clients time out a tool call after 60s by default; answer or give up before.
TIMEOUT = 45

MAC = sys.platform == "darwin"
WINDOWS = sys.platform == "win32"

# Windows: the text comes in as JSON in $env:ZENPILOT_DIALOG and the answer goes out as the index
# of the button or item, so no text is ever part of the script and no console encoding can mangle it.
_WIN_FORM = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
[Windows.Forms.Application]::EnableVisualStyles()
$d = $env:ZENPILOT_DIALOG | ConvertFrom-Json
$script:answer = -1; $script:timedOut = $false
$f = New-Object Windows.Forms.Form
$f.Text = 'zenpilot'; $f.TopMost = $true; $f.StartPosition = 'CenterScreen'; $f.ShowInTaskbar = $true
$f.FormBorderStyle = 'FixedDialog'; $f.MaximizeBox = $false; $f.MinimizeBox = $false
$f.AutoSize = $true; $f.AutoSizeMode = 'GrowAndShrink'; $f.Padding = New-Object Windows.Forms.Padding 14
$f.Font = [Drawing.SystemFonts]::MessageBoxFont
$rows = New-Object Windows.Forms.FlowLayoutPanel
$rows.FlowDirection = 'TopDown'; $rows.AutoSize = $true; $rows.WrapContents = $false
$label = New-Object Windows.Forms.Label
$label.Text = $d.message; $label.AutoSize = $true; $label.UseMnemonic = $false
$label.MaximumSize = New-Object Drawing.Size 480, 0; $label.Margin = New-Object Windows.Forms.Padding 0, 0, 0, 12
$rows.Controls.Add($label)
$bar = New-Object Windows.Forms.FlowLayoutPanel
$bar.FlowDirection = 'RightToLeft'; $bar.AutoSize = $true; $bar.Anchor = 'Right'; $bar.WrapContents = $false
function Add-Button($text, $value) {
  $b = New-Object Windows.Forms.Button
  $b.Text = $text; $b.AutoSize = $true; $b.UseMnemonic = $false; $b.Tag = $value
  $b.MinimumSize = New-Object Drawing.Size 88, 28; $b.Padding = New-Object Windows.Forms.Padding 6, 0, 6, 0
  $b.Add_Click({ $script:answer = $this.Tag; $f.Close() })
  $bar.Controls.Add($b)
  return $b
}
if ($d.items) {
  $list = New-Object Windows.Forms.ListBox
  $list.Width = 480; $list.IntegralHeight = $true
  $list.Height = [Math]::Min($d.items.Count, 12) * $list.ItemHeight + 6
  foreach ($i in $d.items) { [void]$list.Items.Add($i) }
  $list.SelectedIndex = 0; $list.Margin = New-Object Windows.Forms.Padding 0, 0, 0, 12
  $list.Add_DoubleClick({ $script:answer = -2; $f.Close() })
  $rows.Controls.Add($list)
  $cancel = Add-Button 'Cancel' -1
  $ok = Add-Button 'OK' -2
  $f.AcceptButton = $ok; $f.CancelButton = $cancel
  $f.Add_Shown({ $list.Focus() })
} else {
  # Added right to left, so the default ends up leftmost and the cancel answer rightmost.
  for ($i = $d.buttons.Count - 1; $i -ge 0; $i--) {
    $b = Add-Button $d.buttons[$i] $i
    $b.TabIndex = $i
    if ($i -eq $d.default) { $f.AcceptButton = $b; $script:first = $b }
    if ($i -eq $d.cancel) { $f.CancelButton = $b }
  }
  $f.Add_Shown({ $script:first.Focus() })
}
$rows.Controls.Add($bar)
$f.Controls.Add($rows)
$t = New-Object Windows.Forms.Timer
$t.Interval = [int]$d.timeout * 1000
$t.Add_Tick({ $script:timedOut = $true; $f.Close() })
$t.Start()
$f.Add_Shown({ $f.Activate() })
[void]$f.ShowDialog()
if ($script:timedOut) { exit 3 }
if ($d.items -and $script:answer -eq -2) { $script:answer = $list.SelectedIndex }
[Console]::Out.Write([string]$script:answer)
"""

_WIN_NOTIFY = r"""
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$d = $env:ZENPILOT_DIALOG | ConvertFrom-Json
$n = New-Object Windows.Forms.NotifyIcon
$n.Icon = [Drawing.SystemIcons]::Information; $n.Text = 'zenpilot'; $n.Visible = $true
$n.ShowBalloonTip(10000, $d.title, $d.message, [Windows.Forms.ToolTipIcon]::Info)
Start-Sleep -Seconds 10
$n.Dispose()
"""


def _powershell() -> str | None:
    builtin = os.path.join(
        os.environ.get("SystemRoot", "C:\\Windows"), "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    return builtin if os.path.exists(builtin) else shutil.which("powershell")


def _powershell_args(script: str) -> list[str] | None:
    exe = _powershell()
    if not exe:
        return None
    encoded = base64.b64encode(script.encode("utf-16-le")).decode()
    return [exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-STA", "-EncodedCommand", encoded]


def _win_form(data: dict) -> int | None:
    """Index of the button or item picked, -1 for cancel, or None if it timed out or couldn't be shown."""
    cmd = _powershell_args(_WIN_FORM)
    if not cmd:
        return None
    env = {**os.environ, "ZENPILOT_DIALOG": json.dumps({**data, "timeout": TIMEOUT})}
    try:
        r = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=TIMEOUT + 15,  # PowerShell takes a moment to start
            env=env,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = r.stdout.strip()
    return int(out) if r.returncode == 0 and out.lstrip("-").isdigit() else None


def _run(cmd: list[str], timeout: float = TIMEOUT + 5) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _osascript_run(line: str, args: list[str]) -> subprocess.CompletedProcess | None:
    return _run(["osascript", "-e", "on run argv", "-e", line, "-e", "end run", *args])


def _osascript(line: str, args: list[str]) -> str | None:
    r = _osascript_run(line, args)
    return r.stdout.strip() if r and r.returncode == 0 else None


def _linux_tool() -> str | None:
    """zenity or kdialog, when there's a screen to show it on."""
    if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        return None
    # Prefer the toolkit of the desktop the person is on.
    order = ("kdialog", "zenity") if "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "") else ("zenity", "kdialog")
    return next((t for t in order if shutil.which(t)), None)


def available() -> bool:
    """Whether a popup can be shown at all, so a question nobody answered isn't mistaken for one never seen."""
    if WINDOWS:
        return _powershell() is not None
    return MAC or _linux_tool() is not None


def ask(message: str, buttons: list[str], default: str, cancel: str | None = None) -> str | None:
    """The button clicked, or None if the dialog timed out or couldn't be shown.

    Enter picks default; Esc or closing the popup picks cancel, which is default unless given.
    """
    cancel = cancel or default
    message += f"\n\nThis closes in {TIMEOUT} seconds."
    others = [b for b in buttons if b not in (default, cancel)]
    if MAC:
        # macOS order: the cancel button leftmost, the default rightmost.
        order = [cancel, *others, default] if cancel != default else [*others, default]
        clause = " cancel button (item 3 of argv)" if cancel != default else ""
        r = _osascript_run(
            "display dialog (item 1 of argv) buttons (items 4 thru -1 of argv) default button (item 2 of argv)"
            f'{clause} with title "zenpilot" with icon note giving up after {TIMEOUT}',
            [message, default, cancel, *order],
        )
        if r and r.returncode != 0 and "(-128)" in r.stderr:  # "User canceled": Esc or the cancel button
            return cancel
        out = r.stdout.strip() if r and r.returncode == 0 else ""
        if not out or out.endswith("gave up:true"):
            return None
        answer = out.removeprefix("button returned:").rsplit(", gave up:", 1)[0]
        return answer if answer in buttons else None
    if WINDOWS:
        # Windows order: the default leftmost, the cancel button rightmost. Esc and the X pick cancel.
        order = [default, *others] + ([cancel] if cancel != default else [])
        picked = _win_form({"message": message, "buttons": order, "default": 0, "cancel": len(order) - 1})
        if picked is None:
            return None
        return order[picked] if 0 <= picked < len(order) else cancel
    tool = _linux_tool()
    if tool == "zenity":
        # Enter is OK and Esc is Cancel: OK is the default, Cancel the cancel answer, and the rest
        # are extra buttons that print their label. With one safe answer for both, the Cancel
        # button stays "Cancel" rather than repeat the default's label.
        cmd = ["zenity", "--question", "--title=zenpilot", f"--text={message}", "--no-markup"]
        cmd += [f"--ok-label={default}", f"--cancel-label={cancel if cancel != default else 'Cancel'}"]
        cmd += [f"--extra-button={b}" for b in others]
        # Not zenity's own --timeout: on a timeout it has printed the last extra button, as if it was clicked.
        r = _run(cmd, TIMEOUT)
        if not r or r.returncode not in (0, 1):
            return None
        out = r.stdout.strip()
        if r.returncode == 0:
            return default
        return cancel if not out else out if out in others else None
    if tool == "kdialog":
        # kdialog has too few buttons: use a list with the default preselected.
        r = _pick("kdialog", message, [default, *(b for b in buttons if b != default)], TIMEOUT)
        if not r or r.returncode not in (0, 1):
            return None
        if r.returncode == 1:  # Cancel or closing it
            return cancel
        out = r.stdout.strip()
        return out if out in buttons else None
    return None


def choose(message: str, items: list[str]) -> str | None:
    """The item picked (the first is preselected), or None if cancelled or unavailable."""
    if MAC:
        out = _osascript(
            'return choose from list (items 2 thru -1 of argv) with title "zenpilot" with prompt (item 1 of argv) '
            "default items {item 2 of argv}",
            [message, *items],
        )
        return None if out in (None, "false") else out
    if WINDOWS:
        picked = _win_form({"message": message, "items": items})
        return items[picked] if picked is not None and 0 <= picked < len(items) else None
    tool = _linux_tool()
    r = _pick(tool, message, items, TIMEOUT) if tool else None
    out = r.stdout.strip() if r and r.returncode == 0 else ""
    return out or None


def _pick(tool: str, message: str, items: list[str], timeout: float) -> subprocess.CompletedProcess | None:
    """A radio list with the first item preselected, printing the one chosen."""
    if tool == "zenity":
        rows = [x for i, item in enumerate(items) for x in ("TRUE" if i == 0 else "FALSE", item)]
        cmd = ["zenity", "--list", "--radiolist", "--title=zenpilot", f"--text={message}", "--no-markup"]
        cmd += ["--column=", "--column=Choice", "--print-column=2", "--width=560", "--height=360", *rows]
    else:
        rows = [x for i, item in enumerate(items) for x in (item, item, "on" if i == 0 else "off")]
        cmd = ["kdialog", "--title", "zenpilot", "--radiolist", message, *rows]
    return _run(cmd, timeout)


def notify(message: str, subtitle: str = "") -> None:
    """A notification in the corner of the screen; nothing to answer."""
    if MAC:
        _osascript(
            'display notification (item 1 of argv) with title "zenpilot" subtitle (item 2 of argv)',
            [message, subtitle],
        )
    elif WINDOWS:
        if cmd := _powershell_args(_WIN_NOTIFY):
            from .win import start_detached  # it stays up to show the balloon, so it mustn't hold zenpilot up

            title = f"zenpilot · {subtitle}" if subtitle else "zenpilot"
            env = {**os.environ, "ZENPILOT_DIALOG": json.dumps({"title": title, "message": message})}
            try:
                start_detached(cmd, env=env, window=False)
            except OSError:
                pass
    elif shutil.which("notify-send"):
        # notify-send has no subtitle, so it starts the body.
        body = f"{subtitle}\n{message}" if subtitle else message
        _run(["notify-send", "--app-name=zenpilot", "--", "zenpilot", body])
