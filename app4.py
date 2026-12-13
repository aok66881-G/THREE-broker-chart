import html as html_lib
import io
import json
import re
import time
import warnings
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components
import urllib3
from bs4 import BeautifulSoup

try:
    import common
except ImportError:
    common = None

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
warnings.filterwarnings("ignore")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
}

RANGE_BARS_MAP = {
    "近 3 個月": 65,
    "近 6 個月": 130,
    "近 8 個月": 165,
    "近 1 年": 240,
}

MAIN_INDICATOR_OPTIONS = [
    "結算白框",
    "當月均價",
    "扣底白線",
    "上升季線",
    "下降季線",
    "起跳區域",
    "起墜區域",
    "恐慌下軌",
    "波浪虛線",
    "中心軸線 (1.00)",
    "中心上軌 (1.13)",
    "殺出蟄伏",
]

SUB_INDICATOR_OPTIONS = [
    "成交金額",
    "融資金額",
    "融資比率",
    "融券張數",
    "威廉五五",
    "十大未沖",
    "乖離熱度",
    "不顯示",
]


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


def get_month_starts(months_back: int = 18) -> list[datetime]:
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


def resolve_stock_query(query: str, directory: dict[str, dict]) -> tuple[str, str, list[tuple[str, str]]]:
    q = query.strip()
    if not q:
        return "", "", []
    m_lead = re.match(r"^(\d{4,6}[A-Za-z]?)\s+(.+)$", q)
    if m_lead:
        code = m_lead.group(1).upper()
        name = directory.get(code, {}).get("name") or m_lead.group(2).strip()
        return code, name, [(code, name)]
    q_up = q.upper()
    if q_up in directory:
        return q_up, directory[q_up].get("name", ""), [(q_up, directory[q_up].get("name", ""))]
    if re.fullmatch(r"\d{4,6}[A-Za-z]?", q_up):
        return q_up, "", [(q_up, "")]
    for code, info in directory.items():
        if info.get("name", "").strip().upper() == q_up:
            return code, info["name"], [(code, info["name"])]
    matches = []
    for code, info in directory.items():
        name = info.get("name", "").strip()
        if name and (q_up in name.upper() or q_up in code.upper()):
            matches.append((0 if (name.upper().startswith(q_up) or code.upper().startswith(q_up)) else 1, len(name), code, name))
    matches.sort()
    cands = [(c, n) for _, _, c, n in matches[:25]]
    return (cands[0][0], cands[0][1], cands) if cands else ("", "", [])


@st.cache_resource
def _get_margin_store() -> dict:
    """僅快取有效資券數據，避免限流時鎖住空值"""
    return {}


# ==============================================================================
# 一、富邦 eBrokerDJ（個股日線、個股資券、大盤 OHLC 補齊）
# ==============================================================================
@st.cache_data(ttl=1800, show_spinner=False)
def fetch_fubon_kline(code: str, adjusted: bool = False, count: int = 420) -> pd.DataFrame:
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
        amt = c * v * 1000.0 if (not np.isnan(c) and not np.isnan(v)) else np.nan
        rows.append(
            {"Date": dt, "Open": o, "High": h, "Low": l, "Close": c, "Volume": v, "Amount": amt}
        )
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows).drop_duplicates("Date").sort_values("Date").reset_index(drop=True)


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_fubon_stock_margin(stock_id: str, days_back: int = 480) -> pd.DataFrame:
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
def fetch_twse_index_and_turnover(months_back: int = 18) -> pd.DataFrame:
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
def fetch_tpex_index_and_turnover(months_back: int = 18) -> pd.DataFrame:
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
                            "Amount": safe_float(row[2]) * 1000.0,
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


def fetch_twse_margin_day(ymd: str) -> dict:
    store = _get_margin_store()
    key = ("TWSE", ymd)
    today_ymd = datetime.now().strftime("%Y%m%d")
    if key in store:
        cached_val, ts = store[key]
        if ymd != today_ymd or (time.time() - ts < 1800):
            return cached_val

    url = f"https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN?date={ymd}&selectType=MS&response=json"
    for attempt in range(2):
        try:
            j = requests.get(url, headers=HEADERS, timeout=10, verify=False).json()
            if j.get("stat") != "OK":
                return {}
            rows, today_idx = [], 5
            if j.get("tables"):
                tbl = j["tables"][0]
                fields = tbl.get("fields", [])
                today_idx = next((i for i, f in enumerate(fields) if "今日餘額" in str(f)), 5)
                rows = tbl.get("data", [])
            elif j.get("creditList"):
                rows = j.get("creditList", [])

            margin_amt, short_shares = np.nan, np.nan
            for row in rows:
                label = str(row[0])
                if "融資金額" in label:
                    margin_amt = safe_float(row[today_idx]) * 1000.0
                elif "融券" in label and "交易單位" in label:
                    short_shares = safe_float(row[today_idx])
            if not np.isnan(margin_amt) or not np.isnan(short_shares):
                res = {"MarginAmount": margin_amt, "ShortShares": short_shares}
                store[key] = (res, time.time())
                return res
        except Exception:
            if attempt == 0:
                time.sleep(0.3)
    return {}


def fetch_tpex_margin_day(ymd_slash: str) -> dict:
    store = _get_margin_store()
    key = ("TPEX", ymd_slash)
    today_slash = datetime.now().strftime("%Y/%m/%d")
    if key in store:
        cached_val, ts = store[key]
        if ymd_slash != today_slash or (time.time() - ts < 1800):
            return cached_val

    url = f"https://www.tpex.org.tw/www/zh-tw/margin/balance?date={ymd_slash}&response=json"
    for attempt in range(2):
        try:
            j = requests.get(url, headers=HEADERS, timeout=10, verify=False).json()
            tables = j.get("tables", [])
            if not tables:
                return {}
            summary = tables[0].get("summary", [])
            margin_amt, short_shares = np.nan, np.nan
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
            if not np.isnan(margin_amt) or not np.isnan(short_shares):
                res = {"MarginAmount": margin_amt, "ShortShares": short_shares}
                store[key] = (res, time.time())
                return res
        except Exception:
            if attempt == 0:
                time.sleep(0.3)
    return {}


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_taifex_top10(days_back: int = 380, contract_mode: str = "近月契約") -> pd.DataFrame:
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
        if t_vals.isin(["0", "0.0"]).any():
            df_tx = df_tx[t_vals.isin(["0", "0.0"])]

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
def compute_lanxian_indicators(df: pd.DataFrame) -> tuple[pd.DataFrame, list[dict]]:
    df = df.copy().sort_values("Date").reset_index(drop=True)
    n = len(df)
    if n == 0:
        return df, []

    O = df["Open"].values.astype(float)
    H = df["High"].values.astype(float)
    L = df["Low"].values.astype(float)
    C = df["Close"].values.astype(float)
    V_series = df["Amount"].fillna(df["Volume"]) if "Amount" in df.columns else df["Volume"]
    V = V_series.values.astype(float)

    df["PrevClose"] = pd.Series(C).shift(1)
    df["Change"] = df["Close"] - df["PrevClose"]
    df["ChangePct"] = (df["Change"] / df["PrevClose"].replace(0, np.nan)) * 100.0

    # 1. 當月均價（PLOT2）與結算白框（PLOT1）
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
        monthly_avg[i] = np.nanmean(value1[max(0, i - kn + 1) : i + 1]) if kn > 0 else np.nan

    df["KN"] = kn_arr
    df["IsSettlement"] = is_settlement
    df["MonthlyAvg"] = monthly_avg

    # 2. 扣底白線（PLOT3）
    deduct_line = np.full(n, np.nan)
    if n >= 55:
        deduct_line[n - 55 :] = C[n - 55]
    df["DeductLine"] = deduct_line

    # 3. 55 日季線（PLOT4 上升／PLOT5 下降，銜接轉折點避免 1 根空隙）
    ma55 = pd.Series(C).rolling(55).mean().values
    ma55_up = np.full(n, np.nan)
    ma55_dn = np.full(n, np.nan)
    for i in range(1, n):
        if np.isnan(ma55[i]):
            continue
        is_up = (not np.isnan(ma55[i - 1])) and (ma55[i] > ma55[i - 1])
        if is_up:
            ma55_up[i] = ma55[i]
            if np.isnan(ma55_up[i - 1]) and not np.isnan(ma55[i - 1]):
                ma55_up[i - 1] = ma55[i - 1]
        else:
            ma55_dn[i] = ma55[i]
            if np.isnan(ma55_dn[i - 1]) and not np.isnan(ma55[i - 1]):
                ma55_dn[i - 1] = ma55[i - 1]

    df["MA55"] = ma55
    df["MA55_Up"] = ma55_up
    df["MA55_Down"] = ma55_dn

    # 4. 恐慌下軌（PLOT45 = VALUE2 * 0.92）與選配之中心軸／上軌
    hh89 = pd.Series(H).rolling(89).max()
    ll89 = pd.Series(L).rolling(89).min()
    value2 = ((hh89 + ll89) / 2.0).rolling(13).mean()
    df["CenterMid"] = value2 * 1.00
    df["CenterUp"] = value2 * 1.13
    df["PanicDown"] = value2 * 0.92

    # 5. 起跳區域（Plot43 = VALUE16）與起墜區域（Plot44 = VALUE18）
    ju_line = np.full(n, np.nan)
    jd_line = np.full(n, np.nan)
    ju_count = jd_count = 0
    val16 = val18 = np.nan

    for i in range(1, n):
        cond41 = (L[i] > H[i - 1]) and ((C[i] >= (H[i] + L[i]) / 2.0) or (C[i] >= O[i])) and (H[i] >= H[i - 1])
        cond42 = (H[i] < L[i - 1]) and ((C[i] <= (H[i] + L[i]) / 2.0) or (C[i] <= O[i])) and (L[i] <= L[i - 1])

        if cond41:
            jd_count = 0
            ju_count += 1
            if ju_count == 1:
                val16 = max(O[i - 1], C[i - 1])

        if cond42:
            ju_count = 0
            jd_count += 1
            if jd_count == 1:
                val18 = min(O[i - 1], C[i - 1])

        if ju_count > 0 and i >= 2 and (C[i] < val16) and (C[i - 1] < val16) and (C[i - 2] < val16):
            ju_count = 0
        if jd_count > 0 and i >= 2 and (C[i] > val18) and (C[i - 1] > val18) and (C[i - 2] > val18):
            jd_count = 0

        if ju_count > 0:
            ju_line[i] = val16
        if jd_count > 0:
            jd_line[i] = val18

    df["JU_Line"] = ju_line
    df["JD_Line"] = jd_line

    # 6. 殺出蟄伏（Condition43）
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

    # 7. 波浪虛線（plotline 6 & 7）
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
            if H1Date >= L1Date:
                if H2 > 0 and L2 > 0 and BNO >= 2 and ANO >= 2:
                    wave_segments.append({"i0": BNO - 2, "y0": float(L1), "i1": ANO - 2, "y1": float(H1)})
                value71 = 1

        if L[i - 2] == l_min5 and L[i - 1] > L[i - 2] and (value71 == 1 or L[i - 2] < L1):
            L3, L2, L1 = L2, L1, L[i - 2]
            L3Date, L2Date, L1Date = L2Date, L1Date, date_ints[i - 2]
            BBBNO, BBNO, BNO = BBNO, BNO, i
            if L1Date >= H1Date:
                if H2 > 0 and L2 > 0 and ANO >= 2 and BNO >= 2:
                    wave_segments.append({"i0": ANO - 2, "y0": float(H1), "i1": BNO - 2, "y1": float(L1)})
                value71 = 2

    # 8. 附圖指標
    df["Amount_MA55"] = df["Amount"].rolling(55).mean()

    hh55 = pd.Series(H).rolling(55).max()
    ll55 = pd.Series(L).rolling(55).min()
    percent_r55 = (s_c - ll55) / (hh55 - ll55).replace(0, np.nan) * 100.0
    df["Call_5W"] = percent_r55 - 50.0  # Call_5W = PercentR(55) - 50

    b8 = (s_c / s_c.rolling(8).mean() - 1.0) * 100.0
    b21 = (s_c / s_c.rolling(21).mean() - 1.0) * 100.0
    b55 = (s_c / s_c.rolling(55).mean() - 1.0) * 100.0
    df["HeatBias"] = b8 + b21 + b55
    df["HeatHot"] = np.where((df["HeatBias"] > 50) & (df["HeatBias"] > df["HeatBias"].shift(1)), df["HeatBias"], np.nan)

    if "MarginAmount" in df.columns:
        df["MarginDiff"] = df["MarginAmount"].diff().fillna(0.0)
        df["MarginRatio5"] = (df["MarginAmount"] / df["Amount"].replace(0, np.nan)).rolling(5).mean()
    else:
        df["MarginAmount"] = np.nan
        df["MarginDiff"] = np.nan
        df["MarginRatio5"] = np.nan

    if "ShortShares" in df.columns:
        df["ShortBench21"] = df["ShortShares"].shift(1).rolling(21).max()
    else:
        df["ShortShares"] = np.nan
        df["ShortBench21"] = np.nan

    if "TAIFEX_Buy" in df.columns and "TAIFEX_Sell" in df.columns:
        v11 = df["TAIFEX_Buy"].astype(float).values
        v12 = df["TAIFEX_Sell"].astype(float).values * -1.0
        v61 = v11 + v12
        ma8 = s_c.rolling(8).mean()
        ma8_up = (ma8 >= ma8.shift(1)).values
        valid_v61 = ~np.isnan(v61)
        v62 = np.where(
            ~valid_v61,
            np.nan,
            np.where(ma8_up, np.where(v61 >= 0, v61, 0.0), np.where(v61 <= 0, v61, 0.0)),
        )
        v62_ma13 = pd.Series(v62).rolling(13).mean().values
        df["TAIFEX_BuyPlot"] = v11
        df["TAIFEX_SellPlot"] = v12
        df["FutureDemand"] = np.where(np.isnan(v62_ma13), np.nan, np.where(v62_ma13 < 0, v62_ma13 * 8.0, 0.0))
    else:
        df["TAIFEX_BuyPlot"] = np.nan
        df["TAIFEX_SellPlot"] = np.nan
        df["FutureDemand"] = np.nan

    df["DateStr"] = date_strs
    wds = ["一", "二", "三", "四", "五", "六", "日"]
    df["Weekday"] = df["Date"].dt.day_of_week.map(lambda i: wds[i])
    return df, wave_segments


# ==============================================================================
# 四、ECharts XQ 風格看盤元件（與 app.py 視覺完全一致）
# ==============================================================================
def _num_or_none(v, digits: int = 2):
    if v is None or pd.isna(v) or np.isinf(v):
        return None
    return round(float(v), digits)


ECHARTS_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8"/>
<script src="https://cdn.jsdelivr.net/npm/echarts@5.5.0/dist/echarts.min.js"></script>
<style>
  * { box-sizing:border-box; margin:0; padding:0; }
  body { background:#000; color:#E8EAED; font-family:"Microsoft JhengHei",Consolas,monospace; overflow:hidden; user-select:none; }
  .wrapper { width:100%; height:__WRAPPER_H__px; display:flex; flex-direction:column; background:#000; border:1px solid #3A3D45; }
  .top-header { height:34px; background:#08090C; border-bottom:1px solid #2A2D35; padding:0 10px; display:flex; align-items:center; justify-content:space-between; font-size:14px; white-space:nowrap; overflow:hidden; }
  .top-left { display:flex; align-items:center; gap:10px; overflow:hidden; }
  .stock-title { color:#FFD54F; font-weight:700; font-size:15px; }
  .tag-mode { color:#82B1FF; background:#132036; border:1px solid #2B4570; padding:1px 6px; border-radius:3px; font-size:12px; font-weight:700; }
  .date-txt { color:#FFF; font-weight:700; }
  .kv-lbl { color:#C5CAE9; margin-right:2px; }
  .val-up { color:#FF4444; font-weight:700; }
  .val-dn { color:#00E676; font-weight:700; }
  .val-eq { color:#FFF; font-weight:700; }
  .btn-toggle { background:#1E2430; color:#FFF; border:1px solid #5C667A; border-radius:3px; padding:3px 9px; font-size:12px; cursor:pointer; flex-shrink:0; }
  .btn-toggle:hover { background:#2A3242; }
  .ind-bar { height:26px; background:#000; border-bottom:1px solid #2B1A1A; padding:0 10px; display:flex; align-items:center; gap:14px; font-size:12.5px; font-weight:700; white-space:nowrap; overflow:hidden; }
  .ind-empty { color:#788192; font-weight:400; font-size:12px; }
  .chart-area { position:relative; width:100%; height:__CHART_H__px; background:#000; }
  #main-chart { width:100%; height:100%; }
  .sub-strip { position:absolute; left:0; right:70px; height:24px; background:rgba(12,13,18,0.94); border-top:1px solid #7A2929; border-bottom:1px solid #2A2D35; padding:0 10px; display:flex; align-items:center; gap:12px; font-size:12.5px; pointer-events:none; z-index:5; white-space:nowrap; overflow:hidden; }
  .b-tag { color:#B0BEC5; }
  .b-stat { color:#D0D4DC; }
  .b-name { background:#191D26; border:1px solid #4A5162; color:#FFF; padding:1px 8px; font-weight:700; border-radius:2px; }
  #inquiry-box { display:none; position:absolute; top:20px; left:58%; width:255px; background:rgba(8,9,12,0.96); border:2px solid #9AA0A6; box-shadow:0 6px 22px rgba(0,0,0,0.85); z-index:20; font-size:12px; }
  .inq-header { background:linear-gradient(180deg,#CFD6DF,#99A3B0); color:#111; font-weight:700; padding:3px 8px; display:flex; justify-content:space-between; align-items:center; cursor:move; }
  .inq-close { background:#D32F2F; color:#FFF; border:none; width:18px; height:18px; line-height:16px; font-weight:700; cursor:pointer; border-radius:2px; }
  .inq-body { padding:4px 8px 6px 8px; }
  .inq-row { display:flex; justify-content:space-between; align-items:center; padding:1px 0; border-bottom:1px solid #1C1F26; }
  .inq-row:last-child { border-bottom:none; }
  .inq-lbl { color:#CFD8DC; }
  .inq-val { color:#FFF; font-family:Consolas,monospace; font-weight:700; }
  .inq-sep { height:1px; background:#454A54; margin:3px 0; }
  .inq-grp { border:1px solid #7A2929; background:rgba(30,12,12,0.35); padding:2px 5px; margin-top:3px; }
  .inq-grp-title { color:#FFD54F; font-size:11px; font-weight:700; border-bottom:1px solid #3A2222; padding-bottom:1px; margin-bottom:1px; }
</style>
</head>
<body>
<div class="wrapper">
  <div class="top-header">
    <div class="top-left" id="top-info"></div>
    <button class="btn-toggle" id="toggle-inq-btn">開啟 查價視窗</button>
  </div>
  <div class="ind-bar" id="ind-bar"></div>
  <div class="chart-area">
    <div id="main-chart"></div>
    __STRIPS_HTML__
    <div id="inquiry-box">
      <div class="inq-header" id="inq-drag-handle">
        <span>查價</span>
        <button class="inq-close" id="inq-close-btn">×</button>
      </div>
      <div class="inq-body" id="inq-body"></div>
    </div>
  </div>
</div>
<script>
const P = __DATA_JSON__;
const records = P.records;
const activeMain = P.activeMain;
const activeSubs = P.activeSubs;
const layout = P.layout;
const dates = records.map(r => r.date);
const ohlc = records.map(r => [r.open, r.close, r.low, r.high]);

const fNum = (v, d=2) => (v===null||v===undefined||Number.isNaN(v)) ? "--" : Number(v).toLocaleString("en-US", {minimumFractionDigits:d, maximumFractionDigits:d});
const fInt = v => (v===null||v===undefined||Number.isNaN(v)) ? "--" : Math.round(v).toLocaleString("en-US");
const fSInt = v => (v===null||v===undefined||Number.isNaN(v)) ? "--" : ((Math.round(v)>0?"+":"") + Math.round(v).toLocaleString("en-US"));
const fAmt = v => {
  if (v===null||v===undefined||Number.isNaN(v)) return "--";
  const a = Math.abs(v);
  if (a >= 1e8) return (v/1e8).toLocaleString("en-US", {minimumFractionDigits:2, maximumFractionDigits:2}) + " 億";
  if (a >= 1e4) return Math.round(v/1e4).toLocaleString("en-US") + " 萬";
  return Math.round(v).toLocaleString("en-US");
};
const amtAxisFmt = v => {
  const a = Math.abs(v);
  if (a >= 1e9) return Math.round(v/1e9) + "B";
  if (a >= 1e8) return (v/1e8).toFixed(1) + "億";
  if (a >= 1e4) return Math.round(v/1e4) + "萬";
  return String(Math.round(v));
};
const kAxisFmt = v => Math.abs(v) >= 1000 ? (v/1000).toFixed(Math.abs(v)>=10000?0:1) + "K" : String(Math.round(v));
const pCls = (v, r) => (v===null||r===null||r===undefined) ? "val-eq" : (v>r ? "val-up" : (v<r ? "val-dn" : "val-eq"));
const arr = up => up ? '<span style="color:#FF4444;margin-left:2px;">↑</span>' : '<span style="color:#00E676;margin-left:2px;">↓</span>';

function hasMain(name) { return activeMain.includes(name); }

function updatePanels(idx) {
  if (idx < 0 || idx >= records.length) return;
  const r = records[idx], prev = idx > 0 ? records[idx - 1] : null, ref = r.prevClose;
  const cCls = r.change > 0 ? "val-up" : (r.change < 0 ? "val-dn" : "val-eq");
  const sg = r.change > 0 ? "+" : "";
  const cTxt = r.change === null ? "--" : `${sg}${fNum(r.change)} (${sg}${fNum(r.changePct)}%)`;
  const volHtml = P.isStock
    ? `<span><span class="kv-lbl">量</span><span class="val-eq">${fInt(r.vol)} 張</span></span>`
    : `<span><span class="kv-lbl">額</span><span class="val-eq">${fAmt(r.amount)}</span></span>`;

  document.getElementById("top-info").innerHTML =
    `<span class="stock-title">${P.titleName}</span>` +
    `<span class="tag-mode">${P.tagLabel}</span>` +
    `<span class="date-txt">${r.date}</span>` +
    `<span><span class="kv-lbl">開</span><span class="${pCls(r.open, ref)}">${fNum(r.open)}</span></span>` +
    `<span><span class="kv-lbl">高</span><span class="${pCls(r.high, ref)}">${fNum(r.high)}</span></span>` +
    `<span><span class="kv-lbl">低</span><span class="${pCls(r.low, ref)}">${fNum(r.low)}</span></span>` +
    `<span><span class="kv-lbl">收</span><span class="${pCls(r.close, ref)}">${fNum(r.close)}${P.isStock ? " 元" : " 點"}</span></span>` +
    volHtml +
    `<span class="${cCls}">${cTxt}</span>`;

  // 主圖指標數值條
  const indItems = [];
  if (hasMain("當月均價")) {
    const up = prev && prev.mavg !== null && r.mavg !== null ? r.mavg >= prev.mavg : null;
    indItems.push(`<span style="color:#FFEB3B">當月均價 ${fNum(r.mavg, P.dec)}${up!==null?arr(up):""}</span>`);
  }
  if (hasMain("扣底白線")) {
    indItems.push(`<span style="color:#FFFFFF">扣底白線 ${fNum(r.deduct, P.dec)}</span>`);
  }
  if (hasMain("上升季線") || hasMain("下降季線")) {
    const isUp = r.ma55Up !== null && (prev ? (prev.ma55 === null || r.ma55 > prev.ma55) : true);
    const col = isUp ? "#FF00FF" : "#00E5FF";
    indItems.push(`<span style="color:${col}">季線55 ${fNum(r.ma55, P.dec)}${r.ma55!==null?arr(isUp):""}</span>`);
  }
  if (hasMain("起跳區域")) {
    indItems.push(`<span style="color:#CFD8DC">起跳區域 ${r.ju !== null ? fNum(r.ju, P.dec) : "N/A"}</span>`);
  }
  if (hasMain("起墜區域")) {
    indItems.push(`<span style="color:#CFD8DC">起墜區域 ${r.jd !== null ? fNum(r.jd, P.dec) : "N/A"}</span>`);
  }
  if (hasMain("恐慌下軌")) {
    indItems.push(`<span style="color:#9E9E9E">恐慌下軌 ${fNum(r.panic, P.dec)}</span>`);
  }
  if (hasMain("中心軸線 (1.00)")) {
    indItems.push(`<span style="color:#BA68C8">中心軸線 ${fNum(r.cmid, P.dec)}</span>`);
  }
  if (hasMain("中心上軌 (1.13)")) {
    indItems.push(`<span style="color:#EF9A9A">中心上軌 ${fNum(r.cup, P.dec)}</span>`);
  }
  if (hasMain("波浪虛線")) {
    indItems.push(`<span style="color:#E0E0E0">波浪虛線 ON</span>`);
  }
  if (hasMain("結算白框")) {
    indItems.push(`<span style="color:#FFF59D">結算白框${r.settle ? " (本日結算)" : ""}</span>`);
  }
  if (hasMain("殺出蟄伏")) {
    indItems.push(`<span style="color:#FFEE58">殺出蟄伏 ${r.ambush !== null ? fNum(r.ambush, P.dec) : "--"}</span>`);
  }

  document.getElementById("ind-bar").innerHTML = indItems.length > 0
    ? indItems.join("")
    : `<span class="ind-empty">主圖指標：目前預設清空（請從左側「主圖指標設定」自由勾選添加）</span>`;

  // 附圖數值條 & 查價窗附圖區塊
  const inqSubBlocks = [];
  activeSubs.forEach((mode, i) => {
    const el = document.getElementById(`strip-${i}`);
    let statHtml = "";
    let grpRows = "";

    if (mode === "成交金額") {
      const cls = r.close >= r.open ? "val-up" : "val-dn";
      statHtml = `<span class="b-stat">成交金額 <span class="${cls}">${fAmt(r.amount)}</span></span><span class="b-stat">55MA <span style="color:#FFEB3B;font-weight:700;">${fAmt(r.amt55)}</span></span>`;
      grpRows = `<div class="inq-row"><span class="inq-lbl">成交金額</span><span class="inq-val ${cls}">${fAmt(r.amount)}</span></div><div class="inq-row"><span class="inq-lbl">55日均額</span><span class="inq-val" style="color:#FFEB3B;">${fAmt(r.amt55)}</span></div>`;
    } else if (mode === "融資金額") {
      const cls = r.mDiff >= 0 ? "val-up" : "val-dn";
      statHtml = `<span class="b-stat">融資餘額 <span class="${cls}">${fAmt(r.mAmt)}</span></span><span class="b-stat">增減 <span class="${cls}">${r.mDiff!==null ? (r.mDiff>0?"+":"") + fAmt(r.mDiff) : "--"}</span></span>`;
      grpRows = `<div class="inq-row"><span class="inq-lbl">融資餘額</span><span class="inq-val ${cls}">${fAmt(r.mAmt)}</span></div><div class="inq-row"><span class="inq-lbl">單日增減</span><span class="inq-val ${cls}">${r.mDiff!==null ? (r.mDiff>0?"+":"") + fAmt(r.mDiff) : "--"}</span></div>`;
    } else if (mode === "融資比率") {
      statHtml = `<span class="b-stat">融資比率(5MA) <span style="color:#FFCA28;font-weight:700;">${fNum(r.mRatio, 3)}</span></span>`;
      grpRows = `<div class="inq-row"><span class="inq-lbl">融資比率(5MA)</span><span class="inq-val" style="color:#FFCA28;">${fNum(r.mRatio, 3)}</span></div>`;
    } else if (mode === "融券張數") {
      statHtml = `<span class="b-stat">融券餘張 <span style="color:#29B6F6;font-weight:700;">${fInt(r.shortSh)}</span></span><span class="b-stat">21日基準 <span style="color:#FF7043;font-weight:700;">${fInt(r.short21)}</span></span>`;
      grpRows = `<div class="inq-row"><span class="inq-lbl">融券餘張</span><span class="inq-val" style="color:#29B6F6;">${fInt(r.shortSh)}</span></div><div class="inq-row"><span class="inq-lbl">融券基準</span><span class="inq-val" style="color:#FF7043;">${fInt(r.short21)}</span></div>`;
    } else if (mode === "威廉五五") {
      const cls = r.w55 >= 0 ? "val-up" : "val-dn";
      statHtml = `<span class="b-stat">威廉五五 <span class="${cls}">${r.w55!==null ? (r.w55>0?"+":"") + fNum(r.w55, 2) : "--"}</span></span>`;
      grpRows = `<div class="inq-row"><span class="inq-lbl">威廉五五</span><span class="inq-val ${cls}">${r.w55!==null ? (r.w55>0?"+":"") + fNum(r.w55, 2) : "--"}</span></div>`;
    } else if (mode === "十大未沖") {
      statHtml = `<span class="b-stat">衍買未沖 <span class="val-up">${fInt(r.txBuy)}</span></span><span class="b-stat">衍賣未沖 <span class="val-dn">${fInt(r.txSell)}</span></span><span class="b-stat">未來需求 <span style="color:#FFC107;font-weight:700;">${fInt(r.fDem)}</span></span>`;
      grpRows = `<div class="inq-row"><span class="inq-lbl">衍買未沖</span><span class="inq-val val-up">${fInt(r.txBuy)}</span></div><div class="inq-row"><span class="inq-lbl">衍賣未沖</span><span class="inq-val val-dn">${fInt(r.txSell)}</span></div><div class="inq-row"><span class="inq-lbl">未來需求</span><span class="inq-val" style="color:#FFC107;">${fInt(r.fDem)}</span></div>`;
    } else if (mode === "乖離熱度") {
      const cls = r.heat > 50 ? "val-up" : "val-eq";
      statHtml = `<span class="b-stat">乖離總和(8+21+55) <span class="${cls}">${fNum(r.heat, 2)}</span></span><span class="b-stat">熱線 <span style="color:#FF9800;">55.00</span></span>`;
      grpRows = `<div class="inq-row"><span class="inq-lbl">乖離總和</span><span class="inq-val ${cls}">${fNum(r.heat, 2)}</span></div>`;
    }

    if (el) {
      el.innerHTML = `<span class="b-tag">合_大盤</span><span class="b-name">${mode}</span>${statHtml}`;
    }
    inqSubBlocks.push(`<div class="inq-grp"><div class="inq-grp-title">${mode}</div>${grpRows}</div>`);
  });

  // 查價視窗主內容
  const mainRows = [];
  if (hasMain("當月均價")) mainRows.push(`<div class="inq-row"><span class="inq-lbl" style="color:#FFEB3B;">當月均價</span><span class="inq-val">${fNum(r.mavg, P.dec)}</span></div>`);
  if (hasMain("扣底白線")) mainRows.push(`<div class="inq-row"><span class="inq-lbl">扣底白線</span><span class="inq-val">${fNum(r.deduct, P.dec)}</span></div>`);
  if (hasMain("上升季線") || hasMain("下降季線")) mainRows.push(`<div class="inq-row"><span class="inq-lbl" style="color:#FF00FF;">季線 55</span><span class="inq-val">${fNum(r.ma55, P.dec)}</span></div>`);
  if (hasMain("起跳區域")) mainRows.push(`<div class="inq-row"><span class="inq-lbl">起跳區域</span><span class="inq-val">${r.ju!==null?fNum(r.ju, P.dec):"--"}</span></div>`);
  if (hasMain("起墜區域")) mainRows.push(`<div class="inq-row"><span class="inq-lbl">起墜區域</span><span class="inq-val">${r.jd!==null?fNum(r.jd, P.dec):"--"}</span></div>`);
  if (hasMain("恐慌下軌")) mainRows.push(`<div class="inq-row"><span class="inq-lbl" style="color:#9E9E9E;">恐慌下軌</span><span class="inq-val">${fNum(r.panic, P.dec)}</span></div>`);

  document.getElementById("inq-body").innerHTML =
    `<div class="inq-row"><span class="inq-lbl">時間</span><span class="inq-val">${r.date}(${r.wd})</span></div>` +
    `<div class="inq-row"><span class="inq-lbl">商品</span><span class="inq-val" style="color:#FFD54F;">${P.titleName}</span></div>` +
    `<div class="inq-row"><span class="inq-lbl">開</span><span class="inq-val ${pCls(r.open, ref)}">${fNum(r.open)}</span></div>` +
    `<div class="inq-row"><span class="inq-lbl">高</span><span class="inq-val ${pCls(r.high, ref)}">${fNum(r.high)}</span></div>` +
    `<div class="inq-row"><span class="inq-lbl">低</span><span class="inq-val ${pCls(r.low, ref)}">${fNum(r.low)}</span></div>` +
    `<div class="inq-row"><span class="inq-lbl">收</span><span class="inq-val ${pCls(r.close, ref)}">${fNum(r.close)}</span></div>` +
    `<div class="inq-row"><span class="inq-lbl">漲跌</span><span class="inq-val ${cCls}">${r.change===null?"--":sg+fNum(r.change)}</span></div>` +
    `<div class="inq-row"><span class="inq-lbl">漲跌幅</span><span class="inq-val ${cCls}">${r.changePct===null?"--":sg+fNum(r.changePct)+"%"}</span></div>` +
    `<div class="inq-row"><span class="inq-lbl">${P.isStock?"成交量":"成交金額"}</span><span class="inq-val">${P.isStock?fInt(r.vol)+" 張":fAmt(r.amount)}</span></div>` +
    (mainRows.length ? `<div class="inq-sep"></div>${mainRows.join("")}` : "") +
    inqSubBlocks.join("");
}

// === 初始化 ECharts ===
const chart = echarts.init(document.getElementById("main-chart"), null, { renderer: "canvas" });

const grids = [{ left: 8, right: 70, top: layout.mainTop, height: layout.mainHeight }];
layout.subGrids.forEach(sg => {
  grids.push({ left: 8, right: 70, top: sg.top, height: sg.height });
});

const totalGrids = grids.length;
const allXIndices = Array.from({ length: totalGrids }, (_, i) => i);

const xAxes = allXIndices.map(idx => ({
  type: "category",
  gridIndex: idx,
  data: dates,
  boundaryGap: true,
  axisLine: { lineStyle: { color: "#444854" } },
  axisTick: { show: idx === totalGrids - 1 },
  axisLabel: { show: idx === totalGrids - 1, color: "#CFD8DC", fontSize: 11 },
  splitLine: { show: true, lineStyle: { color: "#1C1E24", width: 1 } },
  axisPointer: { label: { show: idx === totalGrids - 1, backgroundColor: "#2962FF", color: "#FFF" } }
}));

const yAxes = [
  {
    gridIndex: 0,
    position: "right",
    scale: true,
    axisLabel: { color: "#FFF", fontSize: 11.5, formatter: v => P.isStock ? v.toFixed(1) : Math.round(v) },
    splitLine: { lineStyle: { color: "#221A1A" } },
    axisLine: { show: true, lineStyle: { color: "#444854" } }
  },
  {
    gridIndex: 0,
    position: "left",
    min: 0,
    max: 1,
    show: false
  }
];

const series = [];

// 1. 主圖：結算白框（底層 z=1）
if (hasMain("結算白框")) {
  series.push({
    name: "結算白框",
    type: "bar",
    xAxisIndex: 0,
    yAxisIndex: 1,
    barWidth: "92%",
    silent: true,
    z: 1,
    data: records.map(r => r.settle ? 1 : null),
    itemStyle: { color: "rgba(255,255,255,0.08)", borderColor: "rgba(255,255,255,0.85)", borderWidth: 1.2 }
  });
}

// 2. 主圖：K線（含高低價標註＋選配波浪虛線）
const kSeries = {
  name: "K線",
  type: "candlestick",
  xAxisIndex: 0,
  yAxisIndex: 0,
  z: 5,
  data: ohlc,
  itemStyle: { color: "#FF3B30", color0: "#00E676", borderColor: "#FF3B30", borderColor0: "#00E676" },
  markPoint: {
    symbol: "none",
    label: { color: "#FFF", fontSize: 12, fontWeight: "bold", backgroundColor: "rgba(0,0,0,0.65)", padding: [1, 4] },
    data: [
      { type: "max", valueDim: "highest", label: { position: "top", formatter: p => P.isStock ? p.value.toFixed(2) : Math.round(p.value) } },
      { type: "min", valueDim: "lowest", label: { position: "bottom", formatter: p => P.isStock ? p.value.toFixed(2) : Math.round(p.value) } }
    ]
  }
};

if (hasMain("波浪虛線") && P.waves.length > 0) {
  kSeries.markLine = {
    silent: true,
    symbol: ["none", "none"],
    animation: false,
    lineStyle: { color: "#FFFFFF", width: 1.4, type: "dotted" },
    label: { show: false },
    data: P.waves.map(w => [{ coord: [w.x0, w.y0] }, { coord: [w.x1, w.y1] }])
  };
}
series.push(kSeries);

// 3. 主圖：其餘自行添加之指標
if (hasMain("當月均價")) {
  series.push({ name: "當月均價", type: "line", xAxisIndex: 0, yAxisIndex: 0, z: 6, connectNulls: false, showSymbol: false, data: records.map(r => r.mavg), lineStyle: { color: "#FFEB3B", width: 1.5, type: "dotted" } });
}
if (hasMain("扣底白線")) {
  series.push({ name: "扣底白線", type: "line", xAxisIndex: 0, yAxisIndex: 0, z: 6, connectNulls: false, showSymbol: false, data: records.map(r => r.deduct), lineStyle: { color: "#FFFFFF", width: 1.4, type: "dashed" } });
}
if (hasMain("上升季線")) {
  series.push({ name: "上升季線", type: "line", xAxisIndex: 0, yAxisIndex: 0, z: 6, connectNulls: false, showSymbol: false, data: records.map(r => r.ma55Up), lineStyle: { color: "#FF00FF", width: 2.0 } });
}
if (hasMain("下降季線")) {
  series.push({ name: "下降季線", type: "line", xAxisIndex: 0, yAxisIndex: 0, z: 6, connectNulls: false, showSymbol: false, data: records.map(r => r.ma55Dn), lineStyle: { color: "#00E5FF", width: 2.0 } });
}
if (hasMain("恐慌下軌")) {
  series.push({ name: "恐慌下軌", type: "line", xAxisIndex: 0, yAxisIndex: 0, z: 6, connectNulls: false, showSymbol: false, data: records.map(r => r.panic), lineStyle: { color: "#9E9E9E", width: 1.5, type: "dotted" } });
}
if (hasMain("中心軸線 (1.00)")) {
  series.push({ name: "中心軸線", type: "line", xAxisIndex: 0, yAxisIndex: 0, z: 6, connectNulls: false, showSymbol: false, data: records.map(r => r.cmid), lineStyle: { color: "#BA68C8", width: 1.3 } });
}
if (hasMain("中心上軌 (1.13)")) {
  series.push({ name: "中心上軌", type: "line", xAxisIndex: 0, yAxisIndex: 0, z: 6, connectNulls: false, showSymbol: false, data: records.map(r => r.cup), lineStyle: { color: "#EF9A9A", width: 1.2, type: "dashed" } });
}
if (hasMain("起跳區域")) {
  series.push({
    name: "起跳區域",
    type: "scatter",
    xAxisIndex: 0,
    yAxisIndex: 0,
    z: 7,
    symbol: "path://M0,-6 L5,4 L-5,4 Z",
    symbolSize: 7,
    itemStyle: { color: "transparent", borderColor: "#B0BEC5", borderWidth: 1.2 },
    data: records.map(r => r.ju)
  });
}
if (hasMain("起墜區域")) {
  series.push({
    name: "起墜區域",
    type: "scatter",
    xAxisIndex: 0,
    yAxisIndex: 0,
    z: 7,
    symbol: "path://M-5,-4 L5,-4 L0,6 Z",
    symbolSize: 7,
    itemStyle: { color: "transparent", borderColor: "#B0BEC5", borderWidth: 1.2 },
    data: records.map(r => r.jd)
  });
}
if (hasMain("殺出蟄伏")) {
  series.push({
    name: "殺出蟄伏",
    type: "scatter",
    xAxisIndex: 0,
    yAxisIndex: 0,
    z: 8,
    symbol: "triangle",
    symbolSize: 11,
    itemStyle: { color: "#FFEE58", borderColor: "#000", borderWidth: 1 },
    data: records.map(r => r.ambush)
  });
}

// 4. 附圖 1~3
activeSubs.forEach((mode, i) => {
  const gIdx = i + 1;
  const yIdx = 2 + i;
  const baseY = {
    gridIndex: gIdx,
    position: "right",
    scale: true,
    splitNumber: 3,
    axisLabel: { color: "#CFD8DC", fontSize: 11 },
    splitLine: { lineStyle: { color: "#1B1D24" } },
    axisLine: { show: true, lineStyle: { color: "#444854" } }
  };

  if (mode === "成交金額") {
    baseY.scale = false;
    baseY.axisLabel.formatter = amtAxisFmt;
    yAxes.push(baseY);
    series.push({
      name: "成交金額",
      type: "bar",
      xAxisIndex: gIdx,
      yAxisIndex: yIdx,
      barMaxWidth: 8,
      data: records.map(r => ({ value: r.amount, itemStyle: { color: r.close >= r.open ? "#FF3B30" : "#00E676" } }))
    });
    series.push({
      name: "成交金額55MA",
      type: "line",
      xAxisIndex: gIdx,
      yAxisIndex: yIdx,
      showSymbol: false,
      data: records.map(r => r.amt55),
      lineStyle: { color: "#FFEB3B", width: 1.5 }
    });
  } else if (mode === "融資金額") {
    baseY.axisLabel.formatter = amtAxisFmt;
    yAxes.push(baseY);
    series.push({
      name: "融資金額",
      type: "bar",
      xAxisIndex: gIdx,
      yAxisIndex: yIdx,
      barMaxWidth: 8,
      data: records.map(r => ({ value: r.mAmt, itemStyle: { color: (r.mDiff !== null && r.mDiff >= 0) ? "#FF3B30" : "#00E676" } }))
    });
  } else if (mode === "融資比率") {
    baseY.axisLabel.formatter = v => Number(v).toFixed(2);
    yAxes.push(baseY);
    series.push({
      name: "融資比率",
      type: "line",
      xAxisIndex: gIdx,
      yAxisIndex: yIdx,
      showSymbol: false,
      data: records.map(r => r.mRatio),
      lineStyle: { color: "#FFCA28", width: 1.7 }
    });
  } else if (mode === "融券張數") {
    baseY.axisLabel.formatter = kAxisFmt;
    yAxes.push(baseY);
    series.push({
      name: "融券餘張",
      type: "bar",
      xAxisIndex: gIdx,
      yAxisIndex: yIdx,
      barMaxWidth: 8,
      data: records.map(r => r.shortSh),
      itemStyle: { color: "#29B6F6" }
    });
    series.push({
      name: "融券基準",
      type: "line",
      xAxisIndex: gIdx,
      yAxisIndex: yIdx,
      showSymbol: false,
      data: records.map(r => r.short21),
      lineStyle: { color: "#FF7043", width: 1.4, type: "dotted" }
    });
  } else if (mode === "威廉五五") {
    baseY.scale = false;
    baseY.min = -55;
    baseY.max = 55;
    baseY.interval = 50;
    baseY.axisLabel.formatter = v => String(Math.round(v));
    yAxes.push(baseY);
    series.push({
      name: "威廉五五",
      type: "bar",
      xAxisIndex: gIdx,
      yAxisIndex: yIdx,
      barMaxWidth: 8,
      data: records.map(r => ({ value: r.w55, itemStyle: { color: (r.w55 !== null && r.w55 >= 0) ? "#FF3B30" : "#00E676" } })),
      markLine: { silent: true, symbol: "none", lineStyle: { color: "#555B66", type: "dashed", width: 1 }, label: { show: false }, data: [{ yAxis: 0 }] }
    });
  } else if (mode === "十大未沖") {
    baseY.scale = false;
    baseY.axisLabel.formatter = kAxisFmt;
    yAxes.push(baseY);
    series.push({
      name: "衍買未沖",
      type: "bar",
      stack: "taifex",
      xAxisIndex: gIdx,
      yAxisIndex: yIdx,
      barMaxWidth: 8,
      data: records.map(r => r.txBuy),
      itemStyle: { color: "rgba(255,59,48,0.8)" },
      markLine: { silent: true, symbol: "none", lineStyle: { color: "#555B66", type: "dashed", width: 1 }, label: { show: false }, data: [{ yAxis: 0 }] }
    });
    series.push({
      name: "衍賣未沖",
      type: "bar",
      stack: "taifex",
      xAxisIndex: gIdx,
      yAxisIndex: yIdx,
      barMaxWidth: 8,
      data: records.map(r => r.txSell),
      itemStyle: { color: "rgba(0,230,118,0.8)" }
    });
    series.push({
      name: "未來需求",
      type: "line",
      xAxisIndex: gIdx,
      yAxisIndex: yIdx,
      showSymbol: false,
      data: records.map(r => r.fDem),
      lineStyle: { color: "#FFC107", width: 1.4 },
      areaStyle: { color: "rgba(255,193,7,0.32)" }
    });
  } else if (mode === "乖離熱度") {
    baseY.axisLabel.formatter = v => String(Math.round(v));
    yAxes.push(baseY);
    series.push({
      name: "乖離總和",
      type: "line",
      xAxisIndex: gIdx,
      yAxisIndex: yIdx,
      showSymbol: false,
      data: records.map(r => r.heat),
      lineStyle: { color: "#29B6F6", width: 1.5 },
      markLine: {
        silent: true,
        symbol: "none",
        label: { show: false },
        data: [
          { yAxis: 55, lineStyle: { color: "#FF9800", type: "dashed", width: 1 } },
          { yAxis: 0, lineStyle: { color: "#555B66", type: "dashed", width: 1 } }
        ]
      }
    });
    series.push({
      name: "過熱區",
      type: "line",
      xAxisIndex: gIdx,
      yAxisIndex: yIdx,
      showSymbol: false,
      connectNulls: false,
      data: records.map(r => r.heatHot),
      lineStyle: { color: "#FF5252", width: 1.8 },
      areaStyle: { color: "rgba(255,82,82,0.35)" }
    });
  }
});

chart.setOption({
  backgroundColor: "#000",
  animation: false,
  axisPointer: {
    link: [{ xAxisIndex: "all" }],
    lineStyle: { color: "#9AA0A6", width: 1, type: "dashed" },
    crossStyle: { color: "#9AA0A6", width: 1, type: "dashed" }
  },
  tooltip: {
    trigger: "axis",
    axisPointer: { type: "cross" },
    backgroundColor: "transparent",
    borderWidth: 0,
    extraCssText: "display:none !important;",
    formatter: () => ""
  },
  grid: grids,
  xAxis: xAxes,
  yAxis: yAxes,
  dataZoom: [
    { type: "inside", xAxisIndex: allXIndices, start: 0, end: 100 },
    {
      type: "slider",
      xAxisIndex: allXIndices,
      bottom: 6,
      height: 18,
      borderColor: "#333844",
      backgroundColor: "#0D0F14",
      fillerColor: "rgba(64,196,255,0.2)",
      textStyle: { color: "#CFD8DC", fontSize: 10 },
      start: 0,
      end: 100
    }
  ],
  series
});

if (records.length > 0) updatePanels(records.length - 1);
chart.on("updateAxisPointer", e => {
  if (e.axesInfo && e.axesInfo.length > 0 && typeof e.axesInfo[0].value === "number") {
    updatePanels(e.axesInfo[0].value);
  }
});
window.addEventListener("resize", () => chart.resize());

// 查價浮動視窗開關與拖曳
const inqBox = document.getElementById("inquiry-box");
const tBtn = document.getElementById("toggle-inq-btn");
const setVis = v => {
  inqBox.style.display = v ? "block" : "none";
  tBtn.textContent = v ? "隱藏 查價視窗" : "開啟 查價視窗";
};
tBtn.addEventListener("click", () => setVis(inqBox.style.display === "none" || inqBox.style.display === ""));
document.getElementById("inq-close-btn").addEventListener("click", () => setVis(false));
let drag = false, ox = 0, oy = 0;
document.getElementById("inq-drag-handle").addEventListener("mousedown", e => {
  drag = true;
  ox = e.clientX - inqBox.offsetLeft;
  oy = e.clientY - inqBox.offsetTop;
});
document.addEventListener("mousemove", e => {
  if (!drag) return;
  const p = inqBox.parentElement;
  inqBox.style.left = Math.max(0, Math.min(e.clientX - ox, p.clientWidth - inqBox.offsetWidth)) + "px";
  inqBox.style.top = Math.max(0, Math.min(e.clientY - oy, p.clientHeight - inqBox.offsetHeight)) + "px";
});
document.addEventListener("mouseup", () => { drag = false; });
</script>
</body>
</html>
"""


def render_lanxian_echarts(
    title_name: str,
    tag_label: str,
    is_stock: bool,
    df_calc: pd.DataFrame,
    view_start: int,
    wave_segments: list[dict],
    active_main: list[str],
    active_subs: list[str],
) -> None:
    df_view = df_calc.iloc[view_start:].reset_index(drop=True)
    all_dates = df_calc["DateStr"].values

    records = []
    for _, r in df_view.iterrows():
        records.append(
            {
                "date": r["DateStr"],
                "wd": r["Weekday"],
                "open": _num_or_none(r["Open"], 2),
                "high": _num_or_none(r["High"], 2),
                "low": _num_or_none(r["Low"], 2),
                "close": _num_or_none(r["Close"], 2),
                "prevClose": _num_or_none(r["PrevClose"], 2),
                "change": _num_or_none(r["Change"], 2),
                "changePct": _num_or_none(r["ChangePct"], 2),
                "vol": _num_or_none(r["Volume"], 0),
                "amount": _num_or_none(r["Amount"], 0),
                "amt55": _num_or_none(r["Amount_MA55"], 0),
                "settle": bool(r["IsSettlement"]),
                "mavg": _num_or_none(r["MonthlyAvg"], 2),
                "deduct": _num_or_none(r["DeductLine"], 2),
                "ma55": _num_or_none(r["MA55"], 2),
                "ma55Up": _num_or_none(r["MA55_Up"], 2),
                "ma55Dn": _num_or_none(r["MA55_Down"], 2),
                "ju": _num_or_none(r["JU_Line"], 2),
                "jd": _num_or_none(r["JD_Line"], 2),
                "panic": _num_or_none(r["PanicDown"], 2),
                "cmid": _num_or_none(r["CenterMid"], 2),
                "cup": _num_or_none(r["CenterUp"], 2),
                "ambush": _num_or_none(r["Ambush"], 2),
                "mAmt": _num_or_none(r["MarginAmount"], 0),
                "mDiff": _num_or_none(r["MarginDiff"], 0),
                "mRatio": _num_or_none(r["MarginRatio5"], 4),
                "shortSh": _num_or_none(r["ShortShares"], 0),
                "short21": _num_or_none(r["ShortBench21"], 0),
                "w55": _num_or_none(r["Call_5W"], 2),
                "txBuy": _num_or_none(r["TAIFEX_BuyPlot"], 0),
                "txSell": _num_or_none(r["TAIFEX_SellPlot"], 0),
                "fDem": _num_or_none(r["FutureDemand"], 0),
                "heat": _num_or_none(r["HeatBias"], 2),
                "heatHot": _num_or_none(r["HeatHot"], 2),
            }
        )

    # 波浪虛線：左邊界精準線性裁切
    waves_payload = []
    for seg in wave_segments:
        i0, y0, i1, y1 = seg["i0"], seg["y0"], seg["i1"], seg["y1"]
        if i1 < view_start or i1 == i0:
            continue
        if i0 < view_start:
            t = (view_start - i0) / float(i1 - i0)
            y_clip = y0 + t * (y1 - y0)
            waves_payload.append({"x0": all_dates[view_start], "y0": round(y_clip, 2), "x1": all_dates[i1], "y1": round(y1, 2)})
        else:
            waves_payload.append({"x0": all_dates[i0], "y0": round(y0, 2), "x1": all_dates[i1], "y1": round(y1, 2)})

    # 動態計算主圖與 0~3 組附圖像素高度
    n_subs = len(active_subs)
    main_top = 14
    main_h = {0: 660, 1: 520, 2: 430, 3: 360}[n_subs]
    sub_strip_h = 24
    sub_plot_h = 132
    sub_gap = 12

    sub_grids = []
    strips_html = []
    cur_y = main_top + main_h + 14
    for i in range(n_subs):
        strips_html.append(f'<div class="sub-strip" id="strip-{i}" style="top:{cur_y}px;"></div>')
        grid_top = cur_y + sub_strip_h + 4
        sub_grids.append({"top": grid_top, "height": sub_plot_h})
        cur_y = grid_top + sub_plot_h + sub_gap

    chart_h = cur_y + 42
    wrapper_h = chart_h + 62

    payload = {
        "titleName": title_name,
        "tagLabel": tag_label,
        "isStock": is_stock,
        "dec": 2 if is_stock else 0,
        "records": records,
        "activeMain": active_main,
        "activeSubs": active_subs,
        "waves": waves_payload,
        "layout": {
            "mainTop": main_top,
            "mainHeight": main_h,
            "subGrids": sub_grids,
        },
    }

    html_code = (
        ECHARTS_HTML_TEMPLATE
        .replace("__WRAPPER_H__", str(wrapper_h))
        .replace("__CHART_H__", str(chart_h))
        .replace("__STRIPS_HTML__", "\n    ".join(strips_html))
        .replace("__DATA_JSON__", json.dumps(payload, ensure_ascii=False))
    )
    components.html(html_code, height=wrapper_h + 8, scrolling=False)


# ==============================================================================
# 五、Streamlit 主畫面（側邊欄控制＋右側全黑 XQ 看盤介面）
# ==============================================================================
def render_app4() -> None:
    with st.sidebar:
        st.markdown("#### 蘭弦大盤設定")
        target_mode = st.radio(
            "標的類型",
            ["加權指數 (TSE)", "櫃買指數 (OTC)", "個股 (富邦)"],
            key="lx_target_mode",
        )

        is_stock = target_mode == "個股 (富邦)"
        stock_id, resolved_name = "", ""
        use_adj = False
        taifex_contract = "近月契約"

        if is_stock:
            directory = common.fetch_tw_stock_directory() if common is not None else {}
            raw_q = st.text_input(
                "股票代號或股名",
                value="2330",
                key="lx_stock_query",
                placeholder="輸入代號或股名（如 2330、台積電）",
            ).strip()
            resolved_code, resolved_name, cands = resolve_stock_query(raw_q, directory)
            if len(cands) > 1:
                clabels = [f"{c} {n}" for c, n in cands]
                resolved_code, resolved_name = cands[clabels.index(st.selectbox("找到多筆股票，請選擇", clabels, index=0))]
            stock_id = resolved_code
            if stock_id:
                st.markdown(
                    f'<div class="resolved-chip">查詢標的：{html_lib.escape(f"{stock_id} {resolved_name}".strip())}</div>',
                    unsafe_allow_html=True,
                )
            use_adj = st.checkbox("使用富邦還原日線", value=False, key="lx_use_adj")
        else:
            taifex_contract = st.radio("十大未沖契約", ["近月契約", "所有契約"], horizontal=True, key="lx_tx_mode")

        range_choice = st.selectbox(
            "統計區間",
            list(RANGE_BARS_MAP.keys()),
            index=1,  # 預設：近 6 個月
            key="lx_range_choice",
        )
        display_bars = RANGE_BARS_MAP[range_choice]

        st.markdown("---")
        st.markdown("#### 主圖指標設定")
        active_main = st.multiselect(
            "主圖疊加指標（預設清空，可自行添加）",
            MAIN_INDICATOR_OPTIONS,
            default=[],
            placeholder="預設清空，點此自行添加...",
            key="lx_active_main",
        )

        st.markdown("---")
        st.markdown("#### 附圖指標設定（自由切換）")
        st.markdown('<div class="subplot-label">附圖 1</div>', unsafe_allow_html=True)
        sub1 = st.selectbox("附圖1", SUB_INDICATOR_OPTIONS, index=0, key="lx_sub1", label_visibility="collapsed")
        st.markdown('<div class="subplot-label">附圖 2</div>', unsafe_allow_html=True)
        sub2 = st.selectbox("附圖2", SUB_INDICATOR_OPTIONS, index=4, key="lx_sub2", label_visibility="collapsed")
        st.markdown('<div class="subplot-label">附圖 3</div>', unsafe_allow_html=True)
        sub3 = st.selectbox("附圖3", SUB_INDICATOR_OPTIONS, index=1, key="lx_sub3", label_visibility="collapsed")

        st.markdown("---")
        if st.button("清除快取並重新抓取", use_container_width=True, key="lx_refresh_btn"):
            st.cache_data.clear()
            _get_margin_store().clear()
            st.rerun()

    active_subs = [s for s in (sub1, sub2, sub3) if s != "不顯示"]
    active_sub_set = set(active_subs)
    need_margin = bool(active_sub_set & {"融資金額", "融資比率", "融券張數"})
    need_taifex = ("十大未沖" in active_sub_set) and (not is_stock)

    # --- 抓取行情資料（固定抓足 18 個月暖機，確保 89+13 日與 55MA 完整）---
    with st.spinner("正在載入日線行情資料..."):
        if target_mode == "加權指數 (TSE)":
            df = fetch_twse_index_and_turnover(months_back=18)
            title_name = "加權指數(TSE)"
            tag_label = "日線圖"
        elif target_mode == "櫃買指數 (OTC)":
            df = fetch_tpex_index_and_turnover(months_back=18)
            title_name = "櫃買指數(OTC)"
            tag_label = "日線圖"
        else:
            if not stock_id:
                st.warning("找不到符合的股票，請在左側輸入正確台股代號或股名。")
                return
            df = fetch_fubon_kline(stock_id, adjusted=use_adj, count=420)
            title_name = f"{resolved_name}({stock_id})" if resolved_name else f"個股({stock_id})"
            tag_label = "富邦還原日線" if use_adj else "富邦日線圖"

    if df.empty or len(df) < 10:
        st.error("無法取得行情資料，請確認代號是否正確或稍後再試。")
        return

    # --- 按需載入融資券 ---
    if need_margin:
        if is_stock:
            with st.spinner(f"載入富邦 {stock_id} 融資融券..."):
                df_m = fetch_fubon_stock_margin(stock_id, days_back=480)
                if not df_m.empty:
                    df = pd.merge(df, df_m, on="Date", how="left")
                    df["MarginAmount"] = df["MarginShares"] * df["Close"] * 1000.0
        else:
            fetch_dates = df["Date"].tail(display_bars + 25).tolist()
            store = _get_margin_store()
            mkt_key = "TWSE" if target_mode == "加權指數 (TSE)" else "TPEX"
            uncached_cnt = sum(
                1
                for d in fetch_dates
                if (mkt_key, d.strftime("%Y%m%d") if mkt_key == "TWSE" else d.strftime("%Y/%m/%d")) not in store
            )
            prog = (
                st.progress(0, text=f"向交易所補齊 {uncached_cnt} 個交易日信用交易統計（完成後自動快取）...")
                if uncached_cnt > 0
                else None
            )
            m_records = []
            fetched_now = 0
            for d in fetch_dates:
                d_key = d.strftime("%Y%m%d") if mkt_key == "TWSE" else d.strftime("%Y/%m/%d")
                was_cached = (mkt_key, d_key) in store
                info = fetch_twse_margin_day(d_key) if mkt_key == "TWSE" else fetch_tpex_margin_day(d_key)
                if info:
                    m_records.append({"Date": d, **info})
                if not was_cached:
                    fetched_now += 1
                    if prog is not None and uncached_cnt > 0:
                        prog.progress(min(fetched_now / uncached_cnt, 1.0))
                    time.sleep(0.14)
            if prog is not None:
                prog.empty()
            if m_records:
                df = pd.merge(df, pd.DataFrame(m_records), on="Date", how="left")

    # --- 按需載入期交所十大交易人未沖銷 ---
    if need_taifex:
        with st.spinner("向期交所載入十大交易人未沖銷部位..."):
            df_t = fetch_taifex_top10(days_back=380, contract_mode=taifex_contract)
            if not df_t.empty:
                df = pd.merge(df, df_t, on="Date", how="left")

    # --- 計算蘭弦指標並渲染 XQ ECharts 圖表 ---
    df_calc, wave_segments = compute_lanxian_indicators(df)
    view_start = max(0, len(df_calc) - display_bars)

    render_lanxian_echarts(
        title_name=title_name,
        tag_label=tag_label,
        is_stock=is_stock,
        df_calc=df_calc,
        view_start=view_start,
        wave_segments=wave_segments,
        active_main=active_main,
        active_subs=active_subs,
    )

    # --- 下方明細表（與 app.py 風格一致）---
    with st.expander("查看日線行情與蘭弦指標明細表（由新到舊）"):
        df_tbl = df_calc.iloc[view_start:].copy()
        show_cols = {
            "DateStr": "日期",
            "Open": "開",
            "High": "高",
            "Low": "低",
            "Close": "收",
            "Amount": "成交金額(億)",
            "MonthlyAvg": "當月均價",
            "MA55": "季線55",
            "PanicDown": "恐慌下軌",
            "Call_5W": "威廉五五",
        }
        out = df_tbl[list(show_cols.keys())].rename(columns=show_cols)
        out["成交金額(億)"] = (out["成交金額(億)"] / 1e8).round(2)
        for col in ("開", "高", "低", "收", "當月均價", "季線55", "恐慌下軌", "威廉五五"):
            out[col] = out[col].round(2)
        st.dataframe(out.iloc[::-1], use_container_width=True, hide_index=True)


render_page = render_app4

if __name__ == "__main__":
    st.set_page_config(page_title="蘭弦大盤 - app4", layout="wide", initial_sidebar_state="expanded")
    if common is not None:
        common.apply_dark_theme()
    render_app4()
