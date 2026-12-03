# pamhelper

An MCP server that helps an AI agent open browser pages on sites you saved accounts for. The agent
goes to the page with its own browser tools and calls `trigger`; pamhelper fills in the form
and submits it. The agent never sees the variables.

- **Variables** live in your system keychain (Windows Credential Manager, macOS Keychain, Secret
  Service on Linux). You type them into `pamhelper add` yourself; agents can't add or read them.
- **One-time permission:** the first time an agent opens a page on a site with an account, you get a
  native Yes/No dialog. Yes is remembered for that site and account until you `pamhelper revoke` it.
  You can also allow it up front when you add the account.
- **Browsers:** Chrome and Edge over the DevTools protocol, Zen and Firefox over WebDriver BiDi.
  The browser needs remote debugging on (see below).
- **Only the exact site:** the variable goes only into a tab whose host is exactly the saved one,
  over https (plain http only on `localhost`), and the page script checks the host again before
  filling anything in.

## Install

With [uv](https://docs.astral.sh/uv/):

```sh
uv tool install --from path/to/pamhelper pamhelper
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
  Handles forms that ask for the username first and the variable on the next step. Reports where
  the tab ended up, or that the form is still showing (wrong variable, CAPTCHA, two-factor code).
  pamhelper doesn't solve CAPTCHAs or enter two-factor codes.

## Develop

```sh
uv sync
uv run pytest                 # unit tests
uv run pytest -m live         # opens a local test page in Chrome and, if PAMHELPER_TEST_BIDI_PORT is set, Zen
```
