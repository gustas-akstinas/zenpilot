import json

import pytest

from pamhelper import store


@pytest.mark.parametrize(
    "text, site",
    [
        ("pam.example.com", "pam.example.com"),
        ("https://PAM.example.com/start?x=1", "pam.example.com"),
        ("https://pam.example.com:443/", "pam.example.com"),
        ("http://localhost:8000/a", "localhost:8000"),
        ("https://user@pam.example.com/", "pam.example.com"),
    ],
)
def test_site_of(text, site):
    assert store.site_of(text) == site


@pytest.mark.parametrize("bad", ["", "  ", "https:///x", "a b.com"])
def test_site_of_rejects(bad):
    with pytest.raises(ValueError):
        store.site_of(bad)


def test_is_local():
    assert store.is_local("localhost:8000") and store.is_local("127.0.0.1") and store.is_local("app.localhost")
    assert not store.is_local("pam.example.com") and not store.is_local("localhost.example.com")


def test_accounts_grants_and_removal(isolated):
    store.add_account("https://pam.example.com/start", "claude.code", "s3cret", selectors={"submit": "#go"})
    store.add_account("pam.example.com", "manager", "pw2", username="mgr@example.com")
    assert isolated.items[("pamhelper", "pam.example.com|claude.code")] == "s3cret"
    assert "s3cret" not in (store.home() / "sites.json").read_text()  # variables only in the keychain
    assert store.account("pam.example.com", "claude.code") == {
        "username": "claude.code",
        "selectors": {"submit": "#go"},
    }
    assert store.variable("PAM.example.com", "manager") == "pw2"

    assert not store.granted("pam.example.com", "claude.code")
    store.grant("pam.example.com", "claude.code")
    assert store.accounts() == [
        ("pam.example.com", "claude.code", "claude.code", True),
        ("pam.example.com", "manager", "mgr@example.com", False),
    ]
    assert set(json.loads((store.home() / "grants.json").read_text())) == {"pam.example.com|claude.code"}

    store.grant("pam.example.com", "manager")
    assert store.revoke("pam.example.com", "manager") == 1 and store.granted("pam.example.com", "claude.code")
    store.grant("pam.example.com", "manager")
    assert store.revoke("pam.example.com") == 2 and not store.granted("pam.example.com", "claude.code")

    store.grant("pam.example.com", "claude.code")
    assert store.remove_account("pam.example.com", "claude.code")
    assert store.variable("pam.example.com", "claude.code") is None
    assert not store.granted("pam.example.com", "claude.code")  # a re-added account asks again
    assert not store.remove_account("pam.example.com", "claude.code")


def test_revoke_of_a_site_leaves_similar_sites():
    store.add_account("pam.example.com", "a", "x")
    store.add_account("pam.example.com.evil.net", "a", "x")
    store.grant("pam.example.com", "a")
    store.grant("pam.example.com.evil.net", "a")
    store.revoke("pam.example.com")
    assert store.granted("pam.example.com.evil.net", "a") and not store.granted("pam.example.com", "a")
