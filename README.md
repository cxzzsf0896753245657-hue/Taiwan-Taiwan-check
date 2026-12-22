# 避雷查 Taiwan-Taiwan-check

輸入產品、企業、品牌、人名，就能查到曾發生的食安問題、犯罪與貪污判決、性騷擾、性別歧視、涉中爭議（政府調查、處分、國安判決）、資安或詐騙列管，以及每件事的政府或新聞來源。

- **網站**：https://cxzzsf0896753245657-hue.github.io/Taiwan-Taiwan-check/
- **Android APP**：[下載最新版 bilei.apk](https://github.com/cxzzsf0896753245657-hue/Taiwan-Taiwan-check/releases/latest/download/bilei.apk)
- **iPhone**：用 Safari 開啟網站 →「分享」→「加入主畫面」

## APP 為什麼不用重新安裝

APP 是一個很薄的外殼，打開後直接載入上面的網站。資料或網頁功能更新時，只要更新網站，APP 下次開啟就是新版，不需要重新下載 APK。只有外殼本身（圖示、名稱、權限）改變時才會產生新的 APK。

## 目錄

| 路徑 | 內容 |
| --- | --- |
| `site/` | 網站（PWA），由 GitHub Pages 部署 |
| `site/data/entries.json` | 全部紀錄，每筆含分類、議題、政黨（犯案當時）、司法狀態與來源 |
| `site/data/history.json` | 修訂紀錄：每次更正前的原文都保留在這裡 |
| `app/` | Android APP 外殼（Capacitor），由 GitHub Actions 打包並發佈到 Releases |
| `tools/` | 資料維護腳本 |

## 資料原則

- 來源優先順序：政府機關公告、法院判決 → 多家主流媒體一致報導的事實。每個事件都列出來源。
- 狀態分開標示：判決確定、有罪未確定、起訴／審理中、行政處分、民事判賠、官方調查、調查中、媒體報導、受影響（非責任方）、無罪／不起訴。
- 政治人物標示「犯案或事件當時所屬政黨」，各黨使用同一套收錄標準。
- 更正不刪除原文：原本的文字與來源保留並標示「原始紀錄」，修改前內容存在 `history.json`，git 版本歷史也完整保留。

## 新增或更正

在網站「新增」貼上網址、文字或截圖上傳（需先在「說明 → 上傳設定」填權杖）。更正會以「待查證」附加一筆補充事件。

## APK 簽章

APK 固定用 `app/bilei.jks` 簽章（別名 `bilei`，金鑰本身以密碼保護），密碼放在 repo 的 secret `ANDROID_KEYSTORE_PASSWORD`。簽章固定，新版 APK 才能直接覆蓋安裝舊版。沒有這個 secret 時打包會停止，不會產出無法覆蓋安裝的版本。詳見 `app/SIGNING.md`。

本站為資訊整理，非法律意見。

## 外部彙整資料（site/data/ext.json）

`ext.json` 是從 council2026.taiwangogo.tw（時代力量管理、台灣前進製作）、local2026.taiwangogo.tw（村里長、鄉鎮市民代表、鄉鎮市長）與 guilty.policy2026.workers.dev（匿名個人專案）匯入的 2026 年參選人司法紀錄（目前 408 位；同一人已合併，和人工紀錄重複的已併入 entries.json）。2026-11-27 起，來源不足或屬行政罰的紀錄也收錄，但標示「待查證」。匯入規則：

- 只收附司法院裁判書連結，或至少兩家媒體報導的紀錄；只有臉書來源的不收。
- 不收：家屬紀錄；「中配」身分不是犯罪，也不匯入。
- 兩站重複的案件以判決字號去重。
- 政黨欄是 2026 年參選登記政黨，**犯案當時政黨未逐案核實**，頁面標為「所屬（未核實當時）」。
- 每筆事件文字結尾註明彙整自哪個網站。

這個檔案與 `entries.json` 分開存放；同步資料庫到 `entries.json` 時不要覆寫 `ext.json`。要更正 ext.json 的紀錄，把整筆搬進資料庫（先寫 history），網頁會優先顯示資料庫版本。

## 私人資料（site/data/private.enc）

`private.enc` 是加密的私人案件資料（PBKDF2-SHA256 31 萬次 + AES-256-GCM）。網站與 APP 在「說明 → 私人資料」輸入密語後，才會在該裝置上解開並合併顯示。密語不在 repo 裡，沒有密語無法讀取內容。

## APP 上傳與自動整理（免費）

1. APP「新增」可以貼網址、文字或上傳截圖，按「上傳並整理」。原始資料（含截圖）用私人資料密語加密後存到 `inbox/*.enc`，另存一份關鍵字初判草稿 `inbox/*.json`（不含截圖）。
2. `.github/workflows/inbox.yml` 會自動執行 `tools/process_inbox.py`：
   - 第一階段（免費、免金鑰）：讀連結標題摘要，依 `site/data/rules.json` 分類，寫進 `site/data/inbox.json`，所有裝置重新整理就看得到（標示待查證）。
   - 第二階段（設定 `GEMINI_API_KEY` 後）：解密原始資料，交給 Gemini 看圖、讀連結並查證（免費方案沒有 Google 搜尋時只讀附上的資料），覆蓋初判；修改前版本存在 `site/data/inbox_history.json`；完成後刪除 `inbox/` 的原始檔。
3. 需要的 GitHub Secrets（Settings → Secrets and variables → Actions）：`BILEI_PASSPHRASE`（私人資料密語）、`GEMINI_API_KEY`（之後補上即可，沒有時只做第一階段）。可選的 Variable：`GEMINI_MODEL`（不填會自動選目前可用的最新 Gemini Flash 模型）。

## 每日自動更新（Gemini，免費）

`.github/workflows/weekly.yml` 每天 18:50（台灣時間）執行 `tools/weekly_update.py`，也能在 Actions 頁面手動執行（Run workflow）。需要 Secret `GEMINI_API_KEY`，沒有時直接略過。

- **給 Gemini 的完整規格**在 `tools/weekly_prompt.md`（收錄標準、欄位格式、所有列舉值的定義、status 怎麼選、寫作規則、正反範例）。要調整收錄標準直接改這個檔。
- **搜尋主題**在 `tools/weekly_topics.json`（食安、各黨民意代表、涉中、赴中出席活動、資安、詐騙、性騷擾、性犯罪、性別歧視、企業刑案、藝人），可自行增減。
- **怎麼找新聞**：Gemini 免費方案（Gemini 3 以後）不提供 Google 搜尋，程式會自動改用「新聞模式」：先抓中央社、自由、公視 RSS 與 Bing 新聞的全文，Gemini 只讀這些文章判斷。若替金鑰綁定付款方式，程式偵測到搜尋可用就自動改回 Gemini 自己搜尋。
- **每日流程**：每個主題找近 3 天新事件；另外輪流追蹤 10 件「起訴／審理中／有罪未確定／調查中」的既有案件有沒有新進度。
- **程式把關**（不信任 AI 的回答）：欄位與列舉值必須合法、日期不能在未來；每個來源網址都會實際打開，讀不到或頁面沒提到對象就丟棄；與既有資料來源相同或同日同案同狀態的視為重複；性犯罪／性騷擾沒有官方文件或兩家媒體者不收；`final` 沒有官方或法院來源時降為 `guilty`。
- **寫入方式**：結果寫進 `site/data/inbox.json`（stage `ai`，origin `weekly`），APP 與網站會合併顯示；沒有官方文件、也不到兩家媒體的標示「待查證」。蒐集時不會修改 `entries.json`。
- **每週整理**（`tools/promote_inbox.py`）：有官方文件或兩家以上媒體的事件轉成正式紀錄，連續報導併成一筆；只有一家媒體的續標「待查證」，超過 30 天仍無第二來源就不再顯示（資料保留）。改動前的內容寫進 `history.json`。
- 收件匣紀錄：被丟棄的候選與原因記在 `site/data/weekly_log.json`（保留最近 12 次）。
- 環境變數可調：`WEEKLY_DAYS`（搜尋天數，預設 10，workflow 設 3）、`WEEKLY_TRACK`（每次追蹤件數，預設 10）、`WEEKLY_SLEEP`（每次呼叫間隔秒數，預設 13）、`GEMINI_MODEL`（不填自動選）。
- 每個主題做完就存檔；超過 100 分鐘會停止並保留已完成的部分。


## 資料規格（唯一來源：`site/data/schema.json`）

- 分類、議題、狀態、政黨、來源種類、名下事業的種類與欄位，全部寫在 `site/data/schema.json`。
- 每日自動更新（`tools/weekly_update.py`）把規格轉成給 Gemini 的格式說明（提示詞裡的 `{{SPEC}}`），並用同一份規格驗證回傳內容；改規格不用改程式或提示詞。
- 名下事業：自動更新會替新出現的公司附上 `holdings`，並每天輪流替既有公司補子公司、品牌、分店，寫進 `site/data/brands_auto.json`（人工整理的 `brands.json` 不會被改）。網頁會合併兩者，自動補的標「待查證」。
- `tools/check_schema.py` 檢查所有資料檔與 `index.html` 的分類／狀態標籤是否符合規格；GitHub Actions 的「規格檢查」在每次資料或程式改動時執行，每日更新寫入前也會先檢查。
- 改規格的步驟：改 `schema.json` →（若新增分類、議題或狀態）同步 `index.html` 的 `CATS`／`TAGS`／`ST` → 推上去；規格檢查沒過會標紅並列出差異。
