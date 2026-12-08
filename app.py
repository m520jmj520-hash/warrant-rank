import streamlit as st
import pandas as pd
import requests
import re
import math
import numpy as np
import yfinance as yf
from scipy.stats import norm
from datetime import datetime

st.set_page_config(page_title="WarrantRank V6", page_icon="📈", layout="wide")
st.title("📈 WarrantRank V6｜90 天 +0.10 達標機率")
st.caption("認購＋認售｜報價 ≤ 0.20 元｜剩餘天數 120～180 天｜模型達標機率至少 50%")

MAX_PRICE = 0.20
MIN_DAYS = 120
MAX_DAYS = 180
FORECAST_DAYS = 90
MIN_PROBABILITY = 50.0
SIMULATIONS = 10000
LOT = 1000
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}

# ---------- shared helpers ----------
def fetch_json(url, params=None):
    try:
        r = requests.get(url, params=params, headers=HEADERS, timeout=25)
        r.raise_for_status()
        return r.json(), None
    except Exception as e:
        return None, str(e)

def getv(row, *names):
    # TWSE API 基本資料是 dict；行情逐列迭代後是 pandas.Series。
    # 兩種都必須支援，否則行情欄位會全部變成 None。
    if not isinstance(row, (dict, pd.Series)):
        return None
    normalized = {str(k).strip().replace(" ", ""): k for k in row.keys()}
    for name in names:
        key = normalized.get(name.replace(" ", ""))
        if key is not None and row.get(key) not in (None, ""):
            return row.get(key)
    return None

def number(v):
    if v is None:
        return None
    s = str(v).strip().replace(",", "").replace("--", "")
    if s in ("", "-", "X", "nan", "None"):
        return None
    try:
        return float(s)
    except Exception:
        return None

def parse_date(v):
    if v is None:
        return pd.NaT
    s = str(v).strip()
    digits = re.sub(r"\D", "", s)
    try:
        if len(digits) == 7:
            return pd.to_datetime(f"{int(digits[:3])+1911}{digits[3:]}", format="%Y%m%d")
        if len(digits) == 8:
            return pd.to_datetime(digits, format="%Y%m%d")
        return pd.to_datetime(s, errors="coerce")
    except Exception:
        return pd.NaT

def as_rows(data):
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and isinstance(data.get("data"), list):
        return data["data"]
    return []

# ---------- TWSE ----------
def load_twse_basic():
    data, err = fetch_json("https://openapi.twse.com.tw/v1/opendata/t187ap37_L")
    rows = []
    for x in as_rows(data):
        code = str(getv(x, "權證代號") or "").strip()
        name = str(getv(x, "權證簡稱") or "").strip()
        if not code or not name:
            continue
        typ = str(getv(x, "權證類型", "權證型態") or "")
        rows.append({
            "市場": "上市", "代號": code, "名稱": name,
            "權證類型": typ,
            "方向": "認售" if ("認售" in typ or "售" in typ) else ("認購" if ("認購" in typ or "購" in typ) else "未知"),
            "標的": getv(x, "標的證券/指數", "標的證券", "標的名稱"),
            "標的代號": getv(x, "標的證券代號", "標的代號", "標的股票代號"),
            "履約價": number(getv(x, "履約價格", "履約價")),
            "行使比例": number(getv(x, "行使比例", "履約比例", "認購(售)比例", "比例")),
            "到期日": parse_date(getv(x, "最後交易日", "到期日")),
        })
    return pd.DataFrame(rows), err

def load_twse_quotes():
    date = datetime.now().strftime("%Y%m%d")
    data, err = fetch_json(
        "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX",
        {"date": date, "type": "0999", "response": "json"}
    )
    out = []
    if isinstance(data, dict):
        for t in data.get("tables", []):
            fields, records = t.get("fields", []), t.get("data", [])
            if fields and records:
                frame = pd.DataFrame(records, columns=fields)
                code_col = next((c for c in ["證券代號", "權證代號", "代號"] if c in frame.columns), None)
                if code_col:
                    for _, r in frame.iterrows():
                        out.append({
                            "代號": str(r.get(code_col, "")).strip(),
                            "權證報價": number(getv(r, "收盤價", "成交價")),
                            "買價": number(getv(r, "最後揭示買價", "最後買價", "買進價")),
                            "賣價": number(getv(r, "最後揭示賣價", "最後賣價", "賣出價")),
                            "成交量": number(getv(r, "成交股數", "成交數量", "成交量")),
                        })
    return pd.DataFrame(out), err

# ---------- TPEx ----------
def tpex_endpoint(endpoint):
    data, err = fetch_json(f"https://www.tpex.org.tw/openapi/v1/{endpoint}")
    return as_rows(data), err

def load_tpex():
    basic, eb = tpex_endpoint("tpex_warrant_issue")
    if not basic:
        basic, eb = tpex_endpoint("mopsfin_t187ap37_O")
    quotes, eq = tpex_endpoint("tpex_warrant_daily_quts")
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
        typ = str(getv(b, "權證類型", "權證型態") or getv(q, "權證類型", "權證型態") or "")
        rows.append({
            "市場": "上櫃", "代號": code,
            "名稱": getv(q, "名稱", "權證名稱") or getv(b, "權證名稱", "權證簡稱", "名稱") or "",
            "權證類型": typ,
            "方向": "認售" if ("認售" in typ or "售" in typ) else ("認購" if ("認購" in typ or "購" in typ) else "未知"),
            "標的": getv(b, "標的證券/指數", "標的名稱", "標的"),
            "標的代號": getv(b, "標的證券代號", "標的代號", "標的股票代號"),
            "履約價": number(getv(b, "履約價格", "履約價")),
            "行使比例": number(getv(b, "行使比例", "履約比例", "認購(售)比例", "比例")),
            "到期日": parse_date(getv(b, "最後交易日", "到期日") or getv(q, "最後交易日", "到期日")),
            "權證報價": number(getv(q, "收市價", "收盤價", "收盤", "成交價")),
            "買價": number(getv(q, "最後買價", "買價", "最佳買價")),
            "賣價": number(getv(q, "最後賣價", "賣價", "最佳賣價")),
            "成交量": number(getv(q, "成交量", "成交股數", "成交數量")),
        })
    return pd.DataFrame(rows), f"上櫃基本資料 {len(basic)} 筆／行情 {len(quotes)} 筆", eb or eq

# ---------- probabilistic target model ----------
def get_underlying_ticker(row):
    raw = str(row.get("標的代號") or "").strip()
    m = re.search(r"(?<!\d)(\d{4,6})(?!\d)", raw)
    if not m:
        raw_name = str(row.get("標的") or "")
        m = re.search(r"(?<!\d)(\d{4,6})(?!\d)", raw_name)
    if not m:
        return None
    code = m.group(1)
    return [f"{code}.TW", f"{code}.TWO"]

def bs_price(spot, strike, tau, sigma, is_call):
    spot = np.asarray(spot, dtype=float)
    tau = np.maximum(np.asarray(tau, dtype=float), 1e-8)
    sigma = max(float(sigma), 1e-6)
    root = sigma * np.sqrt(tau)
    d1 = (np.log(np.maximum(spot, 1e-12) / strike) + 0.5 * sigma * sigma * tau) / root
    d2 = d1 - root
    if is_call:
        return spot * norm.cdf(d1) - strike * norm.cdf(d2)
    return strike * norm.cdf(-d2) - spot * norm.cdf(-d1)

def implied_volatility(target_option_value, spot, strike, tau, is_call):
    lo, hi = 0.01, 5.0
    for _ in range(70):
        mid = (lo + hi) / 2
        value = float(bs_price(spot, strike, tau, mid, is_call))
        if value > target_option_value:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2

def load_underlying_history(tickers):
    for ticker in tickers or []:
        try:
            hist = yf.download(ticker, period="6mo", interval="1d", auto_adjust=True, progress=False, threads=False)
            if hist is not None and not hist.empty:
                close = hist["Close"]
                if isinstance(close, pd.DataFrame):
                    close = close.iloc[:, 0]
                close = pd.to_numeric(close, errors="coerce").dropna()
                if len(close) >= 40:
                    return ticker, close
        except Exception:
            pass
    return None, None

def estimate_target_probability(row, close):
    """Zero-drift GBM Monte Carlo + Black-Scholes repricing; model estimate, not a guarantee."""
    spot = float(close.iloc[-1])
    strike = number(row.get("履約價"))
    ratio = number(row.get("行使比例"))
    warrant_px = number(row.get("權證報價"))
    days_left = int(row.get("剩餘天數"))
    if not all(v is not None and np.isfinite(v) and v > 0 for v in [spot, strike, ratio, warrant_px]):
        return None, None, None, "缺少標的現價／履約價／行使比例／權證報價"
    if ratio > 1:
        # Some sources express conversion ratio as a percentage (e.g. 10 means 10%).
        ratio = ratio / 100 if ratio > 1 else ratio
    tau = days_left / 365.0
    option_value = warrant_px / ratio
    is_call = row.get("方向") == "認購"
    iv = implied_volatility(option_value, spot, strike, tau, is_call)
    if not np.isfinite(iv) or iv < 0.03 or iv > 3.0:
        return None, None, None, "隱含波動率超出合理計算範圍"
    returns = np.log(close / close.shift(1)).dropna().tail(60)
    if len(returns) < 30:
        return None, None, None, "標的歷史資料不足"
    hist_vol = float(returns.std(ddof=1) * np.sqrt(252))
    if not np.isfinite(hist_vol) or hist_vol <= 0:
        return None, None, None, "無法計算標的歷史波動率"
    # Conservative volatility input: lower of historical vol and implied vol, to avoid optimistic extrapolation.
    sigma = min(hist_vol, iv)
    steps = min(FORECAST_DAYS, days_left - 1)
    dt = 1 / 252
    rng = np.random.default_rng(20261208)
    z = rng.standard_normal((SIMULATIONS, steps))
    log_returns = (-0.5 * sigma * sigma * dt) + sigma * np.sqrt(dt) * z
    paths = spot * np.exp(np.cumsum(log_returns, axis=1))
    target = warrant_px + 0.10
    hit = np.zeros(SIMULATIONS, dtype=bool)
    first_hit = np.full(SIMULATIONS, np.nan)
    for day in range(steps):
        remaining_tau = max((days_left - day - 1) / 365.0, 1e-6)
        theoretical = bs_price(paths[:, day], strike, remaining_tau, iv, is_call) * ratio
        newly_hit = (~hit) & (theoretical >= target)
        first_hit[newly_hit] = day + 1
        hit |= newly_hit
    probability = float(hit.mean() * 100)
    avg_days = float(np.nanmean(first_hit)) if hit.any() else None
    return probability, avg_days, hist_vol * 100, "模型估算"

def score_candidates(df, progress_callback=None):
    if df.empty:
        return df
    df = df.copy()
    df["到期日"] = pd.to_datetime(df["到期日"], errors="coerce")
    today = pd.Timestamp.now(tz="Asia/Taipei").tz_localize(None).normalize()
    df["剩餘天數"] = (df["到期日"].dt.normalize() - today).dt.days
    df["一張價格"] = df["權證報價"] * LOT
    df["買賣價差"] = pd.to_numeric(df["賣價"], errors="coerce") - pd.to_numeric(df["買價"], errors="coerce")
    df["價差率%"] = (df["買賣價差"] / df["權證報價"] * 100).where(df["權證報價"] > 0)
    df = df[df["權證報價"].gt(0) & df["權證報價"].le(MAX_PRICE) & df["剩餘天數"].between(MIN_DAYS, MAX_DAYS, inclusive="both") & df["方向"].isin(["認購", "認售"])].copy()
    df["標的代號"] = df.get("標的代號", pd.Series(index=df.index, dtype=object))
    df["行使比例"] = pd.to_numeric(df.get("行使比例"), errors="coerce")
    unique = {}
    for _, row in df.iterrows():
        tickers = get_underlying_ticker(row)
        key = tuple(tickers) if tickers else None
        if key and key not in unique:
            unique[key] = load_underlying_history(tickers)
    probs, eta, hv, reasons = [], [], [], []
    for _, row in df.iterrows():
        tickers = get_underlying_ticker(row)
        data = unique.get(tuple(tickers)) if tickers else None
        if not data or data[1] is None:
            p, t, v, reason = None, None, None, "無法辨識標的代號或取得歷史行情"
        else:
            p, t, v, reason = estimate_target_probability(row, data[1])
        probs.append(p); eta.append(t); hv.append(v); reasons.append(reason)
    df["90天達標機率%"] = probs
    df["預估達標天數"] = eta
    df["標的歷史波動率%"] = hv
    df["模型狀態"] = reasons
    # Strict exclusion: missing estimates and probabilities below 50% are discarded.
    df = df[df["90天達標機率%"].notna() & df["90天達標機率%"].ge(MIN_PROBABILITY)].copy()
    df = df.sort_values(["90天達標機率%", "預估達標天數", "權證報價"], ascending=[False, True, True]).reset_index(drop=True)
    df.insert(0, "排名", range(1, len(df) + 1))
    return df

def run_scan(progress_callback=None):
    def report(percent, message):
        if progress_callback:
            progress_callback(percent, message)

    report(5, "正在連線證交所，取得上市權證基本資料…")
    listed, e1 = load_twse_basic()

    report(22, "上市基本資料完成，正在取得上市權證行情…")
    listed_q, e2 = load_twse_quotes()

    report(42, "上市行情完成，正在取得櫃買中心權證資料…")
    otc, s3, e3 = load_tpex()

    report(65, "資料取得完成，正在合併權證基本資料與行情…")
    if not listed.empty:
        if not listed_q.empty:
            listed = listed.merge(listed_q, on="代號", how="left")
        else:
            for col in ["權證報價", "買價", "賣價", "成交量"]:
                listed[col] = None
    if otc.empty:
        otc = pd.DataFrame(columns=[
            "市場","代號","名稱","權證類型","方向","標的","履約價","到期日",
            "權證報價","買價","賣價","成交量"
        ])
    all_df = pd.concat([listed, otc], ignore_index=True)
    for col in ["權證報價","買價","賣價","成交量","履約價"]:
        if col not in all_df:
            all_df[col] = None
    report(78, "正在計算到期天數、權證價格與一張成本…")
    result = score_candidates(all_df)
    report(92, "篩選條件與排序完成，正在整理結果…")
    return result, [
        f"上市基本資料：{len(listed):,} 筆",
        f"上市行情：{len(listed_q):,} 筆",
        s3,
        f"上市基本資料錯誤：{e1 or '無'}",
        f"上市行情錯誤：{e2 or '無'}",
        f"上櫃來源錯誤：{e3 or '無'}",
    ]

st.markdown("### 篩選條件")
a,b,c = st.columns(3)
a.metric("權證價格上限", "0.20 元")
b.metric("剩餘天數", "90～180 天")
c.metric("權證方向", "認購＋認售")

st.info(
    "硬性條件：權證報價 ≤ 0.20 元、剩餘天數 120～180 天、認購＋認售。"
    "以蒙地卡羅模擬估算 90 天內觸及目前報價 +0.10 元的機率；低於 50% 或資料不足者淘汰。"
)

if st.button("🔄 重新掃描權證", type="primary", use_container_width=True):
    st.rerun()

progress_bar = st.progress(0, text="準備開始掃描…")
progress_label = st.empty()

def update_progress(percent, message):
    progress_bar.progress(percent, text=f"{percent}%｜{message}")
    progress_label.caption(message)

with st.status("正在執行權證掃描…", expanded=True) as scan_status:
    data, statuses = run_scan(update_progress)
    progress_bar.progress(100, text="100%｜掃描完成")
    progress_label.success(f"掃描完成，共整理出 {len(data):,} 檔符合條件的權證。")
    scan_status.update(
        label=f"掃描完成｜符合條件 {len(data):,} 檔",
        state="complete",
        expanded=False
    )

with st.expander("資料來源狀態"):
    for s in statuses:
        st.write("• " + s)

st.caption("掃描時間：" + datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

if data.empty:
    st.warning(
        "目前沒有取得符合所有條件且具備可辨識行情的權證。"
        "這不代表市場沒有符合條件的標的；請展開資料來源狀態檢查行情端點。"
    )
else:
    st.success(f"找到 {len(data):,} 檔符合條件的權證")
    st.caption("報價通常為最近交易日收盤資料，非盤中即時報價。")
    for _, r in data.iterrows():
        with st.container(border=True):
            h1,h2 = st.columns([4,1])
            h1.markdown(f"**#{int(r['排名'])}　{r['代號']}　{r['名稱']}**")
            h2.markdown(f"**{r['方向']}**")
            p1,p2,p3 = st.columns(3)
            p1.metric("權證報價", f"{r['權證報價']:.3f} 元")
            p2.metric("一張價格", f"{r['一張價格']:,.0f} 元")
            p3.metric("剩餘天數", f"{int(r['剩餘天數'])} 天")
            bid = f"{r['買價']:.3f}" if pd.notna(r["買價"]) else "—"
            ask = f"{r['賣價']:.3f}" if pd.notna(r["賣價"]) else "—"
            spread = f"{r['買賣價差']:.3f}" if pd.notna(r["買賣價差"]) else "—"
            vol = f"{r['成交量']:,.0f}" if pd.notna(r["成交量"]) else "—"
            st.caption(
                f"標的：{r.get('標的') or '—'}｜履約價：{r.get('履約價') if pd.notna(r.get('履約價')) else '—'}"
                f"｜買價：{bid}｜賣價：{ask}｜價差：{spread}｜成交量：{vol}"
            )
            st.caption(f"90 天達標機率：{r['90天達標機率%']:.1f}%｜預估達標天數：{r['預估達標天數']:.1f} 天｜標的歷史波動率：{r['標的歷史波動率%']:.1f}%")

    st.download_button(
        "下載排序結果 CSV",
        data=data.to_csv(index=False).encode("utf-8-sig"),
        file_name="warrantrank_v5.csv",
        mime="text/csv"
    )

st.divider()
st.markdown("### 模型說明與限制")
st.write("模型以標的近 60 個交易日歷史波動率與權證報價反推的隱含波動率，進行零漂移幾何布朗運動模擬，再以 Black-Scholes 重新估值，估算未來 90 天內權證報價是否曾觸及目前價格 +0.10 元。")
st.warning("這是簡化模型估計，不是真實世界保證機率。模型假設波動率固定、利率與股利影響忽略，且標的代號、履約價、行使比例必須正確。資料不足、無法辨識標的或無法反推 IV 的權證會直接排除。")
st.caption("硬性篩選：價格 ≤ 0.20 元｜剩餘天數 120～180 天（含兩端）｜認購＋認售｜90 天達標機率 ≥ 50%。")
