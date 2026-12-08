import streamlit as st
import pandas as pd
import requests
from datetime import datetime
import re

st.set_page_config(page_title="WarrantRank 權證排序器", page_icon="📈", layout="wide")
st.title("📈 WarrantRank 權證智慧排序器")
st.caption("直接列出權證｜免 CSV｜上市＋上櫃")

MAX_PRICE = 0.20
LOT = 1000
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}

def get_json(url, params=None):
    try:
        r = requests.get(url, params=params, headers=HEADERS, timeout=30)
        r.raise_for_status()
        return r.json(), None
    except Exception as e:
        return None, str(e)

def as_num(x):
    if x is None:
        return None
    s = str(x).replace(",", "").strip()
    if s in ("", "-", "--", "X", "nan", "None"):
        return None
    try:
        return float(s)
    except Exception:
        return None

def roc_date(x):
    if x is None:
        return pd.NaT
    s = str(x).strip()
    digits = re.sub(r"\D", "", s)
    try:
        if len(digits) == 7:  # 民國 YYYMMDD
            return pd.to_datetime(f"{int(digits[:3])+1911}{digits[3:]}", format="%Y%m%d")
        if len(digits) == 8:
            return pd.to_datetime(digits, format="%Y%m%d")
        return pd.to_datetime(s, errors="coerce")
    except Exception:
        return pd.NaT

def getv(row, *names):
    for n in names:
        if n in row and row[n] not in (None, ""):
            return row[n]
    return None

def twse_basic():
    data, err = get_json("https://openapi.twse.com.tw/v1/opendata/t187ap37_L")
    if not isinstance(data, list):
        return pd.DataFrame(), f"上市權證基本資料讀取失敗：{err or '回傳格式非 list'}"
    rows = []
    for x in data:
        code = str(getv(x, "權證代號") or "").strip()
        name = str(getv(x, "權證簡稱") or "").strip()
        if not code or not name:
            continue
        rows.append({
            "市場": "上市",
            "代號": code,
            "名稱": name,
            "權證類型": getv(x, "權證類型"),
            "標的": getv(x, "標的證券/指數"),
            "到期日": roc_date(getv(x, "最後交易日")),
        })
    return pd.DataFrame(rows), f"上市基本資料 {len(rows):,} 檔"

def twse_quotes():
    # TWSE MI_INDEX 的 0999 分類為認購(售)權證行情
    date = datetime.now().strftime("%Y%m%d")
    url = "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX"
    payload, err = get_json(url, {"date": date, "type": "0999", "response": "json"})
    if not isinstance(payload, dict):
        return pd.DataFrame(), f"上市權證行情讀取失敗：{err or '非 JSON object'}"

    tables = payload.get("tables", [])
    out = []
    for table in tables:
        fields = table.get("fields", [])
        data = table.get("data", [])
        if not fields or not data:
            continue
        df = pd.DataFrame(data, columns=fields)
        code_col = next((c for c in ["證券代號", "權證代號", "代號"] if c in df.columns), None)
        if not code_col:
            continue
        for _, r in df.iterrows():
            code = str(r.get(code_col, "")).strip()
            if not code:
                continue
            out.append({
                "代號": code,
                "權證報價": as_num(getv(r, "收盤價", "成交價")),
                "買價": as_num(getv(r, "最後揭示買價", "最後買價")),
                "賣價": as_num(getv(r, "最後揭示賣價", "最後賣價")),
                "成交量": as_num(getv(r, "成交股數", "成交數量")),
            })
    if not out:
        # 部分回傳格式可能使用 data/data9 欄位
        for key, value in payload.items():
            if isinstance(value, list) and value and isinstance(value[0], dict):
                for r in value:
                    code = str(getv(r, "證券代號", "權證代號", "代號") or "").strip()
                    if code:
                        out.append({
                            "代號": code,
                            "權證報價": as_num(getv(r, "收盤價", "成交價")),
                            "買價": as_num(getv(r, "最後揭示買價", "最後買價")),
                            "賣價": as_num(getv(r, "最後揭示賣價", "最後賣價")),
                            "成交量": as_num(getv(r, "成交股數", "成交數量")),
                        })
    return pd.DataFrame(out), f"上市權證行情 {len(out):,} 筆；日期 {payload.get('date', date)}"

def tpex_data(endpoint):
    data, err = get_json(f"https://www.tpex.org.tw/openapi/v1/{endpoint}")
    if isinstance(data, dict) and isinstance(data.get("data"), list):
        data = data["data"]
    if not isinstance(data, list):
        return [], err or "回傳格式非 list"
    return data, None

def tpex_all():
    basic, e1 = tpex_data("tpex_warrant_issue")
    if not basic:
        basic, e1 = tpex_data("mopsfin_t187ap37_O")
    quotes, e2 = tpex_data("tpex_warrant_daily_quts")

    bmap = {}
    for x in basic:
        code = str(getv(x, "權證代號", "代號", "證券代號") or "").strip()
        if code:
            bmap[code] = x

    rows = []
    for q in quotes:
        code = str(getv(q, "代號", "權證代號", "證券代號") or "").strip()
        if not code:
            continue
        b = bmap.get(code, {})
        rows.append({
            "市場": "上櫃",
            "代號": code,
            "名稱": getv(q, "名稱", "權證名稱") or getv(b, "權證名稱", "權證簡稱", "名稱") or "",
            "權證類型": getv(b, "權證類型", "權證型態"),
            "標的": getv(b, "標的證券/指數", "標的名稱", "標的"),
            "到期日": roc_date(getv(b, "最後交易日", "到期日") or getv(q, "最後交易日", "到期日")),
            "權證報價": as_num(getv(q, "收市價", "收盤價", "收盤", "成交價")),
            "買價": as_num(getv(q, "最後買價", "買價", "最佳買價")),
            "賣價": as_num(getv(q, "最後賣價", "賣價", "最佳賣價")),
            "成交量": as_num(getv(q, "成交量", "成交股數", "成交數量")),
        })
    return rows, f"上櫃基本資料 {len(basic):,} 筆；行情 {len(quotes):,} 筆" if not e2 else f"上櫃行情讀取失敗：{e2}"

def build():
    listed, s1 = twse_basic()
    listed_q, s2 = twse_quotes()
    otc_rows, s3 = tpex_all()

    if not listed.empty and not listed_q.empty:
        listed = listed.merge(listed_q, on="代號", how="left")
    elif not listed.empty:
        for c in ["權證報價", "買價", "賣價", "成交量"]:
            listed[c] = None

    otc = pd.DataFrame(otc_rows)
    if otc.empty:
        otc = pd.DataFrame(columns=["市場","代號","名稱","權證類型","標的","到期日","權證報價","買價","賣價","成交量"])

    all_df = pd.concat([listed, otc], ignore_index=True)
    if all_df.empty:
        return all_df, [s1, s2, s3]

    all_df["到期日"] = pd.to_datetime(all_df["到期日"], errors="coerce")
    all_df["權證報價"] = pd.to_numeric(all_df["權證報價"], errors="coerce")
    all_df["一張價格"] = all_df["權證報價"] * LOT
    all_df["剩餘天數"] = (all_df["到期日"] - pd.Timestamp.now().normalize()).dt.days
    all_df["買賣價差"] = pd.to_numeric(all_df["賣價"], errors="coerce") - pd.to_numeric(all_df["買價"], errors="coerce")

    # 僅以報價與到期日作為基本可排序條件；價差、成交量不淘汰
    valid = all_df[
        all_df["代號"].notna()
        & all_df["名稱"].fillna("").ne("")
        & all_df["權證報價"].gt(0)
        & all_df["權證報價"].le(MAX_PRICE)
        & all_df["剩餘天數"].ge(0)
    ].copy()
    valid = valid.drop_duplicates(["市場", "代號"])
    valid = valid.sort_values(["一張價格", "剩餘天數"], ascending=[True, False]).reset_index(drop=True)
    valid.insert(0, "排名", range(1, len(valid)+1))
    return valid, [s1, s2, s3]

if st.button("🔄 重新掃描權證", type="primary", use_container_width=True):
    st.rerun()

with st.spinner("正在取得上市、上櫃權證基本資料與行情…"):
    result, source_status = build()

with st.expander("資料來源狀態"):
    for line in source_status:
        st.write("• " + line)

st.caption("掃描時間：" + datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

if result.empty:
    st.error(
        "目前沒有成功合併出符合條件的權證報價。"
        "請注意：這不代表市場沒有符合條件的權證；可能是行情端點尚未回傳或官方欄位變更。"
    )
else:
    st.success(f"找到 {len(result):,} 檔符合條件的權證")
    st.caption("以下為官方來源最近可取得的行情，通常是最近交易日收盤資料，並非盤中即時報價。")
    for _, r in result.iterrows():
        with st.container(border=True):
            h1, h2 = st.columns([3,1])
            h1.markdown(f"**#{int(r['排名'])}　{r['代號']}　{r['名稱']}**")
            h2.markdown(f"**{r['市場']}**")
            a,b,c = st.columns(3)
            a.metric("股價（權證報價）", f"{r['權證報價']:.3f} 元")
            b.metric("一張", f"{r['一張價格']:,.0f} 元")
            c.metric("剩餘天數", f"{int(r['剩餘天數'])} 天")
            expiry = r["到期日"].strftime("%Y-%m-%d") if pd.notna(r["到期日"]) else "—"
            bid = f"{r['買價']:.3f}" if pd.notna(r["買價"]) else "—"
            ask = f"{r['賣價']:.3f}" if pd.notna(r["賣價"]) else "—"
            spread = f"{r['買賣價差']:.3f}" if pd.notna(r["買賣價差"]) else "—"
            volume = f"{r['成交量']:,.0f}" if pd.notna(r["成交量"]) else "—"
            st.caption(f"到期日：{expiry}｜買價：{bid}｜賣價：{ask}｜價差：{spread}｜成交量：{volume}")
    csv = result.to_csv(index=False).encode("utf-8-sig")
    st.download_button("下載排序結果", csv, "warrant_ranking.csv", "text/csv")

st.divider()
st.caption("篩選：權證報價 ≤ 0.20 元；一張價格＝報價 × 1,000。排序：一張價格低至高，同價剩餘天數長者優先。價差與成交量只顯示、不淘汰。")
