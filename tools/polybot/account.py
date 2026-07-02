"""紙上帳戶：分數 Kelly 資金管理 + 權益曲線 / 最大回撤追蹤。"""

from datetime import datetime, timezone

from config import CONFIG


def now_str():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def log(msg):
    print(f"[{now_str()}] {msg}", flush=True)


class PaperAccount:
    def __init__(self, bankroll):
        self.bankroll = bankroll
        self.start = bankroll
        self.open_positions = []   # 尚未結算
        self.closed = []           # 已結算
        self.n_trades = 0
        self.n_wins = 0
        self.equity_curve = [(now_str(), bankroll)]
        self.peak = bankroll
        self.max_drawdown = 0.0

    def has_open_position(self, market):
        return any(p["market"] == market for p in self.open_positions)

    def size_bet(self, p_fair, price):
        """分數 Kelly：f = (p*b - q) / b，b 為淨賠率"""
        if price <= 0 or price >= 1:
            return 0.0
        b = (1 - price) / price          # 買 YES 在 price，贏了每 1 元賺 b 元
        q = 1 - p_fair
        f = (p_fair * b - q) / b
        f = max(0.0, f) * CONFIG["kelly分數"]
        stake = min(f * self.bankroll,
                    CONFIG["單筆風險上限"] * self.bankroll)
        return round(stake, 2)

    def open(self, market, side, price, p_fair, stake, expiry_ts, btc_at_entry):
        fill = min(price + CONFIG["滑點"], 0.99)   # 滑點：買得更貴
        fee = stake * CONFIG["手續費率"]
        self.bankroll -= (stake + fee)
        pos = {
            "time": now_str(), "market": market, "side": side,
            "fill_price": fill, "p_fair": round(p_fair, 4),
            "stake": stake, "fee": fee, "expiry": expiry_ts,
            "shares": stake / fill, "btc_at_entry": btc_at_entry,
        }
        self.open_positions.append(pos)
        self._mark_equity()
        log(f"📥 進場 {side} @{fill:.3f}（公允估 {p_fair:.3f}）"
            f" 投入 ${stake:.2f} | {market[:60]}")

    def settle(self, pos, won: bool):
        payout = pos["shares"] * 1.0 if won else 0.0
        pnl = payout - pos["stake"] - pos["fee"]
        self.bankroll += payout
        self.n_trades += 1
        self.n_wins += int(won)
        pos.update({"won": won, "pnl": round(pnl, 2)})
        self.closed.append(pos)
        self._mark_equity()
        emoji = "✅" if won else "❌"
        log(f"{emoji} 結算 {'WIN' if won else 'LOSE'} "
            f"PnL {pnl:+.2f} | 資金 ${self.bankroll:,.2f}")

    def _mark_equity(self):
        self.equity_curve.append((now_str(), self.bankroll))
        self.peak = max(self.peak, self.bankroll)
        drawdown = (self.peak - self.bankroll) / self.peak if self.peak else 0.0
        self.max_drawdown = max(self.max_drawdown, drawdown)

    def summary(self):
        wr = self.n_wins / self.n_trades * 100 if self.n_trades else 0
        roi = (self.bankroll - self.start) / self.start * 100
        return (f"\n===== 總結 =====\n"
                f"交易次數: {self.n_trades}  勝率: {wr:.1f}%\n"
                f"資金: ${self.bankroll:,.2f}（ROI {roi:+.2f}%）\n"
                f"最大回撤: {self.max_drawdown * 100:.1f}%\n"
                f"未平倉: {len(self.open_positions)} 筆\n")
