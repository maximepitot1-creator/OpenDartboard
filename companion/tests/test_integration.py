"""End to end: fake scorer -> companion -> WebSocket client, with a fake WLED."""
import asyncio
import json
import unittest
import urllib.request

from odb_companion import ws
from odb_companion.lights import LightController
from odb_companion.server import Board


class FakeWled:
    def __init__(self):
        self.states = []

    async def post_state(self, state):
        self.states.append(state)
        return True


class Scorer:
    """Fake OpenDartboard WebSocket endpoint."""

    def __init__(self):
        self.clients = set()

    async def handle(self, reader, writer):
        await reader.readline()
        headers = {}
        while True:
            h = await reader.readline()
            if h in (b"\r\n", b""):
                break
            k, _, v = h.decode().partition(":")
            headers[k.strip().lower()] = v.strip()
        c = await ws.server_handshake(reader, writer, headers)
        self.clients.add(c)
        while await c.recv() is not None:
            pass

    async def emit(self, code):
        for c in list(self.clients):
            await c.send(json.dumps({"score": code, "position": {"x": 1, "y": 2}, "confidence": 0.9,
                                     "camera": 0, "processing_time": 10, "timestamp": 0}))


async def recv_until(client, pred, timeout=3):
    async def loop():
        while True:
            m = json.loads(await client.recv())
            if pred(m):
                return m
    return await asyncio.wait_for(loop(), timeout)


class IntegrationTest(unittest.IsolatedAsyncioTestCase):
    async def test_full_flow(self):
        scorer = Scorer()
        s_srv = await asyncio.start_server(scorer.handle, "127.0.0.1", 0)
        s_port = s_srv.sockets[0].getsockname()[1]
        wled = FakeWled()
        cfg = {"board_name": "Test", "http_host": "127.0.0.1", "http_port": 0,
               "scorer_url": f"ws://127.0.0.1:{s_port}/scores",
               "wled": {"events": {
                   "score_180": {"duration_ms": 50, "state": {"seg": [{"fx": 89}]}},
                   "triple": {"duration_ms": 50, "state": {"seg": [{"fx": 23}]}},
                   "next_player": {"duration_ms": 50, "state": {"seg": [{"fx": 2, "col": ["$player"]}]}}}}}
        board = Board(cfg, LightController(cfg["wled"], client=wled))
        h_srv = await asyncio.start_server(board.handle_http, "127.0.0.1", 0)
        port = h_srv.sockets[0].getsockname()[1]
        scorer_task = asyncio.create_task(board.scorer_loop())
        try:
            for _ in range(50):
                if board.scorer_connected:
                    break
                await asyncio.sleep(0.05)
            self.assertTrue(board.scorer_connected)

            # static files and REST
            loop = asyncio.get_running_loop()
            html = await loop.run_in_executor(None, lambda: urllib.request.urlopen(f"http://127.0.0.1:{port}/").read())
            self.assertIn(b"OpenDartboard", html)
            health = await loop.run_in_executor(None, lambda: urllib.request.urlopen(f"http://127.0.0.1:{port}/health").read())
            self.assertEqual(json.loads(health)["status"], "ok")
            with self.assertRaises(urllib.error.HTTPError):
                await loop.run_in_executor(None, lambda: urllib.request.urlopen(f"http://127.0.0.1:{port}/../server.py"))

            # phone 1 creates a game
            p1 = await ws.connect(f"ws://127.0.0.1:{port}/ws")
            await p1.send(json.dumps({"type": "hello"}))
            await recv_until(p1, lambda m: m["type"] == "state")
            await p1.send(json.dumps({"type": "new_game", "kind": "x01", "players": ["Max", "Léa"], "options": {"start": 501}}))
            ctl = await recv_until(p1, lambda m: m["type"] == "control")
            token, pin = ctl["token"], ctl["pin"]
            self.assertTrue(ctl["owner"])

            # phone 2 is a spectator, cannot act, then joins with PIN
            p2 = await ws.connect(f"ws://127.0.0.1:{port}/ws")
            await p2.send(json.dumps({"type": "undo"}))
            err = await recv_until(p2, lambda m: m["type"] == "error")
            self.assertIn("réservée", err["message"])
            await p2.send(json.dumps({"type": "new_game", "kind": "atc", "players": ["X"]}))
            await recv_until(p2, lambda m: m["type"] == "error")
            await p2.send(json.dumps({"type": "claim", "pin": "wrong"}))
            await recv_until(p2, lambda m: m["type"] == "error")
            await p2.send(json.dumps({"type": "claim", "pin": pin}))
            c2 = await recv_until(p2, lambda m: m["type"] == "control")
            self.assertEqual(c2["token"], token)

            # darts come from the scorer, both phones see them
            for code in ("T20", "T20", "T20"):
                await scorer.emit(code)
            ev = await recv_until(p1, lambda m: m["type"] == "event" and "score_180" in m["events"])
            self.assertEqual(ev["player"], "Max")
            st = await recv_until(p2, lambda m: m["type"] == "state" and m["game"]["players"][0]["score"] == 321)
            self.assertTrue(st["game"]["turn_complete"])

            # 4th dart ignored, END -> next player
            await scorer.emit("S5")
            await recv_until(p1, lambda m: m["type"] == "event" and m["events"] == ["ignored"])
            await scorer.emit("END")
            st = await recv_until(p1, lambda m: m["type"] == "state" and m["game"]["current"] == 1)
            self.assertEqual(st["game"]["players"][0]["last_turn"], ["T20", "T20", "T20"])

            # correction from phone: Léa's dart S5 was really T5
            await scorer.emit("S5")
            await recv_until(p1, lambda m: m["type"] == "state" and len(m["game"]["turn"]) == 1)
            await p1.send(json.dumps({"type": "edit_dart", "index": 0, "code": "T5", "token": token}))
            st = await recv_until(p1, lambda m: m["type"] == "state" and m["game"]["players"][1]["score"] == 486)
            self.assertTrue(st["game"]["turn"][0]["manual"])

            # lights: 180 chosen over triple; next player in Léa's color; revert to white
            await asyncio.sleep(0.2)
            fxs = [s.get("seg", [{}])[0].get("fx") for s in wled.states]
            self.assertIn(89, fxs)
            np_state = next(s for s in wled.states if s.get("seg", [{}])[0].get("fx") == 2)
            self.assertEqual(np_state["seg"][0]["col"][0], [60, 140, 255])
            self.assertEqual(wled.states[-1], board.lights.base_state("x01"))

            # end game
            await p1.send(json.dumps({"type": "end_game", "token": token}))
            st = await recv_until(p2, lambda m: m["type"] == "state" and m["game"] is None)
            self.assertTrue(st["control_free"])
            await p1.close()
            await p2.close()
        finally:
            scorer_task.cancel()
            h_srv.close()
            s_srv.close()


if __name__ == "__main__":
    unittest.main()
