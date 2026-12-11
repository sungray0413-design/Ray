# 每週程式管理與 YouTube 分析平台｜交接說明

> 標示 **【待補】** 的地方是我（Claude）不知道的細節，請交接前自己填寫。

## 1. 這是什麼

一個在本機執行的 Streamlit 網頁控制台，用來：

- 在網頁上按按鈕，執行散落在各資料夾的 Python 程式（日報、週報等）
- 即時看到程式的輸出，並在程式要你「確認後按 Enter」時，在網頁上按鈕繼續
- 下載 YouTube 後台數據，用 AI（ChatGPT / Claude / Gemini）分析

## 2. 怎麼啟動

1. 到專案資料夾（有 `app.py` 的那個）
2. 雙擊 **`啟動.bat`**
3. 瀏覽器會自動開啟；沒開的話手動輸入 `http://localhost:8501`
4. 要關閉：關掉黑色視窗

> `啟動.bat` 找不到虛擬環境時會用系統的 Python。虛擬環境位置在 bat 檔裡的 `set "PY=..."` 那一行，換電腦時要改。

## 3. 第一次在新電腦安裝

1. 安裝 Python 3.12，建立虛擬環境，並安裝套件：
   ```
   python -m venv .venv
   .venv\Scripts\python.exe -m pip install streamlit pandas
   .venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
   **【待補】** 整理出 `requirements.txt`（在目前可運作的環境執行 `pip freeze > requirements.txt`）。
2. 所有被執行的 `.py` 都用這個虛擬環境的 Python，所以它們需要的套件也都要裝在這裡。
3. 共用模組 `myfun` 的位置：**【待補】**（沒找到會出現 `No module named 'myfun'`）。
4. 路徑：程式根目錄預設是 `D:\詠聰離職交接程式`，設定在 `config/tasks.json` 的 `base_dir`。換磁碟代號或資料夾時只改這一行。

## 4. 任務清單

網頁上方有分頁：**每週任務**、**每日任務**、**YouTube 分析**、**執行紀錄**、**設定說明**。

### 每日任務（每天都要跑）

| 大標題 | 程式（依序） | 位置 |
|---|---|---|
| 每日競頻程式 | `YT_channel_daily_view_補洞`、`screenshot` | `daily_report\yt_daily_views\` |

- 做什麼：**【待補】**
- 建議執行時間：**【待補】**
- 跑完要檢查：**【待補】**

### 每週任務

| 星期 | 大標題 | 程式（依序） | 位置 |
|---|---|---|---|
| 星期一 | yt週報刊版 | `1_yt_weekreport_v5_1` → `2_yt_subscriber_v3` → `3_yt_weekreport_gs_v5` | `weekly_report\monday_report\` |

- 每一支做什麼：**【待補】**（1：　　　2：　　　3：　　　）
- 跑完每一支要檢查什麼：**【待補】**
- 這三支一定要照 1 → 2 → 3 的順序執行，前一支失敗就不要跑後一支。

## 5. 怎麼操作

1. 切到對應分頁，找到任務，每一支程式各有自己的「▶ 執行」按鈕。
   - 「▶ 全部執行」會依序跑完整個任務；某一支失敗或被停止，後面的會標示「略過」。
2. 執行中會看到轉圈圈、已執行秒數，以及程式的即時輸出。
3. **程式停下來等你確認時**：畫面會出現黃色提示。先看上面的輸出有沒有問題，沒問題再按輸入框右邊的 **「↵ 送出 Enter」**，程式才會繼續。
   - 如果程式要你輸入文字（例如日期），先在輸入框打字再按送出。
4. 想中途停掉就按「⏹ 停止」。
5. 執行中可以切換分頁或星期，程式不會中斷。

## 6. 新增或修改任務

編輯 `config/tasks.json`，格式如下：

```json
{
  "schedule_enabled": false,
  "base_dir": "D:\\詠聰離職交接程式",
  "tasks": [
    {
      "id": "weekly_report_mon",
      "name": "任務大標題",
      "description": "給人看的說明",
      "weekdays": ["星期一"],
      "scripts": [
        {"name": "程式一", "path": "weekly_report\\monday_report\\1_xxx.py"},
        {"name": "程式二", "path": "weekly_report\\monday_report\\2_xxx.py", "args": ["--full"], "timeout": 900}
      ]
    }
  ]
}
```

- `weekdays` 填 7 天（星期一～星期日）就會出現在「每日任務」；否則出現在「每週任務」的對應星期。
- `path` 可以寫相對 `base_dir` 的路徑，也可以寫完整路徑。
- `args`（命令列參數）、`timeout`（逾時秒數，預設 600）都是選填。
- JSON 裡的反斜線要寫成兩個 `\\`。改完存檔後，重新整理網頁即可。
- `schedule_enabled` 請保持 `false`。自動排程尚未配合新格式測試過。

## 7. 資料夾說明

```
D:\詠聰離職交接程式\
├─ daily_report\       每日程式（含 yt_daily_views）
├─ weekly_report\      每週程式（含 monday_report）
├─ monthly_report\     月報相關
├─ python\             其他 Python 專案（含 yt_video_reports）
├─ drissionpage\       瀏覽器自動化相關
└─ 排程\               排程相關
```

控制台本身（有 `app.py` 的資料夾）：

| 檔案 / 資料夾 | 用途 |
|---|---|
| `app.py` | 網頁主程式 |
| `script_tab.py` | 任務與程式的執行、即時輸出、送出 Enter |
| `yt_tab.py` | YouTube 分析分頁 |
| `core\` | 資料庫、YouTube API、AI 呼叫等共用程式 |
| `config\tasks.json` | 任務設定（最常需要修改） |
| `config\client_secret.json` | Google OAuth 用戶端檔案 |
| `config\yt_token.json` | Google 授權後自動產生的憑證 |
| `config\yt_channels.json` | 已登錄的 YouTube 頻道清單（自動產生） |
| `.streamlit\secrets.toml` | AI 服務的 API Key |
| `啟動.bat` | 雙擊啟動 |

## 8. 帳號、金鑰與憑證

| 項目 | 放哪裡 | 說明 |
|---|---|---|
| OpenAI / Anthropic / Gemini API Key | `.streamlit\secrets.toml` | 欄位名稱：`OPENAI_API_KEY`、`ANTHROPIC_API_KEY`、`GEMINI_API_KEY`。內容只能是半形英數字。修改後要重啟 Streamlit。API 要另外儲值，和 ChatGPT Plus / Claude Pro 訂閱是分開的。 |
| YouTube 後台授權 | `config\client_secret.json`、`config\yt_token.json` | 第一次使用時會開瀏覽器，請用有 YouTube 後台（內容管理員）權限的 Google 帳號登入。憑證過期或出錯時，刪除 `yt_token.json` 後重新授權。 |
| 其他程式用到的帳密、API | **【待補】** | 例如 Google Sheets、各平台登入 |

- **不要**把這些檔案上傳到公開的地方或寄給無關的人。
- YouTube Analytics 的數據通常有 2～3 天延遲，這是正常的。
- 帳號由誰持有、到期日、怎麼申請新的：**【待補】**

## 9. 常見問題

| 狀況 | 可能原因 / 處理 |
|---|---|
| 畫面標示「⚠️ 找不到這個檔案」 | `tasks.json` 的檔名或路徑寫錯，或檔案被搬走 |
| `No module named 'xxx'` | 套件沒裝在啟動用的那個虛擬環境，用該環境的 `python -m pip install xxx` |
| `No module named 'myfun'` | 共用模組找不到，見第 3 節 |
| 程式一直轉圈沒反應 | 看輸出最後一行是不是在等你確認；是的話按「↵ 送出 Enter」 |
| 顯示 `EOFError` | 程式要輸入但沒有收到輸入，請使用本平台的執行按鈕，不要在背景排程執行 |
| YouTube 授權失敗 | 刪除 `config\yt_token.json` 後重新授權 |
| AI 分析顯示額度不足 | 到該 AI 服務的 Billing 頁面儲值 |
| 瀏覽器沒有自動開啟 | 手動輸入 `http://localhost:8501` |
| 網頁打不開 | 確認黑色視窗還在；被關掉的話重新雙擊 `啟動.bat` |

## 10. 交接前檢查清單

- [ ] 在新環境雙擊 `啟動.bat` 能順利開啟
- [ ] 每一支程式至少完整跑過一次
- [ ] 第 3、4、8 節的【待補】都已填寫
- [ ] 已整理 `requirements.txt`
- [ ] 已確認帳號與金鑰的持有人，並更換成接手者的
- [ ] 接手者本人在他的電腦上實際操作過一次
