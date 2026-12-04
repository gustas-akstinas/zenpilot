# Hacking on zenpilot

```sh
git clone https://github.com/beSaif/zenpilot.git && cd zenpilot
uv sync && uv run zenpilot setup     # points Claude at your clone
uv run pytest -m "not integration"   # unit tests
uv run pytest                        # all tests, needs Zen running (zenpilot launch)
ZENPILOT_TEST_PORT=9333 uv run pytest   # against a second Zen on a test profile
scripts/live-test.sh                 # integration tests on a throwaway Zen it starts and closes
```

On Windows, run `scripts/live-test.sh` from Git Bash. Keep the test Zen's window in front while
the integration tests run: Windows doesn't let a background app take the focus, so Zen can't
select the tabs the tests open, and a covered window stops painting. Symlink tests skip unless
Developer Mode is on.

`sign_in` needs pamhelper, which isn't on PyPI: `pyproject.toml` takes it from a checkout in
`../weblogin`. `uv sync --extra pamhelper` installs it; plain `uv sync` and `uv run` take it out
again, so run the sign-in tests with `UV_NO_SYNC=1`, e.g. `UV_NO_SYNC=1 scripts/live-test.sh -k sign_in`.
Without pamhelper the unit tests still pass (they use a stand-in) and the integration test skips.
That test keeps its made-up account in a temporary folder, through `tests/pamhelper_keyring.py`,
never in your keychain.
