import unittest

from odb_companion.games import GameSession, checkout_hint, new_game, parse_dart


def play(s, codes):
    ev = []
    for c in codes.split():
        ev = s.next_player() if c == "/" else s.throw(parse_dart(c))
    return ev


class ParseTest(unittest.TestCase):
    def test_codes(self):
        self.assertEqual(parse_dart("T20").value, 60)
        self.assertEqual(parse_dart("d16").value, 32)
        self.assertEqual(parse_dart("BULL").value, 50)
        self.assertEqual(parse_dart("OUTER").value, 25)
        self.assertEqual(parse_dart("MISS").value, 0)
        for bad in ("T25", "S21", "X3", "", "END"):
            with self.assertRaises(ValueError):
                parse_dart(bad)


class X01Test(unittest.TestCase):
    def test_180_and_turn_complete(self):
        s = GameSession(new_game("x01", ["A", "B"], {"start": 501}))
        ev = play(s, "T20 T20 T20")
        self.assertIn("score_180", ev)
        self.assertEqual(s.game.scores[0], 321)
        self.assertTrue(s.game.turn_complete)
        self.assertEqual(s.throw(parse_dart("T20")), ["ignored"])
        s.next_player()
        self.assertEqual(s.game.current, 1)

    def test_bust_reverts_turn(self):
        s = GameSession(new_game("x01", ["A"], {"start": 101}))
        ev = play(s, "T20 T20")  # 101-60=41, then -60 -> bust
        self.assertIn("bust", ev)
        self.assertEqual(s.game.scores[0], 101)
        self.assertTrue(s.game.turn_complete)

    def test_double_out_rules(self):
        s2 = GameSession(new_game("x01", ["A"], {"start": 101}))
        play(s2, "T20 S1 S20")  # 20 left
        s2.next_player()
        self.assertIn("bust", s2.throw(parse_dart("S20")))  # 0 on single -> bust
        s2.next_player()
        self.assertIn("bust", s2.throw(parse_dart("S19")))  # leaves 1 -> bust
        s2.next_player()
        ev = s2.throw(parse_dart("D10"))
        self.assertIn("game_won", ev)
        self.assertTrue(s2.game.finished)

    def test_bull_finishes(self):
        s = GameSession(new_game("x01", ["A"], {"start": 101}))
        play(s, "S1 S20 S20")
        s.next_player()
        self.assertEqual(s.game.scores[0], 60)
        self.assertIn("game_won", play(s, "S10 BULL"))

    def test_single_out(self):
        s = GameSession(new_game("x01", ["A"], {"start": 101, "double_out": False}))
        play(s, "T20 S20 S1")
        s.next_player()
        self.assertIn("game_won", play(s, "S20"))

    def test_undo_and_edit(self):
        s = GameSession(new_game("x01", ["A", "B"], {"start": 501}))
        play(s, "S20 S5 S1")
        s.edit_dart(1, "T20")
        self.assertEqual([d.code for d in s.game.turn], ["S20", "T20", "S1"])
        self.assertEqual(s.game.scores[0], 501 - 81)
        s.undo()
        self.assertEqual(s.game.scores[0], 501 - 80)
        self.assertEqual(len(s.game.turn), 2)

    def test_checkout_hints(self):
        self.assertEqual(checkout_hint(170, 3), ["T20", "T20", "BULL"])
        self.assertEqual(checkout_hint(40, 1), ["D20"])
        self.assertIsNone(checkout_hint(169, 3))
        self.assertIsNone(checkout_hint(171, 3))
        h = checkout_hint(100, 2)
        self.assertEqual(sum(parse_dart(c).value for c in h), 100)
        self.assertTrue(h[-1].startswith("D") or h[-1] == "BULL")


class CricketTest(unittest.TestCase):
    def test_close_score_win(self):
        s = GameSession(new_game("cricket", ["A", "B"]))
        self.assertIn("closed", s.throw(parse_dart("T20")))
        self.assertIn("points", play(s, "S20 S20"))
        self.assertEqual(s.game.points[0], 40)
        s.next_player()
        play(s, "T20 S5 S5")  # B closes 20
        s.next_player()
        play(s, "S20")  # everyone closed 20 -> no points
        self.assertEqual(s.game.points[0], 40)
        s.undo()
        ev = []
        for turn in ("T19 T18 T17", "T16 T15 OUTER", "BULL"):
            if s.game.turn:
                s.next_player()
                s.next_player()  # skip B
            ev = play(s, turn)
        self.assertIn("game_won", ev)
        self.assertEqual(s.game.winner, 0)

    def test_no_win_when_behind(self):
        s = GameSession(new_game("cricket", ["A", "B"]))
        g = s.game
        g.marks[0] = {t: 3 for t in g.marks[0]}
        g.marks[0][15] = 2
        g.points = [0, 50]
        ev = s.throw(parse_dart("S15"))
        self.assertNotIn("game_won", ev)


class ATCTest(unittest.TestCase):
    def test_progress_and_win(self):
        s = GameSession(new_game("atc", ["A"]))
        g = s.game
        play(s, "S1 S3 D2")
        self.assertEqual(g.targets[0], 3)
        g.targets[0] = 20
        s.next_player()
        self.assertIn("target_hit", play(s, "T20"))
        self.assertEqual(g.targets[0], 25)
        self.assertIn("game_won", play(s, "OUTER"))

    def test_multiplier_skips(self):
        s = GameSession(new_game("atc", ["A"], {"multiplier_skips": True}))
        play(s, "T1")
        self.assertEqual(s.game.targets[0], 4)


if __name__ == "__main__":
    unittest.main()
