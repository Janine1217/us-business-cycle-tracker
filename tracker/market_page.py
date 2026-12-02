"""技術面分頁的資料：組合 K 線、均線、規則狀態、回測篩選與資料狀態，輸出 site/market-data.js。

和景氣儀表板的 data.js 分開：這裡任何錯誤都只影響技術面分頁（build 會攔下來，改寫成「資料缺漏」）。
美股依 data/tech_backtest.json 的 display 只顯示該指數回測有效的訊號（docs/技術面規格決策.md 第 23 項）。
"""
from __future__ import annotations

import json

from . import store
from . import technical as T
from .market import read_bars
from .settings import load_config, stamp
from .tech_backtest import OUT_JSON as BT_JSON, SIGNALS, monday_stat

SOURCE_LABEL = {"twse_tpex": ("臺灣證券交易所、證券櫃檯買賣中心", False), "twse_index": ("臺灣證券交易所", False), "twse_stock": ("臺灣證券交易所", False),
                "tpex_index": ("證券櫃檯買賣中心", False), "yahoo": ("Yahoo Finance", True)}
RULE_SIGNALS = {}   # 規則 → 底下的回測訊號（不含規則 1 進場的比較版本）
for _k, _t, _s, _r in SIGNALS:
    if not _k.startswith("R1_BUY_"):
        RULE_SIGNALS.setdefault(_r, []).append((_k, _t, _s))
SIG_TITLE = {k: t for k, t, _, _ in SIGNALS}


def side_signal(rule: dict) -> str | None:
    """規則目前的狀態對應到哪一個回測訊號；中性或沒有回測的狀態回傳 None。"""
    rid, act, pos = rule["id"], rule["action"], rule["values"].get("持倉狀態")
    if rid == "R1":
        return "R1_BUY" if pos in ("LONG", "HALF") else "R1_EXIT" if pos == "FLAT" and act not in ("NA", "MISSING") else None
    if rid == "R2":
        return {"FULL_BULLISH": "R2_FULL", "HOLD_AND_REBOUND": "R2_REBOUND", "HARD_STOP_LOSS": "R2_STOP"}.get(act)
    if rid == "L2":
        return "THREE_UP" if rule["signal"] == "bull" else "THREE_DOWN" if rule["signal"] == "bear" else None
    if rid == "L3":
        return "FOUR_UP" if act == "季線之上" else "FOUR_DOWN" if act == "季線之下" else None
    if rid == "L4":
        return {"20 週線之上": "WMA_UP", "跌破 20 週線": "WMA_DOWN", "年線失守且下彎": "YEAR_BREAK"}.get(act)
    if rid == "PAT":
        return {"假破底真穿頭": "FALSE_BREAKDOWN", "假突破真破底": "FALSE_BREAKOUT"}.get(act)
    if rid == "HV":
        return {"低檔天量低點未破": "HV_LOW", "高檔天量低點已跌破": "HV_HIGH_BREAK"}.get(act)
    return None


def _cut(d: str, years: int) -> str:
    y = int(d[:4]) - years
    return f"{y:04d}{d[4:]}"


def _r(xs, n=2):
    return [None if x is None else round(x, n) for x in xs]


def build_market_payload() -> dict:
    cfg = load_config()
    Tc = cfg["technical"]
    rp = Tc["rules"]
    years = Tc.get("chart_years", 3)
    status = store.load_status().get("market", {})
    bt = json.loads(BT_JSON.read_text(encoding="utf-8")) if BT_JSON.exists() else None
    markets = []
    for mk, m in Tc["markets"].items():
        syms = []
        for key, sc in m["symbols"].items():
            org, unofficial = SOURCE_LABEL.get(sc["source"], (sc["source"], False))
            st = status.get(key, {})
            item = {"key": key, "name": sc["name"], "source": org, "unofficial": unofficial,
                    "symbol": sc.get("symbol") or sc.get("stock_no") or "",
                    "source_url": st.get("source_url"), "volume_label": f"{sc.get('volume', '成交量')}（{sc.get('volume_unit', '')}）",
                    "status": {k: st.get(k) for k in ("last_success", "last_attempt", "failed", "last_error", "last_obs_date", "note")}}
            bars = read_bars(key)
            if len(bars) < 30:
                item["error"] = "資料缺漏" + (f"：{st.get('last_error')}" if st.get("last_error") else "")
                syms.append(item); continue
            no_vol = bool(sc.get("no_volume"))
            ev = T.evaluate(bars, rp, (Tc.get("overrides") or {}).get(key), no_vol, m.get("r1_entry", "same_day"))
            prev = bars[-2]["close"]
            item |= {"date": ev["date"], "close": ev["close"], "chg": ev["close"] - prev,
                     "chg_pct": (ev["close"] / prev - 1) * 100, "no_volume": no_vol,
                     "r1_entry": m.get("r1_entry", "same_day")}
            # 回測篩選與標示
            sbt = (bt or {}).get("symbols", {}).get(key)
            display = sbt.get("display") if (sbt and m.get("backtest_filter")) else None
            if m.get("backtest_filter") and not sbt:
                item["bt_missing"] = True     # 有篩選但還沒有回測結果：全部顯示並註明
            rules, hidden = [], []
            for r in ev["rules"]:
                r["action_zh"] = T.ACTION_ZH.get(r["action"], r["action"])
                keys = RULE_SIGNALS.get(r["id"], [])
                r["bt"] = [{"key": k, "title": t, "side": s, "passed": sbt["signals"][k]["passed"],
                            "score": f"{sbt['signals'][k]['n_pass']}/{sbt['signals'][k]['n_periods']}"}
                           for k, t, s in keys if sbt and k in sbt["signals"] and sbt["signals"][k]["n_periods"]]
                if display is not None:
                    valid = [k for k, _, _ in keys if k in display]
                    if not valid:
                        hidden.append(r["name"]); continue
                    sk = side_signal(r)
                    if sk and sk not in display:
                        r["hidden_state"] = SIG_TITLE.get(sk, sk)   # 目前狀態的訊號在此指數無效：不顯示判定
                rules.append(r)
            item["rules"], item["hidden_rules"] = rules, hidden
            # K 線（近 years 年）＋均線
            ind = T.indicators(bars, rp, no_vol)
            cut = _cut(bars[-1]["date"], years)
            s0 = next(j for j, b in enumerate(bars) if b["date"] >= cut)
            B = bars[s0:]
            item["bars"] = {"d": [b["date"] for b in B], "o": _r([b["open"] for b in B]), "h": _r([b["high"] for b in B]),
                            "l": _r([b["low"] for b in B]), "c": _r([b["close"] for b in B]),
                            "v": None if no_vol else _r([b["volume"] for b in B], 1)}
            item["ma"] = {str(n): _r(ind[f"ma{n}"][s0:]) for n in (5, 10, 20, 60, 120, 240)}
            gap = next((r for r in ev["rules"] if r["id"] == "R2"), None)
            item["gaps"] = (gap or {}).get("values", {}).get("60日內所有未回補缺口（日期／下緣）") or []
            syms.append(item)
        entry = {"key": mk, "name": m["name"], "filter": bool(m.get("backtest_filter")), "symbols": syms}
        if mk == "tw" and Tc.get("cross"):
            try:
                from .tw_cross import cross_payload
                entry["cross"] = cross_payload(cfg)
            except Exception as e:  # noqa: BLE001 — 跨市場指標失敗只影響該區塊
                entry["cross"] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
            entry["cross_status"] = {k: {x: status.get(k, {}).get(x) for x in ("last_success", "failed", "last_error", "last_obs_date", "note")}
                                     for k in ("USDTWD", "MARGIN", "BREADTH")}
        markets.append(entry)
    spx = read_bars("SPX")
    mon = monday_stat(spx) if spx else None
    if mon:
        mon = {k: v for k, v in mon.items() if k != "events"} | {"last": mon["events"][-5:]}
    return {"generated": stamp(cfg), "markets": markets, "monday": mon,
            "backtest_generated": (bt or {}).get("generated"), "chart_years": years}


def market_status_summary() -> list[dict]:
    """給總覽「資料狀態」區塊（放進 data.js，不必載入整個技術面資料）。"""
    cfg = load_config()
    st = store.load_status().get("market", {})
    out = []
    groups = list(cfg["technical"]["markets"].items()) + ([("aux", cfg["technical"]["aux"])] if cfg["technical"].get("aux") else [])
    extra = [("MARGIN", {"name": "融資維持率", "source": "twse_tpex"}), ("BREADTH", {"name": "上市漲跌家數", "source": "twse_index"})]         if cfg["technical"].get("chips") else []
    for mk, m in groups + [("chips", {"symbols": dict(extra)})]:
        for key, sc in m["symbols"].items():
            org, unofficial = SOURCE_LABEL.get(sc["source"], (sc["source"], False))
            s = st.get(key, {})
            out.append({"key": key, "name": sc["name"], "source": org, "unofficial": unofficial,
                        "failed": bool(s.get("failed")), "last_success": s.get("last_success"),
                        "last_obs_date": s.get("last_obs_date"), "missing": not s})
    return out


def write_market_js(path) -> dict:
    """寫出 site/market-data.js；失敗時寫入錯誤訊息，讓頁面顯示「資料缺漏」而不是整頁壞掉。"""
    try:
        P = build_market_payload()
        info = {"ok": True, "symbols": sum(len(m["symbols"]) for m in P["markets"])}
    except Exception as e:  # noqa: BLE001
        P = {"error": f"技術面資料產生失敗：{type(e).__name__}: {str(e)[:200]}"}
        info = {"ok": False, "error": P["error"]}
    path.write_text("window.MARKET = " + json.dumps(P, ensure_ascii=False, separators=(",", ":"), default=str) + ";\n",
                    encoding="utf-8")
    info["size_kb"] = path.stat().st_size // 1024
    return info
