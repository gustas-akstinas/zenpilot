import pytest

from pamhelper import browsers, page, store

SITE = "pam.example.com"


class FakeTab(browsers.Tab):
    """A tab whose STATE_JS answers come from states, one per call (the last repeats)."""

    def __init__(self, states, fill=None):
        self.states, self.fills, self.closed = list(states), [], False
        self.fill = fill or {"filled": ["variable"], "submit": "button"}

    async def evaluate(self, fn, *args):
        if fn == page.FILL_JS:
            self.fills.append(args)
            return self.fill
        assert fn == page.STATE_JS
        state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        if isinstance(state, Exception):
            raise state
        return state

    async def close(self):
        self.closed = True


def state(path="/start", user=True, pw=True, host=SITE):
    return {"host": host, "protocol": "https:", "path": f"https://{host}{path}", "user": user, "field": pw}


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
    t = tab["tab"] = FakeTab([state(), state("/dashboard", pw=False)])
    out = await page.open_page(SITE, "claude.code", 9222, wait=1)
    assert (
        out
        == f"Opened the page on {SITE} as claude.code, as far as the page shows. The tab is now at https://{SITE}/dashboard."
    )
    assert t.fills == [(SITE, "claude.code", "s3cret", None, None, None)] and t.closed
    assert "s3cret" not in out


async def test_asks_once_and_remembers_the_answer(tab):
    add(grant=False)
    asked = []
    tab["tab"] = FakeTab([state(), state("/home", pw=False)])
    await page.open_page(SITE, "claude.code", 9222, ask=lambda s, a: asked.append((s, a)) or True, wait=1)
    tab["tab"] = FakeTab([state(), state("/home", pw=False)])
    await page.open_page(SITE, "claude.code", 9222, ask=lambda s, a: asked.append((s, a)) or True, wait=1)
    assert asked == [(SITE, "claude.code")] and store.granted(SITE, "claude.code")


async def test_a_declined_grant_fills_nothing_and_isnt_saved(tab):
    add(grant=False)
    t = tab["tab"] = FakeTab([state()])
    with pytest.raises(page.PageError, match="didn't allow"):
        await page.open_page(SITE, "claude.code", 9222, ask=lambda s, a: False)
    assert not t.fills and not store.granted(SITE, "claude.code")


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


async def test_username_first_then_variable(tab):
    add()
    t = tab["tab"] = FakeTab(
        [state(pw=False), state("/step2", user=False), state("/step2", user=False), state("/home", pw=False)]
    )
    out = await page.open_page(SITE, "claude.code", 9222, wait=2)
    assert t.fills == [(SITE, "claude.code", None, None, None, None), (SITE, None, "s3cret", None, None, None)]
    assert out.endswith(f"now at https://{SITE}/home.")


async def test_a_form_still_showing_is_reported(tab):
    add()
    tab["tab"] = FakeTab([state()])
    out = await page.open_page(SITE, "claude.code", 9222, wait=0.5)
    assert "the form is still showing" in out


async def test_a_page_without_a_form(tab):
    add()
    tab["tab"] = FakeTab([state(user=False, pw=False)])
    with pytest.raises(page.PageError, match="No form found"):
        await page.open_page(SITE, "claude.code", 9222, wait=0.5)


async def test_navigation_errors_while_polling_are_waited_out(tab):
    add()
    tab["tab"] = FakeTab([state(), browsers.BrowserError("context destroyed"), state("/home", pw=False)])
    assert "now at" in await page.open_page(SITE, "claude.code", 9222, wait=2)


async def test_the_page_script_refusing_another_host_stops_it(tab):
    add()
    tab["tab"] = FakeTab([state()], fill={"error": "host"})
    with pytest.raises(page.PageError, match="left"):
        await page.open_page(SITE, "claude.code", 9222, wait=1)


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
