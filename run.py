"""命令列入口。

  python run.py verify   用 FRED API 查證所有代碼，輸出 docs/series_metadata.md
  python run.py fetch    抓取所有序列，更新 data/series/*.csv 與 data/status.json
  python run.py build    產生儀表板 site/index.html（可直接用瀏覽器開啟）
  python run.py notify   有轉折變化時寄提醒信（每日排程使用；加 --dry-run 只產生預覽、不寄出）
  python run.py preview-email  產生一封示範信的預覽檔（不寄出）
  python run.py test-email     寄一封測試提醒信（以目前所有訊號示範）
  python run.py market         抓大盤 K 線（台股證交所／櫃買、美股 Yahoo），更新 data/market/*.csv；
                               加 --backfill 不限查詢次數、回補全部歷史（本機執行一次）；可指定代號，例：python run.py market TAIEX
  python run.py technical      用 data/market 的 K 線跑技術面規則，列出各標的最新狀態（不寫檔）
  python run.py tech-backtest  技術面回測（通用規則套用到美股），輸出 docs/技術面回測.md、data/tech_backtest.json
  python run.py realtime       即時資料回測（ALFRED 當時數值），輸出 docs/即時回測.md；加 --if-due 只在每月 run_day 執行
"""
from __future__ import annotations

import sys

from tracker.fetch import run_fetch, run_verify
from tracker.settings import DOCS_DIR, load_config, stamp

FREQ_ZH = {"Daily": "日", "Weekly": "週", "Monthly": "月", "Quarterly": "季"}


def cmd_verify() -> None:
    rows = run_verify()
    lines = [
        "# FRED 代碼查證結果（自動產生）", "",
        f"> 產生時間：{stamp(load_config())}（台灣時間）  ",
        "> 資料來源：FRED API `fred/series`（https://fred.stlouisfed.org/docs/api/fred/series.html）", "",
        "| 代碼 | 中文名稱 | FRED 名稱 | 頻率 | 單位 | 季調 | 起始日 | 最新日期 | 最後更新 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        if not r["exists"]:
            lines.append(f"| `{r['id']}` | {r['name_zh']} | ❌ 不存在或查詢失敗：{r['error']} | | | | | | |")
            continue
        freq = r["frequency"] or ""
        freq_zh = next((v for k, v in FREQ_ZH.items() if freq.startswith(k)), freq)
        lines.append(
            f"| [`{r['id']}`](https://fred.stlouisfed.org/series/{r['id']}) | {r['name_zh']} | {r['title']} | "
            f"{freq_zh} | {r['units']} | {r['seasonal_adjustment']} | {r['observation_start']} | "
            f"{r['observation_end']} | {(r['last_updated'] or '')[:10]} |")
    DOCS_DIR.mkdir(exist_ok=True)
    (DOCS_DIR / "series_metadata.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    bad = [r["id"] for r in rows if not r["exists"]]
    print(f"查證 {len(rows)} 個 FRED 代碼，不存在：{bad or '無'}；結果寫入 docs/series_metadata.md")


def cmd_fetch() -> None:
    res = run_fetch(sys.argv[2:] or None)
    print(f"抓取 {res['total']} 個序列，失敗 {len(res['failed'])} 個")
    for k, v in res["failed"].items():
        print(f"  ✗ {k}: {v}")
    if res["run_failed"]:
        sys.exit(1)


def cmd_build() -> None:
    import os

    from tracker.build import run_build
    # 只有雲端每日執行才寫入訊號紀錄（data/signal_log.csv），本機測試不影響紀錄
    res = run_build(record=bool(os.environ.get("GITHUB_ACTIONS")))
    print(f"儀表板已產生：site/index.html（{res['charts']} 張圖，資料 {res['size_kb']} KB）")
    mi = res.get("market", {})
    print(f"技術面分頁：{'✓ ' + str(mi.get('symbols')) + ' 個標的' if mi.get('ok') else '✕ ' + str(mi.get('error'))}，資料 {mi.get('size_kb')} KB")
    print(f"目前景氣階段：{res['stage']}")
    for s in res["signals"]:
        print(f"  {s}")
    for c in res["changes"]:
        print(f"  訊號變化：{c['name']} {c['from'] or '無'} → {c['to'] or '解除'}")


def cmd_notify(dry_run: bool = False, test: bool = False) -> None:
    from tracker.notify import run_notify
    for line in run_notify(dry_run=dry_run, test=test):
        print(line)


def cmd_market() -> None:
    from tracker.market import run_market
    keys = [a for a in sys.argv[2:] if not a.startswith("--")]
    res = run_market(keys or None, backfill="--backfill" in sys.argv)
    for k, r in res.items():
        if "error" in r:
            print(f"  ✗ {k}: {r['error']}")
        else:
            print(f"  ✓ {k}: {r['count']} 筆（{r['first_date']} → {r['last_date']}，收盤 {r['last_close']:,.2f}），"
                  f"新增 {r['added']} 筆，查詢 {r['requests']} 次" + (f"；{r['note']}" if r["note"] else ""))
    failed = [k for k, r in res.items() if "error" in r]
    print(f"大盤 K 線：{len(res)} 個標的，失敗 {len(failed)} 個")
    if res and len(failed) == len(res):
        sys.exit(1)


def cmd_technical() -> None:
    from tracker.technical import ACTION_ZH, run_technical
    for key, r in run_technical([a for a in sys.argv[2:] if not a.startswith("--")] or None).items():
        if "error" in r:
            print(f"✗ {key} {r['name']}：{r['error']}")
            continue
        print(f"■ {r['market']}｜{r['name']}（{key}）{r['date']} 收盤 {r['close']:,.2f}")
        for x in r["rules"]:
            act = ACTION_ZH.get(x["action"], x["action"])
            vals = "，".join(f"{k} {v}" for k, v in x["values"].items() if v is not None)
            print(f"  [{x['signal']}] {x['name']}：{act}" + (f"（自 {x['since']}）" if x["since"] else ""))
            print(f"      數值：{vals}")
            if x["text"]:
                print(f"      規格：{x['text']}")


def cmd_tech_backtest() -> None:
    from tracker.tech_backtest import run_tech_backtest
    R = run_tech_backtest()
    for k, S in R["symbols"].items():
        ok = [v["title"] for v in S["signals"].values() if v["passed"]]
        print(f"{S['name']}：有效 {len(ok)}/{len(S['signals'])} 項")
    print("結果寫入 docs/技術面回測.md、data/tech_backtest.json")


def cmd_realtime() -> None:
    from tracker.realtime import run_realtime
    from tracker.settings import now_local
    cfg = load_config()
    if "--if-due" in sys.argv and now_local(cfg).day != cfg["realtime_backtest"]["run_day"]:
        print("即時資料回測：今天不是排定日，略過")
        return
    R = run_realtime()
    for v in R["variants"].values():
        lags = "、".join(f"{r['peak'][:4]} {r['enter_lag']:+d}" if r["enter_lag"] is not None else f"{r['peak'][:4]} 沒抓到" for r in v["rows"])
        print(f"{v['name']}：進入衰退 {lags}；誤判 {len(v['false'])} 次；與修正後資料不同 {v['diff_months']}/{v['months']} 個月")
    print("結果寫入 data/realtime_backtest.json、docs/即時回測.md")


if __name__ == "__main__":
    commands = {"tech-backtest": cmd_tech_backtest, "technical": cmd_technical, "market": cmd_market, "realtime": cmd_realtime,"verify": cmd_verify, "fetch": cmd_fetch, "build": cmd_build, "notify": lambda: cmd_notify(dry_run="--dry-run" in sys.argv),
                "preview-email": lambda: cmd_notify(dry_run=True, test=True),
                "test-email": lambda: cmd_notify(test=True)}
    if len(sys.argv) < 2 or sys.argv[1] not in commands:
        print(__doc__)
        sys.exit(2)
    commands[sys.argv[1]]()
