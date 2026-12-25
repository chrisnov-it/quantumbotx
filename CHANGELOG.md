# Changelog

All notable changes to this project are documented in this file.

## [Unreleased]

### Planned
- Add explicit Python compatibility test matrix for 3.12, 3.13, and 3.14.

## [2026-12-25]

### Added
- Account-level entry circuit breakers in `core/bots/trading_bot.py` via
  `MAX_DAILY_LOSS_PERCENT` (default `5.0`, `0` disables) and
  `MAX_OPEN_POSITIONS` (default `5`, `0` disables).
- Thread-safe MT5 auto-reconnect helper (`ensure_mt5_connected()`) with
  cooldown in `core/utils/mt5.py`, called from the bot loop when the terminal
  disconnects.
- Offline regression smoke test suite in `testing/test_execution_hardening.py`
  covering filling modes, ATR caps, `stops_level`, min-volume risk guard,
  failed-close reversal protection, spread guard, and circuit breakers.
- Optional execution safety override documentation in `.env.example` and
  `README.md`.

### Changed
- `core/mt5/trade.py`: auto-detects MT5 order filling mode (prioritizing
  `ORDER_FILLING_IOC` for XM compatibility), adds configurable `deviation`
  (slippage guard), enforces broker `trade_stops_level`, normalizes prices to
  symbol `digits`, guards against oversized risk when falling back to
  `min_volume`, and adds a pure-pandas fallback inside `calculate_atr()`.
- `core/bots/trading_bot.py`: spread guard is now configurable per instrument
  class (`MAX_SPREAD_FOREX`, `MAX_SPREAD_GOLD`, `MAX_SPREAD_INDICES`,
  `MAX_SPREAD_CRYPTO`, `MAX_SPREAD_DEFAULT`).
- Synced `requirements.txt` and `pyproject.toml` to declare `pandas-ta` /
  `pandas-ta-classic` (by Python version) and align `MetaTrader5>=5.0.5735`
  with a Windows platform marker.

### Fixed
- Prevented potential double exposure in `_handle_trade_signal()` by aborting
  the opposite entry when `close_trade()` fails.
- Handled `None` returns from `mt5.symbol_info_tick()`, `mt5.account_info()`,
  and `mt5.order_send()` safely before accessing attributes.
- Break-even SL update now reuses the already-fetched OHLC DataFrame, respects
  `digits` and `trade_stops_level`, and checks `order_send()` `retcode`.
- Switched market-hours weekend/session checks to `datetime.now(timezone.utc)`
  instead of local machine time.

### Repository Maintenance
- Replaced `CLAUDE.md` with universal `AGENTS.md` and updated project
  positioning notes.
- Removed untracked local `.claude/` configuration directory.

## [2026-05-19]

### Changed
- Clarified startup flow in `README.md` to include first-run database initialization.
- Added troubleshooting steps for `no such table` database errors.
- Added troubleshooting steps for resolving local conflict after forced history updates.

### Fixed
- Fixed database initialization path in `core/__init__.py` so schema setup uses
  the project root `bots.db` in script mode.

### Repository Maintenance
- Rewrote `main` branch history to remove large generated artifacts and datasets:
  - `QuantumBotX-Installer.exe`
  - `QuantumBotX-Portable.zip`
  - `lab/*_data.csv`
  - `lab/backtest_data/*.csv`
- Updated `.gitignore` to keep generated backtest datasets out of Git.
- Removed obsolete remote branches:
  - `fix/update-numpy`
  - `fix-vercel-json-syntax`

## [2025-09]

### Notes
- Previous beta-era notes existed in a long-form marketing style document.
- Historical feature development from that period remains in git history and
  project docs, while this changelog now focuses on operational release notes.
