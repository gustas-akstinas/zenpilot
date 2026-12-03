"""Fill and submit a sign-in form in a tab that is already on the site.

The password goes from the keychain straight into the page; nothing returned contains it.
"""

import asyncio
from collections.abc import Callable
from urllib.parse import urlsplit

from . import browsers, confirm, store

# Finds the form's fields. Defines vis, pick, pass, user, form for the code after it.
_FIND = r"""
  const vis = (e) => !!e && !e.disabled && !e.readOnly &&
    (e.checkVisibility ? e.checkVisibility({visibilityProperty: true}) : e.offsetParent !== null);
  const pick = (sel) => { if (!sel) return null; const e = document.querySelector(sel); return vis(e) ? e : null; };
  const pass = pick(passSel) || [...document.querySelectorAll("input[type=password]")].find(vis) || null;
  const scope = (pass && pass.form) || document;
  const before = (e) => !pass || !!(e.compareDocumentPosition(pass) & Node.DOCUMENT_POSITION_FOLLOWING);
  const texts = [...scope.querySelectorAll("input")]
    .filter((e) => vis(e) && ["text", "email", "tel"].includes(e.type) && before(e));
  const hint = (e) => `${e.name} ${e.id} ${e.placeholder || ""} ${e.getAttribute("aria-label") || ""}`;
  const user = pick(userSel) || texts.find((e) => /username|email/.test(e.autocomplete || "")) ||
    texts.filter((e) => /user|login|mail|account|name/i.test(hint(e))).pop() || (pass && texts.pop()) || null;
  const form = (pass || user) ? (pass || user).form : null;
"""

STATE_JS = f"""(userSel, passSel) => {{{_FIND}
  return {{host: location.host, protocol: location.protocol, path: location.origin + location.pathname,
    user: !!user, pass: !!pass}};
}}"""

FILL_JS = f"""(site, username, password, userSel, passSel, submitSel) => {{{_FIND}
  if (location.host !== site) return {{error: "host"}};
  const set = (el, v) => {{
    el.focus();
    const proto = Object.getPrototypeOf(el);
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
    (Object.getOwnPropertyDescriptor(proto, "value")?.set || setter).call(el, v);
    el.dispatchEvent(new Event("input", {{bubbles: true}}));
    el.dispatchEvent(new Event("change", {{bubbles: true}}));
  }};
  const filled = [];
  if (user && username !== null) {{ set(user, username); filled.push("username"); }}
  if (pass && password !== null) {{ set(pass, password); filled.push("password"); }}
  if (!filled.length) return {{error: "fields"}};
  const words = /log ?in|sign ?in|next|continue|submit|enter/i;
  const not = /sign ?up|register|forgot|reset|create/i;
  const label = (b) => (b.innerText || b.value || b.getAttribute("aria-label") || "").trim();
  const buttons = (root) => [...root.querySelectorAll(
    "button, input[type=submit], input[type=button], [role=button]")].filter(vis);
  const ok = (b) => words.test(label(b)) && !not.test(label(b));
  const button = pick(submitSel) ||
    (form && (buttons(form).find((b) => b.type === "submit" && !not.test(label(b))) || buttons(form).find(ok))) ||
    buttons(document).find(ok) || null;
  const target = pass || user;
  setTimeout(() => {{
    if (button) button.click();
    else if (form) form.requestSubmit();
    else for (const type of ["keydown", "keypress", "keyup"])
      target.dispatchEvent(new KeyboardEvent(type, {{key: "Enter", code: "Enter", keyCode: 13, bubbles: true}}));
  }}, 100);
  return {{filled, submit: button ? "button" : form ? "form" : "enter"}};
}}"""


class LoginError(Exception):
    pass


def tab_matcher(site: str) -> Callable[[str], bool]:
    """Whether a tab's URL is on site, over https (or http on this computer)."""

    def wanted(url: str) -> bool:
        u = urlsplit(url)
        netloc = u.netloc.lower().removesuffix(":443")
        return netloc == site and (u.scheme == "https" or (u.scheme == "http" and store.is_local(site)))

    return wanted


async def sign_in(
    site: str,
    account: str,
    port: int,
    kind: str | None = None,
    ask: Callable[[str, str], bool] = confirm.ask,
    wait: float = 10,
) -> str:
    """Sign the browser's tab on site in as account. Returns what happened, for the agent."""
    site = store.site_of(site)
    entry = store.account(site, account)
    if entry is None:
        known = [a for s, a, _, _ in store.accounts() if s == site]
        raise LoginError(
            f"No saved account '{account}' for {site}"
            + (f" (saved: {', '.join(known)})" if known else "")
            + f". The user adds it in a terminal with: weblogin add {site} {account}"
        )
    if not store.granted(site, account):
        if not await asyncio.to_thread(ask, site, account):
            raise LoginError(
                f"The user didn't allow signing in to {site} as {account}. Don't retry: ask the user what to do."
            )
        store.grant(site, account)
    password = store.password(site, account)
    if password is None:
        raise LoginError(f"The password for {account} on {site} is missing. The user re-adds it with weblogin add.")
    try:
        tab = await browsers.open_tab(port, tab_matcher(site), kind)
    except LookupError:
        raise LoginError(
            f"No tab is open on {site} (https). Open its sign-in page in the browser first, then call this again."
        ) from None
    try:
        return await _fill(tab, site, account, entry, password, wait)
    finally:
        await tab.close()


async def _state(tab: browsers.Tab, sels: dict) -> dict | None:
    try:
        return await tab.evaluate(STATE_JS, sels.get("username"), sels.get("password"))
    except browsers.BrowserError:
        return None  # navigating


async def _poll(tab: browsers.Tab, sels: dict, done: Callable[[dict], bool], wait: float) -> dict | None:
    """The tab's state once done says so, or None after wait seconds."""
    loop = asyncio.get_running_loop()
    end = loop.time() + wait
    while True:
        state = await _state(tab, sels)
        if state is not None and done(state):
            return state
        if loop.time() > end:
            return None
        await asyncio.sleep(0.25)


async def _fill(tab: browsers.Tab, site: str, account: str, entry: dict, password: str, wait: float) -> str:
    sels = entry.get("selectors", {})
    username = entry.get("username", account)
    state = await _poll(tab, sels, lambda s: s["user"] or s["pass"], wait / 2)
    if state is None:
        raise LoginError(f"No sign-in form found on the {site} tab. Open the sign-in page, then call this again.")
    if state["host"] != site:
        raise LoginError(f"The tab left {site}; nothing was filled in.")
    start = state["path"]

    async def fill(user: str | None, pw: str | None) -> dict:
        r = await tab.evaluate(FILL_JS, site, user, pw, sels.get("username"), sels.get("password"), sels.get("submit"))
        if r.get("error") == "host":
            raise LoginError(f"The tab left {site}; nothing was filled in.")
        if r.get("error"):
            raise LoginError(f"Couldn't find the sign-in fields on {site}.")
        return r

    if state["pass"]:
        await fill(username if state["user"] else None, password)
    else:  # username first, password on the next step
        await fill(username, None)
        state = await _poll(tab, sels, lambda s: s["pass"] and s["host"] == site, wait)
        if state is None:
            return (
                f"Submitted the username for {account} on {site}, but no password field followed within {wait:g}s. "
                "Look at the page: it may want something else (a code, a choice of account)."
            )
        start = state["path"]
        await fill(None, password)
    await asyncio.sleep(0.3)
    after = await _poll(tab, sels, lambda s: not s["pass"] or s["path"] != start, wait)
    if after is None:
        return (
            f"Submitted the sign-in form on {site} as {account}, but the form is still showing after {wait:g}s. "
            "Look at the page for an error, such as a wrong password or a CAPTCHA, and tell the user."
        )
    return f"Signed in to {site} as {account}, as far as the page shows. The tab is now at {after['path']}."
