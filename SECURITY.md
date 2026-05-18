# Security Policy

## Reporting a vulnerability

If you discover a security issue, please open a **private** report via GitHub Security Advisories (preferred) or contact the repository owner directly. Do not open a public issue with exploit details.

## Secrets

- Never commit `.env`, API keys, or broker credentials.
- If a key was exposed in a commit or issue, **rotate it immediately** at the provider (e.g. OpenAI) and notify the maintainer.
- The API reads `OPENAI_API_KEY` from the environment only; it is optional for core backtesting features.

## Supported versions

Security fixes are applied on the default branch (`main`). Use the latest commit when deploying.
