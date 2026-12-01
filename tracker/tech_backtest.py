"""大盤技術面回測：通用規則（源自台股）套用到美股大盤前的驗證（docs/技術面規格決策.md 第四節）。

方法：
- 每條規則的多方／空方訊號，看訊號當天收盤買進後 20 個交易日的報酬，和「任一天進場」的基準比較
- 分三段：1970–1999、2000–2012、2013–2026（指數資料較晚開始的從資料起點算）
- 有效＝三段中至少兩段：多方訊號平均報酬高於基準、空方訊號平均報酬低於基準
- 規則 1 另外當作進出場策略：最大回撤小於買進持有才算該段通過
- 不調參數；加權指數只當作對照（規則出處市場），不影響美股是否上線
- 另外重算規格 2.1「美股週一大漲逾 2%」統計

限制：價格指數不含股利、不計交易成本；訊號常連續出現（同一段行情重複計算），樣本數會偏多。
"""
from __future__ import annotations

import json
from statistics import mean

from . import technical as T
from .market import read_bars
from .settings import DATA_DIR, DOCS_DIR, load_config, stamp

PERIODS = [("1970–1999", "1970-01-01", "1999-12-31"), ("2000–2012", "2000-01-01", "2012-12-31"),
           ("2013–2026", "2013-01-01", "2099-12-31")]
FWD = 20
MIN_N = 10          # 樣本少於此數時標示「樣本少」
OUT_JSON = DATA_DIR / "tech_backtest.json"
OUT_MD = DOCS_DIR / "技術面回測.md"

# 訊號：(代號, 名稱, 方向, 所屬規則)
SIGNALS = [
    ("R1_BUY", "規則 1 建立波段多單（站上 10MA；台股需帶量、美股不看量）", "bull", "R1"),
    ("R1_EXIT", "規則 1 清倉出場（跌破 10MA）", "bear", "R1"),
    ("R1_BUY_SPEC", "〔比較〕規則 1 進場：規格版（當天帶量）", "bull", "R1"),
    ("R1_BUY_W5", "〔比較〕規則 1 進場：站上 10MA 且 5 日內曾帶量", "bull", "R1"),
    ("R1_BUY_NOVOL", "〔比較〕規則 1 進場：站上 10MA 不看量", "bull", "R1"),
    ("R2_FULL", "規則 2 積極做多（守住缺口、站上月線）", "bull", "R2"),
    ("R2_REBOUND", "規則 2 反彈續抱（守住缺口、月線之下）", "bull", "R2"),
    ("R2_STOP", "規則 2 強制停損（收盤回補缺口）", "bear", "R2"),
    ("THREE_UP", "三陽開泰（站上 5、10、20MA）", "bull", "L2"),
    ("THREE_DOWN", "三聲無奈（跌破 5、10、20MA）", "bear", "L2"),
    ("FOUR_UP", "四海遊龍（帶量站上 5–60MA）", "bull", "L3"),
    ("FOUR_DOWN", "四面楚歌（長黑摜破季線）", "bear", "L3"),
    ("WMA_UP", "站回 20 週線", "bull", "L4"),
    ("WMA_DOWN", "跌破 20 週線", "bear", "L4"),
    ("YEAR_BREAK", "年線失守且下彎", "bear", "L4"),
    ("FALSE_BREAKDOWN", "假破底真穿頭（收回 120 日低點）", "bull", "PAT"),
    ("FALSE_BREAKOUT", "假突破真破底（跌回 120 日高點）", "bear", "PAT"),
    ("HV_LOW", "低檔天量出現（60MA 之下的 120 日最大量）", "bull", "HV"),
    ("HV_HIGH_BREAK", "高檔天量低點跌破", "bear", "HV"),
]


def signal_days(bars: list[dict], rp: dict, no_volume: bool, r1_entry: str = "same_day") -> dict[str, list[int]]:
    """每種訊號發生的交易日索引（只用當日以前的資料）。"""
    n = len(bars)
    ind = T.indicators(bars, rp, no_volume)
    c = [b["close"] for b in bars]
    idx = {b["date"]: j for j, b in enumerate(bars)}
    ev = T.evaluate(bars, rp, None, no_volume, r1_entry)["events"]
    out = {k: [idx[d] for d in ev[k]] for k in ("THREE_UP", "THREE_DOWN", "FOUR_UP", "FOUR_DOWN",
                                                 "FALSE_BREAKDOWN", "FALSE_BREAKOUT", "R2_STOP")}
    # R1＝該市場採用的版本（台股照規格、美股不看量）；另外兩種只做比較
    for key, mode in (("R1", r1_entry), ("R1_SPEC", "same_day"), ("R1_W5", "within5"), ("R1_NOVOL", "none")):
        st = T.rule1_states(bars, ind, mode)
        out[key.replace("R1", "R1_BUY")] = [j for j in range(n) if st[j][1] == "BUY_ENTRY"]
        if key == "R1":
            out["R1_EXIT"] = [j for j in range(n) if st[j][1] == "EXIT_ALL"]
            out["_R1_POS"] = [{"LONG": 1.0, "HALF": 0.5}.get(x[0], 0.0) for x in st]
        else:
            out["_R1_POS" + key[2:]] = [{"LONG": 1.0, "HALF": 0.5}.get(x[0], 0.0) for x in st]
    # 規則 2：進入「積極做多」「反彈續抱」的第一天
    gs = T.gaps(bars, rp["gap_lookback"])
    prev = None
    out["R2_FULL"], out["R2_REBOUND"] = [], []
    for j in range(n):
        a = T.rule2_state(bars, ind, gs, j, rp)[0]
        if a != prev:
            if a == "FULL_BULLISH":
                out["R2_FULL"].append(j)
            elif a == "HOLD_AND_REBOUND":
                out["R2_REBOUND"].append(j)
        prev = a
    # 20 週線、年線
    w, m240 = ind["wma"], ind["ma240"]
    out["WMA_UP"] = [j for j in range(1, n) if w[j] and w[j - 1] and c[j] >= w[j] and c[j - 1] < w[j - 1]]
    out["WMA_DOWN"] = [j for j in range(1, n) if w[j] and w[j - 1] and c[j] < w[j] and c[j - 1] >= w[j - 1]]
    yb = [m240[j] is not None and c[j] < m240[j] and T._slope(m240, j, rp["slope_days"]) == "下彎" for j in range(n)]
    out["YEAR_BREAK"] = [j for j in range(1, n) if yb[j] and not yb[j - 1]]
    # 天量
    out["HV_LOW"], out["HV_HIGH_BREAK"] = [], []
    if not no_volume:
        H = rp["heavy_volume_days"]
        seen_low, broken = set(), set()
        for j in range(H, n):
            hj = T.heavy_bar(bars, j, H)
            if hj is None or ind["ma60"][hj] is None:
                continue
            high_zone = bars[hj]["close"] > ind["ma60"][hj]
            if not high_zone and hj == j and hj not in seen_low:
                seen_low.add(hj)
                out["HV_LOW"].append(j)
            if high_zone and hj not in broken and c[j] < bars[hj]["low"]:
                broken.add(hj)
                out["HV_HIGH_BREAK"].append(j)
    return out


def _fwd(c: list[float], j: int) -> float | None:
    return (c[j + FWD] / c[j] - 1) * 100 if j + FWD < len(c) else None


def _period_of(d: str, start: str) -> int | None:
    for k, (_, a, b) in enumerate(PERIODS):
        if a <= d <= b and d >= start:
            return k
    return None


def _strategy(c: list[float], pos: list[float], lo: int, hi: int) -> dict:
    """lo～hi 期間：第 t 日收盤決定的持倉，承擔 t→t+1 的報酬。"""
    eq, peak, mdd, bh_peak, bh_mdd, bh = 1.0, 1.0, 0.0, 1.0, 0.0, 1.0
    for t in range(lo, hi):
        r = c[t + 1] / c[t] - 1
        eq *= 1 + pos[t] * r
        bh *= 1 + r
        peak, bh_peak = max(peak, eq), max(bh_peak, bh)
        mdd, bh_mdd = min(mdd, eq / peak - 1), min(bh_mdd, bh / bh_peak - 1)
    yrs = max((hi - lo) / 252, 1e-9)
    return {"cagr": (eq ** (1 / yrs) - 1) * 100, "mdd": mdd * 100, "bh_cagr": (bh ** (1 / yrs) - 1) * 100,
            "bh_mdd": bh_mdd * 100, "exposure": mean(pos[lo:hi]) * 100 if hi > lo else 0}


def backtest_symbol(bars: list[dict], rp: dict, no_volume: bool, r1_entry: str = "same_day") -> dict:
    c = [b["close"] for b in bars]
    d = [b["date"] for b in bars]
    start = d[0]
    sig = signal_days(bars, rp, no_volume, r1_entry)
    per = []
    for k, (name, a, b) in enumerate(PERIODS):
        js = [j for j in range(len(bars)) if a <= d[j] <= b]
        if len(js) < 252:
            per.append(None); continue
        f = [x for x in (_fwd(c, j) for j in js) if x is not None]
        lo, hi = js[0], min(js[-1], len(c) - 1)
        strat = {m: _strategy(c, sig[f"_R1_POS{m}"], lo, hi) for m in ("", "_SPEC", "_W5", "_NOVOL")}
        per.append({"name": name, "from": d[lo], "to": d[hi], "base_mean": mean(f), "base_up": sum(x > 0 for x in f) / len(f) * 100,
                    "strategy": strat})
    res = {}
    for key, title, side, rule in SIGNALS:
        rows = []
        for k, p in enumerate(per):
            if p is None:
                rows.append(None); continue
            f = [x for x in (_fwd(c, j) for j in sig.get(key, []) if _period_of(d[j], start) == k) if x is not None]
            if not f:
                rows.append({"n": 0, "mean": None, "up": None, "pass": None}); continue
            m = mean(f)
            ok = m > p["base_mean"] if side == "bull" else m < p["base_mean"]
            rows.append({"n": len(f), "mean": m, "up": sum(x > 0 for x in f) / len(f) * 100, "pass": ok})
        valid = [r for r in rows if r and r["pass"] is not None]
        npass = sum(r["pass"] for r in valid)
        res[key] = {"title": title, "side": side, "rule": rule, "periods": rows, "n_periods": len(valid),
                    "n_pass": npass, "passed": npass >= 2,
                    "few": any(r["n"] < MIN_N for r in valid)}
    # 規則 1 策略：最大回撤小於買進持有，且「年化報酬 ÷ |最大回撤|」優於買進持有（決策第 24 項）
    def ratio(cg, dd):
        return cg / abs(dd) if dd else (float("inf") if cg > 0 else 0.0)
    r1s = []
    for p in per:
        if p is None:
            r1s.append(None); continue
        s = p["strategy"][""]
        s["ratio"], s["bh_ratio"] = ratio(s["cagr"], s["mdd"]), ratio(s["bh_cagr"], s["bh_mdd"])
        r1s.append(bool(s["mdd"] > s["bh_mdd"] and s["ratio"] > s["bh_ratio"]))
    valid = [x for x in r1s if x is not None]
    res["R1_STRATEGY"] = {"title": "規則 1 進出場策略：回撤較小且年化÷回撤優於買進持有", "rule": "R1", "side": "strategy",
                          "periods": r1s, "n_periods": len(valid), "n_pass": sum(valid), "passed": sum(valid) >= 2}
    return {"periods": per, "signals": res, "start": start, "end": d[-1]}


def monday_stat(bars: list[dict]) -> dict:
    """規格 2.1：S&P 500 自 1993 年起「週一單日大漲逾 2%」之後 1 年、3 個月的表現。"""
    from datetime import date
    c = [b["close"] for b in bars]
    ev = []
    for j in range(1, len(bars)):
        dd = date.fromisoformat(bars[j]["date"])
        if bars[j]["date"] < "1993-01-01" or dd.weekday() != 0:
            continue
        chg = (c[j] / c[j - 1] - 1) * 100
        if chg <= 2:
            continue
        fri_low = bars[j - 1]["low"]   # 前一個交易日（通常是週五）的最低點
        y1 = (c[j + 252] / c[j] - 1) * 100 if j + 252 < len(c) else None
        win = bars[j + 1:j + 64]
        ev.append({"date": bars[j]["date"], "chg": chg, "y1": y1,
                   "break_low": any(b["low"] < fri_low for b in win) if len(win) == 63 else None,
                   "break_close": any(b["close"] < fri_low for b in win) if len(win) == 63 else None})
    y = [e["y1"] for e in ev if e["y1"] is not None]
    bl = [e["break_low"] for e in ev if e["break_low"] is not None]
    bc = [e["break_close"] for e in ev if e["break_close"] is not None]
    return {"events": ev, "n": len(ev), "y1_n": len(y), "y1_up": sum(x > 0 for x in y), "y1_mean": mean(y) if y else None,
            "q_n": len(bl), "q_break_low": sum(bl), "q_break_close": sum(bc)}


def _f(x, n=2, pct=False):
    return "—" if x is None else f"{x:+.{n}f}%" if pct else f"{x:.{n}f}"


def write_report(R: dict, now: str) -> None:
    L = ["# 技術面回測（通用規則套用到美股大盤）", "",
         f"> 產生時間：{now}（台灣時間）｜產生方式：`python run.py tech-backtest`  ",
         "> 資料：Yahoo Finance（非官方介面）S&P 500、NASDAQ、費半、道瓊；證交所加權指數（對照）。價格指數不含股利、不計交易成本。  ",
         "> 規則定義：docs/技術面規格決策.md；本報告只驗證、不調參數。僅供參考，非投資建議。", "",
         "## 判定方式", "",
         f"- 訊號當天收盤進場，看 {FWD} 個交易日後的報酬；基準＝該段期間任一天進場的 {FWD} 日平均報酬",
         "- 分三段：1970–1999、2000–2012、2013–2026；多方訊號平均報酬高於基準、空方訊號低於基準，該段算通過",
         "- **三段中至少兩段通過＝有效**（資料只涵蓋兩段的指數，需兩段都通過）；規則 1 進出場策略另看：最大回撤小於買進持有，且年化報酬÷|最大回撤| 優於買進持有",
         "- 規則 1 進場：台股照規格（當天帶量）、美股不看量；美股各指數只顯示自己有效的訊號（docs/技術面規格決策.md 第 23–25 項）",
         f"- 樣本少於 {MIN_N} 次的段落標「樣本少」；訊號常連續出現，同一段行情會重複計算", ""]
    us = [k for k in R["symbols"] if R["symbols"][k]["market"] == "us"]
    # 總表
    L += ["## 總表：各訊號在各指數是否有效", "", "| 訊號 | 方向 | " + " | ".join(R["symbols"][k]["name"] for k in us) +
          " | 加權指數（對照） |", "|---|---|" + "---|" * (len(us) + 1)]
    for key, title, side, rule in SIGNALS + [("R1_STRATEGY", "規則 1 進出場策略：回撤較小且年化÷回撤優於買進持有", "strategy", "R1")]:
        cells = []
        for k in us + ["TAIEX"]:
            s = R["symbols"].get(k, {}).get("signals", {}).get(key)
            if not s or s["n_periods"] == 0:
                cells.append("—")
            else:
                cells.append(f"{'✅' if s['passed'] else '✕'} {s['n_pass']}/{s['n_periods']}" + ("（樣本少）" if s.get("few") else ""))
        L.append(f"| {title} | {'多' if side == 'bull' else '空' if side == 'bear' else '策略'} | " + " | ".join(cells) + " |")
    L.append("")
    # 各指數明細
    for k, S in R["symbols"].items():
        L += [f"## {S['name']}（{S['start']} ～ {S['end']}）" + ("｜對照" if S["market"] == "tw" else ""), ""]
        if S.get("note"):
            L += [f"> {S['note']}", ""]
        per = [p for p in S["periods"]]
        L += ["| 期間 | 基準 20 日平均 | 基準上漲比例 | 規則 1 策略 年化／最大回撤／年化÷回撤 | 買進持有 年化／最大回撤／年化÷回撤 | 規則 1 持股時間 |",
              "|---|---|---|---|---|---|"]
        for p in per:
            if p is None:
                continue
            s = p["strategy"][""]
            L.append(f"| {p['name']}（{p['from']}～{p['to']}） | {_f(p['base_mean'], pct=True)} | {p['base_up']:.1f}% | "
                     f"{_f(s['cagr'], 1, True)}／{s['mdd']:.1f}%／{s['ratio']:.2f} | {_f(s['bh_cagr'], 1, True)}／{s['bh_mdd']:.1f}%／{s['bh_ratio']:.2f} | {s['exposure']:.0f}% |")
        L += ["", "| 訊號 | " + " | ".join(p["name"] + "（次數／20 日平均／上漲比例）" for p in per if p) + " | 結果 |",
              "|---|" + "---|" * (sum(1 for p in per if p) + 1)]
        for key, title, side, rule in SIGNALS:
            s = S["signals"][key]
            cells = []
            for r, p in zip(s["periods"], per):
                if p is None:
                    continue
                if not r or r["n"] == 0:
                    cells.append("—")
                else:
                    cells.append(f"{r['n']}／{_f(r['mean'], pct=True)}／{r['up']:.0f}% {'✓' if r['pass'] else '✕'}")
            L.append(f"| {title} | " + " | ".join(cells) + f" | {'✅ 有效' if s['passed'] else '✕ 無效'} {s['n_pass']}/{s['n_periods']} |")
        L += ["", "規則 1 三種進場版本比較（年化／最大回撤／持股時間）：", ""]
        for p in per:
            if p is None:
                continue
            st = p["strategy"]
            L.append(f"- {p['name']}：規格（當天帶量）{_f(st['_SPEC']['cagr'], 1, True)}／{st['_SPEC']['mdd']:.1f}%／{st['_SPEC']['exposure']:.0f}%；"
                     f"5 日內帶量 {_f(st['_W5']['cagr'], 1, True)}／{st['_W5']['mdd']:.1f}%／{st['_W5']['exposure']:.0f}%；"
                     f"不看量 {_f(st['_NOVOL']['cagr'], 1, True)}／{st['_NOVOL']['mdd']:.1f}%／{st['_NOVOL']['exposure']:.0f}%；"
                     f"買進持有 {_f(st['']['bh_cagr'], 1, True)}／{st['']['bh_mdd']:.1f}%")
        L.append("")
    # 週一大漲
    M = R["monday"]
    L += ["## 規格 2.1 重算：S&P 500 週一單日大漲逾 2%（1993 年起）", "",
          "| 項目 | 規格原文 | 重算結果 |", "|---|---|---|",
          f"| 事件次數 | 20 次（1993–2026） | {M['n']} 次 |",
          f"| 1 年後上漲機率 | 85%（17/20） | {M['y1_up'] / M['y1_n'] * 100:.0f}%（{M['y1_up']}/{M['y1_n']}，未滿 1 年的不計） |",
          f"| 1 年後平均累積漲幅 | +25.2% | {_f(M['y1_mean'], 1, True)} |",
          f"| 3 個月內跌破前週五低點 | 50%（10/20） | 盤中最低：{M['q_break_low'] / M['q_n'] * 100:.0f}%（{M['q_break_low']}/{M['q_n']}）；"
          f"收盤：{M['q_break_close'] / M['q_n'] * 100:.0f}%（{M['q_break_close']}/{M['q_n']}） |", "",
          "重算口徑：週一收盤比前一交易日收盤漲 > 2%；1 年＝252 個交易日；3 個月＝之後 63 個交易日；「前週五低點」＝前一交易日最低價。"
          "規格沒有說明篩選口徑，次數不同可能來自口徑差異（例如用開盤、或只算恐慌期間）。", "",
          "<details><summary>事件明細</summary>", "", "| 日期 | 當日漲幅 | 1 年後 | 3 個月內破前週五低點（盤中） |", "|---|---|---|---|"]
    for e in M["events"]:
        L.append(f"| {e['date']} | {e['chg']:+.2f}% | {_f(e['y1'], 1, True)} | {'—' if e['break_low'] is None else '是' if e['break_low'] else '否'} |")
    L += ["", "</details>", ""]
    DOCS_DIR.mkdir(exist_ok=True)
    OUT_MD.write_text("\n".join(L) + "\n", encoding="utf-8")


def run_tech_backtest() -> dict:
    cfg = load_config()
    Tc = cfg["technical"]
    rp = Tc["rules"]
    R = {"generated": stamp(cfg), "symbols": {}}
    for mk, m in Tc["markets"].items():
        for key, sc in m["symbols"].items():
            if mk == "tw" and key != "TAIEX":
                continue
            bars = read_bars(key)
            if not bars:
                continue
            r = backtest_symbol(bars, rp, bool(sc.get("no_volume")), m.get("r1_entry", "same_day"))
            r |= {"name": sc["name"], "market": mk, "r1_entry": m.get("r1_entry", "same_day")}
            # 畫面顯示清單：有開 backtest_filter 的市場只顯示該指數有效的訊號（決策第 23 項）
            r["display"] = [k for k, v in r["signals"].items() if v["passed"] and not k.startswith("R1_BUY_")] \
                if m.get("backtest_filter") else None
            if sc.get("no_volume"):
                r["note"] = "沒有成交量資料：帶量條件一律略過（三種規則 1 版本相同），天量規則不適用"
            if key == "IXIC":
                r["note"] = "1984-10 以前只有收盤價、沒有成交量：該期間需要帶量的訊號不會出現"
            R["symbols"][key] = r
    spx = read_bars("SPX")
    R["monday"] = monday_stat(spx)
    OUT_JSON.write_text(json.dumps(R, ensure_ascii=False, default=lambda o: None, indent=0), encoding="utf-8")
    write_report(R, R["generated"])
    return R
