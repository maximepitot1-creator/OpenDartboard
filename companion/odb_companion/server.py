"""Board server: listens to OpenDartboard, runs the game, serves the web client."""
import asyncio
import json
import logging
import mimetypes
import random
import secrets
import shutil
import socket
import time
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

from . import __version__, ws
from .games import GameSession, new_game, parse_dart
from .lights import LightController

log = logging.getLogger("board")
WEB_DIR = Path(__file__).resolve().parent.parent / "web"


def local_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no packet is sent
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class Board:
    def __init__(self, cfg: dict, lights: LightController = None):
        self.cfg = cfg
        self.name = cfg.get("board_name", "Cible 1")
        self.session = None
        self.owner_token = None
        self.pin = None
        self.last_activity = 0.0
        self.clients = set()
        self.scorer_connected = False
        self.lights = lights or LightController(cfg.get("wled", {}))
        self.idle_release_s = 60 * float(cfg.get("idle_release_min", 15))
        self.auto_next_on_end = bool(cfg.get("auto_next_on_end", True))
        self.recent = []  # last raw scorer messages, for the debug panel

    # ------------------------------------------------------------ helpers
    def public_url(self) -> str:
        if self.cfg.get("public_url"):
            return self.cfg["public_url"]
        port = int(self.cfg.get("http_port", 8080))
        return f"http://{local_ip()}" + ("" if port == 80 else f":{port}") + "/"

    def _control_free(self) -> bool:
        if self.session is None or self.session.game.finished:
            return True
        return time.monotonic() - self.last_activity > self.idle_release_s

    def state(self) -> dict:
        return {
            "type": "state",
            "board": self.name,
            "version": __version__,
            "scorer_connected": self.scorer_connected,
            "wled_enabled": self.lights.enabled,
            "control_free": self._control_free(),
            "game": self.session.game.to_dict() if self.session else None,
        }

    async def broadcast(self, msg: dict):
        data = json.dumps(msg)
        for c in list(self.clients):
            try:
                await c.send(data)
            except Exception:
                self.clients.discard(c)

    async def _after_change(self, events, dart=None):
        g = self.session.game
        self.last_activity = time.monotonic()
        await self.broadcast(self.state())
        shown = [e for e in events if e not in ("ignored",)]
        if shown:
            await self.broadcast({"type": "event", "events": shown,
                                  "dart": dart.to_dict() if dart else None,
                                  "player": g.players[g.current]["name"]})
            color = g.players[g.current]["color"]
            asyncio.create_task(self.lights.on_events(shown, g.kind, color))

    # ------------------------------------------------------------ scorer input
    async def on_scorer_message(self, msg: dict):
        code = str(msg.get("score", "")).upper()
        self.recent = (self.recent + [msg])[-20:]
        if self.session is None:
            return
        if code == "END":
            g = self.session.game
            if self.auto_next_on_end and (g.turn or g.turn_complete) and not g.finished:
                events = self.session.next_player()
                await self._after_change(events)
            return
        try:
            dart = parse_dart(code, float(msg.get("confidence", 1.0)))
        except ValueError:
            log.warning("ignored scorer message %r", msg)
            return
        events = self.session.throw(dart)
        if events == ["ignored"]:
            await self.broadcast({"type": "event", "events": ["ignored"], "dart": dart.to_dict()})
            return
        await self._after_change(events, dart)

    async def scorer_loop(self):
        url = self.cfg.get("scorer_url", "ws://127.0.0.1:13520/scores")
        delay = 1
        while True:
            try:
                conn = await ws.connect(url)
                log.info("connected to scorer %s", url)
                self.scorer_connected, delay = True, 1
                await self.broadcast(self.state())
                while True:
                    text = await conn.recv()
                    if text is None:
                        break
                    try:
                        await self.on_scorer_message(json.loads(text))
                    except json.JSONDecodeError:
                        log.warning("bad JSON from scorer: %r", text[:200])
            except (OSError, ConnectionError, asyncio.TimeoutError) as e:
                log.info("scorer not reachable (%s), retry in %ss", e, delay)
            if self.scorer_connected:
                self.scorer_connected = False
                await self.broadcast(self.state())
            await asyncio.sleep(delay)
            delay = min(delay * 2, 10)

    # ------------------------------------------------------------ client commands
    async def on_client_command(self, client, msg: dict):
        t = msg.get("type")
        token = msg.get("token")
        is_owner = self.owner_token is not None and secrets.compare_digest(str(token or ""), self.owner_token)

        if t == "hello":
            await client.send(json.dumps({"type": "control", "owner": is_owner,
                                          "pin": self.pin if is_owner else None}))
            await client.send(json.dumps(self.state()))
            return

        if t == "claim":  # join control with the PIN shown on the owner's phone
            if self.pin and str(msg.get("pin", "")) == self.pin:
                await client.send(json.dumps({"type": "control", "owner": True,
                                              "token": self.owner_token, "pin": self.pin}))
            else:
                await client.send(json.dumps({"type": "error", "message": "Code PIN incorrect"}))
            return

        if t == "new_game":
            if not (is_owner or self._control_free()):
                await client.send(json.dumps({"type": "error", "message":
                    "Une partie est en cours sur cette cible. Demandez le code PIN aux joueurs."}))
                return
            players = [p.strip() for p in msg.get("players", []) if str(p).strip()]
            try:
                game = new_game(msg.get("kind", "x01"), players, msg.get("options", {}))
            except (ValueError, TypeError) as e:
                await client.send(json.dumps({"type": "error", "message": str(e)}))
                return
            self.session = GameSession(game)
            if not is_owner:
                self.owner_token = secrets.token_urlsafe(16)
                self.pin = f"{random.SystemRandom().randint(0, 9999):04d}"
            await client.send(json.dumps({"type": "control", "owner": True,
                                          "token": self.owner_token, "pin": self.pin}))
            self.last_activity = time.monotonic()
            await self.broadcast(self.state())
            await self.broadcast({"type": "event", "events": ["game_start"]})
            asyncio.create_task(self.lights.game_started(game.kind, game.players[0]["color"]))
            return

        if not is_owner or self.session is None:
            await client.send(json.dumps({"type": "error", "message": "Action réservée aux joueurs de la partie"}))
            return

        try:
            if t == "next_player":
                await self._after_change(self.session.next_player())
            elif t == "undo":
                if self.session.undo():
                    await self._after_change([])
            elif t == "manual_dart":
                dart = parse_dart(msg.get("code", ""), manual=True)
                await self._after_change(self.session.throw(dart), dart)
            elif t == "edit_dart":
                events = self.session.edit_dart(int(msg.get("index", -1)), msg.get("code", ""))
                await self._after_change([e for e in events if e == "game_won"])
            elif t == "end_game":
                self.session = None
                self.owner_token = self.pin = None
                await self.broadcast({"type": "control", "owner": False, "pin": None})
                await self.broadcast(self.state())
                asyncio.create_task(self.lights.idle())
            else:
                await client.send(json.dumps({"type": "error", "message": f"commande inconnue: {t}"}))
        except ValueError as e:
            await client.send(json.dumps({"type": "error", "message": str(e)}))

    # ------------------------------------------------------------ HTTP
    async def handle_http(self, reader, writer):
        try:
            line = await asyncio.wait_for(reader.readline(), 10)
            parts = line.decode("latin-1").split()
            if len(parts) < 2:
                writer.close()
                return
            method, target = parts[0], parts[1]
            headers = {}
            for _ in range(100):
                h = await asyncio.wait_for(reader.readline(), 10)
                if h in (b"\r\n", b"\n", b""):
                    break
                k, _, v = h.decode("latin-1").partition(":")
                headers[k.strip().lower()] = v.strip()
            url = urlsplit(target)
            if url.path == "/ws" and headers.get("upgrade", "").lower() == "websocket":
                await self._serve_ws(reader, writer, headers)
                return
            if method != "GET":
                return await self._respond(writer, 405, b"method not allowed", "text/plain")
            await self._route(writer, url.path, parse_qs(url.query))
        except (asyncio.TimeoutError, ConnectionError, OSError):
            pass
        finally:
            try:
                writer.close()
            except Exception:
                pass

    async def _serve_ws(self, reader, writer, headers):
        client = await ws.server_handshake(reader, writer, headers)
        self.clients.add(client)
        try:
            while True:
                text = await client.recv()
                if text is None:
                    break
                try:
                    msg = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if isinstance(msg, dict):
                    await self.on_client_command(client, msg)
        finally:
            self.clients.discard(client)

    async def _route(self, writer, path, query):
        if path == "/health":
            return await self._json(writer, {"status": "ok", "service": "OpenDartboard Companion"})
        if path == "/api/state":
            return await self._json(writer, self.state())
        if path == "/api/info":
            return await self._json(writer, {"board": self.name, "url": self.public_url(),
                                             "version": __version__, "recent_scores": self.recent})
        if path == "/qr.svg":
            return await self._qr(writer, query)
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        f = (WEB_DIR / rel).resolve()
        if WEB_DIR not in f.parents or not f.is_file():
            return await self._respond(writer, 404, b"not found", "text/plain")
        ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        if f.suffix == ".webmanifest":
            ctype = "application/manifest+json"
        await self._respond(writer, 200, f.read_bytes(), ctype)

    async def _qr(self, writer, query):
        if not shutil.which("qrencode"):
            return await self._respond(writer, 501, b"Install qrencode: sudo apt install qrencode", "text/plain")
        if query.get("wifi"):
            w = self.cfg.get("wifi_qr")
            if not w or not w.get("ssid"):
                return await self._respond(writer, 404, b"no wifi_qr in config", "text/plain")
            esc = lambda s: "".join("\\" + c if c in '\\;,":' else c for c in str(s))
            data = f"WIFI:T:{w.get('security', 'WPA')};S:{esc(w['ssid'])};P:{esc(w.get('password', ''))};;"
        else:
            data = self.public_url()
        proc = await asyncio.create_subprocess_exec(
            "qrencode", "-t", "SVG", "-m", "2", "-o", "-", data,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await proc.communicate()
        await self._respond(writer, 200 if proc.returncode == 0 else 500, out, "image/svg+xml")

    async def _json(self, writer, obj):
        await self._respond(writer, 200, json.dumps(obj).encode(), "application/json")

    async def _respond(self, writer, code, body: bytes, ctype):
        reason = {200: "OK", 404: "Not Found", 405: "Method Not Allowed", 500: "Error", 501: "Not Implemented"}
        writer.write(
            (f"HTTP/1.1 {code} {reason.get(code, '')}\r\nContent-Type: {ctype}\r\n"
             f"Content-Length: {len(body)}\r\nCache-Control: no-cache\r\nConnection: close\r\n\r\n").encode()
            + body)
        await writer.drain()

    # ------------------------------------------------------------ run
    async def run(self):
        host = self.cfg.get("http_host", "0.0.0.0")
        port = int(self.cfg.get("http_port", 8080))
        server = await asyncio.start_server(self.handle_http, host, port)
        log.info("web client on %s (board '%s')", self.public_url(), self.name)
        asyncio.create_task(self.lights.idle())
        async with server:
            await asyncio.gather(server.serve_forever(), self.scorer_loop())
