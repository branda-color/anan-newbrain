# 程式碼邊界判斷範例

以下為拆分、分層、測試入口、註解與防重機制的取捨示意（省略完整型別與依賴，並非固定專案模板）。

---

## 1. 簡單且連續的步驟，直接順著寫

```python
email = raw_email.strip().lower()
if not email:
    raise ValueError("請填寫電子郵件")
```

若只是這兩個連續步驟，不必拆成 `strip_email()`、`lowercase_email()`、`is_empty_email()`。待日後多個入口確實需要共用完整的信箱正規化與驗證規則時，再抽成具業務意義的函式。

---

## 2. 主入口可保留清楚流程，複雜業務規則才抽離

```python
async def upload_file(file):
    checked_file = await validate_upload_file(file)
    records = normalize_records(checked_file)
    batch_id = await save_batch(records)
    return {"batch_id": batch_id}
```

入口已清楚表達收件流程，不必只為了縮短行數再多包一層內容完全相同的 `UploadService.execute()`；上例各函式皆有實際責任，也不代表每一步都必須另開新檔。

反之，若入口內混入數十個分支處理複雜前置規則（如權限與配額檢查、生效期間判定、多條件資格審核），則可將該組規則抽成具明確業務意義的驗證函式（如 `validate_order_eligibility()`），讓主流程維持順讀。拆分的理由是「規則已形成獨立責任」，而非超過某個固定行數。

---

## 3. 保留測試除錯入口，底層共用正式實作

```python
@router.get("/debug/users/{user_id}", tags=["測試入口"])
async def debug_user_lookup(user_id: str):
    return await user_service.get_user_profile(user_id)
```

這類短入口具備「提供可直接呼叫的除錯介面」的實質用途，即使只有轉呼叫，也不是無意義包裝（嚴禁誤判為廢碼刪除）。正式流程與測試入口共用 `get_user_profile()`，不在測試入口另寫一套查詢邏輯；路由開放範圍則依專案環境與存取規範控管。

---

## 4. 名稱對齊實際資料，註解只寫外部限制

```python
# 不適合：查詢帳務資料，變數名稱卻沿用複製來的訂單檢查
check_order_status = await get_billing_profile(account_id)

# 適合：從名稱直接看出取得的資料內容
billing_profile = await get_billing_profile(account_id)

# 有價值的註解：第三方外部 API 契約要求選填欄位也必須保留 key，未填時需傳空字串而非 null
payload["externalRefId"] = external_ref_id or ""
```

外部契約變更時，註解與實作同步更新；不留「依照你剛說的補這一行」等對話殘留字眼。

---

## 5. 防護機制對應真實風險

- **單一規格不預留多型抽象**：目前僅有一種確定匯出格式或通道時，直接實作具體邏輯，不預建工廠模式（Factory）、策略模式（Strategy）或外掛系統。
- **防重機制保留合法重試空間**：去重（Deduplication）須同時釐清「部分失敗重送」與「人工修正後重新提交」如何放行，不以靜態唯一鍵把合法重試一併擋死。
- **副作用操作 Timeout 禁盲目自動 Retry**：外部寫入、建資源、扣款或寄信發生 Timeout 時狀態為「未知」；未確認冪等（Idempotency）或未先反查實際狀態前，不自動觸發重試，避免重複建立或重複交易。
