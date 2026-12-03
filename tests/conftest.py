import os
import tempfile
from pathlib import Path

# Before zenpilot is imported, which reads these: a test that loads the config without faking it
# writes the default file, and that must never be the user's.
_scratch = Path(tempfile.mkdtemp(prefix="zenpilot-tests-"))
os.environ.setdefault("ZENPILOT_CONFIG", str(_scratch / "config.toml"))
os.environ.setdefault("ZENPILOT_STATE", str(_scratch / "state"))

import pytest  # noqa: E402

from zenpilot import safety  # noqa: E402


@pytest.fixture(autouse=True)
def state_dir(tmp_path, monkeypatch):
    """Tab ids and site grants go to a temp folder, never the user's."""
    monkeypatch.setattr(safety, "STATE_DIR", tmp_path / "state")
    return tmp_path / "state"


@pytest.fixture(autouse=True)
def posix_by_default(monkeypatch):
    """The tests describe macOS and Linux unless they say otherwise; test_windows.py turns Windows on."""
    from zenpilot import dialogs, zen

    monkeypatch.setattr(zen, "WINDOWS", False)
    monkeypatch.setattr(dialogs, "WINDOWS", False)


def symlink_or_skip(link: Path, target: Path) -> None:
    """Make a symlink, or skip the test where that needs privileges (Windows without Developer Mode)."""
    try:
        link.symlink_to(target)
    except OSError as e:
        pytest.skip(f"can't make symlinks here: {e}")
