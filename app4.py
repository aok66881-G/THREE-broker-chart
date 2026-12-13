import io
import re
import time
import warnings
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st
import urllib3
from bs4 import BeautifulSoup
from plotly.subplots import make_subplots

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
warnings.filterwarnings("ignore")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
}


def safe_float(val) -> float:
    if val is None:
        return np.nan
    s = str(val).strip().replace(",", "").replace("%", "").replace("--", "").replace("X", "")
    if s in ("", "-", "---", "nan", "None", "N/A"):
        return np.nan
    try:
        return float(s)
    except ValueError:
        return np.nan


def roc_to_dt(date_str: str):
    """將 115/12/11、2026/12/11 或 2026-12-11 轉為 pd.Timestamp"""
    s = str(date_str).strip().replace("-", "/")
    m = re.match(r"^(\d{2,4})/(\d{1,2})/(\d{1,2})$", s)
    if not m:
        return pd.NaT
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if y < 1911:
        y += 1911
    try:
        return pd.Timestamp(year=y, month=mo, day=d)
    except ValueError:
        return pd.NaT


def get_month_starts(months_back: int = 12) -> list[datetime]:
    now = datetime.now()
    y, m = now.year, now.month
    res = []
    for _ in range(months_back):
        res.append(datetime(y, m, 1))
        m -= 1
        if m == 0:
            m = 12
            y -= 1
    return list(reversed(res))


# ==============================================================================
# 一、富邦 eBrokerDJ（個股日線、個股資券、大盤 OHLC 補齊）
# ==============================================================================
@st.cache_data(ttl=1800, show_spinner=False)
def fetch_fubon_kline(code: str, adjusted: bool = False, count: int = 320) -> pd.DataFrame:
    """
    從富邦 eBrokerDJ 抓取日 K 線：
    - 個股代號如 '2330'；大盤加權為 'EB09999'，櫃買指數為 'EB18888'
    - b='A' 還原日線；b='D' 未還原日線
    """
    b_param = "A" if adjusted else "D"
    url = f"https://fubon-ebrokerdj.fbs.com.tw/Z/ZC/ZCW/CZKC1.djbcd?a={code}&b={b_param}&c={count}"
    try:
        r = requests.get(url, headers=HEADERS, timeout=15, verify=False)
        r.raise_for_status()
    except Exception:
        return pd.DataFrame()

    parts = r.text.strip().split(" ")
    if len(parts) < 6:
        return pd.DataFrame()

    dates, opens, highs, lows, closes, vols = [p.split(",") for p in parts[:6]]
    n = min(len(dates), len(opens), len(highs), len(lows), len(closes), len(vols))

    rows = []
    for i in range(n):
        dt = roc_to_dt(dates[i])
        if pd.isna(dt):
            continue
        o, h, l, c, v = (
            safe_float(opens[i]),
            safe_float(highs[i]),
            safe_float(lows[i]),
            safe_float(closes[i]),
            safe_float(vols[i]),
        )
        # 富邦個股成交量單位為張；成交金額以 收盤價 * 張數 * 1000 估算（元）
        amt = c * v * 1000.0 if (not np.isnan(c) and not np.isnan(v)) else np.nan
        rows.append(
            {"Date": dt, "Open": o, "High": h, "Low": l, "Close": c, "Volume": v, "Amount": amt}
        )
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows).drop_duplicates("Date").sort_values("Date").reset_index(drop=True)


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_fubon_stock_margin(stock_id: str, days_back: int = 360) -> pd.DataFrame:
    """從富邦 eBrokerDJ 抓取個股歷史融資餘額（張）與融券餘額（張）"""
    end_dt = datetime.now()
    start_dt = end_dt - timedelta(days=days_back)
    c_str = f"{start_dt.year}-{start_dt.month}-{start_dt.day}"
    d_str = f"{end_dt.year}-{end_dt.month}-{end_dt.day}"
    url = f"https://fubon-ebrokerdj.fbs.com.tw/z/zc/zcn/zcn.djhtm?a={stock_id}&c={c_str}&d={d_str}"
    try:
        r = requests.get(url, headers=HEADERS, timeout=15, verify=False)
        r.encoding = "cp950"
        if not r.ok:
            return pd.DataFrame(columns=["Date", "MarginShares", "ShortShares"])
    except Exception:
        return pd.DataFrame(columns=["Date", "MarginShares", "ShortShares"])

    soup = BeautifulSoup(r.text, "html.parser")
    rows = []
    for tr in soup.find_all("tr"):
        tds = [td.get_text(strip=True) for td in tr.find_all("td")]
        if len(tds) >= 12 and re.match(r"^\d{2,3}/\d{1,2}/\d{1,2}$", tds[0]):
            dt = roc_to_dt(tds[0])
            if pd.isna(dt):
                continue
            rows.append(
                {
                    "Date": dt,
                    "MarginShares": safe_float(tds[4]),
                    "ShortShares": safe_float(tds[11]),
                }
            )
    if not rows:
        return pd.DataFrame(columns=["Date", "MarginShares", "ShortShares"])
    return pd.DataFrame(rows).drop_duplicates("Date").sort_values("Date").reset_index(drop=True)


# ==============================================================================
# 二、證交所 TWSE / 櫃買中心 TPEx / 期交所 TAIFEX 官方公開介面
# ==============================================================================
@st.cache_data(ttl=3600, show_spinner=False)
def fetch_twse_index_and_turnover(months_back: int = 12) -> pd.DataFrame:
    """證交所官方：MI_5MINS_HIST（加權日 OHLC）＋ FMTQIK（每日成交金額與量）"""
    ohlc_rows, amt_rows = [], []
    for dt_m in get_month_starts(months_back):
        ymd = dt_m.strftime("%Y%m%d")
        try:
            u1 = f"https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST?date={ymd}&response=json"
            j1 = requests.get(u1, headers=HEADERS, timeout=12, verify=False).json()
            for row in j1.get("data", []):
                d = roc_to_dt(row[0])
                if not pd.isna(d):
                    ohlc_rows.append(
                        {
                            "Date": d,
                            "Open": safe_float(row[1]),
                            "High": safe_float(row[2]),
                            "Low": safe_float(row[3]),
                            "Close": safe_float(row[4]),
                        }
                    )
        except Exception:
            pass

        try:
            u2 = f"https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK?date={ymd}&response=json"
            j2 = requests.get(u2, headers=HEADERS, timeout=12, verify=False).json()
            for row in j2.get("data", []):
                d = roc_to_dt(row[0])
                if not pd.isna(d):
                    amt_rows.append(
                        {"Date": d, "Volume": safe_float(row[1]), "Amount": safe_float(row[2])}
                    )
        except Exception:
            pass
        time.sleep(0.12)

    df_ohlc = pd.DataFrame(ohlc_rows).drop_duplicates("Date") if ohlc_rows else pd.DataFrame()
    df_amt = pd.DataFrame(amt_rows).drop_duplicates("Date") if amt_rows else pd.DataFrame()

    # 若證交所 OHLC 暫時限流，自動以富邦加權日線補齊 OHLC
    if df_ohlc.empty:
        fb_tse = fetch_fubon_kline("EB09999", adjusted=False, count=months_back * 25)
        if not fb_tse.empty:
            df_ohlc = fb_tse[["Date", "Open", "High", "Low", "Close"]]

    if df_ohlc.empty:
        return pd.DataFrame()
    if df_amt.empty:
        df_ohlc["Volume"] = np.nan
        df_ohlc["Amount"] = np.nan
        return df_ohlc.sort_values("Date").reset_index(drop=True)
    return pd.merge(df_ohlc, df_amt, on="Date", how="left").sort_values("Date").reset_index(drop=True)


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_tpex_index_and_turnover(months_back: int = 12) -> pd.DataFrame:
    """櫃買中心官方：tradingIndex（成交金額與收盤），OHLC 合併富邦櫃買日線（EB18888）"""
    amt_rows = []
    for dt_m in get_month_starts(months_back):
        d_str = dt_m.strftime("%Y/%m/%d")
        try:
            u = f"https://www.tpex.org.tw/www/zh-tw/afterTrading/tradingIndex?date={d_str}&response=json"
            j = requests.get(u, headers=HEADERS, timeout=12, verify=False).json()
            data_list = j["tables"][0].get("data", []) if j.get("tables") else j.get("aaData", [])
            for row in data_list:
                d = roc_to_dt(row[0])
                if not pd.isna(d):
                    amt_rows.append(
                        {
                            "Date": d,
                            "Volume": safe_float(row[1]),
                            "Amount": safe_float(row[2]) * 1000.0,  # 仟元 -> 元
                            "TPExClose": safe_float(row[4]),
                        }
                    )
        except Exception:
            pass
        time.sleep(0.12)

    df_amt = pd.DataFrame(amt_rows).drop_duplicates("Date") if amt_rows else pd.DataFrame()
    df_ohlc = fetch_fubon_kline("EB18888", adjusted=False, count=months_back * 25)

    if not df_ohlc.empty and not df_amt.empty:
        df = pd.merge(
            df_ohlc[["Date", "Open", "High", "Low", "Close"]],
            df_amt[["Date", "Volume", "Amount", "TPExClose"]],
            on="Date",
            how="inner",
        )
        df["Close"] = df["TPExClose"].fillna(df["Close"])
        return df.drop(columns=["TPExClose"]).sort_values("Date").reset_index(drop=True)
    elif not df_amt.empty:
        for col in ("Open", "High", "Low", "Close"):
            df_amt[col] = df_amt["TPExClose"]
        return df_amt.drop(columns=["TPExClose"]).sort_values("Date").reset_index(drop=True)
    return df_ohlc


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_twse_margin_day(ymd: str) -> dict:
    """證交所官方：MI_MARGN 單日信用交易統計"""
    url = f"https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN?date={ymd}&selectType=MS&response=json"
    try:
        j = requests.get(url, headers=HEADERS, timeout=10, verify=False).json()
        if j.get("stat") != "OK" or not j.get("tables"):
            return {}
        tbl = j["tables"][0]
        fields = tbl.get("fields", [])
        today_idx = next((i for i, f in enumerate(fields) if "今日餘額" in str(f)), 5)

        margin_amt = np.nan
        short_shares = np.nan
        for row in tbl.get("data", []):
            label = str(row[0])
            if "融資金額" in label:
                margin_amt = safe_float(row[today_idx]) * 1000.0  # 仟元 -> 元
            elif "融券" in label and "交易單位" in label:
                short_shares = safe_float(row[today_idx])
        return {"MarginAmount": margin_amt, "ShortShares": short_shares}
    except Exception:
        return {}


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_tpex_margin_day(ymd_slash: str) -> dict:
    """櫃買中心官方：margin/balance 單日上櫃信用交易統計"""
    url = f"https://www.tpex.org.tw/www/zh-tw/margin/balance?date={ymd_slash}&response=json"
    try:
        j = requests.get(url, headers=HEADERS, timeout=10, verify=False).json()
        tables = j.get("tables", [])
        if not tables:
            return {}
        summary = tables[0].get("summary", [])
        margin_amt = np.nan
        short_shares = np.nan
        for s_row in summary:
            row_text = " ".join(str(x) for x in s_row)
            if "融資金額" in row_text or "仟元" in row_text:
                nums = [safe_float(x) for x in s_row if not np.isnan(safe_float(x))]
                if len(nums) >= 5:
                    margin_amt = nums[4] * 1000.0
            if "合計" in row_text and "金額" not in row_text:
                nums = [safe_float(x) for x in s_row if not np.isnan(safe_float(x))]
                if len(nums) >= 12:
                    short_shares = nums[11]
        return {"MarginAmount": margin_amt, "ShortShares": short_shares}
    except Exception:
        return {}


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_taifex_top10(days_back: int = 260, contract_mode: str = "所有契約") -> pd.DataFrame:
    """期交所官方：largeTraderFutDown（臺股期貨 TX 前十大交易人未沖銷買賣口數）"""
    url = "https://www.taifex.com.tw/cht/3/largeTraderFutDown"
    end_dt = datetime.now()
    start_dt = end_dt - timedelta(days=days_back)

    all_dfs = []
    cur_start = start_dt
    while cur_start <= end_dt:
        cur_end = min(cur_start + timedelta(days=28), end_dt)
        payload = {
            "queryStartDate": cur_start.strftime("%Y/%m/%d"),
            "queryEndDate": cur_end.strftime("%Y/%m/%d"),
        }
        try:
            r = requests.post(url, data=payload, headers=HEADERS, timeout=15, verify=False)
            if r.status_code == 200 and len(r.content) > 200:
                text = r.content.decode("cp950", errors="ignore")
                if "日期" in text and "契約" in text:
                    all_dfs.append(pd.read_csv(io.StringIO(text)))
        except Exception:
            pass
        cur_start = cur_end + timedelta(days=1)
        time.sleep(0.12)

    if not all_dfs:
        return pd.DataFrame(columns=["Date", "TAIFEX_Buy", "TAIFEX_Sell"])

    raw = pd.concat(all_dfs, ignore_index=True)
    raw.columns = [str(c).strip() for c in raw.columns]

    col_date = next((c for c in raw.columns if "日期" in c), None)
    col_code = next((c for c in raw.columns if "契約" in c and "名稱" not in c), None) or next(
        (c for c in raw.columns if "契約" in c), None
    )
    col_exp = next((c for c in raw.columns if "到期" in c or "月份" in c), None)
    col_type = next((c for c in raw.columns if "交易人類別" in c or "類別" in c), None)
    col_buy = next(
        (c for c in raw.columns if "前十大" in c and "買方" in c and "特定" not in c and "部位" in c),
        None,
    ) or next((c for c in raw.columns if "前十大" in c and "買方" in c and "特定" not in c), None)
    col_sell = next(
        (c for c in raw.columns if "前十大" in c and "賣方" in c and "特定" not in c and "部位" in c),
        None,
    ) or next((c for c in raw.columns if "前十大" in c and "賣方" in c and "特定" not in c), None)

    if not all([col_date, col_code, col_exp, col_buy, col_sell]):
        return pd.DataFrame(columns=["Date", "TAIFEX_Buy", "TAIFEX_Sell"])

    raw[col_code] = raw[col_code].astype(str).str.strip()
    df_tx = raw[raw[col_code].isin(["TX", "臺股期貨"])].copy()

    if col_type:
        t_vals = df_tx[col_type].astype(str).str.strip()
        if "0" in t_vals.values:
            df_tx = df_tx[t_vals == "0"]

    df_tx["Date"] = df_tx[col_date].apply(roc_to_dt)
    df_tx["Exp"] = df_tx[col_exp].astype(str).str.strip()
    df_tx["TAIFEX_Buy"] = df_tx[col_buy].apply(safe_float)
    df_tx["TAIFEX_Sell"] = df_tx[col_sell].apply(safe_float)
    df_tx = df_tx.dropna(subset=["Date"])

    if contract_mode == "所有契約":
        res = df_tx[df_tx["Exp"] == "999999"][["Date", "TAIFEX_Buy", "TAIFEX_Sell"]]
    else:
        near = df_tx[(df_tx["Exp"] != "999999") & (~df_tx["Exp"].str.contains("W", na=False))]
        res = near.sort_values(["Date", "Exp"]).groupby("Date", as_index=False).first()[
            ["Date", "TAIFEX_Buy", "TAIFEX_Sell"]
        ]

    return res.drop_duplicates("Date").sort_values("Date").reset_index(drop=True)


# ==============================================================================
# 三、蘭弦大盤 XS 指標核心計算引擎
# ==============================================================================
def compute_lanxian_indicators(df: pd.DataFrame) -> tuple[pd.DataFrame, list[dict], dict]:
    df = df.copy().sort_values("Date").reset_index(drop=True)
    n = len(df)
    meta = {"last_ju_val": np.nan, "last_ju_date": "", "last_jd_val": np.nan, "last_jd_date": ""}
    if n == 0:
        return df, [], meta

    O = df["Open"].values.astype(float)
    H = df["High"].values.astype(float)
    L = df["Low"].values.astype(float)
    C = df["Close"].values.astype(float)
    V_series = df["Amount"].fillna(df["Volume"]) if "Amount" in df.columns else df["Volume"]
    V = V_series.values.astype(float)

    # 1. 當月均價 & 結算日 KN（每月第 3 個週三歸零）
    value1 = (O + H + L + C) / 4.0
    kn_arr = np.zeros(n, dtype=int)
    monthly_avg = np.full(n, np.nan)
    is_settlement = np.zeros(n, dtype=bool)

    kn = 0
    for i in range(n):
        dt = df["Date"].iloc[i]
        kn += 1
        if dt.weekday() == 2 and 14 < dt.day < 22:
            kn = 0
            is_settlement[i] = True
        kn_arr[i] = kn
        win = max(kn, 1)
        monthly_avg[i] = np.nanmean(value1[max(0, i - win + 1) : i + 1])

    df["KN"] = kn_arr
    df["IsSettlement"] = is_settlement
    df["MonthlyAvg"] = monthly_avg

    # 2. 扣底白線（54 根前收盤價水平延伸至最新一根）
    deduct_line = np.full(n, np.nan)
    if n >= 55:
        deduct_line[n - 55 :] = C[n - 55]
    df["DeductLine"] = deduct_line

    # 3. 55 日季線（上升／下降獨立欄位）
    ma55 = pd.Series(C).rolling(55).mean()
    df["MA55"] = ma55
    df["MA55_Up"] = np.where(ma55 > ma55.shift(1), ma55, np.nan)
    df["MA55_Down"] = np.where(ma55 <= ma55.shift(1), ma55, np.nan)

    # 4. 中心三軌（中心下軌即「恐慌下軌」）
    hh89 = pd.Series(H).rolling(89).max()
    ll89 = pd.Series(L).rolling(89).min()
    value2 = ((hh89 + ll89) / 2.0).rolling(13).mean()
    df["CenterMid"] = value2 * 1.00
    df["CenterUp"] = value2 * 1.13
    df["PanicDown"] = value2 * 0.92

    # 5. 起跳區域 (Condition41) / 起墜區域 (Condition42)
    ju_low = np.full(n, np.nan)
    ju_high = np.full(n, np.nan)
    jd_low = np.full(n, np.nan)
    jd_high = np.full(n, np.nan)

    ju_count = 0
    jd_count = 0
    val16 = val17 = val18 = val19 = np.nan

    for i in range(1, n):
        cond41 = (L[i] > H[i - 1]) and ((C[i] >= (H[i] + L[i]) / 2.0) or (C[i] >= O[i])) and (H[i] >= H[i - 1])
        cond42 = (H[i] < L[i - 1]) and ((C[i] <= (H[i] + L[i]) / 2.0) or (C[i] <= O[i])) and (L[i] <= L[i - 1])

        if cond41:
            jd_count = 0
            ju_count += 1
            if ju_count == 1:
                val16 = max(O[i - 1], C[i - 1])
                val17 = L[i]
                meta["last_ju_val"] = val16
                meta["last_ju_date"] = df["Date"].iloc[i].strftime("%m/%d")

        if cond42:
            ju_count = 0
            jd_count += 1
            if jd_count == 1:
                val18 = min(O[i - 1], C[i - 1])
                val19 = O[i]
                meta["last_jd_val"] = val18
                meta["last_jd_date"] = df["Date"].iloc[i].strftime("%m/%d")

        if ju_count > 0 and i >= 2:
            if (C[i] < val16) and (C[i - 1] < val16) and (C[i - 2] < val16):
                ju_count = 0
        if jd_count > 0 and i >= 2:
            if (C[i] > val18) and (C[i - 1] > val18) and (C[i - 2] > val18):
                jd_count = 0

        if ju_count > 0:
            ju_low[i], ju_high[i] = min(val16, val17), max(val16, val17)
        if jd_count > 0:
            jd_low[i], jd_high[i] = min(val18, val19), max(val18, val19)

    df["JU_Low"], df["JU_High"] = ju_low, ju_high
    df["JD_Low"], df["JD_High"] = jd_low, jd_high

    # 6. 殺出蟄伏 (Condition43)
    s_l, s_c, s_o, s_v = pd.Series(L), pd.Series(C), pd.Series(O), pd.Series(V)
    cond43 = (
        (s_c > s_o)
        & (s_c > s_l.shift(1))
        & (s_l.shift(2) < s_l.shift(5))
        & (s_l.rolling(3).min() == s_l.rolling(21).min())
        & (s_v.rolling(3).max() == s_v.rolling(21).max())
    )
    cond43_trigger = cond43 & (~cond43.shift(1).fillna(False))
    df["Ambush"] = np.where(cond43_trigger, s_l.rolling(2).min(), np.nan)

    # 7. 波浪虛線（5 根高低轉折狀態機）
    wave_segments = []
    H1 = H2 = H3 = L1 = L2 = L3 = 0.0
    H1Date = H2Date = H3Date = L1Date = L2Date = L3Date = 0
    ANO = AANO = H3NO = BNO = BBNO = BBBNO = 1
    value71 = 0
    date_ints = df["Date"].dt.strftime("%Y%m%d").astype(int).values
    date_strs = df["Date"].dt.strftime("%Y/%m/%d").values

    for i in range(4, n):
        h_max5 = np.max(H[i - 4 : i + 1])
        l_min5 = np.min(L[i - 4 : i + 1])

        if H[i - 2] == h_max5 and H[i - 1] < H[i - 2] and (value71 == 2 or H[i - 2] >= H1):
            H3, H2, H1 = H2, H1, H[i - 2]
            H3Date, H2Date, H1Date = H2Date, H1Date, date_ints[i - 2]
            H3NO, AANO, ANO = AANO, ANO, i
            if H1Date > L1Date:
                if H2 > 0 and L2 > 0 and BNO >= 2 and ANO >= 2:
                    wave_segments.append(
                        {"x0": date_strs[BNO - 2], "y0": L1, "x1": date_strs[ANO - 2], "y1": H1}
                    )
                value71 = 1

        if L[i - 2] == l_min5 and L[i - 1] > L[i - 2] and (value71 == 1 or L[i - 2] < L1):
            L3, L2, L1 = L2, L1, L[i - 2]
            L3Date, L2Date, L1Date = L2Date, L1Date, date_ints[i - 2]
            BBBNO, BBNO, BNO = BBNO, BNO, i
            if L1Date > H1Date:
                if H2 > 0 and L2 > 0 and ANO >= 2 and BNO >= 2:
                    wave_segments.append(
                        {"x0": date_strs[ANO - 2], "y0": H1, "x1": date_strs[BNO - 2], "y1": L1}
                    )
                value71 = 2

    # 8. 附圖指標：成交金額 55MA、威廉五五、乖離熱度、資券與十大未沖
    df["Amount_MA55"] = df["Amount"].rolling(55).mean()

    hh55 = pd.Series(H).rolling(55).max()
    ll55 = pd.Series(L).rolling(55).min()
    percent_r55 = (s_c - ll55) / (hh55 - ll55).replace(0, np.nan) * 100.0
    df["Call_5W"] = percent_r55 - 50.0  # Call_5W = PercentR(55) - 50

    b8 = (s_c / s_c.rolling(8).mean() - 1.0) * 100.0
    b21 = (s_c / s_c.rolling(21).mean() - 1.0) * 100.0
    b55 = (s_c / s_c.rolling(55).mean() - 1.0) * 100.0
    df["HeatBias"] = b8 + b21 + b55

    if "MarginAmount" in df.columns:
        df["MarginAmount_MA20"] = df["MarginAmount"].rolling(20).mean()
        df["MarginRatio5"] = (df["MarginAmount"] / df["Amount"].replace(0, np.nan)).rolling(5).mean()
    if "ShortShares" in df.columns:
        df["ShortBench21"] = df["ShortShares"].shift(1).rolling(21).max()

    if "TAIFEX_Buy" in df.columns and "TAIFEX_Sell" in df.columns:
        v11 = df["TAIFEX_Buy"].astype(float)
        v12 = df["TAIFEX_Sell"].astype(float) * -1.0
        v61 = v11 + v12
        ma8 = s_c.rolling(8).mean()
        v62 = np.where(ma8 >= ma8.shift(1), np.where(v61 >= 0, v61, 0.0), np.where(v61 <= 0, v61, 0.0))
        v62_ma13 = pd.Series(v62).rolling(13).mean()
        df["TAIFEX_BuyPlot"] = v11
        df["TAIFEX_SellPlot"] = v12
        df["FutureDemand"] = np.where(v62_ma13 < 0, v62_ma13 * 8.0, 0.0)

    df["DateStr"] = date_strs
    return df, wave_segments, meta


# ==============================================================================
# 四、Plotly 繪圖模組
# ==============================================================================
def add_zone_overlay(fig, x_vals, y_low, y_high, fillcolor, marker_symbol, marker_color, name, row=1):
    """繪製起跳／起墜區域：半透明色帶＋三角標記"""
    valid = (~np.isnan(y_low)) & (~np.isnan(y_high))
    i, n = 0, len(x_vals)
    first_legend = True
    while i < n:
        if not valid[i]:
            i += 1
            continue
        j = i
        while j < n and valid[j]:
            j += 1
        seg_x, seg_lo, seg_hi = x_vals[i:j], y_low[i:j], y_high[i:j]
        fig.add_trace(
            go.Scatter(x=seg_x, y=seg_lo, mode="lines", line=dict(width=0), showlegend=False, hoverinfo="skip"),
            row=row,
            col=1,
        )
        fig.add_trace(
            go.Scatter(
                x=seg_x,
                y=seg_hi,
                mode="lines+markers",
                line=dict(width=0),
                marker=dict(symbol=marker_symbol, size=5, color=marker_color),
                fill="tonexty",
                fillcolor=fillcolor,
                name=name,
                showlegend=first_legend,
                hovertemplate=f"{name}<br>基準: %{{y:,.2f}}<extra></extra>",
            ),
            row=row,
            col=1,
        )
        first_legend = False
        i = j


def add_subplot_indicator(fig, df_view: pd.DataFrame, mode: str, row_idx: int, is_stock: bool):
    x = df_view["DateStr"]
    up_bar = df_view["Close"] >= df_view["Open"]
    bar_colors = np.where(up_bar, "#e53935", "#00c853")

    if mode == "成交金額":
        fig.add_trace(
            go.Bar(x=x, y=df_view["Amount"], marker_color=bar_colors, name="成交金額", showlegend=False),
            row=row_idx,
            col=1,
        )
        fig.add_trace(
            go.Scatter(
                x=x,
                y=df_view["Amount_MA55"],
                mode="lines",
                line=dict(color="#ffeb3b", width=1.6),
                name="成交金額55MA",
                showlegend=False,
            ),
            row=row_idx,
            col=1,
        )
        fig.update_yaxes(title_text="成交金額", row=row_idx, col=1)

    elif mode == "融資金額":
        if "MarginAmount" not in df_view.columns or df_view["MarginAmount"].isna().all():
            fig.add_annotation(
                text="查無融資金額資料", xref="x domain", yref="y domain", x=0.5, y=0.5, showarrow=False, row=row_idx, col=1
            )
            return
        m_diff = df_view["MarginAmount"].diff().fillna(0)
        m_colors = np.where(m_diff >= 0, "#e53935", "#00c853")
        fig.add_trace(
            go.Bar(x=x, y=df_view["MarginAmount"], marker_color=m_colors, name="融資金額", showlegend=False),
            row=row_idx,
            col=1,
        )
        valid_m = df_view["MarginAmount"].dropna()
        if len(valid_m) > 0:
            fig.update_yaxes(
                range=[valid_m.min() * 0.92, valid_m.max() * 1.04],
                title_text="融資金額",
                row=row_idx,
                col=1,
            )

    elif mode == "融資比率":
        if "MarginRatio5" not in df_view.columns or df_view["MarginRatio5"].isna().all():
            fig.add_annotation(
                text="查無融資比率資料", xref="x domain", yref="y domain", x=0.5, y=0.5, showarrow=False, row=row_idx, col=1
            )
            return
        fig.add_trace(
            go.Scatter(
                x=x,
                y=df_view["MarginRatio5"],
                mode="lines",
                line=dict(color="#ffca28", width=1.8),
                name="融資比率(5MA)",
                showlegend=False,
            ),
            row=row_idx,
            col=1,
        )
        fig.update_yaxes(title_text="融資比率", row=row_idx, col=1)

    elif mode == "融券張數":
        if "ShortShares" not in df_view.columns or df_view["ShortShares"].isna().all():
            fig.add_annotation(
                text="查無融券張數資料", xref="x domain", yref="y domain", x=0.5, y=0.5, showarrow=False, row=row_idx, col=1
            )
            return
        fig.add_trace(
            go.Bar(x=x, y=df_view["ShortShares"], marker_color="#29b6f6", name="融券餘張", showlegend=False),
            row=row_idx,
            col=1,
        )
        fig.add_trace(
            go.Scatter(
                x=x,
                y=df_view["ShortBench21"],
                mode="lines",
                line=dict(color="#ff7043", width=1.4, dash="dot"),
                name="融券基準(21高)",
                showlegend=False,
            ),
            row=row_idx,
            col=1,
        )
        fig.update_yaxes(title_text="融券張數", row=row_idx, col=1)

    elif mode == "威廉五五":
        w_vals = df_view["Call_5W"]
        w_colors = np.where(w_vals >= 0, "#e53935", "#00c853")
        fig.add_trace(
            go.Bar(x=x, y=w_vals, marker_color=w_colors, name="威廉五五", showlegend=False),
            row=row_idx,
            col=1,
        )
        fig.add_hline(y=0, line_color="#888888", line_width=1, row=row_idx, col=1)
        fig.update_yaxes(range=[-55, 55], title_text="威廉五五", row=row_idx, col=1)

    elif mode == "十大未沖":
        if is_stock or "TAIFEX_BuyPlot" not in df_view.columns or df_view["TAIFEX_BuyPlot"].isna().all():
            msg = "「十大未沖」為台指期大盤專屬指標，請切換回大盤模式" if is_stock else "查無期交所十大未沖資料"
            fig.add_annotation(
                text=msg, xref="x domain", yref="y domain", x=0.5, y=0.5, showarrow=False, row=row_idx, col=1
            )
            return
        fig.add_trace(
            go.Bar(x=x, y=df_view["TAIFEX_BuyPlot"], marker_color="rgba(229,57,53,0.75)", name="衍買未沖", showlegend=False),
            row=row_idx,
            col=1,
        )
        fig.add_trace(
            go.Bar(x=x, y=df_view["TAIFEX_SellPlot"], marker_color="rgba(0,200,83,0.75)", name="衍賣未沖", showlegend=False),
            row=row_idx,
            col=1,
        )
        fig.add_trace(
            go.Scatter(
                x=x,
                y=df_view["FutureDemand"],
                mode="lines",
                fill="tozeroy",
                fillcolor="rgba(255, 193, 7, 0.35)",
                line=dict(color="#ffc107", width=1.4),
                name="未來需求",
                showlegend=False,
            ),
            row=row_idx,
            col=1,
        )
        fig.add_hline(y=0, line_color="#888888", line_width=1, row=row_idx, col=1)
        fig.update_yaxes(title_text="十大未沖", row=row_idx, col=1)

    elif mode == "乖離熱度":
        heat = df_view["HeatBias"]
        hot_y = np.where((heat > 50) & (heat > heat.shift(1)), heat, np.nan)
        fig.add_trace(
            go.Scatter(x=x, y=heat, mode="lines", line=dict(color="#29b6f6", width=1.6), name="乖離總和", showlegend=False),
            row=row_idx,
            col=1,
        )
        fig.add_trace(
            go.Scatter(
                x=x,
                y=hot_y,
                mode="lines",
                fill="tozeroy",
                fillcolor="rgba(255, 82, 82, 0.35)",
                line=dict(color="#ff5252", width=2),
                name="過熱區(>50遞增)",
                showlegend=False,
            ),
            row=row_idx,
            col=1,
        )
        fig.add_hline(y=55, line_color="#ff9800", line_dash="dash", line_width=1, row=row_idx, col=1)
        fig.add_hline(y=0, line_color="#666666", line_width=1, row=row_idx, col=1)
        fig.update_yaxes(title_text="乖離熱度", row=row_idx, col=1)


# ==============================================================================
# 五、Streamlit 主畫面（app4：蘭弦大盤）
# ==============================================================================
def render_app4():
    st.title("📈 蘭弦大盤（app4）")
    st.caption("大盤串接 證交所／櫃買中心／期交所 官方公開介面；個股串接 富邦 eBrokerDJ 歷史日線與資券。")

    # --- 第一排：標的與顯示天數 ---
    c1, c2, c3, c4 = st.columns([1.4, 1.3, 1.1, 1.0])
    with c1:
        target_mode = st.radio("標的類型", ["加權指數 (TSE)", "櫃買指數 (OTC)", "個股 (富邦)"], horizontal=True)
    with c2:
        if target_mode == "個股 (富邦)":
            stock_id = st.text_input("台股代號", value="2330", max_chars=6).strip()
            use_adj = st.checkbox("富邦還原日線", value=False)
            taifex_contract = "所有契約"
        else:
            stock_id = ""
            use_adj = False
            taifex_contract = st.selectbox("十大未沖契約", ["所有契約", "近月契約"], index=0)
    with c3:
        display_bars = st.slider("顯示 K 棒天數", min_value=60, max_value=200, value=140, step=10)
    with c4:
        st.write("")
        if st.button("🔄 更新資料", use_container_width=True):
            st.cache_data.clear()
            st.rerun()

    # --- 第二排：主圖自由切換 ＋ 附圖 1~3 自由切換 ---
    st.markdown("---")
    mc1, mc2, sc1, sc2, sc3 = st.columns([1.1, 1.1, 1.0, 1.0, 1.0])

    with mc1:
        main_mode = st.selectbox("主圖模式", ["主圖指標", "純K線（隱藏全部疊加）"], index=0)

    with mc2:
        st.write("")
        panel_ctx = (
            st.popover("☑️ 主圖指標切換", use_container_width=True)
            if hasattr(st, "popover")
            else st.expander("☑️ 主圖指標切換", expanded=False)
        )
        with panel_ctx:
            st.caption("自由勾選主圖要顯示的指標")
            show_settle = st.checkbox("結算白框", value=False)
            show_mavg = st.checkbox("當月均價", value=True)
            show_deduct = st.checkbox("扣底白線", value=True)
            show_ma55_up = st.checkbox("上升季線", value=True)
            show_ma55_down = st.checkbox("下降季線", value=True)
            show_ju = st.checkbox("起跳區域", value=True)
            show_jd = st.checkbox("起墜區域", value=True)
            show_panic = st.checkbox("恐慌下軌 (0.92)", value=True)
            st.divider()
            show_wave = st.checkbox("波浪虛線", value=True)
            show_center_mid = st.checkbox("中心軸線 (1.00)", value=False)
            show_center_up = st.checkbox("中心上軌 (1.13)", value=False)
            show_ambush = st.checkbox("殺出蟄伏", value=True)

    sub_options = ["成交金額", "融資金額", "融資比率", "融券張數", "威廉五五", "十大未沖", "乖離熱度", "不顯示"]
    with sc1:
        sub1 = st.selectbox("附圖 1", sub_options, index=0)  # 預設：成交金額
    with sc2:
        sub2 = st.selectbox("附圖 2", sub_options, index=4)  # 預設：威廉五五
    with sc3:
        sub3 = st.selectbox("附圖 3", sub_options, index=1)  # 預設：融資金額

    active_sub_list = [s for s in (sub1, sub2, sub3) if s != "不顯示"]
    active_sub_set = set(active_sub_list)

    need_margin = bool(active_sub_set & {"融資金額", "融資比率", "融券張數"})
    need_taifex = "十大未沖" in active_sub_set
    is_stock = target_mode == "個股 (富邦)"

    # --- 抓取資料 ---
    with st.spinner("正在載入行情資料..."):
        if target_mode == "加權指數 (TSE)":
            df = fetch_twse_index_and_turnover(months_back=12)
            title_name = "加權指數 (TSE)"
        elif target_mode == "櫃買指數 (OTC)":
            df = fetch_tpex_index_and_turnover(months_back=12)
            title_name = "櫃買指數 (OTC)"
        else:
            if not stock_id:
                st.warning("請輸入台股代號。")
                return
            df = fetch_fubon_kline(stock_id, adjusted=use_adj, count=320)
            title_name = f"{stock_id}（富邦{'還原' if use_adj else ''}日線）"

    if df.empty or len(df) < 10:
        st.error("無法取得行情資料，請檢查代號或稍後重試。")
        return

    # --- 按需載入融資券 ---
    if need_margin:
        if is_stock:
            with st.spinner(f"載入富邦 {stock_id} 融資融券..."):
                df_m = fetch_fubon_stock_margin(stock_id, days_back=360)
                if not df_m.empty:
                    df = pd.merge(df, df_m, on="Date", how="left")
                    df["MarginAmount"] = df["MarginShares"] * df["Close"] * 1000.0
        else:
            fetch_dates = df["Date"].tail(display_bars + 25).tolist()
            prog = st.progress(0, text="向交易所載入每日信用交易統計（首次載入後自動快取）...")
            m_records = []
            for idx, d in enumerate(fetch_dates):
                info = (
                    fetch_twse_margin_day(d.strftime("%Y%m%d"))
                    if target_mode == "加權指數 (TSE)"
                    else fetch_tpex_margin_day(d.strftime("%Y/%m/%d"))
                )
                if info:
                    m_records.append({"Date": d, **info})
                prog.progress((idx + 1) / len(fetch_dates))
                time.sleep(0.08)
            prog.empty()
            if m_records:
                df = pd.merge(df, pd.DataFrame(m_records), on="Date", how="left")

    # --- 按需載入期交所十大未沖 ---
    if need_taifex and not is_stock:
        with st.spinner("向期交所載入十大交易人未沖銷部位..."):
            df_t = fetch_taifex_top10(days_back=260, contract_mode=taifex_contract)
            if not df_t.empty:
                df = pd.merge(df, df_t, on="Date", how="left")

    # --- 計算全部蘭弦指標 ---
    df_calc, wave_segments, meta = compute_lanxian_indicators(df)
    df_view = df_calc.tail(display_bars).reset_index(drop=True)
    visible_dates = set(df_view["DateStr"].values)

    # --- 頂部即時狀態列 ---
    last = df_view.iloc[-1]
    prev = df_view.iloc[-2] if len(df_view) >= 2 else last
    chg = last["Close"] - prev["Close"]
    chg_pct = (chg / prev["Close"] * 100.0) if prev["Close"] else 0.0

    ju_txt = f"{meta['last_ju_val']:,.0f} ({meta['last_ju_date']})" if pd.notna(meta["last_ju_val"]) else "N/A"
    jd_txt = f"{meta['last_jd_val']:,.0f} ({meta['last_jd_date']})" if pd.notna(meta["last_jd_val"]) else "N/A"
    amt_b = last["Amount"] / 1e8 if pd.notna(last["Amount"]) else np.nan

    k1, k2, k3, k4, k5, k6 = st.columns(6)
    k1.metric(f"{title_name} ({last['DateStr']})", f"{last['Close']:,.2f}", f"{chg:+,.2f} ({chg_pct:+.2f}%)")
    k2.metric("當月均價", f"{last['MonthlyAvg']:,.0f}" if pd.notna(last["MonthlyAvg"]) else "N/A")
    k3.metric("起跳區域", ju_txt)
    k4.metric("起墜區域", jd_txt)
    k5.metric("恐慌下軌", f"{last['PanicDown']:,.0f}" if pd.notna(last["PanicDown"]) else "N/A")
    k6.metric("成交金額(億)", f"{amt_b:,.2f}" if pd.notna(amt_b) else "N/A")

    # --- 動態配置子圖高度 ---
    n_subs = len(active_sub_list)
    total_rows = 1 + n_subs
    if n_subs == 0:
        row_heights, fig_height = [1.0], 600
    elif n_subs == 1:
        row_heights, fig_height = [0.74, 0.26], 720
    elif n_subs == 2:
        row_heights, fig_height = [0.62, 0.19, 0.19], 840
    else:
        row_heights, fig_height = [0.52, 0.16, 0.16, 0.16], 950

    subplot_titles = [f"{title_name} 日線（{main_mode}）"] + [f"附圖：{m}" for m in active_sub_list]

    fig = make_subplots(
        rows=total_rows,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.025,
        row_heights=row_heights,
        subplot_titles=subplot_titles,
    )

    x_vals = df_view["DateStr"].values

    # --- 主圖繪製 ---
    if main_mode == "主圖指標":
        if show_settle:
            for dt_s in df_view.loc[df_view["IsSettlement"], "DateStr"]:
                fig.add_vrect(
                    x0=dt_s,
                    x1=dt_s,
                    line_width=1.5,
                    line_color="rgba(255, 255, 255, 0.75)",
                    fillcolor="rgba(255, 255, 255, 0.12)",
                    row=1,
                    col=1,
                )

        if show_ju:
            add_zone_overlay(
                fig,
                x_vals,
                df_view["JU_Low"].values,
                df_view["JU_High"].values,
                fillcolor="rgba(180, 180, 180, 0.18)",
                marker_symbol="triangle-up-open",
                marker_color="#aaaaaa",
                name="起跳區域",
                row=1,
            )

        if show_jd:
            add_zone_overlay(
                fig,
                x_vals,
                df_view["JD_Low"].values,
                df_view["JD_High"].values,
                fillcolor="rgba(180, 180, 180, 0.18)",
                marker_symbol="triangle-down-open",
                marker_color="#aaaaaa",
                name="起墜區域",
                row=1,
            )

    fig.add_trace(
        go.Candlestick(
            x=x_vals,
            open=df_view["Open"],
            high=df_view["High"],
            low=df_view["Low"],
            close=df_view["Close"],
            increasing_line_color="#ff3b30",
            increasing_fillcolor="#ff3b30",
            decreasing_line_color="#00c853",
            decreasing_fillcolor="#00c853",
            name="K線",
        ),
        row=1,
        col=1,
    )

    if main_mode == "主圖指標":
        if show_deduct:
            fig.add_trace(
                go.Scatter(
                    x=x_vals,
                    y=df_view["DeductLine"],
                    mode="lines",
                    line=dict(color="#ffffff", width=1.4, dash="dot"),
                    name="扣底白線",
                ),
                row=1,
                col=1,
            )

        if show_mavg:
            fig.add_trace(
                go.Scatter(
                    x=x_vals,
                    y=df_view["MonthlyAvg"],
                    mode="lines",
                    line=dict(color="#ffeb3b", width=1.5, dash="dot"),
                    name="當月均價",
                ),
                row=1,
                col=1,
            )

        if show_ma55_up:
            fig.add_trace(
                go.Scatter(
                    x=x_vals,
                    y=df_view["MA55_Up"],
                    mode="lines",
                    line=dict(color="#ff00ff", width=2.0),
                    name="上升季線",
                ),
                row=1,
                col=1,
            )

        if show_ma55_down:
            fig.add_trace(
                go.Scatter(
                    x=x_vals,
                    y=df_view["MA55_Down"],
                    mode="lines",
                    line=dict(color="#00e5ff", width=2.0),
                    name="下降季線",
                ),
                row=1,
                col=1,
            )

        if show_panic:
            fig.add_trace(
                go.Scatter(
                    x=x_vals,
                    y=df_view["PanicDown"],
                    mode="lines",
                    line=dict(color="#888888", width=1.5, dash="dot"),
                    name="恐慌下軌",
                ),
                row=1,
                col=1,
            )

        if show_center_mid:
            fig.add_trace(
                go.Scatter(
                    x=x_vals,
                    y=df_view["CenterMid"],
                    mode="lines",
                    line=dict(color="#ba68c8", width=1.2),
                    name="中心軸線",
                ),
                row=1,
                col=1,
            )

        if show_center_up:
            fig.add_trace(
                go.Scatter(
                    x=x_vals,
                    y=df_view["CenterUp"],
                    mode="lines",
                    line=dict(color="#ef9a9a", width=1.2, dash="dash"),
                    name="中心上軌",
                ),
                row=1,
                col=1,
            )

        if show_wave and wave_segments:
            wx, wy = [], []
            for seg in wave_segments:
                if seg["x0"] in visible_dates and seg["x1"] in visible_dates:
                    wx.extend([seg["x0"], seg["x1"], None])
                    wy.extend([seg["y0"], seg["y1"], None])
            if wx:
                fig.add_trace(
                    go.Scatter(
                        x=wx,
                        y=wy,
                        mode="lines",
                        line=dict(color="#ffffff", width=1.4, dash="dot"),
                        name="波浪虛線",
                    ),
                    row=1,
                    col=1,
                )

        if show_ambush and df_view["Ambush"].notna().any():
            fig.add_trace(
                go.Scatter(
                    x=x_vals,
                    y=df_view["Ambush"],
                    mode="markers",
                    marker=dict(symbol="triangle-up", size=12, color="#ffee58", line=dict(color="#000000", width=1)),
                    name="殺出蟄伏",
                ),
                row=1,
                col=1,
            )

    # --- 依序繪製啟用的附圖 ---
    for idx, sub_mode in enumerate(active_sub_list, start=2):
        add_subplot_indicator(fig, df_view, sub_mode, row_idx=idx, is_stock=is_stock)

    # --- 整體黑色看盤風格 ---
    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor="#000000",
        plot_bgcolor="#000000",
        height=fig_height,
        margin=dict(l=10, r=60, t=40, b=20),
        xaxis_rangeslider_visible=False,
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="left", x=0, font=dict(size=11)),
        barmode="overlay",
    )

    fig.update_xaxes(type="category", showgrid=True, gridcolor="#1c1c1c", nticks=12)
    fig.update_yaxes(side="right", showgrid=True, gridcolor="#1c1c1c")

    st.plotly_chart(fig, use_container_width=True)


# 保留別名，方便與 app1~app3 的 render_page() 命名習慣相容
render_page = render_app4

if __name__ == "__main__":
    st.set_page_config(page_title="蘭弦大盤 - app4", layout="wide")
    render_app4()
