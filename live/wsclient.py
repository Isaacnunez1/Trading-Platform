"""Minimal WebSocket client (RFC 6455), Python standard library only.

Enough for Schwab's streamer: text messages, ping/pong, fragmented frames, close.
Kept dependency-free on purpose so no third-party package ever handles your Schwab session.
"""
import base64
import hashlib
import os
import socket
import ssl
import struct
import threading
from urllib.parse import urlparse

_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WSClosed(Exception):
    pass


def _mask(data: bytes, key: bytes) -> bytes:
    # XOR with the 4-byte key, done in one big-int operation (fast enough for any message size here).
    n = len(data)
    if not n:
        return data
    k = (key * (n // 4 + 1))[:n]
    return (int.from_bytes(data, "big") ^ int.from_bytes(k, "big")).to_bytes(n, "big")


class WebSocket:
    def __init__(self, url: str, timeout: float = 30, read_timeout: float = 90):
        u = urlparse(url)
        if u.scheme not in ("ws", "wss"):
            raise ValueError("not a websocket url: " + url)
        host = u.hostname
        port = u.port or (443 if u.scheme == "wss" else 80)
        path = (u.path or "/") + ("?" + u.query if u.query else "")
        sock = socket.create_connection((host, port), timeout=timeout)
        if u.scheme == "wss":
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        self.sock = sock
        self.buf = b""
        self.lock = threading.Lock()
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(req.encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = sock.recv(4096)
            if not chunk:
                raise WSClosed("handshake: connection closed")
            head += chunk
            if len(head) > 65536:
                raise WSClosed("handshake: response too large")
        head, self.buf = head.split(b"\r\n\r\n", 1)
        status = head.split(b"\r\n", 1)[0].decode(errors="replace")
        if " 101" not in status:
            raise WSClosed("handshake refused: " + status)
        accept = base64.b64encode(hashlib.sha1((key + _GUID).encode()).digest())
        if accept not in head:
            raise WSClosed("handshake: bad Sec-WebSocket-Accept")
        sock.settimeout(read_timeout)

    def _read(self, n: int) -> bytes:
        while len(self.buf) < n:
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                raise WSClosed("no data from server (timeout)")
            if not chunk:
                raise WSClosed("connection closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, data, opcode: int = 1):
        if isinstance(data, str):
            data = data.encode()
        n = len(data)
        hdr = bytearray([0x80 | opcode])
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126)
            hdr += struct.pack("!H", n)
        else:
            hdr.append(0x80 | 127)
            hdr += struct.pack("!Q", n)
        key = os.urandom(4)
        with self.lock:
            self.sock.sendall(bytes(hdr) + key + _mask(data, key))

    def recv(self) -> str:
        """Next complete text message. Answers pings; raises WSClosed when the connection ends."""
        parts, first_op = [], None
        while True:
            b1, b2 = self._read(2)
            fin, op, n = b1 & 0x80, b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._read(8))[0]
            key = self._read(4) if b2 & 0x80 else None
            data = self._read(n)
            if key:
                data = _mask(data, key)
            if op == 9:  # ping
                self.send(data, 10)
                continue
            if op == 10:  # pong
                continue
            if op == 8:  # close
                raise WSClosed("closed by server")
            if op in (1, 2):
                first_op, parts = op, [data]
            elif op == 0:
                parts.append(data)
            if fin and first_op is not None:
                msg = b"".join(parts)
                return msg.decode("utf-8", "replace") if first_op == 1 else msg.decode("latin-1")

    def close(self):
        try:
            self.send(b"", 8)
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass
