"""Open local test pages in a real browser, with made-up variables.

Chrome or Edge is started headless on a throwaway profile. Zen/Firefox runs only if
PAMHELPER_TEST_BIDI_PORT names a test browser that's already running with remote debugging on.
"""

import asyncio
import functools
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import websockets

import pamhelper
from pamhelper import browsers, page, store

pytestmark = pytest.mark.live
SITE_DIR = Path(__file__).with_name("site")
CHROMES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    shutil.which("google-chrome") or "",
    shutil.which("chromium") or "",
]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def site():
    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    handler = functools.partial(Quiet, directory=str(SITE_DIR))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture(scope="module")
def chrome():
    exe = next((c for c in CHROMES if c and os.path.isfile(c)), None)
    if exe is None:
        pytest.skip("no Chrome or Edge")
    port = free_port()
    profile = tempfile.mkdtemp(prefix="pamhelper-test-")
    proc = subprocess.Popen(
        [exe, "--headless=new", f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
         "--no-first-run", "--no-default-browser-check", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    for _ in range(100):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1)
            break
        except OSError:
            time.sleep(0.1)
    yield port
    proc.terminate()
    proc.wait(10)
    shutil.rmtree(profile, ignore_errors=True)


async def cdp_open(port: int, url: str) -> None:
    req = urllib.request.Request(f"http://127.0.0.1:{port}/json/new?{url}", method="PUT")
    await asyncio.to_thread(lambda: urllib.request.urlopen(req, timeout=5).read())
    await asyncio.sleep(1)


class Bidi:
    """A short BiDi session for opening and closing the test's tab in Zen/Firefox."""

    def __init__(self, port):
        self.port, self.n = port, 0

    async def __aenter__(self):
        self.ws = await websockets.connect(f"ws://127.0.0.1:{self.port}/session")
        await self.send("session.new", {"capabilities": {}})
        return self

    async def send(self, method, params):
        self.n += 1
        await self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            msg = json.loads(await self.ws.recv())
            if msg.get("id") == self.n:
                assert "error" not in msg, msg
                return msg["result"]

    async def __aexit__(self, *exc):
        await self.send("session.end", {})
        await self.ws.close()


def save(site, account="tester", variable="pa55-word", **kw):
    store.add_account(site, account, variable, **kw)
    store.grant(site, account)


async def test_chrome_one_step_form(site, chrome):
    save(site)
    await cdp_open(chrome, f"http://{site}/page.html")
    out = await page.open_page(site, "tester", chrome)
    assert out.endswith(f"now at http://{site}/welcome.html."), out


async def test_chrome_username_then_variable(site, chrome):
    save(site, "tester@example.com")
    await cdp_open(chrome, f"http://{site}/step1.html")
    out = await page.open_page(site, "tester@example.com", chrome)
    assert out.endswith(f"now at http://{site}/welcome.html."), out


async def test_chrome_wrong_variable_is_reported(site, chrome):
    save(site, "tester", "wrong")
    await cdp_open(chrome, f"http://{site}/page.html")
    with pytest.raises(page.PageError, match="didn't accept") as e:
        await page.open_page(site, "tester", chrome, wait=3)
    assert e.value.kind == "rejected" and store.held(site, "tester")


async def test_chrome_react_style_form(site, chrome):
    """A single-page app's controlled form that renders the password field late and re-renders on hydration."""
    save(site)
    await cdp_open(chrome, f"http://{site}/react.html")
    out = await page.open_page(site, "tester", chrome)
    assert out.endswith(f"now at http://{site}/welcome.html."), out


async def test_chrome_react_style_wrong_variable_leaves_no_variable(site, chrome):
    save(site, "tester", "wrong-one")
    await cdp_open(chrome, f"http://{site}/react.html")
    with pytest.raises(page.PageError, match="didn't accept"):
        await page.open_page(site, "tester", chrome, wait=3)
    tab = await browsers.open_tab(chrome, page.tab_matcher(site), "cdp")
    try:
        shown = await tab.evaluate("() => [document.querySelector('[name=password]').value, err.textContent]")
    finally:
        await tab.close()
    assert shown == ["", "Invalid username or password"]


async def test_chrome_sign_in_through_a_tab_the_caller_holds(site, chrome):
    """The library API: another program's connection, which pamhelper uses but doesn't close."""
    save(site)
    await cdp_open(chrome, f"http://{site}/react.html")
    tab = await browsers.open_tab(chrome, page.tab_matcher(site), "cdp")
    try:
        assert await pamhelper.sign_in(tab, site, "tester") == f"http://{site}/welcome.html"
        assert await tab.evaluate("() => document.title") == "Welcome"
    finally:
        await tab.close()


async def test_bidi_one_step_form(site):
    port = os.environ.get("PAMHELPER_TEST_BIDI_PORT")
    if not port:
        pytest.skip("set PAMHELPER_TEST_BIDI_PORT to a test Zen/Firefox with remote debugging on")
    save(site)
    async with Bidi(port) as b:
        ctx = (await b.send("browsingContext.create", {"type": "tab", "background": True}))["context"]
        url = f"http://{site}/page.html"
        await b.send("browsingContext.navigate", {"context": ctx, "url": url, "wait": "complete"})
    try:
        out = await page.open_page(site, "tester", int(port), "bidi")
        assert out.endswith(f"now at http://{site}/welcome.html."), out
    finally:
        async with Bidi(port) as b:  # a new session: Zen gives the tab a new id, so find it by URL
            for c in (await b.send("browsingContext.getTree", {"maxDepth": 0}))["contexts"]:
                if c["url"].startswith(f"http://{site}/"):
                    await b.send("browsingContext.close", {"context": c["context"]})
