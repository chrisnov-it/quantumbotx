# core/mt5/trade.py

import os
import logging
import math
import MetaTrader5 as mt5
from core.utils.mt5 import get_rates_mt5, TIMEFRAME_MAP

try:
    import pandas_ta as ta
except ImportError:
    ta = None

logger = logging.getLogger(__name__)


def _get_env_int(name, default, min_value=None):
    """Safely parse an integer environment variable."""
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        val = int(raw)
    except ValueError:
        logger.warning(f"Invalid int for {name}={raw!r}; using default {default}.")
        return default
    if min_value is not None and val < min_value:
        return min_value
    return val


def _get_env_float(name, default, min_value=None):
    """Safely parse a float environment variable."""
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        val = float(raw)
    except ValueError:
        logger.warning(f"Invalid float for {name}={raw!r}; using default {default}.")
        return default
    if min_value is not None and val < min_value:
        return min_value
    return val


def calculate_atr(df, length=14):
    """Calculate latest ATR using pandas_ta with a pure-pandas fallback."""
    if df is None or df.empty or len(df) <= length:
        return None

    try:
        if ta is not None:
            series = ta.atr(df['high'], df['low'], df['close'], length=length)
            if series is not None and not series.empty:
                val = series.iloc[-1]
                if val is not None and math.isfinite(float(val)) and float(val) > 0:
                    return float(val)
    except Exception as e:
        logger.debug(f"pandas_ta ATR failed, falling back to pandas: {e}")

    try:
        high = df['high']
        low = df['low']
        prev_close = df['close'].shift(1)
        tr = (high - low).combine((high - prev_close).abs(), max).combine((low - prev_close).abs(), max)
        atr_val = tr.rolling(window=length).mean().iloc[-1]
        if atr_val is not None and math.isfinite(float(atr_val)) and float(atr_val) > 0:
            return float(atr_val)
    except Exception as e:
        logger.debug(f"Fallback ATR calculation failed: {e}")

    return None


def get_filling_mode(symbol_info):
    """
    Detect the supported MT5 order filling mode for a symbol.
    Prioritizes ORDER_FILLING_IOC for XM broker compatibility.
    """
    ioc_flag = getattr(mt5, 'SYMBOL_FILLING_IOC', 2)
    fok_flag = getattr(mt5, 'SYMBOL_FILLING_FOK', 1)
    filling_flags = getattr(symbol_info, 'filling_mode', 0) or 0 if symbol_info is not None else 0

    if filling_flags & ioc_flag:
        return mt5.ORDER_FILLING_IOC
    if filling_flags & fok_flag:
        return mt5.ORDER_FILLING_FOK
    if filling_flags == 0:
        return mt5.ORDER_FILLING_IOC
    return mt5.ORDER_FILLING_RETURN


def get_min_stop_distance(symbol_info):
    """Return broker minimum stop distance in price units."""
    if symbol_info is None:
        return 0.0
    stops_level = getattr(symbol_info, 'trade_stops_level', 0) or 0
    point = getattr(symbol_info, 'point', 0.0) or 0.0
    return float(stops_level) * float(point)


def calculate_lot_size(account_currency, symbol, risk_percent, sl_price, entry_price):
    """Menghitung ukuran lot yang sesuai berdasarkan risiko."""
    try:
        if risk_percent is None or risk_percent <= 0:
            logger.error(f"Risk percent tidak valid: {risk_percent}")
            return None

        # 1. Dapatkan informasi akun dan simbol
        account_info = mt5.account_info()
        if account_info is None:
            logger.error("Gagal mendapatkan informasi akun.")
            return None

        symbol_info = mt5.symbol_info(symbol)
        if symbol_info is None:
            logger.error(f"Gagal mendapatkan info untuk simbol {symbol}.")
            return None

        # 2. Tentukan parameter penting
        balance = account_info.balance
        if balance <= 0:
            logger.error(f"Saldo akun tidak valid: {balance}")
            return None
        amount_to_risk = balance * (risk_percent / 100.0)

        # 3. Kalkulasi nilai per lot
        # MT5 menyediakan cara untuk mengkalkulasi profit/loss untuk trade hipotetis
        # Kita gunakan ini untuk menentukan nilai per lot
        lot_value_check = mt5.order_calc_profit(
            mt5.ORDER_TYPE_BUY, symbol, 1.0, entry_price, sl_price
        )
        if lot_value_check is None or lot_value_check == 0:
            logger.error(f"Gagal mengkalkulasi profit/loss untuk {symbol}")
            return None

        # Nilai absolut dari loss untuk 1 lot standar
        loss_for_one_lot = abs(lot_value_check)

        if loss_for_one_lot == 0:
            logger.error("Loss per lot adalah nol, tidak bisa menghitung lot size.")
            return None

        # 4. Hitung lot size
        lot_size = amount_to_risk / loss_for_one_lot

        # 5. Sesuaikan dengan batasan broker
        volume_step = symbol_info.volume_step
        min_volume = symbol_info.volume_min
        max_volume = symbol_info.volume_max

        # Bulatkan ke volume step terdekat (ke bawah agar tidak melewati risiko)
        lot_size = math.floor(lot_size / volume_step) * volume_step
        step_decimals = len(str(volume_step).split('.')[1]) if '.' in str(volume_step) else 0
        lot_size = round(lot_size, step_decimals)

        if lot_size < min_volume:
            max_risk_mult = _get_env_float('MAX_MIN_VOLUME_RISK_MULTIPLIER', 2.0, min_value=1.0)
            min_lot_risk = loss_for_one_lot * min_volume
            if min_lot_risk > amount_to_risk * max_risk_mult:
                logger.warning(
                    f"Order dilewati: lot minimum ({min_volume}) berisiko {min_lot_risk:.2f} "
                    f"(>{max_risk_mult:.1f}x target risiko {amount_to_risk:.2f})."
                )
                return None
            logger.warning(
                f"Lot size terhitung ({lot_size}) di bawah minimum ({min_volume}). "
                f"Menggunakan lot minimum (risiko aktual {min_lot_risk:.2f} vs target {amount_to_risk:.2f})."
            )
            return min_volume

        if lot_size > max_volume:
            logger.warning(f"Lot size terhitung ({lot_size}) di atas maksimum ({max_volume}). Menggunakan lot maksimum.")
            return max_volume

        return lot_size

    except Exception as e:
        logger.error(f"Error saat kalkulasi lot size: {e}", exc_info=True)
        return None


def place_trade(symbol, order_type, risk_percent, sl_atr_multiplier, tp_atr_multiplier, magic_id, timeframe_str):
    """
    Menempatkan trade dengan kalkulasi lot size & SL/TP dinamis.
    """
    try:
        # --- 1. Dapatkan data & hitung ATR ---
        symbol_info = mt5.symbol_info(symbol)
        if symbol_info is None:
            return None, "Symbol not found"
        digits = symbol_info.digits

        account_info = mt5.account_info()
        if account_info is None:
            return None, "Account info unavailable"

        timeframe_const = TIMEFRAME_MAP.get(timeframe_str, mt5.TIMEFRAME_H1)
        df = get_rates_mt5(symbol, timeframe_const, 30)
        if df is None or df.empty or len(df) < 15:
            return None, "Insufficient data for ATR"

        atr = calculate_atr(df, length=14)
        if atr is None or atr <= 0:
            return None, "Invalid ATR value"

        # --- 2. Tentukan harga & level SL/TP ---
        tick = mt5.symbol_info_tick(symbol)
        if tick is None:
            return None, f"Failed to get tick data for {symbol}"

        price = tick.ask if order_type == mt5.ORDER_TYPE_BUY else tick.bid
        if price is None or price <= 0:
            return None, f"Invalid market price for {symbol}"
        price = round(float(price), digits)

        # Cap ATR multiplier to safe bounds (max 5x SL, 10x TP)
        sl_mult = max(1, min(sl_atr_multiplier, 5))
        tp_mult = max(2, min(tp_atr_multiplier, 10))
        if sl_mult != sl_atr_multiplier or tp_mult != tp_atr_multiplier:
            logger.warning(f"ATR multiplier capped: SL {sl_atr_multiplier}→{sl_mult}, TP {tp_atr_multiplier}→{tp_mult}")

        sl_distance = atr * sl_mult
        tp_distance = atr * tp_mult

        # Enforce broker stops_level before calculating lot size so risk stays accurate
        min_stop_dist = get_min_stop_distance(symbol_info)
        if min_stop_dist > 0:
            if sl_distance < min_stop_dist:
                logger.warning(
                    f"SL distance ({sl_distance:.{digits}f}) < broker stops_level ({min_stop_dist:.{digits}f}). Adjusting SL."
                )
                sl_distance = min_stop_dist
            if tp_distance < min_stop_dist:
                logger.warning(
                    f"TP distance ({tp_distance:.{digits}f}) < broker stops_level ({min_stop_dist:.{digits}f}). Adjusting TP."
                )
                tp_distance = min_stop_dist

        sl_level = round(price - sl_distance if order_type == mt5.ORDER_TYPE_BUY else price + sl_distance, digits)
        tp_level = round(price + tp_distance if order_type == mt5.ORDER_TYPE_BUY else price - tp_distance, digits)

        # --- 3. Hitung Lot Size Dinamis ---
        lot_size = calculate_lot_size(account_info.currency, symbol, risk_percent, sl_level, price)
        if lot_size is None:
            return None, "Failed to calculate safe lot size."

        # --- 4. Kirim Order ---
        deviation = _get_env_int('MT5_DEVIATION_POINTS', 20, min_value=0)
        filling_mode = get_filling_mode(symbol_info)
        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": lot_size,
            "type": order_type,
            "price": price,
            "sl": sl_level,
            "tp": tp_level,
            "deviation": deviation,
            "magic": magic_id,
            "comment": "QuantumBotX Trade",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": filling_mode,
        }

        result = mt5.order_send(request)
        if result is None:
            err = mt5.last_error()
            logger.error(f"Order GAGAL: order_send returned None, last_error={err}")
            return None, f"order_send returned None: {err}"

        if result.retcode != mt5.TRADE_RETCODE_DONE:
            logger.error(f"Order GAGAL, retcode={result.retcode}, comment: {result.comment}")
            return None, result.comment

        logger.info(f"Order BERHASIL: Lot={lot_size}, SL={sl_level}, TP={tp_level}, filling={filling_mode}")
        return result, "Order placed successfully"

    except Exception as e:
        logger.error(f"Exception di place_trade: {e}", exc_info=True)
        return None, str(e)


def close_trade(position):
    """Menutup posisi yang ada."""
    try:
        close_order_type = mt5.ORDER_TYPE_SELL if position.type == mt5.ORDER_TYPE_BUY else mt5.ORDER_TYPE_BUY
        tick = mt5.symbol_info_tick(position.symbol)
        if tick is None:
            msg = f"Failed to get tick data to close position #{position.ticket}"
            logger.error(msg)
            return None, msg

        symbol_info = mt5.symbol_info(position.symbol)
        digits = symbol_info.digits if symbol_info is not None else 5
        price = tick.bid if close_order_type == mt5.ORDER_TYPE_SELL else tick.ask
        price = round(float(price), digits)

        deviation = _get_env_int('MT5_DEVIATION_POINTS', 20, min_value=0)
        filling_mode = get_filling_mode(symbol_info)
        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "position": position.ticket,
            "symbol": position.symbol,
            "volume": position.volume,
            "type": close_order_type,
            "price": price,
            "deviation": deviation,
            "magic": position.magic,
            "comment": "QuantumBotX Close",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": filling_mode,
        }

        result = mt5.order_send(request)
        if result is None:
            err = mt5.last_error()
            logger.error(f"Gagal menutup posisi #{position.ticket}: order_send returned None, last_error={err}")
            return None, f"order_send returned None: {err}"

        if result.retcode != mt5.TRADE_RETCODE_DONE:
            logger.error(f"Gagal menutup posisi #{position.ticket}, retcode={result.retcode}, comment: {result.comment}")
            return None, result.comment

        logger.info(f"Posisi #{position.ticket} berhasil ditutup.")
        return result, "Position closed successfully"

    except Exception as e:
        logger.error(f"Exception saat menutup posisi: {e}", exc_info=True)
        return None, str(e)