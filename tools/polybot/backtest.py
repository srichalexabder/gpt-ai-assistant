#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backtest.py — 用歷史 BTC 價格校準/檢驗動能訊號
================================================
原本的 twitter 貼文版本直接假設「短期動能 z-score * 1.2」就能拿來
當公允機率，這個係數是憑感覺猜的。這支腳本做兩件事：

  1. 抓過去 N 天的 Binance 1 分鐘 K 線
  2. 用「過去 lookback 分鐘動能 → 未來 lookback 分鐘漲跌」建 dataset，
     切成前 70% 訓練 / 後 30% 測試（照時間先後，不能用未來資料訓練過去），
     在訓練集上做 logistic regression 找出 (a, b) 係數
  3. 在測試集上報告：命中率、Brier score，並且對照「完全不看動能、
     永遠猜 50%」的隨機基準，讓你知道這個訊號到底有沒有優勢

⚠️ 重要限制：這裡只用「BTC 現貨價格」驗證動能訊號本身有沒有預測力，
   **不是**在回測 Polymarket 實際成交結果 —— 因為 Polymarket 沒有
   公開、好取得的歷史逐筆報價資料。所以就算這裡測出來訊號有效，
   也不代表扣掉 Polymarket 真實價差/滑點後還有利可圖，polybot.py
   的紙上模擬（含滑點與門檻）才是更接近真實的檢驗。

用法:
    pip install -r requirements.txt
    python backtest.py
會在同一個資料夾產生 calibration.json，polybot.py 啟動時會自動讀取。
"""

import json
import math
import time
from datetime import datetime, timezone

import numpy as np

from config import CONFIG
from strategy import fetch_klines_range, momentum_z, sigmoid


def build_dataset(closes, lookback, horizon):
    """closes: [(ts, price), ...] 依時間排序。回傳 (z_list, label_list)。"""
    prices = [c for _, c in closes]
    zs, labels = [], []
    for i in range(lookback, len(prices) - horizon):
        window = prices[i - lookback:i + 1]
        z = momentum_z(window)
        label = 1.0 if prices[i + horizon] > prices[i] else 0.0
        zs.append(z)
        labels.append(label)
    return np.array(zs), np.array(labels)


def fit_logistic(z, y, lr=0.1, iters=2000, l2=1e-4):
    """p = sigmoid(a*z + b)，梯度下降最小化 log loss（含一點 L2 避免過擬合）。"""
    a, b = 0.0, 0.0
    n = len(z)
    for _ in range(iters):
        p = 1.0 / (1.0 + np.exp(-(a * z + b)))
        err = p - y
        grad_a = np.dot(err, z) / n + l2 * a
        grad_b = np.mean(err)
        a -= lr * grad_a
        b -= lr * grad_b
    return float(a), float(b)


def evaluate(a, b, z, y, edge_threshold):
    p = 1.0 / (1.0 + np.exp(-(a * z + b)))
    pred = (p > 0.5).astype(float)
    accuracy = float(np.mean(pred == y))
    brier = float(np.mean((p - y) ** 2))

    # 只看模型有把握（|p-0.5| > 門檻）的樣本，這才是策略實際會下注的情境
    confident = np.abs(p - 0.5) > edge_threshold
    if confident.sum() > 0:
        conf_pred = (p[confident] > 0.5).astype(float)
        conf_accuracy = float(np.mean(conf_pred == y[confident]))
        conf_count = int(confident.sum())
    else:
        conf_accuracy, conf_count = None, 0
    return accuracy, brier, conf_accuracy, conf_count


def main():
    lookback = CONFIG["動能回看分鐘"]
    horizon = lookback
    days = CONFIG["回測天數"]

    end_ms = int(time.time() * 1000)
    start_ms = end_ms - days * 24 * 60 * 60 * 1000

    print(f"下載過去 {days} 天的 BTCUSDT 1 分鐘 K 線...")
    closes = fetch_klines_range("BTCUSDT", "1m", start_ms, end_ms)
    print(f"共 {len(closes)} 根 K 線")
    if len(closes) < (lookback + horizon) * 10:
        print("⚠️ 資料量太少，無法可靠校準，請調大 回測天數 再試一次。")
        return

    z, y = build_dataset(closes, lookback, horizon)
    split = int(len(z) * 0.7)
    z_train, y_train = z[:split], y[:split]
    z_test, y_test = z[split:], y[split:]

    a, b = fit_logistic(z_train, y_train)

    naive_a, naive_b = 1.2, 0.0  # 原貼文版本憑感覺猜的係數，拿來對照
    baseline_edge = CONFIG["進場門檻"]

    acc, brier, conf_acc, conf_n = evaluate(a, b, z_test, y_test, baseline_edge)
    naive_acc, naive_brier, naive_conf_acc, naive_conf_n = evaluate(
        naive_a, naive_b, z_test, y_test, baseline_edge)

    print("\n===== 校準結果（測試集，樣本外）=====")
    print(f"校準後係數:   a={a:.4f}  b={b:.4f}")
    print(f"整體命中率:   {acc * 100:.2f}%   Brier: {brier:.4f}")
    if conf_n:
        print(f"高信心樣本({conf_n} 筆, |edge|>{baseline_edge:.0%}) 命中率: "
              f"{conf_acc * 100:.2f}%")
    else:
        print(f"高信心樣本(|edge|>{baseline_edge:.0%}): 0 筆，門檻可能設太高")

    print(f"\n對照組（原貼文憑感覺猜的 a=1.2, b=0）:")
    print(f"整體命中率:   {naive_acc * 100:.2f}%   Brier: {naive_brier:.4f}")
    if naive_conf_n:
        print(f"高信心樣本({naive_conf_n} 筆) 命中率: {naive_conf_acc * 100:.2f}%")

    print(f"\n隨機基準（永遠猜 50%）: 命中率 50.00%   Brier: 0.2500")

    if acc <= 0.51 and (conf_acc is None or conf_acc <= 0.52):
        print("\n⚠️ 這個動能訊號在樣本外幾乎沒有預測力（接近丟硬幣）。"
              "短期加密貨幣走勢本身就接近隨機漫步，這是預期中的結果。"
              "在丟真錢之前，建議换更有根據的訊號來源，或至少先長時間"
              "用 polybot.py 紙上模擬觀察，不要只憑這個回測就有信心。")

    calibration = {
        "a": a, "b": b,
        "calibrated_at": datetime.now(timezone.utc).isoformat(),
        "lookback_minutes": lookback,
        "horizon_minutes": horizon,
        "train_samples": int(split),
        "test_samples": int(len(z) - split),
        "test_accuracy": acc,
        "test_brier": brier,
    }
    with open(CONFIG["校準檔"], "w", encoding="utf-8") as f:
        json.dump(calibration, f, indent=2, ensure_ascii=False)
    print(f"\n💾 已寫入 {CONFIG['校準檔']}，polybot.py 下次啟動會自動套用這組係數。")


if __name__ == "__main__":
    main()
