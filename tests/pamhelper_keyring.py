"""A keyring backend for the sign_in integration test: a JSON file in PAMHELPER_HOME, never the real keychain.

zenpilot's server process picks it up with PYTHON_KEYRING_BACKEND=pamhelper_keyring.FileKeyring.
"""

import json
import os
from pathlib import Path

from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError


class FileKeyring(KeyringBackend):
    priority = 1

    @property
    def path(self) -> Path:
        return Path(os.environ["PAMHELPER_HOME"]) / "test-keyring.json"

    def _all(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    def get_password(self, service, username):
        return self._all().get(f"{service}|{username}")

    def set_password(self, service, username, password):
        items = self._all() | {f"{service}|{username}": password}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(items), encoding="utf-8")

    def delete_password(self, service, username):
        items = self._all()
        if items.pop(f"{service}|{username}", None) is None:
            raise PasswordDeleteError(username)
        self.path.write_text(json.dumps(items), encoding="utf-8")
