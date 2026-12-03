"""weblogin's command line: manage accounts and grants, and start the MCP server."""

import argparse
import asyncio
import getpass
import sys

from . import __version__, store


def _yes(question: str) -> bool:
    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")


def _need_terminal(what: str) -> None:
    """Saving passwords and allowing sign-ins are the user's: refuse when nobody is at a terminal."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        sys.exit(f"weblogin: {what} needs you at a terminal, so an agent can't do it for you.")


def cmd_add(a) -> None:
    _need_terminal("adding an account")
    site = store.site_of(a.site)
    pw = getpass.getpass(f"Password for {a.account} on {site}: ")
    if not pw or pw != getpass.getpass("Again: "):
        sys.exit("weblogin: the passwords were empty or didn't match; nothing saved.")
    selectors = {"username": a.username_selector, "password": a.password_selector, "submit": a.submit_selector}
    store.add_account(site, a.account, pw, a.username, selectors)
    print(f"Saved {a.account} for {site}. The password is in your system keychain.")
    if _yes("Allow AI agents to sign in with it from now on, without asking again?"):
        store.grant(site, a.account)
        print("Allowed.")
    else:
        print("Not allowed yet: you'll be asked on the first sign-in.")


def cmd_remove(a) -> None:
    if store.remove_account(a.site, a.account):
        print(f"Removed {a.account} for {store.site_of(a.site)}.")
    else:
        sys.exit(f"weblogin: no account {a.account} for {store.site_of(a.site)}.")


def cmd_list(a) -> None:
    rows = store.accounts()
    if not rows:
        print("No accounts. Add one with: weblogin add <site> <account>")
    for site, account, username, ok in rows:
        typed = f" (types {username})" if username != account else ""
        print(f"{site}  {account}{typed}  {'allowed' if ok else 'asks first'}")


def cmd_allow(a) -> None:
    _need_terminal("allowing sign-ins")
    if store.account(a.site, a.account) is None:
        sys.exit(f"weblogin: no account {a.account} for {store.site_of(a.site)}. Add it first.")
    if _yes(f"Allow AI agents to sign in to {store.site_of(a.site)} as {a.account} from now on?"):
        store.grant(a.site, a.account)
        print("Allowed.")


def cmd_revoke(a) -> None:
    n = store.revoke(a.site, a.account)
    print(f"Took back {n} grant{'s' * (n != 1)}. Agents will have to ask again.")


def cmd_sign_in(a) -> None:
    from . import login

    try:
        print(asyncio.run(login.sign_in(a.site, a.account, a.port, a.protocol)))
    except login.LoginError as e:
        sys.exit(f"weblogin: {e}")


def cmd_serve(a) -> None:
    from . import server

    server.configure(a.port, a.protocol)
    server.serve()


def main(argv: list[str] | None = None) -> None:
    if sys.platform == "win32" and not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="weblogin", description=__doc__)
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(required=True, metavar="command")

    def browser_args(s):
        s.add_argument("--port", type=int, default=None, help="browser's remote debugging port (default 9222)")
        s.add_argument("--protocol", choices=["cdp", "bidi"], help="cdp for Chrome/Edge, bidi for Zen/Firefox")

    s = sub.add_parser("add", help="save an account (asks for its password)")
    s.add_argument("site", help="host or URL, e.g. pam.example.com")
    s.add_argument("account", help="a name for the account, e.g. claude.code")
    s.add_argument("--username", help="what to type as the username, if not the account name")
    s.add_argument("--username-selector", help="CSS selector of the username field, if it isn't found")
    s.add_argument("--password-selector", help="CSS selector of the password field")
    s.add_argument("--submit-selector", help="CSS selector of the sign-in button")
    s.set_defaults(fn=cmd_add)

    s = sub.add_parser("remove", help="delete an account and its password")
    s.add_argument("site")
    s.add_argument("account")
    s.set_defaults(fn=cmd_remove)

    sub.add_parser("list", help="saved accounts and whether agents may use them").set_defaults(fn=cmd_list)

    s = sub.add_parser("allow", help="let agents sign in with an account without asking")
    s.add_argument("site")
    s.add_argument("account")
    s.set_defaults(fn=cmd_allow)

    s = sub.add_parser("revoke", help="make agents ask again, for one account or a whole site")
    s.add_argument("site")
    s.add_argument("account", nargs="?")
    s.set_defaults(fn=cmd_revoke)

    s = sub.add_parser("sign-in", help="sign the tab open on site in, as the MCP tool does")
    s.add_argument("site")
    s.add_argument("account")
    browser_args(s)
    s.set_defaults(fn=cmd_sign_in)

    s = sub.add_parser("serve", help="run the MCP server over stdio")
    browser_args(s)
    s.set_defaults(fn=cmd_serve)

    a = p.parse_args(argv)
    if getattr(a, "port", 1) is None and a.fn is cmd_sign_in:
        a.port = 9222
    a.fn(a)


if __name__ == "__main__":
    main()
