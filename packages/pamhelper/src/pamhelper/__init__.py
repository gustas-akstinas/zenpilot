"""Helps an AI agent open browser pages on sites the user allowed, without the agent ever seeing a variable.

For programs that hold their own browser connection (zenpilot, say), the library API is:

    from pamhelper import Tab, BrowserError, PageError, sign_in

    class MyTab(Tab):
        async def evaluate(self, fn, *args): ...  # run fn(*args) in the page, raise BrowserError while it navigates

    url = await sign_in(MyTab(...), "pam.example.com", "claude.code")

sign_in checks that the account is saved and allowed (asking the user the first time), fills in and
submits the form, and returns where the tab ended up, or raises PageError. Neither ever holds the variable.
"""

__version__ = "0.2.0"

from .browsers import BrowserError, Tab  # noqa: E402
from .page import PageError, sign_in  # noqa: E402

__all__ = ["BrowserError", "PageError", "Tab", "sign_in", "__version__"]
