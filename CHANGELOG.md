## 0.1.1 — 2026-12-15

- Added a runnable example that lists the models available on your ChatGPT plan.
- Expanded the integration and troubleshooting guides.
- Added PyPI classifiers, keywords, and links to documentation, contributing, and security reporting.

## 0.1.0 — 2026-12-15

First public release of ChatGPT Connect for local, open-source Python applications.

- Register an installation and sign in with ChatGPT using a loopback redirect and PKCE.
- Verify the redirect, issuer signature, audience, expiry, nonce and account identity before saving credentials.
- Share token rotation across concurrent SDK requests and model discovery.
- List visible plan models and distinguish sign-in failures, usage limits, eligibility restrictions and temporary outages.
- Use the OpenAI async SDK with an application-owned HTTP client and credential store.

Requires Python 3.14 or newer. [Installation and usage](https://github.com/ragnarok22/chatgpt-connect/blob/v0.1.0/README.md)
