"""策略核心：把 BTC 短期動能轉成一個「公允機率」估計。

原本 twitter 貼文示範版用的是憑感覺的 z-score * 1.2 這個魔術數字。
這裡把「動能特徵」與「特徵轉機率的係數」拆開，係數改成可以用
backtest.py 拿歷史資料校準出來，而不是憑空猜的。
"""

import math

import requests

from config import BINANCE_API


def sigmoid(x):
    return 1.0 / (1.0 + math.exp(-x))


def fetch_klines(symbol="BTCUSDT", interval="1m", limit=500,
                  start_time=None, end_time=None, timeout=10):
    """呼叫 Binance 公開 K 線 API，回傳 [(open_time_ms, close_price), ...]。"""
    params = {"symbol": symbol, "interval": interval, "limit": limit}
    if start_time is not None:
        params["startTime"] = start_time
    if end_time is not None:
        params["endTime"] = end_time
    r = requests.get(f"{BINANCE_API}/api/v3/klines", params=params, timeout=timeout)
    r.raise_for_status()
    return [(int(k[0]), float(k[4])) for k in r.json()]


def fetch_klines_range(symbol, interval, start_ms, end_ms, limit=1000):
    """分批抓取一段時間內的歷史 K 線（單次呼叫最多 1000 根）。"""
    out = []
    cursor = start_ms
    while cursor < end_ms:
        batch = fetch_klines(symbol, interval, limit=limit,
                              start_time=cursor, end_time=end_ms)
        if not batch:
            break
        out.extend(batch)
        last_open_time = batch[-1][0]
        step_ms = {"1m": 60_000}.get(interval, 60_000)
        next_cursor = last_open_time + step_ms
        if next_cursor <= cursor:
            break
        cursor = next_cursor
    # 去重（分批邊界可能重疊）
    dedup = {}
    for ts, close in out:
        dedup[ts] = close
    return sorted(dedup.items())


def momentum_z(closes):
    """把一段收盤價序列轉成報酬率的 z-score（動能強度 + 方向）。"""
    rets = [(closes[i + 1] - closes[i]) / closes[i] for i in range(len(closes) - 1)]
    if len(rets) < 2:
        return 0.0
    mean_r = sum(rets) / len(rets)
    var = sum((r - mean_r) ** 2 for r in rets) / (len(rets) - 1)
    sigma = math.sqrt(var) or 1e-9
    return mean_r / sigma * math.sqrt(len(rets))


class MomentumModel:
    """p_up = sigmoid(a * z + b)，a/b 由 backtest.py 用歷史資料校準。"""

    def __init__(self, a, b):
        self.a = a
        self.b = b

    def probability(self, z):
        return sigmoid(self.a * z + self.b)

    @classmethod
    def load(cls):
        from config import load_calibration
        a, b = load_calibration()
        return cls(a, b)

    def live_estimate(self, lookback_minutes):
        """即時模式：抓最新 K 線，回傳 (p_up, 最新價格)。"""
        closes = [c for _, c in fetch_klines(limit=lookback_minutes + 1)]
        z = momentum_z(closes)
        return self.probability(z), closes[-1]
