# 啟動虛擬環境
venv\Scripts\activate

啟動：
```bash
uvicorn app.main:app --reload
```

## W6 Google 登入與 JWT

本週的登入流程是：Google OIDC 驗證使用者身分，API 將 Google `sub`
對應到本地 `member.id`，再簽發本系統的 JWT。JWT 以 HttpOnly cookie
保存；Notes API 會在每次請求驗證 token，並確認會員仍存在且啟用中。

### 1. 設定環境變數

將 `.env.example` 的設定項目加到 `.env`；若 `.env` 已有
`DATABASE_URL`，請保留原值，不要用範例覆蓋。填入 Google OAuth Web client
的 ID、secret 和 callback URI。Google Cloud Console 的 Authorized redirect URI 必須與
`GOOGLE_REDIRECT_URI` 完全相同。本機 HTTP 開發才使用
`AUTH_COOKIE_SECURE=false`；正式 HTTPS 環境必須改為 `true`。

`JWT_SECRET_KEY` 與 `SESSION_SECRET_KEY` 請使用不同的隨機密鑰，各至少
32 個字元。可以用 PowerShell 分別產生：

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

不要提交 `.env` 或將真實密鑰貼到程式碼、文件或前端。

若要限制實驗區僅供單一會員使用，請在 `.env` 設定
`EXPERIMENTS_OWNER_MID` 為 `public.member.id`。未設定時，登入會員不會取得
實驗區權限；`/api/auth/me` 會以 `can_access_experiments` 回傳判斷結果。

DEMO 串接實驗機時，設定 `WORKER_BASE_URL` 為 Web API 主機可連線的 Worker
URL（例如 `http://worker-host:8000`），並可用 `WORKER_HTTP_TIMEOUT_SECONDS`
設定 HTTP 連線逾時。Worker URL 不得放入前端設定。

### 2. 建立會員表

在應用程式使用的 PostgreSQL 資料庫中執行 `psql/create_member.sql`。
此 SQL 使用 `CREATE TABLE IF NOT EXISTS`，不會刪除現有 Notes 資料。
資料庫帳號需有建立資料表及使用 identity sequence 的權限。
若由管理員建立、API 使用另一個資料庫角色，請將下方 `dev_user` 換成
`DATABASE_URL` 中實際使用的角色，再由 owner/admin 執行：

```sql
GRANT SELECT, INSERT, UPDATE ON public.member TO dev_user;
GRANT USAGE, SELECT ON SEQUENCE public.member_id_seq TO dev_user;
```

### 3. Class/Object API

資料庫需預先提供 `public.vd_subclass` view、`public.eer_subclass`，
以及 `eer_subclass.des` 指定的 `public` view/materialized view。所有端點
要求登入，未登入回傳 `401`。若要初始化目錄資料庫，請連到 PostgreSQL
伺服器的管理資料庫執行以下命令（工作目錄為 `api`），並將
`YOUR_DATABASE` 設為 API `DATABASE_URL` 使用的資料庫名稱：

```powershell
psql -d postgres -v DBName=YOUR_DATABASE -v API_ROLE=YOUR_API_ROLE -f psql/create_class_directory.sql
```

`API_ROLE` 是選填，且該角色必須已存在；提供時，腳本會授予該角色讀取目錄
所需資料表及 view 的權限。腳本會建立 class/inheritance/object/CO 架構、
並在 `public.object` 建立 `ground_truth` JSONB 整數秒陣列欄位（預設為空陣列）、
`vd_subclass` 與空的 `eer_subclass` 對照表（若不存在），並建立以下 root
子目錄：

- 公開：`影片觀看`
- 僅有實驗 MID 權限：`實驗總覽`、`實驗編輯`、`影片標註`、`實驗比較`、
  `執行紀錄`、`大綱生成`

既有資料庫可由 owner/admin 執行以下指令，將「大綱生成」新增到 root；
若 root 已有同名目錄，會沿用既有 class：

```sql
SELECT public.insert_directory_class(0, '首頁', '大綱生成', true);
```

- `GET /api/root`：回傳 root class（`pcid=0`）的直接子 class。
- `GET /api/subclass/pcid/{pcid}`：回傳指定 parent class 的直接子 class。
  這兩個端點的各筆資料包含 `has_children`，表示目前使用者是否能看見子 class；
  前端確認沒有子 class 時，不會再發送空的 subclass 查詢。
- `GET /api/root/co/{cid}`：讀取 `public.eer_subclass` 中該 class 的 `des`
  欄位，並回傳其指定 view 中 `cid` 相符的所有欄位。若沒有 view 對照，
  則回傳該 class 透過 CO 關聯的 video objects。若 class 不存在，回傳空陣列；
  若 `des` 未設定或指定 view 不存在，回傳伺服器錯誤。
  Playlist 影片與直接回傳的 video objects 使用 `vid` 表示影片的整數編號，
  數值對應資料庫的 `object.oid`，並非 YouTube 影片 ID；其他 view 欄位不變。
- `POST /api/root/co/{cid}`：需有實驗 MID 權限；只允許在「影片標註」下的
  Playlist 新增 YouTube 影片，JSON body 為 `{"source_url":"https://youtu.be/..."}`。
  API 以 YouTube oEmbed 取得標題，建立 object，並透過 CO 關聯到 Playlist；
  同一 Playlist 不可重複新增相同影片。回傳資料中的影片編號為 `vid`。
- `PUT /api/root/co/{cid}/{vid}/ground-truth`：需有實驗 MID 權限；只允許更新
  CO 關聯到指定 Playlist 的 video object。JSON body 為
  `{"ground_truth":[12,45,103]}`，數值代表整數秒，必須介於 0 至 359999 且不可重複。
  回傳 `vid` 與更新後的 `ground_truth`。
  時間點存在共用的 `object.ground_truth` 欄位，因此同一 object 被多個 Playlist
  關聯時會共用時間點；編輯或刪除時間點時以完整陣列取代。
- `POST /api/subclass/pcid/{pcid}`：需有實驗 MID 權限；只允許在「影片標註」
  目錄下新增 Playlist class，並建立 inheritance。
- `DELETE /api/subclass/pcid/{pcid}/{cid}`：需有實驗 MID 權限；只允許刪除
  「影片標註」下沒有子目錄的 Playlist。會移除 CO 關聯，不刪除共用 object。

實驗目錄權限以 `EXPERIMENTS_OWNER_MID` 與會員 `id` 比對，不依 email
判斷。目錄 API 會在伺服器端過濾受限 class，並拒絕未授權會員直接查詢
受限 class 的 subclass 或 CO 資料；前端也依 `/api/auth/me` 的
`can_access_experiments` 隱藏受限目錄。

之後新增目錄可在目標資料庫執行
`SELECT public.insert_directory_class(parent_cid, '父目錄名稱', '新目錄名稱', true_or_false);`。
子目錄會自動沿用父目錄的實驗權限；`true_or_false` 用於設定該目錄本身是否
需要實驗權限。此函式不會移除既有的實驗權限；若要解除限制，請由資料庫
owner/admin 明確更新 class 欄位。初始化腳本有提供 `API_ROLE` 時，只會授予
該角色執行新增/刪除 Playlist 與新增影片專用函式的權限；其他目錄仍建議由資料庫
owner/admin 新增。

### 4. 安裝並啟動

```powershell
pip install -r requirements.txt
uvicorn app.main:app --reload
```

### 5. DEMO 實驗執行 API

在既有 OREL 資料庫中先執行 `psql/create_experiment_tables.sql`。此腳本會
建立 `lab_experiments`、`lab_runs`、`lab_run_video_results` 與
`lab_experiment_videos`；最後一張表只在 Worker 回報成功後建立影片與實驗的關聯。
執行 API 的資料庫角色須有這些資料表的讀寫權限。若由管理員執行腳本，可授權：

```sql
GRANT SELECT, INSERT, UPDATE ON public.lab_experiments, public.lab_runs,
    public.lab_run_video_results, public.lab_experiment_videos TO dev_user;
```

- `GET /api/experiments`：載入已儲存的設定。
- `POST /api/experiments/check-duplicates`：依後端重新計算的 hash 查重。
- `POST /api/experiments`：儲存設定；相同 hash 可在使用者確認後另存。
- `POST /api/runs`：以 `{experiment_id, playlist_id}` 啟動；後端查 Playlist、
  影片與 Ground Truth，再呼叫 Worker `POST /run`。Worker 接收字串型態的
  `playlist_id` 與 `videos[].video_id`、網址欄位 `videos[].url_or_path`，
  Web 資料庫仍以整數保存 Playlist 與影片 ID。
- `GET /api/runs/{run_id}`：代理查詢 Worker 狀態；`succeeded` 時保存每支影片結果
  並冪等建立 Video ↔ Experiment 關聯。

Config hash 使用 SHA-256。Hash 輸入固定為
`schema_version`、`video_source`、`tolerance_seconds`、`pre_scan`、
`frame_detection`；遞迴排序物件 key、保留 `null`、移除 JavaScript
`undefined`，數值以有限 IEEE-754 值的最短往返十進位表示，再展開成一般十進位
格式。物件 key 限 ASCII；整數限 JavaScript safe integer 範圍。Python 與 JavaScript
共用 `api/tests/fixtures/config_hash_vectors.json` 測試向量。

#### 實驗 Object 與總覽結果（選用遷移）

預設維持現有實驗 ID；實驗總覽透過 `GET /api/overview` 載入版本數與最近實驗，
需有實驗 MID 權限，不需要呼叫 `experiments` 或 `root/co/{cid}`。
若要改用 `object.oid` 作為實驗 EID，
先停止建立實驗與執行任務，備份資料庫，並確認所有 run 均為 `succeeded` 或
`failed`。遷移腳本遇到尚未結束的 run 會回滾，**不會**替使用者結束任務。
由資料庫 owner 在確認目標後執行一次：

```powershell
psql -v ON_ERROR_STOP=1 -d YOUR_DATABASE -f psql/migrate_experiment_objects.sql
```

此腳本為既有實驗建立 `class='experiment'` 的 object，並建立通用
`orel(oid1, oid2, descript)`：兩個 ID 均參照 `object.oid`，`descript` 是
JSONB。實驗結果使用 `oid1` 儲存 EID、`oid2` 儲存影片的 object ID，
`descript` 儲存該影片最後儲存的成功結果；同一影片跨 Playlist 共用結果。
腳本會移轉既有的最新結果，保留 `lab_run_video_results` 中的歷史結果。
原有 `exp_...` ID 保留作為內部及舊資料參照。Worker API 仍以字串傳送 ID，
遷移後值為 EID 的十進位字串。歷史紀錄的舊 ID 不再是新版對外 API 的實驗識別碼。

腳本會將曾被 Worker 接受的設定透過 CO 關聯到「實驗流程」class，並設定
`eer_subclass` 指向實際查詢 CO 的 `vd_co_experiment_configs` view。
若「實驗編輯」沒有子 class，使用其本身；若既有 view 對照衝突或找不到受保護的
流程 class，遷移會回滾。Worker 接受任務時，trigger 會建立 CO 關聯，
即使任務後續失敗也保留。尚未執行的已儲存設定不會出現在流程歷史清單。

保留 API 角色既有實驗資料表與 CO 的權限，並由 owner 授權（將 `dev_user` 換成 API 角色）：

```sql
GRANT SELECT ON public.orel, public.vd_co_experiment_configs TO dev_user;
```

成功結果寫入時由資料庫 trigger 同步更新 OREL。完成遷移及授權後，設定
`EXPERIMENT_OBJECT_IDS=true` 並重新啟動 API；未遷移前不可啟用。
新版流程透過既有 `GET /api/root/co/{cid}` 讀取曾使用的設定，並使用
`POST /api/object` 儲存（body 為 `{"class":"experiment","data":{...}}`）；
相同 body 加上 `?validate_only=true` 可查重。兩者均需實驗權限，
且查重 hash 由伺服器計算。遷移前流程仍使用原有 `experiments` API。
總覽顯示已儲存的實驗及其成功結果；尚無成功結果的實驗標示為「已儲存」。
Precision、Recall 與 F1 分別為該 Playlist 各影片最新關聯結果的算術平均。

目前 workspace 不含 GPU Worker 原始碼；Worker 端仍須使用同一 hash helper/
向量，並在 `POST /run` 的執行緒建立及 GPU lock 之前拒絕非 `playlist` 或 hash
不符的請求（HTTP 400）。本 Web API 端只會組出 `playlist` payload。DEMO 新增路由
暫不做使用者驗權；驗權仍列為下一階段。

登入入口為 `/api/auth/google/login`，Google callback 為
`/api/auth/google/callback`。登入後 `/api/auth/me` 回傳目前會員；
`POST /api/auth/logout` 清除登入 cookie。沒有有效 token 時，`/api/notes`
端點回傳 `401`。
登入後呼叫 `/api/auth/me` 可取得目前會員的 `mid`；此端點也會回傳
`can_access_experiments`，依 `EXPERIMENTS_OWNER_MID` 控制前端實驗區顯示，
並由 class/object API 限制受保護目錄的資料存取。

目前 Notes 尚未歸屬特定會員；此階段只限制必須登入，登入會員之間仍共用
同一組 Notes。若要讓每人只能存取自己的資料，需再為 Notes 加入 `member_id`
欄位並將所有查詢限制在目前會員。

### 6. Outline Generation、逐字稿與歷史紀錄

大綱功能使用既有 `GET /api/root/co/{cid}` 讀取 Playlist 影片與
`ground_truth`，並新增逐字稿及 Outline API。除下列影片觀看大綱查詢外，
這些端點要求登入且具有實驗區權限。
外接 LLM 的 Base URL、API Key 與逾時只由 API 主機讀取，絕不可放進前端。

在 `api/.env` 設定以下項目；這裡以 Google AI Studio Gemini API 為例。請在
Google AI Studio 建立 API Key，僅填入 API 主機的 `.env`；模型 ID 必須是該 API 支援的名稱：

```env
OPENAI_COMPATIBLE_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
OPENAI_COMPATIBLE_API_KEY=your-google-ai-studio-api-key
OUTLINE_MODELS=gemini-3.8-flash
OUTLINE_OBJECT_IDS=false
OUTLINE_LLM_TIMEOUT_SECONDS=120
OUTLINE_LLM_MAX_OUTPUT_TOKENS=1000
WHISPER_MODEL=base
```

逐字稿使用 CPU int8 的 `faster-whisper`，模型可選 `tiny` 或 `base`，首次執行會下載模型。
目前將 PyAV 限制在 19 以下，因 `faster-whisper` 1.2.1 仍傳入 PyAV 19 已移除的
`metadata_errors` 參數；請依 `requirements.txt` 安裝相容版本。
音訊由 `yt-dlp` 下載至暫存目錄，完成或失敗後會移除暫存音訊。轉錄任務狀態存於
PostgreSQL，API 以背景工作處理並限制同一 API process 一次只執行一個轉錄任務；
請以單一 Uvicorn worker 部署，避免多個 process 各自啟動一個轉錄 worker。
目前 API 程序重啟時不會自動恢復 queued/running 任務；若轉錄途中重新啟動，
請重新建立逐字稿任務。

在資料庫 owner/admin 確認目標資料庫後執行下列非破壞性遷移。此專案不會在 API 啟動時
自動修改資料庫：

```powershell
psql -d YOUR_DATABASE -f psql/create_outline_tables.sql
```

大綱實驗 Object 遷移需先完成上一節的 Experiment／OREL 遷移。停止寫入、
備份資料庫後，由 owner 執行一次：

```powershell
psql -v ON_ERROR_STOP=1 -d YOUR_DATABASE -f psql/migrate_outline_objects.sql
```

此腳本為既有大綱實驗建立 `class='outline_experiment'` 的 object，透過 CO
關聯至「大綱生成」class，並以 OREL 關聯影片及儲存大綱結果。模型與 Prompt
仍是大綱實驗設定；歷史 ID 保留作內部參照，API 回傳的 `outline_id` 改為
Object ID 的十進位字串，也接受舊 ID 查詢。若目錄有未對應子 class、view
對照衝突或影片與逐字稿關聯無效，遷移會回滾。
API 角色需要 `public.vd_co_outline_experiments` 與 `public.orel` 的 SELECT
權限；完成遷移和授權後，才可設定 `OUTLINE_OBJECT_IDS=true` 並重啟 API。
前端從大綱 class 的 CO 取得所有已儲存實驗的歷史模型，也可輸入新模型名稱；
模型仍須先列在伺服器的 `OUTLINE_MODELS` 中才能產生或儲存大綱。

API 執行角色需對 `video_transcripts`、`transcript_segments`、
`video_transcription_tasks`、`outline_experiments` 具備 `SELECT`、`INSERT`、
`UPDATE` 權限；可由資料庫 owner/admin 依實際角色授權。

- `POST /api/transcripts/generate`：以 `{playlist_id, video_id}` 建立轉錄任務，回傳 task ID。
- `GET /api/transcripts/tasks/{task_id}`：輪詢 queued/running/succeeded/failed 狀態及進度。
- `GET /api/transcripts/latest?playlist_id=...&video_id=...`：載入影片最近一份逐字稿。
- `GET /api/transcripts/{transcript_id}?playlist_id=...`：載入逐字稿片段；可用
  `start_sec`、`end_sec` 篩選重疊區間。
- `POST /api/outlines/generate`：以 Ground Truth 區間逐段呼叫外接 LLM，回傳可編輯預覽，
  不會寫入資料庫；遇到 HTTP 503 會以短暫退避最多重試 3 次，仍失敗時回傳服務暫時不可用。
- `POST /api/outlines`：將確認後的 Prompt、模型、Ground Truth 快照與大綱 sections
  新增為一筆歷史紀錄。
- `GET /api/outlines?playlist_id=...&video_id=...`、`GET /api/outlines/{outline_id}`：
  載入歷史設定及完整大綱。
- `GET /api/videos/{youtube_video_id}/outline`：公開查詢該 YouTube 影片最近儲存的大綱，
  只回傳區間、標題及摘要，不包含 Prompt、模型或其他實驗資料。

目前逐字稿以 Whisper 轉錄為主，CC 字幕尚未串接；Outline 歷史可載入與保存，
比較 UI 尚未實作。執行 API 測試不會呼叫真實 LLM 或 YouTube；實際端到端使用前需先
安裝 `requirements.txt`、套用上述 SQL 並設定可用的服務 URL／Key／模型 ID。