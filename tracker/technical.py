"""大盤技術面：指標計算與規則引擎（規格 docs/specs/market-technical.md，定義 docs/技術面規格決策.md）。

每條規則都回傳「狀態＋用到的數值＋規格原文說明」，畫面上可以追溯是哪一條規則、哪些數字觸發。
所有判斷只用當日以前的資料（回測不偷看未來）。資料缺漏（例如費半 2005 年前沒有成交量）時，
相關條件標為「資料缺漏」，不當作成立或不成立。

輸出：
- evaluate(bars, rp, override) → {"date", "close", "values", "rules": [...], "events": {...}}
  - rules：最新一天每條規則的狀態（給畫面）
  - events：每條規則歷史上觸發的日期（給回測、畫圖）
- daily_states(bars, rp) → 每天的規則狀態序列（給回測）
"""
from __future__ import annotations

from datetime import date

Bar = dict


# ── 指標 ────────────────────────────────────────────────
def sma(xs: list[float | None], n: int) -> list[float | None]:
    """簡單移動平均（含當日）；視窗內有缺值就回傳 None。"""
    out: list[float | None] = []
    s, bad = 0.0, 0
    for i, x in enumerate(xs):
        if x is None:
            bad += 1
        else:
            s += x
        if i >= n:
            old = xs[i - n]
            if old is None:
                bad -= 1
            else:
                s -= old
        out.append(s / n if i >= n - 1 and bad == 0 else None)
    return out


def week_sma(bars: list[Bar], n: int) -> list[float | None]:
    """週均線：每週以最後一個交易日收盤為週收盤；當週未結束時以當日收盤當作本週收盤。"""
    out, done = [], []          # done：已結束各週的收盤
    cur_week, cur_close = None, None
    for b in bars:
        wk = date.fromisoformat(b["date"]).isocalendar()[:2]
        if cur_week is not None and wk != cur_week:
            done.append(cur_close)
        cur_week, cur_close = wk, b["close"]
        closes = done[-(n - 1):] + [cur_close] if n > 1 else [cur_close]
        out.append(sum(closes) / n if len(closes) == n else None)
    return out


def indicators(bars: list[Bar], rp: dict, no_volume: bool = False) -> dict[str, list]:
    c = [b["close"] for b in bars]
    v = [b["volume"] for b in bars]
    ind = {f"ma{n}": sma(c, n) for n in rp["ma_days"]}
    ind["wma"] = week_sma(bars, rp["week_ma"])
    ind["vma"] = sma(v, rp["volume_ma"])
    ind["vol_ratio"] = [None if (x is None or m in (None, 0)) else x / m for x, m in zip(v, ind["vma"])]
    ind["with_volume"] = [True] * len(bars) if no_volume else \
        [None if r is None else r > rp["volume_ratio"] for r in ind["vol_ratio"]]   # 不看量：帶量條件一律略過
    return ind


def _slope(ma: list, i: int, k: int) -> str | None:
    """均線方向：比 k 個交易日前高＝翻揚、低＝下彎。"""
    if i < k or ma[i] is None or ma[i - k] is None:
        return None
    return "翻揚" if ma[i] > ma[i - k] else "下彎" if ma[i] < ma[i - k] else "持平"


def _r(x, n=2):
    return None if x is None else round(x, n)


# ── 缺口與天量 ────────────────────────────────────────────
def _ohlc_ok(b: Bar) -> bool:
    """有真正的開高低價：最高＝最低且沒有成交量，代表資料只有收盤價（例如 NASDAQ 1984-10 以前）。
    漲停或跌停鎖死（最高＝最低但有成交量）仍是有效 K 棒。"""
    return not (b["high"] == b["low"] and not b["volume"])
def gaps(bars: list[Bar], lookback: int) -> list[dict]:
    """所有多方缺口：當日最低價 > 前一日最高價；下緣＝前一日最高價。
    回補日＝之後第一個收盤跌破下緣的日子；只找 lookback 日內（超過就不再適用規則 2）。"""
    out = []
    for i in range(1, len(bars)):
        if not (_ohlc_ok(bars[i]) and _ohlc_ok(bars[i - 1])):
            continue
        if bars[i]["low"] > bars[i - 1]["high"]:
            g = {"i": i, "date": bars[i]["date"], "lower": bars[i - 1]["high"], "upper": bars[i]["low"], "filled_i": None}
            for j in range(i + 1, min(len(bars), i + lookback + 1)):
                if bars[j]["close"] < g["lower"]:
                    g["filled_i"] = j
                    break
            out.append(g)
    return out


def active_gap(gs: list[dict], i: int, lookback: int, as_of_prev: bool = True) -> dict | None:
    """第 i 天適用的缺口：lookback 日內最近一個、到前一天為止還沒回補的多方缺口（當天回補＝停損日）。"""
    ref = i - 1 if as_of_prev else i
    for g in reversed(gs):
        if g["i"] > ref:
            continue
        if ref - g["i"] >= lookback:
            break
        if g["filled_i"] is None or g["filled_i"] > ref:
            return g
    return None


def heavy_bar(bars: list[Bar], i: int, days: int) -> int | None:
    """近 days 日（含當日）成交量最大的那一天；成交量缺漏時回傳 None。"""
    lo = max(0, i - days + 1)
    vols = [(bars[j]["volume"], j) for j in range(lo, i + 1) if bars[j]["volume"] is not None]
    if len(vols) < (i - lo + 1) or not vols:
        return None
    return max(vols)[1]


# ── 規則 ────────────────────────────────────────────────
def _rule(rid, name, level, signal, action, text, values, since=None, note=""):
    return {"id": rid, "name": name, "level": level, "signal": signal, "action": action, "text": text,
            "values": values, "since": since, "note": note}


def rule1_states(bars, ind, entry: str = "same_day") -> list[tuple[str, str, str]]:
    """規則 1 一條線：持倉狀態機逐日推進。回傳每天 (持倉, 動作, 說明)。
    持倉：FLAT 空手、LONG 滿倉、HALF 減碼後半倉。規格只有 FLAT／LONG；
    減碼後收盤站回 5MA 加回滿倉（docs/技術面規格決策.md 第 18 項）。"""
    # entry：same_day＝規格（站上 10MA 當天帶量）；within5＝5 個交易日內曾帶量；none＝不看量（後兩者只用於回測比較）
    pos, out = "FLAT", []
    for i, b in enumerate(bars):
        c, m5, m10 = b["close"], ind["ma5"][i], ind["ma10"][i]
        if entry == "none":
            wv = True
        elif entry == "within5":
            w5 = ind["with_volume"][max(0, i - 4):i + 1]
            wv = True if any(w5) else None if any(x is None for x in w5) else False
        else:
            wv = ind["with_volume"][i]
        if m5 is None or m10 is None:
            out.append((pos, "NA", "均線資料不足")); continue
        if pos == "FLAT":
            if c > m10 and wv is None:
                out.append((pos, "MISSING", "收盤站上 10MA，但成交量資料缺漏，無法判斷是否帶量"))
            elif c > m10 and wv:
                pos = "LONG"
                out.append((pos, "BUY_ENTRY", "突破10MA扭轉空頭慣性，建立波段多單"))
            else:
                out.append((pos, "WAIT", "未站上10MA前嚴禁盲目猜底"))
        else:
            if c < m10:
                pos = "FLAT"
                out.append((pos, "EXIT_ALL", "收盤實質跌破10MA，宣告波段反彈終結，清倉出場"))
            elif c < m5:
                if pos == "LONG":
                    pos = "HALF"
                    out.append((pos, "REDUCE_HALF", "跌破5MA極短線轉弱，減碼50%部位鎖定利潤"))
                else:
                    out.append((pos, "HOLD_HALF", "仍在5MA之下、10MA之上：維持減碼後的半倉"))
            elif pos == "HALF":
                pos = "LONG"
                out.append((pos, "ADD_BACK", "收盤站回5MA：加回滿倉（原規格未定義，依決策紀錄第 18 項）"))
            else:
                out.append((pos, "HOLD", "站穩10MA之上，波段趨勢續抱"))
    return out


ACTION_ZH = {"BUY_ENTRY": "建立波段多單", "WAIT": "觀望", "REDUCE_HALF": "減碼一半", "EXIT_ALL": "清倉出場",
             "HOLD": "續抱", "HOLD_HALF": "維持半倉", "ADD_BACK": "加回滿倉", "HOLD_AND_REBOUND": "反彈續抱（持股 3–5 成）", "FULL_BULLISH": "調高持股、積極做多",
             "HARD_STOP_LOSS": "強制停損", "NA": "資料不足", "MISSING": "資料缺漏"}
SIGNAL = {"BUY_ENTRY": "bull", "HOLD": "bull", "FULL_BULLISH": "bull", "HOLD_AND_REBOUND": "bull",
          "REDUCE_HALF": "weak", "HOLD_HALF": "weak", "ADD_BACK": "bull", "WAIT": "neutral", "EXIT_ALL": "bear", "HARD_STOP_LOSS": "bear",
          "NA": "na", "MISSING": "missing"}


def rule2_state(bars, ind, gs, i, rp) -> tuple[str, str, dict | None]:
    """規則 2 反彈看撐不看壓。回傳 (動作, 說明, 缺口)。沒有缺口時為「不適用」。"""
    g = active_gap(gs, i, rp["gap_lookback"])
    if g is None:
        return "NONE", "60 個交易日內沒有未回補的多方缺口，本規則不適用", None
    c, m5, m20 = bars[i]["close"], ind["ma5"][i], ind["ma20"][i]
    if m5 is None or m20 is None:
        return "NA", "均線資料不足", g
    if c < g["lower"]:
        return "HARD_STOP_LOSS", "多方缺口遭收盤完全封閉，反彈失敗，嚴格執行強制停損", g
    if c < m5:   # 原規格沒有回傳值；依決策第 2 項：減碼一半
        return "REDUCE_HALF", "守住缺口但跌破5MA：減碼一半（原規格未定義，依決策紀錄第 2 項）", g
    if c < m20:
        return "HOLD_AND_REBOUND", "支撐未破，反彈持續，持股水位壓在3-5成，切忌因預設上方均線壓力而預先賣出", g
    return "FULL_BULLISH", "帶量收復月線形成三陽開泰，調高持股水位積極做多", g


def _cross_events(flags: list[bool | None]) -> list[int]:
    """由 False 變 True 的日子。"""
    return [i for i in range(1, len(flags)) if flags[i] and flags[i - 1] is False]


def evaluate(bars: list[Bar], rp: dict, override: dict | None = None, no_volume: bool = False,
             r1_entry: str = "same_day") -> dict:
    override = override or {}
    n = len(bars)
    if n < 2:
        return {"date": None, "rules": [], "events": {}, "values": {}}
    ind = indicators(bars, rp, no_volume)
    c = [b["close"] for b in bars]
    i = n - 1
    b = bars[i]
    wv = ind["with_volume"][i]
    vol_txt = "不看量（無成交量資料）" if no_volume else "資料缺漏" if wv is None else "是" if wv else "否"
    k = rp["slope_days"]

    def ma(nm, j=i):
        return ind[nm][j]

    def above(j, names):
        vals = [ind[x][j] for x in names]
        if any(v is None for v in vals):
            return None
        return all(c[j] > v for v in vals)

    def below(j, names):
        vals = [ind[x][j] for x in names]
        if any(v is None for v in vals):
            return None
        return all(c[j] < v for v in vals)

    rules, events = [], {}

    # 規則 1：一條線
    r1 = rule1_states(bars, ind, r1_entry)
    pos, act, txt = r1[i]
    events["R1_BUY"] = [bars[j]["date"] for j in range(n) if r1[j][1] == "BUY_ENTRY"]
    events["R1_EXIT"] = [bars[j]["date"] for j in range(n) if r1[j][1] == "EXIT_ALL"]
    since = next((bars[j]["date"] for j in range(i, -1, -1) if r1[j][0] != pos), None)
    rules.append(_rule("R1", "規則 1：波段一條線（10MA）", 1, SIGNAL[act], act, txt,
                       {"收盤": _r(c[i]), "5MA": _r(ma("ma5")), "10MA": _r(ma("ma10")),
                        "成交量／20日均量": _r(ind["vol_ratio"][i]), "帶量": vol_txt, "持倉狀態": pos},
                       since, "持倉 HALF＝減碼後半倉；站回 5MA 加回滿倉為決策紀錄第 18 項補充的定義"
                       + ("；本市場進場不看量（決策第 25 項）" if r1_entry == "none" else "")))

    # 規則 2：缺口防守
    gs = gaps(bars, rp["gap_lookback"])
    if override.get("gap_date"):
        gs = [g for g in gs if g["date"] <= override["gap_date"]]
        gs = [g for g in gs if g["date"] == override["gap_date"]] or gs[-1:]
    act2, txt2, g = rule2_state(bars, ind, gs, i, rp)
    vals2 = {"收盤": _r(c[i]), "5MA": _r(ma("ma5")), "20MA": _r(ma("ma20")), "帶量": vol_txt}
    if g:
        vals2 |= {"缺口日期": g["date"], "缺口下緣": _r(g["lower"]), "缺口上緣": _r(g["upper"])}
    open_gaps = [gg for gg in gs if i - gg["i"] < rp["gap_lookback"] and (gg["filled_i"] is None or gg["filled_i"] > i)]
    if open_gaps:
        vals2["60日內所有未回補缺口（日期／下緣）"] = [[gg["date"], _r(gg["lower"])] for gg in reversed(open_gaps)]
    events["R2_STOP"] = [bars[gg["filled_i"]]["date"] for gg in gs if gg["filled_i"] is not None
                         and gg["filled_i"] - gg["i"] < rp["gap_lookback"]]
    events["GAP"] = [gg["date"] for gg in gs]
    rules.append(_rule("R2", "規則 2：反彈看撐不看壓（多方缺口）", 1,
                       "na" if act2 == "NONE" else SIGNAL[act2], act2, txt2, vals2,
                       g["date"] if g else None,
                       "「帶量收復月線」的帶量另列，不影響判定" if act2 == "FULL_BULLISH" else ""))

    # 第二級：三陽開泰／三聲無奈
    three = ["ma5", "ma10", "ma20"]
    up3 = [above(j, three) for j in range(n)]
    dn3 = [below(j, three) for j in range(n)]
    events["THREE_UP"] = [bars[j]["date"] for j in _cross_events(up3)]
    events["THREE_DOWN"] = [bars[j]["date"] for j in _cross_events(dn3)]
    st = "三陽開泰（多頭）" if up3[i] else "三聲無奈（空頭）" if dn3[i] else "均線糾結（中性）" if up3[i] is not None else "資料不足"
    sig = "bull" if up3[i] else "bear" if dn3[i] else "neutral" if up3[i] is not None else "na"
    last_ev = max(events["THREE_UP"][-1:] + events["THREE_DOWN"][-1:], default=None)
    rules.append(_rule("L2", "第二級：三陽開泰／三聲無奈（5、10、20MA）", 2, sig, st,
                       "三陽開泰：自低檔帶量依序突破並站穩5、10、20日月均線，宣告短線空頭架構徹底扭轉"
                       if up3[i] else "三聲無奈：指數相繼跌破5日、10日與20日月均線，反彈將面臨層層解套賣壓"
                       if dn3[i] else "收盤介於 5、10、20MA 之間",
                       {"收盤": _r(c[i]), "5MA": _r(ma("ma5")), "10MA": _r(ma("ma10")), "20MA": _r(ma("ma20")),
                        "20MA方向": _slope(ind["ma20"], i, k), "帶量": vol_txt, "最近一次轉折": last_ev}, last_ev))

    # 第三級：四面楚歌／四海遊龍
    four = ["ma5", "ma10", "ma20", "ma60"]
    up4 = [above(j, four) for j in range(n)]
    longblack = []
    for j in range(n):
        if j == 0 or ind["ma60"][j] is None or ind["ma60"][j - 1] is None:
            longblack.append(False); continue
        chg = (c[j] / c[j - 1] - 1) * 100
        longblack.append(bars[j]["close"] < bars[j]["open"] and chg <= -rp["long_black_pct"]
                         and c[j - 1] >= ind["ma60"][j - 1] and c[j] < ind["ma60"][j])
    events["FOUR_DOWN"] = [bars[j]["date"] for j in range(n) if longblack[j]]
    up4v = [None if up4[j] is None else bool(up4[j] and ind["with_volume"][j]) if ind["with_volume"][j] is not None else None
            for j in range(n)]
    events["FOUR_UP"] = [bars[j]["date"] for j in range(1, n) if up4v[j] and up4[j - 1] is False]
    m60 = ma("ma60")
    if m60 is None:
        st4, sig4, txt4 = "資料不足", "na", ""
    elif c[i] >= m60:
        st4, sig4 = "季線之上", "bull"
        txt4 = "站在 60 日季線之上，長達一季的多頭架構維持"
    else:
        st4, sig4 = "季線之下", "bear"
        txt4 = "跌破 60 日季線；若為長黑摜破＝四面楚歌：任何反彈均為逃命波，極易引發融資多殺多與系統性斷頭賣壓"
    last4 = max(events["FOUR_DOWN"][-1:] + events["FOUR_UP"][-1:], default=None)
    rules.append(_rule("L3", "第三級：四面楚歌／四海遊龍（60MA 季線）", 3, sig4, st4, txt4,
                       {"收盤": _r(c[i]), "60MA": _r(m60), "60MA方向": _slope(ind["ma60"], i, k),
                        "最近四面楚歌（長黑摜破季線）": (events["FOUR_DOWN"] or [None])[-1],
                        "最近四海遊龍（帶量站上 5–60MA）": (events["FOUR_UP"] or [None])[-1]}, last4))

    # 第四級：20 週線、半年線、年線
    w, m120, m240 = ma("wma"), ma("ma120"), ma("ma240")
    s240 = _slope(ind["ma240"], i, k)
    year_break = m240 is not None and c[i] < m240 and s240 == "下彎"
    if w is None:
        st5, sig5 = "資料不足", "na"
    elif year_break:
        st5, sig5 = "年線失守且下彎", "bear"
    elif c[i] < w:
        st5, sig5 = "跌破 20 週線", "bear"
    else:
        st5, sig5 = "20 週線之上", "bull"
    txt5 = {"年線失守且下彎": "年線實質失守且下彎，代表經濟體陷入系統性衰退",
            "跌破 20 週線": "跌破20週均線代表長多慣性被徹底打破，任何未收復20週均線的反彈均只是中繼修正",
            "20 週線之上": "站在 20 週均線（長多命脈）之上；半年線、年線為大波段回檔的終極防守線"}.get(st5, "")
    rules.append(_rule("L4", "第四級：20 週線／半年線／年線", 4, sig5, st5, txt5,
                       {"收盤": _r(c[i]), "20週線": _r(w), "120MA": _r(m120), "120MA方向": _slope(ind["ma120"], i, k),
                        "240MA": _r(m240), "240MA方向": s240}))

    # 型態：假破底真穿頭／假突破真破底
    S, F = rp["swing_days"], rp["false_break_days"]
    fb_up, fb_dn = [], []
    for j in range(S, n):
        lo = min(bb["low"] for bb in bars[j - S:j])
        hi = max(bb["high"] for bb in bars[j - S:j])
        if c[j] < lo and c[j - 1] >= lo:          # 收盤跌破前 120 日最低點
            back = next((t for t in range(j + 1, min(n, j + F + 1)) if c[t] > lo), None)
            if back is not None:
                fb_up.append((bars[back]["date"], bars[j]["date"], lo))
        if c[j] > hi and c[j - 1] <= hi:
            back = next((t for t in range(j + 1, min(n, j + F + 1)) if c[t] < hi), None)
            if back is not None:
                fb_dn.append((bars[back]["date"], bars[j]["date"], hi))
    events["FALSE_BREAKDOWN"] = [x[0] for x in fb_up]
    events["FALSE_BREAKOUT"] = [x[0] for x in fb_dn]
    last_up, last_dn = (fb_up or [None])[-1], (fb_dn or [None])[-1]
    recent = sorted([x for x in (last_up and ("假破底真穿頭", *last_up), last_dn and ("假突破真破底", *last_dn)) if x],
                    key=lambda x: x[1])
    lastp = recent[-1] if recent else None
    in_window = lastp is not None and lastp[1] >= bars[max(0, i - 19)]["date"]   # 近 20 個交易日內才顯示為當前訊號
    rules.append(_rule("PAT", "型態：假破底真穿頭／假突破真破底（120 日高低點）", 1,
                       ("bull" if lastp[0] == "假破底真穿頭" else "bear") if in_window else "neutral",
                       lastp[0] if in_window else "近 20 日無",
                       ("主力低檔洗盤甩轎，型態破壞頭部，演變為強烈的報復性反折攻擊" if lastp[0] == "假破底真穿頭"
                        else "主力高檔誘多出貨，追價買盤轉為套牢賣壓，通常隨後引發報復性破底") if in_window else "",
                       {"最近假破底真穿頭（收回日／跌破日／120日低點）": [last_up[0], last_up[1], _r(last_up[2])] if last_up else None,
                        "最近假突破真破底（跌回日／突破日／120日高點）": [last_dn[0], last_dn[1], _r(last_dn[2])] if last_dn else None},
                       lastp[1] if lastp else None))

    # 天量 K 棒
    H = rp["heavy_volume_days"]
    hv_dates = override.get("heavy_volume_dates") or []
    idx = {bb["date"]: j for j, bb in enumerate(bars)}
    hj = None if no_volume else idx.get(hv_dates[0]) if hv_dates else heavy_bar(bars, i, H)
    if no_volume:
        rules.append(_rule("HV", "天量 K 棒防守（120 日最大量）", 1, "na", "不適用", "沒有成交量資料，本規則不適用", {}))
    elif hj is None:
        rules.append(_rule("HV", "天量 K 棒防守（120 日最大量）", 1, "missing", "資料缺漏", "成交量資料缺漏", {}))
    else:
        hb = bars[hj]
        high_zone = ind["ma60"][hj] is not None and hb["close"] > ind["ma60"][hj]
        broken_j = next((t for t in range(hj + 1, n) if c[t] < hb["low"]), None)
        if high_zone:
            st6, sig6 = ("高檔天量低點已跌破", "bear") if broken_j is not None else ("高檔天量低點未破", "neutral")
            txt6 = "高位爆出波段天量，若跌破該 K 棒最低點，代表高檔主力出貨換手失敗，後市凶多吉少"
        else:
            st6, sig6 = ("低檔天量低點失守", "bear") if broken_j is not None else ("低檔天量低點未破", "bull")
            txt6 = "崩跌低檔爆出天量，只要該大量 K 棒低點未再失守，代表主力大戶與政府基金承接換手，為短線止跌搶反彈的最強依據"
        rules.append(_rule("HV", "天量 K 棒防守（120 日最大量）", 1, sig6, st6, txt6,
                           {"天量日期": hb["date"], "天量": _r(hb["volume"]), "天量K棒低點": _r(hb["low"]),
                            "天量日位置": "高檔（60MA 之上）" if high_zone else "低檔（60MA 之下）", "收盤": _r(c[i]),
                            "跌破日": bars[broken_j]["date"] if broken_j is not None else None,
                            "手動指定": bool(hv_dates)}, hb["date"]))

    values = {"收盤": _r(c[i]), "開盤": _r(b["open"]), "最高": _r(b["high"]), "最低": _r(b["low"]),
              "成交量": _r(b["volume"]), **{f"{x}MA": _r(ind[f"ma{x}"][i]) for x in rp["ma_days"]}, "20週線": _r(w)}
    return {"date": b["date"], "close": c[i], "values": values, "rules": rules, "events": events}


def run_technical(only: list[str] | None = None) -> dict:
    from .market import read_bars
    from .settings import load_config
    cfg = load_config()
    T = cfg["technical"]
    out = {}
    for mk, m in T["markets"].items():
        for key, sc in m["symbols"].items():
            if only and key not in only:
                continue
            bars = read_bars(key)
            out[key] = {"name": sc["name"], "market": m["name"],
                        **evaluate(bars, T["rules"], (T.get("overrides") or {}).get(key), bool(sc.get("no_volume")),
                                  m.get("r1_entry", "same_day"))} if bars else \
                       {"name": sc["name"], "market": m["name"], "error": "沒有資料"}
    return out
