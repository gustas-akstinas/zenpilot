"""Open a browser page: fill in and submit the form in a tab that is already on the site.

The variable goes from the keychain straight into the page; nothing returned contains it.

sign_in() works on any Tab, so a program that already holds the browser's connection (zenpilot,
say) can pass its own tab, and pamhelper never opens a connection of its own. open_page() does the
same in a tab pamhelper connects to itself.
"""

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

from . import browsers, confirm, store

# Finds the form's fields. Defines shown, vis, pick, field, user, form for the code after it.
# A password field may stay read-only until it's focused (a trick against autofill), so field allows that.
_FIND = r"""
  const shown = (e) => !!e &&
    (e.checkVisibility ? e.checkVisibility({visibilityProperty: true}) : e.offsetParent !== null);
  const vis = (e) => shown(e) && !e.disabled;
  const editable = (e) => vis(e) && !e.readOnly;
  const pick = (sel) => { if (!sel) return null; const e = document.querySelector(sel); return vis(e) ? e : null; };
  const field = pick(varSel) || [...document.querySelectorAll("input[type=password]")].find(vis) || null;
  const scope = (field && field.form) || document;
  const before = (e) => !field || !!(e.compareDocumentPosition(field) & Node.DOCUMENT_POSITION_FOLLOWING);
  const texts = [...scope.querySelectorAll("input")]
    .filter((e) => editable(e) && ["text", "email", "tel"].includes(e.type) && before(e));
  const hint = (e) => `${e.name} ${e.id} ${e.placeholder || ""} ${e.getAttribute("aria-label") || ""}`;
  const user = pick(userSel) || texts.find((e) => /username|email/.test(e.autocomplete || "")) ||
    texts.filter((e) => /user|login|mail|account|name/i.test(hint(e))).pop() || (field && texts.pop()) || null;
  const form = (field || user) ? (field || user).form : null;
"""

# Words of a page saying a sign-in failed, counted before and after submitting.
_ERRORS = (
    r"/\b(invalid|incorrect|wrong|unknown user|not recogni[sz]ed|(does not|doesn't|do not|don't) match"
    r"|failed|locked|too many attempts)\b/gi"
)

STATE_JS = f"""(userSel, varSel) => {{{_FIND}
  const sig = [!!user, !!field, [...document.querySelectorAll("input")].filter(vis).length].join("/");
  const captcha = [...document.querySelectorAll(
    'iframe[src*="captcha" i], iframe[src*="turnstile"], .g-recaptcha, .h-captcha, .cf-turnstile')].some(shown);
  const body = (document.body && document.body.innerText) || "";
  const code = [...document.querySelectorAll('input[autocomplete="one-time-code"]')].some(vis) ||
    (!field && /two-factor|2fa|verification code|authenticat\\w* code|one-time (pass)?code|security code/i.test(body));
  return {{host: location.host, protocol: location.protocol, path: location.origin + location.pathname,
    user: !!user, field: !!field, sig, ready: document.readyState === "complete",
    captcha, code, errors: (body.match({_ERRORS}) || []).length}};
}}"""

# Sets the fields so frameworks see it. React keeps its own copy of an input's value and ignores an
# input event when the DOM value matches that copy: the prototype's setter goes around React's own,
# and resetting React's tracker makes sure the new value counts as a change.
FILL_JS = f"""(site, username, value, userSel, varSel) => {{{_FIND}
  if (location.host !== site) return {{error: "host"}};
  const native = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
  const set = (el, v) => {{
    el.focus();
    if (el.readOnly) el.removeAttribute("readonly");
    if (el._valueTracker) el._valueTracker.setValue(v ? "" : " ");
    native.call(el, v);
    el.dispatchEvent(new InputEvent("input", {{bubbles: true, composed: true, inputType: "insertText"}}));
    el.dispatchEvent(new Event("change", {{bubbles: true}}));
    el.blur();
  }};
  const filled = [];
  if (user && username !== null) {{ set(user, username); filled.push("username"); }}
  if (field && value !== null) {{ set(field, value); filled.push("variable"); }}
  if (!filled.length) return {{error: "fields"}};
  return {{filled}};
}}"""

# Whether the fields, found afresh, still hold what was filled in: a page that re-rendered its form
# may have replaced or emptied them. Returns only true or false, never a value.
CHECK_JS = f"""(username, value, userSel, varSel) => {{{_FIND}
  return {{user: username === null || (!!user && user.value === username),
    field: value === null || (!!field && field.value === value)}};
}}"""

SUBMIT_JS = f"""(site, userSel, varSel, submitSel) => {{{_FIND}
  if (location.host !== site) return {{error: "host"}};
  const words = /log ?in|sign ?in|next|continue|submit|enter/i;
  const not = /sign ?up|register|forgot|reset|create/i;
  const label = (b) => (b.innerText || b.value || b.getAttribute("aria-label") || "").trim();
  const buttons = (root) => [...root.querySelectorAll(
    "button, input[type=submit], input[type=button], [role=button]")].filter(shown);
  const ok = (b) => words.test(label(b)) && !not.test(label(b));
  const chosen = (submitSel && document.querySelector(submitSel)) ||
    (form && (buttons(form).find((b) => b.type === "submit" && !not.test(label(b))) || buttons(form).find(ok))) ||
    buttons(document).find(ok) || null;
  if (chosen && (chosen.disabled || chosen.getAttribute("aria-disabled") === "true")) return {{wait: true}};
  const target = field || user;
  if (!chosen && !form && !target) return {{error: "fields"}};
  setTimeout(() => {{
    if (chosen) chosen.click();
    else if (form) form.requestSubmit();
    else for (const type of ["keydown", "keypress", "keyup"])
      target.dispatchEvent(new KeyboardEvent(type, {{key: "Enter", code: "Enter", keyCode: 13, bubbles: true}}));
  }}, 0);
  return {{submit: chosen ? "button" : form ? "form" : "enter"}};
}}"""

# Empties the variable field, so nothing is left behind in a form that wasn't sent or wasn't accepted.
CLEAR_JS = f"""(userSel, varSel) => {{{_FIND}
  if (!field) return false;
  if (field._valueTracker) field._valueTracker.setValue(" ");
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(field, "");
  field.dispatchEvent(new InputEvent("input", {{bubbles: true, composed: true, inputType: "deleteContentBackward"}}));
  return true;
}}"""

# A form that sends its fields in the URL (a GET form) puts the variable in the address bar.
# Takes it out of there if so, and returns only whether it was there.
LEAK_JS = """(value) => {
  const h = location.href;
  if (value.length < 4 || !(h.includes(value) || h.includes(encodeURIComponent(value)))) return false;
  history.replaceState(history.state, "", location.pathname);
  return true;
}"""

SETTLE_STEP = 0.4  # seconds between looks at the form while it renders
USERNAME_ONLY = 2.0  # how long a form with only a username field must stay so before it counts as two steps


class PageError(Exception):
    """A sign-in that didn't happen, with kind saying why. Its message never contains the variable."""

    def __init__(self, message: str, kind: str = "error"):
        super().__init__(message)
        self.kind = kind


def tab_matcher(site: str) -> Callable[[str], bool]:
    """Whether a tab's URL is on site, over https (or http on this computer)."""

    def wanted(url: str) -> bool:
        u = urlsplit(url)
        netloc = u.netloc.lower().removesuffix(":443")
        return netloc == site and (u.scheme == "https" or (u.scheme == "http" and store.is_local(site)))

    return wanted


Ask = Callable[[str, str], bool] | Callable[[str, str], Awaitable[bool]]


async def _allowed(site: str, account: str, ask: Ask) -> tuple[dict, str]:
    """The account's entry and variable, once it's saved, allowed and not held back after a failure."""
    entry = store.account(site, account)
    if entry is None:
        known = [a for s, a, _, _ in store.accounts() if s == site]
        raise PageError(
            f"No saved account '{account}' for {site}"
            + (f" (saved: {', '.join(known)})" if known else "")
            + f". The user adds it in a terminal with: pamhelper add {site} {account}",
            "account",
        )
    if minutes := store.held(site, account):
        raise PageError(
            f"The last try on {site} as {account} wasn't accepted, so pamhelper won't try again for "
            f"{minutes} more minute{'s' * (minutes != 1)}: repeated tries can lock the account. Don't retry; tell "
            f"the user. To try sooner they run pamhelper add {site} {account} (to fix the saved account) "
            f"or pamhelper allow {site} {account}.",
            "held",
        )
    if not store.granted(site, account):
        try:
            if inspect.iscoroutinefunction(ask):
                yes = await ask(site, account)
            else:
                yes = await asyncio.to_thread(ask, site, account)
        except confirm.Unavailable as e:
            raise PageError(str(e), "no-dialog") from None
        if not yes:
            raise PageError(
                f"The user didn't allow opening the page on {site} as {account}. Don't retry: ask the user what to do.",
                "declined",
            )
        store.grant(site, account)
    try:
        variable = store.variable(site, account)
    except store.KeychainError as e:
        raise PageError(str(e), "keychain") from None
    if variable is None:
        raise PageError(
            f"The variable for {account} on {site} is missing. The user re-adds it with pamhelper add.", "account"
        )
    return entry, variable


async def sign_in(tab: browsers.Tab, site: str, account: str, *, ask: Ask = confirm.ask, wait: float = 10) -> str:
    """Fill in and submit the form in tab, which is on site, as account. For programs with their own tab.

    tab is anything with pamhelper's Tab.evaluate: one of pamhelper's, or a wrapper around another
    program's browser connection; it isn't closed. Its evaluate raises browsers.BrowserError while the
    page navigates. ask, sync or async, is asked the first time an account is used (default: a native
    dialog). Submits once per form step and never retries; after a try that wasn't accepted, the
    account is held back for store.HOLD_MINUTES.

    Returns the URL (without its query) the tab ended up at. Raises PageError otherwise.
    """
    site = store.site_of(site)
    entry, variable = await _allowed(site, account, ask)
    return await _fill(tab, site, account, entry, variable, wait)


async def open_page(
    site: str,
    account: str,
    port: int,
    kind: str | None = None,
    ask: Ask = confirm.ask,
    wait: float = 10,
) -> str:
    """Open the browser's page on site as account, over pamhelper's own connection. Returns what happened."""
    site = store.site_of(site)
    entry, variable = await _allowed(site, account, ask)
    try:
        tab = await browsers.open_tab(port, tab_matcher(site), kind)
    except LookupError:
        raise PageError(
            f"No tab is open on {site} (https). Open the page in the browser first, then call this again.", "no-tab"
        ) from None
    try:
        end = await _fill(tab, site, account, entry, variable, wait)
    finally:
        await tab.close()
    return f"Opened the page on {site} as {account}, as far as the page shows. The tab is now at {end}."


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


async def _settled(tab: browsers.Tab, sels: dict, wait: float, need_field: bool = False) -> dict | None:
    """The form once it stops changing, or None if there's none after wait seconds.

    A single-page app renders its form in steps, and may replace it while it starts up: filling it
    too early fills inputs that are gone a moment later, and a password field that shows up late makes
    a one-page form look like the first of two steps. So the form must look the same twice in a row,
    and one with only a username field must stay so for USERNAME_ONLY seconds.
    """
    loop = asyncio.get_running_loop()
    end = loop.time() + wait
    last, since = None, 0.0
    while True:
        s = await _state(tab, sels)
        if s is None or not (s["field"] or (s["user"] and not need_field)):
            last = None
        elif last is None or s["sig"] != last["sig"]:
            last, since = s, loop.time()
        elif s["ready"] and (s["field"] or loop.time() - since >= USERNAME_ONLY):
            return s
        if loop.time() > end:
            return last
        await asyncio.sleep(SETTLE_STEP)


def _captcha(site: str) -> str:
    return f"The {site} page shows a CAPTCHA. pamhelper doesn't solve those: ask the user to finish signing in."


async def _fill(tab: browsers.Tab, site: str, account: str, entry: dict, variable: str, wait: float) -> str:
    sels = entry.get("selectors", {})
    us, vs, ss = sels.get("username"), sels.get("variable"), sels.get("submit")
    username = entry.get("username", account)
    state = await _settled(tab, sels, wait / 2)
    if state is None:
        raise PageError(f"No form found on the {site} tab. Open the sign-in page, then call this again.", "no-form")
    if state["host"] != site:
        raise PageError(f"The tab left {site}; nothing was filled in.", "host")

    async def clear() -> None:
        try:
            await tab.evaluate(CLEAR_JS, us, vs)
        except browsers.BrowserError:
            pass

    async def put(user: str | None, val: str | None) -> None:
        """Fill the fields and check they kept the values; once more if the page re-rendered them."""
        for _ in range(2):
            r = await tab.evaluate(FILL_JS, site, user, val, us, vs)
            if r.get("error") == "host":
                raise PageError(f"The tab left {site}; nothing was submitted.", "host")
            if r.get("error"):
                raise PageError(f"Couldn't find the form fields on {site}; nothing was submitted.", "fields")
            await asyncio.sleep(0.3)  # let the page re-render with the new values
            kept = await tab.evaluate(CHECK_JS, user, val, us, vs)
            if kept.get("user") and kept.get("field"):
                return
            await _settled(tab, sels, wait / 2, need_field=val is not None)
        await clear()
        raise PageError(
            f"The form on {site} didn't keep the filled-in fields, so nothing was submitted. Tell the user; "
            "the account may need selectors (pamhelper add with --username-selector and --variable-selector).",
            "not-kept",
        )

    async def submit() -> None:
        for _ in range(12):  # a button that stays disabled until the page has checked the fields
            r = await tab.evaluate(SUBMIT_JS, site, us, vs, ss)
            if r.get("error") == "host":
                raise PageError(f"The tab left {site}; nothing was submitted.", "host")
            if r.get("error"):
                raise PageError(f"Couldn't find the form on {site}; nothing was submitted.", "fields")
            if not r.get("wait"):
                return
            await asyncio.sleep(0.25)
        await clear()
        raise PageError(f"The sign-in button on {site} stayed disabled, so nothing was submitted.", "disabled")

    if state["field"]:
        await put(username if state["user"] else None, variable)
    else:  # username first, variable on the next step
        await put(username, None)
        await submit()
        state = await _settled(tab, sels, wait, need_field=True)
        if state is None or state["host"] != site:
            if (now := await _state(tab, sels)) and now["captcha"]:
                raise PageError(_captcha(site), "captcha")
            raise PageError(
                f"Submitted the username for {account} on {site}, but no variable field followed within {wait:g}s. "
                "Look at the page: it may want something else (a code, a choice of account).",
                "next-step",
            )
        await put(None, variable)
    before = await _state(tab, sels) or state
    if before["captcha"]:
        await clear()
        raise PageError(_captcha(site), "captcha")
    start, errors = before["path"], before["errors"]
    await submit()
    await asyncio.sleep(0.3)

    def outcome(s: dict) -> bool:
        return not s["field"] or s["path"] != start or s["captcha"] or s["code"] or s["errors"] > errors

    after = await _poll(tab, sels, outcome, wait)
    try:
        leaked = await tab.evaluate(LEAK_JS, variable)
    except browsers.BrowserError:
        leaked = False
    if after is None or after["field"]:
        await clear()
    if leaked:
        store.hold(site, account)
        raise PageError(
            f"The form on {site} sent the variable in the page's address, where it doesn't belong; pamhelper took "
            "it out of the address bar. Tell the user, and don't use this account on this page again.",
            "leak",
        )
    if after is None:
        store.hold(site, account)
        raise PageError(
            f"Submitted the form on {site} as {account}, but the form is still showing after {wait:g}s. "
            "Don't retry: look at the page for what it says, and tell the user.",
            "no-outcome",
        )
    if after["code"]:
        raise PageError(
            f"{site} took the variable for {account} and now asks for a two-factor code. "
            "pamhelper doesn't enter those: ask the user to finish signing in.",
            "two-factor",
        )
    if after["captcha"]:
        raise PageError(_captcha(site), "captcha")
    if after["field"] and after["path"] == start:
        store.hold(site, account)
        raise PageError(
            f"{site} didn't accept the sign-in as {account}: the page shows an error, such as a wrong username "
            "or variable. Don't retry, as repeated tries can lock the account: tell the user.",
            "rejected",
        )
    return after["path"]
