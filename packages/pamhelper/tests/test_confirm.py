import subprocess
from types import SimpleNamespace

import pytest

from pamhelper import confirm


@pytest.fixture
def linux(monkeypatch):
    monkeypatch.setattr(confirm.sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("XDG_CURRENT_DESKTOP", raising=False)
    env = SimpleNamespace(tools=set(), runs=[], code=0)
    monkeypatch.setattr(confirm.shutil, "which", lambda t: f"/usr/bin/{t}" if t in env.tools else None)

    def run(cmd, **kw):
        env.runs.append(cmd)
        return subprocess.CompletedProcess(cmd, env.code)

    monkeypatch.setattr(confirm.subprocess, "run", run)
    return env


def test_linux_without_a_dialog_program_says_how_to_allow(linux):
    with pytest.raises(confirm.Unavailable, match="pamhelper allow pam.example.com claude.code"):
        confirm.ask("pam.example.com", "claude.code")


def test_linux_without_a_display_says_how_to_allow(linux, monkeypatch):
    linux.tools.add("zenity")
    monkeypatch.delenv("DISPLAY")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    with pytest.raises(confirm.Unavailable):
        confirm.ask("pam.example.com", "claude.code")


@pytest.mark.parametrize("code, allowed", [(0, True), (1, False), (5, False)])
def test_zenity_allow_is_the_only_yes(linux, code, allowed):
    linux.tools.add("zenity")
    linux.code = code
    assert confirm.ask("pam.example.com", "claude.code") is allowed
    cmd = linux.runs[0]
    assert cmd[0] == "zenity" and "--no-markup" in cmd and "--default-cancel" in cmd


def test_kdialog_on_kde(linux, monkeypatch):
    linux.tools.update({"zenity", "kdialog"})
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    assert confirm.ask("pam.example.com", "claude.code")
    assert linux.runs[0][:3] == ["kdialog", "--title", "pamhelper"]


def test_no_answer_in_time_is_a_no(linux, monkeypatch):
    linux.tools.add("kdialog")

    def slow(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    monkeypatch.setattr(confirm.subprocess, "run", slow)
    assert confirm.ask("pam.example.com", "claude.code") is False
