"""Minimal RFC 6455 WebSocket (server + client) on asyncio, stdlib only.

Keeps the companion dependency-free on a Raspberry Pi Zero 2 W.
"""
import asyncio
import base64
import hashlib
import os
import struct
from urllib.parse import urlsplit

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_PAYLOAD = 1 << 20


def accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()


class WebSocket:
    def __init__(self, reader, writer, mask_out: bool):
        self.reader = reader
        self.writer = writer
        self.mask_out = mask_out  # clients must mask, servers must not
        self.closed = False
        self._lock = asyncio.Lock()

    async def _send_frame(self, opcode: int, payload: bytes):
        if self.closed and opcode != 0x8:
            raise ConnectionError("websocket closed")
        head = bytearray([0x80 | opcode])
        mask_bit = 0x80 if self.mask_out else 0
        n = len(payload)
        if n < 126:
            head.append(mask_bit | n)
        elif n < 65536:
            head.append(mask_bit | 126)
            head += struct.pack("!H", n)
        else:
            head.append(mask_bit | 127)
            head += struct.pack("!Q", n)
        if self.mask_out:
            mask = os.urandom(4)
            head += mask
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        async with self._lock:
            self.writer.write(bytes(head) + payload)
            await self.writer.drain()

    async def send(self, text: str):
        await self._send_frame(0x1, text.encode())

    async def recv(self):
        """Return the next text message, or None when the connection ends."""
        buf = bytearray()
        try:
            while True:
                b1, b2 = await self.reader.readexactly(2)
                fin, opcode = b1 & 0x80, b1 & 0x0F
                masked, n = b2 & 0x80, b2 & 0x7F
                if n == 126:
                    (n,) = struct.unpack("!H", await self.reader.readexactly(2))
                elif n == 127:
                    (n,) = struct.unpack("!Q", await self.reader.readexactly(8))
                if n > MAX_PAYLOAD:
                    raise ConnectionError("frame too large")
                mask = await self.reader.readexactly(4) if masked else None
                data = await self.reader.readexactly(n)
                if mask:
                    data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
                if opcode == 0x9:  # ping
                    await self._send_frame(0xA, data)
                    continue
                if opcode == 0xA:  # pong
                    continue
                if opcode == 0x8:  # close
                    await self.close()
                    return None
                buf += data
                if len(buf) > MAX_PAYLOAD:
                    raise ConnectionError("message too large")
                if fin:
                    return buf.decode("utf-8", "replace")
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            self.closed = True
            return None

    async def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            await self._send_frame(0x8, b"")
        except Exception:
            pass
        try:
            self.writer.close()
        except Exception:
            pass


async def server_handshake(reader, writer, headers: dict) -> WebSocket:
    key = headers.get("sec-websocket-key", "")
    writer.write(
        (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept_key(key)}\r\n\r\n"
        ).encode()
    )
    await writer.drain()
    return WebSocket(reader, writer, mask_out=False)


async def connect(url: str, timeout: float = 5.0) -> WebSocket:
    parts = urlsplit(url)
    host = parts.hostname or "127.0.0.1"
    port = parts.port or 80
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    key = base64.b64encode(os.urandom(16)).decode()
    writer.write(
        (
            f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        ).encode()
    )
    await writer.drain()
    status = await asyncio.wait_for(reader.readline(), timeout)
    if b" 101 " not in status:
        writer.close()
        raise ConnectionError(f"handshake refused: {status!r}")
    headers = {}
    while True:
        line = await asyncio.wait_for(reader.readline(), timeout)
        if line in (b"\r\n", b"\n", b""):
            break
        k, _, v = line.decode().partition(":")
        headers[k.strip().lower()] = v.strip()
    if headers.get("sec-websocket-accept") != accept_key(key):
        writer.close()
        raise ConnectionError("bad Sec-WebSocket-Accept")
    return WebSocket(reader, writer, mask_out=True)
