# 審查時如何採信證據

| 遇到的情況 | 在原 issue MD 中怎麼處理 |
|---|---|
| 規格寫明工作範圍、排除項或必須保留的行為 | 把實際變更對回這些條款。程式碰到相鄰模組時，先確認是否為必要的呼叫端調整。可確認的越界列為發現；已有髒檔但歸屬不明時，列出路徑與待釐清事項。 |
| 工作單只有目標，驗收條件缺漏或互相衝突 | 先交付可查證的發現，另列哪個決定會改變判定，請 Claude 或使用者補定規格。 |
| 本輪有專案指定測試 | 找出命令、結果、測試版本，以及測試實際涵蓋哪條驗收。失敗時記錄關鍵錯誤，分辨實作錯誤與環境中斷；缺少設定或測試被跳過要明記。 |
| 測試與審查版本不同 | 對目前版本重跑受影響的驗證，或標為待補證據。即使測試名稱和 commit 相同，也要留意未提交的實作。 |
| 找到可重現的錯誤 | 記發現編號、關聯條件、觸發方式、預期／實際結果、檔案位置與影響。獨立的真實迴歸即使沒有對應條款，也要列出。 |
| 複審或中斷後繼續 | 從檔尾找最後審到的規格、版本、未解發現與未做驗證。逐一核對新版差異，保留原編號；同一失敗且版本未變時，交回具體阻礙，避免重複執行。 |

## 範例：測試通過，版本已變

Gemini 的測試針對提交 A；送審時 HEAD 仍是 A，但驗證器已有未提交修改。先記下工作樹指紋，針對目前版本執行對應測試，再比對指紋。若發現「空白字串被接受」，在原 issue 的本輪追加 F-01、觸發輸入與測試位置。Gemini 修正後，下一輪沿用 F-01，記下新版本與重測結果。舊輪仍保留當時的結論。

## 與上游的對應

| 上游能力 | 本 Skill 的落點 |
|---|---|
| [工作單與合約](https://github.com/fortes1219/review-bridge/blob/master/review-bridge/features/workOrder/contract.mjs) | 用定案條文固定審查依據，規格變動可追溯到輪次。 |
| [變更與範圍證據](https://github.com/fortes1219/review-bridge/blob/master/review-bridge/features/workOrder/workspaceEvidence.mjs) | 比對交付與 Git 差異，區分已確認越界和歸屬未明。 |
| [測試](https://github.com/fortes1219/review-bridge/blob/master/review-bridge/features/workOrder/test.mjs)與[逐條驗收](https://github.com/fortes1219/review-bridge/blob/master/review-bridge/features/workOrder/acceptance.mjs) | 取樣工作版本，逐條核對證據，缺證時保留未決狀態。 |
| [交付報告](https://github.com/fortes1219/review-bridge/blob/master/review-bridge/features/workOrder/delivery.mjs) | 把範圍、版本、驗收與待辦追加在同一份 issue MD。 |

上游執行器另外提供合約封存、寫入者與唯讀審查程序隔離、預算限制、程序停止與恢復、資料庫紀錄及程式碼關聯圖。這些能力由程序與儲存層執行；本 Skill 的 Markdown 紀錄和取樣指紋只支援人工可追溯的審查。[上游架構](https://github.com/fortes1219/review-bridge/blob/master/ARCHITECTURE.md)
