# Contributing to chatgpt-connect

Please read the [code of conduct](CODE_OF_CONDUCT.md) before participating.

## Report a bug or suggest a feature

Search [existing issues](https://github.com/ragnarok22/chatgpt-connect/issues)
first. If you don't find a match, [open an issue](https://github.com/ragnarok22/chatgpt-connect/issues/new/choose)
using the bug report or feature request form. For changes to the public API,
include a short example of how you would use it.

Report vulnerabilities privately using the [security policy](SECURITY.md).
Remove tokens, cookies, OAuth codes, and personal data from examples and logs.

## Work on a change

1. Fork the repository and clone your fork.
2. Install [uv](https://docs.astral.sh/uv/getting-started/installation/).
   The project requires Python 3.14 or later.
3. From the repository root, create a branch, install dependencies, and run the tests:

   ```sh
   git switch -c my-change
   uv sync --locked
   uv run pytest
   ```

The package lives in `src/chatgpt_connect/` and the tests in `tests/`.
See [Development](README.md#development) for formatting, linting, type checking,
and build commands.

## Submit a pull request

Keep the change focused and target `main`. Describe the problem, link any
related issue, and explain how you verified the result. For bug fixes, include
a regression test when practical. Update the README if usage changes.
