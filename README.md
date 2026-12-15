# The Intuitive Options Trading App

A platform that simplifies options contract execution for traders: drag take-profit and stop-loss lines on the stock's chart, and the app turns them into option contract prices. Not a financial advisor.

| Folder | What's in it |
|---|---|
| [`mockup/`](mockup/) | Clickable chart mockup with demo prices. Open `mockup/index.html` in a browser. |
| [`live/`](live/) | Local app with live Schwab market data (data only; orders are paper). Setup: [`live/README.md`](live/README.md). |
| [`docs/`](docs/) | Product spec. |

**Safety:** the live app has no code that places real orders. Your Schwab key, secret and login tokens stay in `live/schwab.config.json` and `live/tokens.json`, which `.gitignore` keeps out of this repository. Never commit or share them.
