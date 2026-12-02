"""台股籌碼與市場廣度：融資維持率（自行估算）、上市漲跌家數。

融資維持率＝Σ（個股融資餘額張數 × 收盤價 × 1000）÷ 融資金額（docs/技術面規格決策.md）。
- 上市：證交所 MI_MARGN（個股融資餘額、融資金額）＋ MI_INDEX（個股收盤價、漲跌家數）
- 上櫃：櫃買中心 margin/balance（個股融資餘額、融資金）＋ afterTrading/otc（個股收盤價）
- 當天沒有成交、沒有收盤價的個股不計入市值（通常只有幾檔），因此估計值會略偏低
一天要查 4 次（證交所 2、櫃買 2），每天只抓最近缺的交易日；歷史回補在本機執行（--backfill）。
交易日以 data/market/TAIEX.csv 為準，所以要在加權指數更新後執行。
"""
from __future__ import annotations

import csv
import time
from datetime import date

from .settings import now_local
from .market import MARKET_DIR, TPEX, TWSE, MarketError, _fmt, _json, _num, read_bars

MARGIN_FIELDS = ["date", "twse_value", "twse_amount", "tpex_value", "tpex_amount", "twse_ratio", "tpex_ratio", "ratio"]
BREADTH_FIELDS = ["date", "up", "down", "flat", "limit_up", "limit_down"]


def _read(name: str) -> dict[str, dict]:
    path = MARKET_DIR / f"{name}.csv"
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        return {r["date"]: r for r in csv.DictReader(f)}


def _write(name: str, rows: dict[str, dict], fields: list[str]) -> None:
    MARKET_DIR.mkdir(parents=True, exist_ok=True)
    with open(MARKET_DIR / f"{name}.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(fields)
        for d in sorted(rows):
            w.writerow([d if k == "date" else _fmt(_num(rows[d].get(k))) for k in fields])


def read_margin() -> list[dict]:
    return [{k: (v if k == "date" else _num(v)) for k, v in r.items()} for r in _read("MARGIN").values()]


def read_breadth() -> list[dict]:
    return [{k: (v if k == "date" else _num(v)) for k, v in r.items()} for r in _read("BREADTH").values()]


def _count(s: str) -> tuple[float | None, float | None]:
    """'676(50)' → (676, 50)。"""
    s = str(s).replace(",", "")
    if "(" in s:
        a, b = s.split("(", 1)
        return _num(a), _num(b.rstrip(")"))
    return _num(s), None


def twse_day(d: str) -> dict:
    """上市：融資市值、融資金額（億元）與漲跌家數（股票）。"""
    ymd = d.replace("-", "")
    m = _json(f"{TWSE}/marginTrading/MI_MARGN", {"date": ymd, "selectType": "ALL", "response": "json"})
    if m.get("stat") != "OK":
        raise MarketError(f"證交所融資 {d}：{m.get('stat')}")
    time.sleep(1.8)
    q = _json(f"{TWSE}/afterTrading/MI_INDEX", {"date": ymd, "type": "ALLBUT0999", "response": "json"})
    if q.get("stat") != "OK":
        raise MarketError(f"證交所收盤行情 {d}：{q.get('stat')}")
    tables = m.get("tables") or []
    amt_row = next(r for r in tables[0]["data"] if "融資金額" in r[0])
    amount = _num(amt_row[5]) * 1000                         # 仟元 → 元
    per = {r[0].strip(): _num(r[6]) for r in tables[1]["data"]}
    qt = next(t for t in q["tables"] if "每日收盤行情" in (t.get("title") or ""))
    ci = qt["fields"].index("收盤價")
    close = {r[0].strip(): _num(r[ci]) for r in qt["data"]}
    value = sum(per[k] * 1000 * close[k] for k in per if per[k] and close.get(k))
    br = next(t for t in q["tables"] if t.get("title") == "漲跌證券數合計")
    col = br["fields"].index("股票")
    rows = {r[0][:2]: r[col] for r in br["data"]}
    up, lu = _count(rows.get("上漲", ""))
    dn, ld = _count(rows.get("下跌", ""))
    flat, _ = _count(rows.get("持平", ""))
    return {"value": value / 1e8, "amount": amount / 1e8,
            "breadth": {"up": up, "down": dn, "flat": flat, "limit_up": lu, "limit_down": ld}}


def tpex_day(d: str) -> dict:
    """上櫃：融資市值、融資金額（億元）。"""
    ymd = d.replace("-", "/")
    b = _json(f"{TPEX}/margin/balance", {"date": ymd, "response": "json"})
    time.sleep(1.8)
    q = _json(f"{TPEX}/afterTrading/otc", {"date": ymd, "type": "EW", "response": "json"})
    t = (b.get("tables") or [{}])[0]
    if not t.get("data"):
        raise MarketError(f"櫃買融資 {d}：沒有資料")
    amt = next((s for s in t.get("summary") or [] if "融資金" in str(s[1])), None)
    if not amt:
        raise MarketError(f"櫃買融資 {d}：找不到融資金額")
    amount = _num(amt[6]) * 1000
    per = {r[0].strip(): _num(r[6]) for r in t["data"]}
    qd = (q.get("tables") or [{}])[0].get("data") or []
    close = {r[0].strip(): _num(r[2]) for r in qd}
    if not close:
        raise MarketError(f"櫃買收盤行情 {d}：沒有資料")
    value = sum(per[k] * 1000 * close[k] for k in per if per[k] and close.get(k))
    return {"value": value / 1e8, "amount": amount / 1e8}


def update_chips(cfg: dict, backfill: bool = False) -> dict:
    """補齊融資維持率與漲跌家數。回傳 {margin:{...}, breadth:{...}}（各自的筆數、最新日、錯誤）。"""
    ch = cfg["technical"]["chips"]
    days = [b["date"] for b in read_bars("TAIEX")]
    if not days:
        raise MarketError("加權指數沒有資料，無法決定交易日")
    last = date.fromisoformat(days[-1])
    m_from = f"{last.year - ch['margin_years']:04d}{days[-1][4:]}"
    b_from = f"{last.year - ch['breadth_years']:04d}{days[-1][4:]}"
    M, B = _read("MARGIN"), _read("BREADTH")
    need = [d for d in days if d >= m_from and (d not in M or not M[d].get("ratio") or (d >= b_from and d not in B))]
    note = ""
    if not backfill and len(need) > ch["daily_max_days"]:
        note = f"缺 {len(need)} 個交易日，本次只補最近 {ch['daily_max_days']} 天；完整回補請在本機執行 python run.py market --backfill"
        need = need[-ch["daily_max_days"]:]
    errors, pending = [], []
    today = now_local(cfg).date().isoformat()   # 融資資料晚上才公布：當天查不到不算失敗，下次執行補抓
    for i, d in enumerate(need):
        errs = pending if d == today else errors
        if i:
            time.sleep(1.8)
        row = dict(M.get(d, {"date": d}))
        try:
            tw = twse_day(d)
            row |= {"twse_value": round(tw["value"], 2), "twse_amount": round(tw["amount"], 2),
                    "twse_ratio": round(tw["value"] / tw["amount"] * 100, 2)}
            if d >= b_from:
                B[d] = {"date": d, **tw["breadth"]}
        except Exception as e:  # noqa: BLE001
            errs.append(f"{d} 上市：{str(e)[:120]}")
        time.sleep(1.8)
        try:
            tp = tpex_day(d)
            row |= {"tpex_value": round(tp["value"], 2), "tpex_amount": round(tp["amount"], 2),
                    "tpex_ratio": round(tp["value"] / tp["amount"] * 100, 2)}
        except Exception as e:  # noqa: BLE001
            errs.append(f"{d} 上櫃：{str(e)[:120]}")
        tv, ta, pv, pa = (_num(row.get(k)) for k in ("twse_value", "twse_amount", "tpex_value", "tpex_amount"))
        if tv and ta and pv and pa:
            row["ratio"] = round((tv + pv) / (ta + pa) * 100, 2)
        if row.get("twse_value") or row.get("tpex_value"):
            M[d] = row
        if backfill and (i + 1) % 20 == 0:
            _write("MARGIN", M, MARGIN_FIELDS); _write("BREADTH", B, BREADTH_FIELDS)
            print(f"  籌碼資料已存到 {d}（{i + 1}/{len(need)}）", flush=True)
    _write("MARGIN", M, MARGIN_FIELDS)
    _write("BREADTH", B, BREADTH_FIELDS)
    past = [d for d in need if d != today]
    if past and len(errors) >= 2 * len(past):
        raise MarketError("全部查詢失敗：" + errors[-1])
    mk = [d for d in sorted(M) if M[d].get("ratio")]
    return {"margin": {"count": len(mk), "first_date": mk[0] if mk else None, "last_date": mk[-1] if mk else None},
            "breadth": {"count": len(B), "first_date": min(B) if B else None, "last_date": max(B) if B else None},
            "requests": len(need) * 4, "note": "；".join(x for x in [note, f"{len(errors)} 筆失敗（下次重試）：{errors[0]}" if errors else "",
                                          f"{today} 資料尚未公布（通常晚間公布），下次執行補抓" if pending else ""] if x)}
