"""Fake OpenDartboard scorer: ws://0.0.0.0:13520/scores, same JSON as the real one.

Type darts on stdin (T20, D16, BULL, OUTER, MISS, END) or use --random.
    python3 tools/mock_scorer.py            # interactive
    python3 tools/mock_scorer.py --random 2 # one random dart every 2 s, END after 3
"""
import argparse
import asyncio
import json
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from odb_companion import ws  # noqa: E402

clients = set()


def message(code):
    return json.dumps({"score": code, "position": {"x": random.randint(0, 1280), "y": random.randint(0, 720)},
                       "confidence": round(random.uniform(0.7, 1.0), 2), "camera": random.randint(0, 2),
                       "processing_time": random.randint(5, 40), "timestamp": int(time.time() * 1000)})


async def emit(code):
    print(f"-> {code} ({len(clients)} client(s))", flush=True)
    for c in list(clients):
        try:
            await c.send(message(code))
        except Exception:
            clients.discard(c)


async def handle(reader, writer):
    await reader.readline()
    headers = {}
    while True:
        h = await reader.readline()
        if h in (b"\r\n", b"\n", b""):
            break
        k, _, v = h.decode().partition(":")
        headers[k.strip().lower()] = v.strip()
    c = await ws.server_handshake(reader, writer, headers)
    clients.add(c)
    while await c.recv() is not None:
        pass
    clients.discard(c)


async def random_loop(period):
    pool = [f"{m}{n}" for m in "SSSDT" for n in range(1, 21)] + ["BULL", "OUTER", "MISS"]
    while True:
        for _ in range(3):
            await asyncio.sleep(period)
            await emit(random.choice(pool))
        await asyncio.sleep(period)
        await emit("END")


async def stdin_loop():
    loop = asyncio.get_running_loop()
    while True:
        line = await loop.run_in_executor(None, sys.stdin.readline)
        if not line:
            await asyncio.Event().wait()
        for code in line.split():
            await emit(code.upper())


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=13520)
    ap.add_argument("--random", type=float, metavar="SECONDS")
    a = ap.parse_args()
    server = await asyncio.start_server(handle, "0.0.0.0", a.port)
    print(f"mock scorer on ws://0.0.0.0:{a.port}/scores", flush=True)
    async with server:
        await asyncio.gather(server.serve_forever(), random_loop(a.random) if a.random else stdin_loop())


if __name__ == "__main__":
    asyncio.run(main())
