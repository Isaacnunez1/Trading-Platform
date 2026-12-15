# The Intuitive Options Trading App: live Schwab data

This runs the chart on your own computer with **live Schwab prices** for SPY and QQQ: candles, the streaming price, and the option chain (bid, ask, delta, breakeven).

**It's data only.** There's no code in it that places, changes or cancels orders, and it never reads balances or positions. Orders in the app are **paper orders**: they follow live prices, but nothing is sent to Schwab.

## What you need

- Python 3.9 or newer. This computer already has 3.13; the `py` command runs it.
- No extra packages. Everything uses Python's standard library, so no third-party code ever touches your Schwab login.
- A Schwab brokerage account and a Schwab **developer** app (below).

## 1. Create your Schwab developer app (one time)

1. Go to **developer.schwab.com** and sign up. Use the same login as your brokerage account if Schwab asks you to link it.
2. Create an app (Dashboard, then **Apps**, then **Create App**):
   - **API products:** add **Market Data Production**. Also add **Accounts and Trading Production**, because the live price stream's connection details come from that product's "user preferences" call. This app only reads those details. It never calls the order endpoints.
   - **Callback URL:** exactly `https://127.0.0.1:8182`
3. Wait for Schwab to approve it. The status changes to "Ready for use", which can take a few days.
4. Open the app and copy its **App Key** and **Secret**.

## 2. Add your key and secret

1. In this folder, copy `schwab.config.example.json` to a new file called `schwab.config.json`.
2. Replace the two `PASTE_...` values with your App Key and Secret. Save the file.

Keep `schwab.config.json` and `tokens.json` private: they give access to your Schwab market data. Don't email them, paste them into chats, or upload them anywhere. `.gitignore` already keeps them out of git.

## 3. Start it

Double-click **`start.bat`**, or run:

```powershell
py server.py
```

Then open <http://127.0.0.1:8181>. Close the black window to stop it.

## 4. Log in (about once a week)

1. On the page, click **1. Log in with Schwab**. Schwab's own sign-in page opens in a new tab.
2. Sign in and approve the app.
3. Schwab sends that tab to `https://127.0.0.1:8182/?code=...`. **The page won't load. That's expected.**
4. Copy the **whole address** from that tab's address bar, paste it into the box on the app page, and click **Connect** within about 30 seconds. Schwab's login codes expire fast; if it says the code expired, log in again and paste quicker.

The header then shows **Schwab live**. The login lasts 7 days, and the header counts down ("Log in again in 6d"). When it runs out, the page asks you to log in again.

## Using it

- **Scalp or Day trade** (top right) sets the chart (1-minute or 5-minute), how close the starting TP/SL lines sit to the price, and the "If it's hit" choices (minutes for scalping; hours or 3:30 PM for day trading).
- **Expirations** are today's (0DTE), the next one, and this week's Friday. After 4:00 PM ET, today's drops off.
- **The chain** lists each strike as "$602 Call", with its breakeven, how far the stock has to move to reach it, the price per share and the cost of one contract. The line marked with the share price separates in-the-money strikes (shaded) from out-of-the-money ones.
- **Your plan** shows what you make if your TP is hit and what you lose if your SL is hit, with a bar comparing the two.
- The header shows how long the market has left today. It turns amber in the last hour.

## What the header tells you

| Header | Meaning |
|---|---|
| Schwab live | Prices are streaming. |
| Schwab live (polling) | The stream failed, so prices are fetched every 2 seconds instead. It retries the stream after 2 minutes. |
| Schwab data delayed (Ns) | No new price for N seconds during market hours. Don't trust the levels until it's back. |
| Market closed · last Schwab price | Outside 9:30 AM–4:00 PM New York time. The chart shows the last price. |
| Schwab login expired | Log in again. |

## Safety design

- The server listens only on `127.0.0.1`, so other devices on your network can't reach it.
- It answers only requests addressed to `127.0.0.1` or `localhost`. That blocks other websites from reaching it through DNS tricks.
- Login and logout calls are refused if they come from another site's page.
- Your secret and tokens never go to the web page. The page only gets prices.
- Only SPY and QQQ are allowed.
- Schwab's rate limit is 120 requests a minute. The app uses about 15: the option chain every 5 seconds, candles every minute, and the price stream as one connection.

## Things to check against Schwab's live API

This was built from Schwab's published API design and tested against a **stand-in server** (`test/fake_schwab.py`), not your real account. On first real use, check:

- The price stream's field numbers: 1 = bid, 2 = ask, 3 = last, 12 = previous close, 35 = trade time. If the price doesn't move during market hours but the header says "polling", the stream fell back.
- That the option chain's delta and implied volatility look right next to thinkorswim or the Schwab app for the same contract.
- That 1-hour candles line up on :30 (9:30, 10:30 AM and so on).

## Testing without a Schwab account

```powershell
py test\fake_schwab.py
```

In a second window:

```powershell
$env:IOTA_CONFIG = "$PWD\test\test.config.json"; py server.py
```

Then open <http://127.0.0.1:8181> and log in. To get the address to paste, open <http://127.0.0.1:8181/auth/start>. It redirects to a `https://127.0.0.1:8182/?code=...` address; paste that. The prices are made up.

## Files

| File | What it is |
|---|---|
| `server.py` | Local server: Schwab login, data, live stream (no order code) |
| `wsclient.py` | Small WebSocket client used for Schwab's stream |
| `public/index.html` | The chart app; works as a demo if opened on its own |
| `schwab.config.example.json` | Template for your key and secret |
| `start.bat` | Double-click to start |
| `test/` | Stand-in Schwab server for testing |
