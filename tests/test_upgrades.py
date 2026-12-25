"""Regression tests for connected coach/engine upgrades."""

import subprocess
import sys
import unittest
from pathlib import Path

from coach.review import THEME_FORK, classify_theme, explain_mistake
from coach.voice import tts
from engine.board import Board
from engine.search import search
from engine.tt import TranspositionTable
from engine.uci import parse_move

ROOT = Path(__file__).resolve().parent.parent


class UpgradeTests(unittest.TestCase):
    def test_search_emits_multi_move_pv(self):
        tt = TranspositionTable()
        res = search(Board(), max_depth=4, tt=tt)
        self.assertIsNotNone(res.best_move)
        self.assertGreaterEqual(len(res.pv), 2)
        self.assertEqual(res.pv[0], res.best_move)

    def test_explain_mistake_detects_knight_fork(self):
        # White knight on d5 can jump to c7 forking king (e8) and rook (a8).
        fen = "r3k3/8/8/3N4/8/8/8/4K3 w - - 0 1"
        board = Board(fen)
        best = parse_move(board, "d5c7")
        played = parse_move(board, "d5b4")
        self.assertEqual(classify_theme(board, played, best, 500), THEME_FORK)
        msg = explain_mistake(board, played, best, 500)
        self.assertIn("fork", msg.lower())
        self.assertIn("d5c7", msg)

    def test_explain_mistake_detects_hanging_piece(self):
        # White queen moves to a square attacked by Black rook and undefended.
        fen = "4k3/8/8/8/3r4/8/8/3QK3 w - - 0 1"
        board = Board(fen)
        played = parse_move(board, "d1d3")
        best = parse_move(board, "d1d4")
        msg = explain_mistake(board, played, best, 900)
        self.assertTrue(msg)
        self.assertIn("d1d4", msg)

    def test_uci_handles_utf8_bom_and_builtin_evalfile(self):
        proc = subprocess.Popen(
            [sys.executable, "main.py", "uci"],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=False,
        )
        out, err = proc.communicate(
            b"\xef\xbb\xbfuci\nsetoption name EvalFile value builtin\nisready\nquit\n",
            timeout=15,
        )
        text = out.decode("utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0, err.decode("utf-8", errors="replace"))
        self.assertIn("id name EliLainChessEng", text)
        self.assertIn("uciok", text)
        self.assertIn("loaded EvalFile", text)
        self.assertIn("readyok", text)

    def test_tts_backend_detected_on_windows(self):
        backend = tts.choose_backend()
        if sys.platform == "win32":
            self.assertIn(backend, ("pyttsx3", "sapi"))

    def test_opening_book_returns_legal_move(self):
        from engine import book
        from engine.movegen import generate_legal_moves
        b = Board()
        mv, name = book.lookup(b, preferred_style="aggressive")
        self.assertIsNotNone(mv)
        self.assertTrue(name)
        self.assertIn(mv, generate_legal_moves(b))

    def test_behavior_modes_and_presets(self):
        from engine.strength import BEHAVIORS, from_elo
        for b in BEHAVIORS:
            s = from_elo(1200, b)
            self.assertEqual(s.behavior, b)
        self.assertEqual(from_elo(1200, "punisher").blunder_rate, 0.0)
        self.assertGreater(from_elo(1500, "teacher").blunder_rate, from_elo(1500, "solid").blunder_rate)

    def test_endgame_mop_up_prefers_cornered_king(self):
        from engine.eval import handcrafted_evaluate
        center = Board("4K3/8/8/4k3/8/8/4Q3/8 w - - 0 1")
        corner = Board("k7/8/1K6/8/8/8/1Q6/8 w - - 0 1")
        self.assertGreater(handcrafted_evaluate(corner), handcrafted_evaluate(center))

    def test_discuss_offline_answers(self):
        from coach.discuss import discuss
        reply, facts, mode = discuss(Board(), "What are the top 3 lines?", depth=2)
        self.assertEqual(mode, "offline")
        self.assertIn("1.", reply)
        self.assertGreaterEqual(len(facts["top3"]), 2)

        t_reply, _, _ = discuss(Board(), "Any threats or hanging pieces?", depth=2)
        self.assertIn("Best reply", t_reply)

    def test_win32_capture_region_zero_dep(self):
        if sys.platform != "win32":
            self.skipTest("Win32 GDI capture test")
        from coach.screen_reader.capture import capture_region
        img = capture_region(0, 0, 32, 32)
        self.assertEqual(img.width, 32)
        self.assertEqual(img.height, 32)
        self.assertEqual(len(img.pixels), 32 * 32 * 3)

    def test_uci_new_options_multipv_and_behavior(self):
        proc = subprocess.Popen(
            [sys.executable, "main.py", "uci"],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=False,
        )
        out, err = proc.communicate(
            b"uci\nsetoption name CoachBehavior value teacher\n"
            b"setoption name OwnBook value false\n"
            b"setoption name MultiPV value 3\n"
            b"position startpos\ngo depth 2\nquit\n",
            timeout=15,
        )
        text = out.decode("utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0, err.decode("utf-8", errors="replace"))
        self.assertIn("option name CoachBehavior", text)
        self.assertIn("option name OwnBook", text)
        self.assertIn("option name MultiPV", text)
        self.assertIn("option name TurboNative", text)

    def test_native_c11_turbo_bridge(self):
        from engine import native
        nat = native.get_native()
        if nat is None:
            self.skipTest("native C11 core unavailable on this host")
        try:
            nodes, _ms, nps = nat.perft(Board(), 4)
            self.assertEqual(nodes, 197281)
            self.assertGreater(nps, 5_000_000)
            res = native.turbo_search(Board(), max_depth=7, multi_pv=3, exact_root=True)
            self.assertIsNotNone(res.best_move)
            self.assertGreaterEqual(len(res.root_scores), 2)
        finally:
            nat.close()

    def test_live_coach_watches_only_player_color(self):
        import tempfile
        from coach.live import LiveCoach
        from coach.screen_reader.templates import load_templates
        from tests.helpers.board_render import render_board, save_template_set

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp) / "pieces"
            save_template_set(tdir)
            templates = load_templates(tdir)
            coach = LiveCoach(templates, castling="KQkq", depth=1,
                              player_color="w", show_hints=True, use_native=False)

            # Frame 1: start position (White's turn -> hint)
            r1 = coach.on_image(render_board(Board()))
            self.assertTrue(r1.is_player_turn)
            self.assertIsNotNone(r1.best)

            # Frame 2: White plays e2e4 (player move -> reviewed)
            b = Board()
            b.make_move(parse_move(b, "e2e4"))
            r2 = coach.on_image(render_board(b))
            self.assertTrue(r2.is_player_move)
            self.assertIn(r2.kind, ("good", "ok", "inaccuracy", "blunder"))
            self.assertIsNone(r2.best)  # Opponent's turn -> no hint arrow!

            # Frame 3: Black plays a terrible blunder g7g5 (opponent -> NOT judged or journaled!)
            j_before = len(coach.journal)
            b.make_move(parse_move(b, "g7g5"))
            r3 = coach.on_image(render_board(b))
            self.assertEqual(r3.kind, "opponent")
            self.assertFalse(r3.is_player_move)
            self.assertEqual(len(coach.journal), j_before)
            self.assertIsNotNone(r3.best)  # Back to White's turn -> hint ready!

    def test_web_api_end_to_end(self):
        import json
        import urllib.request
        from coach.web_server import start_server

        srv, url, _ev, state = start_server()
        try:
            def get(path):
                return urllib.request.urlopen(url + path, timeout=15).read().decode("utf-8")

            def post(path, body):
                req = urllib.request.Request(
                    url + path,
                    data=json.dumps(body).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                return json.loads(urllib.request.urlopen(req, timeout=20).read().decode("utf-8"))

            st = json.loads(get("api/state"))
            self.assertIn("capturedByWhite", st)
            self.assertIn("materialDiff", st)

            # Move -> hint -> undo -> PGN export
            mv = post("api/move", {"move": "e2e4"})
            self.assertGreaterEqual(len(mv["history"]), 1)
            pgn = get("api/pgn")
            self.assertIn("1. e2e4", pgn)

            hint = post("api/hint", {})
            self.assertTrue(hint["arrows"])
            undone = post("api/undo", {})
            self.assertEqual(len(undone["history"]), 0)

            # Discuss endgame awareness
            post("api/new", {"fen": "4k3/8/8/8/8/8/4Q3/4K3 w - - 0 1", "mode": "analysis"})
            d = post("api/discuss", {"question": "What's the plan?", "source": "play"})
            self.assertIn("KQ vs K", d["reply"])

            # Vision reset
            self.assertTrue(post("api/vision/reset", {})["ok"])
            self.assertTrue(post("api/llm/ping", {"llmUrl": ""})["status"])
        finally:
            if state._vision_overlay is not None:
                state._vision_overlay.close()
            srv.shutdown()
            srv.server_close()

    def test_calibrate_overwrite_and_explicit_bbox(self):
        import tempfile
        from coach.screen_reader.calibrate import calibrate
        from tests.helpers.board_render import render_board

        with tempfile.TemporaryDirectory() as tmp:
            img = render_board(Board())
            bbox = (0, 0, img.width, img.height)
            s1 = calibrate(img, Board.START_FEN, tmp, theme="t", bbox=bbox, overwrite=True)
            s2 = calibrate(img, Board.START_FEN, tmp, theme="t", bbox=bbox, overwrite=True)
            self.assertEqual(len(s1), 12)
            self.assertEqual(len(s2), 12)


if __name__ == "__main__":
    unittest.main()
