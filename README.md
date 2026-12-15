# Product Tracking System

[![Tests](https://github.com/Duongtom/product-tracking-system/actions/workflows/tests.yml/badge.svg)](https://github.com/Duongtom/product-tracking-system/actions/workflows/tests.yml)

A retail monitor that watches Australian retailers for **new products** and
**restocks** that match a search term, and sends an instant alert to Telegram.
It runs on GitHub Actions on a schedule, with no server.

```
GitHub Actions (cron)  ->  JB Hi-Fi catalogue API (MCP / JSON-RPC)
                       ->  compare with last run's state (Actions cache)
                       ->  Telegram Bot API alert: NEW / BACK IN STOCK
```

## Features

- **Configurable search term** through the `SEARCH_TERM` environment variable
  (default `pokemon`); accents and case are ignored, so "pokemon" matches "Pokémon".
- **JB Hi-Fi agent catalogue API**: calls the store's `search_catalog` tool over
  MCP (JSON-RPC), follows cursor pagination and backs off on HTTP 429
  (honouring `Retry-After`).
- **Serverless**: a GitHub Actions workflow runs the check every 5 minutes and keeps
  state between runs in the Actions cache.
- **Health checks** that prevent false alerts: if a source fails, or returns under
  half the products it usually does, the run alerts about the problem and does not
  save its state.
- **No alert floods**: a source seen for the first time is remembered silently;
  alerts are batched, 10 per Telegram message.
- **Tested**: core logic (matching, change detection, health checks, MCP response
  parsing) is covered by pytest and runs in CI on every push.

## Run locally

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # then add your Telegram bot token and chat id
python main.py                # first run remembers products, later runs alert on changes
python -m pytest              # run the tests
```

## Configuration

| Variable | Purpose |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` | Bot token from @BotFather |
| `TELEGRAM_CHAT_ID` | Chat that receives the alerts |
| `SEARCH_TERM` | What to watch for (default `pokemon`) |

In GitHub Actions, set the two Telegram values as repository secrets. The schedule
lives in `.github/workflows/watch.yml` (currently paused; uncomment the `schedule`
lines to resume).

## Project layout

| File | What it does |
| --- | --- |
| `main.py` | Fetches products, detects new items and restocks, sends alerts, saves state |
| `send_test.py` | Sends one test message to check the Telegram setup |
| `tests/test_main.py` | Unit tests for the core logic |
| `.github/workflows/watch.yml` | Scheduled monitoring run |
| `.github/workflows/tests.yml` | Runs the tests on every push and pull request |
