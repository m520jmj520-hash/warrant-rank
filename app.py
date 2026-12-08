import streamlit as st
import requests
import pandas as pd
from datetime import datetime

st.set_page_config(page_title="WarrantRank 診斷版", page_icon="📈", layout="wide")
st.title("📈 WarrantRank｜資料來源診斷版")
st.caption("不需要上傳 CSV｜先確認官方 API 實際回傳欄位")

HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
URLS = {
    "上市權證基本資料": "https://openapi.twse.com.tw/v1/opendata/t187ap37_L",
    "上市每日行情": "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL",
    "上櫃權證收盤行情": "https://www.tpex.org.tw/openapi/v1/tpex_warrant_daily_quts",
    "上櫃權證發行資料": "https://www.tpex.org.tw/openapi/v1/tpex_warrant_issue",
}

def fetch(url):
    try:
        resp = requests.get(url, headers=HEADERS, timeout=25)
        content_type = resp.headers.get("Content-Type", "")
        try:
            payload = resp.json()
        except Exception:
            payload = resp.text[:1000]
        if isinstance(payload, dict):
            # TWSE 有些 API 以 fields/data 包裝
            rows = payload.get("data")
            if isinstance(rows, list):
                return {"ok": True, "status": resp.status_code, "rows": rows,
                        "keys": list(payload.keys()), "sample": rows[:2],
                        "note": "JSON object 包裝，已嘗試取出 data"}
            return {"ok": True, "status": resp.status_code, "rows": [],
                    "keys": list(payload.keys()), "sample": payload,
                    "note": "回傳 JSON object，沒有 data 陣列"}
        if isinstance(payload, list):
            return {"ok": True, "status": resp.status_code, "rows": payload,
                    "keys": list(payload[0].keys()) if payload and isinstance(payload[0], dict) else [],
                    "sample": payload[:2], "note": "JSON list"}
        return {"ok": False, "status": resp.status_code, "rows": [],
                "keys": [], "sample": str(payload)[:1000], "note": "非 JSON list/object"}
    except Exception as e:
        return {"ok": False, "status": None, "rows": [], "keys": [],
                "sample": "", "note": repr(e)}

if st.button("🔄 重新讀取官方資料", type="primary", use_container_width=True):
    st.cache_data.clear()
    st.rerun()

results = {}
with st.spinner("正在逐一測試四個官方端點…"):
    for name, url in URLS.items():
        results[name] = fetch(url)

st.caption("測試時間：" + datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

for name, result in results.items():
    with st.expander(name, expanded=True):
        a, b = st.columns(2)
        a.metric("HTTP 狀態", str(result["status"] or "連線失敗"))
        b.metric("資料筆數", f'{len(result["rows"]):,}')
        st.write("結果：", result["note"])
        st.write("欄位名稱：")
        st.code(", ".join(map(str, result["keys"])) or "沒有可辨識欄位")
        st.write("前兩筆原始資料：")
        st.json(result["sample"])

st.warning(
    "這個版本刻意先顯示官方 API 的真實回傳欄位，不會用示範資料假裝掃描成功。"
    "請把四個區塊展開後的畫面截圖傳回來，我就能依照實際欄位完成正式自動排序。"
)
st.caption("資料來源：TWSE OpenAPI、TPEx OpenAPI。")
