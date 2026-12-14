# anan-newbrain

跨三家（Claude ／ Gemini ／ Codex）底層全域分工開發框架。將「需求發想與規格」、「程式實作與雲端整合」、「獨立品質審查」拆給三個不同環境各司其職，統一掛載於系統家目錄（User Scope），讓所有業務專案保持乾淨、零重複設定檔。

## 設計原則

- **底層全域共用**：規則與 Skill 統一收在系統底層（`~/.claude`、`~/.gemini`、`~/.codex`），裝一次全專案繼承，不汙染個別業務專案目錄
- **異質專職分工**：依各家強項切分職責，補丁與技術 Skill 各自隔離，不把無關細節塞進同一個 Context
- **榫卯式組合**：流程紀律 Skill 與領域技術 Skill（如 Google 官方 GCP Skills）分離管理，按需觸發
- **全正體中文**：自訂流程規範與交接產出統一使用正體中文與台灣技術術語

## 三方分工架構

| 環境端點 | 底層掛載位置 | 核心職責 | 掛載內容 |
|---|---|---|---|
| **Claude** | `~/.claude/skills/` | 需求探索、產品發想、規格撰寫、定義驗收標準 | `anan-spec` 開單與規格變更 Skill；`claude/CLAUDE.md` 不掛全域，走流程時才指定讀取 |
| **G 家（Gemini）** | `~/.gemini/` | 依規格分段寫 Code、串接 GCP 服務、執行本地測試驗證 | `gemini/GEMINI.md` ＋ 實作驗證 Skills ＋ **6 大 Google 官方技術 Skills** |
| **Codex** | `~/.codex/` | 獨立審查 Git Diff、對照規格挑出邏輯／邊界／資安問題 | `codex/AGENTS.md` ＋ 審查類 Skills |

## 目錄結構

```text
anan-newbrain/
├── claude/                              # 規格與發想端（對應 ~/.claude/）
│   ├── CLAUDE.md
│   └── skills/
│       └── anan-spec/                   # 共用 issue MD 開單、規格變更與逐條 AC 進度掃描
├── gemini/                              # 主力實作端（對應 ~/.gemini/）
│   ├── GEMINI.md
│   └── skills/                          # 主力實作交付 Skill + 6 大 Google 官方技術 Skills
│       ├── anan-dev/                    # 垂直分層開發紀律、共用 issue MD 交付與複審閉環
│       ├── cloud-run-basics/
│       ├── google-cloud-storage-basics/
│       ├── firebase-basics/
│       ├── firebase-firestore/
│       ├── google-cloud-recipe-auth/
│       ├── gemini-api-dev/
│       └── THIRD_PARTY_NOTICES.md
└── codex/                               # 獨立審查端（對應 ~/.codex/）
    ├── AGENTS.md
    └── skills/
        ├── anan-review/                 # 逐條驗收，審查與複審寫回原 issue MD
        └── anan-audit/                  # 階段性全專案唯讀體檢（Bug、資安、負載、冗碼排序）
```

## 共用 Issue 協作流程

實際操作步驟與各家開場白見 [使用說明](USAGE.md)。

三方以業務專案內 `docs/issues/` 為唯一交接紀錄（進行中放在 `process/`，審查通過結案後移入 `done/`），各自只在檔尾追加自己的段落：

1. **Claude 規格**：與使用者對焦後在 `docs/issues/process/` 開單，開頭附白話懶人包與流程圖，驗收條件編為 `AC-XX`、待決問題編為 `Q-XX`；交棒先為「待使用者定案」，使用者確認後才改為「交 Gemini 實作」，並開該單分支、提交規格。
2. **Gemini 交付**：使用者定案、交棒改為「交 Gemini 實作」後在該單分支領單，測試前後各以 `work_version.py --exclude docs/issues` 取樣一次，兩次一致才記為受測版本，再追加交付紀錄；對審查發現有異議時交棒寫「待使用者裁決」。
3. **Codex 審查**：先以同一指令取樣，與 Gemini 的測前、測後樣本三方比對，再逐條判定 `AC-XX`，問題編為 `F-XX`；需修正或待補證據時交棒「待 Claude 分流」，由 Claude 逐條查證 F-XX、使用者拍板後再交 Gemini 或結案；結案後由 Claude 在分支上移進 `done/`，使用者 push 並合併。三方各自只提交自己的檔案，push 與合併一律由使用者執行。

目前輪到誰、每條 AC 的狀態，由 `anan-spec` 的唯讀腳本從各段落推算，不另外維護狀態檔，也不會在業務專案內產生任何 HTML：

```bash
python claude/skills/anan-spec/scripts/issue_status.py <業務專案>/docs/issues            # 預設掃描 process/
python claude/skills/anan-spec/scripts/issue_status.py <業務專案>/docs/issues --all      # 一併列出 done/
python claude/skills/anan-spec/scripts/issue_status.py <業務專案> --debt                 # 掃描 shortcut: 技術債標記
python claude/skills/anan-spec/scripts/issue_status.py <業務專案>/docs/issues --serve    # 開啟本機零 Token 視覺化看板
```

## 已整合之 Google 官方技術 Skills（`gemini/skills/`）

針對全套 GCP 後端與雲端部署場景，預先收錄以下 6 個官方模組：

| Skill 名稱 | 來源儲存庫 | 涵蓋範圍 |
|---|---|---|
| `cloud-run-basics` | `google/skills` | Cloud Run 容器部署、Concurrency、環境變數與網路設定 |
| `google-cloud-storage-basics` | `google/skills` | GCS 儲存桶架構、物件讀寫與權限控管 |
| `firebase-basics` | `google/skills` | Firebase 專案初始化、CLI 與本地 Emulator 環境配置 |
| `firebase-firestore` | `firebase/agent-skills` | Firestore 資料建模、複合索引、Transaction 與 Python / Web SDK 規範 |
| `google-cloud-recipe-auth` | `google/skills` | GCP IAM 認證授權、ADC 與 Service Account 最小權限原則 |
| `gemini-api-dev` | `google-gemini/gemini-skills` | 新版 `google-genai` SDK 串接與結構化輸出規範 |

## 底層掛載概念

將本專案 Clone 至本機後，可透過軟連結（Symlink）將三個目錄內的入口檔與 `skills/` 分別對應至系統家目錄：

- `claude/skills/*` → `~/.claude/skills/`（`claude/CLAUDE.md` 不掛載，需要時由使用者指定讀取）
- `gemini/*` → `~/.gemini/`
- `codex/*` → `~/.codex/`

若家目錄已有同名入口檔（如既有的 `~/.claude/CLAUDE.md`），改為合併內容或在原檔引用，避免軟連結覆蓋原有設定。

掛載完成後，在任何業務專案資料夾啟動對應工具，即自動套用各自的角色規範與技術模組。

## 授權

Codex 的 [anan-review](codex/skills/anan-review/SKILL.md) 參考 fortes1219 的獨立審查與驗收證據設計，依本專案的共用 issue MD 流程獨立撰寫。[Review Bridge](https://github.com/fortes1219/review-bridge) · [上游 MIT 授權](https://github.com/fortes1219/review-bridge/blob/master/LICENSE)

MIT License（詳見 [LICENSE](LICENSE)）。

設計精神來自阿童的 [tsunu-superpowers](https://github.com/Tsun-u/tsunu-superpowers)（MIT License；原設計精神 fork 自 [superpowers](https://github.com/obra/superpowers)），完全獨立實作。

`gemini/skills/` 內收錄之 Google 與 Firebase 官方技術模組採用 Apache License 2.0（詳見 [THIRD_PARTY_NOTICES.md](gemini/skills/THIRD_PARTY_NOTICES.md)）。
