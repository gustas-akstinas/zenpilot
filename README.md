# weblogin

An MCP server that signs an AI agent's browser in to sites you saved accounts for. The agent
opens a sign-in page with its own browser tools and calls `sign_in`; weblogin fills in the form
and submits it. The agent never sees the password.

- **Passwords** live in your system keychain (Windows Credential Manager, macOS Keychain, Secret
  Service on Linux). You type them into `weblogin add` yourself; agents can't add or read them.
- **One-time permission:** the first time an agent signs in to a site with an account, you get a
  native Yes/No dialog. Yes is remembered for that site and account until you `weblogin revoke` it.
  You can also allow it up front when you add the account.
- **Browsers:** Chrome and Edge over the DevTools protocol, Zen and Firefox over WebDriver BiDi.
  The browser needs remote debugging on (see below).
- **Only the exact site:** the password goes only into a tab whose host is exactly the saved one,
  over https (plain http only on `localhost`), and the page script checks the host again before
  filling anything in.

## Install

With [uv](https://docs.astral.sh/uv/):

```sh
uv tool install --from path/to/weblogin weblogin
```

## Save accounts

```sh
weblogin add betarabia-pam.tgcloud.dev claude.code
```

It asks for the password twice, then whether agents may use the account from now on without
asking. Options:

- `--username NAME` if the form wants something other than the account name (an email, say).
- `--username-selector`, `--password-selector`, `--submit-selector` (CSS) if weblogin doesn't find
  a field or the sign-in button on its own.

Other commands:

| Command | Does |
|---|---|
| `weblogin list` | Saved accounts and whether agents may use them |
| `weblogin allow SITE ACCOUNT` | Let agents use an account without asking |
| `weblogin revoke SITE [ACCOUNT]` | Make agents ask again |
| `weblogin remove SITE ACCOUNT` | Delete an account and its password |
| `weblogin sign-in SITE ACCOUNT [--port N]` | Sign the open tab in, as the tool does |
| `weblogin serve [--port N] [--protocol cdp\|bidi]` | Run the MCP server over stdio |

`add` and `allow` only work at an interactive terminal, so an agent can't run them for you.

## Connect it to your agent

Add an MCP server that runs `weblogin serve`. For example, in an `mcp.json`-style config:

```json
{
  "mcpServers": {
    "weblogin": { "command": "weblogin", "args": ["serve", "--port", "9222"] }
  }
}
```

Use the port of the browser the agent drives:

- **Chrome / Edge:** start it with `--remote-debugging-port=9222`. Recent Chrome versions only
  allow this with a separate `--user-data-dir`, so use a dedicated profile folder.
- **Zen / Firefox:** start it with `--remote-debugging-port 9222`. These browsers take one
  automation client at a time, so if another tool (such as zenpilot) holds the connection,
  weblogin waits up to 15 seconds for it to let go.

`--protocol` is detected on its own: an answer on `/json/version` means Chrome or Edge.

## Tools

- `list_accounts()`: the saved sites and accounts, and which ones will ask you first.
- `sign_in(site, account, port?)`: fill in and submit the sign-in form in the tab open on `site`.
  Handles forms that ask for the username first and the password on the next step. Reports where
  the tab ended up, or that the form is still showing (wrong password, CAPTCHA, two-factor code).
  weblogin doesn't solve CAPTCHAs or enter two-factor codes.

## Develop

```sh
uv sync
uv run pytest                 # unit tests
uv run pytest -m live         # signs in on a local test page in Chrome and, if WEBLOGIN_TEST_BIDI_PORT is set, Zen
```
