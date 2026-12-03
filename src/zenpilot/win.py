"""Windows helpers: finding Zen, which Zen has a profile open, closing it and starting Zen detached.

Only imported on Windows; everything here goes through ctypes, winreg or tools every Windows has.
"""

import ctypes
import os
import re
import subprocess
import winreg
from ctypes import wintypes
from pathlib import Path

# Keeps helper commands (taskkill, powershell) from flashing a console window when zenpilot
# runs without one, as it does under Claude Desktop.
NO_WINDOW = subprocess.CREATE_NO_WINDOW


def zen_candidates() -> list[Path]:
    """Where Zen's installers put zen.exe: the registry first, then the usual folders."""
    found = []
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\zen.exe") as k:
                found.append(Path(winreg.QueryValue(k, None).strip('"')))
        except OSError:
            pass
        # Zen registers itself as a browser under a Firefox-like name ("Firefox-<hash>"), so go by the exe.
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\Clients\StartMenuInternet") as clients:
                for i in range(winreg.QueryInfoKey(clients)[0]):
                    try:
                        with winreg.OpenKey(clients, winreg.EnumKey(clients, i) + r"\shell\open\command") as k:
                            line = winreg.QueryValue(k, None).strip()
                        exe = Path(line.split('"')[1] if line.startswith('"') else line.split()[0])
                    except (OSError, IndexError):
                        continue
                    if exe.name.lower() == "zen.exe":
                        found.append(exe)
        except OSError:
            pass
    env = os.environ.get
    for base in (env("ProgramFiles"), env("ProgramW6432"), env("ProgramFiles(x86)"), env("LOCALAPPDATA")):
        if base:
            found += [Path(base, "Zen Browser", "zen.exe"), Path(base, "Programs", "Zen Browser", "zen.exe")]
    found.append(Path.home() / "scoop/apps/zen-browser/current/zen.exe")
    return list(dict.fromkeys(found))


def data_dir() -> Path:
    """Where Zen keeps profiles.ini on Windows."""
    return Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming", "zen")


_user32 = ctypes.WinDLL("user32")
_kernel32 = ctypes.WinDLL("kernel32")
_ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_user32.EnumWindows.argtypes = [_ENUM, wintypes.LPARAM]
_user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.IsWindowVisible.argtypes = [wintypes.HWND]
_user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


def _windows() -> list[tuple[int, int, str, bool]]:
    """(hwnd, pid, class name, visible) of every top-level window."""
    found = []

    def each(hwnd, _):
        pid, name = wintypes.DWORD(), ctypes.create_unicode_buffer(512)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        _user32.GetClassNameW(hwnd, name, 512)
        found.append((hwnd, pid.value, name.value, bool(_user32.IsWindowVisible(hwnd))))
        return True

    _user32.EnumWindows(_ENUM(each), 0)
    return found


def _same_path(a: str, b: Path) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(str(b)))


def profile_holder(profile: Path) -> int | None:
    """Pid of the Zen that has the profile open.

    Zen (like Firefox) keeps a hidden window of the class "Mozilla_<app>_<profile folder>_RemoteWindow"
    for as long as it has a profile open, so other launches can hand it their links.
    """
    if not (profile / "parent.lock").exists():  # deleted when Zen closes it, even after a crash
        return None
    for _, pid, name, _ in _windows():
        m = re.fullmatch(r"Mozilla_[^_]+_(.+)_RemoteWindow", name)
        if m and _same_path(m[1], profile):
            return pid
    return None


def image_name(pid: int) -> str | None:
    """The file name of the process's executable, like "zen.exe", or None if it's gone or hidden from us."""
    handle = _kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        buf, size = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
        if not _kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return None
        return Path(buf.value).name
    finally:
        _kernel32.CloseHandle(handle)


def close_windows(pid: int) -> None:
    """Close the process's browser windows, as clicking their close buttons would. Zen quits with the last."""
    browser_windows = [h for h, p, name, shown in _windows() if p == pid and shown and name == "MozillaWindowClass"]
    for hwnd in browser_windows:
        _user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
    if not browser_windows:  # none visible (minimised to the tray, say): taskkill closes whatever it has
        subprocess.run(["taskkill", "/PID", str(pid)], capture_output=True, creationflags=NO_WINDOW, timeout=30)


def start_detached(cmd: list[str], env: dict | None = None, window: bool = True) -> None:
    """Start a program that outlives zenpilot, even if Claude puts zenpilot in a job that's killed with it.

    window=False keeps a console program (PowerShell) from opening a console window.
    """
    flags = (subprocess.DETACHED_PROCESS if window else NO_WINDOW) | subprocess.CREATE_NEW_PROCESS_GROUP
    kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, env=env)
    try:
        subprocess.Popen(cmd, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **kw)
    except OSError:  # the job doesn't allow breaking away: Zen then closes with it, but it starts
        subprocess.Popen(cmd, creationflags=flags, **kw)
