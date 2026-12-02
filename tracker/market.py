"""大盤技術面：K 線資料（開高低收＋成交量）的抓取與儲存。

來源：證交所（加權指數、0050）、櫃買中心（櫃買指數）、Yahoo Finance（美股指數，非官方介面）。
和景氣判定的資料（data/series）分開存放在 data/market，抓取失敗不影響現有分頁。

台股一次查一個月：缺哪個月就補哪個月，另外每次都重抓最後一個月與當月，
所以每日增量與歷史回補用同一套邏輯（回補只是不限查詢次數）。
"""
from __future__ import annotations

import csv
import time
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

import requests

from . import store
from .settings import DATA_DIR, load_config, now_local, stamp

MARKET_DIR = DATA_DIR / "market"
UA = {"User-Agent": "Mozilla/5.0 (us-business-cycle-tracker)"}
FIELDS = ["date", "open", "high", "low", "close", "volume"]
Bar = dict  # {"date","open","high","low","close","volume"}

TWSE = "https://www.twse.com.tw/rwd/zh"
TPEX = "https://www.tpex.org.tw/www/zh-tw"
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/"


class MarketError(Exception):
    pass


# ── 共用工具 ─────────────────────────────────────────────
def _num(x) -> float | None:
    """'45,034.53' → 45034.53；'--'、空白 → None。"""
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def _date(s: str) -> str:
    """民國 '115/11/02' 或西元 '2026/11/02' → '2026-11-02'。"""
    y, m, d = s.strip().replace("-", "/").split("/")
    y = int(y)
    return f"{y + 1911 if y < 1000 else y:04d}-{int(m):02d}-{int(d):02d}"


def _json(url: str, params: dict | None = None, tries: int = 3) -> dict:
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=30)
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as e:   # ValueError：回傳的不是 JSON（例如被擋時的網頁）
            last = e
            time.sleep(3 * (i + 1))
    raise MarketError(f"{type(last).__name__}: {str(last)[:200]}")


def _months(start: str, end: date) -> list[str]:
    y, m = int(start[:4]), int(start[5:7])
    out = []
    while (y, m) <= (end.year, end.month):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


# ── 儲存 ────────────────────────────────────────────────
def read_bars(key: str) -> list[Bar]:
    path = MARKET_DIR / f"{key}.csv"
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        return [{"date": r["date"], **{k: _num(r[k]) for k in FIELDS[1:]}} for r in csv.DictReader(f)]


def write_bars(key: str, bars: list[Bar]) -> None:
    MARKET_DIR.mkdir(parents=True, exist_ok=True)
    with open(MARKET_DIR / f"{key}.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(FIELDS)
        for b in bars:
            w.writerow([b["date"]] + [_fmt(b[k]) for k in FIELDS[1:]])


def _fmt(v: float | None) -> str:
    """固定數字格式（整數不帶 .0、最多 4 位小數），避免每天重寫時因格式不同產生大量差異。"""
    if v is None:
        return ""
    v = round(float(v), 4)
    return str(int(v)) if v == int(v) else repr(v)


def _merge(old: list[Bar], new: list[Bar]) -> list[Bar]:
    """新資料覆蓋同一天的舊資料。"""
    d = {b["date"]: b for b in old}
    d.update({b["date"]: b for b in new})
    return [d[k] for k in sorted(d)]


def _valid(b: Bar) -> bool:
    o, h, l, c = b["open"], b["high"], b["low"], b["close"]
    return None not in (o, h, l, c) and c > 0 and l <= min(o, c) + 1e-6 and h >= max(o, c) - 1e-6


# ── 各來源：一個月份 ──────────────────────────────────────
def twse_index_month(ym: str) -> list[Bar]:
    """加權指數：OHLC（MI_5MINS_HIST）＋成交金額（FMTQIK，元 → 億元）。"""
    q = {"date": ym.replace("-", "") + "01", "response": "json"}
    ohlc = _json(f"{TWSE}/TAIEX/MI_5MINS_HIST", q)
    time.sleep(_interval())
    vol = _json(f"{TWSE}/afterTrading/FMTQIK", q)
    v = {_date(r[0]): _num(r[2]) for r in vol.get("data") or []}
    return [{"date": _date(r[0]), "open": _num(r[1]), "high": _num(r[2]), "low": _num(r[3]), "close": _num(r[4]),
             "volume": v[_date(r[0])] / 1e8 if v.get(_date(r[0])) else None}
            for r in ohlc.get("data") or []]


def tpex_index_month(ym: str) -> list[Bar]:
    """櫃買指數：OHLC（indexInfo/inx）＋成交金額（afterTrading/tradingIndex，仟元 → 億元）。"""
    q = {"date": ym.replace("-", "/") + "/01", "response": "json"}
    ohlc = _json(f"{TPEX}/indexInfo/inx", q)
    time.sleep(_interval())
    vol = _json(f"{TPEX}/afterTrading/tradingIndex", q)
    rows = (ohlc.get("tables") or [{}])[0].get("data") or []
    v = {_date(r[0]): _num(r[2]) for r in (vol.get("tables") or [{}])[0].get("data") or []}
    return [{"date": _date(r[0]), "open": _num(r[1]), "high": _num(r[2]), "low": _num(r[3]), "close": _num(r[4]),
             "volume": v[_date(r[0])] / 1e5 if v.get(_date(r[0])) else None}
            for r in rows]


def twse_stock_month(ym: str, stock_no: str) -> list[Bar]:
    """個股／ETF 日成交（STOCK_DAY）：成交股數 → 張。價格為未還原，分割在 _apply_splits 處理。"""
    j = _json(f"{TWSE}/afterTrading/STOCK_DAY", {"date": ym.replace("-", "") + "01", "stockNo": stock_no, "response": "json"})
    return [{"date": _date(r[0]), "open": _num(r[3]), "high": _num(r[4]), "low": _num(r[5]), "close": _num(r[6]),
             "volume": _num(r[1]) / 1000 if _num(r[1]) else None}
            for r in j.get("data") or []]


def yahoo_bars(symbol: str, since: str | None) -> list[Bar]:
    """Yahoo Finance 日 K（非官方介面）；since 為 None 時抓全部歷史。日期換算成交易所當地日期。"""
    p1 = 0 if since is None else int(datetime.fromisoformat(since).replace(tzinfo=timezone.utc).timestamp())
    j = _json(YAHOO + quote(symbol), {"period1": p1, "period2": int(time.time()) + 86400, "interval": "1d"})
    try:
        res = j["chart"]["result"][0]
        off = res["meta"].get("gmtoffset", 0)
        q = res["indicators"]["quote"][0]
        ts = res.get("timestamp") or []
    except (KeyError, IndexError, TypeError) as e:
        raise MarketError(f"Yahoo 回傳格式不符：{e}") from e
    out = []
    for i, t in enumerate(ts):
        # +12 小時：時間戳是當地開盤或午夜，但 gmtoffset 只反映「現在」的時差；
        # 匯率（倫敦）在英國夏令時間的午夜會被算成前一天 23:00，位移後取日期才正確
        d = datetime.fromtimestamp(t + off + 12 * 3600, timezone.utc).strftime("%Y-%m-%d")
        out.append({"date": d, "open": q["open"][i], "high": q["high"][i], "low": q["low"][i], "close": q["close"][i],
                    "volume": q["volume"][i] or None})
    return out


def _apply_splits(bars: list[Bar], splits: list) -> list[Bar]:
    for day, ratio in splits or []:
        for b in bars:
            if b["date"] < day:
                for k in ("open", "high", "low", "close"):
                    if b[k] is not None:
                        b[k] /= ratio
                if b["volume"] is not None:
                    b["volume"] *= ratio
    return bars


_CFG: dict = {}


def _interval() -> float:
    return _CFG.get("request_interval_sec", 3.5)


# ── 單一標的更新 ──────────────────────────────────────────
def update_symbol(key: str, sc: dict, backfill: bool, today: date) -> dict:
    """回傳 {count, last_date, added, requests, source_url, note}；失敗時丟出 MarketError。"""
    old = read_bars(key)
    src = sc["source"]
    if src == "yahoo":
        since = None if (backfill or not old) else \
            (date.fromisoformat(old[-1]["date"]) - timedelta(days=_CFG.get("yahoo_overlap_days", 10))).isoformat()
        new = [b for b in yahoo_bars(sc["symbol"], since) if _valid(b)]
        if not new:
            raise MarketError("Yahoo 沒有回傳資料")
        bars = _merge(old, new)
        url = f"https://finance.yahoo.com/quote/{quote(sc['symbol'])}/history"
        reqs, note = 1, ""
    else:
        # 台股：缺哪個月補哪個月，最後一個月與當月每次重抓
        have = {b["date"][:7] for b in old}
        months = _months(sc["start"], today)
        last = old[-1]["date"][:7] if old else None
        todo = [m for m in months if m not in have or m == last or m == months[-1]]
        cap = None if backfill else _CFG.get("daily_max_requests", 40)
        note = ""
        if cap and len(todo) > cap:
            note = f"缺 {len(todo)} 個月，本次只補最近 {cap} 個月；完整回補請在本機執行 python run.py market --backfill"
            todo = todo[-cap:]
        fetch = {"twse_index": twse_index_month, "tpex_index": tpex_index_month,
                 "twse_stock": lambda ym: twse_stock_month(ym, sc["stock_no"])}[src]
        # 舊資料已還原過分割，新抓的月份要先還原再合併
        new, errors = [], []
        for i, ym in enumerate(todo):
            if i:
                time.sleep(_interval())
            try:
                new += fetch(ym)
            except MarketError as e:
                errors.append(f"{ym}: {e}")
            if backfill and (i + 1) % 12 == 0:   # 回補時每 12 個月存一次，中斷可接續
                write_bars(key, _merge(old, [b for b in _apply_splits(new, sc.get("splits")) if _valid(b)]))
                old, new = read_bars(key), []
                print(f"  {key} 已存到 {ym}", flush=True)
        if errors and len(errors) == len(todo):
            raise MarketError("全部月份查詢失敗：" + errors[-1])
        if errors:
            note = (note + "；" if note else "") + f"{len(errors)} 個月份查詢失敗（下次重試）：{errors[0]}"
        new = [b for b in _apply_splits(new, sc.get("splits")) if _valid(b)]
        bars = _merge(old, new)
        url = {"twse_index": "https://www.twse.com.tw/zh/indices/taiex/mi-5min-hist.html",
               "tpex_index": "https://www.tpex.org.tw/zh-tw/indices/info/history.html",
               "twse_stock": f"https://www.twse.com.tw/zh/trading/historical/stock-day.html"}[src]
        reqs = len(todo) * (2 if src != "twse_stock" else 1)
    if not bars:
        raise MarketError("沒有任何資料")
    write_bars(key, bars)
    return {"count": len(bars), "first_date": bars[0]["date"], "last_date": bars[-1]["date"],
            "last_close": bars[-1]["close"], "added": len(bars) - len(old), "requests": reqs,
            "source_url": url, "note": note}


def run_market(only: list[str] | None = None, backfill: bool = False) -> dict:
    cfg = load_config()
    _CFG.clear()
    _CFG.update(cfg["technical"])
    now = stamp(cfg)
    today = now_local(cfg).date()
    prev = store.load_status().get("market", {})
    results = {}
    groups = list(cfg["technical"]["markets"].items())
    if cfg["technical"].get("aux"):
        groups.append(("aux", cfg["technical"]["aux"]))
    for mk, m in groups:
        for key, sc in m["symbols"].items():
            if only and key not in only:
                continue
            s = dict(prev.get(key, {}))
            s.update(name=sc["name"], market=m["name"], source=sc["source"], last_attempt=now,
                     unofficial=sc["source"] == "yahoo")
            try:
                r = update_symbol(key, sc, backfill, today)
                s.update(last_success=now, failed=False, last_error=None, last_obs_date=r["last_date"],
                         first_obs_date=r["first_date"], count=r["count"], source_url=r["source_url"], note=r["note"] or None)
                results[key] = r
            except Exception as e:  # noqa: BLE001 — 任一標的失敗不能中斷其他標的
                s.update(failed=True, last_error=str(e)[:300])
                results[key] = {"error": str(e)[:300]}
            # 每個標的存一次（重新讀檔再寫入，只動自己這一項；回補時可同時跑多個標的）
            status = store.load_status()
            status.setdefault("market", {})[key] = s
            store.save_status(status)
    # 融資維持率、上市漲跌家數（要在加權指數更新之後）
    if cfg["technical"].get("chips") and (not only or "CHIPS" in only):
        from .tw_chips import update_chips
        s_m = dict(prev.get("MARGIN", {})) | {"name": "融資維持率（自行估算）", "market": "跨市場與籌碼",
                                               "source": "twse_tpex", "last_attempt": now, "unofficial": False}
        s_b = dict(prev.get("BREADTH", {})) | {"name": "上市漲跌家數", "market": "跨市場與籌碼",
                                               "source": "twse", "last_attempt": now, "unofficial": False}
        try:
            r = update_chips(cfg, backfill)
            for s_, k in ((s_m, "margin"), (s_b, "breadth")):
                s_.update(last_success=now, failed=False, last_error=None, last_obs_date=r[k]["last_date"],
                          first_obs_date=r[k]["first_date"], count=r[k]["count"], note=r["note"] or None)
            results["CHIPS"] = {"count": r["margin"]["count"], "first_date": r["margin"]["first_date"],
                                "last_date": r["margin"]["last_date"], "last_close": 0, "added": 0,
                                "requests": r["requests"], "note": r["note"]}
        except Exception as e:  # noqa: BLE001
            from .tw_chips import read_breadth, read_margin
            for s_, rows in ((s_m, [x for x in read_margin() if x.get("ratio")]), (s_b, read_breadth())):
                s_.update(failed=True, last_error=str(e)[:300])
                if rows and not s_.get("last_obs_date"):   # 檔案裡已有的資料，畫面才能顯示「資料停在」哪天
                    d = sorted(x["date"] for x in rows)
                    s_.update(first_obs_date=d[0], last_obs_date=d[-1], count=len(d))
            results["CHIPS"] = {"error": str(e)[:300]}
        status = store.load_status()
        status.setdefault("market", {}).update(MARGIN=s_m, BREADTH=s_b)
        store.save_status(status)
    return results
