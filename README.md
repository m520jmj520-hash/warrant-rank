# WarrantRank V5.3｜行情讀取修正版

本版修正 V5.2 的關鍵錯誤：行情逐列讀取時，Pandas Series 被 getv() 當成非 dict 而全部讀成空值。現在同時支援 dict 與 pandas.Series。

篩選條件維持：權證報價 ≤ 0.20 元、剩餘天數至少 61 天、認購＋認售。

部署：將 app.py、requirements.txt、README.md 上傳並覆蓋 GitHub 專案中的同名檔案，等待 Streamlit Cloud 重新部署後重新掃描。

注意：此版修正程式邏輯，尚未在你的 Streamlit Cloud 環境完成線上驗證。
