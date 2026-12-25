# EliLainChessEng

A zero-dependency desktop chess engine and real-time coaching suite combining a
clean-room **C11 bitboard core** (`elilain_core`), a readable **pure-Python 0x88
engine**, a **player-only screen-reading live coach**, a **click-through arrow
overlay**, and a HiDPI **Copland OS / Lain-inspired** desktop app.

> **Pure standard library by default.** No `numpy`, `PIL`, `scipy`, or web
> frameworks are required to run the engine, UCI loop, screen reader, HTTP/SVG
> UI, or Windows single-file `.exe`.

## Highlights

- **Fast Native Bitboard Core (`native/elilain_core.c`)**
  - Clean-room C11 bitboard engine (PVS, aspiration windows, null-move &
    futility pruning, LMR, killers/history, tapered MG/EG eval, TT, repetition &
    50-move detection, `MultiPV`, opening book).
  - Reaches **58.5M nps** on `startpos perft(5)` (`4,865,609` nodes in `83.2 ms`,
    compiled with GCC 14.2 `-O3 -march=native -flto` on WSL2 Linux).
  - Connects silently over persistent UCI via `engine/native.py` and falls back
    automatically to the pure-Python 0x88 engine wherever no native binary is
    present.
- **HiDPI Vector SVG Desktop UI (`coach/web_server.py` + `coach/web_ui/`)**
  - Launched in a standalone frameless Microsoft Edge/Chrome `--app=` window
    backed by a local stdlib `ThreadingHTTPServer`.
  - Five integrated workspaces:
    1. **01 PLAY** — Drag-and-drop & click-to-move SVG board, captured pieces +
       material advantage, live eval bar, Multi-PV top lines, synthesized Web
       Audio SFX, PGN export, undo, flip, presets, Elo & behavior controls.
    2. **02 DISCUSS** — Offline engine-grounded chess coach (material, hanging
       pieces, endgame labels, threats, top lines) with optional
       OpenAI-compatible LLM URL + `PING` health check.
    3. **03 VISION** — DPI-aware Win32 GDI screen capture watching **only your
       chosen color** (`I'M WHITE` / `I'M BLACK`), 1-click Start Position
       calibration, blunder/inaccuracy review, hint arrows, optional Windows
       click-through screen overlay, and optional TTS voice feedback.
    4. **04 DRILLS** — Interactive spaced-practice puzzle mode generated from
       your recorded mistakes (`live_journal.jsonl`), with hidden solutions,
       `HINT ARROW`, `REVEAL ANSWER`, and `SOLVED X/Y` tracking.
    5. **05 SYSTEM** — Engine selftest benchmark, `TurboNative`, `OwnBook`,
       `NNUE`, wallpaper opacity slider, and voice backend test.
  - Fallback pure-Tkinter UI remains available via `--tk`.
- **Learning-Focused Strength Limiting (`engine/strength.py`)**
  - Standard `UCI_LimitStrength` + `UCI_Elo` (`500`–`2800`) plus `CoachBehavior`
    (`normal`, `teacher`, `aggressive`, `solid`, `punisher`).
  - Lower Elo caps depth and occasionally picks plausible sub-optimal moves
    within a bounded centipawn loss window—human-like mistakes you can learn
    from rather than random blunders.
- **Zero-Dependency Vision & Overlay**
  - Pure-stdlib PNG/BMP image handling, Win32 GDI `BitBlt` screen capture with
    per-monitor DPI awareness (`SetProcessDpiAwareness(2)`), template-based
    piece recognition with auto theme detection, and click-through Windows
    arrow overlay (`WS_EX_LAYERED | WS_EX_TRANSPARENT`).
- **Tiny NNUE Pipeline (`nnue/nnue.c`, `engine/nnue.py`, `tools/train_nnue.py`)**
  - 768 → 16 ReLU → 1 demo network (`weights/nnue_tiny.json`) with C inference
    library (optional) and pure-Python reference fallback.

## Project Layout

```text
EliLainChessEng/
├── assets/
│   └── elilain.ico            # Multi-size application icon (16..256)
├── coach/
│   ├── web_ui/                # Crisp vector SVG desktop UI + assets
│   ├── screen_reader/         # DPI-aware capture, locate, calibrate, recognize
│   ├── overlay/               # Click-through Windows arrow overlay
│   ├── voice/                 # Tip phrasing + Windows SAPI / pyttsx3 TTS
│   ├── discuss.py             # Offline + optional LLM coach discussion
│   ├── gui.py                 # Pure-Tkinter fallback GUI (--tk)
│   ├── live.py                # Player-only live frame loop & mistake journal
│   ├── review.py              # Mistake classification & drill generation
│   ├── web_server.py          # Stdlib local HTTP/JSON API + app launcher
│   └── app.py                 # Single-cycle CLI coaching helper
├── engine/
│   ├── core.py / board.py / attacks.py / movegen.py / perft.py
│   ├── zobrist.py / tt.py / eval.py / book.py / search.py / strength.py
│   ├── native.py              # Persistent UCI bridge to native C11 core
│   ├── nnue.py                # NNUE loader (ctypes C or pure Python)
│   └── uci.py                 # Full UCI protocol loop (UTF-8/BOM safe)
├── native/
│   └── elilain_core.c         # Zero-dependency C11 bitboard engine (v0.3)
├── nnue/
│   └── nnue.c                 # Optional C inference kernel
├── tests/                     # 126 unit & end-to-end API tests
├── tools/
│   └── train_nnue.py          # Self-play trainer (requires numpy)
├── weights/
│   └── nnue_tiny.json         # Included demo NNUE weights
├── build_exe.cmd              # Windows single-file PyInstaller build script
├── launcher.py                # Smart entry point (GUI on double-click, UCI on pipe)
└── main.py                    # CLI entry point
```

## Quick Start

### Run from source (Python 3.10+)

```bash
# Launch the desktop coaching UI
python launcher.py

# Fallback Tkinter UI
python launcher.py --tk

# CLI commands
python main.py perft 4
python main.py search 5
python main.py uci
python main.py coach --image board.png --templates pieces/ --depth 3 --side w --castling KQkq
python main.py calibrate --image startpos.png --fen "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1" --theme default --out pieces/
python main.py review --journal live_journal.jsonl
python main.py drill  --journal live_journal.jsonl
```

### Build the Native C11 Core (Optional, Recommended)

```bash
# Linux / macOS / WSL2
gcc -O3 -std=c11 -march=native -flto -Wall -Wextra -o native/elilain_core native/elilain_core.c

# Windows (MinGW-w64)
gcc -O3 -std=c11 -march=native -Wall -Wextra -o native/elilain_core.exe native/elilain_core.c
```

`engine/native.py` automatically discovers `native/elilain_core(.exe)` beside
the repo or executable, or via WSL2 on Windows. You can also set
`ELILAIN_NATIVE_PATH=/path/to/elilain_core`.

### Build the Windows Single-File `.exe`

```cmd
pip install pyinstaller
build_exe.cmd
```

This creates `dist\EliLainChessEng.exe` (~13.3 MB, zero `numpy`/`PIL` bundled)
and refreshes the copy on your Desktop:

- **Double-clicked (interactive TTY):** Opens the desktop coaching UI.
- **Spawned by a chess GUI (piped stdin):** Speaks silent UCI (compatible with
  Arena, Cute Chess, En Croissant, etc.).
- **Invoked with arguments:** Acts identically to `main.py`.

## UCI Options

| Option | Type | Default | Description |
|--------|------|---------|-------------|
| `Hash` | spin (1–512) | `16` | Transposition table size (MB) |
| `EvalFile` | string | `<empty>` | Path to NNUE JSON weights (e.g. `weights/nnue_tiny.json`) |
| `UCI_LimitStrength` | check | `false` | Enable human-like Elo strength limiting |
| `UCI_Elo` | spin (500–2800) | `1500` | Target playing strength (heuristic mapping) |
| `CoachBehavior` | combo | `normal` | `normal`, `teacher`, `aggressive`, `solid`, `punisher` |
| `OwnBook` | check | `true` | Use built-in opening book |
| `MultiPV` | spin (1–5) | `1` | Number of principal variations |
| `TurboNative` | check | `true` | Delegate search to native C11 core when available |

## Screen Reader Calibration (`03 VISION`)

1. Open your chess site/GUI on the **starting position**.
2. In **03 VISION**, choose `I'M WHITE` or `I'M BLACK`.
3. Click **1. PICK REGION** and drag around the 8×8 board squares.
4. Click **2. 1-CLICK CALIBRATE (START)**.
5. Click **3. WATCH MY GAME** (optionally enable `Screen Overlay` or `Voice`).

> Piece templates extracted into `pieces/` belong to their respective creators
> and are gitignored—keep them local and do not redistribute them.

## Tests & Verification

```bash
# Run full suite (126 tests)
python -m unittest discover -s tests

# Include deep perft tests
PERFT_DEEP=1 python -m unittest discover -s tests
```

## Notes & Honest Bounds

- **Benchmarks:** Measured locally with WSL2 GCC 14.2 (`-O3 -march=native -flto`).
  Exact `perft` counts match known reference values (`startpos(5)=4,865,609`,
  `kiwipete(4)=4,085,603`). On Windows without a native binary, the engine
  falls back seamlessly to Python 0x88 search.
- **NNUE:** `weights/nnue_tiny.json` is an educational demo net (~2k self-play
  positions), not a Stockfish-scale neural network.
- **Elo Limiting:** `UCI_Elo` uses a documented heuristic (`engine/strength.py`),
  not a formally calibrated rating list.
- **Theme:** Aesthetic inspired by retro 1998 cyberpunk OS interfaces.

## License

MIT License — see [LICENSE](LICENSE).
