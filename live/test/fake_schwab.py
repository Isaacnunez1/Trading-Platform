"""A stand-in for Schwab's API, for testing the app without a real account.

Imitates the parts the app uses: OAuth (authorize + token), quotes, price history, option chains,
userPreference (streamer info) and the streamer WebSocket (ADMIN LOGIN + LEVELONE_EQUITIES).
Prices are made up. Run:  py test/fake_schwab.py   (REST on 8899, streamer on 8898)
"""
import base64
import hashlib
import json
import math
import random
import socket
import struct
import threading
import time
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

KEY, SECRET = "TESTKEY", "TESTSECRET"
CODE = "FAKE@CODE.123"
TOK = {"access": "acc-1", "refresh": "ref-1", "n": 1}
PX = {"SPY": 601.35, "QQQ": 524.80}
PREV = {"SPY": 598.82, "QQQ": 521.10}
LOCK = threading.Lock()
ET = timezone(timedelta(hours=-5))  # December: EST


def walk():
    while True:
        with LOCK:
            for s in PX:
                PX[s] = round(PX[s] * (1 + random.gauss(0, 0.0003)), 2)
        time.sleep(0.25)


def N(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs(u, k, t, v, typ):
    if t <= 0:
        return max(0.0, u - k if typ == "C" else k - u), 0.0
    d1 = (math.log(u / k) + (0.04 + v * v / 2) * t) / (v * math.sqrt(t))
    d2 = d1 - v * math.sqrt(t)
    if typ == "C":
        return u * N(d1) - k * math.exp(-0.04 * t) * N(d2), N(d1)
    return k * math.exp(-0.04 * t) * N(-d2) - u * N(-d1), N(d1) - 1


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _authed(self):
        if self.headers.get("Authorization") != "Bearer " + TOK["access"]:
            self._json(401, {"error": "bad token"})
            return False
        return True

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/v1/oauth/authorize":
            loc = q["redirect_uri"] + "/?" + urlencode({"code": CODE, "session": "s1", "state": q.get("state", "")})
            self.send_response(302); self.send_header("Location", loc); self.end_headers(); return
        if not self._authed():
            return
        if u.path == "/marketdata/v1/quotes":
            now = int(time.time() * 1000)
            with LOCK:
                out = {s: {"quote": {"lastPrice": PX[s], "bidPrice": PX[s] - .01, "askPrice": PX[s] + .01, "closePrice": PREV[s], "tradeTime": now}}
                       for s in q["symbols"].split(",") if s in PX}
            return self._json(200, out)
        if u.path == "/marketdata/v1/pricehistory":
            return self._json(200, {"symbol": q["symbol"], "candles": candles(q), "empty": False})
        if u.path == "/marketdata/v1/chains":
            return self._json(200, chain(q["symbol"]))
        if u.path == "/trader/v1/userPreference":
            return self._json(200, {"streamerInfo": [{"streamerSocketUrl": "ws://127.0.0.1:8898/ws", "schwabClientCustomerId": "cust",
                                                       "schwabClientCorrelId": "corr", "schwabClientChannel": "N9", "schwabClientFunctionId": "APIAPP"}]})
        self._json(404, {"error": "nope"})

    def do_POST(self):
        u = urlparse(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        f = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode()).items()}
        if u.path != "/v1/oauth/token":
            return self._json(404, {})
        if self.headers.get("Authorization") != "Basic " + base64.b64encode(f"{KEY}:{SECRET}".encode()).decode():
            return self._json(401, {"error": "invalid_client"})
        if f.get("grant_type") == "authorization_code" and f.get("code") == CODE:
            return self._json(200, {"access_token": TOK["access"], "refresh_token": TOK["refresh"], "expires_in": 1800, "token_type": "Bearer"})
        if f.get("grant_type") == "refresh_token" and f.get("refresh_token") == TOK["refresh"]:
            TOK["n"] += 1; TOK["access"] = f"acc-{TOK['n']}"
            return self._json(200, {"access_token": TOK["access"], "refresh_token": TOK["refresh"], "expires_in": 1800})
        self._json(400, {"error": "invalid_grant"})


def candles(q):
    sym = q["symbol"]
    with LOCK:
        p = PX[sym]
    out = []
    if q["frequencyType"] == "daily":
        d = date.today()
        for i in range(500):
            day = d - timedelta(days=i)
            if day.weekday() < 5:
                out.append(int(datetime(day.year, day.month, day.day, 0, 0, tzinfo=ET).timestamp() * 1000))
    else:
        f, days, d = int(q["frequency"]), int(q["period"]), date.today()
        now = datetime.now(ET)
        while days > 0:
            if d.weekday() < 5:
                t = datetime(d.year, d.month, d.day, 9, 30, tzinfo=ET)
                end = datetime(d.year, d.month, d.day, 16, 0, tzinfo=ET)
                while t < end:
                    if t <= now:
                        out.append(int(t.timestamp() * 1000))
                    t += timedelta(minutes=f)
                days -= 1
            d -= timedelta(days=1)
    out.sort()
    res, c = [], p
    for t in reversed(out):  # walk backwards from today's price
        o = c * (1 + random.gauss(0, .0015))
        res.append({"open": o, "high": max(o, c) * 1.0008, "low": min(o, c) * .9992, "close": c, "volume": random.randint(10000, 90000), "datetime": t})
        c = o
    return list(reversed(res))


def chain(sym):
    with LOCK:
        u = PX[sym]
    today = date.today()
    exps = [today + timedelta(days=i) for i in range(0, 60) if (today + timedelta(days=i)).weekday() < 5]
    cm, pm = {}, {}
    for e in exps:
        dte = (e - today).days
        key = f"{e.isoformat()}:{dte}"
        t = max(dte, 0.2) / 365
        for k in range(int(u) - 12, int(u) + 13):
            for typ, m in (("C", cm), ("P", pm)):
                v = .15 + abs(k - u) / u * 1.5
                price, dl = bs(u, k, t, v, typ)
                spr = max(.02, price * .02)
                m.setdefault(key, {})[f"{float(k)}"] = [{
                    "putCall": "CALL" if typ == "C" else "PUT", "symbol": f"{sym:<6}{e:%y%m%d}{typ}{k * 1000:08d}",
                    "bid": round(max(.01, price - spr / 2), 2), "ask": round(price + spr / 2, 2), "mark": round(price, 2),
                    "delta": round(dl, 3), "volatility": round(v * 100, 3), "openInterest": 1000, "totalVolume": 500,
                    "daysToExpiration": dte}]
    return {"symbol": sym, "status": "SUCCESS", "underlyingPrice": u, "callExpDateMap": cm, "putExpDateMap": pm}


# ---------------------------------------------------------------- streamer (tiny WebSocket server)
def ws_recv(conn):
    def rd(n):
        b = b""
        while len(b) < n:
            c = conn.recv(n - len(b))
            if not c:
                raise ConnectionError
            b += c
        return b
    b1, b2 = rd(2)
    n = b2 & 0x7F
    if n == 126:
        n = struct.unpack("!H", rd(2))[0]
    elif n == 127:
        n = struct.unpack("!Q", rd(8))[0]
    mask = rd(4) if b2 & 0x80 else b"\0\0\0\0"
    data = bytes(x ^ mask[i % 4] for i, x in enumerate(rd(n)))
    if b1 & 0x0F == 8:
        raise ConnectionError
    return data.decode()


def ws_send(conn, text):
    b = text.encode()
    hdr = bytes([0x81]) + (bytes([len(b)]) if len(b) < 126 else bytes([126]) + struct.pack("!H", len(b)))
    conn.sendall(hdr + b)


def ws_client(conn):
    try:
        req = b""
        while b"\r\n\r\n" not in req:
            req += conn.recv(4096)
        key = [l.split(b":", 1)[1].strip() for l in req.split(b"\r\n") if l.lower().startswith(b"sec-websocket-key")][0]
        acc = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
        conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: " + acc + b"\r\n\r\n")
        login = json.loads(ws_recv(conn))["requests"][0]
        ok = login["service"] == "ADMIN" and login["parameters"]["Authorization"] == TOK["access"]
        ws_send(conn, json.dumps({"response": [{"service": "ADMIN", "command": "LOGIN", "requestid": "1", "content": {"code": 0 if ok else 3, "msg": "ok" if ok else "bad token"}}]}))
        if not ok:
            return
        sub = json.loads(ws_recv(conn))["requests"][0]
        keys = sub["parameters"]["keys"].split(",")
        ws_send(conn, json.dumps({"response": [{"service": "LEVELONE_EQUITIES", "command": "SUBS", "content": {"code": 0, "msg": "SUBS command succeeded"}}]}))
        print("fake streamer: client subscribed", keys, flush=True)
        while True:
            now = int(time.time() * 1000)
            with LOCK:
                content = [{"key": s, "1": PX[s] - .01, "2": PX[s] + .01, "3": PX[s], "12": PREV[s], "35": now} for s in keys if s in PX]
            ws_send(conn, json.dumps({"data": [{"service": "LEVELONE_EQUITIES", "timestamp": now, "command": "SUBS", "content": content}]}))
            time.sleep(0.5)
    except (ConnectionError, OSError, ValueError, KeyError, IndexError):
        pass
    finally:
        conn.close()


def ws_server():
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", 8898))
    s.listen()
    while True:
        c, _ = s.accept()
        threading.Thread(target=ws_client, args=(c,), daemon=True).start()


if __name__ == "__main__":
    threading.Thread(target=walk, daemon=True).start()
    threading.Thread(target=ws_server, daemon=True).start()
    print("fake Schwab: REST http://127.0.0.1:8899  streamer ws://127.0.0.1:8898", flush=True)
    ThreadingHTTPServer(("127.0.0.1", 8899), H).serve_forever()
