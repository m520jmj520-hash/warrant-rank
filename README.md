# WarrantRank Auto

自動向 TWSE / TPEx 官方公開端點抓取權證行情，不需要上傳 CSV。

## 本機執行
```bash
pip install -r requirements.txt
streamlit run app.py
```

## Streamlit Community Cloud
- Main file path: `app.py`
- Python dependencies: `requirements.txt`

## 篩選與排序
- 權證報價 > 0 且 <= 0.20 元
- 一張價格 = 權證報價 x 1,000
- 一張價格由低至高
- 同價時剩餘天數由長至短
- 買賣價差與成交量只顯示，不作為淘汰條件

## 資料限制
- 使用交易所公開資料，通常是最近交易日收盤資料，不保證盤中即時。
- 官方 API 欄位或存取政策變動時，可能需要更新欄位對應。
- 若來源無法取得或欄位無法辨識，介面會顯示狀態，不會用示範數據冒充真實行情。
- 上市與上櫃來源的欄位完整度可能不同。
