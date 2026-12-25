"""Drive the UCI front end as a real GUI would: over stdin/stdout.

Each test starts the engine as a subprocess (exactly how a chess GUI
talks to it), writes commands, and reads the protocol replies.
"""

import pathlib
import subprocess
import sys
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


class UciSession:
    def __init__(self):
        self.proc = subprocess.Popen(
            [sys.executable, "main.py", "uci"],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def send(self, line):
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()

    def read_until(self, prefix, timeout=30):
        """Read lines until one starts with ``prefix``; return all lines."""
        lines = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            line = self.proc.stdout.readline()
            if not line:
                break
            line = line.rstrip("\n")
            lines.append(line)
            if line.startswith(prefix):
                return lines
        raise AssertionError(f"never saw {prefix!r}; got {lines!r}")

    def close(self):
        try:
            self.send("quit")
        except BrokenPipeError:
            pass
        self.proc.wait(timeout=30)
        self.proc.stdin.close()
        self.proc.stdout.close()
        self.proc.stderr.close()


class UciTests(unittest.TestCase):
    def setUp(self):
        self.session = UciSession()

    def tearDown(self):
        self.session.close()

    def test_handshake(self):
        s = self.session
        s.send("uci")
        lines = s.read_until("uciok")
        self.assertTrue(any(line.startswith("id name EliLainChessEng") for line in lines))
        s.send("isready")
        s.read_until("readyok")

    def test_go_returns_bestmove(self):
        s = self.session
        s.send("uci")
        s.read_until("uciok")
        s.send("position startpos moves e2e4 e7e5")
        s.send("go depth 2")
        lines = s.read_until("bestmove")
        self.assertTrue(any(line.startswith("info depth") for line in lines))

    def test_position_fen_with_moves(self):
        s = self.session
        s.send("uci")
        s.read_until("uciok")
        kiwipete = "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"
        s.send(f"position fen {kiwipete} moves e1g1")
        s.send("d")
        lines = s.read_until("FEN:")
        fen = next(line for line in lines if line.startswith("FEN:"))
        # Castled: king on g1, rook on f1, White's rights gone.
        self.assertIn("R4RK1 b kq", fen)

    def test_perft_command(self):
        s = self.session
        s.send("uci")
        s.read_until("uciok")
        s.send("position startpos")
        s.send("perft 3")
        lines = s.read_until("8902")
        self.assertEqual(lines[-1], "8902")

    def test_stop_interrupts_search(self):
        s = self.session
        s.send("uci")
        s.read_until("uciok")
        s.send("position startpos")
        s.send("go infinite")
        time.sleep(0.2)
        s.send("stop")
        lines = s.read_until("bestmove", timeout=10)
        self.assertTrue(lines[-1].startswith("bestmove"))

    def test_movetime_returns_quickly(self):
        s = self.session
        s.send("uci")
        s.read_until("uciok")
        s.send("position startpos")
        start = time.monotonic()
        s.send("go movetime 100")
        s.read_until("bestmove", timeout=10)
        self.assertLess(time.monotonic() - start, 5)

    def test_go_while_searching_does_not_deadlock(self):
        # A second 'go' must stop the running search instead of joining it
        # forever (the old behaviour deadlocked the whole engine).
        s = self.session
        s.send("uci")
        s.read_until("uciok")
        s.send("position startpos")
        s.send("go infinite")
        time.sleep(0.2)
        s.send("go depth 1")
        s.read_until("bestmove", timeout=15)
        s.send("stop")

    def test_malformed_input_is_ignored(self):
        s = self.session
        s.send("uci")
        s.read_until("uciok")
        s.send("position startpos moves e2e4 zz9z")
        s.send("go depth")   # missing value
        s.send("perft x")    # not a number
        s.send("isready")
        s.read_until("readyok")

    def test_evalfile_option_loads_nnue(self):
        s = self.session
        s.send("uci")
        s.read_until("uciok")
        s.send("setoption name EvalFile value weights/nnue_tiny.json")
        s.send("isready")
        s.read_until("readyok")
        s.send("position startpos")
        s.send("go depth 2")
        s.read_until("bestmove")

    def test_strength_options_are_declared_and_accepted(self):
        s = self.session
        s.send("uci")
        lines = s.read_until("uciok")
        self.assertTrue(any("option name UCI_LimitStrength" in line for line in lines))
        self.assertTrue(any("option name UCI_Elo" in line for line in lines))
        s.send("setoption name UCI_LimitStrength value true")
        s.send("setoption name UCI_Elo value 600")
        s.send("position startpos")
        s.send("go depth 2")
        s.read_until("bestmove")


if __name__ == "__main__":
    unittest.main()
