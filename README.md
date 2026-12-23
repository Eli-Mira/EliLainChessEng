# EliLainChessEng

A real-time desktop chess coach: a from-scratch chess engine plus a screen
reader, a click-through overlay and a voice coach.

## Roadmap

| Phase | Module | Status |
|-------|--------|--------|
| 1 | `engine/`: board, legal move generation, perft, alpha-beta search | done |
| 2 | UCI loop so any GUI (Arena, Cute Chess, En Croissant) can drive the engine | done |
| 3 | `coach/screen_reader/`: screenshot a board region, recognise pieces, emit FEN | done (pure stdlib) |
| 4 | `coach/overlay/`: always-on-top click-through window drawing arrows | done (tkinter, Windows-first) |
| 5 | `coach/voice/`: coaching tip + TTS | done (templates; optional LLM/TTS) |

The engine is deliberately dependency-free (standard library only) so every
layer stays visible while learning. Optional extras (`mss` for capture,
`pyttsx3` for speech, a chat model for phrasing) are imported lazily and the
pipeline degrades gracefully without them.

## Layout

```
chess-coach/
├── engine/
│   ├── core.py          # board geometry (0x88), piece encoding, Move
│   ├── attacks.py       # "is square X attacked by colour Y?"
│   ├── board.py         # position state, FEN in/out, make/unmake, null move
│   ├── movegen.py       # pseudo-legal generation + legality filter
│   ├── perft.py         # move-generator oracle
│   ├── zobrist.py       # incremental hash keys
│   ├── tt.py            # transposition table
│   ├── eval.py          # material + piece-square tables (NNUE when loaded)
│   ├── nnue.py          # tiny NNUE: C inference (ctypes) + Python reference
│   ├── search.py        # negamax PVS, quiescence, TT, null-move, LMR, ID
│   └── uci.py           # UCI protocol loop
├── nnue/
│   └── nnue.c           # inference core compiled to engine/_nnue.so
├── tools/
│   └── train_nnue.py    # self-play data + numpy training (dev only)
├── weights/
│   └── nnue_tiny.json   # the trained demo net
├── coach/
│   ├── screen_reader/   # image -> FEN (PNG codec, locate, templates, recognize)
│   ├── overlay/         # click-through arrow overlay
│   ├── voice/           # coaching tips + TTS
│   ├── live.py          # live loop: frames -> played move -> feedback + journal
│   └── app.py           # one coaching cycle wired together
├── tests/
├── main.py
└── README.md
```

## Run

```bash
# Engine
python3 main.py perft 4                    # move-generator oracle
python3 main.py search 4                   # alpha-beta from the start position
python3 main.py uci                        # talk UCI to any chess GUI

# Coach (screenshot -> FEN -> best move -> arrow + tip)
python3 main.py coach --image board.png --templates pieces/ \
                      --depth 3 --side w --castling KQkq

# Tests
python3 -m unittest discover -s tests
PERFT_DEEP=1 python3 -m unittest discover -s tests   # deep perft too
```

## Build the exe (Windows)

`build_exe.cmd` packages the engine with PyInstaller into a single file,
`dist/EliLainChessEng.exe`, and copies it to the Desktop. Updating is a
refresh, not a re-download: `git pull` (or edit files), then run
`build_exe.cmd` again.

Launched with no arguments the exe speaks UCI (ready for Arena, Cute
Chess, En Croissant); with arguments it behaves like `main.py`
(`perft`, `search`, `coach`, ...).

## Strength limiting (learning opponent)

`UCI_LimitStrength` + `UCI_Elo` (500-2800) make the engine play weaker on
purpose: lower Elo caps the search depth and raises the chance of playing
a plausible non-best move within a bounded loss window -- mistakes you can
punish, not random moves. In a GUI: enable the check option, set the Elo,
and play. The mapping is a documented heuristic (`engine/strength.py`),
not a calibrated rating.

## NNUE evaluation

The evaluation can be replaced by a small neural net (NNUE-style): 768
piece-square inputs, one 16-unit ReLU hidden layer, one output. Inference
lives in `nnue/nnue.c` (compiled to `engine/_nnue.so` with gcc on first
use) with a pure-Python reference beside it for tests and readability.

- Load it in UCI: `setoption name EvalFile value weights/nnue_tiny.json`
- Train it yourself (needs numpy, e.g. the project `.venv`):

```bash
.venv/bin/python tools/train_nnue.py --positions 2000 --out weights/nnue_tiny.json
```

Honest framing: this is the complete pipeline with a deliberately tiny
net trained on a couple of thousand self-play positions (validation
correlation ~0.6 with the engine's own search scores). NNUE's strength
comes from scale -- millions of positions and a wider net -- not from
the plumbing, which is what this demonstrates.

## Board representation

0x88 mailbox: a 16x8 grid where only the first 8 files of each rank are
real. Off-board detection is a single bit test (`sq & 0x88`), which keeps
the move generator short and readable. Everything is pure Python for now;
bitboards or a compiled hot path can replace the internals behind the same
interface if latency ever demands it.

## Screen reader notes

- Templates are PNGs named `wP.png` ... `bK.png` (side + piece letter),
  either transparent or on a uniform background. Any piece set works, the
  glyph mask is resampled to a shared 12x12 occupancy grid.
- Castling rights and en passant cannot be seen on a board image, so they
  are parameters; the app tracks them from the move history.
- Board orientation (white or black at the bottom) is a toggle: the
  checkerboard is 180-degree symmetric, so it cannot be derived from
  square colours alone.

### Calibrating for your GUI and themes (e.g. chess.com)

Template matching is only as accurate as its templates, so calibrate once
per theme you use, from your own screen:

1. Open a game in the GUI with that theme, showing a known position (the
   start position is easiest:
   `rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1`).
2. Screenshot the board region and save it as PNG (`shot.png`).
3. Run `python3 main.py calibrate --image shot.png --fen "<FEN>" --theme chesscom-neo --out pieces/`
4. Repeat for every theme or piece set you play with.
5. `coach`, `live` and `recognize` then auto-detect which calibrated theme
   a board is displayed in.

Piece art belongs to its maker: keep extracted templates local and don't
redistribute them.

## Overlay notes

The tkinter overlay is click-through on Windows (`WS_EX_LAYERED |
WS_EX_TRANSPARENT`) and draws arrows with the engine's suggestion. Without
a display (servers, tests) a `HeadlessOverlay` records the arrows instead.
