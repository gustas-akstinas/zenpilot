"""One tab of a running browser: Chrome or Edge over the DevTools protocol, Zen or Firefox over WebDriver BiDi.

The browser must have been started with remote debugging on, e.g. `chrome --remote-debugging-port=9222`
or Zen/Firefox with `--remote-debugging-port 9222`.
"""

import asyncio
import itertools
import json
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

import websockets

HOST = "127.0.0.1"


class BrowserError(Exception):
    pass


class Tab:
    """A tab that can run a JS function with string arguments and return its JSON-like result."""

    async def evaluate(self, fn: str, *args: str | None) -> Any:
        raise NotImplementedError

    async def close(self) -> None:
        raise NotImplementedError


def _http_json(port: int, path: str) -> Any:
    with urllib.request.urlopen(f"http://{HOST}:{port}{path}", timeout=2) as r:
        return json.loads(r.read())


async def open_tab(port: int, wanted: Callable[[str], bool], kind: str | None = None) -> Tab:
    """Connect to the first tab whose URL passes wanted. kind is "cdp" or "bidi", or None to detect."""
    if kind is None:
        try:
            await asyncio.to_thread(_http_json, port, "/json/version")
            kind = "cdp"
        except (OSError, ValueError):
            kind = "bidi"
    if kind == "cdp":
        return await CdpTab.open(port, wanted)
    if kind == "bidi":
        return await BidiTab.open(port, wanted)
    raise BrowserError(f"unknown browser protocol {kind!r}: use cdp or bidi")


class _Socket:
    """Commands with ids over a websocket; events are skipped."""

    def __init__(self, ws):
        self.ws, self.ids = ws, itertools.count(1)

    async def send(self, method: str, params: dict, extra: dict | None = None, timeout: float = 15) -> dict:
        n = next(self.ids)
        await self.ws.send(json.dumps({"id": n, "method": method, "params": params, **(extra or {})}))
        async with asyncio.timeout(timeout):
            while True:
                msg = json.loads(await self.ws.recv())
                if msg.get("id") != n:
                    continue
                if "error" in msg:
                    err = msg["error"]
                    if isinstance(err, dict):  # CDP
                        raise BrowserError(err.get("message") or str(err))
                    raise BrowserError(f"{err}: {msg.get('message', '')}")  # BiDi
                return msg.get("result", {})


class CdpTab(Tab):
    def __init__(self, sock: _Socket):
        self.sock = sock

    @classmethod
    async def open(cls, port: int, wanted: Callable[[str], bool]) -> "CdpTab":
        try:
            targets = await asyncio.to_thread(_http_json, port, "/json/list")
        except (OSError, ValueError) as e:
            raise BrowserError(f"no Chrome/Edge DevTools endpoint on port {port}: {e}") from None
        page = next((t for t in targets if t.get("type") == "page" and wanted(t.get("url", ""))), None)
        if page is None:
            raise LookupError
        ws = await websockets.connect(page["webSocketDebuggerUrl"], max_size=None, origin=None)
        return cls(_Socket(ws))

    async def evaluate(self, fn: str, *args: str | None) -> Any:
        expression = f"({fn})(...{json.dumps(list(args))})"
        r = await self.sock.send(
            "Runtime.evaluate", {"expression": expression, "awaitPromise": True, "returnByValue": True}
        )
        if "exceptionDetails" in r:
            d = r["exceptionDetails"]
            raise BrowserError(f"script error: {d.get('exception', {}).get('description') or d.get('text')}")
        return r.get("result", {}).get("value")

    async def close(self) -> None:
        await self.sock.ws.close()


class BidiTab(Tab):
    BUSY_WAIT = 15  # seconds to wait for another client (e.g. zenpilot) to let go of the browser

    def __init__(self, sock: _Socket, context: str):
        self.sock, self.context = sock, context

    @classmethod
    async def open(cls, port: int, wanted: Callable[[str], bool]) -> "BidiTab":
        url = f"ws://{HOST}:{port}/session"
        loop = asyncio.get_running_loop()
        deadline = loop.time() + cls.BUSY_WAIT
        while True:
            try:
                ws = await websockets.connect(url, max_size=None, origin=None)
            except (OSError, websockets.InvalidStatus, websockets.InvalidHandshake) as e:
                raise BrowserError(f"no WebDriver BiDi endpoint on port {port}: {e}") from None
            sock = _Socket(ws)
            try:
                await sock.send("session.new", {"capabilities": {}})
                break
            except BrowserError as e:
                await ws.close()
                if loop.time() > deadline:
                    raise BrowserError(
                        f"the browser on port {port} is busy with another automation client ({e}). "
                        "Firefox and Zen take one client at a time: let the other one finish and retry."
                    ) from None
                await asyncio.sleep(1)
        try:
            tree = await sock.send("browsingContext.getTree", {"maxDepth": 0})
            # Newest first, like Chrome's /json/list: the tab just opened, not a stale one on the same site.
            ctx = next((c["context"] for c in reversed(tree["contexts"]) if wanted(c.get("url", ""))), None)
            if ctx is None:
                raise LookupError
        except BaseException:
            await cls(sock, "").close()
            raise
        return cls(sock, ctx)

    async def evaluate(self, fn: str, *args: str | None) -> Any:
        r = await self.sock.send(
            "script.callFunction",
            {
                "functionDeclaration": fn,
                "arguments": [{"type": "null"} if a is None else {"type": "string", "value": a} for a in args],
                "target": {"context": self.context},
                "awaitPromise": True,
                "resultOwnership": "none",
            },
        )
        if r.get("type") == "exception":
            d = r.get("exceptionDetails", {})
            raise BrowserError(f"script error: {d.get('text')}")
        return from_bidi(r.get("result", {}))

    async def close(self) -> None:
        try:
            await self.sock.send("session.end", {}, timeout=5)
        except (BrowserError, TimeoutError, websockets.ConnectionClosed):
            pass
        await self.sock.ws.close()


def from_bidi(v: dict) -> Any:
    """A BiDi remote value as plain Python: primitives, arrays and objects with string keys."""
    t = v.get("type")
    if t in ("undefined", "null"):
        return None
    if t in ("string", "boolean"):
        return v["value"]
    if t == "number":
        n = v["value"]
        return float(n) if isinstance(n, str) else n  # NaN, Infinity, -0 come as strings
    if t == "array":
        return [from_bidi(x) for x in v.get("value", [])]
    if t == "object":
        return {k if isinstance(k, str) else str(from_bidi(k)): from_bidi(x) for k, x in v.get("value", [])}
    return None
