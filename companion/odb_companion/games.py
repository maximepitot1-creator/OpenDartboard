"""Game engine. The board's score stream drives it; clients only correct it.

Scores arrive in OpenDartboard notation: S1..S20, D1..D20, T1..T20,
BULL (50), OUTER (25), MISS, END (takeout / end of turn).
"""
import copy
import re
from dataclasses import dataclass, asdict

_DART_RE = re.compile(r"^([SDT])(\d{1,2})$")
PLAYER_COLORS = [
    [255, 60, 60], [60, 140, 255], [60, 220, 90], [255, 190, 0],
    [200, 80, 255], [0, 220, 220], [255, 120, 30], [255, 80, 180],
]


@dataclass
class Dart:
    code: str
    number: int  # 0 = miss, 25 = bull
    mult: int  # 0 miss, 1 single, 2 double, 3 triple
    confidence: float = 1.0
    manual: bool = False

    @property
    def value(self) -> int:
        return self.number * self.mult

    def to_dict(self):
        d = asdict(self)
        d["value"] = self.value
        return d


def parse_dart(code: str, confidence: float = 1.0, manual: bool = False) -> Dart:
    c = (code or "").strip().upper()
    if c in ("MISS", "M", "0", "S0"):
        return Dart("MISS", 0, 0, confidence, manual)
    if c in ("BULL", "DB", "D25", "50"):
        return Dart("BULL", 25, 2, confidence, manual)
    if c in ("OUTER", "SB", "S25", "25"):
        return Dart("OUTER", 25, 1, confidence, manual)
    m = _DART_RE.match(c)
    if m:
        n = int(m.group(2))
        if 1 <= n <= 20:
            return Dart(c, n, "SDT".index(m.group(1)) + 1, confidence, manual)
    raise ValueError(f"unknown dart code: {code!r}")


def dart_events(d: Dart) -> list:
    if d.code == "BULL":
        return ["bullseye"]
    if d.code == "OUTER":
        return ["outer_bull"]
    return {0: ["miss"], 1: ["single"], 2: ["double"], 3: ["triple"]}[d.mult]


# --------------------------------------------------------------- checkouts
def _all_darts():
    darts = [parse_dart(f"T{n}") for n in range(20, 0, -1)]
    darts += [parse_dart("BULL"), parse_dart("OUTER")]
    darts += [parse_dart(f"S{n}") for n in range(20, 0, -1)]
    darts += [parse_dart(f"D{n}") for n in range(20, 0, -1)]
    return darts


_FINISH_ORDER = [20, 16, 8, 18, 12, 10, 4, 2, 1, 19, 17, 15, 14, 13, 11, 9, 7, 6, 5, 3]


def _build_checkouts():
    doubles = [parse_dart(f"D{n}") for n in _FINISH_ORDER] + [parse_dart("BULL")]
    setup = _all_darts()
    table = {}  # (score, darts_left) -> [codes]
    for left in (1, 2, 3):
        for d in doubles:
            table.setdefault((d.value, left), [d.code])
    for left in (2, 3):
        for a in setup:
            for d in doubles:
                table.setdefault((a.value + d.value, left), [a.code, d.code])
    for a in setup:
        for b in setup:
            for d in doubles:
                table.setdefault((a.value + b.value + d.value, 3), [a.code, b.code, d.code])
    return table


_CHECKOUTS = None


def checkout_hint(score: int, darts_left: int):
    global _CHECKOUTS
    if score > 170 or darts_left < 1:
        return None
    if _CHECKOUTS is None:
        _CHECKOUTS = _build_checkouts()
    return _CHECKOUTS.get((score, darts_left))


# --------------------------------------------------------------- base game
class Game:
    kind = "base"
    label = "Jeu"

    def __init__(self, players, options=None):
        if not players:
            raise ValueError("at least one player")
        if len(players) > 8:
            raise ValueError("max 8 players")
        self.options = dict(options or {})
        self.players = [
            {"name": str(p)[:20] or f"Joueur {i + 1}", "color": PLAYER_COLORS[i % 8]}
            for i, p in enumerate(players)
        ]
        self.current = 0
        self.round = 1
        self.turn = []  # Dart list for the current player
        self.turn_complete = False
        self.finished = False
        self.winner = None
        self.last_turns = [[] for _ in players]  # last completed turn per player

    # subclasses implement _apply(dart) -> events and _player_view(i)
    def throw(self, dart: Dart) -> list:
        if self.finished or self.turn_complete:
            return ["ignored"]
        self.turn.append(dart)
        events = dart_events(dart) + self._apply(dart)
        if not self.finished and len(self.turn) >= 3:
            self.turn_complete = True
        if self.turn_complete and "turn_complete" not in events:
            events.append("turn_complete")
        return events

    def next_player(self) -> list:
        if self.finished:
            return []
        self._on_turn_end()
        self.last_turns[self.current] = [d.code for d in self.turn]
        self.turn = []
        self.turn_complete = False
        self.current = (self.current + 1) % len(self.players)
        if self.current == 0:
            self.round += 1
        return ["next_player"]

    def _on_turn_end(self):
        pass

    def _win(self, events):
        self.finished = True
        self.winner = self.current
        self.turn_complete = True
        events.append("game_won")

    def to_dict(self):
        return {
            "kind": self.kind,
            "label": self.label,
            "options": self.options,
            "round": self.round,
            "current": self.current,
            "turn": [d.to_dict() for d in self.turn],
            "turn_total": sum(d.value for d in self.turn),
            "turn_complete": self.turn_complete,
            "finished": self.finished,
            "winner": self.winner,
            "players": [
                {**p, "last_turn": self.last_turns[i], **self._player_view(i)}
                for i, p in enumerate(self.players)
            ],
        }


# --------------------------------------------------------------- X01
class X01(Game):
    kind = "x01"

    def __init__(self, players, options=None):
        super().__init__(players, options)
        self.start = int(self.options.get("start", 501))
        if self.start not in (101, 201, 301, 501, 701, 901):
            raise ValueError("start must be 101/201/301/501/701/901")
        self.double_out = bool(self.options.get("double_out", True))
        self.double_in = bool(self.options.get("double_in", False))
        self.options.update(start=self.start, double_out=self.double_out, double_in=self.double_in)
        self.label = f"{self.start}" + (" Double Out" if self.double_out else "")
        self.scores = [self.start] * len(self.players)
        self.opened = [not self.double_in] * len(self.players)
        self.turn_start_score = self.start
        self.turn_start_opened = self.opened[0]
        self.averages = [[0, 0] for _ in self.players]  # points, darts

    def _apply(self, d):
        i, events = self.current, []
        if len(self.turn) == 1:
            self.turn_start_score = self.scores[i]
            self.turn_start_opened = self.opened[i]
        if not self.opened[i]:
            if d.mult == 2:
                self.opened[i] = True
            else:
                return events
        new = self.scores[i] - d.value
        if new < 0 or (self.double_out and new == 1) or (new == 0 and self.double_out and d.mult != 2):
            self.scores[i] = self.turn_start_score
            self.opened[i] = self.turn_start_opened
            self.turn_complete = True
            events.append("bust")
            return events
        self.scores[i] = new
        if new == 0:
            events.append("checkout")
            self._win(events)
            return events
        if len(self.turn) == 3:
            total = self.turn_start_score - new
            if total == 180:
                events.append("score_180")
            elif total >= 100:
                events.append("ton")
        return events

    def _on_turn_end(self):
        i = self.current
        bust = self.scores[i] == self.turn_start_score and any(d.value for d in self.turn)
        pts = 0 if bust else sum(d.value for d in self.turn)
        self.averages[i][0] += pts
        self.averages[i][1] += len(self.turn)

    def _player_view(self, i):
        pts, darts = self.averages[i]
        if i == self.current and not self.finished:
            pts += self.turn_start_score - self.scores[i] if self.turn else 0
            darts += len(self.turn)
        left = 3 - len(self.turn) if i == self.current and not self.turn_complete else 3
        hint = checkout_hint(self.scores[i], left) if self.double_out else None
        return {
            "score": self.scores[i],
            "opened": self.opened[i],
            "avg3": round(pts / darts * 3, 1) if darts else 0.0,
            "checkout": hint,
        }


# --------------------------------------------------------------- Cricket
CRICKET_TARGETS = [20, 19, 18, 17, 16, 15, 25]


class Cricket(Game):
    kind = "cricket"
    label = "Cricket"

    def __init__(self, players, options=None):
        super().__init__(players, options)
        self.marks = [{t: 0 for t in CRICKET_TARGETS} for _ in self.players]
        self.points = [0] * len(self.players)

    def _apply(self, d):
        events, i = [], self.current
        if d.number not in CRICKET_TARGETS:
            return events
        for _ in range(d.mult):
            if self.marks[i][d.number] < 3:
                self.marks[i][d.number] += 1
                if self.marks[i][d.number] == 3:
                    events.append("closed")
            elif any(self.marks[j][d.number] < 3 for j in range(len(self.players)) if j != i):
                self.points[i] += d.number
                if "points" not in events:
                    events.append("points")
        if all(v == 3 for v in self.marks[i].values()) and self.points[i] >= max(self.points):
            self._win(events)
        return events

    def _player_view(self, i):
        return {"marks": {str(k): v for k, v in self.marks[i].items()}, "points": self.points[i]}


# --------------------------------------------------------------- Around the clock
class AroundTheClock(Game):
    kind = "atc"
    label = "Tour de l'horloge"

    def __init__(self, players, options=None):
        super().__init__(players, options)
        self.multiplier_skips = bool(self.options.get("multiplier_skips", False))
        self.targets = [1] * len(self.players)

    def _apply(self, d):
        events, i = [], self.current
        t = self.targets[i]
        if d.number != t:
            return events
        step = d.mult if (self.multiplier_skips and t != 25) else 1
        nt = t + step
        self.targets[i] = 25 if (t != 25 and nt > 20) else nt
        if t == 25:
            self._win(events)
        else:
            events.append("target_hit")
        return events

    def _player_view(self, i):
        return {"target": self.targets[i]}


GAMES = {"x01": X01, "cricket": Cricket, "atc": AroundTheClock}


def new_game(kind, players, options=None) -> Game:
    if kind not in GAMES:
        raise ValueError(f"unknown game: {kind}")
    return GAMES[kind](players, options)


# --------------------------------------------------------------- session with undo
class GameSession:
    """Wraps a Game with undo/edit via snapshots (game state is tiny)."""

    MAX_UNDO = 60

    def __init__(self, game: Game):
        self.game = game
        self._undo = []

    def _push(self):
        self._undo.append(copy.deepcopy(self.game))
        del self._undo[: -self.MAX_UNDO]

    def throw(self, dart: Dart) -> list:
        if self.game.finished or self.game.turn_complete:
            return ["ignored"]
        self._push()
        return self.game.throw(dart)

    def next_player(self) -> list:
        if self.game.finished:
            return []
        self._push()
        return self.game.next_player()

    def undo(self) -> bool:
        if not self._undo:
            return False
        self.game = self._undo.pop()
        return True

    def edit_dart(self, index: int, code: str) -> list:
        """Replace dart #index of the current turn and replay the rest."""
        darts = list(self.game.turn)
        if not 0 <= index < len(darts):
            raise ValueError("no such dart in current turn")
        new = parse_dart(code, manual=True)
        for _ in range(len(darts) - index):
            self.undo()
        events = []
        for d in [new] + darts[index + 1:]:
            events = self.throw(d)
        return events
