import keyring.errors
import pytest

from pamhelper import browsers, confirm, page, store

SITE = "pam.example.com"
NAMES = {
    page.STATE_JS: "state",
    page.FILL_JS: "fill",
    page.CHECK_JS: "check",
    page.SUBMIT_JS: "submit",
    page.CLEAR_JS: "clear",
    page.LEAK_JS: "leak",
}


class FakeTab(browsers.Tab):
    """A tab that goes through phases: each submit moves it to the next one.

    In each phase STATE_JS answers come from its list, one per call, and the last one repeats.
    keep is what CHECK_JS says, or a list of answers, one per check. button is SUBMIT_JS's answer.
    """

    def __init__(self, *phases, keep=True, button=None, leak=False):
        self.phases, self.keep, self.leak = [list(p) for p in phases], keep, leak
        self.button = button or {"submit": "button"}
        self.calls, self.closed = [], False

    def names(self, name):
        return [args for n, args in self.calls if n == name]

    async def evaluate(self, fn, *args):
        name = NAMES[fn]
        self.calls.append((name, args))
        if name == "state":
            states = self.phases[0]
            s = states.pop(0) if len(states) > 1 else states[0]
            if isinstance(s, Exception):
                raise s
            return s
        if name == "fill":
            return {"filled": ["x"]}
        if name == "check":
            k = self.keep.pop(0) if isinstance(self.keep, list) else self.keep
            return {"user": k, "field": k}
        if name == "submit":
            if not self.button.get("wait") and len(self.phases) > 1:
                self.phases.pop(0)
            return self.button
        if name == "leak":
            return self.leak
        return True

    async def close(self):
        self.closed = True


def state(path="/start", user=True, pw=True, host=SITE, errors=0, captcha=False, code=False):
    return {
        "host": host,
        "protocol": "https:",
        "path": f"https://{host}{path}",
        "user": user,
        "field": pw,
        "sig": f"{user}/{pw}",
        "ready": True,
        "captcha": captcha,
        "code": code,
        "errors": errors,
    }


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(page, "SETTLE_STEP", 0.02)
    monkeypatch.setattr(page, "USERNAME_ONLY", 0.2)


@pytest.fixture
def tab(monkeypatch):
    holder = {}

    async def open_tab(port, wanted, kind=None):
        holder["wanted"] = wanted
        if holder["tab"] is None:
            raise LookupError
        return holder["tab"]

    monkeypatch.setattr(browsers, "open_tab", open_tab)
    return holder


def add(grant=True):
    store.add_account(SITE, "claude.code", "s3cret")
    if grant:
        store.grant(SITE, "claude.code")


async def test_opens_the_page_and_never_returns_the_variable(tab):
    add()
    t = tab["tab"] = FakeTab([state()], [state("/dashboard", pw=False)])
    out = await page.open_page(SITE, "claude.code", 9222, wait=1)
    assert (
        out
        == f"Opened the page on {SITE} as claude.code, as far as the page shows. The tab is now at https://{SITE}/dashboard."
    )
    assert t.names("fill") == [(SITE, "claude.code", "s3cret", None, None)] and t.closed
    assert len(t.names("submit")) == 1 and "s3cret" not in out


async def test_sign_in_uses_the_given_tab_and_leaves_it_open():
    add()
    t = FakeTab([state()], [state("/dashboard", pw=False)])
    assert await page.sign_in(t, f"https://{SITE}/login", "claude.code", wait=1) == f"https://{SITE}/dashboard"
    assert not t.closed


async def test_asks_once_and_remembers_the_answer(tab):
    add(grant=False)
    asked = []
    tab["tab"] = FakeTab([state()], [state("/home", pw=False)])
    await page.open_page(SITE, "claude.code", 9222, ask=lambda s, a: asked.append((s, a)) or True, wait=1)
    tab["tab"] = FakeTab([state()], [state("/home", pw=False)])
    await page.open_page(SITE, "claude.code", 9222, ask=lambda s, a: asked.append((s, a)) or True, wait=1)
    assert asked == [(SITE, "claude.code")] and store.granted(SITE, "claude.code")


async def test_an_async_ask_is_awaited():
    add(grant=False)

    async def ask(site, account):
        return True

    await page.sign_in(FakeTab([state()], [state("/home", pw=False)]), SITE, "claude.code", ask=ask, wait=1)
    assert store.granted(SITE, "claude.code")


async def test_a_declined_grant_fills_nothing_and_isnt_saved(tab):
    add(grant=False)
    t = tab["tab"] = FakeTab([state()])
    with pytest.raises(page.PageError, match="didn't allow") as e:
        await page.open_page(SITE, "claude.code", 9222, ask=lambda s, a: False)
    assert e.value.kind == "declined" and not t.calls and not store.granted(SITE, "claude.code")


async def test_no_dialog_to_ask_with_is_an_error_that_says_how_to_allow():
    add(grant=False)
    t = FakeTab([state()])

    def ask(site, account):
        raise confirm.Unavailable(f"no dialog; run pamhelper allow {site} {account}")

    with pytest.raises(page.PageError, match="pamhelper allow") as e:
        await page.sign_in(t, SITE, "claude.code", ask=ask, wait=1)
    assert e.value.kind == "no-dialog" and not t.calls and not store.granted(SITE, "claude.code")


async def test_a_keychain_that_cant_be_used_is_an_error_without_its_text(isolated, monkeypatch):
    add()

    def broken(*args):
        raise keyring.errors.NoKeyringError("details that could echo s3cret")

    monkeypatch.setattr(isolated, "get_password", broken)
    t = FakeTab([state()])
    with pytest.raises(page.PageError, match="NoKeyringError") as e:
        await page.sign_in(t, SITE, "claude.code", wait=1)
    assert e.value.kind == "keychain" and "s3cret" not in str(e.value) and not t.calls


async def test_unknown_account_names_the_saved_ones(tab):
    add()
    with pytest.raises(page.PageError, match=r"No saved account 'other' for pam.example.com \(saved: claude.code\)"):
        await page.open_page(SITE, "other", 9222)


async def test_no_tab_on_the_site(tab):
    add()
    tab["tab"] = None
    with pytest.raises(page.PageError, match="No tab is open"):
        await page.open_page(f"https://{SITE}/x", "claude.code", 9222)


def test_only_https_tabs_on_exactly_the_site_match():
    wanted = page.tab_matcher(SITE)
    assert wanted(f"https://{SITE}/start") and wanted(f"https://{SITE}:443/")
    assert not wanted(f"http://{SITE}/start")  # the variable never goes over plain http
    assert not wanted(f"https://{SITE}.evil.net/") and not wanted(f"https://evil.net/?{SITE}")
    assert page.tab_matcher("localhost:8000")("http://localhost:8000/start")


async def test_username_first_then_variable():
    add()
    t = FakeTab([state(pw=False)], [state("/step2", user=False)], [state("/home", pw=False)])
    assert await page.sign_in(t, SITE, "claude.code", wait=2) == f"https://{SITE}/home"
    assert t.names("fill") == [(SITE, "claude.code", None, None, None), (SITE, None, "s3cret", None, None)]
    assert len(t.names("submit")) == 2


async def test_a_password_field_that_shows_up_late_is_one_form():
    """BetArabia's PAM: the single-page app shows the username field a moment before the password field."""
    add()
    t = FakeTab([state(pw=False), state(pw=False), state(pw=False), state()], [state("/home", pw=False)])
    await page.sign_in(t, SITE, "claude.code", wait=2)
    assert t.names("fill") == [(SITE, "claude.code", "s3cret", None, None)] and len(t.names("submit")) == 1


async def test_fields_the_page_didnt_keep_are_filled_once_more():
    add()
    t = FakeTab([state()], [state("/home", pw=False)], keep=[False, True])
    await page.sign_in(t, SITE, "claude.code", wait=1)
    assert len(t.names("fill")) == 2 and len(t.names("submit")) == 1


async def test_fields_the_page_never_keeps_are_never_submitted():
    """A controlled form whose state didn't take the values would answer "Invalid username or password"."""
    add()
    t = FakeTab([state()], [state("/home", pw=False)], keep=False)
    with pytest.raises(page.PageError, match="nothing was submitted") as e:
        await page.sign_in(t, SITE, "claude.code", wait=1)
    assert e.value.kind == "not-kept" and not t.names("submit") and t.names("clear")
    assert not store.held(SITE, "claude.code")  # nothing was sent, so nothing to hold back


async def test_a_rejected_sign_in_is_an_error_and_holds_the_account_back():
    add()
    t = FakeTab([state()], [state(errors=1)])
    with pytest.raises(page.PageError, match="didn't accept") as e:
        await page.sign_in(t, SITE, "claude.code", wait=2)
    assert e.value.kind == "rejected" and t.names("clear") and "s3cret" not in str(e.value)
    assert store.held(SITE, "claude.code") == store.HOLD_MINUTES
    again = FakeTab([state()], [state("/home", pw=False)])
    with pytest.raises(page.PageError, match="won't try again") as e:
        await page.sign_in(again, SITE, "claude.code", wait=1)
    assert e.value.kind == "held" and not again.calls


async def test_saving_the_account_again_ends_the_hold():
    add()
    store.hold(SITE, "claude.code")
    add()
    assert not store.held(SITE, "claude.code")


async def test_a_form_still_showing_is_an_error_and_holds_the_account_back():
    add()
    with pytest.raises(page.PageError, match="still showing") as e:
        await page.sign_in(FakeTab([state()]), SITE, "claude.code", wait=0.5)
    assert e.value.kind == "no-outcome" and store.held(SITE, "claude.code")


async def test_two_factor_is_reported_without_a_hold():
    add()
    t = FakeTab([state()], [state("/verify", pw=False, code=True)])
    with pytest.raises(page.PageError, match="two-factor") as e:
        await page.sign_in(t, SITE, "claude.code", wait=1)
    assert e.value.kind == "two-factor" and not store.held(SITE, "claude.code")


async def test_a_captcha_is_never_submitted():
    add()
    t = FakeTab([state(captcha=True)])
    with pytest.raises(page.PageError, match="CAPTCHA") as e:
        await page.sign_in(t, SITE, "claude.code", wait=1)
    assert e.value.kind == "captcha" and not t.names("submit") and t.names("clear")


async def test_a_button_that_stays_disabled_is_never_clicked():
    add()
    t = FakeTab([state()], button={"wait": True})
    with pytest.raises(page.PageError, match="stayed disabled"):
        await page.sign_in(t, SITE, "claude.code", wait=1)
    assert t.names("clear") and not store.held(SITE, "claude.code")


async def test_a_variable_in_the_address_is_reported():
    add()
    t = FakeTab([state()], [state("/home", pw=False)], leak=True)
    with pytest.raises(page.PageError, match="address") as e:
        await page.sign_in(t, SITE, "claude.code", wait=1)
    assert e.value.kind == "leak" and "s3cret" not in str(e.value)


async def test_a_page_without_a_form():
    add()
    with pytest.raises(page.PageError, match="No form found"):
        await page.sign_in(FakeTab([state(user=False, pw=False)]), SITE, "claude.code", wait=0.5)


async def test_navigation_errors_while_polling_are_waited_out():
    add()
    t = FakeTab([state()], [browsers.BrowserError("context destroyed"), state("/home", pw=False)])
    assert await page.sign_in(t, SITE, "claude.code", wait=2) == f"https://{SITE}/home"


async def test_a_tab_on_another_host_fills_nothing():
    add()
    t = FakeTab([state(host="evil.example.net")])
    with pytest.raises(page.PageError, match="left"):
        await page.sign_in(t, SITE, "claude.code", wait=1)
    assert not t.names("fill")


def test_hold_counts_down(monkeypatch):
    store.hold(SITE, "a")
    now = store.time.time()
    monkeypatch.setattr(store.time, "time", lambda: now + 60 * store.HOLD_MINUTES - 61)
    assert store.held(SITE, "a") == 2
    monkeypatch.setattr(store.time, "time", lambda: now + 60 * store.HOLD_MINUTES)
    assert store.held(SITE, "a") == 0


def test_from_bidi():
    v = {
        "type": "object",
        "value": [
            ["a", {"type": "string", "value": "x"}],
            ["b", {"type": "array", "value": [{"type": "number", "value": 1}, {"type": "null"}]}],
            ["c", {"type": "boolean", "value": True}],
        ],
    }
    assert browsers.from_bidi(v) == {"a": "x", "b": [1, None], "c": True}
