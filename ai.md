# AI 協作與決策紀錄

> 本文件紀錄使用者與 AI 在 AutOutline 開發過程中的溝通方式、問題、建議、驗證、決策及踩雷經驗。
> 「決策」以使用者最後確認的做法為準；AI 的建議若未被採用或尚待確認，會明確標記為假設。

## 一、專案與紀錄目的

AutOutline 是以 FastAPI、PostgreSQL、原生 JavaScript 建立的課程專案平台。主要開發脈絡包括：

- 建立可執行的 API 與 REST 測試。
- 使用 Google OAuth、Member、JWT Cookie 保護 API。
- 使用 class、inheritance、object、CO 建立目錄階層與物件關聯。
- 依會員 MID 控制受限實驗目錄。
- 將前端的 Dataset 改為 Playlist、將 Workflow 改為 Experiment。
- 針對影片播放加入 Ground Truth 時間標註與 Playlist 管理。

本文件重點不是只列 commit 做了哪些檔案，而是整理：

1. 當時遇到的問題。
2. AI 提出的方案與可能缺口。
3. 使用者採用、修改或拒絕的決策。
4. 實際執行或測試後的驗證結果。
5. 之後應避免重複犯的錯誤。

---

## 二、使用者與 AI 的溯源紀錄格式

每項重要決策可依以下格式記錄：

- **Problem**：實際遇到的問題、錯誤訊息或需求。
- **AI suggestion**：AI 當時建議的方案。
- **Verification**：程式編譯、測試、資料庫查詢、瀏覽器或 OpenAPI 的驗證方式。
- **Decision**：使用者最後採用的架構或修改方向。
- **Insight**：對安全、維護、效能或溝通的心得。

例如：

> Problem：登入後 AI 建議用 Google email 判斷實驗區權限。  
> AI suggestion：以 email allowlist 或設定特定帳號。  
> Verification：檢查 `/api/auth/me` 與受限目錄端點。  
> Decision：改用資料庫 `member.id`（MID）與 `EXPERIMENTS_OWNER_MID` 比對。  
> Insight：email 可能變動或重複，不適合作為穩定授權識別；MID 是本系統內的持久識別。

---

## 三、歷史 Commit 與主要決策

### 1. Week 3 至 Week 4：前端、CSS 與 Notes CRUD

- **Problem**：專案需要從單純靜態頁面開始，逐步提供可維護的前端與 API。
- **AI suggestion**：將靜態檔案放入專案、註冊 FastAPI 靜態檔案服務、再建立 Notes 的 schema、model、repository 與 router 分層。
- **Verification**：確認只有 HTML、CSS 可公開存取；執行 Notes CRUD 及型別驗證。
- **Decision**：保留分層結構，並把文件移到 `api/` 下集中管理。
- **Insight**：靜態檔案與 API 分開處理可避免前端檔案意外繞過後端授權。

### 2. Week 5：REST API、Class/Subclass 與目錄階層

- **Problem**：後端需要依父類別取得子類別，而不是讓前端自行拼接目錄。
- **AI suggestion**：建立 `public.vd_subclass` View、repository 查詢，以及 `/api/subclass/pcid/{pcid}`。
- **Verification**：測試未登入為 `401`、登入後可取得資料、受限目錄依權限回傳或隱藏。
- **Decision**：保留 `pcid` 表示父 class、`cid` 表示目前 class，並由後端集中管理目錄權限。
- **Insight**：路徑與資料庫欄位要精確對應；前端隱藏選單不能取代後端授權。


### 3. Week 6：Google OAuth、Member 與 JWT

- **Problem**：需要確認「目前登入的是哪一位使用者」，並保護 Notes 等 API。
- **AI suggestion**：Google OAuth 負責驗證身分，後端建立或更新 Member，再簽發自己的 JWT。
- **Verification**：無效或缺少 JWT 回傳 `401`；有效 JWT 可取得 `/api/auth/me`；logout 可清除 cookie。
- **Decision**：JWT 的 `sub` 改存本系統的 `member.id`，cookie 使用 HttpOnly；帳號停用後仍需因資料庫檢查失敗而拒絕請求。
- **Insight**：Google `sub`、JWT `sub`、資料庫 `member.id` 是三個不同層級的識別碼，不能混用。


### 4. MID 與實驗區權限

- **Problem**：原本使用 Google email 判斷誰能看實驗區，容易把身分規則綁在容易變動的資料上。
- **AI suggestion**：同時提供 email 與 MID，但以明確設定值作為授權來源。
- **Verification**：設定 `EXPERIMENTS_OWNER_MID`、比較 `/api/auth/me` 回傳的 MID、確認前端選單與受限 API 都一致。
- **Decision**：改由 `EXPERIMENTS_OWNER_MID` 與 `member.id` 比對，不再把 email 當作授權依據。
- **Insight**：前端隱藏只改善介面；真正的限制必須在 API 與資料庫查詢處理。


### 5. EER 架構與目錄、CO、物件重構

- **Problem**：原本 Dataset/Video 模型與前端頁面逐漸偏離新的 class/object 架構；目錄需要重用資料 View。
- **AI suggestion**：將類別拆成 `class`、繼承拆成 `inheritance`、物件拆成 `object`，並以 `CO` 表建立關聯。
- **Verification**：建立及查詢 `public.vd_subclass`、`public.eer_subclass`、`public.class`、`public.inheritance`、`public.object`、`public.co`；測試 root、subclass、CO API。
- **Decision**：保留 `eer_subclass.des` 指向可重用的 public View 或 materialized view；沒有對照時，以 CO 關聯查詢影片。
- **Insight**：架構重構時先確認資料庫中的實際物件與角色權限，不要只依照 OpenAPI 或程式名稱推測資料已存在。


### 6. Playlist、Ground Truth 與時間標註

- **Problem**：平台原有 Dataset 名稱與操作不符合實際用途；影片標註需支援 Playlist 新增、刪除及 Ground Truth 時間點。
- **AI suggestion**：介面顯示改為 Playlist，內部欄位先維持不變以降低串接風險；時間點以 `object.ground_truth` JSONB 整數秒陣列儲存。
- **Verification**：YouTube oEmbed 新增成功、重複影片被拒絕、時間點必須為 0 至 359999 的整數且不可重複、權限不足回傳禁止。
- **Decision**：內部 API與欄位不因文案改名而重寫；前端將 Dataset 改為 Playlist、Workflow 改為實驗。
- **Insight**：共用 `object.ground_truth` 代表同一影片在不同 Playlist 目前也共用標註。如果未來需要每個 Playlist獨立標註，資料模型應先修正，不能只改前端顯示。


---

## 四、互動方式與溝通模式

使用者與 AI 的溝通通常有以下特徵：

1. **先描述成果，再由 AI 提供修改或分析**：例如「可以先移除他的 API 嗎？」、「整個平台中顯示的 Dataset 都改成 Playlist」。
2. **會貼實際程式碼、SQL、log 或截圖**：常以檔案內容、HTTP 狀態碼或錯誤輸出作為判斷依據。
3. **會修正 AI 的技術細節**：例如要求 `co.py` 額外獨立，而不是整合進 `subclasses.py`；或要求路由以 FastAPI router prefix 表達。
4. **區分「實作」與「checkpoint」**：會要求以課程文件的 checkbox 是否完成來判斷，不接受把老師示範內容與自己的進度混在一起。
5. **會要求保留頁面，但移除或停用操作**：例如保留 Dataset 頁面，移除相關 API 呼叫。
6. **會追問原理而不是只要程式**：例如「MID 是什麼」、「sub 代表什麼」、「系統如何知道目前登入的是誰」。
7. **會在實作中收窄需求**：例如原本要做 W8，後續明確表示先跳過，再改做 W9 或純前端文案。
8. **會要求區分已完成、未驗證與尚未實作**：不只接受「看起來有做」，要區分程式檔案、單元測試、資料庫與瀏覽器端驗證。

適合的對話模式是：

```text
需求與限制
→ 先保留既有功能
→ 說明可能修改範圍
→ 實作
→ 執行最小測試
→ 回報已驗證與尚未驗證項目
```

---

## 五、AI 建議出現差錯時的處理方式

### 1. 先依實際檔案與資料庫修正，不直接否定使用者

曾經發生 AI 的說明與實際程式或資料庫狀態不一致，例如：

- 誤把課程示範內容當成專案 checkpoint 已完成。
- 誤把資料庫 `eer_subclass` 當成 View，實際卻是 table。
- 說明 root API 可公開後，實際發現目前端點仍要求登入。
- 誤判 AI 修改是否已更新部署版本，而忽略瀏覽器快取或伺服器未重新部署。

處理方式：

- 回到實際檔案與 SQL object 重新檢查。
- 明確區分「程式已有實作」、「資料庫尚未驗證」、「部署後尚未確認」。
- 若先前結論錯誤，直接修正，不繼續維持錯誤結論。

### 2. 區分驗證層級

驗證不能只說「已完成」；至少區分：

- Python 語法或編譯。
- 單元／整合測試。
- OpenAPI 或路由註冊。
- 實際 PostgreSQL 資料存在與權限。
- Mock 或瀏覽器模擬流程。
- 正式環境與 Google OAuth callback。

### 3. 不要把 AI 實作選擇誤當成使用者決策

AI 可能提出：

- refresh token 放在 client 或 server。
- `/root` 放在 `main.py` 或獨立 router。
- `ground_truth` 放在 object 或關聯表。
- `eer_subclass` 做成 View 或 mapping table。

這些只有在使用者確認後才會變成專案決策。

---

## 六、安全設計紀錄

### 1. Refresh Token

Refresh token 涉及安全與便利性的取捨：

- **Client-side refresh**：refresh token 存在瀏覽器或 app，實作較便利，但若被竊取，可長期冒用身分。
- **Server-side refresh**：refresh token 由伺服器保存或以高安全性的資料庫紀錄管理，client 只拿短期 access token，能降低外洩風險。
- OAuth／JWT 回調若要處理過期 token，需明確定義 refresh、rotation、revocation 與失效流程。

本專案現階段以 HttpOnly JWT Cookie 與資料庫 Member 驗證為主；如新增 refresh token，應優先考慮 server-side 或 secure storage 方案，且安全風險高於便利性。

### 2. Cookie 與 Callback

- JWT 放入 HttpOnly cookie，可降低 JavaScript 直接讀取 token 的風險。
- `AUTH_COOKIE_SECURE=true` 時應搭配 HTTPS callback 與 HTTPS redirect。
- callback 的 URL、Google Console Authorized redirect URI、環境變數三者必須完全一致。
- 不應分享包含 OAuth `code`、`state` 或真實密鑰的 log 或截圖。

### 3. 權限分兩層

- 前端隱藏實驗目錄：改善使用者介面。
- API/MID/資料庫權限：真正阻止未授權存取。

兩者應使用相同規則，不能只在前端隱藏受限項目。

---

## 七、目前已確認的資料模型與行為

以下內容是本專案目前的主要決策，但仍需實際資料庫驗證：

- Google 身份只負責登入與 Member upsert。
- 本系統 JWT 的 `sub` 是 `member.id`，對外文件可稱為 MID。
- `/api/auth/me` 回傳目前 Member 資訊。
- class 代表目錄節點，inheritance 代表父子關係。
- object 代表可被目錄關聯的資料內容。
- CO 代表 class 與 object 的關聯。
- `public.vd_subclass` 提供直接子目錄。
- `public.eer_subclass.des` 可指定目錄要重用的 public view。
- 實驗目錄以 `EXPERIMENTS_OWNER_MID` 控制。
- Playlist 是前端新的名稱，內部資料表與路徑除必要外不改名。
- 目前同一 `object.ground_truth` 可被多個 Playlist 共用。

若資料模型未來改動，應先更新 SQL、schema、repository、router、前端及測試，再更新此文件。

---

## 八、AI.md 內容比例建議

本文件不是日誌流水帳，也不是複製所有 commit。

建議內容比例：

- 約 10%：紀錄 AI 回答中的明顯錯誤、修正方式與教訓。
- 約 20%：紀錄 AI 建議與使用者決策的差異。
- 約 30%：紀錄問題、驗證與實作結果。
- 約 20%：紀錄架構演進與資料模型。
- 約 10%：紀錄安全設計與授權原則。
- 約 10%：保留給個人心得。

其中最重要的是找到「AI 答案錯了、但過程中怎麼被發現；決策最後由誰做；最後有沒有實際驗證」這三件事。

---

