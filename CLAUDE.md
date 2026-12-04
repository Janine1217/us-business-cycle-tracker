# 美國景氣儀表板：開發說明（給 Claude 與協作者）

- 網址：https://janine1217.github.io/us-business-cycle-tracker/
- 介面與文件一律繁體中文（台灣用語）；日期 YYYY-MM-DD；所有數字附資料來源
- 僅供參考，非投資建議

## 0. 分析範圍

- **景氣分析只做美國**：台灣景氣基本上跟著美國連動，不另做台灣景氣指標；現有景氣邏輯維持不變
- **大盤 K 線技術面分台股、美股兩區**，各自分析、各自顯示
  - 台股大盤：加權指數、櫃買指數、元大台灣 50（0050）
  - 美股大盤：S&P 500、NASDAQ、費城半導體指數（SOX）、道瓊工業指數

## 1. 架構與資料流

```
GitHub Actions（每天 UTC 00:00＝台灣 08:00、push 到 main、手動）
  python run.py fetch      → data/series/*.csv、data/status.json
  python run.py market     → data/market/*.csv（大盤 K 線；失敗不影響後續步驟）、data/status.json 的 market
  python run.py realtime --if-due（每月 1 日，ALFRED）→ data/realtime_backtest.json、docs/即時回測.md
  python run.py build      → site/（複製 web/* ＋產生 site/data.js）、docs/回測報告.md、docs/股市風險回測.md
  python run.py notify     → 有轉折變化才寄信（SMTP，Secrets）
平日 UTC 08:00＝台灣 16:00（env TW_ONLY）：只跑 market TAIEX TPEX 0050 USDTWD CHIPS → build → 部署；
  不跑 fetch、realtime、notify（不寄景氣提醒信）；當天融資與漲跌家數晚間才公布，先顯示前一天並加註記
  git commit data docs（"資料更新 YYYY-MM-DD"）→ 部署 site/ 到 GitHub Pages
  任一步驟失敗且連續達門檻 → python -m tracker.mailer crash
```

| 位置 | 內容 |
|---|---|
| `run.py` | 命令列入口（verify／fetch／build／notify／preview-email／test-email／realtime） |
| `config.yaml` | 所有序列、指標、參數、門檻、階段規則；改參數不改程式 |
| `tracker/sources.py` | 資料源：FRED API、席勒 Excel、Yahoo Finance chart API |
| `tracker/fetch.py` | 逐序列抓取；單一失敗保留舊資料、記錄錯誤，不中斷其他序列 |
| `tracker/store.py` | 每序列一個 CSV（date,value）＋ status.json（最近 60 次執行紀錄） |
| `tracker/transform.py`、`trend.py` | 資料轉換（年增率、移動平均…）、通用趨勢判斷 T1–T7 |
| `tracker/criteria.py` | 各階段判斷依據（復甦 R、成長 G、榮景 E、觸頂 P、衰退 A…）與特殊型態 |
| `tracker/stage.py` | 階段狀態機（ratio_level、memory_months、min_stage_months）、轉折訊號、訊號紀錄 |
| `tracker/backtest.py`、`realtime.py` | 1985 年起回測（對照 NBER USREC）、ALFRED 即時資料回測 |
| `tracker/market_risk.py` | 股市多轉空風險分數（和景氣階段分開，不影響階段判定） |
| `tracker/charts.py` | 每個指標的趨勢圖檢視（`V` 月／季、`DV` 日／週近 N 年） |
| `tracker/build.py` | 組合 payload → `site/data.js`（`window.DASHBOARD = {...}`），index.html 加 `?v=` 版本號 |
| `tracker/market.py` | 大盤 K 線抓取與儲存（證交所、櫃買中心、Yahoo）；台股缺月補月、每日重抓最後一個月與當月；0050 依 config 的 splits 還原分割 |
| `tracker/technical.py` | 技術面指標（均線、20 週線、量能、缺口、天量）與規則引擎；每條規則回傳狀態＋數值＋規格原文（可追溯）；`python run.py technical` 列出最新狀態 |
| `tracker/tech_backtest.py` | 技術面回測（三段期間、20 日報酬 vs 基準、規則 1 策略回撤、規格 2.1 重算）；`python run.py tech-backtest` → `docs/技術面回測.md`、`data/tech_backtest.json`（手動執行） |
| `tracker/market_page.py` | 技術面分頁資料（K 線近 3 年、均線、規則狀態、美股回測篩選、資料狀態摘要）→ build 寫出 `site/market-data.js`（`window.MARKET`），失敗時寫入錯誤訊息 |
| `tracker/tw_chips.py` | 台股籌碼：融資維持率自行估算（證交所 MI_MARGN＋MI_INDEX、櫃買 margin/balance＋otc）、上市漲跌家數 → `data/market/MARGIN.csv`、`BREADTH.csv`；每日最多補 5 天，歷史回補 `python run.py market CHIPS --backfill`（約 1 小時） |
| `tracker/tw_cross.py` | 台股跨市場與籌碼規則（費半、NASDAQ 10MA、VIX 高檔反轉、新台幣匯率、重大輕小、融資維持率），格式同 technical 規則；附匯率、維持率圖 |
| `web/market.js` | 技術面分頁前端：打開分頁時才載入 market-data.js；台股／美股切換、總表、K 線（Plotly 蠟燭圖＋均線＋成交量＋缺口線）、規則明細；也在總覽「資料狀態」加 K 線來源 |
| `data/market/*.csv` | 大盤日 K：date,open,high,low,close,volume（台股指數量＝成交金額億元、0050＝張、美股＝股）；USDTWD 為匯率（無量）；MARGIN、BREADTH 為籌碼（欄位見 tw_chips.py） |
| `tracker/todo.py` | 解析 `docs/待調整事項.md` 給「待調整」分頁 |
| `tracker/notify.py`、`mailer.py` | 提醒信內容、SMTP 寄送、系統異常通知 |
| `web/index.html`、`app.js`、`style.css` | 靜態前端；Plotly（jsDelivr `plotly.js-dist-min@2.35.2`）畫圖 |
| `docs/` | 查證報告、回測報告（自動產生）、待調整事項（手動） |

前端：`app.js` 一個 IIFE，讀 `window.DASHBOARD`；分頁是 `nav.tabs` 的 `button[data-tab]` 對應 `section.panel#id`，`showTab()` 切換並記在 localStorage。目前分頁：總覽、指標總表、趨勢圖、技術面、回測、待調整。K 線與訊號顏色採台股慣例（紅漲綠跌），訊號一律附文字與符號。

## 2. 資料來源與更新頻率

| 來源 | 內容 | 頻率 | 金鑰 | 備註 |
|---|---|---|---|---|
| FRED API（聖路易聯準銀行） | 56 個序列（含 NBER 衰退 USREC） | 日 15、週 6、月 22、季 16（含席勒、Yahoo） | `FRED_API_KEY` | 限流每分鐘 120 次，程式每次間隔 0.6 秒 |
| ALFRED（FRED 歷史版本） | 29 個會修正的序列＋NFCI、NFCIRISK 月底快照 | 每月 1 日 | 同上 | 約 10 分鐘，快取在 `cache/alfred`（不進 git） |
| Robert Shiller（shillerdata.com） | S&P 500 月資料、CAPE | 月 | 無 | 備援 Yale 舊檔（2023-09 後未更新） |
| Yahoo Finance chart API | 費半指數 ^SOX | 日 | 無 | **非官方介面**，可能隨時失效 |

FRED 日資料通常落後 1–2 個交易日；週資料本身每週公布一次。

### 技術面分頁資料源（2026-11-29 本機測試；2026-11-30 已確認，未上線）

| 來源 | 內容 | 歷史起點 | 測試結果 |
|---|---|---|---|
| 臺灣證券交易所 `twse.com.tw/rwd/zh/...`（官方網站 JSON） | 加權指數 OHLC（`TAIEX/MI_5MINS_HIST`）、市場成交量值（`afterTrading/FMTQIK`）、信用交易統計（`marginTrading/MI_MARGN`）、0050 日成交（`afterTrading/STOCK_DAY`） | OHLC 1999-01、成交量值 1990-01 | 可抓；一次一個月，需間隔數秒避免被封鎖 |
| 證交所 OpenAPI `openapi.twse.com.tw` | 同上（僅近期） | 只有當月 | 可抓，適合每日增量 |
| 櫃買中心 `tpex.org.tw/www/zh-tw/indexInfo/inx` | 櫃買指數 OHLC；`afterTrading/tradingIndex` 有成交量值 | 2000 年 | 可抓 |
| Yahoo Finance chart API（**非官方**） | ^GSPC、^IXIC、^SOX、^TWII、0050.TW 日 K＋成交量 | S&P 1970、NASDAQ OHLC 1984-10、SOX 1994-05（量 2005 起）、加權 1997-07 | 可抓；^TWOII（櫃買）抓不到 |
| FRED DEXTAUS | 新台幣兌美元（日） | 1983 | 每週更新一次，落後約一週（未實測） |
| Yahoo TWD=X（**非官方**） | 新台幣兌美元（日） | 2004-03 | 可抓；已確認為主要來源，FRED DEXTAUS 備援 |
| 證交所每日收盤行情 `afterTrading/MI_INDEX` | 上市漲跌家數 | — | 可抓；一次一天 |
| 臺灣銀行牌告匯率 CSV | 新台幣匯率 | — | 有機器人驗證頁，**無法自動抓** |
| Stooq | 美股指數 | — | 有 JavaScript 驗證，**無法自動抓** |

- 美股 K 線需要 OHLC＋成交量：FRED 的 SP500 只有收盤價且只有 10 年，所以要靠 Yahoo（非官方）
- 證交所、櫃買中心是否擋 GitHub Actions 的美國主機 IP：**未驗證**
- 融資維持率：證交所沒有公布整體維持率；已確認自行估算（個股融資餘額 × 收盤價 ÷ 融資金額），定義見 `docs/技術面規格決策.md`

## 3. 程式慣例

- Python 3.12，只用純 Python 套件（requirements.txt；Windows 應用程式控制原則下也要能跑）
- 模組 docstring、註解、使用者看得到的字串都用繁體中文；函式／變數英文 snake_case；私有函式 `_` 開頭
- 數列格式一律 `list[tuple[str, float]]`（日期字串 YYYY-MM-DD, 數值）
- 判斷只能用「當期以前」的資料（回測不可偷看未來）
- 可調參數放 `config.yaml`，附中文註解說明單位與用途
- 資料缺漏：不計入分母、顯示「—」或最後成功更新時間；單一來源失敗不可讓整頁或整個排程壞掉
- 前端：顏色只用 `style.css` 的 `:root` 變數（含深色模式兩段）；手機寬度可用；localStorage 一律 try/catch
- 新資料源要加進總覽「資料狀態」區塊與頁尾來源；非官方介面要註明
- 投資相關解讀沿用「僅供參考，非投資建議。」（`.disclaimer-inline` 或 `small muted`）
- 本機測試後還原自動產生的檔案：`git checkout -- docs/回測報告.md docs/股市風險回測.md data/status.json`
- 只有雲端執行（`GITHUB_ACTIONS`）才寫 `data/signal_state.json`、`signal_log.csv`

## 4. 技術限制與原則

1. 不能破壞現有五個分頁的計算、回測與每日更新流程
2. API 金鑰不能出現在前端或 repo：需要金鑰的資料由 GitHub Actions 抓取、存成 JSON 給前端讀，金鑰放 GitHub Secrets；`.env` 不上傳、不印出內容
3. 資料缺漏要優雅處理：該區塊顯示「資料缺漏」或最後更新時間，不能讓整頁壞掉
4. 資料來源要標示：新來源加入「資料狀態」區塊，非官方介面註明
5. 消息面版權：只存標題、來源、日期、連結＋自行撰寫的摘要，不存、不顯示新聞全文
6. 台股資料源：證交所、櫃買中心、新台幣匯率等，須先評估可行性、更新時間（台股 13:30 收盤，約 14:00–15:00 公布；美股收盤為台灣清晨）與穩定性，跟使用者確認後才實作
7. 判斷要能追溯：技術面顯示的多空狀態，要同時列出觸發的規則與用到的數值
8. 技術面與消息面解讀屬分析參考，沿用「非投資建議」標示
9. 通用規則（源自台股分析）套用到美股大盤前，必須先用歷史資料回測、把結果回報使用者，確認有效才上線
10. 規格中標示「待確認」的地方（未定義變數、沒有回傳值的情況等），實作前先討論，不自行決定
11. repo 是公開的：不得寫入個人 Email、持股或任何隱私資料

## 5. 長期路線圖

| 分頁 | 狀態 | 規格 |
|---|---|---|
| 大盤 K 線技術面分析（台股、美股分開） | 第一版完成（2026-12-02，6 個步驟都已上線；定義見 `docs/技術面規格決策.md`） | `docs/specs/market-technical.md`：通用規則、台股大盤、美股大盤三區；原文完整保留，【整理註記】為整理時加入 |
| 消息面統整 | 進行中（規劃階段，規格尚未提供） | `docs/specs/news-summary.md`（尚未建立） |
| 產業分析：完整產業結構（例如 AI 供應鏈的環節、台美代表公司、客戶／供應商關係），每家公司連到另一個獨立網站「個股研究」的個股技術面與財報頁 | 之後再做：不實作、不建立佔位分頁（個股研究網站尚未上線） | 使用者之後另外提供 |

技術面實作步驟（每步完成更新本檔並 commit）：
1. ✅ 資料層（2026-11-30）：美股 Yahoo、台股證交所／櫃買回補與每日增量，狀態記在 status.json 的 market（畫面在第 4 步接上「資料狀態」）
2. ✅ 計算層（2026-12-01）：均線、缺口、量能、可追溯的規則引擎（參數在 config `technical.rules`）
3. ✅ 美股回測（2026-12-01；`docs/技術面回測.md`；上線規則見決策第 23–26 項，美股各指數顯示清單在 `data/tech_backtest.json` 的 display）
4. ✅ 前端技術面分頁（2026-12-01；台股、美股兩區，美股依回測篩選）
5. ✅ 跨市場與籌碼指標（2026-12-02；台股區「跨市場與籌碼指標」卡片；融資回補 2023-12 起、漲跌家數 2025-12 起；定義見決策第 27–31 項）
6. ✅ GitHub Actions 新增台灣 15:30 排程（2026-12-02；平日，只更新台股、匯率與籌碼）；2026-12-04 延到 16:00

規格檔是使用者的初步想法：資料源不可行、邏輯矛盾或有更好做法時，提出來討論，不可自行改掉或略過。

## 6. 「待調整」分頁：已擱置，暫不處理

`docs/待調整事項.md` 的內容與其中問題**全部凍結**：不修改該檔、不嘗試修正。新功能若碰到相關邏輯，回報時提醒使用者，不順手修改。

擱置清單（截至 2026-11-29，15 項待處理；A1–A5、A7 已解決）：
- A6 只有 4 次衰退可驗證，參數容易貼合歷史
- A8 A4 失業金條件在即時資料下不穩（2023 年誤判 2 次）
- A9 即時資料下 2008、2020 年進入衰退偏晚
- B1 耐久財訂單「二度衝高」參數沒調
- B2 初領失業救濟金 U 型底部（2006 雙底、2022 誤判）
- B3 P9 幾乎不成立
- C1 ISM 製造業 PMI 不在 FRED（用費城聯準銀行調查代理）
- C2 經濟諮商局消費者信心指數需付費
- C3 財經 M 平方（MacroMicro）可行性未確認
- D1 巴菲特指標 133%、70–80% 門檻不一定適用
- E1 股市風險分數提前量不足
- E2 1987 年股災沒抓到
- E3 空頭低點之後仍亮警示
- E4 等級與命中率不完全單調
- E5 權重都是 1，沒有最佳化

## 7. 版本紀錄

- 2026-11-29：建立本檔（架構、資料源、慣例、路線圖、擱置清單）
- 2026-12-04：台股排程從 15:30 延到 16:00（GitHub 提早到 14:47 執行，加權、櫃買當天成交金額尚未公布）
- 2026-12-02：技術面第 6 步台灣 15:30 排程（daily.yml 第二個 cron、TW_ONLY）；籌碼當天未公布不算失敗、市場廣度用最近有資料的一天
- 2026-12-02：技術面第 5 步跨市場與籌碼指標（tracker/tw_chips.py、tw_cross.py；Yahoo 日期改為先位移 12 小時再取日，修正匯率在英國夏令時間差一天）
- 2026-12-01：技術面第 4 步前端分頁完成（tracker/market_page.py、web/market.js、site/market-data.js）
- 2026-12-01：技術面第 3 步美股回測完成（tracker/tech_backtest.py、docs/技術面回測.md；決策第 23–26 項）
- 2026-12-01：技術面第 2 步計算層完成（tracker/technical.py、config technical.rules／overrides、run.py technical）
- 2026-11-30：技術面第 1 步資料層完成（tracker/market.py、data/market、每日排程加 market 步驟）
- 2026-11-30：技術面待確認事項定案（`docs/技術面規格決策.md`）、美股加道瓊、實作步驟
- 2026-11-29：加入分析範圍（景氣只做美國、大盤分台美）、台股候選資料源測試結果、追溯與回測原則、產業分析連結個股研究網站
