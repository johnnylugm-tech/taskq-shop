# taskq-shop Bug Hunt 報告

- 來源：`.methodology/bug_hunt_report.json`（產生於 2026-12-30T09:05:58Z，git `e85c117`）
- 結果：原始 42 件，確認 24 件，反駁 18 件。
- 路徑相對於 `03-development/src/`。行號以 `e85c117` 為準；HEAD `2b78f8e` 的 runner 相關檔案行號已位移。
- 狀態取自報告紀錄：resolved 7、open 16、確認後裁定 refuted 1。

## 1. 摘要表（僅確認項，module x severity）

| Module | High | Medium | Low | 合計 | 其中 open |
|---|---|---|---|---|---|
| service/runner/process | 3 | 1 | 0 | 4 | 0 |
| service/runner/runs | 3 | 0 | 0 | 3 | 0 |
| service/runner/\_\_init\_\_ | 1 | 2 | 0 | 3 | 2 |
| service/dbcall | 0 | 2 | 1 | 3 | 3 |
| service/rate_limit | 0 | 2 | 1 | 3 | 3 |
| config | 0 | 1 | 0 | 1 | 1 |
| service/tasks | 0 | 1 | 0 | 1 | 1 |
| service/admin | 0 | 1 | 0 | 1 | 1 |
| repository/session | 0 | 1 | 0 | 1 | 1 |
| repository/tasks | 0 | 1 | 0 | 1 | 1 |
| models/redaction | 0 | 1 | 0 | 1 | 1 |
| migrations/v2_tags | 0 | 1 | 0 | 1 | 1 |
| logging_setup | 0 | 0 | 1 | 1 | 1 |
| **合計** | **7** | **14** | **3** | **24** | **16** |

## 2. 確認的缺陷

### 2.1 High

**H1. 紀錄失敗的 run 使 task 卡在 RUNNING**（`service/runner#1`）
- 位置：`taskq_api/service/runner/__init__.py:96-103`
- 問題：`_record` 遇暫時性 DB 錯誤時只記 log；狀態不更新，`_unfinished` 條目殘留，task 無法重跑或刪除。
- 證據：`__init__.py:98-101` 只 log；`del` 在 `:140`，僅成功路徑可達。
- 修法：except 路徑 best-effort 寫入終態並移除條目。
- 狀態：**resolved**，`efaefb5`；重現測試 `03-development/tests/bughunt/test_bughunt_runner.py`。

**H2. 完成判定綁在 pipe EOF**（`service/runner/process.py#1`）
- 位置：`taskq_api/service/runner/process.py:108-113`
- 問題：子孫行程持有 stdout/stderr 時，已結束的命令被報為 TIMEOUT。
- 證據：`:109-112` 先等兩條 drain，`:113` 才 `wait()`；`:63` 僅 EOF 退出。
- 修法：以行程退出判定完成，drain 設上限。
- 狀態：**resolved**，`2b78f8e`；`tests/bughunt/test_bughunt_process.py`。

**H3. reap 後仍 killpg，PID 重用可能誤殺他組**（`service/runner/process.py#2`）
- 位置：`process.py:124-125`
- 證據：`:113` reap 子行程；`:149-150` finally 無條件以舊 pid 呼叫 `killpg`。
- 修法：僅在 `returncode is None` 時 group kill。
- 狀態：**resolved**，`2b78f8e`。

**H4. mark-running 提交後、submit 前被取消，task 永久 RUNNING**
- 紀錄 3 件，同一根因：`runner.runs#1`、`runner.runs#2`、`runner/runs.py#1`。
- 位置：`taskq_api/service/runner/runs.py:27-35`
- 證據：`service/dbcall.py:22-26` shield 保證 commit 完成後才拋 `CancelledError`；`runs.py:34` 的 `submit` 被跳過；關機回收只掃 `_unfinished`。
- 修法：claim 與 submit 對取消不可分割。
- 狀態：3 件皆 **resolved**，`e880dc5`；`tests/bughunt/test_bughunt_runs.py`。

**H5. setsid 子孫逃出 process group kill**（`runner.process#1`，threat-model）
- 位置：`process.py:116-128`
- 問題：`killpg` 只涵蓋直接子行程的群組；另開 session 的子孫會存活。
- 修法（原建議）：cgroup 或整棵行程樹清除。
- 狀態：**refuted**（裁定 upheld）。實作符合 SRS.md AC-8.4、SAD.md §3.5 指定機制；要封住需 OS 層隔離，屬架構變更。限制已寫入 `run_command` docstring。

### 2.2 Medium

**M1. redaction 漏掉 `postgresql+pg8000://`**（`models/redaction#1`，open）
- 位置：`taskq_api/models/redaction.py:9`
- 證據：`postgres(ql)?://` 要求 scheme 後直接接 `://`；執行期驗證 `search()` 回傳 `None`。報告同時記載現有防護（固定訊息、`repr=False`、無 echo）使實際外洩路徑不可達。
- 修法：pattern 加 `(\+[a-z0-9]+)?`，補正式 URL 格式的測試。

**M2. SQLite 寫鎖競爭回 500**（`repository/session#1`，open，confidence low）
- 位置：`taskq_api/repository/session.py:98-100`、`:71-72`
- 證據：未設 busy_timeout（預設 5000ms），`BEGIN IMMEDIATE` 的 `OperationalError` 無人轉換。
- 修法：明確設定 timeout，鎖競爭轉為重試或 503/429。

**M3. delete 與結束中的 run 競態**（`repository.tasks#1`，open，confidence low）
- 位置：`taskq_api/repository/tasks.py:129-143`
- 證據：`:137` 無條件刪 `task_results`，`:138-142` 才有條件刪 task；`orm.py:73` FK 無 cascade。PostgreSQL 下可能 `IntegrityError`。
- 修法：先條件刪 parent 或鎖列，再刪 results；或 FK 加 cascade。

**M4. 管理 CLI 連線失敗時洩漏 DB 位址**（`service/admin.py#2`，open）
- 位置：`taskq_api/service/admin.py:70-76`（另 `:51`、`:64`；`__main__.py:58-67`）
- 證據：無 try/except 與頂層 handler，traceback 直出 stderr；`session.py:86-87` 已有遮蔽作法未沿用。
- 修法：比照 `schema_revision()` 轉成固定訊息。

**M5. 二次取消會放棄 DB worker thread**（`service/dbcall#2`，open）
- 位置：`taskq_api/service/dbcall.py:22-26`
- 證據：`:26` 的 `asyncio.wait` 未受保護，session 可能在 thread 仍使用時關閉。報告另記：目前沒有任何 timeout wrapper 包住 `run_blocking`。
- 修法：迴圈等到 `work.done()` 再傳遞取消。
- 註：反駁清單的 `service/dbcall#1` 認為 TaskGroup 不會重複取消 worker；兩者觸發路徑的可達性需一併複核。

**M6. 取消路徑未取回 thread 例外**（`service/dbcall#3`，open，confidence low）
- 位置：`dbcall.py:24-26`
- 證據：已重現 `Task exception was never retrieved`，traceback 含連線字串；redaction filter 只掛在 `taskq_api` logger（`logging_setup.py:76-78`）。
- 修法：wait 後呼叫 `work.exception()`。與 L1 同根因。

**M7. `TASKQ_RATE_PER_SEC=0` 造成 500**
- 紀錄 3 件，同一根因：`rate_limit#1`、`rate_limit.py#1`、`config#1`（皆 open）。
- 位置：`taskq_api/config.py:65`、`taskq_api/service/rate_limit.py:67-68`
- 證據：env 值無範圍檢查；拒絕分支除以 0，`ZeroDivisionError` 取代 429。
- 修法：`load_settings()` 要求 `> 0`，啟動即失敗。

**M8. 失敗的 run 被棄置**（`service/runner#3`，紀錄 open）
- 位置：`service/runner/__init__.py:96-103`
- 與 H1 同一缺陷。HEAD 的 `_abandon`（`__init__.py:115-131`，`efaefb5`）已處理；紀錄狀態未同步。

**M9. 關機回收單一交易，且會遮蔽原例外**（`service/runner#4`，open）
- 位置：`__init__.py:74-75`、`:142-149`
- 證據：finally 未防護；任一 `set_status` 失敗即全部回滾並取代 `CancelledError`。HEAD 的 `:174-176` 仍為單一交易。
- 修法：finally 內捕捉並記 log，逐 task 各自交易。

**M10. setsid 子孫超出呼叫生命週期**（`service/runner/process#1`，resolved `2b78f8e`）
- 位置：`process.py:116-128`
- 與 H5 同一機制。HEAD 是以 docstring（`process.py:159`）載明限制，逃逸行為仍在；同一問題一筆記 resolved、一筆記 refuted，紀錄不一致。

**M11. 併發刪除回 409 而非 404**（`service.tasks#1`，open）
- 位置：`taskq_api/service/tasks.py:138-141`
- 證據：`delete_unless_running` 對「running」與「已不存在」都回 False。
- 修法：False 時於同交易重查存在性。

**M12. v2 升級遇重複 name 即中止**（`v2_tags.py#1`，open，confidence low）
- 位置：`migrations/versions/v2_tags.py:28`
- 證據：`v1_initial.py:22` 的 name 無唯一性；建 unique index 前未去重。
- 修法：建索引前偵測並處理重複值。

### 2.3 Low（皆 open）

| ID | 位置 | 問題 / 證據 | 修法 |
|---|---|---|---|
| L1 `dbcall.py#1` | `service/dbcall.py:22-26` | 取消後 work 例外未取回；`:26` 丟棄結果 | 同 M6 |
| L2 `service.rate_limit#1` | `service/rate_limit.py:41-46` | worker 時鐘偏移使 bucket 多補 token（上限 burst）；`:43-46` 使用本機時間 | 改用 DB 端單一時鐘，或文件化接受 |
| L3 `logging_setup#1` | `taskq_api/logging_setup.py:31` | filter 內 `getMessage()` 的格式錯誤會拋給呼叫者（已重現）；現有呼叫點不觸發 | 包 try/except 或移至 formatter |

## 3. 反駁項目（18）

| ID | 位置 | 反駁理由 |
|---|---|---|
| `v3_split_results.py#1` | `migrations/versions/v3_split_results.py:78` | 文件未保證陣列順序，物件含 `finished_at` |
| `api/problem.py#1` | `api/problem.py:79` | 非 400/404/405 的 HTTPException 不可達 |
| `models/redaction#2` | `models/redaction.py:9` | 大小寫敏感符合 SPEC NFR-04 字面 pattern |
| `service/admin.py#1` | `service/admin.py:64` | 失敗時例外先拋出，不會回報錯誤筆數 |
| `service/dbcall#1` | `service/dbcall.py:22` | Python 3.11 TaskGroup 不會重複取消 worker |
| `service/runner#2` | `service/runner/__init__.py:147` | 正式環境不可達 |
| `service/runner/process#2` | `service/runner/process.py:124` | 未能證實可達的誤殺目標（後續 `2b78f8e` 仍加了 leader 存活判斷） |
| `api.schemas#1` | `api/schemas.py:21` | 事實正確（`name` 無長度上限），裁定非缺陷 |
| `service.auth#1` | `service/auth.py:42` | 認證閘門有效 |
| `api.deps#1` | `api/deps.py:88` | scope 檢查先於資源查詢 |
| `service/rate_limit.py#2` | `service/rate_limit.py:68` | flood 防護有測試覆蓋（除零部分見 M7） |
| `api.middleware#1` | `api/middleware.py:100` | CORS 預設拒絕有效 |
| `service.tasks / runner.process#1` | `service/tasks.py:47` | 不經 shell 執行 |
| `runner/process.py#1` | `service/runner/process.py:78` | 子行程環境已濾除 `TASKQ_*` |
| `repository.tasks#2` | `repository/tasks.py:34` | 僅用 ORM/綁定參數 |
| `service.admin#1` | `service/admin.py:43` | 只存高熵金鑰的 SHA-256 |
| `api/problem.py#1`（T-10） | `api/problem.py:74` | 錯誤 body 僅固定安全訊息 |
| `models.redaction#1` | `models/redaction.py:9` | threat-model 的防禦缺口判定不成立；driver URL 部分與確認項 M1 結論相反，以 M1 的執行期證據複核 |

## 4. 修復優先序

1. **P1（安全、資訊外洩）**：M4；M1 與 M6/L1。
2. **P2（可由設定或正常負載觸發）**：M7；M9；M2。
3. **P3（併發與升級正確性）**：M3、M11、M12、M5。
4. **P4（低影響）**：L2、L3。
5. **紀錄整理**：M8 改標 resolved；統一 H5 與 M10 的狀態。

16 件 open 紀錄扣除 M8 後為 15 件，合併同根因（M6+L1、M7 三件）後為 12 項工作。

## 5. 方法

- 目標清單：`.methodology/bug_hunt_targets.json`；掃描 44 個非測試原始檔。
- 5 個 lens：threat-model、correctness、concurrency、resilience、general。
- 各 finding 經驗證或反駁後記錄 `confirmed`、證據與 `resolution`。
- 本報告僅彙整 JSON；另對照 HEAD 原始碼查核 M8、M9、M10。未執行任何測試，resolved 狀態與 commit 依報告紀錄，未重新驗證。
