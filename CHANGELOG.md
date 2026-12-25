# Changelog

All notable changes to **EliLainChessEng** are documented here.

## [0.3.0] - 2026-12-25

### Added
- **Native C11 bitboard core (`native/elilain_core.c`)**: Zero-dependency bitboard
  engine with PVS, aspiration windows, null-move & futility pruning, LMR,
  tapered MG/EG evaluation, TT, and UCI bridge (`engine/native.py`). Verified
  exact `perft(5) = 4,865,609` (58.5M nps on GCC 14.2 `-O3 -march=native -flto`).
- **HiDPI vector SVG desktop UI (`coach/web_server.py`, `coach/web_ui/`)**:
  Crisp GPU-rendered frameless Edge/Chrome `--app=` interface with 5 integrated
  workspaces (`01 PLAY`, `02 DISCUSS`, `03 VISION`, `04 DRILLS`, `05 SYSTEM`),
  custom icon (`assets/elilain.ico`), frosted wallpaper with opacity control,
  drag-and-drop moves, captured pieces, Web Audio SFX, and PGN export.
- **Player-only live vision coaching**: DPI-aware Win32 GDI capture
  (`SetProcessDpiAwareness(2)`), `player_color` filtering in `LiveCoach` so only
  your moves are scored/journaled, 1-click re-calibration (`overwrite=True`),
  SVG hint/blunder arrows, and live Windows click-through overlay toggle.
- **Interactive Coach & Drills**: Offline engine-grounded discussion with
  endgame classification, optional OpenAI-compatible LLM URL + `PING`, voice
  test button, and interactive puzzle drills (`HINT ARROW`, `REVEAL ANSWER`,
  `CLEAR LOG`, `SOLVED X/Y`).
- **Repository & CI readiness**: `LICENSE` (MIT), `pyproject.toml`,
  `CHANGELOG.md`, expanded `.gitignore`, GitHub Actions CI (`ci.yml`) and
  tag-triggered release workflow (`release.yml`), and portable path resolution
  (`ELILAIN_NATIVE_PATH`, app-relative journal/templates).

### Fixed
- Hoisted `urllib.error` and `urllib.request` imports out of `do_POST()` in
  `coach/web_server.py` (fixed `UnboundLocalError` on POST routes).
- UTF-8 / BOM handling on Windows `stdin` in `engine/uci.py`.
- Pure-Python NNUE fallback and Windows `.dll` support in `engine/nnue.py`.
- Explicit pipe cleanup (`stdin`/`stdout`) in `engine/native.py` and
  `FreeConsole()` on GUI launch in `launcher.py`.
- Screen-capture coordinate scaling on 125%+ DPI Windows displays.

## [0.2.0]

### Added
- Opening book (`engine/book.py`), `CoachBehavior` modes
  (`normal`/`teacher`/`aggressive`/`solid`/`punisher`), `OwnBook`, `MultiPV`,
  and `discuss.py`.
- Pure-Tkinter desktop coach GUI (`coach/gui.py`), mistake review/explainer
  (`coach/review.py`), Windows SAPI TTS (`coach/voice/tts.py`), and PyInstaller
  packaging (`build_exe.cmd`).

## [0.1.0]

### Added
- Pure-Python 0x88 chess engine, legal move generation, perft oracle, Zobrist
  hashing, transposition table, alpha-beta PVS search, UCI loop, NNUE demo
  pipeline, screen reader, and click-through overlay.
