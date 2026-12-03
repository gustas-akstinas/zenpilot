"""Open a browser page: fill in and submit the form in a tab that is already on the site.

The variable goes from the keychain straight into the page; nothing returned contains it.
"""

import asyncio
from collections.abc import Callable
from urllib.parse import urlsplit

from . import browsers, confirm, store

# Finds the form's fields. Defines vis, pick, field, user, form for the code after it.
_FIND = r"""
  const vis = (e) => !!e && !e.disabled && !e.readOnly &&
    (e.checkVisibility ? e.checkVisibility({visibilityProperty: true}) : e.offsetParent !== null);
  const pick = (sel) => { if (!sel) return null; const e = document.querySelector(sel); return vis(e) ? e : null; };
  const field = pick(varSel) || [...document.querySelectorAll("input[type=password]")].find(vis) || null;
  const scope = (field && field.form) || document;
  const before = (e) => !field || !!(e.compareDocumentPosition(field) & Node.DOCUMENT_POSITION_FOLLOWING);
  const texts = [...scope.querySelectorAll("input")]
    .filter((e) => vis(e) && ["text", "email", "tel"].includes(e.type) && before(e));
  const hint = (e) => `${e.name} ${e.id} ${e.placeholder || ""} ${e.getAttribute("aria-label") || ""}`;
  const user = pick(userSel) || texts.find((e) => /username|email/.test(e.autocomplete || "")) ||
    texts.filter((e) => /user|login|mail|account|name/i.test(hint(e))).pop() || (field && texts.pop()) || null;
  const form = (field || user) ? (field || user).form : null;
"""

STATE_JS = f"""(userSel, varSel) => {{{_FIND}
  return {{host: location.host, protocol: location.protocol, path: location.origin + location.pathname,
    user: !!user, field: !!field}};
}}"""

FILL_JS = f"""(site, username, value, userSel, varSel, submitSel) => {{{_FIND}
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
  if (field && value !== null) {{ set(field, value); filled.push("variable"); }}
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
  const target = field || user;
  setTimeout(() => {{
    if (button) button.click();
    else if (form) form.requestSubmit();
    else for (const type of ["keydown", "keypress", "keyup"])
      target.dispatchEvent(new KeyboardEvent(type, {{key: "Enter", code: "Enter", keyCode: 13, bubbles: true}}));
  }}, 100);
  return {{filled, submit: button ? "button" : form ? "form" : "enter"}};
}}"""


class PageError(Exception):
    pass


def tab_matcher(site: str) -> Callable[[str], bool]:
    """Whether a tab's URL is on site, over https (or http on this computer)."""

    def wanted(url: str) -> bool:
        u = urlsplit(url)
        netloc = u.netloc.lower().removesuffix(":443")
        return netloc == site and (u.scheme == "https" or (u.scheme == "http" and store.is_local(site)))

    return wanted


async def open_page(
    site: str,
    account: str,
    port: int,
    kind: str | None = None,
    ask: Callable[[str, str], bool] = confirm.ask,
    wait: float = 10,
) -> str:
    """Open the browser's page on site as account. Returns what happened, for the agent."""
    site = store.site_of(site)
    entry = store.account(site, account)
    if entry is None:
        known = [a for s, a, _, _ in store.accounts() if s == site]
        raise PageError(
            f"No saved account '{account}' for {site}"
            + (f" (saved: {', '.join(known)})" if known else "")
            + f". The user adds it in a terminal with: pamhelper add {site} {account}"
        )
    if not store.granted(site, account):
        if not await asyncio.to_thread(ask, site, account):
            raise PageError(
                f"The user didn't allow opening the page on {site} as {account}. Don't retry: ask the user what to do."
            )
        store.grant(site, account)
    variable = store.variable(site, account)
    if variable is None:
        raise PageError(f"The variable for {account} on {site} is missing. The user re-adds it with pamhelper add.")
    try:
        tab = await browsers.open_tab(port, tab_matcher(site), kind)
    except LookupError:
        raise PageError(
            f"No tab is open on {site} (https). Open the page in the browser first, then call this again."
        ) from None
    try:
        return await _fill(tab, site, account, entry, variable, wait)
    finally:
        await tab.close()


async def _state(tab: browsers.Tab, sels: dict) -> dict | None:
    try:
        return await tab.evaluate(STATE_JS, sels.get("username"), sels.get("variable"))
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


async def _fill(tab: browsers.Tab, site: str, account: str, entry: dict, variable: str, wait: float) -> str:
    sels = entry.get("selectors", {})
    username = entry.get("username", account)
    state = await _poll(tab, sels, lambda s: s["user"] or s["field"], wait / 2)
    if state is None:
        raise PageError(f"No form found on the {site} tab. Open the page, then call this again.")
    if state["host"] != site:
        raise PageError(f"The tab left {site}; nothing was filled in.")
    start = state["path"]

    async def fill(user: str | None, val: str | None) -> dict:
        r = await tab.evaluate(FILL_JS, site, user, val, sels.get("username"), sels.get("variable"), sels.get("submit"))
        if r.get("error") == "host":
            raise PageError(f"The tab left {site}; nothing was filled in.")
        if r.get("error"):
            raise PageError(f"Couldn't find the form fields on {site}.")
        return r

    if state["field"]:
        await fill(username if state["user"] else None, variable)
    else:  # username first, variable on the next step
        await fill(username, None)
        state = await _poll(tab, sels, lambda s: s["field"] and s["host"] == site, wait)
        if state is None:
            return (
                f"Submitted the username for {account} on {site}, but no variable field followed within {wait:g}s. "
                "Look at the page: it may want something else (a code, a choice of account)."
            )
        start = state["path"]
        await fill(None, variable)
    await asyncio.sleep(0.3)
    after = await _poll(tab, sels, lambda s: not s["field"] or s["path"] != start, wait)
    if after is None:
        return (
            f"Submitted the form on {site} as {account}, but the form is still showing after {wait:g}s. "
            "Look at the page for an error, such as a wrong variable or a CAPTCHA, and tell the user."
        )
    return f"Opened the page on {site} as {account}, as far as the page shows. The tab is now at {after['path']}."
