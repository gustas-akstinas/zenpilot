"""Sign in on local test pages in a real browser, with made-up credentials.

Chrome or Edge is started headless on a throwaway profile. Zen/Firefox runs only if
WEBLOGIN_TEST_BIDI_PORT names a test browser that's already running with remote debugging on.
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

from weblogin import login, store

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
    profile = tempfile.mkdtemp(prefix="weblogin-test-")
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


def save(site, account="tester", password="pa55-word", **kw):
    store.add_account(site, account, password, **kw)
    store.grant(site, account)


async def test_chrome_one_step_form(site, chrome):
    save(site)
    await cdp_open(chrome, f"http://{site}/login.html")
    out = await login.sign_in(site, "tester", chrome)
    assert out.endswith(f"now at http://{site}/welcome.html."), out


async def test_chrome_username_then_password(site, chrome):
    save(site, "tester@example.com")
    await cdp_open(chrome, f"http://{site}/step1.html")
    out = await login.sign_in(site, "tester@example.com", chrome)
    assert out.endswith(f"now at http://{site}/welcome.html."), out


async def test_chrome_wrong_password_is_reported(site, chrome):
    save(site, "tester", "wrong")
    await cdp_open(chrome, f"http://{site}/login.html")
    out = await login.sign_in(site, "tester", chrome, wait=3)
    assert "the form is still showing" in out, out


async def test_bidi_one_step_form(site):
    port = os.environ.get("WEBLOGIN_TEST_BIDI_PORT")
    if not port:
        pytest.skip("set WEBLOGIN_TEST_BIDI_PORT to a test Zen/Firefox with remote debugging on")
    save(site)
    async with Bidi(port) as b:
        ctx = (await b.send("browsingContext.create", {"type": "tab", "background": True}))["context"]
        url = f"http://{site}/login.html"
        await b.send("browsingContext.navigate", {"context": ctx, "url": url, "wait": "complete"})
    try:
        out = await login.sign_in(site, "tester", int(port), "bidi")
        assert out.endswith(f"now at http://{site}/welcome.html."), out
    finally:
        async with Bidi(port) as b:  # a new session: Zen gives the tab a new id, so find it by URL
            for c in (await b.send("browsingContext.getTree", {"maxDepth": 0}))["contexts"]:
                if c["url"].startswith(f"http://{site}/"):
                    await b.send("browsingContext.close", {"context": c["context"]})
