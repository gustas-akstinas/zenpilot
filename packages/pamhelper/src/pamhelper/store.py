"""Accounts, the user's one-time grants, and variables.

Variables are kept in the OS keychain (Windows Credential Manager, macOS Keychain, Secret Service)
through keyring. sites.json and grants.json hold no secrets.
"""

import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import keyring
import keyring.errors

SERVICE = "pamhelper"
HOLD_MINUTES = 30  # after a try that wasn't accepted, no new try with that account for this long
LOCAL = {"localhost", "127.0.0.1", "[::1]"}


class KeychainError(Exception):
    """The system keychain can't be used: on Linux, no Secret Service is running or it's locked."""


def _keychain(what: str, fn, *args):
    try:
        return fn(*args)
    except keyring.errors.PasswordDeleteError:
        raise
    except keyring.errors.KeyringError as e:
        # Only the error's kind: never its text, which could carry what was being stored.
        raise KeychainError(
            f"pamhelper couldn't {what} the system keychain ({e.__class__.__name__}). It keeps variables there: "
            "Windows Credential Manager, the macOS Keychain, or on Linux a Secret Service such as GNOME Keyring "
            "or KWallet, which must be running and unlocked."
        ) from None


def home() -> Path:
    if env := os.environ.get("PAMHELPER_HOME"):
        return Path(env)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or Path.home() / "AppData/Roaming"
    elif sys.platform == "darwin":
        base = Path.home() / "Library/Application Support"
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "pamhelper"


def site_of(text: str) -> str:
    """A site as host[:port], lowercased, from a host or a URL."""
    text = text.strip()
    netloc = urlsplit(text if "://" in text else f"https://{text}").netloc.lower()
    netloc = netloc.rsplit("@", 1)[-1]
    if not netloc or "/" in netloc or " " in netloc:
        raise ValueError(f"not a host or URL: {text!r}")
    return netloc.removesuffix(":443")


def is_local(site: str) -> bool:
    host = site.rsplit(":", 1)[0] if not site.endswith("]") else site
    return host in LOCAL or host.endswith(".localhost")


def _read(name: str) -> dict:
    try:
        return json.loads((home() / name).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def _write(name: str, data: dict) -> None:
    path = home() / name
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _key(site: str, account: str) -> str:
    return f"{site}|{account}"


def add_account(
    site: str, account: str, variable: str, username: str | None = None, selectors: dict | None = None
) -> None:
    """Save an account. username is what's typed in the form, if it isn't the account name."""
    site = site_of(site)
    _keychain("save to", keyring.set_password, SERVICE, _key(site, account), variable)
    sites = _read("sites.json")
    entry = {"username": username or account}
    if selectors := {k: v for k, v in (selectors or {}).items() if v}:
        entry["selectors"] = selectors
    sites.setdefault(site, {})[account] = entry
    _write("sites.json", sites)
    release(site, account)


def remove_account(site: str, account: str) -> bool:
    site = site_of(site)
    sites = _read("sites.json")
    found = account in sites.get(site, {})
    sites.get(site, {}).pop(account, None)
    if site in sites and not sites[site]:
        del sites[site]
    _write("sites.json", sites)
    try:
        _keychain("delete from", keyring.delete_password, SERVICE, _key(site, account))
        found = True
    except keyring.errors.PasswordDeleteError:
        pass
    revoke(site, account)
    release(site, account)
    return found


def account(site: str, account: str) -> dict | None:
    return _read("sites.json").get(site_of(site), {}).get(account)


def accounts() -> list[tuple[str, str, str, bool]]:
    """(site, account, username, granted) for every saved account."""
    grants = _read("grants.json")
    return [
        (site, name, entry.get("username", name), _key(site, name) in grants)
        for site, names in sorted(_read("sites.json").items())
        for name, entry in sorted(names.items())
    ]


def variable(site: str, account: str) -> str | None:
    return _keychain("read from", keyring.get_password, SERVICE, _key(site_of(site), account))


def granted(site: str, account: str) -> bool:
    return _key(site_of(site), account) in _read("grants.json")


def grant(site: str, account: str) -> None:
    grants = _read("grants.json")
    grants[_key(site_of(site), account)] = {"granted": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    _write("grants.json", grants)


def revoke(site: str, account: str | None = None) -> int:
    """Take back grants for one account, or with None every account of the site. Returns how many."""
    site = site_of(site)
    grants = _read("grants.json")
    gone = [k for k in grants if k == _key(site, account or "") or (account is None and k.startswith(f"{site}|"))]
    for k in gone:
        del grants[k]
    if gone:
        _write("grants.json", grants)
    return len(gone)


def hold(site: str, account: str) -> None:
    """Hold an account back after a try that wasn't accepted, so a retry can't lock it."""
    holds = _read("holds.json")
    holds[_key(site_of(site), account)] = time.time()
    _write("holds.json", holds)


def held(site: str, account: str) -> int:
    """Minutes left before the account may be tried again, or 0."""
    since = _read("holds.json").get(_key(site_of(site), account))
    if since is None:
        return 0
    left = HOLD_MINUTES * 60 - (time.time() - since)
    return max(0, -int(-left // 60))  # rounded up


def release(site: str, account: str) -> None:
    holds = _read("holds.json")
    if holds.pop(_key(site_of(site), account), None) is not None:
        _write("holds.json", holds)
