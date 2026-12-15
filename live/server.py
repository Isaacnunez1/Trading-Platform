#!/usr/bin/env python3
"""The Intuitive Options Trading App - local Schwab live-data bridge.

DATA ONLY. This program reads market data from Schwab (quotes, candles, option chains, the
streamer) and shows it in the chart page. It contains no code that places, changes or cancels
orders, and it never reads account balances or positions.

Runs on your own computer only (127.0.0.1). Your app secret and login tokens stay in this
folder and are never sent to the web page.

Start:  py server.py        then open  http://127.0.0.1:8181
"""
import base64
import json
import os
import queue
import re
import secrets
import sys
import threading
import time
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen

from wsclient import WebSocket, WSClosed

HERE = os.path.dirname(os.path.abspath(__file__))
CFG_PATH = os.environ.get("IOTA_CONFIG") or os.path.join(HERE, "schwab.config.json")   # IOTA_CONFIG: used by the test setup
TOK_PATH = os.path.join(os.path.dirname(os.path.abspath(CFG_PATH)), "tokens.json")
PUBLIC = os.path.join(HERE, "public")
WATCH = ["SPY", "QQQ"]                      # symbols the app offers and streams
SYM_RE = re.compile(r"^[A-Z]{1,5}$")
REFRESH_LIFETIME = 7 * 24 * 3600           # Schwab refresh tokens last 7 days (then you log in again)


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ---------------------------------------------------------------- config
def load_cfg():
    cfg = {"port": 8181, "callbackUrl": "https://127.0.0.1:8182", "apiBase": "https://api.schwabapi.com"}
    if os.path.exists(CFG_PATH):
        with open(CFG_PATH, encoding="utf-8") as f:
            cfg.update(json.load(f))
    cfg["appKey"] = os.environ.get("SCHWAB_APP_KEY", cfg.get("appKey", "")).strip()
    cfg["appSecret"] = os.environ.get("SCHWAB_APP_SECRET", cfg.get("appSecret", "")).strip()
    cfg["callbackUrl"] = os.environ.get("SCHWAB_CALLBACK_URL", cfg["callbackUrl"]).strip()
    cfg["apiBase"] = cfg["apiBase"].rstrip("/")
    return cfg


CFG = load_cfg()
CONFIGURED = bool(CFG["appKey"] and CFG["appSecret"]) and "PASTE" not in CFG["appKey"] + CFG["appSecret"]


# ---------------------------------------------------------------- http to Schwab
class SchwabError(Exception):
    def __init__(self, status, text):
        super().__init__(f"Schwab {status}: {text}")
        self.status = status


def http_json(method, url, headers=None, body=None, timeout=15):
    req = Request(url, data=body, method=method, headers=headers or {})
    try:
        with urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except HTTPError as e:
        raise SchwabError(e.code, e.read()[:300].decode(errors="replace"))
    except URLError as e:
        raise SchwabError(0, f"network error: {e.reason}")


# ---------------------------------------------------------------- tokens
class Tokens:
    def __init__(self):
        self.lock = threading.Lock()
        self.d = {}
        if os.path.exists(TOK_PATH):
            try:
                with open(TOK_PATH, encoding="utf-8") as f:
                    self.d = json.load(f)
            except Exception:
                self.d = {}

    def _save(self):
        tmp = TOK_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.d, f)
        os.replace(tmp, TOK_PATH)
        try:
            os.chmod(TOK_PATH, 0o600)
        except OSError:
            pass

    def _basic(self):
        return "Basic " + base64.b64encode(f"{CFG['appKey']}:{CFG['appSecret']}".encode()).decode()

    def _token_call(self, form):
        return http_json(
            "POST", CFG["apiBase"] + "/v1/oauth/token",
            {"Authorization": self._basic(), "Content-Type": "application/x-www-form-urlencoded"},
            urlencode(form).encode(),
        )

    def exchange(self, code):
        r = self._token_call({"grant_type": "authorization_code", "code": code, "redirect_uri": CFG["callbackUrl"]})
        now = time.time()
        with self.lock:
            self.d = {
                "access_token": r["access_token"], "refresh_token": r["refresh_token"],
                "expires_at": now + int(r.get("expires_in", 1800)),
                "refresh_expires_at": now + REFRESH_LIFETIME,
            }
            self._save()

    def logged_in(self):
        return bool(self.d.get("refresh_token")) and self.d.get("refresh_expires_at", 0) > time.time()

    def access(self, force=False):
        with self.lock:
            if not self.logged_in():
                raise SchwabError(401, "not logged in")
            if not force and self.d.get("expires_at", 0) - 60 > time.time():
                return self.d["access_token"]
            r = self._token_call({"grant_type": "refresh_token", "refresh_token": self.d["refresh_token"]})
            self.d["access_token"] = r["access_token"]
            self.d["expires_at"] = time.time() + int(r.get("expires_in", 1800))
            if r.get("refresh_token"):
                self.d["refresh_token"] = r["refresh_token"]
            self._save()
            return self.d["access_token"]

    def logout(self):
        with self.lock:
            self.d = {}
            if os.path.exists(TOK_PATH):
                os.remove(TOK_PATH)


TOK = Tokens()


def api_get(path, params=None):
    url = CFG["apiBase"] + path + ("?" + urlencode(params) if params else "")
    for attempt in (0, 1):
        tok = TOK.access(force=attempt == 1)
        try:
            return http_json("GET", url, {"Authorization": "Bearer " + tok, "Accept": "application/json"})
        except SchwabError as e:
            if e.status == 401 and attempt == 0:
                continue  # token may have just expired: refresh once and retry
            raise


# ---------------------------------------------------------------- market data
TFQ = {  # Schwab price-history settings per chart timeframe
    "1m": dict(periodType="day", period=2, frequencyType="minute", frequency=1),
    "5m": dict(periodType="day", period=5, frequencyType="minute", frequency=5),
    "15m": dict(periodType="day", period=10, frequencyType="minute", frequency=15),
    "1h": dict(periodType="day", period=10, frequencyType="minute", frequency=30),   # 30m pairs -> 1h
    "1D": dict(periodType="year", period=2, frequencyType="daily", frequency=1),
}
_cache = {}
_cache_lock = threading.Lock()


def cached(key, ttl, fn):
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _cache_lock:
        _cache[key] = (now, val)
    return val


def history(sym, tf):
    def load():
        p = dict(TFQ[tf], symbol=sym, needExtendedHoursData="false")
        candles = (api_get("/marketdata/v1/pricehistory", p) or {}).get("candles") or []
        bars = [{"t": c["datetime"], "o": c["open"], "h": c["high"], "l": c["low"], "c": c["close"], "v": c.get("volume", 0)}
                for c in candles if c.get("close") is not None]
        if tf == "1h":  # combine 30-minute candles in pairs within each trading day (9:30, 10:30, ...)
            bars = _pair_hours(bars)
        return bars
    return cached(("hist", sym, tf), 30, load)


def _merge(run):
    return {"t": run[0]["t"], "o": run[0]["o"], "h": max(b["h"] for b in run), "l": min(b["l"] for b in run),
            "c": run[-1]["c"], "v": sum(b["v"] for b in run)}


def _pair_hours(bars):
    out, day, run = [], None, []
    for b in bars:
        d = datetime.fromtimestamp(b["t"] / 1000, timezone.utc).date()
        if d != day:
            if run:
                out.append(_merge(run))
            day, run = d, []
        run.append(b)
        if len(run) == 2:
            out.append(_merge(run)); run = []
    if run:
        out.append(_merge(run))
    return out


def quotes(syms):
    r = api_get("/marketdata/v1/quotes", {"symbols": ",".join(syms), "fields": "quote"}) or {}
    out = {}
    for s in syms:
        q = (r.get(s) or {}).get("quote") or {}
        if q.get("lastPrice") is None:
            continue
        out[s] = {"sym": s, "last": q.get("lastPrice"), "bid": q.get("bidPrice"), "ask": q.get("askPrice"),
                  "prevClose": q.get("closePrice"), "ts": q.get("tradeTime") or q.get("quoteTime") or int(time.time() * 1000)}
    return out


def _num(v, lo=None, hi=None):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    if v != v or (lo is not None and v < lo) or (hi is not None and v > hi):
        return None  # Schwab uses -999 / NaN for "not available"
    return v


def chain(sym):
    def load():
        today = date.today()
        r = api_get("/marketdata/v1/chains", {
            "symbol": sym, "contractType": "ALL", "strikeCount": 20, "strategy": "SINGLE",
            "fromDate": today.isoformat(), "toDate": (today + timedelta(days=14)).isoformat(),   # intraday focus: the next two weeks
        }) or {}
        exps, m = {}, {}
        for side, key in (("C", "callExpDateMap"), ("P", "putExpDateMap")):
            for ek, strikes in (r.get(key) or {}).items():
                d, _, dte = ek.partition(":")
                exps[d] = int(dte or 0)
                for sk, lst in strikes.items():
                    if not lst:
                        continue
                    o = lst[0]
                    vol = _num(o.get("volatility"), 0.01, 500)
                    m.setdefault(d, {"C": {}, "P": {}})[side][str(float(sk))] = {
                        "bid": _num(o.get("bid"), 0), "ask": _num(o.get("ask"), 0), "mark": _num(o.get("mark"), 0),
                        "delta": _num(o.get("delta"), -1, 1), "iv": vol / 100 if vol else None,
                        "symbol": o.get("symbol"), "oi": o.get("openInterest"), "vol": o.get("totalVolume"),
                    }
        return {"sym": sym, "underlying": _num(r.get("underlyingPrice"), 0),
                "exps": [{"date": d, "dte": exps[d]} for d in sorted(exps)], "map": m}
    return cached(("chain", sym), 4, load)


# ---------------------------------------------------------------- live feed (streamer, with polling fallback)
class Feed:
    def __init__(self):
        self.clients = set()
        self.lock = threading.Lock()
        self.state = {}          # sym -> latest {last, bid, ask, prevClose, ts}
        self.mode = "off"        # off | connecting | streaming | polling
        self.error = ""
        self.last_msg = 0.0
        self.kick = threading.Event()

    def broadcast(self, evt):
        with self.lock:
            targets = list(self.clients)
        for q in targets:
            try:
                q.put_nowait(evt)
            except queue.Full:
                pass

    def _emit(self, sym, upd):
        st = self.state.setdefault(sym, {"sym": sym})
        st.update({k: v for k, v in upd.items() if v is not None})
        self.last_msg = time.time()
        if st.get("last") is not None:
            self.broadcast(dict(st, type="quote"))

    def run(self):
        fails = 0
        while True:
            if not TOK.logged_in():
                self.mode = "off"
                self.kick.wait(3); self.kick.clear()
                continue
            try:
                self.mode = "connecting"
                self._stream()
            except Exception as e:  # noqa: BLE001 - any failure: report, back off, maybe poll
                fails += 1
                self.error = str(e)[:200]
                log("stream stopped:", self.error)
            if fails >= 3:
                self._poll(120)   # streamer keeps failing: poll quotes for 2 minutes, then try streaming again
                fails = 0
            else:
                time.sleep(min(30, 2 ** fails))

    def _stream(self):
        pref = api_get("/trader/v1/userPreference")
        info = pref.get("streamerInfo") if isinstance(pref, dict) else None
        if isinstance(info, list):
            info = info[0]
        if not info or not info.get("streamerSocketUrl"):
            raise RuntimeError("no streamerInfo in userPreference")
        ws = WebSocket(info["streamerSocketUrl"])
        try:
            ids = {"SchwabClientCustomerId": info.get("schwabClientCustomerId"),
                   "SchwabClientCorrelId": info.get("schwabClientCorrelId")}
            ws.send(json.dumps({"requests": [dict(ids, requestid="1", service="ADMIN", command="LOGIN", parameters={
                "Authorization": TOK.access(), "SchwabClientChannel": info.get("schwabClientChannel"),
                "SchwabClientFunctionId": info.get("schwabClientFunctionId")})]}))
            deadline = time.time() + 15
            while True:
                msg = json.loads(ws.recv())
                for r in msg.get("response", []):
                    if r.get("service") == "ADMIN" and r.get("command") == "LOGIN":
                        code = (r.get("content") or {}).get("code")
                        if code != 0:
                            raise RuntimeError(f"streamer login refused: {r.get('content')}")
                        break
                else:
                    if time.time() > deadline:
                        raise RuntimeError("streamer login: no answer")
                    continue
                break
            # Level-one equity quotes. Fields: 0 symbol, 1 bid, 2 ask, 3 last, 8 volume, 12 previous close, 35 trade time.
            ws.send(json.dumps({"requests": [dict(ids, requestid="2", service="LEVELONE_EQUITIES", command="SUBS",
                                                  parameters={"keys": ",".join(WATCH), "fields": "0,1,2,3,8,12,35"})]}))
            self.mode, self.error = "streaming", ""
            log("streaming", ",".join(WATCH))
            while True:
                msg = json.loads(ws.recv())
                self.last_msg = time.time()
                for d in msg.get("data", []):
                    if d.get("service") != "LEVELONE_EQUITIES":
                        continue
                    for c in d.get("content", []):
                        sym = c.get("key")
                        if sym in WATCH:
                            self._emit(sym, {"bid": c.get("1"), "ask": c.get("2"), "last": c.get("3"),
                                             "prevClose": c.get("12"), "ts": c.get("35") or d.get("timestamp")})
                for r in msg.get("response", []):
                    code = (r.get("content") or {}).get("code")
                    if code not in (0, None):
                        log("streamer says:", r.get("content"))
        finally:
            ws.close()

    def _poll(self, seconds):
        self.mode = "polling"
        log("polling quotes every 2 s")
        end = time.time() + seconds
        while time.time() < end and TOK.logged_in():
            try:
                for sym, q in quotes(WATCH).items():
                    self._emit(sym, q)
            except Exception as e:  # noqa: BLE001
                self.error = str(e)[:200]
            time.sleep(2)


FEED = Feed()


# ---------------------------------------------------------------- local web server
AUTH_STATE = {"state": None}
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".png": "image/png"}


class Handler(BaseHTTPRequestHandler):
    server_version = "IOTA-local"

    def log_message(self, *a):
        pass  # keep the console quiet; errors are logged where they happen

    # Only answer requests addressed to this computer by name (blocks DNS-rebinding tricks from other sites).
    def _host_ok(self):
        port = CFG["port"]
        return self.headers.get("Host", "") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def _origin_ok(self):
        port = CFG["port"]
        return self.headers.get("Origin", "") in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")

    def _send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _err(self, e):
        status = e.status if isinstance(e, SchwabError) and e.status in (400, 401, 403, 404, 429) else 502
        self._send(status, {"error": str(e)})

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"error": "forbidden host"})
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        sym = q.get("symbol", "").upper()
        try:
            if u.path == "/api/status":
                left = max(0, TOK.d.get("refresh_expires_at", 0) - time.time()) if TOK.logged_in() else 0
                return self._send(200, {
                    "dataOnly": True, "configured": CONFIGURED, "loggedIn": TOK.logged_in(),
                    "loginHoursLeft": round(left / 3600, 1), "feed": FEED.mode, "feedError": FEED.error,
                    "lastTickAgo": round(time.time() - FEED.last_msg, 1) if FEED.last_msg else None, "watch": WATCH})
            if u.path == "/auth/start":
                if not CONFIGURED:
                    return self._send(400, "Add your app key and secret to schwab.config.json, then restart the server.", "text/plain")
                AUTH_STATE["state"] = secrets.token_urlsafe(16)
                loc = CFG["apiBase"] + "/v1/oauth/authorize?" + urlencode({
                    "response_type": "code", "client_id": CFG["appKey"], "redirect_uri": CFG["callbackUrl"],
                    "state": AUTH_STATE["state"]})
                self.send_response(302); self.send_header("Location", loc); self.end_headers()
                return
            if u.path == "/api/history":
                if sym not in WATCH or q.get("tf") not in TFQ:
                    return self._send(400, {"error": "bad symbol or timeframe"})
                return self._send(200, history(sym, q["tf"]))
            if u.path == "/api/quotes":
                return self._send(200, quotes(WATCH))
            if u.path == "/api/chain":
                if sym not in WATCH:
                    return self._send(400, {"error": "bad symbol"})
                return self._send(200, chain(sym))
            if u.path == "/api/stream":
                return self._stream()
            return self._static(u.path)
        except Exception as e:  # noqa: BLE001
            return self._err(e)

    def do_POST(self):
        if not self._host_ok() or not self._origin_ok():
            return self._send(403, {"error": "forbidden"})
        u = urlparse(self.path)
        n = min(int(self.headers.get("Content-Length") or 0), 8192)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._send(400, {"error": "bad json"})
        if u.path == "/api/auth/finish":
            pasted = str(body.get("url", "")).strip()
            p = parse_qs(urlparse(pasted).query)
            code = (p.get("code") or [""])[0]
            state = (p.get("state") or [None])[0]
            if not code:
                return self._send(400, {"error": "That address has no login code in it. Copy the whole address from the tab Schwab sent you to."})
            if state is not None and state != AUTH_STATE["state"]:
                return self._send(400, {"error": "That login link is from an older attempt. Click 'Log in with Schwab' again."})
            try:
                TOK.exchange(code)
            except SchwabError as e:
                return self._send(400, {"error": "Schwab didn't accept the code (they expire after about 30 seconds). Log in again and paste quickly. " + str(e)[:120]})
            AUTH_STATE["state"] = None
            FEED.kick.set()
            log("logged in to Schwab")
            return self._send(200, {"ok": True})
        if u.path == "/api/auth/logout":
            TOK.logout()
            return self._send(200, {"ok": True})
        return self._send(404, {"error": "not found"})

    def _stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        q = queue.Queue(maxsize=500)
        with FEED.lock:
            FEED.clients.add(q)
        try:
            for st in list(FEED.state.values()):
                if st.get("last") is not None:
                    q.put_nowait(dict(st, type="quote"))
            while True:
                try:
                    evt = q.get(timeout=15)
                    self.wfile.write(b"data: " + json.dumps(evt).encode() + b"\n\n")
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            with FEED.lock:
                FEED.clients.discard(q)

    def _static(self, path):
        if path in ("", "/"):
            path = "/index.html"
        full = os.path.normpath(os.path.join(PUBLIC, path.lstrip("/")))
        if not full.startswith(PUBLIC + os.sep) or not os.path.isfile(full):
            return self._send(404, {"error": "not found"})
        with open(full, "rb") as f:
            self._send(200, f.read(), TYPES.get(os.path.splitext(full)[1], "application/octet-stream"))


def main():
    if sys.version_info < (3, 9):
        sys.exit("Python 3.9 or newer is needed.")
    port = CFG["port"]
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    threading.Thread(target=FEED.run, daemon=True).start()
    print(f"\n  The Intuitive Options Trading App - live data (no trading)\n  Open  http://127.0.0.1:{port}\n")
    if not CONFIGURED:
        print("  Not set up yet: copy schwab.config.example.json to schwab.config.json and add your app key and secret.\n")
    elif not TOK.logged_in():
        print("  Open the page and click 'Log in with Schwab'.\n")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
