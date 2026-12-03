"""Windows: the branches run everywhere with the system calls faked; the real ones only on Windows."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from zenpilot import cli, dialogs, safety, zen

on_windows = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")


@pytest.fixture
def windows(monkeypatch):
    """zen, dialogs and cli take their Windows branches; zen.win is a fake unless a test says otherwise."""
    monkeypatch.setattr(zen, "MAC", False)
    monkeypatch.setattr(zen, "WINDOWS", True)
    monkeypatch.setattr(dialogs, "MAC", False)
    monkeypatch.setattr(dialogs, "WINDOWS", True)
    fake = SimpleNamespace(
        zen_candidates=lambda: [],
        data_dir=lambda: Path("C:/Users/me/AppData/Roaming/zen"),
        profile_holder=lambda profile: None,
        image_name=lambda pid: None,
        close_windows=lambda pid: None,
        start_detached=lambda cmd, env=None, window=True: None,
    )
    monkeypatch.setattr(zen, "win", fake, raising=False)
    return fake


# -- zen -------------------------------------------------------------------


def test_command_lines_keep_windows_paths(windows):
    line = r'"C:\Program Files\Zen Browser\zen.exe" --profile "C:\a b\p"'
    assert zen.split_command(line) == [r"C:\Program Files\Zen Browser\zen.exe", "--profile", r"C:\a b\p"]
    assert zen.join_command([r"C:\Program Files\Zen Browser\zen.exe", "-P", "x"]) == (
        r'"C:\Program Files\Zen Browser\zen.exe" -P x'
    )


def test_command_finds_zen_on_windows(tmp_path, windows, monkeypatch):
    monkeypatch.delenv("ZENPILOT_ZEN", raising=False)
    monkeypatch.setattr(zen.shutil, "which", lambda name: None)
    exe = tmp_path / "Zen Browser" / "zen.exe"
    windows.zen_candidates = lambda: [tmp_path / "missing.exe", exe]
    assert zen.command() is None
    exe.parent.mkdir()
    exe.touch()
    assert zen.command() == [str(exe)]
    monkeypatch.setenv("ZENPILOT_ZEN", r'"D:\Apps\Zen\zen.exe" -foo')
    assert zen.command() == [r"D:\Apps\Zen\zen.exe", "-foo"]


def test_quit_keys_on_windows(windows):
    assert zen.quit_keys() == "Ctrl+Shift+Q"


def test_holder_asks_the_windows_helper(windows, tmp_path):
    windows.profile_holder = lambda profile: 4242 if profile == tmp_path else None
    assert zen.holder(tmp_path) == 4242 and zen.holder(tmp_path / "other") is None


def test_quit_zen_closes_only_zen(windows, tmp_path):
    closed = []
    windows.close_windows = closed.append
    windows.image_name = lambda pid: "python.exe"
    with pytest.raises(zen.ZenError, match="can't stop it"):
        zen.quit_zen(7, tmp_path)
    windows.image_name = lambda pid: "zen.exe"
    zen.quit_zen(7, tmp_path)  # holder is None at once: it quit
    windows.image_name = lambda pid: None  # already gone
    zen.quit_zen(8, tmp_path)
    assert closed == [7]


def test_launch_starts_zen_detached(windows, tmp_path, monkeypatch):
    started = []
    windows.start_detached = lambda cmd, env=None, window=True: started.append(cmd)
    monkeypatch.setattr(zen, "command", lambda: [r"C:\Zen\zen.exe"])
    monkeypatch.setattr(zen, "resolve", lambda name: tmp_path)
    opened = iter([False, False, True])
    monkeypatch.setattr(zen, "port_open", lambda port: next(opened))
    assert zen.launch("zenpilot", 9333) is True
    assert started == [[r"C:\Zen\zen.exe", "-P", "zenpilot", "--remote-debugging-port", "9333"]]
    assert zen.is_safe(tmp_path)


def test_version_comes_from_application_ini(windows, tmp_path, monkeypatch):
    (tmp_path / "application.ini").write_text("[App]\nName=Zen\nVersion=1.24.3b\n", encoding="utf-8")
    monkeypatch.setattr(zen, "command", lambda: [str(tmp_path / "zen.exe")])
    assert zen.version() == "1.24.3b"
    monkeypatch.setattr(zen, "command", lambda: None)
    assert zen.version() is None


def test_describe_dates_work_everywhere(tmp_path, monkeypatch):
    (tmp_path / "prefs.js").write_text("", encoding="utf-8")
    monkeypatch.setattr(zen, "profile_path", lambda name: tmp_path)
    monkeypatch.setattr(zen, "holder", lambda path: None)
    os.utime(tmp_path / "prefs.js", (0, time.mktime((2026, 3, 5, 12, 0, 0, 0, 0, -1))))
    assert zen.describe("x") == "last used Mar 5, 2026"


def test_profiles_ini_is_utf8(tmp_path, monkeypatch):
    ini = "[Profile0]\nName=Gustė\nIsRelative=1\nPath=Profiles/abc.Gustė\n"
    (tmp_path / "profiles.ini").write_text(ini, encoding="utf-8")
    monkeypatch.setattr(zen, "ZEN_DIR", tmp_path)
    assert zen.profile_names() == ["Gustė"]
    assert zen.profile_path("Gustė") == tmp_path / "Profiles/abc.Gustė"


def test_user_js_keeps_non_ascii(tmp_path):
    (tmp_path / "user.js").write_text('user_pref("x.name", "Gustė");\n', encoding="utf-8")
    zen.ensure_prefs(tmp_path, [zen.SAFE_PREF])
    assert 'user_pref("x.name", "Gustė");' in (tmp_path / "user.js").read_text(encoding="utf-8")
    zen.remove_prefs(tmp_path)
    assert (tmp_path / "user.js").read_text(encoding="utf-8") == 'user_pref("x.name", "Gustė");\n'


# -- dialogs ---------------------------------------------------------------


@pytest.fixture
def form(windows, monkeypatch):
    seen = {}

    def fake(data):
        seen["data"] = data
        return seen.get("answer")

    monkeypatch.setattr(dialogs, "_win_form", fake)
    return seen


BUTTONS = ["Don't Allow", "Always Allow", "Allow for 12 Hours"]


@pytest.mark.parametrize(
    ("picked", "answer"),
    [(0, "Allow for 12 Hours"), (1, "Always Allow"), (2, "Don't Allow"), (-1, "Don't Allow"), (None, None)],
)
def test_windows_ask_lays_out_and_maps_buttons(form, picked, answer):
    form["answer"] = picked
    assert dialogs.ask("Allow?", BUTTONS, "Allow for 12 Hours", "Don't Allow") == answer
    data = form["data"]
    assert data["buttons"] == ["Allow for 12 Hours", "Always Allow", "Don't Allow"]  # default first, cancel last
    assert data["default"] == 0 and data["cancel"] == 2
    assert data["message"].endswith("\n\nThis closes in 45 seconds.")


def test_windows_ask_with_one_safe_answer(form):
    form["answer"] = -1  # Esc or the X
    assert dialogs.ask("Restart?", ["Not Now", "Restart Zen"], "Not Now") == "Not Now"
    assert form["data"]["buttons"] == ["Not Now", "Restart Zen"] and form["data"]["cancel"] == 1


@pytest.mark.parametrize(("picked", "answer"), [(1, "Default (release)"), (-1, None), (None, None), (7, None)])
def test_windows_choose(form, picked, answer):
    form["answer"] = picked
    assert dialogs.choose("Which profile?", ["zenpilot", "Default (release)"]) == answer
    assert form["data"]["items"] == ["zenpilot", "Default (release)"]


def test_windows_text_never_reaches_the_script(windows, monkeypatch):
    seen = {}
    monkeypatch.setattr(dialogs, "_powershell", lambda: "powershell.exe")

    def run(cmd, **kw):
        seen["cmd"], seen["env"] = cmd, kw["env"]
        return subprocess.CompletedProcess(cmd, 0, "1", "")

    monkeypatch.setattr(dialogs.subprocess, "run", run)
    monkeypatch.setattr(dialogs.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    evil = "'; Remove-Item C:\\ -Recurse; '$(calc)"
    assert dialogs.ask(evil, ["A", "B"], "A", "B") == "B"
    assert evil not in " ".join(seen["cmd"])
    assert json.loads(seen["env"]["ZENPILOT_DIALOG"])["message"].startswith(evil)


def test_windows_notify_doesnt_wait(windows, monkeypatch):
    started = []
    monkeypatch.setattr(dialogs, "_powershell", lambda: "powershell.exe")
    fake_win = SimpleNamespace(start_detached=lambda cmd, env=None, window=True: started.append((env, window)))
    monkeypatch.setitem(sys.modules, "zenpilot.win", fake_win)
    dialogs.notify("Claude is done in Zen.", "github.com")
    env, window = started[0]
    assert json.loads(env["ZENPILOT_DIALOG"]) == {"title": "zenpilot · github.com", "message": "Claude is done in Zen."}
    assert window is False


# -- cli -------------------------------------------------------------------


def test_desktop_config_follows_the_windows_installer(windows, tmp_path, monkeypatch):
    local, roaming = tmp_path / "Local", tmp_path / "Roaming"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("APPDATA", str(roaming))
    assert cli._desktop_config() == roaming / "Claude/claude_desktop_config.json"  # nothing yet: the classic place
    (roaming / "Claude").mkdir(parents=True)  # a folder with something else in it
    store = local / "Claude-Data/claude_pzs8sxrjxfjjc"
    (store / "Claude Extensions").mkdir(parents=True)
    assert cli._desktop_config() == store / "claude_desktop_config.json"


def test_desktop_extensions_on_windows(tmp_path):
    ext = tmp_path / "Claude Extensions" / "local.mcpb.besaif.zenpilot"
    (ext / ".venv/Lib/site-packages/zenpilot-0.9.3.dist-info").mkdir(parents=True)
    (ext / "manifest.json").write_text(json.dumps({"name": "zenpilot", "version": "0.9.0"}), encoding="utf-8")
    assert cli._desktop_extensions(tmp_path) == [("local.mcpb.besaif.zenpilot", "0.9.3", True)]


def test_register_desktop_keeps_non_ascii_settings(tmp_path):
    path = tmp_path / "claude_desktop_config.json"
    path.write_text(json.dumps({"preferences": {"name": "Gustė"}}, ensure_ascii=False), encoding="utf-8")
    cli.register_desktop(["zenpilot.exe"], path)
    assert json.loads(path.read_text(encoding="utf-8"))["preferences"] == {"name": "Gustė"}


def test_uv_tools_on_windows(windows, tmp_path, monkeypatch):
    monkeypatch.delenv("UV_TOOL_DIR", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert cli._uv_tools() == (tmp_path / "uv" / "tools").resolve()
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "uv" / "tools" / "zenpilot"))
    assert cli._uv_tool()


def test_server_command_names_the_exe(windows, tmp_path, monkeypatch):
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "cache"))
    (tmp_path / "zenpilot.exe").touch()
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "zenpilot")])
    assert cli.server_command() == [str(tmp_path / "zenpilot.exe")]


def test_update_runs_the_new_version_as_a_child(windows, tmp_path, monkeypatch):
    versions = iter(["0.9.0", "0.9.1"])
    monkeypatch.setattr(cli.importlib.metadata, "version", lambda name: next(versions))
    monkeypatch.setattr(cli, "_uv_tool", lambda: True)
    monkeypatch.setattr(cli.shutil, "which", lambda name: "uv.exe")
    monkeypatch.delenv("ZENPILOT_UPDATED", raising=False)
    monkeypatch.setattr(sys, "argv", [r"C:\bin\zenpilot.exe"])
    ran = []

    def run(cmd, **kw):
        ran.append(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(cli.subprocess, "run", run)
    monkeypatch.setattr(cli.os, "execv", lambda *a: pytest.fail("no exec on Windows"))
    with pytest.raises(SystemExit) as e:
        cli._update()
    assert e.value.code == 0 and ran[-1] == [os.path.abspath(r"C:\bin\zenpilot.exe")]
    monkeypatch.delenv("ZENPILOT_UPDATED")


def test_copy_on_windows_sends_utf16(windows, monkeypatch):
    sent = []
    monkeypatch.setattr(cli.subprocess, "run", lambda cmd, input, **kw: sent.append((cmd, input)))
    monkeypatch.setattr(cli.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    assert cli._copy("✓ Gustė")
    assert sent == [(["clip"], b"\xff\xfe" + "✓ Gustė".encode("utf-16-le"))]


def test_edit_falls_back_to_notepad(windows, tmp_path, monkeypatch):
    monkeypatch.delenv("VISUAL", raising=False)
    monkeypatch.delenv("EDITOR", raising=False)
    path = tmp_path / "config.toml"
    monkeypatch.setattr(cli, "CONFIG_PATH", path)
    monkeypatch.setattr(cli, "read_settings", lambda p: {})
    monkeypatch.setattr(cli, "load_config", lambda: SimpleNamespace(warnings=[]))
    ran = []
    monkeypatch.setattr(cli.subprocess, "run", lambda cmd: ran.append(cmd))
    assert cli._edit() == 0 and ran == [["notepad", str(path)]]


# -- settings --------------------------------------------------------------


def test_a_windows_path_in_double_quotes_gets_a_hint(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('audit_log = "C:\\Users\\me\\audit.jsonl"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="Write Windows paths in single quotes"):
        safety.read_settings(path)
    path.write_text("audit_log = 'C:\\Users\\me\\audit.jsonl'\n", encoding="utf-8")
    assert safety.read_settings(path)["audit_log"] == "C:\\Users\\me\\audit.jsonl"


def test_a_config_saved_with_a_byte_order_mark(tmp_path):
    path = tmp_path / "config.toml"
    path.write_bytes(b"\xef\xbb\xbfread_only = true\n")  # Notepad's "UTF-8 with BOM"
    assert safety.read_settings(path) == {"read_only": True}
    safety.set_config_value("profile", "Gustė", path)
    assert safety.read_settings(path) == {"read_only": True, "profile": "Gustė"}


# -- the real thing, on Windows only ----------------------------------------


@on_windows
def test_real_profile_holder_ignores_a_closed_profile(tmp_path):
    from zenpilot import win

    assert win.profile_holder(tmp_path) is None
    (tmp_path / "parent.lock").touch()  # left behind, with no Zen behind it
    assert win.profile_holder(tmp_path) is None


@on_windows
def test_real_image_name():
    from zenpilot import win

    assert win.image_name(os.getpid()).lower().startswith("python")
    assert win.image_name(0x7FFFFFF0) is None


@on_windows
def test_real_dialog_times_out(monkeypatch):
    monkeypatch.setattr(dialogs, "WINDOWS", True)
    monkeypatch.setattr(dialogs, "MAC", False)
    monkeypatch.setattr(dialogs, "TIMEOUT", 2)
    assert dialogs.available()
    started = time.monotonic()
    assert dialogs.ask("zenpilot test: this closes by itself.", ["OK", "Cancel"], "OK", "Cancel") is None
    assert time.monotonic() - started < 30
