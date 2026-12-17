# HR ✕ 管理新知

每日 **06:00（台灣時間）** 由 **Power Automate 排程**觸發，自動抓取 HBR、Josh Bersin、McKinsey、經理人 等來源，生成一封**學習型「HR ✕ 管理新知」**（380–460 字，涵蓋人資專業與管理／領導能力），透過 **Power Automate** 發送至 Microsoft Teams **私訊**。

> 晨間推播機器人已獨立至 [teams-morning-bot](https://github.com/gotodye/teams-morning-bot)。

## 功能

- 抓取全球 HR / 管理 / 領導力媒體 RSS（近 48 小時），跨來源平衡選文避免單一來源洗版
- AI 生成學習型新知（📈 今日新知 / 💡 為什麼重要 / 🎯 帶走的重點，預設 Gemini）
- 每日「角度輪替」＋ 18 題題庫（14 天內不重複），降低內容重複感
- 週五特別版輪替（框架日 / 自我檢核 / 選書）打破每日同一骨架
- 透過 Power Automate Adaptive Card 發送至指定收件人
- **Power Automate 06:00 準時觸發**（不依賴 GitHub cron）
- GitHub Actions 手動觸發仍可用

## 專案結構

```
teams-hr-newsletter/
├── hr_main.py                 # 主程式（生成 + 發送）
├── hr_newsletter.py           # 新知內文 AI 生成（題庫 / prompt / 案例解析）
├── hr_sources.py              # RSS 來源抓取
├── send_hr_test_now.py        # 立即測試發送
├── docs/hr_teams_dm_setup.md      # Power Automate 私訊設定
├── docs/hr_pa_scheduler_setup.md # 06:00 排程觸發 GitHub
└── .github/workflows/hr_newsletter.yml
```

## 快速開始

### 1. Power Automate 設定

- **發送私訊**：[`docs/hr_teams_dm_setup.md`](docs/hr_teams_dm_setup.md)（`HR Newsletter Test to Me`）
- **每日 06:00 排程**：[`docs/hr_pa_scheduler_setup.md`](docs/hr_pa_scheduler_setup.md)（`HR Newsletter Scheduler 06:00`）

### 2. 本機設定

```powershell
cd C:\Users\Angus\Projects\teams-hr-newsletter
copy .env.example .env
notepad .env
pip install -r requirements.txt
```

### 3. 測試

```powershell
# Webhook 連線測試（不需 AI）
.\test_hr_webhook.bat

# 發送範例快報
.\send_hr_test_now.bat

# 預覽（不發送 Teams）
.\preview_hr.bat

# 完整 AI 生成 + 發送
python hr_main.py
```

## GitHub Actions

在 GitHub repo → **Settings** → **Secrets** 設定：

| Secret | 說明 |
|---|---|
| `HR_TEAMS_WEBHOOK_URL` | Power Automate HTTP POST URL（含 `sig=`） |
| `HR_TEAMS_WEBHOOK_URL_EXTRA` | 第二位收件人獨立流程 URL（選填） |
| `OPENAI_API_KEY` | AI 生成（或改用 `GEMINI_API_KEY`） |

Workflow 會在 secret 未設定或誤用頻道 webhook 時**直接失敗**，避免誤發到 HK-ALL 等群組。

**排程**：由 Power Automate 每天 **06:00（台灣時間）** 觸發 `repository_dispatch`（見 `docs/hr_pa_scheduler_setup.md`）。GitHub **無 cron**。

## 多位收件人

**推薦**：單一 Power Automate 流程 + 平行分支（Angus + Winnie），詳見 `docs/hr_teams_dm_setup.md`。

**備選**：複製流程，設定 `HR_TEAMS_WEBHOOK_URL_EXTRA`。

## 授權

MIT License
