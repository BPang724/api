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
- `GET /api/root/co/{cid}`：讀取 `public.eer_subclass` 中該 class 的 `des`
  欄位，並回傳其指定 view 中 `cid` 相符的所有欄位。若沒有 view 對照，
  則回傳該 class 透過 CO 關聯的 video objects。若 class 不存在，回傳空陣列；
  若 `des` 未設定或指定 view 不存在，回傳伺服器錯誤。
- `POST /api/root/co/{cid}`：需有實驗 MID 權限；只允許在「影片標註」下的
  Playlist 新增 YouTube 影片，JSON body 為 `{"source_url":"https://youtu.be/..."}`。
  API 以 YouTube oEmbed 取得標題，建立 object，並透過 CO 關聯到 Playlist；
  同一 Playlist 不可重複新增相同影片。
- `PUT /api/root/co/{cid}/{oid}/ground-truth`：需有實驗 MID 權限；只允許更新
  CO 關聯到指定 Playlist 的 video object。JSON body 為
  `{"ground_truth":[12,45,103]}`，數值代表整數秒，必須介於 0 至 359999 且不可重複。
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