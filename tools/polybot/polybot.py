#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PolyBot — Polymarket 紙上交易機器人（Paper Trading）
====================================================
策略邏輯：
  1. 監控短期加密貨幣 Up/Down 市場
  2. 用外部現貨價格（Binance 公開 API）估算的動能特徵，經過
     backtest.py 校準過的 logistic 模型換算成「公允機率」
  3. 當 Polymarket 定價偏離公允值超過門檻 → 模擬進場
  4. 大量重複、小額下注（分數 Kelly 資金管理）

重要：這是純模擬。不連錢包、不下真單、不需要私鑰。
所有成交都是用真實訂單簿價格 + 滑點模型「假裝」成交，
用來驗證策略在扣除成本後是否真的有優勢。

在跑這支之前，**強烈建議先跑 backtest.py**：
    python backtest.py
它會用歷史 Binance 資料檢驗「動能訊號」到底有沒有預測力，
沒跑過校準的話，模型係數預設是 0（等於永遠不下注），
避免你在還沒驗證過策略前就誤以為它有優勢。

執行:  pip install -r requirements.txt
       python polybot.py
停止:  Ctrl+C（會印出總結並存檔 trades.csv）
"""

import csv
import json
import signal
import sys
import time
from datetime import datetime, timezone

import requests

from account import PaperAccount, log
from config import CONFIG, GAMMA_API, CLOB_API
from strategy import MomentumModel


def get(url, params=None, timeout=10):
    r = requests.get(url, params=params, timeout=timeout)
    r.raise_for_status()
    return r.json()


def find_updown_markets():
    """在 Gamma API 搜尋進行中的 BTC Up/Down 短期市場"""
    out = []
    try:
        data = get(f"{GAMMA_API}/markets", params={
            "active": "true", "closed": "false", "limit": 200,
            "order": "endDate", "ascending": "true",
        })
    except Exception as e:
        log(f"⚠️ 取得市場清單失敗: {e}")
        return out
    for m in data:
        q = (m.get("question") or "").lower()
        if any(k in q for k in CONFIG["關鍵字"]):
            try:
                token_ids = json.loads(m.get("clobTokenIds") or "[]")
                end = m.get("endDate")
                if token_ids and end:
                    out.append({
                        "question": m["question"],
                        "yes_token": token_ids[0],
                        "end": end,
                    })
            except (json.JSONDecodeError, KeyError):
                continue
    return out


def yes_mid_price(token_id):
    """從 CLOB 訂單簿取 YES 的中間價與最佳賣價"""
    try:
        book = get(f"{CLOB_API}/book", params={"token_id": token_id})
        bids = book.get("bids") or []
        asks = book.get("asks") or []
        if not bids or not asks:
            return None, None
        best_bid = float(bids[0]["price"])
        best_ask = float(asks[0]["price"])
        return (best_bid + best_ask) / 2, best_ask
    except Exception:
        return None, None


account = PaperAccount(CONFIG["起始資金"])
model = MomentumModel.load()


def save_and_exit(*_):
    print(account.summary())
    if model.a == 0.0 and model.b == 0.0:
        log("⚠️ 目前用的是未校準的模型（a=b=0，永遠不會下注）。"
            "跑 `python backtest.py` 校準後再重新啟動。")
    if account.closed:
        with open(CONFIG["輸出檔"], "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(account.closed[0].keys()))
            w.writeheader()
            w.writerows(account.closed)
        log(f"💾 已存 {CONFIG['輸出檔']}")
    sys.exit(0)


signal.signal(signal.SIGINT, save_and_exit)


def settle_expired(p_now):
    """到期的部位：用當下 BTC 價 vs 進場時 BTC 價判斷 Up/Down 輸贏"""
    still = []
    for pos in account.open_positions:
        exp = datetime.fromisoformat(pos["expiry"].replace("Z", "+00:00"))
        if datetime.now(timezone.utc) >= exp:
            went_up = p_now > pos["btc_at_entry"]
            won = (pos["side"] == "YES(Up)") == went_up
            account.settle(pos, won)
        else:
            still.append(pos)
    account.open_positions = still


def main():
    log("🚀 PolyBot 紙上交易啟動（Ctrl+C 結束並存檔）")
    log(f"   起始資金 ${CONFIG['起始資金']:,.0f}，純模擬、不動真錢")
    log(f"   模型係數 a={model.a:.4f} b={model.b:.4f}"
        + ("（未校準，不會下注）" if model.a == 0.0 and model.b == 0.0 else ""))
    while True:
        try:
            p_up, btc_price = model.live_estimate(CONFIG["動能回看分鐘"])
            settle_expired(btc_price)
            markets = find_updown_markets()
            if not markets:
                log("（找不到符合的 Up/Down 市場，30 秒後重試）")
            for mkt in markets[:3]:
                if account.has_open_position(mkt["question"]):
                    continue
                mid, ask = yes_mid_price(mkt["yes_token"])
                if mid is None:
                    continue
                edge = p_up - ask if ask else 0
                log(f"🔎 {mkt['question'][:50]} | 市價 {mid:.3f} "
                    f"| 公允估 {p_up:.3f} | edge {edge:+.3f}")
                if edge > CONFIG["進場門檻"]:
                    stake = account.size_bet(p_up, ask)
                    if stake >= 1:
                        account.open(mkt["question"], "YES(Up)",
                                     ask, p_up, stake, mkt["end"], btc_price)
        except requests.RequestException as e:
            log(f"⚠️ 網路錯誤: {e}")
        except Exception as e:
            log(f"⚠️ 未預期錯誤: {e}")
        time.sleep(CONFIG["輪詢間隔秒"])


if __name__ == "__main__":
    main()
