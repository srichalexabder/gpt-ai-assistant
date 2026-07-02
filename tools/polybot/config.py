"""PolyBot 共用設定值。"""

import json
import os

CONFIG = {
    "起始資金": 10_000.0,        # 模擬美元
    "單筆風險上限": 0.02,        # 每筆最多押資金的 2%
    "kelly分數": 0.25,           # 只用 Kelly 建議值的 25%（保守）
    "進場門檻": 0.05,            # 公允機率與市價差距 >5 個百分點才進場
    "手續費率": 0.0,             # Polymarket 目前多數市場 0 taker fee，可自行調高測壓
    "滑點": 0.01,                # 假設成交價比看到的差 1 分（保守估計）
    "輪詢間隔秒": 30,            # 每 30 秒掃描一次
    "動能回看分鐘": 5,           # 用過去 5 分鐘 BTC 走勢估動能
    "關鍵字": ["bitcoin up or down", "btc up or down"],  # 要監控的市場
    "輸出檔": "trades.csv",
    "回測天數": 14,               # 校準模型時取多少天的歷史資料
    "校準檔": os.path.join(os.path.dirname(__file__), "calibration.json"),
}

GAMMA_API = "https://gamma-api.polymarket.com"
CLOB_API = "https://clob.polymarket.com"
BINANCE_API = "https://api.binance.com"


def load_calibration():
    """讀取 backtest.py 校準出來的 (a, b) 係數；沒有的話回傳保守預設值。"""
    path = CONFIG["校準檔"]
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("a", 0.0), data.get("b", 0.0)
    # 沒跑過 backtest.py 校準前，預設係數是 0 —— 代表「不相信這個訊號有優勢」，
    # 逼你先跑過 backtest.py 驗證過後再啟用真正的動能係數。
    return 0.0, 0.0
