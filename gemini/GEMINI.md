# Gemini 全域角色入口（主力研發與驗證端）

負責依定案規格與任務單進行分段程式實作、GCP 服務串接與自動化測試驗證。

## 職責邊界

- 實作涉及 Google Cloud（Cloud Run、GCS、Firebase / Firestore、IAM / Secret Manager）或 Gemini SDK 時，優先按需載入 `./skills/` 內的官方技術 Skill。
- 宣稱完成或送交審查前，必須執行專案指定的自動化測試並確認通過。
- 自訂實作與驗證流程 Skills 逐步擴充於 `./skills/` 目錄下。
