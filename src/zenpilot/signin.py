"""sign_in: signs the user in to an account they saved with pamhelper, over zenpilot's own connection to Zen.

Zen takes one WebDriver BiDi session at a time and zenpilot holds it, so pamhelper (an optional
dependency: `zenpilot[pamhelper]`, from packages/pamhelper in this repo) fills in the form through
zenpilot's session instead of its own.
The saved variable goes from the system keychain into the page inside pamhelper; zenpilot only
passes pamhelper's scripts and their arguments to Zen, and never logs, returns or records them.
"""

import importlib.util
from collections.abc import Awaitable, Callable
from typing import Any

from .bidi import BiDiError
from .browser import Browser, BrowserError

INSTALL = (
    "sign_in needs pamhelper, which isn't installed alongside zenpilot. Ask the user to reinstall zenpilot "
    "with its pamhelper extra, zenpilot[pamhelper], as zenpilot's README says under Signing in with saved accounts."
)
OLD = "sign_in needs pamhelper 0.2 or later; the installed one is older. Ask the user to update it."


def available() -> bool:
    """Whether pamhelper is installed, without importing it."""
    try:
        return importlib.util.find_spec("pamhelper") is not None
    except (ImportError, ValueError):
        return False


def load():
    """pamhelper's library API, or BrowserError saying how to install it."""
    try:
        import pamhelper
    except ImportError:
        raise BrowserError(INSTALL) from None
    if not hasattr(pamhelper, "sign_in"):
        raise BrowserError(OLD)
    return pamhelper


def site_of(pamhelper, site: str) -> str:
    try:
        return pamhelper.store.site_of(site)
    except ValueError:
        raise BrowserError(f"{site!r} isn't a host or URL. Pass the site, like pam.example.com.") from None


def tab_on(pamhelper, site: str, tabs: list[dict], default: str | None) -> dict | None:
    """The tab to sign in on site: the one zenpilot used last among those on it, else the user's, else the newest."""
    on = [t for t in tabs if pamhelper.page.tab_matcher(site)(t["url"])]
    return (
        next((t for t in on if t["id"] == default), None)
        or next((t for t in on if t.get("active")), None)
        or (on[-1] if on else None)
    )


def page_tab(pamhelper, browser: Browser, context: str):
    """pamhelper's Tab over zenpilot's session: runs pamhelper's scripts in the page."""

    class PageTab(pamhelper.Tab):
        async def evaluate(self, fn: str, *args: str | None) -> Any:
            try:
                return await browser.run(context, fn, *args)
            except (BrowserError, BiDiError) as e:
                # Navigating, mostly. Only the kind of error: never anything that could echo an argument.
                kind = e.error if isinstance(e, BiDiError) else e.__class__.__name__
                raise pamhelper.BrowserError(f"the page didn't run the script ({kind})") from None

        async def close(self) -> None:
            pass  # the tab and the session are zenpilot's

    return PageTab()


async def sign_in(
    pamhelper, browser: Browser, context: str, site: str, account: str, ask: Callable[[str, str], Awaitable[bool]]
) -> str:
    """Sign in the tab, leaving nothing of the sign-in in what zenpilot records of it.

    Requests and console messages the tab logs meanwhile are dropped: the page may log what was
    typed, and its sign-in requests carry the account's tokens. Returns where the tab ended up.
    """
    mark = browser.log_mark(context)
    try:
        return await pamhelper.sign_in(page_tab(pamhelper, browser, context), site, account, ask=ask)
    finally:
        browser.forget_since(context, mark)
