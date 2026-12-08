# WarrantRank API 診斷版 V3

不需上傳 CSV。此版本逐一呼叫 TWSE / TPEx 官方公開端點，顯示 HTTP 狀態、資料筆數、實際欄位名稱與前兩筆原始資料。

## 部署
- 覆蓋 GitHub 專案的 `app.py`
- 更新 `requirements.txt`
- Streamlit Cloud 主程式維持 `app.py`

此版本是用來確認官方 API 真實欄位的診斷版，不會把未驗證資料顯示成排序結果。
