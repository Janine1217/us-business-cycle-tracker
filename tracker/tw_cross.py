"""台股大盤的跨市場與籌碼指標（規格 1.3、大盤籌碼指標；定義見 docs/技術面規格決策.md 第 15 項與融資、廣度兩項）。

每個指標回傳和 technical.evaluate 相同格式的規則（狀態＋數值＋規格原文），前端直接沿用。
資料缺漏時該項標為「資料缺漏」並附最後資料日期，不影響其他項目。
"""
from __future__ import annotations

from datetime import date

from . import store
from . import technical as T
from .market import read_bars
from .tw_chips import read_breadth, read_margin

TXT = {
    "SOX": "台股電子權值股高度連動美股半導體與科技股。費半未止跌前，台股難以單獨走強。",
    "IXIC": "台股電子權值股高度連動美股半導體與科技股（規格同時提到 NASDAQ，止跌定義比照費半）。",
    "FX": "新台幣走貶並突破盤整區間向上飆升，代表外資大舉提款匯出；新台幣必須出現由貶轉升的轉折，外資買盤回流，大盤才能結構性回穩。",
    "VIX": "VIX 飆升代表衍生性金融商品避險情緒高漲；VIX 從高檔反轉回落，股市技術面反彈才具備安全邊際。",
    "BREADTH": "大盤上漲但櫃買市場疲弱且全市場跌多於漲時，代表僅少數權值股護盤，中小型題材股無量陰跌。操作策略必須重大輕小。",
    "MARGIN": "（規格只列出指標名稱、沒有說明）四面楚歌段落：極易引發融資多殺多與系統性斷頭賣壓。",
}


def _missing(rid, name, why):
    return T._rule(rid, name, 0, "missing", "資料缺漏", "", {"說明": why})


def _ma(xs, n, i):
    return sum(xs[i - n + 1:i + 1]) / n if i >= n - 1 else None


SUPPLEMENT = "規格只寫偏多的轉折，偏空狀態為自行補充（決策第 28 項）"


def _ma_rule(key: str, rid: str, label: str, c: dict):
    bars = read_bars(key)
    n = c["sox_ma"]
    label += " " if label.isascii() else ""
    if len(bars) < n:
        return _missing(rid, f"{label}止跌（10 日線）", f"{label}資料不足")
    cl = [b["close"] for b in bars]
    i = len(cl) - 1
    m = _ma(cl, n, i)
    above = cl[i] > m
    since = next((bars[j]["date"] for j in range(i, n - 2, -1) if (cl[j] > _ma(cl, n, j)) != above), None)
    return T._rule(rid, f"{label}止跌（站上 10 日線）", 0, "bull" if above else "bear",
                   f"{label}已止跌（站上 10MA）" if above else f"{label}未止跌（10MA 之下）", TXT[key],
                   {f"{label}收盤": round(cl[i], 2), "10MA": round(m, 2), "資料日期": bars[i]["date"],
                    "連續天數起點": since}, since)


def sox_rule(c: dict):
    return _ma_rule("SOX", "X_SOX", "費半", c)


def nasdaq_rule(c: dict):
    return _ma_rule("IXIC", "X_IXIC", "NASDAQ", c)


def vix_rule(c: dict):
    rows = store.read_series("VIXCLS")
    k = c["vix_days"]
    if len(rows) < k:
        return _missing("X_VIX", "VIX 高檔反轉", "VIX 資料不足")
    win = rows[-k:]
    hi_d, hi = max(win, key=lambda r: r[1])
    v = rows[-1][1]
    drop = (1 - v / hi) * 100
    if hi >= c["vix_high"] and drop >= c["vix_drop_pct"]:
        st, sig = "高檔反轉回落", "bull"
    elif hi >= c["vix_high"]:
        st, sig = "仍在恐慌高檔", "bear"
    else:
        st, sig = f"近 {k} 日未達 {c['vix_high']}（非高檔）", "neutral"
    return T._rule("X_VIX", "VIX 高檔反轉", 0, sig, st, TXT["VIX"],
                   {"VIX": round(v, 2), "資料日期": rows[-1][0], f"近 {k} 日最高": round(hi, 2), "最高日期": hi_d,
                    "比最高回落": f"{drop:.1f}%", "門檻": f"曾 ≥ {c['vix_high']} 且回落 ≥ {c['vix_drop_pct']}%"},
                   note=SUPPLEMENT if sig == "bear" else "")


def fx_series(c: dict, backup: str | None) -> tuple[list[tuple[str, float]], str]:
    """USD/TWD 日收盤（倫敦日界）：Yahoo（非官方）為主；沒有資料或超過 7 天沒更新時改用 FRED。"""
    today = date.today().isoformat()
    y = [(b["date"], b["close"]) for b in read_bars("USDTWD") if b["date"] < today]   # 當天那根還沒收完，不納入判定
    f = store.read_series(backup) if backup else []
    stale = not y or (date.today() - date.fromisoformat(y[-1][0])).days > 7
    if stale and f and (not y or f[-1][0] > y[-1][0]):
        return f, f"FRED {backup}（Yahoo 抓不到或過舊，改用備援）"
    return y, "Yahoo Finance TWD=X（非官方介面）"


def fx_rule(c: dict, backup: str | None):
    s, src = fx_series(c, backup)
    n, k, w = c["fx_ma"], c["fx_breakout_days"], c.get("fx_confirm_days", 1)
    if len(s) < max(k, n + w) + 1:
        return _missing("X_FX", "新台幣匯率", "匯率資料不足"), s, src
    cl = [v for _, v in s]
    i = len(cl) - 1
    m = _ma(cl, n, i)
    prev_hi = max(cl[i - k:i])
    if cl[i] > prev_hi:
        st, sig = f"台幣急貶（USD/TWD 創 {k} 日新高）", "bear"
    elif all(cl[j] < _ma(cl, n, j) for j in range(i - w + 1, i + 1)):
        st, sig = f"由貶轉升（USD/TWD 連續 {w} 天在 20 日線之下）", "bull"
    elif cl[i] < m:
        st, sig = f"轉升待確認（跌破 20 日線，未滿 {w} 天）", "neutral"
    else:
        st, sig = "尚未轉升（USD/TWD 在 20 日線之上）", "neutral"
    below = 0
    while below <= i - n and cl[i - below] < _ma(cl, n, i - below):
        below += 1
    return T._rule("X_FX", "新台幣匯率（外資進出）", 0, sig, st, TXT["FX"],
                   {"USD/TWD": round(cl[i], 3), "資料日期": s[i][0], "20MA": round(m, 3),
                    "連續在 20MA 之下天數": below, f"前 {k} 日最高": round(prev_hi, 3), "來源": src},
                   note="；".join(x for x in [SUPPLEMENT if sig == "bear" else "", "匯率為 Yahoo 倫敦日界收盤，非臺北外匯經紀 16:00 收盤"] if x)), s, src


def breadth_rule(c: dict):
    tw, tp = read_bars("TAIEX"), read_bars("TPEX")
    B = {r["date"]: r for r in read_breadth()}
    if len(tw) < 2 or len(tp) < 2 or not B:
        return _missing("X_BREADTH", "市場廣度（重大輕小）", "加權、櫃買或漲跌家數資料缺漏")
    tpc = {b["date"]: b["close"] for b in tp}
    days = [b["date"] for b in tw]
    twc = [b["close"] for b in tw]

    def flag(j):
        d, dp = days[j], days[j - 1]
        if d not in B or d not in tpc or dp not in tpc:
            return None
        return twc[j] > twc[j - 1] and tpc[d] < tpc[dp] and B[d]["down"] > B[d]["up"]
    i = len(days) - 1
    while i > 1 and days[i] not in B:   # 漲跌家數晚間才公布：用加權與漲跌家數都有資料的最近一天
        i -= 1
    f = flag(i)
    recent = [days[j] for j in range(max(1, i - c["breadth_days"] + 1), i + 1) if flag(j)]
    d = days[i]
    b = {k: (int(v) if isinstance(v, float) else v) for k, v in B.get(d, {}).items()}
    vals = {"資料日期": d, "加權漲跌": round(twc[i] - twc[i - 1], 2),
            "櫃買漲跌": round(tpc[d] - tpc[days[i - 1]], 2) if d in tpc and days[i - 1] in tpc else None,
            "上市上漲家數": b.get("up"), "上市下跌家數": b.get("down"), "持平": b.get("flat"),
            f"近 {c['breadth_days']} 日出現次數": len(recent), "出現日期": recent or None}
    if f is None:
        return T._rule("X_BREADTH", "市場廣度（重大輕小）", 0, "missing", "資料缺漏", TXT["BREADTH"], vals)
    st = "重大輕小（加權漲、櫃買跌、跌多於漲）" if f else "未出現重大輕小"
    return T._rule("X_BREADTH", "市場廣度（重大輕小）", 0, "weak" if f else "neutral", st, TXT["BREADTH"], vals,
                   d if f else None,
                   "判定：加權收漲、櫃買收跌、上市股票下跌家數 > 上漲家數，三者同時成立")


def margin_rule(c: dict):
    rows = [r for r in read_margin() if r.get("ratio")]
    if not rows:
        return _missing("X_MARGIN", "融資維持率（自行估算）", "融資資料缺漏"), []
    r = rows[-1]
    v = r["ratio"]
    allv = sorted(x["ratio"] for x in rows)
    pct = sum(1 for x in allv if x < v) / len(allv) * 100
    if v < c["margin_very_low"]:
        st, sig = f"低於 {c['margin_very_low']}%：斷頭賣壓沉重", "bear"
    elif v < c["margin_low"]:
        st, sig = f"低於 {c['margin_low']}%：接近斷頭賣壓區", "weak"
    else:
        st, sig = f"{c['margin_low']}% 以上（3 年百分位 {pct:.0f}）", "neutral"
    return T._rule("X_MARGIN", "融資維持率（上市＋上櫃，自行估算）", 0, sig, st, TXT["MARGIN"],
                   {"維持率": f"{v:.1f}%", "資料日期": r["date"], "上市": f"{r['twse_ratio']:.1f}%" if r.get("twse_ratio") else None,
                    "上櫃": f"{r['tpex_ratio']:.1f}%" if r.get("tpex_ratio") else None,
                    "融資金額（億元）": round((r.get("twse_amount") or 0) + (r.get("tpex_amount") or 0), 1),
                    f"{rows[0]['date']} 以來百分位": f"{pct:.0f}", "期間最低／最高": f"{allv[0]:.1f}%／{allv[-1]:.1f}%",
                    "門檻（市場慣例，未查證）": f"< {c['margin_very_low']}% 偏空／< {c['margin_low']}% 轉弱"},
                   note="估算：個股融資餘額 × 收盤價 ÷ 融資金額；沒有收盤價的個股不計，數值可能略偏低"), rows


def cross_payload(cfg: dict) -> dict:
    c = cfg["technical"]["cross"]
    out_rules, charts = [], {}
    for fn in (sox_rule, nasdaq_rule, vix_rule):
        try:
            out_rules.append(fn(c))
        except Exception as e:  # noqa: BLE001 — 單一指標失敗只影響該項
            out_rules.append(_missing("X_ERR", fn.__name__, f"{type(e).__name__}: {str(e)[:120]}"))
    try:
        r, s, src = fx_rule(c, cfg["technical"].get("fx_backup"))
        out_rules.append(r)
        if s:
            charts["fx"] = {"name": "美元兌新台幣", "source": src, "x": [d for d, _ in s[-750:]], "y": [round(v, 3) for _, v in s[-750:]]}
    except Exception as e:  # noqa: BLE001
        out_rules.append(_missing("X_FX", "新台幣匯率", f"{type(e).__name__}: {str(e)[:120]}"))
    try:
        out_rules.append(breadth_rule(c))
    except Exception as e:  # noqa: BLE001
        out_rules.append(_missing("X_BREADTH", "市場廣度（重大輕小）", f"{type(e).__name__}: {str(e)[:120]}"))
    try:
        r, rows = margin_rule(c)
        out_rules.append(r)
        if rows:
            charts["margin"] = {"name": "融資維持率（%）", "x": [x["date"] for x in rows], "y": [round(x["ratio"], 2) for x in rows],
                                "lines": [c["margin_very_low"], c["margin_low"]]}
    except Exception as e:  # noqa: BLE001
        out_rules.append(_missing("X_MARGIN", "融資維持率", f"{type(e).__name__}: {str(e)[:120]}"))
    for r in out_rules:
        r["action_zh"] = r["action"]
    return {"rules": out_rules, "charts": charts}
