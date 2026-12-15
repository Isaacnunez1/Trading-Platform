# The Intuitive Options Trading App: project briefing

Read this first. It is the full context from the design sessions so far (Dec 2026).

## What it is

"The Intuitive Options Trading App" is the product name. Use it everywhere.

Positioning: **"a platform that simplifies options contract execution for traders, not a financial advisor."**

Core idea: trade options the way futures traders trade on a TradingView chart.
- The trader drags take-profit (TP) and stop-loss (SL) lines on the **underlying stock's** chart.
- The app converts those stock levels into **option contract prices**, using Black-Scholes and the contract's implied volatility.
- Real orders would go to the trader's own broker. That broker is **Charles Schwab only** for now.

## Decisions already made (don't reopen without asking)

- **Broker:** Schwab only, through the official Schwab Trader API (OAuth).
- **Market data:** Schwab's own free live data, from the user's own Schwab login.
- **Instruments:** buying single calls and puts only (buy to open, sell to close). No selling to open, no spreads, no multi-leg.
- **Protection model C ("hybrid", 3 layers):**
  1. An app watcher on the underlying's price. When price crosses SL or TP, it exits with a marketable limit order.
  2. A take-profit **LMT GTC** order at Schwab, at the estimated option price for the TP level.
  3. A **disaster STP GTC** order at Schwab, 15% below the estimated option price for the SL level.

  Layers 2 and 3 are one **OCO** order. Updates use Schwab's replace-order call, never cancel-then-place.
- **Announce every negative outcome and its fix beforehand.** Examples: estimate error, IV crush, gaps, wide spreads, exercise at expiration, stale data, login expiry. This is the "risk register" in the spec.
- **Theta/expiry view** stays. Since Dec 15 2026 it's the "If it's hit" choices (Now / In 5 min… for scalping; In 1 hr / At 3:30 PM for day trading) instead of a day slider, because the app now targets scalpers and intraday traders.
- **Incredibly safe, and avoid legal issues:**
  - No advice and no recommended trades.
  - Every order is set and confirmed by the trader.
  - Flat subscription. No per-trade fees.
  - Never touch money.
- **Paper trading is the default.** Real trading comes only after the data is verified, and real orders are something the user runs themselves.

## UI behaviour the user asked for (keep it)

**Overall look**
- TradingView-friendly, close to TradingView's feel rather than thinkorswim's.
- Not monotone (user asked, Dec 15 2026): green/red candles and volume, a blue accent (`--acc`) for selections and the entry line, matching dark theme. Font: Inter.

**Audience: scalpers and intraday traders (Dec 15 2026)**
- A **Scalp / Day trade** toggle (`STY` in the code) sets the timeframe (1m / 5m), how far the default TP/SL sit from the price, and the "If it's hit" choices.
- Expirations are only **0DTE, the next day and this week's Friday** (`exps()`, `LIVE.setExps`). The server asks Schwab for 14 days of chain.
- Header market clock: time left in the session, amber in the last hour.
- All times are New York time, whatever the viewer's time zone.

**Navigation**
- **Mouse wheel over the chart zooms time** (left/right), anchored at the right edge like TradingView. Ctrl+wheel anchors at the cursor.
- Shift+wheel or a horizontal swipe pans.
- Wheel over the price scale zooms price.
- Drag moves the view. Dragging the axes scales them.
- Alt+R resets, and there's an "Auto" button. Autoscale fits the visible candles and the TP/SL lines, and holds still while a line is dragged.

**Timeframes and time display**
- Timeframes: 1m, 5m, 15m, 1h, 1D. 1-minute candles are included.
- **12-hour clock everywhere**: axis "1:45 PM", crosshair "Dec 10 1:45 PM", log "9:42:15 AM", "3:30 PM ET".

**TP/SL line labels**
- Exact format: `TP:600.85 - 3.88/+$16` and `SL:597.75 - 2.70/-$241`. That is (TP or SL):(stock level) - (estimated contract price at that level)/(+ or -)$(P&L).
- **Clicking the $ amount** on a label opens a small input. Type a dollar amount and press Enter, and the line animates to the matching level.
- Esc or clicking away cancels.
- An SL loss larger than the premium is refused with a message.

**Applying changes**
- **TP/SL moves apply instantly.** Dragging or typing updates the orders right away, with no confirm bar. Each change goes in the Activity log.

**Removed on request**
- The "Your levels on SPY" box.
- AAPL. Symbols are **SPY and QQQ** only for now.

**Option chain (redesigned Dec 15 2026, in the style of beginner-friendly broker apps)**
- Contract header reads like "SPY $602 Call", with expiry, bid, ask and delta under it.
- Each strike row: "$602 Call", breakeven and the % move needed, the price per share, and the cost per contract. A share-price divider separates in-the-money strikes (shaded) from out-of-the-money ones.
- **No Spread column** (removed on request). A wide bid/ask gap still shows an alert.
- Breakeven = strike + ask for calls, and strike - ask for puts.

**Plan / calculator (simplified Dec 15 2026)**
- Two cards: profit if TP is hit, loss if SL is hit (with % return), a risk vs. reward bar, one sentence. Only urgent alerts show; background rules sit under "Good to know" and in full on the review screen.

## What exists

| Piece | Where | State |
|---|---|---|
| Clickable mockup | `mockup/index.html`, also published as a Claude artifact: https://claude.ai/artifact/T2iwSXkrNgXFiu9pbaFRQa | Older design (before the Dec 15 2026 redesign). Demo prices, single self-contained HTML file |
| Demo of the current design | `live/public/index.html` opened on its own, also published: https://claude.ai/artifact/TQLjBiQ9du7T9zwJX5jvRa | Current design, demo prices |
| Live data app | `live/` | Works end to end against a **fake** Schwab server. **Not yet tested against real Schwab.** |
| Product spec | Claude Docs: https://claude.ai/artifact/VFJic2hE46xcxR1TWUFQCJ | Outdated in places (see below) |

### live/ (local app, data only)

- **Stack:** Python 3.9+ standard library only. No pip packages, so no third-party code touches the Schwab login. Run with `py server.py` or `start.bat`, then open http://127.0.0.1:8181.
- **`server.py`:**
  - OAuth with the paste-the-redirect-URL flow. The callback is `https://127.0.0.1:8182`; the code expires in about 30 seconds.
  - Tokens are saved in `tokens.json`. Access tokens last about 30 minutes and refresh automatically; refresh tokens last 7 days.
  - REST endpoints used: `/marketdata/v1/quotes`, `/pricehistory`, `/chains`, and `/trader/v1/userPreference` (for the streamer info).
  - Live prices come from the streamer WebSocket: LOGIN, then `LEVELONE_EQUITIES` with fields `0,1,2,3,8,12,35`. If the stream fails it falls back to polling every 2 seconds.
  - The browser receives data over SSE at `/api/stream`.
  - **No order endpoints exist in the code.**
- **Security:**
  - Binds to 127.0.0.1 only.
  - Checks the Host header (against DNS rebinding) and the Origin on POST.
  - Has a path-traversal guard.
  - Whitelists the symbols SPY and QQQ.
  - Never sends secrets or tokens to the browser.
- **`wsclient.py`:** a minimal RFC 6455 WebSocket client.
- **`public/index.html`:** the mockup plus live wiring.
  - The `LIVE` object handles candles, ticks, the chain every 5 seconds, and candles every 60 seconds.
  - The header shows "Schwab live", "Schwab data delayed (Ns)", "Market closed · last Schwab price", "Schwab login expired", or "Log in again in Xd".
  - Paper positions follow live prices.
- **Config:** `schwab.config.json` holds the appKey, appSecret, callbackUrl and port. Copy it from `schwab.config.example.json`. Environment overrides: `SCHWAB_APP_KEY`, `SCHWAB_APP_SECRET`, `SCHWAB_CALLBACK_URL`, `IOTA_CONFIG`. `.gitignore` keeps `schwab.config.json` and `tokens.json` out of git.
- **Testing:**
  - Run `py test\fake_schwab.py` (REST on :8899, streamer on :8898).
  - Run the server with `$env:IOTA_CONFIG="$PWD\test\test.config.json"`.
  - Log in through http://127.0.0.1:8181/auth/start and paste the `https://127.0.0.1:8182/?code=...` URL it redirects to.

### Chart internals (`live/public/index.html`; `mockup/index.html` has the older version of the same code)

- State lives in `S`. Pricing uses Black-Scholes with an erf-based normal CDF, then `est()` and `quote()`.
- Labels are drawn by `lab()`, and `S.mh` holds the $-amount hit areas.
- The quick-edit box uses `openQE`/`closeQE`, and `typeDollars(k, dollars)` returns a message string.
- `applyPend()` applies TP/SL moves to an open position instantly.
- Disaster stop: `dsFor()` = 15% below the SL estimate.
- Expiration rule: close at 3:30 PM ET on expiration day.

## Hard safety rules for any assistant working on this

- **Never** add code that places, changes or cancels real orders unless the user explicitly asks for it, and only after real data has been verified. Even then, paper stays the default and the user runs real orders themselves.
- Never ask for, type or commit the Schwab app key, secret, tokens or passwords. The user keeps them in `schwab.config.json` locally.
- No investment advice, trade recommendations or performance claims in the product.

## To-do / open items

1. **Verify against real Schwab.** The user needs a developer app at developer.schwab.com with these settings:
   - Products: Market Data Production, plus Accounts and Trading Production. The second is needed only for userPreference/streamer info.
   - Callback: exactly `https://127.0.0.1:8182`.

   Then check:
   - The streamer field numbers: 1 = bid, 2 = ask, 3 = last, 12 = previous close, 35 = trade time.
   - That chain delta and IV match thinkorswim.
   - That 1h candles align on :30.
2. **Bring the spec up to date.** It still describes things that changed:
   - A one-click confirm for TP/SL moves (now instant).
   - Typing prices (now typing $ amounts on the label).
   - No mention of the local live-data app.
   - 24-hour times.
   - The product name as an open question (it's decided).
3. **Copy the spec into the repo.** Export it as Markdown into `docs/product-spec.md`. Right now `docs/` only links to it.
4. Later: real order placement (TRIGGER + OCO through the Schwab API), behind paper mode and the safety checks in the spec.

Open questions from the spec:
- Does Schwab accept an OCO as the child of a TRIGGER order?
- Does Schwab allow replace orders on options?
- What does Schwab's commercial-app approval require?
- How much buffer should the disaster stop use, and when should reprices happen?
- Subscription price.
- Web app vs desktop app.
