import html as html_lib
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components
import yfinance as yf
from bs4 import BeautifulSoup

st.set_page_config(page_title="台股外資分點籌碼看盤 & 選股", layout="wide", initial_sidebar_state="expanded")

# 全站強制深色看盤風格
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
        [data-testid="stSidebar"] * {
            color: #E8EAED !important;
        }
        [data-testid="stSidebar"] input,
        [data-testid="stSidebar"] [data-baseweb="select"] > div {
            background-color: #1B1F27 !important;
            color: #FFFFFF !important;
            border-color: #3A3F4B !important;
        }
        [data-testid="stSidebar"] button {
            background-color: #232834 !important;
            color: #FFFFFF !important;
            border: 1px solid #444B5A !important;
        }
        .block-container {
            padding-top: 3.2rem !important;
            padding-bottom: 1.0rem !important;
            padding-left: 0.9rem !important;
            padding-right: 0.9rem !important;
            max-width: 100% !important;
        }
        #MainMenu, footer { visibility: hidden; }

        /* 選股結果深色表格樣式 */
        .scan-summary {
            background: #0D1016;
            border: 1px solid #2A2F3A;
            border-left: 4px solid #FFD54F;
            padding: 10px 14px;
            border-radius: 4px;
            margin-bottom: 12px;
            font-size: 14px;
            color: #E8EAED;
        }
        .scan-table-wrap {
            width: 100%;
            overflow-x: auto;
            border: 1px solid #2B303B;
            border-radius: 4px;
            background: #07090D;
        }
        table.scan-table {
            width: 100%;
            border-collapse: collapse;
            font-family: "Microsoft JhengHei", "PingFang TC", Consolas, monospace;
            font-size: 13.5px;
            color: #E8EAED;
            white-space: nowrap;
        }
        table.scan-table thead th {
            background: #141821;
            color: #CFD8DC;
            font-weight: 700;
            padding: 9px 10px;
            border-bottom: 2px solid #39404F;
            text-align: right;
            position: sticky;
            top: 0;
        }
        table.scan-table thead th.left { text-align: left; }
        table.scan-table thead th.center { text-align: center; }
        table.scan-table tbody td {
            padding: 8px 10px;
            border-bottom: 1px solid #1C2029;
            text-align: right;
        }
        table.scan-table tbody td.left { text-align: left; }
        table.scan-table tbody td.center { text-align: center; }
        table.scan-table tbody tr:hover {
            background: #181E2A;
        }
        a.stk-link {
            color: #FFD54F !important;
            font-weight: 700;
            text-decoration: none;
        }
        a.stk-link:hover {
            color: #FFF59D !important;
            text-decoration: underline;
        }
        .mkt-tw {
            background: #1B2A44;
            color: #82B1FF;
            padding: 2px 6px;
            border-radius: 3px;
            font-size: 11.5px;
        }
        .mkt-two {
            background: #2C1F3D;
            color: #CE93D8;
            padding: 2px 6px;
            border-radius: 3px;
            font-size: 11.5px;
        }
        .badge-buy {
            background: rgba(255, 59, 48, 0.18);
            color: #FF5252;
            border: 1px solid rgba(255, 82, 82, 0.55);
            padding: 2px 8px;
            border-radius: 12px;
            font-weight: 700;
            font-size: 12px;
        }
        .badge-sell {
            background: rgba(0, 230, 118, 0.15);
            color: #00E676;
            border: 1px solid rgba(0, 230, 118, 0.5);
            padding: 2px 8px;
            border-radius: 12px;
            font-weight: 700;
            font-size: 12px;
        }
        .num-up { color: #FF5252; font-weight: 700; }
        .num-dn { color: #00E676; font-weight: 700; }
        .num-eq { color: #CFD8DC; }
    </style>
    """,
    unsafe_allow_html=True,
)

# 內建常用追蹤券商清單（看盤頁與分點選股共用）
PRESET_BROKERS = {
    "台灣摩根士丹利（大摩）": "1470",
    "美商高盛（高盛）": "1480",
    "摩根大通（小摩）": "8440",
    "新加坡商瑞銀": "1650",
    "美林": "1440",
    "花旗環球": "1590",
    "香港上海匯豐": "8960",
    "凱基-台北": "9268",
    "元大": "9800",
    "富邦": "9600",
}

SCAN_SOURCES = {
    "全市場整體外資（三大法人）": ("insti", "foreign"),
    "全市場投信（三大法人）": ("insti", "trust"),
    "特定分點：台灣摩根士丹利（大摩）": ("broker", "1470"),
    "特定分點：美商高盛（高盛）": ("broker", "1480"),
    "特定分點：新加坡商瑞銀": ("broker", "1650"),
    "特定分點：摩根大通（小摩）": ("broker", "8440"),
}

SMA_CONFIG = [
    (5, "#FF8A65"),
    (10, "#4FC3F7"),
    (20, "#66BB6A"),
    (60, "#FFD54F"),
    (120, "#FFA726"),
    (240, "#E040FB"),
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
}


# =====================================================================
# 共用工具函式
# =====================================================================
def parse_tw_date(date_str: str) -> str | None:
    """相容西元年 (2026/12/09)、8碼西元 (20261209)、民國年 (115/12/09) 與 7 碼民國年 (1151209)。"""
    s = str(date_str).strip()
    if re.fullmatch(r"\d{8}", s):
        return f"{s[:4]}/{s[4:6]}/{s[6:8]}"
    if re.fullmatch(r"\d{7}", s):
        y, m, d = int(s[:3]) + 1911, int(s[3:5]), int(s[5:7])
        return f"{y:04d}/{m:02d}/{d:02d}"
    parts = s.replace("-", "/").split("/")
    if len(parts) != 3:
        return None
    try:
        y, m, d = int(parts[0]), int(parts[1]), int(parts[2])
        if y < 1911:
            y += 1911
        return f"{y:04d}/{m:02d}/{d:02d}"
    except ValueError:
        return None


def safe_float(val) -> float | None:
    try:
        s = str(val).replace(",", "").replace("+", "").strip()
        if not s or s in ("--", "-", "---", "X0.00", "N/A"):
            return None
        return float(s)
    except ValueError:
        return None


def safe_int(val) -> int:
    f = safe_float(val)
    return int(round(f)) if f is not None else 0


@st.cache_data(ttl=14400, show_spinner=False)
def fetch_tw_stock_directory() -> dict[str, dict]:
    """一次取得全上市、上櫃股票中文名稱、市場別與最新收盤價／漲跌幅。"""
    directory: dict[str, dict] = {}

    # 1. 上市 TWSE OpenAPI
    try:
        r = requests.get(
            "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL",
            headers=HEADERS,
            timeout=10,
        )
        if r.ok:
            for item in r.json():
                code = str(item.get("Code", "")).strip()
                if not code:
                    continue
                close_v = safe_float(item.get("ClosingPrice"))
                chg_v = safe_float(item.get("Change"))
                chg_pct = None
                if close_v is not None and chg_v is not None and (close_v - chg_v) > 0:
                    chg_pct = (chg_v / (close_v - chg_v)) * 100
                directory[code] = {
                    "name": str(item.get("Name", "")).strip(),
                    "market": "TW",
                    "date_str": parse_tw_date(item.get("Date", "")),
                    "open": safe_float(item.get("OpeningPrice")),
                    "high": safe_float(item.get("HighestPrice")),
                    "low": safe_float(item.get("LowestPrice")),
                    "close": close_v,
                    "change": chg_v,
                    "change_pct": chg_pct,
                    "volume": safe_float(item.get("TradeVolume")),
                }
    except Exception:
        pass

    # 2. 上櫃 TPEx OpenAPI
    try:
        r = requests.get(
            "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes",
            headers=HEADERS,
            timeout=10,
        )
        if r.ok:
            for item in r.json():
                code = str(item.get("SecuritiesCompanyCode", "")).strip()
                if not code:
                    continue
                close_v = safe_float(item.get("Close"))
                chg_v = safe_float(item.get("Change"))
                chg_pct = None
                if close_v is not None and chg_v is not None and (close_v - chg_v) > 0:
                    chg_pct = (chg_v / (close_v - chg_v)) * 100
                directory[code] = {
                    "name": str(item.get("CompanyName", "")).strip(),
                    "market": "TWO",
                    "date_str": parse_tw_date(item.get("Date", "")),
                    "open": safe_float(item.get("Open")),
                    "high": safe_float(item.get("High")),
                    "low": safe_float(item.get("Low")),
                    "close": close_v,
                    "change": chg_v,
                    "change_pct": chg_pct,
                    "volume": safe_float(item.get("TradingShares")),
                }
    except Exception:
        pass

    return directory


# =====================================================================
# 分頁 A：分點籌碼看盤（資料抓取與 ECharts 繪圖）
# =====================================================================
@st.cache_data(ttl=1800, show_spinner=False)
def fetch_twse_month_rows(stock_id: str, target_date: date) -> tuple[list[dict], str]:
    ym_str = target_date.strftime("%Y%m01")
    url = f"https://www.twse.com.tw/exchangeReport/STOCK_DAY?response=json&date={ym_str}&stockNo={stock_id}"
    rows: list[dict] = []
    stock_name = ""
    try:
        r = requests.get(url, headers=HEADERS, timeout=10)
        if not r.ok:
            return rows, stock_name
        data = r.json()
        if data.get("stat") != "OK":
            return rows, stock_name

        m = re.search(rf"{re.escape(stock_id)}\s+(\S+)", str(data.get("title", "")))
        if m:
            stock_name = m.group(1).strip()

        for row in data.get("data", []):
            d_str = parse_tw_date(row[0])
            o = safe_float(row[3])
            h = safe_float(row[4])
            l = safe_float(row[5])
            c = safe_float(row[6])
            v = safe_float(row[1])
            if d_str and None not in (o, h, l, c):
                rows.append(
                    {
                        "Date": pd.Timestamp(d_str),
                        "Open": o,
                        "High": h,
                        "Low": l,
                        "Close": c,
                        "Volume": v or 0.0,
                    }
                )
    except Exception:
        pass
    return rows, stock_name


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_price_data(stock_id: str, start_date: date, end_date: date) -> tuple[pd.DataFrame, str]:
    directory = fetch_tw_stock_directory()
    info = directory.get(stock_id, {})
    stock_name = info.get("name", "")

    fetch_start = start_date - timedelta(days=420)
    fetch_end = end_date + timedelta(days=5)
    preferred_suffixes = (".TWO", ".TW") if info.get("market") == "TWO" else (".TW", ".TWO")

    df = pd.DataFrame()
    used_suffix = ""
    for suffix in preferred_suffixes:
        ticker = f"{stock_id}{suffix}"
        try:
            raw = yf.Ticker(ticker).history(
                start=fetch_start.strftime("%Y-%m-%d"),
                end=fetch_end.strftime("%Y-%m-%d"),
                auto_adjust=True,
            )
        except Exception:
            raw = pd.DataFrame()

        if not raw.empty:
            df = raw.reset_index()
            df["Date"] = pd.to_datetime(df["Date"]).dt.tz_localize(None).dt.normalize()
            df = df[["Date", "Open", "High", "Low", "Close", "Volume"]].copy()
            used_suffix = suffix
            break

    if df.empty:
        return pd.DataFrame(), stock_name

    patch_rows: list[dict] = []
    if used_suffix == ".TW":
        twse_rows, twse_name = fetch_twse_month_rows(stock_id, end_date)
        if twse_name and not stock_name:
            stock_name = twse_name
        patch_rows.extend(twse_rows)

    if info.get("date_str") and None not in (
        info.get("open"),
        info.get("high"),
        info.get("low"),
        info.get("close"),
    ):
        patch_rows.append(
            {
                "Date": pd.Timestamp(info["date_str"]),
                "Open": info["open"],
                "High": info["high"],
                "Low": info["low"],
                "Close": info["close"],
                "Volume": info.get("volume") or 0.0,
            }
        )

    if patch_rows:
        last_yf_date = df["Date"].max()
        patch_df = pd.DataFrame(patch_rows)
        patch_df["Date"] = pd.to_datetime(patch_df["Date"]).dt.normalize()
        newer = patch_df[patch_df["Date"] > last_yf_date]
        if not newer.empty:
            df = pd.concat([df, newer], ignore_index=True)

    df = df.drop_duplicates(subset=["Date"], keep="last").sort_values("Date").reset_index(drop=True)

    df["PrevClose"] = df["Close"].shift(1)
    df["Change"] = df["Close"] - df["PrevClose"]
    df["ChangePct"] = (df["Change"] / df["PrevClose"]) * 100
    df["VolLots"] = (df["Volume"] / 1000.0).round().astype(int)

    for period, _ in SMA_CONFIG:
        df[f"SMA{period}"] = df["Close"].rolling(period).mean()
        df[f"SMA{period}_dir"] = (df[f"SMA{period}"] >= df[f"SMA{period}"].shift(1)).astype(int)

    mask = (df["Date"] >= pd.Timestamp(start_date)) & (df["Date"] <= pd.Timestamp(end_date))
    df = df.loc[mask].copy().reset_index(drop=True)
    df["date_str"] = df["Date"].dt.strftime("%Y/%m/%d")
    weekdays = ["一", "二", "三", "四", "五", "六", "日"]
    df["weekday"] = df["Date"].dt.day_of_week.map(lambda i: weekdays[i])

    return df, stock_name


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_broker_daily(stock_id: str, broker_id: str, start_date: date, end_date: date) -> tuple[pd.DataFrame, str]:
    url = (
        "https://fubon-ebrokerdj.fbs.com.tw/z/zc/zco/zco0/zco0.djhtm"
        f"?A={stock_id}&BHID={broker_id}&b={broker_id}"
        f"&C=1&D={start_date.strftime('%Y-%m-%d')}&E={end_date.strftime('%Y-%m-%d')}&ver=V3"
    )
    fallback_name = ""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=12)
        resp.encoding = "cp950"
    except requests.RequestException:
        return pd.DataFrame(columns=["date_str", "buy", "sell", "net"]), fallback_name

    soup = BeautifulSoup(resp.text, "html.parser")
    text_all = soup.get_text(" ", strip=True)
    m = re.search(rf"([\u4e00-\u9fffA-Za-z0-9\-]+)\s*\({re.escape(stock_id)}\)", text_all)
    if m:
        fallback_name = m.group(1).strip()

    rows = []
    for tr in soup.find_all("tr"):
        cols = [td.get_text(strip=True).replace(",", "") for td in tr.find_all("td")]
        if len(cols) >= 5 and ("/" in cols[0] or "-" in cols[0]):
            d_str = parse_tw_date(cols[0])
            if not d_str:
                continue
            try:
                rows.append(
                    {
                        "date_str": d_str,
                        "buy": int(cols[1]),
                        "sell": int(cols[2]),
                        "net": int(cols[4]),
                    }
                )
            except ValueError:
                continue

    if not rows:
        return pd.DataFrame(columns=["date_str", "buy", "sell", "net"]), fallback_name

    return pd.DataFrame(rows).drop_duplicates(subset=["date_str"]), fallback_name


def render_xq_chart(
    stock_id: str,
    stock_name: str,
    price_df: pd.DataFrame,
    brokers_payload: list[dict],
) -> None:
    records = []
    for _, r in price_df.iterrows():
        rec = {
            "date": r["date_str"],
            "wd": r["weekday"],
            "open": round(float(r["Open"]), 2),
            "high": round(float(r["High"]), 2),
            "low": round(float(r["Low"]), 2),
            "close": round(float(r["Close"]), 2),
            "prevClose": None if pd.isna(r["PrevClose"]) else round(float(r["PrevClose"]), 2),
            "change": None if pd.isna(r["Change"]) else round(float(r["Change"]), 2),
            "changePct": None if pd.isna(r["ChangePct"]) else round(float(r["ChangePct"]), 2),
            "vol": int(r["VolLots"]),
            "smas": {},
            "smaDirs": {},
        }
        for period, _ in SMA_CONFIG:
            val = r[f"SMA{period}"]
            rec["smas"][str(period)] = None if pd.isna(val) else round(float(val), 2)
            rec["smaDirs"][str(period)] = int(r[f"SMA{period}_dir"]) if not pd.isna(val) else 1
        records.append(rec)

    payload = {
        "stockId": stock_id,
        "stockName": stock_name or stock_id,
        "records": records,
        "smas": [{"period": str(p), "color": c} for p, c in SMA_CONFIG],
        "brokers": brokers_payload,
    }
    data_json = json.dumps(payload, ensure_ascii=False)

    html_code = f"""
<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8" />
<script src="https://cdn.jsdelivr.net/npm/echarts@5.5.0/dist/echarts.min.js"></script>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    background: #000000;
    color: #E8EAED;
    font-family: "Microsoft JhengHei", "PingFang TC", Consolas, monospace;
    overflow: hidden;
    user-select: none;
  }}
  .wrapper {{
    width: 100%;
    height: 910px;
    display: flex;
    flex-direction: column;
    background: #000000;
    border: 1px solid #3A3D45;
  }}
  .top-header {{
    height: 34px;
    background: #08090C;
    border-bottom: 1px solid #2A2D35;
    padding: 0 10px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 14px;
    white-space: nowrap;
    overflow: hidden;
  }}
  .top-left {{ display: flex; align-items: center; gap: 10px; }}
  .stock-title {{ color: #FFD54F; font-weight: 700; font-size: 15px; }}
  .tag-mode {{ color: #B0BEC5; font-size: 13px; }}
  .date-txt {{ color: #FFFFFF; font-weight: 700; }}
  .kv-lbl {{ color: #C5CAE9; margin-right: 2px; }}
  .val-up {{ color: #FF4444; font-weight: 700; }}
  .val-dn {{ color: #00E676; font-weight: 700; }}
  .val-eq {{ color: #FFFFFF; font-weight: 700; }}
  .btn-toggle {{
    background: #1E2430;
    color: #FFFFFF;
    border: 1px solid #5C667A;
    border-radius: 3px;
    padding: 3px 9px;
    font-size: 12px;
    cursor: pointer;
  }}
  .btn-toggle:hover {{ background: #2D3648; }}
  .sma-bar {{
    height: 25px;
    background: #000000;
    border-bottom: 1px solid #2B1A1A;
    padding: 0 10px;
    display: flex;
    align-items: center;
    gap: 14px;
    font-size: 13px;
    font-weight: 700;
    overflow: hidden;
    white-space: nowrap;
  }}
  .chart-area {{ position: relative; width: 100%; height: 850px; background: #000000; }}
  #main-chart {{ width: 100%; height: 100%; }}
  .broker-strip {{
    position: absolute;
    left: 0;
    right: 68px;
    height: 24px;
    background: rgba(12, 13, 18, 0.92);
    border-top: 1px solid #7A2929;
    border-bottom: 1px solid #2A2D35;
    padding: 0 10px;
    display: flex;
    align-items: center;
    gap: 14px;
    font-size: 13px;
    pointer-events: none;
    z-index: 5;
  }}
  .b-tag {{ color: #B0BEC5; }}
  .b-name {{
    background: #191D26;
    border: 1px solid #4A5162;
    color: #FFFFFF;
    padding: 1px 8px;
    font-weight: 700;
    border-radius: 2px;
  }}
  .b-stat {{ color: #D0D4DC; }}
  #inquiry-box {{
    position: absolute;
    top: 68px;
    left: 56%;
    width: 230px;
    background: rgba(8, 9, 12, 0.95);
    border: 2px solid #9AA0A6;
    box-shadow: 0 6px 22px rgba(0,0,0,0.85);
    z-index: 20;
    font-size: 12.5px;
    display: block;
  }}
  .inq-header {{
    background: linear-gradient(180deg, #CFD6DF 0%, #99A3B0 100%);
    color: #111111;
    font-weight: 700;
    padding: 3px 8px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    cursor: move;
  }}
  .inq-close {{
    background: #D32F2F;
    color: #FFFFFF;
    border: none;
    width: 18px;
    height: 18px;
    line-height: 16px;
    text-align: center;
    font-weight: 700;
    cursor: pointer;
    border-radius: 2px;
  }}
  .inq-body {{ padding: 4px 8px 6px 8px; }}
  .inq-row {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 1.5px 0;
    border-bottom: 1px solid #1C1F26;
  }}
  .inq-row:last-child {{ border-bottom: none; }}
  .inq-lbl {{ color: #CFD8DC; }}
  .inq-val {{ color: #FFFFFF; font-family: Consolas, monospace; font-weight: 700; }}
  .inq-sep {{ height: 1px; background: #454A54; margin: 4px 0; }}
  .inq-broker-grp {{
    border: 1px solid #7A2929;
    background: rgba(30, 12, 12, 0.35);
    padding: 2px 5px;
    margin-top: 4px;
  }}
  .inq-broker-title {{
    color: #FFD54F;
    font-size: 11.5px;
    font-weight: 700;
    border-bottom: 1px solid #3A2222;
    padding-bottom: 1px;
    margin-bottom: 2px;
  }}
</style>
</head>
<body>
<div class="wrapper">
  <div class="top-header">
    <div class="top-left" id="top-info"></div>
    <button class="btn-toggle" id="toggle-inq-btn">隱藏 查價視窗</button>
  </div>
  <div class="sma-bar" id="sma-bar"></div>
  <div class="chart-area">
    <div id="main-chart"></div>
    <div class="broker-strip" id="strip-0" style="top: 326px;"></div>
    <div class="broker-strip" id="strip-1" style="top: 492px;"></div>
    <div class="broker-strip" id="strip-2" style="top: 658px;"></div>
    <div id="inquiry-box">
      <div class="inq-header" id="inq-drag-handle">
        <span>查價</span>
        <button class="inq-close" id="inq-close-btn" title="關閉">×</button>
      </div>
      <div class="inq-body" id="inq-body"></div>
    </div>
  </div>
</div>

<script>
const PAYLOAD = {data_json};
const records = PAYLOAD.records;
const brokers = PAYLOAD.brokers;
const smas = PAYLOAD.smas;
const dates = records.map(r => r.date);
const ohlc = records.map(r => [r.open, r.close, r.low, r.high]);

function fmtNum(v, digits = 2) {{
  if (v === null || v === undefined || Number.isNaN(v)) return "--";
  return Number(v).toFixed(digits);
}}
function fmtInt(v) {{
  if (v === null || v === undefined || Number.isNaN(v)) return "--";
  return Math.round(v).toLocaleString("en-US");
}}
function fmtSignedInt(v) {{
  if (v === null || v === undefined || Number.isNaN(v)) return "--";
  const n = Math.round(v);
  return (n > 0 ? "+" : "") + n.toLocaleString("en-US");
}}
function priceClass(val, ref) {{
  if (val === null || ref === null || ref === undefined) return "val-eq";
  if (val > ref) return "val-up";
  if (val < ref) return "val-dn";
  return "val-eq";
}}
function arrowHtml(isUp) {{
  return isUp
    ? '<span style="color:#FF4444;margin-left:2px;">↑</span>'
    : '<span style="color:#00E676;margin-left:2px;">↓</span>';
}}
function axisKFormat(val) {{
  const abs = Math.abs(val);
  if (abs >= 1000) return (val / 1000).toFixed(abs >= 10000 ? 0 : 1) + "K";
  return String(Math.round(val));
}}

function updatePanels(idx) {{
  if (idx < 0 || idx >= records.length) return;
  const r = records[idx];
  const ref = r.prevClose;
  const chgCls = r.change > 0 ? "val-up" : (r.change < 0 ? "val-dn" : "val-eq");
  const chgSign = r.change > 0 ? "+" : "";
  const chgTxt = r.change === null ? "--" : `${{chgSign}}${{fmtNum(r.change)}} (${{chgSign}}${{fmtNum(r.changePct)}}%)`;

  document.getElementById("top-info").innerHTML = `
    <span class="stock-title">${{PAYLOAD.stockName}}(${{PAYLOAD.stockId}})</span>
    <span class="tag-mode">還原日線圖</span>
    <span class="date-txt">${{r.date}}</span>
    <span><span class="kv-lbl">開</span><span class="${{priceClass(r.open, ref)}}">${{fmtNum(r.open)}}</span></span>
    <span><span class="kv-lbl">高</span><span class="${{priceClass(r.high, ref)}}">${{fmtNum(r.high)}}</span></span>
    <span><span class="kv-lbl">低</span><span class="${{priceClass(r.low, ref)}}">${{fmtNum(r.low)}}</span></span>
    <span><span class="kv-lbl">收</span><span class="${{priceClass(r.close, ref)}}">${{fmtNum(r.close)}} 元</span></span>
    <span><span class="kv-lbl">量</span><span class="val-eq">${{fmtInt(r.vol)}} 張</span></span>
    <span class="${{chgCls}}">${{chgTxt}}</span>
  `;

  document.getElementById("sma-bar").innerHTML = smas.map(s => {{
    const val = r.smas[s.period];
    const dir = r.smaDirs[s.period];
    return `<span style="color:${{s.color}}">SMA${{s.period}} ${{fmtNum(val)}}${{val !== null ? arrowHtml(dir === 1) : ""}}</span>`;
  }}).join("");

  brokers.forEach((b, i) => {{
    const net = b.net[idx];
    const cum = b.cum[idx];
    const netCls = net > 0 ? "val-up" : (net < 0 ? "val-dn" : "val-eq");
    const arrow = net !== 0 ? arrowHtml(net > 0) : "";
    document.getElementById(`strip-${{i}}`).innerHTML = `
      <span class="b-tag">分點進出</span>
      <span class="b-tag">追蹤券商</span>
      <span class="b-name">${{b.name}}</span>
      <span class="b-stat">買賣超 <span class="${{netCls}}">${{fmtInt(net)}}</span>${{arrow}} 張</span>
      <span class="b-stat">累計買賣超 <span class="${{cum >= 0 ? 'val-up' : 'val-dn'}}">${{fmtInt(cum)}}</span>${{arrow}} 張</span>
    `;
  }});

  const smaRows = smas.map(s => {{
    const val = r.smas[s.period];
    const dir = r.smaDirs[s.period];
    return `
      <div class="inq-row">
        <span class="inq-lbl" style="color:${{s.color}}">SMA${{s.period}}</span>
        <span class="inq-val">${{fmtNum(val)}}${{val !== null ? arrowHtml(dir === 1) : ""}}</span>
      </div>`;
  }}).join("");

  const brokerRows = brokers.map(b => {{
    const net = b.net[idx];
    const cum = b.cum[idx];
    const netCls = net > 0 ? "val-up" : (net < 0 ? "val-dn" : "val-eq");
    const cumCls = cum >= 0 ? "val-up" : "val-dn";
    return `
      <div class="inq-broker-grp">
        <div class="inq-broker-title">${{b.shortName}}（${{b.code}}）</div>
        <div class="inq-row">
          <span class="inq-lbl">買賣超</span>
          <span class="inq-val ${{netCls}}">${{fmtSignedInt(net)}} 張${{net !== 0 ? arrowHtml(net > 0) : ""}}</span>
        </div>
        <div class="inq-row">
          <span class="inq-lbl">累計買賣超</span>
          <span class="inq-val ${{cumCls}}">${{fmtSignedInt(cum)}} 張${{net !== 0 ? arrowHtml(net > 0) : ""}}</span>
        </div>
      </div>`;
  }}).join("");

  document.getElementById("inq-body").innerHTML = `
    <div class="inq-row"><span class="inq-lbl">時間</span><span class="inq-val">${{r.date}}(${{r.wd}})</span></div>
    <div class="inq-row"><span class="inq-lbl">商品名稱</span><span class="inq-val" style="color:#FFD54F;">${{PAYLOAD.stockName}}</span></div>
    <div class="inq-row"><span class="inq-lbl">開</span><span class="inq-val ${{priceClass(r.open, ref)}}">${{fmtNum(r.open)}}</span></div>
    <div class="inq-row"><span class="inq-lbl">高</span><span class="inq-val ${{priceClass(r.high, ref)}}">${{fmtNum(r.high)}}</span></div>
    <div class="inq-row"><span class="inq-lbl">低</span><span class="inq-val ${{priceClass(r.low, ref)}}">${{fmtNum(r.low)}}</span></div>
    <div class="inq-row"><span class="inq-lbl">收</span><span class="inq-val ${{priceClass(r.close, ref)}}">${{fmtNum(r.close)}}</span></div>
    <div class="inq-row"><span class="inq-lbl">漲跌</span><span class="inq-val ${{chgCls}}">${{r.change === null ? "--" : (r.change > 0 ? "+" : "") + fmtNum(r.change)}}</span></div>
    <div class="inq-row"><span class="inq-lbl">漲跌幅</span><span class="inq-val ${{chgCls}}">${{r.changePct === null ? "--" : (r.changePct > 0 ? "+" : "") + fmtNum(r.changePct) + "%"}}</span></div>
    <div class="inq-row"><span class="inq-lbl">成交量</span><span class="inq-val">${{fmtInt(r.vol)}} 張</span></div>
    <div class="inq-sep"></div>
    ${{smaRows}}
    ${{brokerRows}}
  `;
}}

const chart = echarts.init(document.getElementById("main-chart"), null, {{ renderer: "canvas" }});
const series = [
  {{
    name: "K線",
    type: "candlestick",
    xAxisIndex: 0,
    yAxisIndex: 0,
    data: ohlc,
    itemStyle: {{ color: "#FF3B30", color0: "#00E676", borderColor: "#FF3B30", borderColor0: "#00E676" }},
    markPoint: {{
      symbol: "none",
      label: {{ color: "#FFFFFF", fontSize: 12, fontWeight: "bold", backgroundColor: "rgba(0,0,0,0.65)", padding: [1, 4] }},
      data: [
        {{ type: "max", valueDim: "highest", label: {{ position: "top", formatter: p => p.value.toFixed(2) }} }},
        {{ type: "min", valueDim: "lowest", label: {{ position: "bottom", formatter: p => p.value.toFixed(2) }} }},
      ],
    }},
  }},
];

smas.forEach(s => {{
  series.push({{
    name: "SMA" + s.period,
    type: "line",
    xAxisIndex: 0,
    yAxisIndex: 0,
    data: records.map(r => r.smas[s.period]),
    showSymbol: false,
    lineStyle: {{ color: s.color, width: 1.15 }},
  }});
}});

brokers.forEach((b, i) => {{
  const gridIdx = i + 1;
  const barYIdx = 1 + i * 2;
  const lineYIdx = 2 + i * 2;
  series.push({{
    name: b.shortName + " 買賣超",
    type: "bar",
    xAxisIndex: gridIdx,
    yAxisIndex: barYIdx,
    data: b.net.map(v => ({{ value: v, itemStyle: {{ color: v >= 0 ? "#FF3B30" : "#00E676" }} }})),
    barMaxWidth: 7,
    markLine: {{
      silent: true,
      symbol: "none",
      lineStyle: {{ color: "#444854", type: "dashed", width: 1 }},
      label: {{ show: false }},
      data: [{{ yAxis: 0 }}],
    }},
  }});
  series.push({{
    name: b.shortName + " 累計",
    type: "line",
    xAxisIndex: gridIdx,
    yAxisIndex: lineYIdx,
    data: b.cum,
    showSymbol: false,
    lineStyle: {{ color: "#E8EAED", width: 1.35 }},
  }});
}});

chart.setOption({{
  backgroundColor: "#000000",
  animation: false,
  axisPointer: {{
    link: [{{ xAxisIndex: "all" }}],
    lineStyle: {{ color: "#9AA0A6", width: 1, type: "dashed" }},
    crossStyle: {{ color: "#9AA0A6", width: 1, type: "dashed" }},
  }},
  tooltip: {{
    trigger: "axis",
    axisPointer: {{ type: "cross" }},
    backgroundColor: "transparent",
    borderWidth: 0,
    extraCssText: "display:none !important;",
    formatter: () => "",
  }},
  grid: [
    {{ left: 8, right: 68, top: 14, height: 300 }},
    {{ left: 8, right: 68, top: 356, height: 126 }},
    {{ left: 8, right: 68, top: 522, height: 126 }},
    {{ left: 8, right: 68, top: 688, height: 112 }},
  ],
  xAxis: [0, 1, 2, 3].map(idx => ({{
    type: "category",
    gridIndex: idx,
    data: dates,
    boundaryGap: true,
    axisLine: {{ lineStyle: {{ color: "#444854" }} }},
    axisTick: {{ show: idx === 3 }},
    axisLabel: {{ show: idx === 3, color: "#CFD8DC", fontSize: 11 }},
    splitLine: {{ show: true, lineStyle: {{ color: "#1C1E24", width: 1 }} }},
    axisPointer: {{ label: {{ show: idx === 3, backgroundColor: "#2962FF", color: "#FFFFFF" }} }},
  }})),
  yAxis: [
    {{
      gridIndex: 0,
      position: "right",
      scale: true,
      axisLabel: {{ color: "#FFFFFF", fontSize: 11.5, formatter: v => v.toFixed(1) }},
      splitLine: {{ lineStyle: {{ color: "#221A1A" }} }},
      axisLine: {{ show: true, lineStyle: {{ color: "#444854" }} }},
    }},
    {{ gridIndex: 1, position: "right", scale: true, splitNumber: 3, axisLabel: {{ color: "#CFD8DC", fontSize: 11, formatter: axisKFormat }}, splitLine: {{ lineStyle: {{ color: "#1B1D24" }} }}, axisLine: {{ show: true, lineStyle: {{ color: "#444854" }} }} }},
    {{ gridIndex: 1, position: "left", scale: true, show: false }},
    {{ gridIndex: 2, position: "right", scale: true, splitNumber: 3, axisLabel: {{ color: "#CFD8DC", fontSize: 11, formatter: axisKFormat }}, splitLine: {{ lineStyle: {{ color: "#1B1D24" }} }}, axisLine: {{ show: true, lineStyle: {{ color: "#444854" }} }} }},
    {{ gridIndex: 2, position: "left", scale: true, show: false }},
    {{ gridIndex: 3, position: "right", scale: true, splitNumber: 3, axisLabel: {{ color: "#CFD8DC", fontSize: 11, formatter: axisKFormat }}, splitLine: {{ lineStyle: {{ color: "#1B1D24" }} }}, axisLine: {{ show: true, lineStyle: {{ color: "#444854" }} }} }},
    {{ gridIndex: 3, position: "left", scale: true, show: false }},
  ],
  dataZoom: [
    {{ type: "inside", xAxisIndex: [0, 1, 2, 3], start: 0, end: 100 }},
    {{ type: "slider", xAxisIndex: [0, 1, 2, 3], bottom: 4, height: 18, borderColor: "#333844", backgroundColor: "#0D0F14", fillerColor: "rgba(64, 196, 255, 0.2)", textStyle: {{ color: "#CFD8DC", fontSize: 10 }}, start: 0, end: 100 }},
  ],
  series,
}});

if (records.length > 0) updatePanels(records.length - 1);
chart.on("updateAxisPointer", function (event) {{
  if (event.axesInfo && event.axesInfo.length > 0) {{
    const idx = event.axesInfo[0].value;
    if (typeof idx === "number") updatePanels(idx);
  }}
}});
window.addEventListener("resize", () => chart.resize());

const inqBox = document.getElementById("inquiry-box");
const toggleBtn = document.getElementById("toggle-inq-btn");
const closeBtn = document.getElementById("inq-close-btn");
function setInqVisible(visible) {{
  inqBox.style.display = visible ? "block" : "none";
  toggleBtn.textContent = visible ? "隱藏 查價視窗" : "開啟 查價視窗";
}}
toggleBtn.addEventListener("click", () => setInqVisible(inqBox.style.display === "none"));
closeBtn.addEventListener("click", () => setInqVisible(false));

const dragHandle = document.getElementById("inq-drag-handle");
let isDragging = false, offsetX = 0, offsetY = 0;
dragHandle.addEventListener("mousedown", (e) => {{
  isDragging = true;
  offsetX = e.clientX - inqBox.offsetLeft;
  offsetY = e.clientY - inqBox.offsetTop;
}});
document.addEventListener("mousemove", (e) => {{
  if (!isDragging) return;
  const parent = inqBox.parentElement;
  let nextLeft = Math.max(0, Math.min(e.clientX - offsetX, parent.clientWidth - inqBox.offsetWidth));
  let nextTop = Math.max(0, Math.min(e.clientY - offsetY, parent.clientHeight - inqBox.offsetHeight));
  inqBox.style.left = nextLeft + "px";
  inqBox.style.top = nextTop + "px";
}});
document.addEventListener("mouseup", () => {{ isDragging = false; }});
</script>
</body>
</html>
"""
    components.html(html_code, height=920, scrolling=False)


# =====================================================================
# 分頁 B：連買連賣選股（全市場三大法人 ＋ 特定外資分點排行）
# =====================================================================
def fetch_twse_t86_single(d: date) -> dict[str, dict]:
    """抓取指定日期上市三大法人買賣超日報（回傳張數）。"""
    url = f"https://www.twse.com.tw/rwd/zh/fund/T86?date={d.strftime('%Y%m%d')}&selectType=ALLBUT0999&response=json"
    result: dict[str, dict] = {}
    try:
        r = requests.get(url, headers=HEADERS, timeout=10)
        if not r.ok:
            return result
        data = r.json()
        if data.get("stat") != "OK" or not data.get("data"):
            return result

        fields = data.get("fields", [])
        idx_f1, idx_f2, idx_it = 4, 7, 10
        for i, f in enumerate(fields):
            if "外陸資買賣超" in f:
                idx_f1 = i
            elif "外資自營商買賣超" in f:
                idx_f2 = i
            elif "投信買賣超" in f:
                idx_it = i

        for row in data["data"]:
            if len(row) <= max(idx_f1, idx_f2, idx_it):
                continue
            code = str(row[0]).strip()
            name = str(row[1]).strip()
            if not code:
                continue
            f_shares = safe_int(row[idx_f1]) + safe_int(row[idx_f2])
            it_shares = safe_int(row[idx_it])
            result[code] = {
                "name": name,
                "market": "TW",
                "foreign": int(round(f_shares / 1000.0)),
                "trust": int(round(it_shares / 1000.0)),
            }
    except Exception:
        pass
    return result


def fetch_tpex_insti_single(d: date) -> dict[str, dict]:
    """抓取指定日期上櫃三大法人買賣超明細（相容新版與舊版 API，回傳張數）。"""
    result: dict[str, dict] = {}

    # 1. 新版 TPEx Open API
    try:
        url_new = (
            "https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade"
            f"?type=Daily&sect=EW&date={d.strftime('%Y/%m/%d')}&response=json"
        )
        r = requests.get(url_new, headers=HEADERS, timeout=10)
        if r.ok:
            data = r.json()
            tables = data.get("tables", [])
            if tables and tables[0].get("data"):
                fields = tables[0].get("fields", [])
                rows = tables[0]["data"]

                idx_ftotal = None
                idx_f1, idx_f2, idx_it = 4, 7, 13
                for i, f in enumerate(fields):
                    if "外資及陸資" in f and "買賣超" in f and "不含" not in f and "自營商" not in f:
                        idx_ftotal = i
                    elif "外資及陸資(不含" in f and "買賣超" in f:
                        idx_f1 = i
                    elif "外資自營商" in f and "買賣超" in f:
                        idx_f2 = i
                    elif "投信" in f and "買賣超" in f:
                        idx_it = i

                for row in rows:
                    if len(row) <= idx_it:
                        continue
                    code = str(row[0]).strip()
                    name = str(row[1]).strip()
                    if not code:
                        continue
                    if idx_ftotal is not None and len(row) > idx_ftotal:
                        f_shares = safe_int(row[idx_ftotal])
                    else:
                        f_shares = safe_int(row[idx_f1]) + safe_int(row[idx_f2])
                    it_shares = safe_int(row[idx_it])
                    result[code] = {
                        "name": name,
                        "market": "TWO",
                        "foreign": int(round(f_shares / 1000.0)),
                        "trust": int(round(it_shares / 1000.0)),
                    }
                if result:
                    return result
    except Exception:
        pass

    # 2. 舊版 TPEx API 備援
    try:
        roc_d = f"{d.year - 1911}/{d.month:02d}/{d.day:02d}"
        url_old = (
            "https://www.tpex.org.tw/web/stock/3insti/daily_trade/3itrade_hedge_result.php"
            f"?l=zh-tw&o=json&se=EW&t=D&d={roc_d}"
        )
        r = requests.get(url_old, headers=HEADERS, timeout=10)
        if r.ok:
            data = r.json()
            for row in data.get("aaData", []):
                if len(row) <= 13:
                    continue
                code = str(row[0]).strip()
                name = str(row[1]).strip()
                if not code:
                    continue
                f_shares = safe_int(row[10])
                it_shares = safe_int(row[13])
                result[code] = {
                    "name": name,
                    "market": "TWO",
                    "foreign": int(round(f_shares / 1000.0)),
                    "trust": int(round(it_shares / 1000.0)),
                }
    except Exception:
        pass

    return result


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_insti_history(target_days: int = 10) -> tuple[list[str], dict[str, dict[str, dict]]]:
    """往回抓取最近 target_days 個有效交易日的全市場上市＋上櫃三大法人資料。"""
    valid_dates: list[str] = []
    history: dict[str, dict[str, dict]] = {}
    today = date.today()

    for offset in range(0, 32):
        if len(valid_dates) >= target_days:
            break
        d = today - timedelta(days=offset)
        if d.weekday() >= 5:
            continue

        # 上市與上櫃屬不同網域，可同時抓以縮短一半等待時間
        with ThreadPoolExecutor(max_workers=2) as ex:
            f_twse = ex.submit(fetch_twse_t86_single, d)
            f_tpex = ex.submit(fetch_tpex_insti_single, d)
            twse_map = f_twse.result()
            tpex_map = f_tpex.result()

        merged = {}
        merged.update(twse_map)
        merged.update(tpex_map)

        if merged:
            d_str = d.strftime("%Y/%m/%d")
            valid_dates.append(d_str)
            history[d_str] = merged
        time.sleep(0.18)

    return valid_dates, history


def parse_stock_cell(td) -> tuple[str, str] | None:
    """從富邦 zgb0.djhtm 表格單元格解析股票代號與中文名稱（相容 JS GenLink2stk 與純文字）。"""
    raw = str(td)
    m_js = re.search(
        r"GenLink2stk\s*\(\s*['\"][A-Za-z]*(\d{4,6}[A-Za-z]?)['\"]\s*,\s*['\"]([^'\"]+)['\"]\s*\)",
        raw,
    )
    if m_js:
        return m_js.group(1).strip(), m_js.group(2).strip()

    txt = td.get_text(strip=True)
    m_txt = re.match(r"^(\d{4,6}[A-Za-z]?)\s*(.+)$", txt)
    if m_txt:
        return m_txt.group(1).strip(), m_txt.group(2).strip()
    return None


def fetch_fubon_broker_rank_single(broker_id: str, d: date) -> dict[str, dict]:
    """抓取指定分點在單一日期的買超／賣超排行（zgb0.djhtm）。"""
    d_param = f"{d.year}-{d.month}-{d.day}"
    url = (
        f"https://fubon-ebrokerdj.fbs.com.tw/z/zg/zgb/zgb0.djhtm"
        f"?a={broker_id}&b={broker_id}&c=E&e={d_param}&f={d_param}"
    )
    result: dict[str, dict] = {}
    try:
        resp = requests.get(url, headers=HEADERS, timeout=10)
        resp.encoding = "cp950"
        if not resp.ok:
            return result
    except requests.RequestException:
        return result

    soup = BeautifulSoup(resp.text, "html.parser")
    text_all = soup.get_text(" ", strip=True)

    # 驗證頁面回傳的資料日期是否真的等於請求日期（避免假日重複抓到前一個交易日）
    m_date = re.search(r"資料日期[：:]\s*(\d{4}[/-]?\d{1,2}[/-]?\d{1,2}|\d{3}[/-]\d{1,2}[/-]\d{1,2})", text_all)
    if m_date:
        page_date = parse_tw_date(m_date.group(1))
        if page_date and page_date != d.strftime("%Y/%m/%d"):
            return result

    for tr in soup.find_all("tr"):
        if tr.find("tr"):
            continue
        tds = tr.find_all("td", recursive=False)
        groups = []
        if len(tds) == 4:
            groups.append(tds)
        elif len(tds) == 8:
            groups.append(tds[:4])
            groups.append(tds[4:8])

        for grp in groups:
            parsed = parse_stock_cell(grp[0])
            if not parsed:
                continue
            code, name = parsed
            net_val = safe_float(grp[3].get_text(strip=True))
            if net_val is None:
                continue
            result[code] = {
                "name": name,
                "net": int(round(net_val)),
            }

    return result


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_broker_rank_history(broker_id: str, target_days: int = 10) -> tuple[list[str], dict[str, dict[str, dict]]]:
    """往回抓取特定外資分點最近 target_days 個有效交易日的進出排行。"""
    valid_dates: list[str] = []
    history: dict[str, dict[str, dict]] = {}
    today = date.today()
    last_sig = None

    for offset in range(0, 32):
        if len(valid_dates) >= target_days:
            break
        d = today - timedelta(days=offset)
        if d.weekday() >= 5:
            continue

        day_map = fetch_fubon_broker_rank_single(broker_id, d)
        if day_map:
            # 額外防呆：若與上一筆抓到的內容完全一致則略過
            sig = tuple(sorted((k, v["net"]) for k, v in list(day_map.items())[:15]))
            if sig != last_sig:
                d_str = d.strftime("%Y/%m/%d")
                valid_dates.append(d_str)
                history[d_str] = day_map
                last_sig = sig
        time.sleep(0.18)

    return valid_dates, history


def compute_streak_results(
    valid_dates: list[str],
    history: dict[str, dict[str, dict]],
    source_type: str,
    metric_key: str,
    direction: str,
    min_days: int,
    market_filter: str,
    exclude_etf: bool,
    min_lots: int,
    directory: dict[str, dict],
) -> pd.DataFrame:
    """依據篩選條件計算連買或連賣天數與區間累計張數。"""
    if not valid_dates:
        return pd.DataFrame()

    latest_date = valid_dates[0]
    latest_map = history[latest_date]
    total_days = len(valid_dates)
    results = []

    for code, item in latest_map.items():
        # 排除 6 碼權證
        if len(code) >= 6 and not code.startswith("00"):
            continue
        if exclude_etf and code.startswith("00"):
            continue

        dir_info = directory.get(code, {})
        mkt = item.get("market") or dir_info.get("market") or ""
        if market_filter == "僅上市" and mkt != "TW":
            continue
        if market_filter == "僅上櫃" and mkt != "TWO":
            continue

        # 收集該股票在各交易日的買賣超張數（由新到舊）
        daily_vals = []
        for d_str in valid_dates:
            rec = history[d_str].get(code)
            if rec is None:
                daily_vals.append(0)
            else:
                daily_vals.append(rec[metric_key] if source_type == "insti" else rec["net"])

        # 計算從最新交易日往回推的連續天數
        streak = 0
        for v in daily_vals:
            if direction == "連買" and v > 0:
                streak += 1
            elif direction == "連賣" and v < 0:
                streak += 1
            else:
                break

        if streak < min_days:
            continue

        streak_sum = sum(daily_vals[:streak])
        if direction == "連買" and streak_sum < min_lots:
            continue
        if direction == "連賣" and abs(streak_sum) < min_lots:
            continue

        name = dir_info.get("name") or item.get("name") or ""
        row = {
            "code": code,
            "name": name,
            "market": "上市" if mkt == "TW" else ("上櫃" if mkt == "TWO" else "-"),
            "close": dir_info.get("close"),
            "change_pct": dir_info.get("change_pct"),
            "streak": streak,
            "is_max_streak": streak == total_days,
            "streak_sum": streak_sum,
            "abs_sum": abs(streak_sum),
        }
        for i, d_str in enumerate(valid_dates):
            row[d_str] = daily_vals[i]
        results.append(row)

    return pd.DataFrame(results)


def render_scanner_html_table(df: pd.DataFrame, valid_dates: list[str], direction: str) -> None:
    """渲染深色選股結果表，每檔股票皆為開新分頁直接看盤的超連結。"""
    display_dates = valid_dates[:5]
    short_headers = [d[5:] for d in display_dates]  # 顯示 MM/DD

    th_days = "".join(f"<th>{h}</th>" for h in short_headers)
    sum_label = "連買合計(張)" if direction == "連買" else "連賣合計(張)"

    rows_html = []
    for _, r in df.iterrows():
        code = html_lib.escape(str(r["code"]))
        name = html_lib.escape(str(r["name"]))
        mkt = r["market"]
        mkt_cls = "mkt-tw" if mkt == "上市" else "mkt-two"

        close_str = f"{r['close']:.2f}" if pd.notna(r["close"]) else "--"
        if pd.notna(r["change_pct"]):
            pct = float(r["change_pct"])
            pct_cls = "num-up" if pct > 0 else ("num-dn" if pct < 0 else "num-eq")
            pct_str = f"{pct:+.2f}%"
        else:
            pct_cls = "num-eq"
            pct_str = "--"

        plus_mark = "+" if r["is_max_streak"] else ""
        action_char = "買" if direction == "連買" else "賣"
        badge_cls = "badge-buy" if direction == "連買" else "badge-sell"
        badge_txt = f"連 {int(r['streak'])}{plus_mark} {action_char}"

        sum_val = int(r["streak_sum"])
        sum_cls = "num-up" if sum_val > 0 else ("num-dn" if sum_val < 0 else "num-eq")

        day_cells = []
        for d_str in display_dates:
            v = int(r[d_str])
            cls = "num-up" if v > 0 else ("num-dn" if v < 0 else "num-eq")
            day_cells.append(f'<td class="{cls}">{v:+,}</td>')

        rows_html.append(
            f"<tr>"
            f'<td class="left"><a href="?stock={code}" target="_blank" class="stk-link">{code} {name}</a></td>'
            f'<td class="center"><span class="{mkt_cls}">{mkt}</span></td>'
            f"<td>{close_str}</td>"
            f'<td class="{pct_cls}">{pct_str}</td>'
            f'<td class="center"><span class="{badge_cls}">{badge_txt}</span></td>'
            f'<td class="{sum_cls}">{sum_val:+,}</td>'
            f"{''.join(day_cells)}"
            f"</tr>"
        )

    table_html = f"""
    <div class="scan-table-wrap">
      <table class="scan-table">
        <thead>
          <tr>
            <th class="left">股票（點擊開新分頁看圖）</th>
            <th class="center">市場</th>
            <th>最新收盤</th>
            <th>漲跌幅</th>
            <th class="center">連續狀態</th>
            <th>{sum_label}</th>
            {th_days}
          </tr>
        </thead>
        <tbody>
          {''.join(rows_html)}
        </tbody>
      </table>
    </div>
    """
    st.markdown(table_html, unsafe_allow_html=True)


# =====================================================================
# URL 參數初始化（從選股名單點超連結進來時自動帶入個股並切到看盤頁）
# =====================================================================
qp_stock = st.query_params.get("stock", "").strip()
if "init_done" not in st.session_state:
    st.session_state["init_done"] = True
    st.session_state["page_mode"] = "分點籌碼看盤"
    st.session_state["chart_stock_id"] = qp_stock if qp_stock else "2356"


# =====================================================================
# 側邊欄主導覽與設定
# =====================================================================
with st.sidebar:
    st.markdown("### 功能分頁")
    page_mode = st.radio(
        "選擇功能",
        ["分點籌碼看盤", "連買連賣選股"],
        key="page_mode",
        label_visibility="collapsed",
    )
    st.markdown("---")

    if page_mode == "分點籌碼看盤":
        st.markdown("#### 籌碼看盤設定")
        stock_id = st.text_input(
            "股票代號",
            key="chart_stock_id",
            max_chars=6,
        ).strip()

        today = date.today()
        preset = st.selectbox("統計區間", ["近 3 個月", "近 6 個月", "近 1 年", "自訂日期"], index=1)
        if preset == "近 3 個月":
            start_date, end_date = today - timedelta(days=90), today
        elif preset == "近 6 個月":
            start_date, end_date = today - timedelta(days=180), today
        elif preset == "近 1 年":
            start_date, end_date = today - timedelta(days=365), today
        else:
            start_date = st.date_input("起始日期", value=today - timedelta(days=180))
            end_date = st.date_input("結束日期", value=today)

        st.markdown("---")
        st.markdown("#### 追蹤分點設定")
        broker_labels = list(PRESET_BROKERS.keys())
        sel1 = st.selectbox("副圖 1 分點", broker_labels, index=0)
        sel2 = st.selectbox("副圖 2 分點", broker_labels, index=1)
        sel3 = st.selectbox("副圖 3 分點", broker_labels, index=3)

        if st.button("清除快取並重新抓取", width="stretch"):
            st.cache_data.clear()
            st.rerun()

    else:
        st.markdown("#### 選股篩選條件")
        scan_source_label = st.selectbox("追蹤對象", list(SCAN_SOURCES.keys()), index=0)
        direction = st.selectbox("買賣方向", ["連買", "連賣"], index=0)
        min_days = st.selectbox("連續天數（天以上）", [2, 3, 4, 5, 6, 7, 8, 10], index=1)
        market_filter = st.selectbox("市場別", ["全部（上市＋上櫃）", "僅上市", "僅上櫃"], index=0)
        exclude_etf = st.checkbox("排除 ETF（00 開頭）", value=True)
        min_lots = st.number_input("最低累計張數", min_value=0, max_value=500000, value=300, step=100)

        st.markdown("---")
        if st.button("清除快取並重新抓取最新盤後", width="stretch"):
            st.cache_data.clear()
            st.rerun()


# =====================================================================
# 主畫面路由
# =====================================================================
if page_mode == "分點籌碼看盤":
    if not stock_id:
        st.info("請在左側輸入台股代號（例如 2356、3056、2330）。")
        st.stop()

    selected_brokers = [
        (sel1, PRESET_BROKERS[sel1]),
        (sel2, PRESET_BROKERS[sel2]),
        (sel3, PRESET_BROKERS[sel3]),
    ]

    with st.spinner(f"正在抓取 {stock_id} 最新 K 線與三大分點籌碼..."):
        price_df, stock_name = fetch_price_data(stock_id, start_date, end_date)
        if price_df.empty:
            st.error(f"找不到股票代號 `{stock_id}` 的行情資料，請確認代號是否正確。")
            st.stop()

        brokers_payload = []
        aligned_tables = {}
        for label, code in selected_brokers:
            bdf, fallback_name = fetch_broker_daily(stock_id, code, start_date, end_date)
            if not stock_name and fallback_name:
                stock_name = fallback_name

            merged = price_df[["date_str"]].merge(bdf, on="date_str", how="left").fillna(0)
            merged["net"] = merged["net"].astype(int)
            merged["cum_net"] = merged["net"].cumsum()

            short_name = label.split("（")[0]
            brokers_payload.append(
                {
                    "name": label,
                    "shortName": short_name,
                    "code": code,
                    "net": merged["net"].tolist(),
                    "cum": merged["cum_net"].tolist(),
                }
            )
            aligned_tables[short_name] = merged
            time.sleep(0.25)

    render_xq_chart(stock_id, stock_name, price_df, brokers_payload)

    with st.expander("查看每日行情與分點籌碼明細表（由新到舊）"):
        table = price_df[["date_str", "Open", "High", "Low", "Close", "VolLots"]].rename(
            columns={
                "date_str": "日期",
                "Open": "開",
                "High": "高",
                "Low": "低",
                "Close": "收",
                "VolLots": "量(張)",
            }
        )
        for col in ("開", "高", "低", "收"):
            table[col] = table[col].round(2)
        for short_name, mdf in aligned_tables.items():
            table[f"{short_name}買賣超"] = mdf["net"].values
            table[f"{short_name}累計"] = mdf["cum_net"].values
        st.dataframe(table.iloc[::-1], width="stretch", hide_index=True)

else:
    # ================= 連買連賣選股頁面 =================
    source_type, metric_key = SCAN_SOURCES[scan_source_label]
    fetch_days = 12 if min_days >= 8 else 10

    with st.spinner(f"正在抓取【{scan_source_label}】近 {fetch_days} 個交易日籌碼資料（首次約需 3～6 秒，之後切換條件立即顯示）..."):
        directory = fetch_tw_stock_directory()
        if source_type == "insti":
            valid_dates, history = fetch_insti_history(target_days=fetch_days)
        else:
            valid_dates, history = fetch_broker_rank_history(broker_id=metric_key, target_days=fetch_days)

    if not valid_dates:
        st.error("暫時無法取得籌碼資料，請稍後按左側「清除快取並重新抓取」再試一次。")
        st.stop()

    res_df = compute_streak_results(
        valid_dates=valid_dates,
        history=history,
        source_type=source_type,
        metric_key=metric_key,
        direction=direction,
        min_days=min_days,
        market_filter=market_filter,
        exclude_etf=exclude_etf,
        min_lots=int(min_lots),
        directory=directory,
    )

    extra_note = (
        "（註：特定分點模式係針對該券商每日買賣超進榜前段個股計算連續進出）"
        if source_type == "broker"
        else ""
    )
    st.markdown(
        f"""
        <div class="scan-summary">
          <b>【{scan_source_label}】{direction} {min_days} 天以上</b>
          ｜資料基準日：<b>{valid_dates[0]}</b>
          ｜符合檔數：<b>{len(res_df)} 檔</b>
          ｜點擊股票名稱將自動開新分頁查看詳細 K 線與三大分點籌碼 {extra_note}
        </div>
        """,
        unsafe_allow_html=True,
    )

    if res_df.empty:
        st.warning("目前條件下沒有符合的股票，可試著調低「連續天數」或「最低累計張數」。")
        st.stop()

    # 搜尋列、排序方式與 CSV 匯出
    c1, c2, c3 = st.columns([2, 2, 1])
    with c1:
        kw = st.text_input("快速篩選（輸入代號或股名）", value="", placeholder="例如 2330 或 台積電").strip()
    with c2:
        sort_opt = st.selectbox(
            "排序方式",
            ["累計張數（由大到小）", "連續天數（由多到少）", "漲跌幅（由高到低）", "最新收盤價（由高到低）", "股票代號（由小到大）"],
            index=0,
        )

    filtered = res_df.copy()
    if kw:
        filtered = filtered[
            filtered["code"].str.contains(kw, case=False, na=False)
            | filtered["name"].str.contains(kw, case=False, na=False)
        ]

    if sort_opt == "累計張數（由大到小）":
        filtered = filtered.sort_values(["abs_sum", "streak"], ascending=[False, False])
    elif sort_opt == "連續天數（由多到少）":
        filtered = filtered.sort_values(["streak", "abs_sum"], ascending=[False, False])
    elif sort_opt == "漲跌幅（由高到低）":
        filtered = filtered.sort_values("change_pct", ascending=False, na_position="last")
    elif sort_opt == "最新收盤價（由高到低）":
        filtered = filtered.sort_values("close", ascending=False, na_position="last")
    else:
        filtered = filtered.sort_values("code", ascending=True)

    with c3:
        st.markdown("<div style='height:28px;'></div>", unsafe_allow_html=True)
        export_cols = ["code", "name", "market", "close", "change_pct", "streak", "streak_sum"] + valid_dates
        csv_bytes = filtered[export_cols].to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig")
        st.download_button(
            label="匯出 CSV",
            data=csv_bytes,
            file_name=f"{scan_source_label}_{direction}{min_days}天_{valid_dates[0].replace('/', '')}.csv",
            mime="text/csv",
            width="stretch",
        )

    render_scanner_html_table(filtered, valid_dates, direction)
