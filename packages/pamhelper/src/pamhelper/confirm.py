"""The one-time question to the user: may agents sign in to this site with this account?

Shown as a native dialog by this process, never answered through the agent.
"""

import os
import shutil
import subprocess
import sys

TIMEOUT = 120  # seconds; no answer is a no


class Unavailable(Exception):
    """No dialog can be shown here (Linux without zenity or kdialog, or without a display)."""


def text(site: str, account: str) -> str:
    return (
        f"An AI agent wants to sign in to {site} as {account}.\n\n"
        "Allow it now and for later sign-ins with this account?\n"
        "The agent never sees the password.\n\n"
        f"To take this back later, run: pamhelper revoke {site}"
    )


def ask(site: str, account: str) -> bool:
    """True only if the user clicked Allow (Yes) within TIMEOUT."""
    message = text(site, account)
    if sys.platform == "win32":
        return _windows(message)
    if sys.platform == "darwin":
        return _mac(message)
    tool = _linux_tool()
    if tool is None:
        raise Unavailable(
            "pamhelper can't show its Allow/Deny dialog here: it needs zenity or kdialog and a display. "
            f"The user can allow the account in a terminal instead, with: pamhelper allow {site} {account}"
        )
    if tool == "zenity":
        cmd = ["zenity", "--question", "--title=pamhelper", f"--text={message}", "--no-markup",
               "--ok-label=Allow", "--cancel-label=Deny", "--default-cancel", f"--timeout={TIMEOUT}"]  # fmt: skip
    else:
        cmd = ["kdialog", "--title", "pamhelper", "--yes-label", "Allow", "--no-label", "Deny",
               "--warningyesno", message]  # fmt: skip
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=TIMEOUT + 5)
    except subprocess.TimeoutExpired:
        return False
    return r.returncode == 0  # 0 is Allow; Deny, closing it and zenity's timeout are not


def _linux_tool() -> str | None:
    """zenity or kdialog, when there's a screen to show it on; the desktop's own toolkit first."""
    if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        return None
    order = ("kdialog", "zenity") if "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "") else ("zenity", "kdialog")
    return next((t for t in order if shutil.which(t)), None)


def _windows(message: str) -> bool:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")
    # MessageBoxTimeoutW: MessageBoxW with a timeout. Exported by user32 since XP, though undocumented.
    box = user32.MessageBoxTimeoutW
    box.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT, wintypes.WORD, wintypes.DWORD]
    box.restype = ctypes.c_int
    MB_YESNO, MB_ICONQUESTION, MB_DEFBUTTON2 = 0x4, 0x20, 0x100
    MB_SETFOREGROUND, MB_TOPMOST = 0x10000, 0x40000
    flags = MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2 | MB_SETFOREGROUND | MB_TOPMOST
    IDYES = 6
    return box(None, message, "pamhelper", flags, 0, TIMEOUT * 1000) == IDYES


def _mac(message: str) -> bool:
    quoted = message.replace("\\", "\\\\").replace('"', '\\"')
    script = (
        f'display dialog "{quoted}" with title "pamhelper" buttons {{"Deny", "Allow"}} '
        f'default button "Deny" giving up after {TIMEOUT}'
    )
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=TIMEOUT + 5)
    except subprocess.TimeoutExpired:
        return False
    return r.returncode == 0 and "button returned:Allow" in r.stdout and "gave up:true" not in r.stdout
