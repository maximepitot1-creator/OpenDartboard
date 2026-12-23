"""WLED ring-light control driven by game events.

The ring light is also the cameras' light source, so every animation is
short and always ends by restoring `detection_state` (steady white).
"""
import asyncio
import copy
import json
import logging

log = logging.getLogger("lights")

# Highest priority first: one dart can raise several events (triple + 180 + win).
DEFAULT_PRIORITY = [
    "game_won", "score_180", "bust", "checkout", "ton", "closed", "bullseye",
    "target_hit", "triple", "outer_bull", "points", "double", "next_player",
    "game_start", "miss", "single",
]


class WledClient:
    def __init__(self, host: str, port: int = 80, timeout: float = 1.5):
        self.host, self.port, self.timeout = host, port, timeout

    async def post_state(self, state: dict) -> bool:
        body = json.dumps(state).encode()
        req = (
            f"POST /json/state HTTP/1.1\r\nHost: {self.host}\r\n"
            "Content-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
        ).encode() + body
        try:
            r, w = await asyncio.wait_for(asyncio.open_connection(self.host, self.port), self.timeout)
            w.write(req)
            await w.drain()
            status = await asyncio.wait_for(r.readline(), self.timeout)
            w.close()
            ok = b" 200 " in status
            if not ok:
                log.warning("WLED replied %r", status)
            return ok
        except (OSError, asyncio.TimeoutError) as e:
            log.warning("WLED unreachable (%s:%s): %s", self.host, self.port, e)
            return False


def _substitute(obj, color):
    """Replace the string "$player" by the current player's [r,g,b]."""
    if obj == "$player":
        return list(color)
    if isinstance(obj, list):
        return [_substitute(x, color) for x in obj]
    if isinstance(obj, dict):
        return {k: _substitute(v, color) for k, v in obj.items()}
    return obj


class LightController:
    def __init__(self, cfg: dict, client=None):
        self.cfg = cfg or {}
        self.enabled = bool(self.cfg.get("enabled")) and bool(self.cfg.get("host"))
        self.client = client or (
            WledClient(self.cfg.get("host", ""), int(self.cfg.get("port", 80)),
                       float(self.cfg.get("timeout_s", 1.5)))
            if self.enabled else None
        )
        if client is not None:
            self.enabled = True
        self.priority = self.cfg.get("priority", DEFAULT_PRIORITY)
        self._revert_task = None
        self._game_kind = None

    def _game_cfg(self, kind):
        return (self.cfg.get("games") or {}).get(kind or "", {})

    def base_state(self, kind=None):
        """Steady light for a running game (must suit the cameras)."""
        return self._game_cfg(kind).get("detection_state") or self.cfg.get("detection_state") or {
            "on": True, "bri": 255, "transition": 0,
            "seg": [{"fx": 0, "col": [[255, 255, 255]]}],
        }

    def pick(self, events, kind):
        """Choose the effect for a batch of events: per-game override, then global."""
        game_events = self._game_cfg(kind).get("events", {})
        global_events = self.cfg.get("events", {})
        for name in self.priority:
            if name in events:
                eff = game_events.get(name, global_events.get(name))
                if eff:  # null / {} in config disables the event
                    return name, eff
        return None, None

    async def _send(self, state):
        if self.enabled:
            await self.client.post_state(state)

    def _cancel_revert(self):
        if self._revert_task and not self._revert_task.done():
            self._revert_task.cancel()
        self._revert_task = None

    async def _revert_later(self, delay_s, kind):
        try:
            await asyncio.sleep(delay_s)
            await self._send(self.base_state(kind))
        except asyncio.CancelledError:
            pass

    async def on_events(self, events, kind, player_color):
        if not self.enabled:
            return None
        name, eff = self.pick(events, kind)
        if not eff:
            return None
        state = _substitute(copy.deepcopy(eff.get("state", {})), player_color)
        self._cancel_revert()
        await self._send(state)
        dur = int(eff.get("duration_ms", 1500))
        if dur > 0:
            self._revert_task = asyncio.create_task(self._revert_later(dur / 1000, kind))
        return name

    async def game_started(self, kind, player_color):
        self._game_kind = kind
        played = await self.on_events(["game_start"], kind, player_color)
        if not played:
            self._cancel_revert()
            await self._send(self.base_state(kind))

    async def idle(self):
        """No game running: attract animation (safe, nobody is throwing)."""
        self._game_kind = None
        self._cancel_revert()
        await self._send(self.cfg.get("idle_state") or self.base_state())
