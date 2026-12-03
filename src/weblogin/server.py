"""The MCP server: list_accounts and sign_in."""

import os

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import browsers, login, store

INSTRUCTIONS = """\
Signs the browser in to sites the user saved accounts for. You never see or type the password.
Open the site's sign-in page in the browser first (with your own browser tools), then call sign_in.
The first sign-in with an account shows the user a dialog; if they decline, ask them, don't retry.
Afterwards, check the page yourself to confirm you're signed in as the right user."""

mcp = MCPServer("weblogin", instructions=INSTRUCTIONS)
_port = int(os.environ.get("WEBLOGIN_PORT", "9222"))
_kind = os.environ.get("WEBLOGIN_PROTOCOL") or None


def configure(port: int | None = None, protocol: str | None = None) -> None:
    global _port, _kind
    if port:
        _port = port
    if protocol:
        _kind = protocol


@mcp.tool(structured_output=False)
def list_accounts() -> str:
    """The sites and accounts the user saved for sign-in, and whether each was allowed yet. No passwords."""
    rows = store.accounts()
    if not rows:
        return "No accounts saved. The user adds one in a terminal with: weblogin add <site> <account>"
    lines = [
        f"- {site}: {account}" + ("" if ok else " (the user is asked on first use)") for site, account, _, ok in rows
    ]
    return "Saved accounts:\n" + "\n".join(lines)


@mcp.tool(structured_output=False)
async def sign_in(site: str, account: str, port: int | None = None) -> str:
    """Fill in and submit the sign-in form in the browser tab that is open on site, as account.

    site: the host, like pam.example.com, or a URL on it. account: an account name from list_accounts.
    port: the browser's remote debugging port, if not the configured one.
    """
    try:
        return await login.sign_in(site, account, port or _port, _kind)
    except (login.LoginError, browsers.BrowserError, ValueError) as e:
        raise ToolError(str(e)) from None
    except TimeoutError:
        raise ToolError("The browser didn't answer in time.") from None


def serve() -> None:
    mcp.run("stdio")
