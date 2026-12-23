# anan-newbrain 使用說明

三家各做一件事，靠業務專案裡的同一份 issue 檔交接。三家不會互相呼叫，**每次交棒都由你轉交**。

| 角色 | 做什麼 | 寫在 issue 檔的哪裡 |
|---|---|---|
| Claude | 跟你對焦需求、寫規格與驗收條件（`AC-XX`）、整理待決問題（`Q-XX`）給你拍板 | `### Claude 規格｜第 N 版` |
| Gemini | 照規格實作、跑測試、記下受測版本 | `### Gemini 交付｜第 N 輪` |
| Codex | 比對版本、逐條審查，問題編為 `F-XX` | `### Codex 審查｜第 N 輪` |

---

## 一、每台電腦做一次

### 1. 確認 Python

在新開的 PowerShell 執行：

```powershell
python --version
```

- 有印出版本（3.10 以上）就好。
- **什麼都沒印**：抓到的是 Windows 商店的空殼。到「設定 → 應用程式 → 進階應用程式設定 → 應用程式執行別名」，關掉 `python.exe` 和 `python3.exe` 兩個，重開 PowerShell 再試。或者，下面所有指令的 `python` 都改成 `py`。

### 2. 取得 anan-newbrain

```powershell
git clone https://github.com/branda-color/anan-newbrain.git "$HOME\anan-newbrain"
```

之後規則有更新，在這個資料夾 `git pull` 即可。下文用 `<ANAN>` 代表這個路徑（家裡是 `C:\Users\User\anan-newbrain`）。

### 3. 掛載（流程測順之後再做）

Codex 自動審查的共用設定在 [codex/config.toml](codex/config.toml)。在執行 Codex 的環境中，將它複製到使用者家目錄的 `.codex/config.toml`（WSL 使用 Linux 家目錄）。若已有設定檔，只在第一個 `[...]` 區段之前新增或更新 `approvals_reviewer = "auto_review"`。重開 Codex 後，符合條件的命令會交由自動審查。

測試期間**不用掛載**，照第三節的開場白直接指定檔案路徑即可。確定要長期使用時，再把各家的 Skill 用資料夾捷徑（Junction）連過去，不需要系統管理員權限：

```powershell
New-Item -ItemType Directory -Force "$HOME\.claude\skills", "$HOME\.codex\skills", "$HOME\.gemini\skills"
```

```powershell
New-Item -ItemType Junction -Path "$HOME\.claude\skills\anan-spec" -Target "$HOME\anan-newbrain\claude\skills\anan-spec"
```

```powershell
New-Item -ItemType Junction -Path "$HOME\.codex\skills\anan-review" -Target "$HOME\anan-newbrain\codex\skills\anan-review"
New-Item -ItemType Junction -Path "$HOME\.codex\skills\anan-audit" -Target "$HOME\anan-newbrain\codex\skills\anan-audit"
```

```powershell
# 全域一起掛載 anan-dev 與 6 個 Google 技術 Skills（GEMINI.md 已規定僅在用到 GCP／Gemini SDK 時才載入）
Get-ChildItem "$HOME\anan-newbrain\gemini\skills" -Directory | ForEach-Object {
  New-Item -ItemType Junction -Path "$HOME\.gemini\skills\$($_.Name)" -Target $_.FullName
}
```

入口檔不要用捷徑蓋掉，原本已有內容的話會被覆蓋：

- `~/.claude/CLAUDE.md`：**不要引用** `<ANAN>/claude/CLAUDE.md`。Claude 平常還會做其他工作，規格端的「不改業務程式碼」只在走 issue 流程時適用；需要 Claude 開單或裁決時，照第三節的開場白請它先讀。
- `~/.gemini/GEMINI.md`：同樣加一行 `@` 引用 `<ANAN>/gemini/GEMINI.md`。
- `~/.codex/AGENTS.md`：沒有這個檔就直接複製 `<ANAN>\codex\AGENTS.md` 過去；已經有的話，把內容貼到最後。複製的檔案不會跟著 `git pull` 更新，規則改了要重新複製。

若要在 Antigravity（G 家）啟用防護（`anan-token-guard` 限制 `view_file`／`read_file` 超過 200 行全讀與長對話步數提醒；`wsl-cmd-guard` 防呆 WSL 執行 `*.exe`／`docker` 漏關 stdin 或未設 timeout），直接將 `<ANAN>/gemini/hooks.json` 與 `<ANAN>/gemini/hooks` 掛進 `~/.gemini/config/` 即可（`hooks.json` 內已改用 `./hooks/...` 相對路徑，不需手動替換 `<ANAN>`）。想暫時關閉某組時，在對應區段內加上 `"enabled": false`。

#### 工具裝在 WSL 時

`agy`、`codex`、`claude` 若在 WSL 內執行，讀的是 WSL 家目錄（`/home/<帳號>/`），不是 Windows 的 `C:\Users\<帳號>\`，上面的 PowerShell 掛載對它們無效，改在 WSL 執行以下步驟。repo 可以留在 Windows 端（`/mnt/c/...`），symlink 會跟著 `git pull` 更新；repo 搬家或改名後要重建。

```bash
ANAN=/mnt/c/Users/<帳號>/Documents/anan-newbrain
mkdir -p ~/.gemini/skills ~/.gemini/config ~/.codex/skills ~/.claude/skills
for d in "$ANAN"/gemini/skills/*/; do ln -s "${d%/}" ~/.gemini/skills/; done
ln -s "$ANAN/codex/skills/anan-review" "$ANAN/codex/skills/anan-audit" ~/.codex/skills/
ln -s "$ANAN/claude/skills/anan-spec" ~/.claude/skills/
ln -s "$ANAN/gemini/hooks.json" "$ANAN/gemini/hooks" ~/.gemini/config/
# WSL 沒有 python 指令、又無 sudo 時，在使用者目錄建立連結（~/.local/bin 需在 PATH 內）
ln -s /usr/bin/python3 ~/.local/bin/python
```

入口檔一樣不要整份蓋掉，各家原本的人設與規範要保留：

- `~/.gemini/GEMINI.md`：Antigravity 的引用語法是 `@[標籤](路徑)`，每個規則檔展開後上限 24KB。把原有人設與本 repo 規則並列引用，例如：
  `@[人設](/mnt/c/Users/<帳號>/.gemini/config/rules/persona.md)` 與 `@[anan Gemini 規則](<ANAN>/gemini/GEMINI.md)`。
- `~/.gemini/config/hooks.json` 與 `~/.gemini/config/hooks`：已在上方以 symlink 直接掛載 `<ANAN>/gemini/hooks.json` 與 `<ANAN>/gemini/hooks/`。重開 `agy` 後，`~/.gemini/antigravity-cli/cli.log` 的 `loaded N named hooks from N hooks.json file(s)` 數字比掛載前多 1 即生效（已裝的 plugin 也會帶 hooks.json，數字不一定是 1）。
- `~/.codex/AGENTS.md`：Codex 不支援引用，把原有規範與 `<ANAN>/codex/AGENTS.md` 依序合併成一份；規則更新後要重新合併。
- `~/.claude/CLAUDE.md`：不動，理由同上。

取樣比對 `content_sha256` 與排除範圍，HEAD 另供追溯。只暫存或提交相同內容不會改變內容指紋。三方取樣都要在同一環境（同為 WSL）執行 `work_version.py`，指紋才會一致。

掛完後各開一次工具，問它「你有哪些 Skill／讀到哪些全域規則」確認有載入；各家工具改版可能調整讀取位置，以當下實際結果為準。

---

## 二、每個業務專案做一次

1. **issue 放在 `docs/issues/process/`**，結案後移到 `docs/issues/done/`；檔名 `YYYY-MM-DD-NN-功能短名.md`（`NN` 是當天的兩位數執行順序，從 01 起；功能短名英文小寫加連字號），跟程式碼一起進 Git。第一次開單時 Claude 會建立。
2. **測試產生的檔案要被 `.gitignore` 排除**（覆蓋率報告、快取、暫存資料庫等）。沒排除的話，Gemini 測試前後的指紋永遠對不上。
3. **流程腳本一律在主機上跑，不要放進容器**。專案自己的測試可以照原本習慣在容器裡跑；但 `work_version.py` 取樣必須三次都在同一個環境，主機與容器的 git 對換行的看法不同，指紋會對不上。

---

## 三、每張單怎麼走

三家都在**業務專案根目錄**開。下面的開場白是「未掛載」版本；掛載後可以省略「先讀…」那段。

每家交棒時會在該輪段落最後寫 `- 下一棒開場白：…`。看板詳情最上方顯示「下一棒／貼給誰」與「複製開場白」，複製後貼到對應工具的對話即可；舊工單未附這欄時，看板依目前流程產生基本開場白，不呼叫模型。更新看板腳本後，需重啟原本的看板伺服器再重新整理頁面。

### 步驟 1：Claude 開單

> 先讀 `<ANAN>\claude\CLAUDE.md` 和 `<ANAN>\claude\skills\anan-spec\SKILL.md`。我要開一張單：<需求描述>

Claude 會問清楚目標、範圍、錯誤邊界，再寫出 issue 檔。交棒一律先是「待使用者定案」；討論期間 Claude 直接重寫規格，不另加版本段。

### 步驟 2：你拍板

跟 Claude 討論阻擋的 `Q-XX`，你決定後 Claude 直接改寫規格。整份看完、沒有問題時，跟 Claude 說「可以交棒」，Claude 會：

1. 把交棒改成「交 Gemini 實作」。
2. 開這張單的分支（如 `branda_<功能短名>`），只提交這份 md（`spec: <功能短名>`）。
3. 回報分支名稱與給 Gemini 的開場白。

工作區有其他未提交的改動時，Claude 會先停下來問你。

### 步驟 3：Gemini 實作

> 先讀 `<ANAN>\gemini\GEMINI.md` 和 `<ANAN>\gemini\skills\anan-dev\SKILL.md`。用工單交付模式，依 `docs/issues/process/<檔名>.md` 實作。

完成後檢查交付段有沒有：交棒欄、測前與測後兩筆 `work_version.py` 輸出、逐條 AC 的交付表、實際跑過的測試命令與結果。Gemini 會在同一分支提交程式與交付段（`feat: …`）。

### 步驟 4：Codex 審查

> 先讀 `<ANAN>\codex\AGENTS.md` 和 `<ANAN>\codex\skills\anan-review\SKILL.md`。審查 `docs/issues/process/<檔名>.md` 最新一輪的 Gemini 交付。

完成後檢查審查段有沒有：交棒欄、整體結論、三筆指紋比對結果、逐條判定表，以及每個 `F-XX` 都在表格裡佔一列。Codex 只提交審查段（`review: …`）。

### 步驟 5：看結論決定下一步

| Codex 整體結論 | 你接著做 |
|---|---|
| 需修正 | 回 Claude 分流：「分流 `docs/issues/process/<檔名>.md` 最新一輪審查的 F-XX」 |
| 待補證據 | 同上，回 Claude 分流，決定交 Gemini 補測或請 Codex 重跑 |
| 通過 | 結案，見步驟 6 |

**退件不直接交 Gemini。** Claude 會逐條查證 F-XX，在 issue 檔寫「退件分流」，每條附是否成立、選項（交 Gemini 修正／撤回／改規格）與建議，看板詳情也會顯示。你選完後 Claude 寫裁決：

- 有任何一條要修：交棒「交 Gemini 實作」，回 Gemini：「處理 `docs/issues/process/<檔名>.md` 裁決維持的 F-XX」。
- 全部撤回：Claude 確認 Codex 審查後程式沒被動過，就寫「結案（使用者裁決）」，不用再送 Codex。

Gemini 對某個 `F-XX` 有異議時，交付段的交棒會寫「待使用者裁決」。這時**不要送 Codex**，先回 Claude：「裁決 `docs/issues/process/<檔名>.md` 的 F-XX 爭議」。你決定維持或撤回後，Claude 會把交棒改成交給 Gemini 或 Codex。


### 步驟 6：結案歸檔

掃描顯示「結案」後，請 Claude 在該單分支把工單**原檔名**移到 `docs/issues/done/` 並提交（`close: …`），之後由你 push 並發 PR 合併：

```powershell
git mv docs/issues/process/<檔名>.md docs/issues/done/
```

- 只搬資料夾，不改檔名。
- 還沒結案的單不要搬；搬進 `done/` 的單不再追加內容，要調整就開新單，依賴欄引用 `done/` 裡的原檔。
- 掃描預設不列 `done/` 裡的單；要查舊單，掃描時加上 `--all`。
- 看板只顯示目前所在分支裡的單；要看某張單，先切到它的分支。

### Git 分工

| 誰 | 做什麼 |
|---|---|
| Claude | 交棒時開分支、提交規格；規格變更與結案時提交 md |
| Gemini | 提交程式、測試與交付段 |
| Codex | 提交審查段 |
| 你 | push、合併、發 PR，以及任何改寫或刪除歷史的操作 |

三方都只指定檔案提交，不用 `git add -A`。

---

## 四、不知道輪到誰：跑掃描

在業務專案根目錄：

```powershell
python "<ANAN>\claude\skills\anan-spec\scripts\issue_status.py"
```

輸出每張單目前輪到誰、每條 AC 的狀態，最後一行是**需要你處理的單**。腳本只讀不寫。

---

## 五、常見狀況

| 狀況 | 原因與處理 |
|---|---|
| 掃描出現「無法判讀」或「注意」 | 有段落格式跟規則不符（標題、交棒欄、表格第一欄）。直接打開 issue 看，請寫錯的那一家在下一段補正，不要回頭改舊段落 |
| Gemini 測前測後指紋不一致 | 測試產生了沒被忽略的檔案，或測試期間程式被改動。前者補 `.gitignore`，後者重測 |
| Codex 說指紋跟交付不符 | 先核對排除範圍與受測內容；舊版 `worktree_sha256` 無法和新版內容指紋互比。讓 Codex 對目前版本補測，或退回 Gemini 重交 |
| `python` 指令沒反應 | 見第一節第 1 點 |
| 在 WSL 看到大量檔案被改 | WSL 的 Git 沒讀 Windows 的 `core.autocrlf=true`，只差換行符號。在該專案執行 `git config core.autocrlf true` |
