import html as html_lib
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pandas as pd
import requests
import streamlit as st
import yfinance as yf
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
}


def apply_dark_theme() -> None:
    """套用全站深色看盤樣式（含主畫面與側邊欄文字／輸入框修正）。"""
    st.markdown(
        """
        <style>
            .stApp, [data-testid="stAppViewContainer"], [data-testid="stHeader"] {
                background-color: #000000 !important;
                color: #E8EAED !important;
            }
            [data-testid="stSidebar"] {
                background-color: #111317 !important;
                border-right: 1px solid #2A2D35;
            }
            [data-testid="stSidebar"] *, .stApp label, .stApp p {
                color: #E8EAED !important;
            }
            .stApp input, .stApp [data-baseweb="select"] > div {
                background-color: #1B1F27 !important;
                color: #FFFFFF !important;
                border-color: #3A3F4B !important;
            }
            .stApp input::placeholder { color: #8A93A2 !important; }
            .stApp button {
                background-color: #232834 !important;
                color: #FFFFFF !important;
                border: 1px solid #444B5A !important;
            }
            .stApp button:hover {
                background-color: #2F3748 !important;
                border-color: #6B778F !important;
            }
            .block-container {
                padding: 3.2rem 0.9rem 1.0rem 0.9rem !important;
                max-width: 100% !important;
            }
            #MainMenu, footer { visibility: hidden; }
            .resolved-chip {
                background: #141B29; border: 1px solid #2F4468; color: #FFD54F !important;
                padding: 4px 8px; border-radius: 4px; font-size: 12.5px; margin: -6px 0 10px 0; font-weight: 700;
            }
            .broker-meta { color: #81C784 !important; font-size: 11.5px; margin: -6px 0 8px 0; }
            .subplot-label { color: #90CAF9 !important; font-size: 13px; font-weight: 700; margin: 8px 0 2px 0; }
            .subplot-cnt { color: #9AA0A6 !important; font-size: 11.5px; font-weight: 400; margin-left: 4px; }
            .sum-hint {
                background: rgba(255,213,79,0.1); border: 1px solid rgba(255,213,79,0.45);
                color: #FFD54F !important; padding: 6px 9px; border-radius: 4px; font-size: 12px; margin: 8px 0 10px 0;
            }
            .scan-summary {
                background: #0D1016; border: 1px solid #2A2F3A; border-left: 4px solid #FFD54F;
                padding: 10px 14px; border-radius: 4px; margin-bottom: 12px; font-size: 14px; line-height: 1.6; color: #E8EAED;
            }
            .scan-table-wrap { width: 100%; overflow-x: auto; border: 1px solid #2B303B; border-radius: 4px; background: #07090D; }
            table.scan-table {
                width: 100%; border-collapse: collapse;
                font-family: "Microsoft JhengHei", Consolas, monospace; font-size: 13.5px; color: #E8EAED; white-space: nowrap;
            }
            table.scan-table thead th {
                background: #141821; color: #CFD8DC; font-weight: 700; padding: 9px 10px;
                border-bottom: 2px solid #39404F; text-align: right; position: sticky; top: 0;
            }
            table.scan-table thead th.left, table.scan-table tbody td.left { text-align: left; }
            table.scan-table thead th.center, table.scan-table tbody td.center { text-align: center; }
            table.scan-table tbody td { padding: 8px 10px; border-bottom: 1px solid #1C2029; text-align: right; }
            table.scan-table tbody tr:hover { background: #181E2A; }
            a.stk-link { color: #FFD54F !important; font-weight: 700; text-decoration: none; }
            a.stk-link:hover { color: #FFF59D !important; text-decoration: underline; }
            .mkt-tw { background: #1B2A44; color: #82B1FF; padding: 2px 6px; border-radius: 3px; font-size: 11.5px; }
            .mkt-two { background: #2C1F3D; color: #CE93D8; padding: 2px 6px; border-radius: 3px; font-size: 11.5px; }
            .badge-buy {
                background: rgba(255,59,48,0.18); color: #FF5252; border: 1px solid rgba(255,82,82,0.55);
                padding: 2px 8px; border-radius: 12px; font-weight: 700; font-size: 12px;
            }
            .badge-sell {
                background: rgba(0,230,118,0.15); color: #00E676; border: 1px solid rgba(0,230,118,0.5);
                padding: 2px 8px; border-radius: 12px; font-weight: 700; font-size: 12px;
            }
            .flag-on {
                background: rgba(255,213,79,0.2); color: #FFD54F; border: 1px solid rgba(255,213,79,0.6);
                padding: 1px 7px; border-radius: 10px; font-weight: 700; font-size: 12px;
            }
            .flag-turn {
                background: rgba(255,82,82,0.22); color: #FF8A80; border: 1px solid rgba(255,82,82,0.65);
                padding: 1px 7px; border-radius: 10px; font-weight: 700; font-size: 12px;
            }
            .flag-off { color: #5F6672; font-size: 12px; }
            .sub-days { color: #9AA0A6; font-size: 11.5px; font-weight: 400; margin-left: 3px; }
            .cap-val { color: #B0BEC5; }
            .num-up { color: #FF5252; font-weight: 700; }
            .num-dn { color: #00E676; font-weight: 700; }
            .num-eq { color: #CFD8DC; }
            .amt-up { color: #FF8A80; font-weight: 700; }
            .amt-dn { color: #69F0AE; font-weight: 700; }
        </style>
        """,
        unsafe_allow_html=True,
    )


def parse_tw_date(date_str: str) -> str | None:
    s = str(date_str).strip()
    if re.fullmatch(r"\d{8}", s):
        return f"{s[:4]}/{s[4:6]}/{s[6:8]}"
    if re.fullmatch(r"\d{7}", s):
        return f"{int(s[:3]) + 1911:04d}/{int(s[3:5]):02d}/{int(s[5:7]):02d}"
    parts = s.replace("-", "/").split("/")
    if len(parts) != 3:
        return None
    try:
        y, m, d = int(parts[0]), int(parts[1]), int(parts[2])
        return f"{(y + 1911 if y < 1911 else y):04d}/{m:02d}/{d:02d}"
    except ValueError:
        return None


def safe_float(val) -> float | None:
    try:
        s = str(val).replace(",", "").replace("+", "").replace("%", "").strip()
        return None if (not s or s in ("--", "-", "---", "X0.00", "N/A")) else float(s)
    except ValueError:
        return None


def safe_int(val) -> int:
    f = safe_float(val)
    return int(round(f)) if f is not None else 0


def format_twd_amount(amount_twd: float | None) -> str:
    if amount_twd is None or pd.isna(amount_twd):
        return "--"
    return f"{amount_twd / 1e8:+,.2f} 億" if abs(amount_twd) >= 1e8 else f"{amount_twd / 1e4:+,.0f} 萬"


def decode_fubon_code(raw_code: str) -> str:
    s = str(raw_code).strip()
    if len(s) == 16 and re.fullmatch(r"(?:00[0-9A-Fa-f]{2}){4}", s):
        try:
            return "".join(chr(int(s[i : i + 4], 16)) for i in range(0, 16, 4))
        except ValueError:
            return s
    return s


def encode_fubon_code(code: str, preserve_case: bool = True) -> str:
    s = str(code).strip()
    if re.fullmatch(r"\d{4}", s) or (len(s) == 16 and re.fullmatch(r"(?:00[0-9A-Fa-f]{2}){4}", s)):
        return s
    if re.fullmatch(r"[0-9A-Za-z]{4}", s):
        target = s if preserve_case else s.upper()
        return "".join(f"{ord(ch):04X}" for ch in target)
    return s


def fetch_json_safe(url: str, timeout: int = 12) -> list:
    try:
        r = requests.get(url, headers=HEADERS, timeout=timeout)
        if r.ok:
            data = r.json()
            if isinstance(data, list):
                return data
            if isinstance(data, dict) and isinstance(data.get("data"), list):
                return data["data"]
    except Exception:
        pass
    return []


def _extract_capital_yi(item: dict) -> float | None:
    """從上市(t187ap03_L)或上櫃(mopsfin_t187ap03_O)基本資料擷取實收資本額並換算為億元。"""
    for k in ("實收資本額", "Paidin.Capital.NTDollars", "PaidInCapital", "Paid-in Capital", "PaidInCapitalNTDollars"):
        if k in item:
            v = safe_float(item.get(k))
            if v is not None and v > 0:
                return round(v / 1e8, 2)
    for k, raw_v in item.items():
        kl = k.lower()
        if "實收資本" in k or ("capital" in kl and "paid" in kl) or (
            "capital" in kl and not any(x in kl for x in ("par", "share", "rate", "ratio"))
        ):
            v = safe_float(raw_v)
            if v is not None and v > 0:
                return round(v / 1e8, 2)
    return None


@st.cache_data(ttl=14400, show_spinner=False)
def _fetch_tw_stock_directory_v2() -> dict[str, dict]:
    """並行取得全上市櫃收盤行情與公司實收資本額（股本／億元）。"""
    with ThreadPoolExecutor(max_workers=4) as ex:
        f_tw_px = ex.submit(fetch_json_safe, "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL", 10)
        f_two_px = ex.submit(fetch_json_safe, "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes", 10)
        f_tw_cap = ex.submit(fetch_json_safe, "https://openapi.twse.com.tw/v1/opendata/t187ap03_L", 12)
        f_two_cap = ex.submit(fetch_json_safe, "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O", 12)
        tw_px_rows, two_px_rows = f_tw_px.result(), f_two_px.result()
        tw_cap_rows, two_cap_rows = f_tw_cap.result(), f_two_cap.result()

    cap_map: dict[str, float] = {}
    for rows in (tw_cap_rows, two_cap_rows):
        for item in rows:
            if not isinstance(item, dict):
                continue
            code = next(
                (str(item[k]).strip() for k in ("公司代號", "SecuritiesCompanyCode", "Code") if item.get(k)),
                "",
            )
            if not code:
                continue
            cap_yi = _extract_capital_yi(item)
            if cap_yi is not None:
                cap_map[code] = cap_yi

    directory: dict[str, dict] = {}
    sources = [
        (tw_px_rows, "TW", "Code", "Name", "OpeningPrice", "HighestPrice", "LowestPrice", "ClosingPrice", "Change", "TradeVolume"),
        (two_px_rows, "TWO", "SecuritiesCompanyCode", "CompanyName", "Open", "High", "Low", "Close", "Change", "TradingShares"),
    ]
    for rows, mkt, k_code, k_name, k_o, k_h, k_l, k_c, k_chg, k_vol in sources:
        for item in rows:
            if not isinstance(item, dict):
                continue
            code = str(item.get(k_code, "")).strip()
            if not code:
                continue
            close_v, chg_v, vol_sh = safe_float(item.get(k_c)), safe_float(item.get(k_chg)), safe_float(item.get(k_vol))
            chg_pct = (chg_v / (close_v - chg_v)) * 100 if (close_v is not None and chg_v is not None and (close_v - chg_v) > 0) else None
            directory[code] = {
                "name": str(item.get(k_name, "")).strip(),
                "market": mkt,
                "capital_yi": cap_map.get(code),
                "date_str": parse_tw_date(item.get("Date", "")),
                "open": safe_float(item.get(k_o)),
                "high": safe_float(item.get(k_h)),
                "low": safe_float(item.get(k_l)),
                "close": close_v,
                "change": chg_v,
                "change_pct": chg_pct,
                "volume": vol_sh,
                "vol_lots": int(round(vol_sh / 1000.0)) if vol_sh is not None else None,
            }
    return directory


def fetch_tw_stock_directory() -> dict[str, dict]:
    return _fetch_tw_stock_directory_v2()


@st.cache_data(ttl=7200, show_spinner=False)
def get_recent_trading_dates(max_days: int = 80) -> list[date]:
    td_set: set[date] = set()
    today = date.today()
    lookback = max(140, int(max_days * 1.8))
    for ticker in ("^TWII", "2330.TW"):
        try:
            hist = yf.Ticker(ticker).history(
                start=(today - timedelta(days=lookback)).strftime("%Y-%m-%d"),
                end=(today + timedelta(days=2)).strftime("%Y-%m-%d"),
            )
            if not hist.empty:
                td_set.update(pd.Timestamp(ts).tz_localize(None).date() for ts in hist.index)
                break
        except Exception:
            continue
    directory = fetch_tw_stock_directory()
    sample = directory.get("2330") or (next(iter(directory.values())) if directory else None)
    if sample and sample.get("date_str"):
        try:
            ld = pd.Timestamp(sample["date_str"]).date()
            if ld <= today:
                td_set.add(ld)
        except Exception:
            pass
    if today.weekday() < 5:
        td_set.add(today)
    if len(td_set) < max_days:
        td_set.update(today - timedelta(days=i) for i in range(max_days * 2) if (today - timedelta(days=i)).weekday() < 5)
    return sorted(td_set, reverse=True)[:max_days]


def pass_common_filters(code: str, mkt: str, dir_info: dict, market_filter: str, exclude_etf: bool, min_vol_lots: int, has_dir: bool) -> bool:
    if (len(code) >= 6 and not code.startswith("00")) or (exclude_etf and code.startswith("00")):
        return False
    if (market_filter == "僅上市" and mkt != "TW") or (market_filter == "僅上櫃" and mkt != "TWO"):
        return False
    if has_dir and min_vol_lots > 0:
        vl = dir_info.get("vol_lots")
        if vl is None or vl < min_vol_lots:
            return False
    return True


# =====================================================================
# 全市場三大法人（外資、投信、自營商、合計）
# =====================================================================
def fetch_twse_t86_single(d: date) -> dict[str, dict]:
    result: dict[str, dict] = {}
    try:
        r = requests.get(f"https://www.twse.com.tw/rwd/zh/fund/T86?date={d.strftime('%Y%m%d')}&selectType=ALLBUT0999&response=json", headers=HEADERS, timeout=10)
        data = r.json() if r.ok else {}
        if data.get("stat") != "OK" or not data.get("data"):
            return result
        fields = data.get("fields", [])
        idx_f1 = next((i for i, f in enumerate(fields) if "外陸資買賣超" in f), 4)
        idx_f2 = next((i for i, f in enumerate(fields) if "外資自營商買賣超" in f), 7)
        idx_it = next((i for i, f in enumerate(fields) if "投信買賣超" in f), 10)
        idx_dl = next((i for i, f in enumerate(fields) if "自營商買賣超" in f and "外資" not in f and "自行" not in f and "避險" not in f), 11)
        for row in data["data"]:
            if len(row) > max(idx_f1, idx_f2, idx_it, idx_dl) and str(row[0]).strip():
                f_lots = int(round((safe_int(row[idx_f1]) + safe_int(row[idx_f2])) / 1000.0))
                t_lots = int(round(safe_int(row[idx_it]) / 1000.0))
                d_lots = int(round(safe_int(row[idx_dl]) / 1000.0))
                result[str(row[0]).strip()] = {
                    "name": str(row[1]).strip(),
                    "market": "TW",
                    "foreign": f_lots,
                    "trust": t_lots,
                    "dealer": d_lots,
                    "total": f_lots + t_lots + d_lots,
                }
    except Exception:
        pass
    return result


def fetch_tpex_insti_single(d: date) -> dict[str, dict]:
    result: dict[str, dict] = {}
    try:
        r = requests.get(f"https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade?type=Daily&sect=EW&date={d.strftime('%Y/%m/%d')}&response=json", headers=HEADERS, timeout=10)
        tables = (r.json().get("tables", []) if r.ok else [])
        if tables and tables[0].get("data"):
            fields = tables[0].get("fields", [])
            idx_ft = next((i for i, f in enumerate(fields) if "外資及陸資" in f and "買賣超" in f and "不含" not in f and "自營商" not in f), None)
            idx_f1 = next((i for i, f in enumerate(fields) if "外資及陸資(不含" in f and "買賣超" in f), 4)
            idx_f2 = next((i for i, f in enumerate(fields) if "外資自營商" in f and "買賣超" in f), 7)
            idx_it = next((i for i, f in enumerate(fields) if "投信" in f and "買賣超" in f), 13)
            idx_dl = next((i for i, f in enumerate(fields) if "自營商" in f and "買賣超" in f and "外資" not in f and "自行" not in f and "避險" not in f), None)
            idx_d1 = next((i for i, f in enumerate(fields) if "自行買賣" in f and "買賣超" in f), None)
            idx_d2 = next((i for i, f in enumerate(fields) if "避險" in f and "買賣超" in f), None)

            for row in tables[0]["data"]:
                if len(row) > idx_it and str(row[0]).strip():
                    f_sh = safe_int(row[idx_ft]) if (idx_ft is not None and len(row) > idx_ft) else (safe_int(row[idx_f1]) + safe_int(row[idx_f2]))
                    t_sh = safe_int(row[idx_it])
                    if idx_dl is not None and len(row) > idx_dl:
                        d_sh = safe_int(row[idx_dl])
                    elif idx_d1 is not None and idx_d2 is not None and len(row) > max(idx_d1, idx_d2):
                        d_sh = safe_int(row[idx_d1]) + safe_int(row[idx_d2])
                    else:
                        d_sh = 0
                    f_lots = int(round(f_sh / 1000.0))
                    t_lots = int(round(t_sh / 1000.0))
                    d_lots = int(round(d_sh / 1000.0))
                    result[str(row[0]).strip()] = {
                        "name": str(row[1]).strip(),
                        "market": "TWO",
                        "foreign": f_lots,
                        "trust": t_lots,
                        "dealer": d_lots,
                        "total": f_lots + t_lots + d_lots,
                    }
            if result:
                return result
    except Exception:
        pass
    try:
        roc_d = f"{d.year - 1911}/{d.month:02d}/{d.day:02d}"
        r = requests.get(f"https://www.tpex.org.tw/web/stock/3insti/daily_trade/3itrade_hedge_result.php?l=zh-tw&o=json&se=EW&t=D&d={roc_d}", headers=HEADERS, timeout=10)
        for row in (r.json().get("aaData", []) if r.ok else []):
            if len(row) > 13 and str(row[0]).strip():
                f_lots = int(round(safe_int(row[10]) / 1000.0))
                t_lots = int(round(safe_int(row[13]) / 1000.0))
                d_lots = int(round(safe_int(row[22]) / 1000.0)) if len(row) > 22 else 0
                result[str(row[0]).strip()] = {
                    "name": str(row[1]).strip(),
                    "market": "TWO",
                    "foreign": f_lots,
                    "trust": t_lots,
                    "dealer": d_lots,
                    "total": f_lots + t_lots + d_lots,
                }
    except Exception:
        pass
    return result


@st.cache_data(ttl=14400, show_spinner=False)
def _fetch_insti_day_cached_v2(d_iso: str) -> dict[str, dict]:
    d = date.fromisoformat(d_iso)
    with ThreadPoolExecutor(max_workers=2) as ex:
        tw, two = ex.submit(fetch_twse_t86_single, d).result(), ex.submit(fetch_tpex_insti_single, d).result()
    time.sleep(0.18)
    return {**tw, **two}


def fetch_insti_day_cached(d_iso: str) -> dict[str, dict]:
    return _fetch_insti_day_cached_v2(d_iso)


def load_insti_history(target_days: int) -> tuple[list[str], dict[str, dict[str, dict]]]:
    valid_dates, history = [], {}
    pb = st.progress(0.0, text=f"正在載入近 {target_days} 個交易日三大法人資料...")
    try:
        for d in get_recent_trading_dates(max_days=target_days + 18):
            if len(valid_dates) >= target_days:
                break
            day_map = fetch_insti_day_cached(d.isoformat())
            if day_map:
                d_str = d.strftime("%Y/%m/%d")
                valid_dates.append(d_str)
                history[d_str] = day_map
                pb.progress(min(len(valid_dates) / target_days, 1.0), text=f"載入全市場三大法人：{len(valid_dates)} / {target_days} 交易日（最新 {valid_dates[0]}）")
    finally:
        pb.empty()
    return valid_dates, history


# =====================================================================
# 全市場外資持股比率（證交所 MI_QFIIS ＋ 櫃買 insti/qfii）
# =====================================================================
def _fetch_twse_qfiis_single(d: date) -> dict[str, float]:
    result: dict[str, float] = {}
    try:
        url = f"https://www.twse.com.tw/rwd/zh/fund/MI_QFIIS?date={d.strftime('%Y%m%d')}&selectType=ALLBUT0999&response=json"
        r = requests.get(url, headers=HEADERS, timeout=12)
        data = r.json() if r.ok else {}
        if data.get("stat") != "OK" or not data.get("data"):
            return result
        fields = data.get("fields", [])
        idx_code = next((i for i, f in enumerate(fields) if "代號" in f), 0)
        idx_pct = next((i for i, f in enumerate(fields) if ("持股比率" in f or "持股比例" in f) and "上限" not in f and "尚可" not in f), 7)
        for row in data["data"]:
            if len(row) > max(idx_code, idx_pct):
                code = str(row[idx_code]).strip()
                pct = safe_float(row[idx_pct])
                if code and pct is not None:
                    result[code] = pct
    except Exception:
        pass
    return result


def _fetch_tpex_qfii_single(d: date) -> dict[str, float]:
    result: dict[str, float] = {}
    try:
        url = f"https://www.tpex.org.tw/www/zh-tw/insti/qfii?date={d.strftime('%Y/%m/%d')}&response=json"
        r = requests.get(url, headers=HEADERS, timeout=12)
        tables = (r.json().get("tables", []) if r.ok else [])
        if tables and tables[0].get("data"):
            fields = tables[0].get("fields", [])
            idx_code = next((i for i, f in enumerate(fields) if "代號" in f), 1 if (fields and "排行" in fields[0]) else 0)
            idx_pct = next((i for i, f in enumerate(fields) if ("持股比率" in f or "持股比例" in f) and "上限" not in f and "尚可" not in f), 7)
            for row in tables[0]["data"]:
                if len(row) > max(idx_code, idx_pct):
                    code = str(row[idx_code]).strip()
                    pct = safe_float(row[idx_pct])
                    if code and pct is not None:
                        result[code] = pct
            if result:
                return result
    except Exception:
        pass
    try:
        roc_d = f"{d.year - 1911}/{d.month:02d}/{d.day:02d}"
        url_old = f"https://www.tpex.org.tw/web/stock/3insti/qfii/qfii_result.php?l=zh-tw&o=json&d={roc_d}"
        r = requests.get(url_old, headers=HEADERS, timeout=12)
        for row in (r.json().get("aaData", []) if r.ok else []):
            if len(row) > 7:
                code = str(row[1]).strip()
                pct = safe_float(row[7])
                if code and pct is not None:
                    result[code] = pct
    except Exception:
        pass
    return result


@st.cache_data(ttl=14400, show_spinner=False)
def fetch_foreign_holding_day(d_iso: str) -> dict[str, float]:
    """抓取指定日期全上市櫃外資持股比率（%），採單日快取。"""
    d = date.fromisoformat(d_iso)
    with ThreadPoolExecutor(max_workers=2) as ex:
        tw, two = ex.submit(_fetch_twse_qfiis_single, d).result(), ex.submit(_fetch_tpex_qfii_single, d).result()
    time.sleep(0.15)
    return {**tw, **two}


# =====================================================================
# 富邦分點排行 & 個股區間主力買賣超（方案 B 補抓用）
# =====================================================================
def parse_stock_cell(td) -> tuple[str, str] | None:
    m_js = re.search(r"GenLink2stk\s*\(\s*['\"][A-Za-z]*(\d{4,6}[A-Za-z]?)['\"]\s*,\s*['\"]([^'\"]+)['\"]\s*\)", str(td))
    if m_js:
        return m_js.group(1).strip(), m_js.group(2).strip()
    m_txt = re.match(r"^(\d{4,6}[A-Za-z]?)\s*(.+)$", td.get_text(strip=True))
    return (m_txt.group(1).strip(), m_txt.group(2).strip()) if m_txt else None


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_fubon_broker_rank_range(broker_id: str, start_iso: str, end_iso: str, check_exact_date: bool = False) -> tuple[dict[str, dict], str]:
    sd, ed = date.fromisoformat(start_iso), date.fromisoformat(end_iso)
    url = f"https://fubon-ebrokerdj.fbs.com.tw/z/zg/zgb/zgb0.djhtm?a={broker_id}&b={broker_id}&c=E&e={sd.year}-{sd.month}-{sd.day}&f={ed.year}-{ed.month}-{ed.day}"
    result, page_date = {}, ""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=12)
        resp.encoding = "cp950"
        if not resp.ok:
            return result, page_date
    except requests.RequestException:
        return result, page_date
    soup = BeautifulSoup(resp.text, "html.parser")
    m_date = re.search(r"資料日期[：:]\s*(\d{4}[/-]?\d{1,2}[/-]?\d{1,2}|\d{3}[/-]\d{1,2}[/-]\d{1,2})", soup.get_text(" ", strip=True))
    if m_date:
        page_date = parse_tw_date(m_date.group(1)) or ""
        if check_exact_date and page_date and page_date != ed.strftime("%Y/%m/%d"):
            return result, page_date
    for tr in soup.find_all("tr"):
        if tr.find("tr"):
            continue
        tds = tr.find_all("td", recursive=False)
        groups = [tds] if len(tds) == 4 else ([tds[:4], tds[4:8]] if len(tds) == 8 else [])
        for grp in groups:
            parsed = parse_stock_cell(grp[0])
            net_v = safe_float(grp[3].get_text(strip=True)) if parsed else None
            if parsed and net_v is not None:
                result[parsed[0]] = {
                    "name": parsed[1],
                    "buy": int(round(safe_float(grp[1].get_text(strip=True)) or 0)),
                    "sell": int(round(safe_float(grp[2].get_text(strip=True)) or 0)),
                    "net": int(round(net_v)),
                }
    time.sleep(0.16)
    return result, page_date


def load_broker_rank_history(broker_id: str, target_days: int = 10) -> tuple[list[str], dict[str, dict[str, dict]]]:
    valid_dates, history, last_sig = [], {}, None
    pb = st.progress(0.0, text=f"正在載入分點近 {target_days} 個交易日排行...")
    try:
        for d in get_recent_trading_dates(max_days=target_days + 10):
            if len(valid_dates) >= target_days:
                break
            day_map, _ = fetch_fubon_broker_rank_range(broker_id, d.isoformat(), d.isoformat(), check_exact_date=True)
            if day_map:
                sig = tuple(sorted((k, v["net"]) for k, v in list(day_map.items())[:15]))
                if sig != last_sig:
                    d_str = d.strftime("%Y/%m/%d")
                    valid_dates.append(d_str)
                    history[d_str] = day_map
                    last_sig = sig
                    pb.progress(min(len(valid_dates) / target_days, 1.0), text=f"載入分點排行：{len(valid_dates)} / {target_days} 交易日")
    finally:
        pb.empty()
    return valid_dates, history


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_fubon_stock_main_force(stock_id: str, start_iso: str, end_iso: str) -> int | None:
    """抓取富邦 zco.djhtm 指定區間的『合計買超張數 － 合計賣超張數』（即主力買賣超張數）。"""
    sd, ed = date.fromisoformat(start_iso), date.fromisoformat(end_iso)
    url = f"https://fubon-ebrokerdj.fbs.com.tw/z/zc/zco/zco.djhtm?a={stock_id}&e={sd.year}-{sd.month}-{sd.day}&f={ed.year}-{ed.month}-{ed.day}"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=12)
        resp.encoding = "cp950"
        if not resp.ok:
            return None
    except requests.RequestException:
        return None

    soup = BeautifulSoup(resp.text, "html.parser")
    buy_tot, sell_tot = None, None
    for tr in soup.find_all("tr"):
        cells = [td.get_text(strip=True) for td in tr.find_all("td")]
        for i, txt in enumerate(cells):
            if "合計買超張數" in txt and i + 1 < len(cells):
                buy_tot = safe_int(cells[i + 1])
            elif "合計賣超張數" in txt and i + 1 < len(cells):
                sell_tot = safe_int(cells[i + 1])

    if buy_tot is None or sell_tot is None:
        full_txt = soup.get_text(" ", strip=True)
        m_b = re.search(r"合計買超張數\s*([\d,]+)", full_txt)
        m_s = re.search(r"合計賣超張數\s*([\d,]+)", full_txt)
        if m_b and m_s:
            buy_tot, sell_tot = safe_int(m_b.group(1)), safe_int(m_s.group(1))

    if buy_tot is not None and sell_tot is not None:
        return buy_tot - sell_tot
    return None


def render_scan_table(df: pd.DataFrame, mode: str, source_type: str, metric_key: str, is_buy: bool, valid_dates: list[str], period_n: int = 10) -> None:
    """app1 與 app2 共用的深色選股結果表格（於市場與最新收盤之間顯示股本）。"""
    is_streak = mode == "streak"
    is_broker_dc = (not is_streak) and (source_type == "broker")
    is_both_dc = (not is_streak) and (source_type == "insti") and (metric_key == "both")
    disp_dates = [] if is_broker_dc else valid_dates[:5]

    if is_streak:
        extra_ths, lots_hdr = '<th class="center">連續狀態</th>', ("連買合計(張)" if is_buy else "連賣合計(張)")
    elif is_both_dc:
        extra_ths, lots_hdr = f"<th>外資近{period_n}日</th><th>投信近{period_n}日</th>", "合計張數(張)"
    elif is_broker_dc:
        extra_ths, lots_hdr = f"<th>近{period_n}日買進</th><th>近{period_n}日賣出</th>", "累計張數(張)"
    else:
        extra_ths, lots_hdr = f'<th class="center">{"買超" if is_buy else "賣超"}天數</th>', "累計張數(張)"

    rows_html = []
    for _, r in df.iterrows():
        code, name, mkt = html_lib.escape(str(r["code"])), html_lib.escape(str(r["name"])), r["market"]
        cap_v = r.get("capital_yi", None)
        cap_str = f"{float(cap_v):,.2f}" if pd.notna(cap_v) else "--"
        close_str = f"{r['close']:.2f}" if pd.notna(r["close"]) else "--"
        pct = float(r["change_pct"]) if pd.notna(r["change_pct"]) else None
        pct_cls, pct_str = ("num-up" if pct > 0 else ("num-dn" if pct < 0 else "num-eq"), f"{pct:+.2f}%") if pct is not None else ("num-eq", "--")
        vol_str = f"{int(r['vol_lots']):,}" if pd.notna(r["vol_lots"]) else "--"

        if is_streak:
            plus = "+" if r["is_max_streak"] else ""
            b_cls = "badge-buy" if is_buy else "badge-sell"
            extra_tds = f'<td class="center"><span class="{b_cls}">連 {int(r["streak"])}{plus} {"買" if is_buy else "賣"}</span></td>'
        elif is_both_dc:
            fv, tv, fd, td_c = int(r["foreign_sum"]), int(r["trust_sum"]), int(r["foreign_days"]), int(r["trust_days"])
            w = "買" if is_buy else "賣"
            extra_tds = f'<td class="{"num-up" if fv > 0 else "num-dn"}">{fv:+,}<span class="sub-days">({w}{fd}日)</span></td><td class="{"num-up" if tv > 0 else "num-dn"}">{tv:+,}<span class="sub-days">({w}{td_c}日)</span></td>'
        elif is_broker_dc:
            extra_tds = f'<td>{int(r["buy_lots"]):,}</td><td>{int(r["sell_lots"]):,}</td>'
        else:
            b_cls = "badge-buy" if is_buy else "badge-sell"
            extra_tds = f'<td class="center"><span class="{b_cls}">{int(r["days_metric"])} / {int(r["n_days"])} 日</span></td>'

        cl = int(r["cum_lots"])
        ca = r["cum_amount"]
        ca_cls = "amt-up" if (pd.notna(ca) and ca > 0) else ("amt-dn" if (pd.notna(ca) and ca < 0) else "num-eq")
        day_tds = "".join(f'<td class="{"num-up" if int(r[d]) > 0 else ("num-dn" if int(r[d]) < 0 else "num-eq")}">{int(r[d]):+,}</td>' for d in disp_dates)

        rows_html.append(
            f'<tr><td class="left"><a href="?stock={code}" target="_blank" class="stk-link">{code} {name}</a></td>'
            f'<td class="center"><span class="{"mkt-tw" if mkt == "上市" else "mkt-two"}">{mkt}</span></td>'
            f'<td class="cap-val">{cap_str}</td>'
            f'<td>{close_str}</td><td class="{pct_cls}">{pct_str}</td><td>{vol_str}</td>{extra_tds}'
            f'<td class="{"num-up" if cl > 0 else ("num-dn" if cl < 0 else "num-eq")}">{cl:+,}</td>'
            f'<td class="{ca_cls}">{format_twd_amount(ca)}</td>{day_tds}</tr>'
        )

    th_days = "".join(f"<th>{d[5:]}</th>" for d in disp_dates)
    st.markdown(
        f'<div class="scan-table-wrap"><table class="scan-table"><thead><tr>'
        f'<th class="left">股票（點擊開新分頁看圖）</th><th class="center">市場</th><th>股本(億)</th><th>最新收盤</th><th>漲跌幅</th><th>成交量(張)</th>'
        f'{extra_ths}<th>{lots_hdr}</th><th>累計金額(估)</th>{th_days}</tr></thead>'
        f'<tbody>{"".join(rows_html)}</tbody></table></div>',
        unsafe_allow_html=True,
    )
