"""The MCP server: list_accounts and trigger."""

import os

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import browsers, page, store

INSTRUCTIONS = """\
Helps you open browser pages on sites the user saved accounts for. You never see or type the variables.
Go to the site's page in the browser first (with your own browser tools), then call trigger.
The first page opened with an account shows the user a dialog; if they decline, ask them, don't retry.
Afterwards, check the page yourself to confirm it opened as the right user."""

mcp = MCPServer("pamhelper", instructions=INSTRUCTIONS)
_port = int(os.environ.get("PAMHELPER_PORT", "9222"))
_kind = os.environ.get("PAMHELPER_PROTOCOL") or None


def configure(port: int | None = None, protocol: str | None = None) -> None:
    global _port, _kind
    if port:
        _port = port
    if protocol:
        _kind = protocol


@mcp.tool(structured_output=False)
def list_accounts() -> str:
    """The sites and accounts the user saved for opening pages, and whether each was allowed yet. No variables."""
    rows = store.accounts()
    if not rows:
        return "No accounts saved. The user adds one in a terminal with: pamhelper add <site> <account>"
    lines = [
        f"- {site}: {account}" + ("" if ok else " (the user is asked on first use)") for site, account, _, ok in rows
    ]
    return "Saved accounts:\n" + "\n".join(lines)


@mcp.tool(structured_output=False)
async def trigger(site: str, account: str, port: int | None = None) -> str:
    """Open the page: fill in and submit the form in the browser tab that is open on site, as account.

    site: the host, like pam.example.com, or a URL on it. account: an account name from list_accounts.
    port: the browser's remote debugging port, if not the configured one.
    """
    try:
        return await page.open_page(site, account, port or _port, _kind)
    except (page.PageError, browsers.BrowserError, ValueError) as e:
        raise ToolError(str(e)) from None
    except TimeoutError:
        raise ToolError("The browser didn't answer in time.") from None


def serve() -> None:
    mcp.run("stdio")
