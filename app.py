import streamlit as st
import pandas as pd
import requests
import re
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor

st.set_page_config(page_title="WarrantRank 權證智慧排序器", page_icon="📈", layout="wide")

st.title("📈 WarrantRank 權證智慧排序器")
st.caption("自動掃描上市＋上櫃權證｜不需要上傳 CSV")

MAX_PRICE = 0.20
LOT_SIZE = 1000
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "application/json,text/plain,*/*"}

TWSE = "https://openapi.twse.com.tw/v1"
TPEX = "https://www.tpex.org.tw/openapi/v1"

def fetch_json(url, timeout=25):
    try:
        r = requests.get(url, headers=HEADERS, timeout=timeout)
        r.raise_for_status()
        data = r.json()
        if isinstance(data, dict) and "data" in data and isinstance(data["data"], list):
            return data["data"]
        return data
    except Exception as e:
        return {"_error": str(e)}

def pick(row, aliases):
    keys = {str(k).strip().replace(" ", ""): k for k in row.keys()}
    for a in aliases:
        k = keys.get(a.replace(" ", ""))
        if k is not None:
            return row.get(k)
    return None

def num(v):
    if v is None:
        return None
    s = str(v).strip().replace(",", "").replace("--", "")
    if not s or s in {"-", "N/A", "nan", "None"}:
        return None
    try:
        return float(s)
    except Exception:
        return None

def roc_or_date(v):
    if v is None:
        return pd.NaT
    s = str(v).strip().replace("/", "").replace("-", "").replace(".", "")
    if not s or s.lower() == "nat":
        return pd.NaT
    # YYYYMMDD
    if len(s) == 8 and s.isdigit():
        return pd.to_datetime(s, format="%Y%m%d", errors="coerce")
    # ROC year, e.g. 115/12/31 or 1151231
    m = re.match(r"^(\d{2,3})[年/]?(\d{1,2})[月/]?(\d{1,2})日?$", str(v).strip())
    if m:
        y, mo, d = map(int, m.groups())
        if y < 1911:
            y += 1911
        return pd.to_datetime(f"{y:04d}-{mo:02d}-{d:02d}", errors="coerce")
    return pd.to_datetime(v, errors="coerce")

def rows_from(data):
    return data if isinstance(data, list) else []

def fetch_twse():
    # 上市權證基本資料
    basic = rows_from(fetch_json(f"{TWSE}/opendata/t187ap37_L"))
    # 上市每日行情：TWSE 每日收盤行情端點，可能包含各類證券
    quotes = rows_from(fetch_json(f"{TWSE}/exchangeReport/MI_INDEX"))
    # 備援：上市每日成交資訊
    if not quotes:
        quotes = rows_from(fetch_json(f"{TWSE}/exchangeReport/STOCK_DAY_ALL"))

    bmap = {}
    for r in basic:
        code = str(pick(r, ["權證代號", "證券代號", "代號"]) or "").strip()
        if code:
            bmap[code] = r

    out = []
    for q in quotes:
        code = str(pick(q, ["證券代號", "代號", "Code"]) or "").strip()
        if code not in bmap:
            continue
        b = bmap[code]
        price = num(pick(q, ["收盤價", "收盤", "ClosingPrice", "成交價"]))
        if price is None:
            continue
        out.append({
            "市場": "上市",
            "代號": code,
            "名稱": pick(b, ["權證簡稱", "權證名稱", "名稱"]) or pick(q, ["證券名稱", "名稱"]),
            "權證報價": price,
            "到期日": roc_or_date(pick(b, ["最後交易日", "到期日"])),
            "買價": num(pick(q, ["最後揭示買價", "最後買價", "買進價"])),
            "賣價": num(pick(q, ["最後揭示賣價", "最後賣價", "賣出價"])),
            "成交量": num(pick(q, ["成交股數", "成交數量", "成交量"])),
            "資料日期": pick(q, ["資料日期", "日期", "出表日期"])
        })
    return out, len(basic), len(quotes)

def fetch_tpex():
    # 上櫃權證收盤行情＋發行基本資料
    qdata = rows_from(fetch_json(f"{TPEX}/tpex_warrant_daily_quts"))
    bdata = rows_from(fetch_json(f"{TPEX}/tpex_warrant_issue"))
    # 部分版本的基本資料端點
    if not bdata:
        bdata = rows_from(fetch_json(f"{TPEX}/mopsfin_t187ap37_O"))

    bmap = {}
    for b in bdata:
        code = str(pick(b, ["權證代號", "代號", "證券代號"]) or "").strip()
        if code:
            bmap[code] = b

    out = []
    for q in qdata:
        code = str(pick(q, ["代號", "權證代號", "證券代號"]) or "").strip()
        b = bmap.get(code, {})
        price = num(pick(q, ["收市價", "收盤價", "收盤", "成交價"]))
        if price is None:
            continue
        expiry = pick(b, ["最後交易日", "到期日"]) or pick(q, ["最後交易日", "到期日"])
        out.append({
            "市場": "上櫃",
            "代號": code,
            "名稱": pick(q, ["名稱", "權證名稱"]) or pick(b, ["權證名稱", "權證簡稱", "名稱"]),
            "權證報價": price,
            "到期日": roc_or_date(expiry),
            "買價": num(pick(q, ["最後買價", "買價", "最佳買價"])),
            "賣價": num(pick(q, ["最後賣價", "賣價", "最佳賣價"])),
            "成交量": num(pick(q, ["成交量", "成交股數", "成交數量"])),
            "資料日期": pick(q, ["資料日期", "日期", "出表日期"])
        })
    return out, len(bdata), len(qdata)

def scan():
    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(fetch_twse)
        f2 = pool.submit(fetch_tpex)
        a = f1.result()
        b = f2.result()
    rows = a[0] + b[0]
    df = pd.DataFrame(rows)
    status = {
        "上市基本資料筆數": a[1],
        "上市行情資料筆數": a[2],
        "上櫃基本資料筆數": b[1],
        "上櫃行情資料筆數": b[2],
    }
    if df.empty:
        return df, status
    df["到期日"] = pd.to_datetime(df["到期日"], errors="coerce")
    today = pd.Timestamp.now().normalize()
    df["剩餘天數"] = (df["到期日"] - today).dt.days
    df["一張價格"] = df["權證報價"] * LOT_SIZE
    df["買賣價差"] = df.apply(
        lambda x: x["賣價"] - x["買價"]
        if pd.notna(x["買價"]) and pd.notna(x["賣價"]) else None,
        axis=1
    )
    df = df[
        df["代號"].notna()
        & df["名稱"].notna()
        & df["權證報價"].gt(0)
        & df["權證報價"].le(MAX_PRICE)
        & df["剩餘天數"].ge(0)
    ].copy()
    df = df.drop_duplicates(["市場", "代號"])
    df = df.sort_values(["一張價格", "剩餘天數"], ascending=[True, False])
    df.insert(0, "排名", range(1, len(df) + 1))
    return df.reset_index(drop=True), status

top1, top2, top3 = st.columns(3)
top1.metric("價格上限", "0.20 元")
top2.metric("一張股數", "1,000 股")
top3.metric("排序方式", "低價優先")

if st.button("🔄 立即重新掃描", type="primary", use_container_width=True):
    st.cache_data.clear()
    st.rerun()

with st.spinner("正在向證交所與櫃買中心取得資料…"):
    # Streamlit 本次執行直接抓取，避免 CSV 手動輸入
    result, status = scan()

st.caption(f"掃描時間：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

with st.expander("資料來源狀態"):
    for k, v in status.items():
        st.write(f"{k}：{v:,} 筆")

if result.empty:
    st.warning(
        "目前沒有取得可完整辨識的上市／上櫃權證行情，或沒有符合條件的權證。"
        "這不代表市場上沒有符合條件的標的；可能是官方端點暫時無法連線、"
        "欄位格式變更，或行情資料尚未提供。請稍後重新掃描。"
    )
else:
    st.success(f"找到 {len(result):,} 檔符合條件的權證")
    st.caption("報價來源為交易所行情資料；通常為最近交易日收盤資料，非保證即時報價。")

    for _, r in result.iterrows():
        expiry = r["到期日"].strftime("%Y-%m-%d") if pd.notna(r["到期日"]) else "未知"
        c1, c2, c3 = st.columns([1.2, 2.8, 1.5])
        with st.container(border=True):
            c1.markdown(f"**#{int(r['排名'])}｜{r['代號']}**")
            c2.markdown(f"**{r['名稱']}**")
            c3.markdown(f"**{r['市場']}**")
            p1, p2, p3 = st.columns(3)
            p1.metric("股價（權證報價）", f"{r['權證報價']:.3f} 元")
            p2.metric("一張", f"{r['一張價格']:,.0f} 元")
            p3.metric("剩餘天數", f"{int(r['剩餘天數'])} 天")
            st.caption(
                f"到期日：{expiry}　｜　買價：{r['買價'] if pd.notna(r['買價']) else '—'}"
                f"　｜　賣價：{r['賣價'] if pd.notna(r['賣價']) else '—'}"
                f"　｜　價差：{r['買賣價差'] if pd.notna(r['買賣價差']) else '—'}"
                f"　｜　成交量：{r['成交量'] if pd.notna(r['成交量']) else '—'}"
            )
    csv = result.to_csv(index=False).encode("utf-8-sig")
    st.download_button("下載掃描結果 CSV", csv, "warrant_ranking.csv", "text/csv")

st.divider()
st.caption(
    "排序規則：一張價格由低至高；同價時剩餘天數由長至短。"
    "成交量與買賣價差只顯示，不作為淘汰條件。"
)
st.caption("資料來源：TWSE OpenAPI、TPEx OpenAPI。行情更新頻率依官方資料發布時間。")
