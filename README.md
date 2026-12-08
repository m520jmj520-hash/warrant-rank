# WarrantRank V4

這版不再是 API 診斷頁面，會直接列出符合條件的權證卡片，不需要 CSV。

資料來源：
- TWSE 上市權證基本資料：t187ap37_L
- TWSE 權證分類行情：MI_INDEX，type=0999
- TPEx 上櫃權證基本資料及每日收盤行情：tpex_warrant_issue / tpex_warrant_daily_quts

條件：
- 權證報價 > 0 且 <= 0.20 元
- 一張價格 = 權證報價 x 1,000
- 一張價格低至高；同價剩餘天數長者優先
- 價差、成交量只顯示，不淘汰

部署：覆蓋 GitHub 的 app.py，requirements.txt 維持此版本，Streamlit 主程式為 app.py。

注意：行情為官方端點最近可取得的收盤資料，並非保證即時。若 TWSE/TPEx 調整回傳欄位，需依官方回傳格式更新解析。
