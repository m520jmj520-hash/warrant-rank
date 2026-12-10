import streamlit as st
import pandas as pd
import requests
import re
import math
from pathlib import Path
import numpy as np
import yfinance as yf
from scipy.stats import norm
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

st.set_page_config(page_title="WarrantRank V11", page_icon="📈", layout="wide")
st.title("📈 WarrantRank V11｜20 日正報酬機率篩選模型")
st.caption("認購＋認售｜權證價格 ≤ 0.20 元｜剩餘天數 120～180 天｜價差率 ≤ 15%｜20 個交易日出場")

MAX_PRICE = 0.20
MIN_DAYS = 120
MAX_DAYS = 180
FORECAST_DAYS = 20
MAX_SPREAD_PCT = 15.0
SIMULATIONS = 500_000
CHUNK_SIZE = 50_000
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

def normalize_key(value):
    """Normalize Chinese API field labels: full-width punctuation, spaces and separators."""
    import unicodedata
    value = unicodedata.normalize("NFKC", str(value)).strip().lower()
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]", "", value)

def getv(row, *names):
    """Read dict/Series fields despite full-width slash, parentheses, spaces or minor label variants."""
    if not isinstance(row, (dict, pd.Series)):
        return None
    keys = list(row.keys())
    normalized = {normalize_key(k): k for k in keys}
    for name in names:
        target = normalize_key(name)
        if target in normalized:
            value = row.get(normalized[target])
            if value is not None and str(value).strip() not in ("", "nan", "None", "-"):
                return value
    # Fallback: accept a source label that contains the requested core label.
    # Use only sufficiently distinctive labels to avoid matching unrelated fields.
    for name in names:
        target = normalize_key(name)
        if len(target) >= 4:
            for nk, original in normalized.items():
                if target in nk or nk in target:
                    value = row.get(original)
                    if value is not None and str(value).strip() not in ("", "nan", "None", "-"):
                        return value
    return None

def number(v):
    if v is None:
        return None
    s = str(v).strip().replace(",", "").replace("，", "")
    if s in ("", "-", "--", "X", "nan", "None"):
        return None
    # API numeric fields may append 元、%、股等 display units.
    m = re.search(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", s)
    if not m:
        return None
    try:
        value = float(m.group(0))
        return value if np.isfinite(value) else None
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
    """
    上市權證標的核對：
    1) 以權證主檔 t187ap37_L 的「標的證券/指數」作為權證標的名稱。
    2) 不再使用 t187ap36_L 年度發行量統計表做代號配對（該表可能造成舊資料錯配）。
    3) 以 TWSE 官方上市股票代碼/名稱資料做唯一名稱核對；找不到或不唯一就排除。
    """
    data, err = fetch_json("https://openapi.twse.com.tw/v1/opendata/t187ap37_L")

    # 官方上市公司名稱與代號：先用公司基本資料，再以最新上市行情補齊。
    stock_rows, stock_err = fetch_json("https://openapi.twse.com.tw/v1/opendata/t187ap03_L")
    quote_rows, quote_err = fetch_json("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL")

    def norm_name(v):
        s = str(v or "").strip()
        s = re.sub(r"(股份有限公司|有限公司|股份|公司|　|\\s)", "", s)
        return s.lower()

    name_to_codes = {}
    code_to_name = {}

    for item in as_rows(stock_rows):
        scode = str(getv(item, "公司代號", "股票代號", "代號") or "").strip()
        sname = str(getv(item, "公司名稱", "公司簡稱", "名稱") or "").strip()
        if scode and sname:
            code_to_name[scode] = sname
            name_to_codes.setdefault(norm_name(sname), set()).add(scode)

    for item in as_rows(quote_rows):
        scode = str(getv(item, "Code", "股票代號", "證券代號") or "").strip()
        sname = str(getv(item, "Name", "股票名稱", "證券名稱") or "").strip()
        if scode and sname:
            code_to_name.setdefault(scode, sname)
            name_to_codes.setdefault(norm_name(sname), set()).add(scode)

    rows = []
    for x in as_rows(data):
        code = str(getv(x, "權證代號") or "").strip()
        name = str(getv(x, "權證簡稱") or "").strip()
        if not code or not name:
            continue

        typ = str(getv(x, "權證類型", "權證型態") or "")
        raw_underlying = str(getv(x, "標的證券/指數", "標的證券", "標的名稱") or "").strip()

        # 若官方權證主檔標的欄位本身含代號，直接擷取；否則只接受官方股票名單的唯一精確名稱匹配。
        embedded = re.search(r"(?<!\\d)(\\d{4,6})(?!\\d)", raw_underlying)
        underlying_code = embedded.group(1) if embedded else ""
        mapping_status = "主檔含代號，待行情驗證" if underlying_code else "未能唯一核對"
        if not underlying_code and raw_underlying:
            candidates = name_to_codes.get(norm_name(raw_underlying), set())
            if len(candidates) == 1:
                underlying_code = next(iter(candidates))
                mapping_status = "官方名稱唯一匹配"
            elif len(candidates) > 1:
                mapping_status = "官方名稱對應多個代號，阻擋模擬"
            else:
                mapping_status = "官方股票名單找不到完全相符標的，阻擋模擬"

        rows.append({
            "市場": "上市",
            "代號": code,
            "名稱": name,
            "權證類型": typ,
            "方向": "認售" if ("認售" in typ or "售" in typ) else ("認購" if ("認購" in typ or "購" in typ) else "未知"),
            "標的": raw_underlying,
            "標的代號": underlying_code,
            "標的核對狀態": mapping_status,
            "履約價": number(getv(x, "最新履約價格(元)/履約指數", "最新履約價格(元)", "最新履約價格", "最新履約價", "履約價格", "履約價")),
            "行使比例": (
                number(getv(x, "最新標的履約配發數量(每仟單位權證)", "最新標的履約配發數量")) / 1000
                if number(getv(x, "最新標的履約配發數量(每仟單位權證)", "最新標的履約配發數量")) is not None
                else number(getv(x, "行使比例", "履約比例", "認購(售)比例", "比例"))
            ),
            "到期日": parse_date(getv(x, "最後交易日", "到期日")),
        })

    note = (
        f"上市權證主檔：{len(as_rows(data)):,} 筆；"
        f"官方上市股票名稱對照：{len(code_to_name):,} 檔"
    )
    if err:
        note += f"；權證主檔錯誤：{err}"
    if stock_err:
        note += f"；上市公司基本資料錯誤：{stock_err}"
    if quote_err:
        note += f"；上市行情名稱補充錯誤：{quote_err}"
    return pd.DataFrame(rows), err, note

def load_twse_quotes():
    """取得上市權證最近可用交易日行情；避免雲端 UTC 日期造成當日查詢落空。"""
    taipei_today = datetime.now(ZoneInfo("Asia/Taipei")).date()
    errors = []
    # 盤中或非交易日，當日盤後資料可能尚未產生；逐日回退至最近可用交易日。
    for offset in range(0, 11):
        day = taipei_today - timedelta(days=offset)
        date_text = day.strftime("%Y%m%d")
        data, err = fetch_json(
            "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX",
            {"date": date_text, "type": "0999", "response": "json"}
        )
        if err:
            errors.append(f"{date_text}:{err}")
            continue
        if not isinstance(data, dict):
            errors.append(f"{date_text}:回傳格式不是 JSON 物件")
            continue
        if data.get("stat") not in (None, "OK"):
            errors.append(f"{date_text}:{data.get('stat')}")
            continue

        out = []
        for table in data.get("tables", []):
            fields = table.get("fields", [])
            records = table.get("data", [])
            if not fields or not records:
                continue
            try:
                frame = pd.DataFrame(records, columns=fields)
            except Exception:
                continue
            code_col = next((c for c in frame.columns if normalize_key(c) in
                             {normalize_key(x) for x in ["證券代號", "權證代號", "代號"]}), None)
            if not code_col:
                continue
            for _, row in frame.iterrows():
                code = str(row.get(code_col, "")).strip()
                if not code or code.lower() == "nan":
                    continue
                # 僅保留可解析到報價或買賣價的權證列，避免把統計表混入。
                close = number(getv(row, "收盤價", "成交價", "成交價格"))
                bid = number(getv(row, "最後揭示買價", "最後買價", "買進價", "買進價格"))
                ask = number(getv(row, "最後揭示賣價", "最後賣價", "賣出價", "賣出價格"))
                volume = number(getv(row, "成交股數", "成交數量", "成交量"))
                if close is None and bid is None and ask is None:
                    continue
                out.append({"代號": code, "權證報價": close, "買價": bid, "賣價": ask, "成交量": volume})
        if out:
            return pd.DataFrame(out).drop_duplicates(subset=["代號"], keep="last"), None
        errors.append(f"{date_text}:查詢成功但沒有解析到權證行情")

    detail = "；".join(errors[-4:]) if errors else "最近 11 個日曆日均無可用資料"
    return pd.DataFrame(columns=["代號", "權證報價", "買價", "賣價", "成交量"]), detail

# ---------- TPEx ----------
def tpex_endpoint(endpoint):
    data, err = fetch_json(f"https://www.tpex.org.tw/openapi/v1/{endpoint}")
    return as_rows(data), err

def load_tpex():
    # 櫃買中心 WARRANTINFO 權證基本資料包含「標的證券代號／名稱」；
    # 依官方欄位名稱直接讀取，不再用股票名稱反查。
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
        underlying_code = str(getv(b, "標的證券代號", "標的代號", "標的股票代號", "連結標的代號") or "").strip()
        underlying_name = str(getv(b, "標的證券名稱", "標的名稱", "標的證券/指數", "標的") or "").strip()
        rows.append({
            "市場": "上櫃", "代號": code,
            "名稱": getv(q, "名稱", "權證名稱") or getv(b, "權證中文名稱", "權證名稱", "權證簡稱", "名稱") or "",
            "權證類型": typ,
            "方向": "認售" if ("認售" in typ or "售" in typ) else ("認購" if ("認購" in typ or "購" in typ) else "未知"),
            "標的": underlying_name,
            "標的代號": underlying_code,
            "履約價": number(getv(b, "最新履約價格(元)", "最新履約價格", "最新履約價", "履約價格", "履約價")),
            "行使比例": number(getv(b, "最新行使比例", "最新行使比例(%)", "行使比例", "履約比例", "認購(售)比例", "比例")),
            "到期日": parse_date(getv(b, "最後交易日", "到期日", "到期(履約截止)日期") or getv(q, "最後交易日", "到期日")),
            "權證報價": number(getv(q, "收市價", "收盤價", "收盤", "成交價")),
            "買價": number(getv(q, "最後買價", "買價", "最佳買價")),
            "賣價": number(getv(q, "最後賣價", "賣價", "最佳賣價")),
            "成交量": number(getv(q, "成交量", "成交股數", "成交數量")),
        })
    return pd.DataFrame(rows), f"上櫃基本資料 {len(basic)} 筆／行情 {len(quotes)} 筆", eb or eq

# ---------- V7 20-day expected-return model ----------
def get_underlying_ticker(row, name_map=None):
    raw_value = row.get("標的代號")
    if raw_value is None or pd.isna(raw_value):
        return None
    raw = str(raw_value).strip()
    m = re.fullmatch(r"(\d{4,6})", raw)
    if not m:
        return None
    code = m.group(1)
    market = str(row.get("市場", "")).strip()
    if market == "上市": return [f"{code}.TW"]
    if market == "上櫃": return [f"{code}.TWO"]
    return None

def bs_price(spot, strike, tau, sigma, is_call):
    spot = np.asarray(spot, dtype=float)
    tau = max(float(tau), 1e-8)
    sigma = max(float(sigma), 1e-6)
    root = sigma * np.sqrt(tau)
    d1 = (np.log(np.maximum(spot, 1e-12) / strike) + 0.5 * sigma * sigma * tau) / root
    d2 = d1 - root
    if is_call:
        return spot * norm.cdf(d1) - strike * norm.cdf(d2)
    return strike * norm.cdf(-d2) - spot * norm.cdf(-d1)

def implied_volatility(target_option_value, spot, strike, tau, is_call):
    lo, hi = 0.005, 5.0
    for _ in range(70):
        mid = (lo + hi) / 2
        value = float(bs_price(spot, strike, tau, mid, is_call))
        if value > target_option_value: hi = mid
        else: lo = mid
    return (lo + hi) / 2

def load_underlying_history(tickers):
    for ticker in tickers or []:
        try:
            hist = yf.download(ticker, period="6mo", interval="1d", auto_adjust=True, progress=False, threads=False)
            if hist is not None and not hist.empty:
                close = hist["Close"]
                if isinstance(close, pd.DataFrame): close = close.iloc[:, 0]
                close = pd.to_numeric(close, errors="coerce").dropna()
                if len(close) >= 40: return ticker, close
        except Exception: pass
    return None, None

def estimate_20d_ev(row, close, commission_rate, min_fee, seed, progress_callback=None):
    """Chunked 500k-path GBM + Black-Scholes repricing; estimated, not guaranteed."""
    spot = float(close.iloc[-1])
    strike = number(row.get("履約價")); ratio = number(row.get("行使比例"))
    last_px = number(row.get("權證報價")); bid = number(row.get("買價")); ask = number(row.get("賣價"))
    days_left = int(row.get("剩餘天數"))
    if not all(v is not None and np.isfinite(v) and v > 0 for v in [spot, strike, ratio, last_px, bid, ask]):
        return None, None, None, None, "缺少標的現價／履約價／比例／有效買賣報價"
    if ask < bid or ask <= 0 or bid <= 0:
        return None, None, None, None, "買賣報價異常"
    if ratio > 1: ratio /= 100
    mid = (ask + bid) / 2
    tau0 = days_left / 365.0
    is_call = row.get("方向") == "認購"
    iv = implied_volatility(mid / ratio, spot, strike, tau0, is_call)
    if not np.isfinite(iv) or iv < 0.03 or iv > 3.0:
        return None, None, None, None, "隱含波動率超出合理計算範圍"
    returns = np.log(close / close.shift(1)).dropna().tail(60)
    if len(returns) < 30: return None, None, None, None, "標的歷史資料不足"
    hv = float(returns.std(ddof=1) * np.sqrt(252))
    if not np.isfinite(hv) or hv <= 0: return None, None, None, None, "無法計算歷史波動率"
    # Blend realized and implied volatility to avoid relying on either estimate alone.
    sigma = float(np.clip(0.5 * hv + 0.5 * iv, 0.03, 3.0))
    steps = min(FORECAST_DAYS, days_left - 1)
    dt = 1 / 252
    rng = np.random.default_rng(seed)
    half_spread = max(0.0, (ask - bid) / (2 * mid))
    entry_notional = ask * LOT
    buy_fee = max(min_fee, entry_notional * commission_rate)
    total_cost = entry_notional + buy_fee
    sum_pnl = 0.0; sum_sq = 0.0; positive = 0; loss_sum = 0.0; loss_count = 0
    all_returns = []
    remaining = SIMULATIONS
    while remaining > 0:
        n = min(CHUNK_SIZE, remaining)
        z = rng.standard_normal((n, steps))
        log_r = (-0.5 * sigma * sigma * dt) + sigma * np.sqrt(dt) * z
        terminal_spot = spot * np.exp(log_r.sum(axis=1))
        tau_end = max((days_left - steps) / 365.0, 1e-6)
        terminal_mid = bs_price(terminal_spot, strike, tau_end, iv, is_call) * ratio
        # Approximate future executable bid using today's relative half-spread.
        exit_bid = np.maximum(terminal_mid * (1 - half_spread), 0.0)
        exit_notional = exit_bid * LOT
        # 不允許「賣出手續費」讓零價值權證產生超過本金的額外損失：
        # 若賣出所得低於最低手續費，淨賣出收入以 0 計（可選擇不賣出）。
        raw_sell_fee = np.maximum(min_fee, exit_notional * commission_rate)
        net_exit_proceeds = np.maximum(exit_notional - raw_sell_fee, 0.0)
        pnl = net_exit_proceeds - total_cost
        ret = pnl / total_cost * 100
        # 防止數值誤差；買進權證的最大損失定義為全部買進成本。
        ret = np.maximum(ret, -100.0)
        positive += int((pnl > 0).sum())
        neg = ret[ret < 0]
        if len(neg): loss_sum += float(neg.sum()); loss_count += len(neg)
        all_returns.append(ret.astype(np.float32))
        remaining -= n
        if progress_callback:
            progress_callback((SIMULATIONS - remaining) / SIMULATIONS)
    returns_arr = np.concatenate(all_returns)
    ev_pct = float(returns_arr.mean())
    positive_prob = positive / SIMULATIONS * 100
    p05 = float(np.percentile(returns_arr, 5))
    median = float(np.percentile(returns_arr, 50))
    cvar5 = float(returns_arr[returns_arr <= p05].mean()) if np.any(returns_arr <= p05) else p05
    avg_loss = float(loss_sum / loss_count) if loss_count else 0.0
    return ev_pct, positive_prob, p05, hv * 100, "模型估算", iv * 100, sigma * 100, median, avg_loss, cvar5

def score_candidates(df, commission_rate, min_fee, progress_callback=None):
    diag = {"合併後總資料": len(df), "有有效報價": 0, "價格不高於0.20": 0,
            "剩餘天數120至180": 0, "認購或認售": 0, "買賣雙邊報價有效": 0,
            "價差率不高於15%": 0, "進入模型候選": 0, "標的代號已核對": 0,
            "取得標的歷史行情": 0, "完成50萬次模擬": 0}
    reason_counts = {}
    if df.empty: return df, diag, reason_counts
    df = df.copy()
    df["到期日"] = pd.to_datetime(df["到期日"], errors="coerce")
    today = pd.Timestamp.now(tz="Asia/Taipei").tz_localize(None).normalize()
    df["剩餘天數"] = (df["到期日"].dt.normalize() - today).dt.days
    for col in ["權證報價", "買價", "賣價", "成交量", "履約價", "行使比例"]:
        if col not in df: df[col] = np.nan
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["一張價格"] = df["權證報價"] * LOT
    df["買賣價差"] = df["賣價"] - df["買價"]
    mid = (df["賣價"] + df["買價"]) / 2
    df["價差率%"] = (df["買賣價差"] / mid * 100).where(mid > 0)
    valid = df["權證報價"].gt(0)
    diag["有有效報價"] = int(valid.sum())
    cap = valid & df["權證報價"].le(MAX_PRICE)
    diag["價格不高於0.20"] = int(cap.sum())
    days = cap & df["剩餘天數"].between(MIN_DAYS, MAX_DAYS, inclusive="both")
    diag["剩餘天數120至180"] = int(days.sum())
    direction = days & df["方向"].isin(["認購", "認售"])
    diag["認購或認售"] = int(direction.sum())
    quotes = direction & df["買價"].gt(0) & df["賣價"].gt(0) & df["賣價"].ge(df["買價"])
    diag["買賣雙邊報價有效"] = int(quotes.sum())
    spread_ok = quotes & df["價差率%"].le(MAX_SPREAD_PCT)
    diag["價差率不高於15%"] = int(spread_ok.sum())
    df = df.loc[spread_ok].copy()
    diag["進入模型候選"] = len(df)
    if df.empty: return df, diag, reason_counts
    ticker_map = {}
    for _, row in df.iterrows():
        mapping_status = str(row.get("標的核對狀態", ""))
        market = str(row.get("市場", ""))
        # 上市標的必須通過官方名稱唯一匹配或主檔內含代號；上櫃直接使用官方權證主檔代號。
        if market == "上市" and mapping_status not in ("官方名稱唯一匹配", "主檔含代號，待行情驗證"):
            continue
        tickers = get_underlying_ticker(row)
        if tickers:
            ticker_map[row["代號"]] = tuple(tickers)
            diag["標的代號已核對"] += 1
    unique = {t: load_underlying_history(list(t)) for t in set(ticker_map.values())}
    evs=[]; probs=[]; p05s=[]; medians=[]; cvar5s=[]; hvs=[]; ivs=[]; sigmas=[]; avg_losses=[]; reasons=[]
    total = len(df)
    for idx, (_, row) in enumerate(df.iterrows(), start=1):
        tickers = ticker_map.get(row["代號"])
        data = unique.get(tickers) if tickers else None
        if not data or data[1] is None:
            mapping_status = str(row.get("標的核對狀態", ""))
            if mapping_status and mapping_status != "已核對":
                result = (None,None,None,None,mapping_status)
            else:
                result = (None,None,None,None,"無法辨識標的代號或取得歷史行情")
        else:
            diag["取得標的歷史行情"] += 1
            seed = int(datetime.now(ZoneInfo("Asia/Taipei")).strftime("%Y%m%d")) + int(re.sub(r"\D", "", str(row["代號"]))[-5:] or 0)
            def sim_progress(frac):
                if progress_callback:
                    progress_callback(72 + 25 * ((idx - 1 + frac) / max(total,1)), f"Monte Carlo {idx}/{total}：{row['代號']}｜{int(frac*100)}%")
            try:
                result = estimate_20d_ev(row, data[1], commission_rate, min_fee, seed, sim_progress)
            except Exception as e:
                result = (None,None,None,None,f"模擬錯誤：{e}")
        if len(result) >= 10:
            ev, prob, p05, hv, reason, iv, sigma, median, avg_loss, cvar5 = result
        elif len(result) >= 9:
            ev, prob, p05, hv, reason, iv, sigma, median, avg_loss = result
            cvar5 = None
        else:
            ev, prob, p05, hv, reason = result; iv=sigma=median=avg_loss=cvar5=None
        evs.append(ev); probs.append(prob); p05s.append(p05); medians.append(median); cvar5s.append(cvar5); hvs.append(hv); ivs.append(iv); sigmas.append(sigma); avg_losses.append(avg_loss); reasons.append(reason)
        reason_counts[reason] = reason_counts.get(reason,0)+1
        if ev is not None: diag["完成50萬次模擬"] += 1
    df["20天預期淨報酬率%"] = evs
    df["20天正報酬機率%"] = probs
    df["20天報酬第5百分位%"] = p05s
    df["20天報酬中位數%"] = medians
    df["20天最差5%平均報酬%"] = cvar5s
    df["平均虧損情境報酬%"] = avg_losses
    df["標的歷史波動率%"] = hvs
    df["權證隱含波動率%"] = ivs
    df["模型波動率%"] = sigmas
    df["模型狀態"] = reasons
    df = df[df["20天預期淨報酬率%"].notna()].copy()
    df = df.sort_values(["20天預期淨報酬率%", "20天正報酬機率%"], ascending=[False,False]).reset_index(drop=True)
    df.insert(0,"排名",range(1,len(df)+1))
    return df, diag, reason_counts


# ---------- V11 paper-trading tracker ----------
TRACKER_PATH = Path("paper_trade_tracker.csv")
TRACKER_COLUMNS = [
    "紀錄ID", "選入日期", "權證代號", "權證名稱", "市場", "方向", "標的",
    "進場委賣價", "進場手續費", "進場總成本", "最新追蹤日期", "觀察交易日數",
    "最新委買價", "估算出場手續費", "目前淨報酬率%", "狀態", "實際結算日期", "20日結算淨報酬率%"
]

def read_tracker():
    if TRACKER_PATH.exists():
        try:
            df = pd.read_csv(TRACKER_PATH, encoding="utf-8-sig")
            for col in TRACKER_COLUMNS:
                if col not in df.columns:
                    df[col] = np.nan
            return df[TRACKER_COLUMNS]
        except Exception:
            pass
    return pd.DataFrame(columns=TRACKER_COLUMNS)

def save_tracker(df):
    df.reindex(columns=TRACKER_COLUMNS).to_csv(TRACKER_PATH, index=False, encoding="utf-8-sig")

def update_paper_tracker(current_quotes, top5, commission_rate, min_fee, today):
    tracker = read_tracker()
    quotes = {}
    if current_quotes is not None and not current_quotes.empty:
        for _, q in current_quotes.iterrows():
            quotes[str(q.get("代號", "")).strip()] = q

    # Mark existing paper positions to market at current executable bid.
    for i, rec in tracker.iterrows():
        if str(rec.get("狀態", "")) != "追蹤中":
            continue
        q = quotes.get(str(rec.get("權證代號", "")).strip())
        if q is None:
            continue
        bid = number(q.get("買價"))
        if bid is None or bid <= 0:
            continue
        if str(rec.get("最新追蹤日期", "")) != today:
            tracker.at[i, "觀察交易日數"] = int(number(rec.get("觀察交易日數")) or 0) + 1
            tracker.at[i, "最新追蹤日期"] = today
        entry_cost = number(rec.get("進場總成本")) or 0
        gross = bid * LOT
        sell_fee = max(min_fee, gross * commission_rate)
        net = max(gross - sell_fee, 0.0)
        ret = (net - entry_cost) / entry_cost * 100 if entry_cost > 0 else np.nan
        tracker.at[i, "最新委買價"] = bid
        tracker.at[i, "估算出場手續費"] = sell_fee
        tracker.at[i, "目前淨報酬率%"] = ret
        if int(number(tracker.at[i, "觀察交易日數"]) or 0) >= FORECAST_DAYS:
            tracker.at[i, "狀態"] = "20日結算"
            tracker.at[i, "實際結算日期"] = today
            tracker.at[i, "20日結算淨報酬率%"] = ret

    # One Top-5 paper entry per warrant per calendar trading scan date.
    if top5 is not None and not top5.empty:
        for _, r in top5.iterrows():
            code = str(r.get("代號", "")).strip()
            already = (tracker["選入日期"].astype(str).eq(today) &
                       tracker["權證代號"].astype(str).eq(code)).any() if not tracker.empty else False
            ask = number(r.get("賣價"))
            if not code or already or ask is None or ask <= 0:
                continue
            gross = ask * LOT
            fee = max(min_fee, gross * commission_rate)
            row = {
                "紀錄ID": f"{today}_{code}", "選入日期": today, "權證代號": code,
                "權證名稱": r.get("名稱", ""), "市場": r.get("市場", ""),
                "方向": r.get("方向", ""), "標的": r.get("標的", ""),
                "進場委賣價": ask, "進場手續費": fee, "進場總成本": gross + fee,
                "最新追蹤日期": today, "觀察交易日數": 0,
                "最新委買價": number(r.get("買價")), "估算出場手續費": np.nan,
                "目前淨報酬率%": np.nan, "狀態": "追蹤中",
                "實際結算日期": "", "20日結算淨報酬率%": np.nan
            }
            tracker = pd.concat([tracker, pd.DataFrame([row])], ignore_index=True)
    save_tracker(tracker)
    return tracker

# ---------- V7 user interface ----------
st.markdown("### V11 篩選與模擬設定")
c1,c2,c3,c4 = st.columns(4)
c1.metric("權證價格上限", "0.20 元")
c2.metric("剩餘天數", "120～180 天")
c3.metric("價差率上限", "15%")
c4.metric("模擬規模", "每檔 50 萬次")
st.info("硬性條件：權證報價 ≤ 0.20 元、剩餘天數 120～180 天、認購＋認售、有效雙邊報價、價差率 ≤ 15%。主排名另要求 20 個交易日正報酬機率 ≥ 50%；未達門檻者移至高風險觀察區，不混入 Top 5。")
with st.sidebar:
    st.header("交易成本設定")
    commission_rate = st.number_input("單邊手續費率（例如 2.8 折約 0.0399%）", min_value=0.0, max_value=0.01, value=0.000399, step=0.00001, format="%.5f")
    min_fee = st.number_input("單邊最低手續費（元）", min_value=0.0, max_value=100.0, value=1.0, step=1.0)
    st.caption("請依你的券商實際費率與最低手續費調整。模型以一張（1,000 單位）估算費用。")

if "v11_scan_requested" not in st.session_state: st.session_state.v11_scan_requested = False
if st.button("🔄 重新掃描並模擬", type="primary", use_container_width=True):
    st.session_state.v11_scan_requested = True

if st.session_state.v11_scan_requested or "v11_data" not in st.session_state:
    progress_bar = st.progress(0, text="準備取得資料…")
    progress_label = st.empty()
    def update_progress(percent, message):
        progress_bar.progress(min(100,int(percent)), text=f"{int(percent)}%｜{message}")
        progress_label.caption(message)
    with st.status("V11 正在掃描與模擬…", expanded=True) as scan_status:
        listed, e1, listed_ref_note = load_twse_basic()
        update_progress(18, "上市基本資料完成，取得上市行情…")
        listed_q, e2 = load_twse_quotes()
        update_progress(35, "上市行情完成，取得上櫃資料…")
        otc, s3, e3 = load_tpex()
        if not listed.empty:
            if not listed_q.empty: listed = listed.merge(listed_q, on="代號", how="left")
            else:
                for col in ["權證報價","買價","賣價","成交量"]: listed[col] = None
        if otc.empty:
            otc = pd.DataFrame(columns=["市場","代號","名稱","權證類型","方向","標的","標的代號","履約價","行使比例","到期日","權證報價","買價","賣價","成交量"])
        all_df = pd.concat([listed,otc],ignore_index=True)
        update_progress(55, "資料合併完成，開始條件淘汰與 50 萬次模擬…")
        data, diagnostics, reason_counts = score_candidates(all_df, commission_rate, min_fee, update_progress)
        statuses = [f"上市基本資料：{len(listed):,} 筆", listed_ref_note, f"上市行情：{len(listed_q):,} 筆", s3,
                    f"上市基本資料錯誤：{e1 or '無'}", f"上市行情錯誤：{e2 or '無'}", f"上櫃來源錯誤：{e3 or '無'}"]
        update_progress(100, f"完成！共 {len(data)} 檔完成模型排序。")
        scan_status.update(label=f"V11 掃描完成｜完成模型 {len(data):,} 檔", state="complete", expanded=False)
    st.session_state.v11_data = data
    st.session_state.v11_diagnostics = diagnostics
    st.session_state.v11_reasons = reason_counts
    st.session_state.v11_statuses = statuses
    st.session_state.v11_scan_requested = False
    # V11 paper tracking: record daily model Top 5 using ask as paper entry.
    today_text = datetime.now(ZoneInfo("Asia/Taipei")).strftime("%Y-%m-%d")
    top5 = data.head(5).copy() if not data.empty else pd.DataFrame()
    try:
        st.session_state.v11_tracker = update_paper_tracker(all_df, top5, commission_rate, min_fee, today_text)
    except Exception as e:
        st.session_state.v11_tracker_error = str(e)

data = st.session_state.get("v11_data", pd.DataFrame())
diagnostics = st.session_state.get("v11_diagnostics", {})
reason_counts = st.session_state.get("v11_reasons", {})
statuses = st.session_state.get("v11_statuses", [])
with st.expander("資料來源狀態"):
    for s in statuses: st.write("• " + s)
with st.expander("V11 篩選診斷與淘汰原因", expanded=True):
    order = ["合併後總資料","有有效報價","價格不高於0.20","剩餘天數120至180","認購或認售","買賣雙邊報價有效","價差率不高於15%","進入模型候選","標的代號已核對","取得標的歷史行情","完成50萬次模擬"]
    for key in order: st.write(f"**{key}：** {diagnostics.get(key,0):,} 檔")
    if reason_counts:
        reason_df = pd.DataFrame([{"原因":k,"檔數":v} for k,v in sorted(reason_counts.items(),key=lambda x:-x[1])])
        st.dataframe(reason_df,use_container_width=True,hide_index=True)
st.caption("掃描時間：" + datetime.now(ZoneInfo("Asia/Taipei")).strftime("%Y-%m-%d %H:%M:%S"))
if data.empty:
    st.warning("目前沒有完成模擬的權證。請查看資料來源狀態與診斷，確認報價、標的行情及定價欄位是否完整。")
else:
    st.success(f"完成模擬 {len(data):,} 檔｜全部依預期淨報酬排序，不再以 50% 勝率直接淘汰")
    st.caption("排名是研究名單，不是買進建議。模型理論出場價不等於真實可成交價；請以每日追蹤的實際委買價驗證。")
    for _, r in data.head(5).iterrows():
        with st.container(border=True):
            h1,h2=st.columns([4,1]); h1.markdown(f"**#{int(r['排名'])}　{r['代號']}　{r['名稱']}**"); h2.markdown(f"**{r['方向']}**")
            a,b,c=st.columns(3)
            a.metric("20天預期淨報酬率", f"{r['20天預期淨報酬率%']:.2f}%")
            b.metric("20天正報酬機率", f"{r['20天正報酬機率%']:.1f}%")
            c.metric("中位數報酬", f"{r['20天報酬中位數%']:.2f}%")
            bid=f"{r['買價']:.3f}" if pd.notna(r['買價']) else "—"
            ask=f"{r['賣價']:.3f}" if pd.notna(r['賣價']) else "—"
            st.caption(f"標的：{r.get('標的') or '—'}｜現價：{r['權證報價']:.3f}｜委買：{bid}｜委賣：{ask}｜價差率：{r['價差率%']:.2f}%｜剩餘：{int(r['剩餘天數'])} 天")
            st.caption(f"第5百分位：{r['20天報酬第5百分位%']:.2f}%｜最差5%平均：{r['20天最差5%平均報酬%']:.2f}%｜HV：{r['標的歷史波動率%']:.1f}%｜IV：{r['權證隱含波動率%']:.1f}%")
    st.download_button("下載完整模擬結果 CSV", data=data.to_csv(index=False).encode("utf-8-sig"),
                       file_name="warrantrank_v11_results.csv", mime="text/csv")

st.divider()
st.markdown("## 每日預測追蹤與 20 日結算")
st.write("每次不同交易日成功掃描，系統會把當日 Top 5 記錄為紙上追蹤樣本：以委賣價作假設進場，後續每個有效掃描日以委買價更新；累計 20 個觀察交易日後結算。請盡量每個交易日掃描一次。")
try:
    tracker = read_tracker()
    uploaded = st.file_uploader("匯入先前下載的追蹤紀錄 CSV（換版或雲端重啟後還原）", type=["csv"], key="v11_tracker_upload")
    if uploaded is not None:
        imported = pd.read_csv(uploaded, encoding="utf-8-sig")
        for col in TRACKER_COLUMNS:
            if col not in imported.columns:
                imported[col] = np.nan
        imported = imported[TRACKER_COLUMNS]
        tracker = pd.concat([tracker, imported], ignore_index=True).drop_duplicates(subset=["紀錄ID"], keep="last")
        save_tracker(tracker)
        st.success(f"已匯入並合併 {len(imported):,} 筆追蹤紀錄。")
    if not tracker.empty:
        open_n = int((tracker["狀態"] == "追蹤中").sum())
        closed = tracker[tracker["狀態"] == "20日結算"]
        settled_n = len(closed)
        m1,m2,m3 = st.columns(3)
        m1.metric("追蹤中樣本", f"{open_n:,}")
        m2.metric("已完成20日結算", f"{settled_n:,}")
        if settled_n:
            vals = pd.to_numeric(closed["20日結算淨報酬率%"], errors="coerce").dropna()
            m3.metric("實際樣本勝率", f"{(vals > 0).mean()*100:.1f}%" if len(vals) else "尚無")
            st.metric("已結算樣本平均淨報酬", f"{vals.mean():.2f}%" if len(vals) else "尚無")
        else:
            m3.metric("實際樣本勝率", "尚無")
        st.dataframe(tracker.tail(40), use_container_width=True, hide_index=True)
        st.download_button("下載完整預測追蹤紀錄 CSV", data=tracker.to_csv(index=False).encode("utf-8-sig"),
                           file_name="warrantrank_v11_tracker.csv", mime="text/csv")
    else:
        st.info("目前尚無追蹤樣本。第一次成功掃描後，系統會建立當日 Top 5 紙上追蹤紀錄。")
except Exception as e:
    st.error(f"追蹤紀錄處理失敗：{e}")

st.divider()
st.markdown("### V11 模型說明與限制")
st.write("每檔權證以 500,000 條路徑模擬標的未來 20 個交易日價格，使用 Black-Scholes 估算第 20 個交易日權證理論價值。波動率採近 60 個交易日 HV 與由目前權證中間報價反推的 IV 各 50% 混合。買進使用目前委賣價，出場使用模擬理論價再依目前相對半價差折減估算委買價；並扣除使用者設定的單邊手續費率與最低手續費。")
st.warning("這是簡化模型，不是實際勝率或獲利保證。假設波動率固定、無風險利率與股利忽略、未來價差比例維持不變；未模擬造市商動態報價、跳空、漲跌停、流動性枯竭及成交滑價。期望報酬是模型路徑平均值，請先用歷史資料做樣本外驗證。每日 Top 5 CSV 儲存在 Streamlit 執行環境；雲端重啟或重新部署可能清除本機檔案，重要紀錄請定期下載備份。")
st.caption("V11 篩選：價格 ≤ 0.20 元｜剩餘天數 120～180 天｜價差率 ≤ 15%｜每檔 500,000 次｜20 個交易日出場｜主排名正報酬機率 ≥ 50%，再按預期淨報酬排序。")
