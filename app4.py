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

# ==============================================================================
# 頁面設定（若由主程式 import 呼叫 render_app4()，可略過 set_page_config）
# ==============================================================================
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
    if s in ("", "-", "nan", "None"):
        return np.nan
    try:
        return float(s)
    except ValueError:
        return np.nan


def roc_to_dt(date_str: str):
    """將 115/12/11 或 2026/12/11 轉為 pd.Timestamp"""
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


def get_month_starts(months_back: int = 10) -> list[datetime]:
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
# 一、資料抓取模組：富邦 eBrokerDJ（個股 K 線、個股資券、大盤備援 OHLC）
# ==============================================================================
@st.cache_data(ttl=1800, show_spinner=False)
def fetch_fubon_kline(code: str, adjusted: bool = False, count: int = 260) -> pd.DataFrame:
    """
    從富邦 eBrokerDJ 抓取日 K 線：
    - 個股代碼如 '2330'；大盤加權為 'EB09999'，櫃買指數為 'EB18888'
    - b='A' 為還原日線，b='D' 為未還原日線
    """
    b_param = "A" if adjusted else "D"
    url = f"https://fubon-ebrokerdj.fbs.com.tw/Z/ZC/ZCW/CZKC1.djbcd?a={code}&b={b_param}&c={count}"
    r = requests.get(url, headers=HEADERS, timeout=15, verify=False)
    r.raise_for_status()
    parts = r.text.strip().split(" ")
    if len(parts) < 6:
        return pd.DataFrame()

    dates = parts[0].split(",")
    opens = parts[1].split(",")
    highs = parts[2].split(",")
    lows = parts[3].split(",")
    closes = parts[4].split(",")
    vols = parts[5].split(",")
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
        # 富邦個股量單位為張；成交金額以 收盤價 * 成交張數 * 1000 估算（元）
        amt = c * v * 1000.0 if (not np.isnan(c) and not np.isnan(v)) else np.nan
        rows.append(
            {
                "Date": dt,
                "Open": o,
                "High": h,
                "Low": l,
                "Close": c,
                "Volume": v,
                "Amount": amt,
            }
        )
    df = pd.DataFrame(rows).drop_duplicates(subset=["Date"]).sort_values("Date").reset_index(drop=True)
    return df


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_fubon_stock_margin(stock_id: str, days_back: int = 180) -> pd.DataFrame:
    """從富邦 eBrokerDJ 抓取個股歷史融資餘額（張）與融券餘額（張）"""
    end_dt = datetime.now()
    start_dt = end_dt - timedelta(days=days_back)
    c_str = f"{start_dt.year}-{start_dt.month}-{start_dt.day}"
    d_str = f"{end_dt.year}-{end_dt.month}-{end_dt.day}"
    url = f"https://fubon-ebrokerdj.fbs.com.tw/z/zc/zcn/zcn.djhtm?a={stock_id}&c={c_str}&d={d_str}"
    r = requests.get(url, headers=HEADERS, timeout=15, verify=False)
    r.encoding = "big5"
    soup = BeautifulSoup(r.text, "lxml")

    rows = []
    for tr in soup.find_all("tr"):
        tds = [td.get_text(strip=True) for td in tr.find_all("td")]
        if len(tds) >= 12 and re.match(r"^\d{2,3}/\d{1,2}/\d{1,2}$", tds[0]):
            dt = roc_to_dt(tds[0])
            if pd.isna(dt):
                continue
            # 富邦 zcn 表格欄位：
            # 0:日期 1:資買 2:資賣 3:現償 4:資餘額(張) 5:資增減 6:資限額 7:資使用率
            # 8:券賣 9:券買 10:券償 11:券餘額(張)
            rows.append(
                {
                    "Date": dt,
                    "MarginShares": safe_float(tds[4]),
                    "ShortShares": safe_float(tds[11]),
                }
            )
    if not rows:
        return pd.DataFrame(columns=["Date", "MarginShares", "ShortShares"])
    return pd.DataFrame(rows).drop_duplicates(subset=["Date"]).sort_values("Date").reset_index(drop=True)


# ==============================================================================
# 二、資料抓取模組：證交所 TWSE / 櫃買中心 TPEx / 期交所 TAIFEX 官方公開介面
# ==============================================================================
@st.cache_data(ttl=3600, show_spinner=False)
def fetch_twse_index_and_turnover(months_back: int = 10) -> pd.DataFrame:
    """證交所官方：MI_5MINS_HIST（加權日 OHLC）＋ FMTQIK（每日成交金額與量）"""
    ohlc_rows = []
    amt_rows = []
    for dt_m in get_month_starts(months_back):
        ymd = dt_m.strftime("%Y%m%d")
        # 1. 加權指數開高低收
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

        # 2. 集中市場成交金額（元）與成交股數
        try:
            u2 = f"https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK?date={ymd}&response=json"
            j2 = requests.get(u2, headers=HEADERS, timeout=12, verify=False).json()
            for row in j2.get("data", []):
                d = roc_to_dt(row[0])
                if not pd.isna(d):
                    amt_rows.append(
                        {
                            "Date": d,
                            "Volume": safe_float(row[1]),
                            "Amount": safe_float(row[2]),  # 元
                        }
                    )
        except Exception:
            pass
        time.sleep(0.15)

    df_ohlc = pd.DataFrame(ohlc_rows).drop_duplicates("Date") if ohlc_rows else pd.DataFrame()
    df_amt = pd.DataFrame(amt_rows).drop_duplicates("Date") if amt_rows else pd.DataFrame()
    if df_ohlc.empty:
        return pd.DataFrame()
    df = pd.merge(df_ohlc, df_amt, on="Date", how="left").sort_values("Date").reset_index(drop=True)
    return df


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_tpex_index_and_turnover(months_back: int = 10) -> pd.DataFrame:
    """
    櫃買中心官方：tradingIndex（每日成交金額[仟元轉元]、成交張數、收盤指數）
    OHLC 合併富邦櫃買日線（EB18888），確保開高低完整且無須逐日打上百次 API
    """
    amt_rows = []
    for dt_m in get_month_starts(months_back):
        d_str = dt_m.strftime("%Y/%m/%d")
        try:
            u = f"https://www.tpex.org.tw/www/zh-tw/afterTrading/tradingIndex?date={d_str}&response=json"
            j = requests.get(u, headers=HEADERS, timeout=12, verify=False).json()
            data_list = []
            if "tables" in j and j["tables"]:
                data_list = j["tables"][0].get("data", [])
            elif "aaData" in j:
                data_list = j.get("aaData", [])

            for row in data_list:
                d = roc_to_dt(row[0])
                if not pd.isna(d):
                    # 欄位：日期, 成交張數, 金額(仟元), 筆數, 櫃買指數, 漲跌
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
        time.sleep(0.15)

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
        df = df.drop(columns=["TPExClose"]).sort_values("Date").reset_index(drop=True)
        return df
    elif not df_amt.empty:
        # 若備援 OHLC 無法取得，仍以官方收盤價建構基礎序列
        df_amt["Open"] = df_amt["TPExClose"]
        df_amt["High"] = df_amt["TPExClose"]
        df_amt["Low"] = df_amt["TPExClose"]
        df_amt["Close"] = df_amt["TPExClose"]
        return df_amt.drop(columns=["TPExClose"]).sort_values("Date").reset_index(drop=True)
    return df_ohlc


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_twse_margin_day(ymd: str) -> dict:
    """證交所官方：MI_MARGN 單日信用交易統計（融資金額[元]、融券餘額[張]）"""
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
    """櫃買中心官方：margin/balance 單日上櫃信用交易彙總"""
    url = f"https://www.tpex.org.tw/www/zh-tw/margin/balance?date={ymd_slash}&response=json"
    try:
        j = requests.get(url, headers=HEADERS, timeout=10, verify=False).json()
        tables = j.get("tables", [])
        if not tables:
            return {}
        tbl = tables[0]
        summary = tbl.get("summary", [])
        margin_amt = np.nan
        short_shares = np.nan

        # 優先讀取官方 summary 彙總列
        for s_row in summary:
            row_text = " ".join(str(x) for x in s_row)
            if "融資金額" in row_text or "仟元" in row_text:
                nums = [safe_float(x) for x in s_row if not np.isnan(safe_float(x))]
                if len(nums) >= 5:
                    margin_amt = nums[4] * 1000.0  # 今日餘額(仟元) -> 元
            if "合計" in row_text and "金額" not in row_text:
                nums = [safe_float(x) for x in s_row if not np.isnan(safe_float(x))]
                if len(nums) >= 12:
                    short_shares = nums[11]
        return {"MarginAmount": margin_amt, "ShortShares": short_shares}
    except Exception:
        return {}


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_taifex_top10(days_back: int = 210, contract_mode: str = "所有契約") -> pd.DataFrame:
    """
    期交所官方：largeTraderFutDown（期貨大額交易人未沖銷部位結構表）
    單次查詢上限 30 天，自動分段抓取並篩選 TX（臺股期貨）前十大交易人買賣口數
    """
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
                text = r.content.decode("big5", errors="ignore")
                if "日期" in text and "契約" in text:
                    df_part = pd.read_csv(io.StringIO(text))
                    all_dfs.append(df_part)
        except Exception:
            pass
        cur_start = cur_end + timedelta(days=1)
        time.sleep(0.15)

    if not all_dfs:
        return pd.DataFrame(columns=["Date", "TAIFEX_Buy", "TAIFEX_Sell"])

    raw = pd.concat(all_dfs, ignore_index=True)
    raw.columns = [str(c).strip() for c in raw.columns]

    # 動態定位欄位，避免期交所微調空白造成 KeyError
    col_date = next((c for c in raw.columns if "日期" in c), None)
    col_code = next((c for c in raw.columns if "契約" in c and "名稱" not in c), None)
    if col_code is None:
        col_code = next((c for c in raw.columns if "契約" in c), None)
    col_exp = next((c for c in raw.columns if "到期" in c or "月份" in c), None)
    col_type = next((c for c in raw.columns if "交易人類別" in c or "類別" in c), None)
    col_buy = next((c for c in raw.columns if "前十大" in c and "買方" in c and "特定" not in c and "部位" in c), None)
    col_sell = next((c for c in raw.columns if "前十大" in c and "賣方" in c and "特定" not in c and "部位" in c), None)
    if col_buy is None:
        col_buy = next((c for c in raw.columns if "前十大" in c and "買方" in c and "特定" not in c), None)
    if col_sell is None:
        col_sell = next((c for c in raw.columns if "前十大" in c and "賣方" in c and "特定" not in c), None)

    if not all([col_date, col_code, col_exp, col_buy, col_sell]):
        return pd.DataFrame(columns=["Date", "TAIFEX_Buy", "TAIFEX_Sell"])

    raw[col_code] = raw[col_code].astype(str).str.strip()
    df_tx = raw[raw[col_code].isin(["TX", "臺股期貨"])].copy()

    # 若檔案含「交易人類別(0=一般/全部, 1=特定法人)」，只取全體大額交易人 (0)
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
        # 近月契約：排除 999999 與週契約(含 W)，取每日最早到期月份
        near = df_tx[(df_tx["Exp"] != "999999") & (~df_tx["Exp"].str.contains("W", na=False))]
        res = near.sort_values(["Date", "Exp"]).groupby("Date", as_index=False).first()[
            ["Date", "TAIFEX_Buy", "TAIFEX_Sell"]
        ]

    return res.drop_duplicates("Date").sort_values("Date").reset_index(drop=True)


# ==============================================================================
# 三、蘭弦大盤 XS 指標核心計算引擎（100% 依原程式碼逐行還原）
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
    # 殺出蟄伏使用的量能：大盤優先用成交金額(Amount)，無金額則用成交量(Volume)
    V_series = df["Amount"].fillna(df["Volume"]) if "Amount" in df.columns else df["Volume"]
    V = V_series.values.astype(float)

    # 1. value1 = (O+H+L+C)/4 與 結算日 KN / 當月均價
    value1 = (O + H + L + C) / 4.0
    kn_arr = np.zeros(n, dtype=int)
    monthly_avg = np.full(n, np.nan)
    is_settlement = np.zeros(n, dtype=bool)

    kn = 0
    for i in range(n):
        dt = df["Date"].iloc[i]
        kn += 1
        # XS: DayOfWeek(Date)=3(週三) -> Python weekday()==2；DayOfMonth 15~21 為每月第3個週三
        if dt.weekday() == 2 and 14 < dt.day < 22:
            kn = 0
            is_settlement[i] = True
        kn_arr[i] = kn
        win = max(kn, 1)
        start_idx = max(0, i - win + 1)
        monthly_avg[i] = np.nanmean(value1[start_idx : i + 1])

    df["KN"] = kn_arr
    df["IsSettlement"] = is_settlement
    df["MonthlyAvg"] = monthly_avg

    # 2. 扣底白線 (gettotalbar - currentbar <= 54)
    deduct_line = np.full(n, np.nan)
    if n >= 55:
        val21 = C[n - 55]
        deduct_line[n - 55 :] = val21
    df["DeductLine"] = deduct_line

    # 3. 55 日季線（上升／下降分色）
    ma55 = pd.Series(C).rolling(55).mean()
    df["MA55"] = ma55
    df["MA55_Up"] = np.where(ma55 > ma55.shift(1), ma55, np.nan)
    df["MA55_Down"] = np.where(ma55 <= ma55.shift(1), ma55, np.nan)

    # 4. 中心三軌 VALUE2 = AVERAGE((HIGHEST(H,89)+LOWEST(L,89))/2, 13)
    hh89 = pd.Series(H).rolling(89).max()
    ll89 = pd.Series(L).rolling(89).min()
    value2 = ((hh89 + ll89) / 2.0).rolling(13).mean()
    df["CenterMid"] = value2 * 1.00
    df["CenterUp"] = value2 * 1.13
    df["CenterDown"] = value2 * 0.92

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

        if cond42:
            ju_count = 0
            jd_count += 1
            if jd_count == 1:
                val18 = min(O[i - 1], C[i - 1])
                val19 = O[i]

        if ju_count > 0 and i >= 2:
            if (C[i] < val16) and (C[i - 1] < val16) and (C[i - 2] < val16):
                ju_count = 0
        if jd_count > 0 and i >= 2:
            if (C[i] > val18) and (C[i - 1] > val18) and (C[i - 2] > val18):
                jd_count = 0

        if ju_count > 0:
            ju_low[i] = min(val16, val17)
            ju_high[i] = max(val16, val17)
        if jd_count > 0:
            jd_low[i] = min(val18, val19)
            jd_high[i] = max(val18, val19)

    df["JU_Low"], df["JU_High"] = ju_low, ju_high
    df["JD_Low"], df["JD_High"] = jd_low, jd_high

    # 6. 殺出蟄伏 (Condition43)
    s_l = pd.Series(L)
    s_c = pd.Series(C)
    s_o = pd.Series(O)
    s_v = pd.Series(V)
    cond43 = (
        (s_c > s_o)
        & (s_c > s_l.shift(1))
        & (s_l.shift(2) < s_l.shift(5))
        & (s_l.rolling(3).min() == s_l.rolling(21).min())
        & (s_v.rolling(3).max() == s_v.rolling(21).max())
    )
    cond43_trigger = cond43 & (~cond43.shift(1).fillna(False))
    df["Ambush"] = np.where(cond43_trigger, s_l.rolling(2).min(), np.nan)

    # 7. 波浪虛線（完全還原 XS 5根高低點狀態機）
    wave_segments = []
    H1 = H2 = H3 = 0.0
    L1 = L2 = L3 = 0.0
    H1Date = H2Date = H3Date = 0
    L1Date = L2Date = L3Date = 0
    ANO = AANO = H3NO = 1
    BNO = BBNO = BBBNO = 1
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
                        {
                            "type": "波",
                            "x0": date_strs[BNO - 2],
                            "y0": L1,
                            "x1": date_strs[ANO - 2],
                            "y1": H1,
                        }
                    )
                value71 = 1

        if L[i - 2] == l_min5 and L[i - 1] > L[i - 2] and (value71 == 1 or L[i - 2] < L1):
            L3, L2, L1 = L2, L1, L[i - 2]
            L3Date, L2Date, L1Date = L2Date, L1Date, date_ints[i - 2]
            BBBNO, BBNO, BNO = BBNO, BNO, i
            if L1Date > H1Date:
                if H2 > 0 and L2 > 0 and ANO >= 2 and BNO >= 2:
                    wave_segments.append(
                        {
                            "type": "浪",
                            "x0": date_strs[ANO - 2],
                            "y0": H1,
                            "x1": date_strs[BNO - 2],
                            "y1": L1,
                        }
                    )
                value71 = 2

    # 8. 副圖指標：成交金額 55MA、威廉五五、乖離熱度、資券與十大未沖
    df["Amount_MA55"] = df["Amount"].rolling(55).mean()

    hh55 = pd.Series(H).rolling(55).max()
    ll55 = pd.Series(L).rolling(55).min()
    percent_r55 = (s_c - ll55) / (hh55 - ll55).replace(0, np.nan) * 100.0
    df["Call_5W"] = percent_r55 - 50.0  # Call_5W = PercentR(55) - 50

    # 附加：多週期乖離熱度 VALUE6 = Bias(8)+Bias(21)+Bias(55)
    b8 = (s_c / s_c.rolling(8).mean() - 1.0) * 100.0
    b21 = (s_c / s_c.rolling(21).mean() - 1.0) * 100.0
    b55 = (s_c / s_c.rolling(55).mean() - 1.0) * 100.0
    df["HeatBias"] = b8 + b21 + b55

    # 融資金額 / 融資比率 / 融券基準
    if "MarginAmount" in df.columns:
        df["MarginAmount_MA20"] = df["MarginAmount"].rolling(20).mean()
        ratio = df["MarginAmount"] / df["Amount"].replace(0, np.nan)
        df["MarginRatio5"] = ratio.rolling(5).mean()
    if "ShortShares" in df.columns:
        df["ShortBench21"] = df["ShortShares"].shift(1).rolling(21).max()

    # 十大未沖與「未來需求」
    if "TAIFEX_Buy" in df.columns and "TAIFEX_Sell" in df.columns:
        v11 = df["TAIFEX_Buy"].astype(float)
        v12 = df["TAIFEX_Sell"].astype(float) * -1.0
        v61 = v11 + v12
        ma8 = s_c.rolling(8).mean()
        ma8_up = ma8 >= ma8.shift(1)
        v62 = np.where(ma8_up, np.where(v61 >= 0, v61, 0.0), np.where(v61 <= 0, v61, 0.0))
        v62_ma13 = pd.Series(v62).rolling(13).mean()
        df["TAIFEX_BuyPlot"] = v11
        df["TAIFEX_SellPlot"] = v12
        df["FutureDemand"] = np.where(v62_ma13 < 0, v62_ma13 * 8.0, 0.0)

    df["DateStr"] = date_strs
    return df, wave_segments


# ==============================================================================
# 四、Plotly 繪圖輔助函式
# ==============================================================================
def add_contiguous_fill(fig, x_vals, y_low, y_high, fillcolor, name, row=1, col=1):
    """將帶有 NaN 的起跳／起墜區域切分為連續區段繪製，避免跨區段誤連"""
    valid = (~np.isnan(y_low)) & (~np.isnan(y_high))
    i = 0
    n = len(x_vals)
    first_legend = True
    while i < n:
        if not valid[i]:
            i += 1
            continue
        j = i
        while j < n and valid[j]:
            j += 1
        seg_x = x_vals[i:j]
        seg_lo = y_low[i:j]
        seg_hi = y_high[i:j]
        fig.add_trace(
            go.Scatter(
                x=seg_x,
                y=seg_lo,
                mode="lines",
                line=dict(width=0),
                showlegend=False,
                hoverinfo="skip",
            ),
            row=row,
            col=col,
        )
        fig.add_trace(
            go.Scatter(
                x=seg_x,
                y=seg_hi,
                mode="lines",
                line=dict(width=0),
                fill="tonexty",
                fillcolor=fillcolor,
                name=name,
                showlegend=first_legend,
                hovertemplate=f"{name}<br>上緣: %{{y:.2f}}<extra></extra>",
            ),
            row=row,
            col=col,
        )
        first_legend = False
        i = j


def add_subplot_indicator(fig, df_view: pd.DataFrame, mode: str, row_idx: int, is_stock: bool):
    x = df_view["DateStr"]
    up_bar = df_view["Close"] >= df_view["Open"]
    bar_colors = np.where(up_bar, "#e53935", "#00c853")

    if mode == "成交金額":
        fig.add_trace(
            go.Bar(
                x=x,
                y=df_view["Amount"],
                marker_color=bar_colors,
                name="成交金額",
                showlegend=False,
            ),
            row=row_idx,
            col=1,
        )
        fig.add_trace(
            go.Scatter(
                x=x,
                y=df_view["Amount_MA55"],
                mode="lines",
                line=dict(color="#ffffff", width=1.4),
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
        if "MarginAmount_MA20" in df_view.columns:
            fig.add_trace(
                go.Scatter(
                    x=x,
                    y=df_view["MarginAmount_MA20"],
                    mode="lines",
                    line=dict(color="#ffffff", width=1.4),
                    name="融資20MA",
                    showlegend=False,
                ),
                row=row_idx,
                col=1,
            )
        # 縮放 Y 軸讓融資金額變化更明顯（貼近 XQ 視覺效果）
        valid_m = df_view["MarginAmount"].dropna()
        if len(valid_m) > 0:
            ymin = valid_m.min() * 0.92
            ymax = valid_m.max() * 1.04
            fig.update_yaxes(range=[ymin, ymax], title_text="融資金額", row=row_idx, col=1)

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

    # --- 上方控制列 ---
    c1, c2, c3, c4 = st.columns([1.4, 1.3, 1.1, 1.2])
    with c1:
        target_mode = st.radio("標的類型", ["加權指數 (TSE)", "櫃買指數 (OTC)", "個股 (富邦)"], horizontal=True)
    with c2:
        if target_mode == "個股 (富邦)":
            stock_id = st.text_input("台股代號", value="2330", max_chars=6).strip()
            use_adj = st.checkbox("使用富邦還原日線", value=False)
        else:
            stock_id = ""
            use_adj = False
            taifex_contract = st.selectbox("十大未沖契約", ["所有契約", "近月契約"], index=0)
    with c3:
        display_bars = st.slider("顯示 K 棒天數", min_value=40, max_value=180, value=90, step=10)
    with c4:
        st.write("")
        if st.button("🔄 重新抓取最新資料", use_container_width=True):
            st.cache_data.clear()
            st.rerun()

    # --- 主圖線條開關（預設值對應 XS checkbox）---
    with st.expander("⚙️ 主圖指標顯示開關", expanded=False):
        o1, o2, o3, o4, o5, o6, o7 = st.columns(7)
        show_wave = o1.checkbox("波浪虛線", value=True)
        show_ma55 = o2.checkbox("55MA 季線", value=True)
        show_mavg = o3.checkbox("當月均價", value=True)
        show_deduct = o4.checkbox("扣底白線", value=True)
        show_settle = o5.checkbox("結算黃框", value=True)
        show_zones = o6.checkbox("起跳/起墜/蟄伏", value=True)
        show_center = o7.checkbox("中心三軌", value=False)

    # --- 三個獨立副圖下拉選單（對應截圖紅框）---
    sub_options = ["成交金額", "融資金額", "融資比率", "融券張數", "威廉五五", "十大未沖", "乖離熱度"]
    s1, s2, s3 = st.columns(3)
    sub1 = s1.selectbox("副圖 1", sub_options, index=0)  # 預設：成交金額
    sub2 = s2.selectbox("副圖 2", sub_options, index=1)  # 預設：融資金額
    sub3 = s3.selectbox("副圖 3", sub_options, index=4)  # 預設：威廉五五
    active_subs = {sub1, sub2, sub3}

    need_margin = bool(active_subs & {"融資金額", "融資比率", "融券張數"})
    need_taifex = "十大未沖" in active_subs

    is_stock = target_mode == "個股 (富邦)"

    # --- 抓取資料 ---
    with st.spinner("正在向官方介面／富邦載入行情資料..."):
        if target_mode == "加權指數 (TSE)":
            df = fetch_twse_index_and_turnover(months_back=10)
            title_name = "加權指數 (TSE.TW)"
        elif target_mode == "櫃買指數 (OTC)":
            df = fetch_tpex_index_and_turnover(months_back=10)
            title_name = "櫃買指數 (OTC.TW)"
        else:
            if not stock_id:
                st.warning("請輸入台股代號。")
                return
            df = fetch_fubon_kline(stock_id, adjusted=use_adj, count=260)
            title_name = f"個股 {stock_id}（富邦{'還原' if use_adj else ''}日線）"

    if df.empty or len(df) < 10:
        st.error("無法取得行情資料，請檢查代號是否正確或稍後再試。")
        return

    # --- 按需載入融資券（節省官方每日介面查詢時間）---
    if need_margin:
        if is_stock:
            with st.spinner(f"載入富邦個股 {stock_id} 融資融券..."):
                df_m = fetch_fubon_stock_margin(stock_id, days_back=320)
                if not df_m.empty:
                    df = pd.merge(df, df_m, on="Date", how="left")
                    # 個股融資金額近似值 = 融資餘額(張) * 收盤價 * 1000
                    df["MarginAmount"] = df["MarginShares"] * df["Close"] * 1000.0
        else:
            # 僅抓取「顯示區間 + 25 天基準緩衝」的每日資券
            fetch_dates = df["Date"].tail(display_bars + 25).tolist()
            prog = st.progress(0, text="正在向交易所載入每日信用交易統計（首次載入後將自動快取）...")
            m_records = []
            for idx, d in enumerate(fetch_dates):
                if target_mode == "加權指數 (TSE)":
                    info = fetch_twse_margin_day(d.strftime("%Y%m%d"))
                else:
                    info = fetch_tpex_margin_day(d.strftime("%Y/%m/%d"))
                if info:
                    m_records.append({"Date": d, **info})
                prog.progress((idx + 1) / len(fetch_dates))
                time.sleep(0.08)
            prog.empty()
            if m_records:
                df = pd.merge(df, pd.DataFrame(m_records), on="Date", how="left")

    # --- 按需載入期交所十大交易人 ---
    if need_taifex and not is_stock:
        with st.spinner("正在向期交所載入十大交易人未沖銷部位..."):
            df_t = fetch_taifex_top10(days_back=240, contract_mode=taifex_contract)
            if not df_t.empty:
                df = pd.merge(df, df_t, on="Date", how="left")

    # --- 計算全部蘭弦指標 ---
    df_calc, wave_segments = compute_lanxian_indicators(df)
    df_view = df_calc.tail(display_bars).reset_index(drop=True)
    visible_dates = set(df_view["DateStr"].values)

    # --- 最新數值摘要列 ---
    last = df_view.iloc[-1]
    prev = df_view.iloc[-2] if len(df_view) >= 2 else last
    chg = last["Close"] - prev["Close"]
    chg_pct = (chg / prev["Close"] * 100.0) if prev["Close"] else 0.0

    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric(title_name, f"{last['Close']:,.2f}", f"{chg:+,.2f} ({chg_pct:+.2f}%)")
    m2.metric("當月均價", f"{last['MonthlyAvg']:,.2f}" if pd.notna(last["MonthlyAvg"]) else "N/A")
    m3.metric("55日季線", f"{last['MA55']:,.2f}" if pd.notna(last["MA55"]) else "N/A")
    m4.metric("威廉五五", f"{last['Call_5W']:+.2f}" if pd.notna(last["Call_5W"]) else "N/A")
    amt_b = last["Amount"] / 1e8 if pd.notna(last["Amount"]) else np.nan
    m5.metric("成交金額(億)", f"{amt_b:,.2f}" if pd.notna(amt_b) else "N/A")

    # --- 建立 4 層同步子圖（主圖 + 3 副圖）---
    fig = make_subplots(
        rows=4,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.025,
        row_heights=[0.52, 0.16, 0.16, 0.16],
        subplot_titles=[
            f"{title_name} 日線主圖",
            f"副圖 1：{sub1}",
            f"副圖 2：{sub2}",
            f"副圖 3：{sub3}",
        ],
    )

    x_vals = df_view["DateStr"].values

    # 1. 結算黃框（垂直高亮區）
    if show_settle:
        for dt_s in df_view.loc[df_view["IsSettlement"], "DateStr"]:
            fig.add_vrect(
                x0=dt_s,
                x1=dt_s,
                line_width=2,
                line_color="rgba(255, 235, 59, 0.65)",
                fillcolor="rgba(255, 235, 59, 0.2)",
                row=1,
                col=1,
            )

    # 2. 起跳區域 / 起墜區域
    if show_zones:
        add_contiguous_fill(
            fig, x_vals, df_view["JU_Low"].values, df_view["JU_High"].values, "rgba(255, 82, 82, 0.25)", "起跳區域"
        )
        add_contiguous_fill(
            fig, x_vals, df_view["JD_Low"].values, df_view["JD_High"].values, "rgba(0, 200, 83, 0.25)", "起墜區域"
        )

    # 3. K 線主圖（台股紅漲綠跌）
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

    # 4. 扣底白線 / 當月均價 / 上升與下降 55MA
    if show_deduct:
        fig.add_trace(
            go.Scatter(
                x=x_vals,
                y=df_view["DeductLine"],
                mode="lines",
                line=dict(color="#ffffff", width=1.1, dash="dot"),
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
                line=dict(color="#ffca28", width=1.6),
                name="當月均價",
            ),
            row=1,
            col=1,
        )

    if show_ma55:
        fig.add_trace(
            go.Scatter(
                x=x_vals,
                y=df_view["MA55_Up"],
                mode="lines",
                line=dict(color="#ff4081", width=2.0),
                name="上升季線(55)",
            ),
            row=1,
            col=1,
        )
        fig.add_trace(
            go.Scatter(
                x=x_vals,
                y=df_view["MA55_Down"],
                mode="lines",
                line=dict(color="#26c6da", width=2.0),
                name="下降季線(55)",
            ),
            row=1,
            col=1,
        )

    # 5. 中心三軌（預設關閉）
    if show_center:
        fig.add_trace(
            go.Scatter(x=x_vals, y=df_view["CenterMid"], mode="lines", line=dict(color="#ba68c8", width=1.3), name="中心軸線"),
            row=1,
            col=1,
        )
        fig.add_trace(
            go.Scatter(
                x=x_vals,
                y=df_view["CenterUp"],
                mode="lines",
                line=dict(color="#ef9a9a", width=1.1, dash="dash"),
                name="中心上軌(+13%)",
            ),
            row=1,
            col=1,
        )
        fig.add_trace(
            go.Scatter(
                x=x_vals,
                y=df_view["CenterDown"],
                mode="lines",
                line=dict(color="#a5d6a7", width=1.1, dash="dash"),
                name="中心下軌(-8%)",
            ),
            row=1,
            col=1,
        )

    # 6. 波浪虛線（比照截圖白色虛線）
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
                    line=dict(color="#ffffff", width=1.5, dash="dash"),
                    name="波浪線",
                ),
                row=1,
                col=1,
            )

    # 7. 殺出蟄伏訊號
    if show_zones and df_view["Ambush"].notna().any():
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

    # 8. 繪製下方 3 個副圖
    add_subplot_indicator(fig, df_view, sub1, row_idx=2, is_stock=is_stock)
    add_subplot_indicator(fig, df_view, sub2, row_idx=3, is_stock=is_stock)
    add_subplot_indicator(fig, df_view, sub3, row_idx=4, is_stock=is_stock)

    # --- 整體深色版面配置（貼近 XQ 看盤視覺）---
    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor="#000000",
        plot_bgcolor="#000000",
        height=920,
        margin=dict(l=10, r=55, t=40, b=20),
        xaxis_rangeslider_visible=False,
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="left", x=0, font=dict(size=11)),
        barmode="overlay",
    )

    # 隱藏非交易日空隙並將 Y 軸置於右側（對齊截圖風格）
    fig.update_xaxes(type="category", showgrid=True, gridcolor="#1f1f1f", nticks=12)
    fig.update_yaxes(side="right", showgrid=True, gridcolor="#1f1f1f")

    st.plotly_chart(fig, use_container_width=True)


if __name__ == "__main__":
    st.set_page_config(page_title="蘭弦大盤 - app4", layout="wide")
    render_app4()
