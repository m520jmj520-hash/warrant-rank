import streamlit as st
import pandas as pd
from datetime import datetime

st.set_page_config(
    page_title="WarrantRank 權證排序器",
    page_icon="📈",
    layout="wide"
)

st.title("📈 WarrantRank 權證智慧排序器")
st.caption("V1.0｜依權證報價與一張價格排序")

MAX_PRICE = 0.20
LOT_SIZE = 1000

st.info(
    "請匯入包含權證代號、權證名稱、權證報價及到期日的 CSV。"
    "本版先完成可靠的資料清理、篩選與排序；"
    "尚未串接並驗證上市、上櫃完整即時行情 API。"
)

with st.expander("CSV 欄位格式說明", expanded=True):
    st.markdown(
        """
        CSV 至少需要以下欄位（欄名可使用下列任一名稱）：

        - 權證代號：`代號`、`權證代號`、`證券代號`
        - 權證名稱：`名稱`、`權證名稱`、`權證簡稱`
        - 權證報價：`權證報價`、`收盤價`、`成交價`、`最新成交價`
        - 到期日：`到期日`、`最後交易日`

        可選欄位：市場、買價、賣價、成交量。
        """
    )

uploaded = st.file_uploader("上傳權證行情 CSV", type=["csv"])

def find_column(df, aliases, required=True):
    for alias in aliases:
        if alias in df.columns:
            return alias
    normalized = {str(c).strip(): c for c in df.columns}
    for alias in aliases:
        if alias in normalized:
            return normalized[alias]
    if required:
        raise ValueError("找不到必要欄位：" + " / ".join(aliases))
    return None

def parse_number(series):
    return pd.to_numeric(
        series.astype(str).str.replace(",", "", regex=False)
                    .str.replace("$", "", regex=False)
                    .str.replace("元", "", regex=False)
                    .str.strip(),
        errors="coerce"
    )

def prepare_data(raw):
    code_col = find_column(raw, ["權證代號", "代號", "證券代號"])
    name_col = find_column(raw, ["權證名稱", "權證簡稱", "名稱"])
    price_col = find_column(raw, ["權證報價", "收盤價", "成交價", "最新成交價"])
    expiry_col = find_column(raw, ["到期日", "最後交易日"])

    market_col = find_column(raw, ["市場"], required=False)
    bid_col = find_column(raw, ["買價", "最佳買價"], required=False)
    ask_col = find_column(raw, ["賣價", "最佳賣價"], required=False)
    volume_col = find_column(raw, ["成交量", "成交股數", "成交量(股)"], required=False)

    df = pd.DataFrame()
    df["市場"] = raw[market_col].astype(str) if market_col else "未提供"
    df["代號"] = raw[code_col].astype(str).str.strip()
    df["名稱"] = raw[name_col].astype(str).str.strip()
    df["權證報價"] = parse_number(raw[price_col])
    df["到期日"] = pd.to_datetime(raw[expiry_col], errors="coerce")

    if bid_col:
        df["買價"] = parse_number(raw[bid_col])
    if ask_col:
        df["賣價"] = parse_number(raw[ask_col])
    if volume_col:
        df["成交量"] = parse_number(raw[volume_col])

    today = pd.Timestamp.today().normalize()
    df["剩餘天數"] = (df["到期日"] - today).dt.days
    df["一張價格"] = df["權證報價"] * LOT_SIZE

    if "買價" in df.columns and "賣價" in df.columns:
        df["買賣價差"] = df["賣價"] - df["買價"]
        df["價差百分比"] = (
            df["買賣價差"] / df["權證報價"] * 100
        ).where(df["權證報價"] > 0)

    # 價差、成交量只顯示，不作為淘汰條件
    df = df[
        df["代號"].ne("")
        & df["權證報價"].notna()
        & df["到期日"].notna()
        & df["剩餘天數"].ge(0)
        & df["權證報價"].gt(0)
        & df["權證報價"].le(MAX_PRICE)
    ].copy()

    df = df.sort_values(
        ["一張價格", "剩餘天數"],
        ascending=[True, False],
        kind="stable"
    ).reset_index(drop=True)

    df.insert(0, "排名", range(1, len(df) + 1))
    return df

if uploaded:
    try:
        raw = pd.read_csv(uploaded, dtype=str, encoding="utf-8-sig")
        result = prepare_data(raw)

        c1, c2, c3 = st.columns(3)
        c1.metric("符合條件檔數", f"{len(result):,}")
        c2.metric("最高權證報價", f"{MAX_PRICE:.2f} 元")
        c3.metric("一張股數", f"{LOT_SIZE:,} 股")

        st.subheader("排序結果")
        if result.empty:
            st.warning("沒有符合條件的資料。請確認 CSV 欄位、報價與到期日。")
        else:
            display = result.copy()
            display["到期日"] = display["到期日"].dt.strftime("%Y-%m-%d")
            st.dataframe(
                display,
                use_container_width=True,
                hide_index=True,
                column_config={
                    "權證報價": st.column_config.NumberColumn("股價（權證報價）", format="%.3f 元"),
                    "一張價格": st.column_config.NumberColumn("一張", format="%.0f 元"),
                    "剩餘天數": st.column_config.NumberColumn("剩餘天數", format="%d 天"),
                    "買賣價差": st.column_config.NumberColumn("買賣價差", format="%.3f 元"),
                    "價差百分比": st.column_config.NumberColumn("價差百分比", format="%.2f%%"),
                }
            )
            csv = result.to_csv(index=False).encode("utf-8-sig")
            st.download_button(
                "下載排序結果 CSV",
                data=csv,
                file_name="warrant_ranking.csv",
                mime="text/csv"
            )
    except Exception as exc:
        st.error(f"資料處理失敗：{exc}")
else:
    st.subheader("顯示方式預覽")
    sample = pd.DataFrame([
        {"排名": 1, "代號": "示範A", "名稱": "示範權證", "權證報價": 0.05,
         "一張價格": 50, "剩餘天數": 180},
        {"排名": 2, "代號": "示範B", "名稱": "示範權證", "權證報價": 0.08,
         "一張價格": 80, "剩餘天數": 220},
    ])
    st.dataframe(sample, use_container_width=True, hide_index=True)
    st.caption("以上為介面示範資料，不是真實市場報價。")

st.divider()
st.caption(
    "排序：一張價格由低至高；同價時剩餘天數由長至短。"
    "成交量及買賣價差只顯示、不作為篩選條件。"
)
st.caption(f"畫面產生時間：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
