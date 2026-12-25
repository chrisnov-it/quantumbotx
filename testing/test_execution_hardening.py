"""
Offline regression smoke tests for QuantumBotX execution hardening,
circuit breakers, and MT5 auto-reconnect logic.

Run from repo root:
    python testing/test_execution_hardening.py
"""

import os
import sys
import types
import unittest
from unittest.mock import MagicMock

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

# Stub `core` package so importing submodules does not require Flask/DB init.
core_pkg = types.ModuleType("core")
core_pkg.__path__ = [os.path.join(REPO_ROOT, "core")]
sys.modules["core"] = core_pkg

# Mock MetaTrader5 constants and functions.
mt5_mock = types.SimpleNamespace(
    ORDER_TYPE_BUY=0,
    ORDER_TYPE_SELL=1,
    ORDER_FILLING_FOK=0,
    ORDER_FILLING_IOC=1,
    ORDER_FILLING_RETURN=2,
    SYMBOL_FILLING_FOK=1,
    SYMBOL_FILLING_IOC=2,
    ORDER_TIME_GTC=0,
    TRADE_ACTION_DEAL=1,
    TRADE_ACTION_SLTP=6,
    TRADE_RETCODE_DONE=10009,
    TIMEFRAME_M1=1,
    TIMEFRAME_M5=5,
    TIMEFRAME_M15=15,
    TIMEFRAME_H1=16385,
    TIMEFRAME_H4=16388,
    TIMEFRAME_D1=16408,
    TIMEFRAME_W1=32769,
    TIMEFRAME_MN1=49153,
    last_error=lambda: (10004, "Mock error"),
    terminal_info=lambda: types.SimpleNamespace(connected=True),
    initialize=lambda **k: True,
    shutdown=lambda: None,
    positions_get=lambda *a, **k: [],
    account_info=lambda: types.SimpleNamespace(balance=1000.0, profit=0.0, currency="USD"),
    symbol_info=lambda s: types.SimpleNamespace(
        volume_step=0.01, volume_min=0.01, volume_max=10.0,
        digits=5, trade_stops_level=20, point=0.00001, filling_mode=2
    ),
    symbol_info_tick=lambda s: types.SimpleNamespace(ask=1.10000, bid=1.09990),
    order_calc_profit=lambda *a: -50.0,
    order_send=lambda req: types.SimpleNamespace(retcode=10009, comment="OK"),
)
sys.modules["MetaTrader5"] = mt5_mock

# Mock core.utils.mt5 dependencies for headless runs.
utils_mt5 = types.ModuleType("core.utils.mt5")
utils_mt5.TIMEFRAME_MAP = {"H1": mt5_mock.TIMEFRAME_H1}
utils_mt5.get_rates_mt5 = lambda *a, **k: None
utils_mt5.ensure_mt5_connected = lambda cooldown_seconds=30.0: True
utils_mt5.get_todays_profit_mt5 = lambda: 0.0
sys.modules["core.utils.mt5"] = utils_mt5

strat_map = types.ModuleType("core.strategies.strategy_map")
strat_map.resolve_strategy_class = lambda *a: None
sys.modules["core.strategies.strategy_map"] = strat_map

db_models = types.ModuleType("core.db.models")
db_models.log_trade_for_ai_analysis = lambda *a, **k: None
sys.modules["core.db.models"] = db_models

holiday_mod = types.ModuleType("core.seasonal.holiday_manager")
holiday_mod.holiday_manager = types.SimpleNamespace(is_trading_paused=lambda: False)
sys.modules["core.seasonal.holiday_manager"] = holiday_mod

idx_opt = types.ModuleType("core.strategies.index_optimizations")
idx_opt.is_index_symbol = lambda s: s in ("US30", "US100", "US500", "DE30", "UK100", "JP225")
idx_opt.get_trading_hours = lambda s: {"market_open": "14:30", "market_close": "21:00"}
sys.modules["core.strategies.index_optimizations"] = idx_opt

from core.mt5 import trade  # noqa: E402
from core.bots import trading_bot  # noqa: E402


class _DummyDF:
    empty = False

    def __len__(self):
        return 30


class TestExecutionHardening(unittest.TestCase):
    def setUp(self):
        self._env_backup = dict(os.environ)
        mt5_mock.account_info = lambda: types.SimpleNamespace(balance=1000.0, profit=0.0, currency="USD")
        mt5_mock.positions_get = lambda *a, **k: []
        mt5_mock.symbol_info = lambda s: types.SimpleNamespace(
            volume_step=0.01, volume_min=0.01, volume_max=10.0,
            digits=5, trade_stops_level=20, point=0.00001, filling_mode=1
        )
        mt5_mock.symbol_info_tick = lambda s: types.SimpleNamespace(ask=1.10000, bid=1.09990)
        mt5_mock.order_calc_profit = lambda *a: -50.0
        mt5_mock.order_send = lambda req: types.SimpleNamespace(retcode=10009, comment="OK")
        trade.get_rates_mt5 = lambda *a, **k: _DummyDF()
        trade.calculate_atr = lambda df, length=14: 0.0010
        utils_mt5.get_todays_profit_mt5 = lambda: 0.0
        trading_bot.get_todays_profit_mt5 = lambda: 0.0

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env_backup)

    def test_filling_mode_priority_ioc_for_xm(self):
        self.assertEqual(trade.get_filling_mode(types.SimpleNamespace(filling_mode=3)), mt5_mock.ORDER_FILLING_IOC)
        self.assertEqual(trade.get_filling_mode(types.SimpleNamespace(filling_mode=2)), mt5_mock.ORDER_FILLING_IOC)
        self.assertEqual(trade.get_filling_mode(types.SimpleNamespace(filling_mode=1)), mt5_mock.ORDER_FILLING_FOK)
        self.assertEqual(trade.get_filling_mode(types.SimpleNamespace(filling_mode=4)), mt5_mock.ORDER_FILLING_RETURN)
        self.assertEqual(trade.get_filling_mode(types.SimpleNamespace(filling_mode=0)), mt5_mock.ORDER_FILLING_IOC)

    def test_min_volume_risk_guard(self):
        mt5_mock.account_info = lambda: types.SimpleNamespace(balance=100.0, profit=0.0, currency="USD")
        mt5_mock.order_calc_profit = lambda *a: -1000.0  # 0.01 lot risks $10
        os.environ["MAX_MIN_VOLUME_RISK_MULTIPLIER"] = "2.0"
        self.assertIsNone(trade.calculate_lot_size("USD", "EURUSD", 1.0, 1.09, 1.10))
        self.assertEqual(trade.calculate_lot_size("USD", "EURUSD", 6.0, 1.09, 1.10), 0.01)

    def test_place_trade_caps_atr_and_respects_stops_level(self):
        sent = {}
        mt5_mock.order_send = lambda req: (sent.update(req), types.SimpleNamespace(retcode=10009, comment="OK"))[1]
        trade.calculate_atr = lambda df, length=14: 0.0001
        res, msg = trade.place_trade("EURUSD", mt5_mock.ORDER_TYPE_BUY, 1.0, 99, 99, 7, "H1")
        self.assertIsNotNone(res)
        self.assertEqual(msg, "Order placed successfully")
        self.assertEqual(sent["type_filling"], mt5_mock.ORDER_FILLING_FOK)
        self.assertEqual(sent["deviation"], 20)
        self.assertGreaterEqual(round(sent["price"] - sent["sl"], 5), 0.00020)

        trade.calculate_atr = lambda df, length=14: 0.0010
        trade.place_trade("EURUSD", mt5_mock.ORDER_TYPE_BUY, 1.0, 99, 99, 7, "H1")
        self.assertEqual(round(sent["price"] - sent["sl"], 5), 0.00500)
        self.assertEqual(round(sent["tp"] - sent["price"], 5), 0.01000)

    def test_order_send_none_handled_gracefully(self):
        mt5_mock.order_send = lambda req: None
        res, msg = trade.place_trade("EURUSD", mt5_mock.ORDER_TYPE_BUY, 1.0, 2, 4, 7, "H1")
        self.assertIsNone(res)
        self.assertIn("None", msg)

        pos = types.SimpleNamespace(ticket=123, symbol="EURUSD", type=mt5_mock.ORDER_TYPE_BUY, volume=0.01, magic=7)
        res, msg = trade.close_trade(pos)
        self.assertIsNone(res)
        self.assertIn("None", msg)

    def test_spread_guard_per_instrument_and_override(self):
        self.assertEqual(trading_bot._get_max_spread_points("EURUSD"), 40)
        self.assertEqual(trading_bot._get_max_spread_points("GOLD"), 80)
        self.assertEqual(trading_bot._get_max_spread_points("US30"), 150)
        self.assertEqual(trading_bot._get_max_spread_points("BTCUSD"), 500)
        os.environ["MAX_SPREAD_GOLD"] = "120"
        self.assertEqual(trading_bot._get_max_spread_points("XAUUSD"), 120)

    def test_reverse_aborted_when_close_fails(self):
        bot = trading_bot.TradingBot(1, "Test", "EURUSD", 1.0, 2, 4, "H1", 60, "MA_CROSSOVER")
        bot.market_for_mt5 = "EURUSD"
        bot.log_activity = MagicMock()
        opened = []
        trading_bot.close_trade = lambda p: (None, "Requote")
        trading_bot.place_trade = lambda *a, **k: (opened.append(a), (True, "OK"))[1]
        sell_pos = types.SimpleNamespace(ticket=99, type=mt5_mock.ORDER_TYPE_SELL, profit=-1.0, volume=0.01, sl=0, tp=0)
        bot._handle_trade_signal("BUY", sell_pos)
        self.assertEqual(opened, [])
        self.assertIn("CLOSE_FAILED", bot.last_analysis.get("execution_status", ""))

    def test_circuit_breaker_daily_loss_and_max_positions(self):
        bot = trading_bot.TradingBot(1, "Test", "EURUSD", 1.0, 2, 4, "H1", 60, "MA_CROSSOVER")
        bot.market_for_mt5 = "EURUSD"
        os.environ["MAX_DAILY_LOSS_PERCENT"] = "5.0"
        trading_bot.get_todays_profit_mt5 = lambda: -40.0
        mt5_mock.account_info = lambda: types.SimpleNamespace(balance=1000.0, profit=-15.0, currency="USD")
        allowed, status = bot._check_entry_circuit_breakers()
        self.assertFalse(allowed)
        self.assertIn("CIRCUIT_BREAKER_DAILY_LOSS", status)

        trading_bot.get_todays_profit_mt5 = lambda: 0.0
        mt5_mock.account_info = lambda: types.SimpleNamespace(balance=1000.0, profit=0.0, currency="USD")
        os.environ["MAX_OPEN_POSITIONS"] = "2"
        mt5_mock.positions_get = lambda *a, **k: [object(), object()]
        allowed, status = bot._check_entry_circuit_breakers()
        self.assertFalse(allowed)
        self.assertIn("SKIPPED_MAX_POSITIONS", status)

        mt5_mock.positions_get = lambda *a, **k: [object()]
        allowed, status = bot._check_entry_circuit_breakers()
        self.assertTrue(allowed)
        self.assertIsNone(status)


if __name__ == "__main__":
    unittest.main(verbosity=2)
