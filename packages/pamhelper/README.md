# pamhelper

An MCP server that helps an AI agent open browser pages on sites you saved accounts for. The agent
goes to the page with its own browser tools and calls `trigger`; pamhelper fills in the form
and submits it. The agent never sees the variables.

- **Variables** live in your system keychain (Windows Credential Manager, macOS Keychain, Secret
  Service on Linux, such as GNOME Keyring or KWallet, running and unlocked). You type them into `pamhelper add` yourself; agents can't add or read them.
- **One-time permission:** the first time an agent opens a page on a site with an account, you get a
  native Yes/No dialog. Yes is remembered for that site and account until you `pamhelper revoke` it.
  You can also allow it up front when you add the account. On Linux the dialog needs zenity or
  kdialog; without them, use `pamhelper allow`.
- **Browsers:** Chrome and Edge over the DevTools protocol, Zen and Firefox over WebDriver BiDi.
  The browser needs remote debugging on (see below).
- **Only the exact site:** the variable goes only into a tab whose host is exactly the saved one,
  over https (plain http only on `localhost`), and the page script checks the host again before
  filling anything in.

## Install

pamhelper comes with zenpilot, from its repo (it isn't on PyPI). With [uv](https://docs.astral.sh/uv/),
this installs both the `zenpilot` and `pamhelper` commands, on Windows, macOS and Linux:

```sh
uv tool install --reinstall "git+https://github.com/gustas-akstinas/zenpilot"
```

## Save accounts

```sh
pamhelper add betarabia-pam.tgcloud.dev claude.code
```

It asks for the variable twice, then whether agents may use the account from now on without
asking. Options:

- `--username NAME` if the form wants something other than the account name (an email, say).
- `--username-selector`, `--variable-selector`, `--submit-selector` (CSS) if pamhelper doesn't find
  a field or the submit button on its own.

Other commands:

| Command | Does |
|---|---|
| `pamhelper list` | Saved accounts and whether agents may use them |
| `pamhelper allow SITE ACCOUNT` | Let agents use an account without asking |
| `pamhelper revoke SITE [ACCOUNT]` | Make agents ask again |
| `pamhelper remove SITE ACCOUNT` | Delete an account and its variable |
| `pamhelper trigger SITE ACCOUNT [--port N]` | Open the page in the open tab, as the tool does |
| `pamhelper serve [--port N] [--protocol cdp\|bidi]` | Run the MCP server over stdio |

`add` and `allow` only work at an interactive terminal, so an agent can't run them for you.

## Connect it to your agent

Add an MCP server that runs `pamhelper serve`. For example, in an `mcp.json`-style config:

```json
{
  "mcpServers": {
    "pamhelper": { "command": "pamhelper", "args": ["serve", "--port", "9222"] }
  }
}
```

Use the port of the browser the agent drives:

- **Chrome / Edge:** start it with `--remote-debugging-port=9222`. Recent Chrome versions only
  allow this with a separate `--user-data-dir`, so use a dedicated profile folder.
- **Zen / Firefox:** start it with `--remote-debugging-port 9222`. These browsers take one
  automation client at a time, so if another tool (such as zenpilot) holds the connection,
  pamhelper waits up to 15 seconds for it to let go.

`--protocol` is detected on its own: an answer on `/json/version` means Chrome or Edge.

## Tools

- `list_accounts()`: the saved sites and accounts, and which ones will ask you first.
- `trigger(site, account, port?)`: open the page: fill in and submit the form in the tab open on `site`.
  Reports where the tab ended up, or an error: wrong username or variable, CAPTCHA, two-factor code,
  no form found. pamhelper doesn't solve CAPTCHAs or enter two-factor codes.

## How the form is filled

- **One page or two steps.** pamhelper waits until the form stops changing before it decides. A
  single-page app often shows the username field a moment before the variable field, or re-renders
  the whole form while it starts up, so a form with only a username field must stay that way for 2
  seconds before pamhelper treats it as the first of two steps.
- **Framework-controlled inputs (React and others).** Values are set with the input's native setter,
  React's value tracker is reset, and `input`, `change` and `blur` events follow, so the page's own
  state takes the values. pamhelper then checks the fields still hold them. If the page threw them
  away, it fills them in once more; if they're still not kept, it **submits nothing** and reports it.
- **Read-only variable fields** that unlock on focus (a trick against autofill) are handled.
- **No retries.** Each step is submitted once. After a try the site didn't accept (an error on the
  page, or the form still showing), the account is held back for 30 minutes, so an agent calling
  again can't lock it. `pamhelper add` (fixing the saved account) or `pamhelper allow` ends that early.
- **Nothing left behind.** When the form stays on screen, the variable field is emptied again. A form
  that sends the variable in the page's address is reported, and the variable is taken out of the
  address bar.

## Use it from another program

Firefox and Zen take one automation client at a time. A program that already holds the
connection (such as zenpilot's `sign_in` tool) can let
pamhelper fill the form through its own connection instead of pamhelper opening one:

```python
from pamhelper import BrowserError, PageError, Tab, sign_in


class MyTab(Tab):
    async def evaluate(self, fn: str, *args: str | None):
        # Call the JS function fn with args in the tab's page; raise BrowserError while it navigates.
        ...


url = await sign_in(MyTab(), "pam.example.com", "claude.code", ask=my_async_or_sync_dialog)
```

`sign_in` checks the account is saved, allowed and not held back, asks the user the first time
(with `ask`, by default pamhelper's own dialog), fills in and submits the form, and returns the URL
(without its query) the tab ended up at, or raises `PageError`, whose `kind` says why. It never
closes the tab, and neither the result nor the error contains the variable.

## Develop

```sh
uv sync                                          # at the repo's root: the uv workspace
uv run pytest packages/pamhelper/tests           # unit tests
uv run pytest packages/pamhelper/tests -m live   # opens a local test page in Chrome and, if PAMHELPER_TEST_BIDI_PORT is set, Zen
```
