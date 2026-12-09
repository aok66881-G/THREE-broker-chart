import json
import re
import time
from datetime import date, timedelta

import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components
import yfinance as yf
from bs4 import BeautifulSoup

st.set_page_config(page_title="台股外資分點籌碼看盤", layout="wide", initial_sidebar_state="expanded")

# 全站強制深色看盤風格，並保留上方工具列高度避免遮住開高低收列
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
        [data-testid="stSidebar"] input, [data-testid="stSidebar"] [data-baseweb="select"] > div {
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
            padding-bottom: 0.5rem !important;
            padding-left: 0.8rem !important;
            padding-right: 0.8rem !important;
            max-width: 100% !important;
        }
        #MainMenu, footer { visibility: hidden; }
    </style>
    """,
    unsafe_allow_html=True,
)

# 內建常用追蹤券商清單（可於側邊欄自由切換）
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


def parse_tw_date(date_str: str) -> str | None:
    """相容西元年 (2026/12/09)、民國年 (115/12/09) 與 7 碼民國年 (1151209)。"""
    s = str(date_str).strip()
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
        s = str(val).replace(",", "").strip()
        if not s or s in ("--", "-", "X0.00", "N/A"):
            return None
        return float(s)
    except ValueError:
        return None


@st.cache_data(ttl=43200, show_spinner=False)
def fetch_tw_stock_directory() -> dict[str, dict]:
    """一次取得全上市、上櫃股票中文名稱與官方最新交易日收盤資料。"""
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
                directory[code] = {
                    "name": str(item.get("Name", "")).strip(),
                    "market": "TW",
                    "date_str": parse_tw_date(item.get("Date", "")),
                    "open": safe_float(item.get("OpeningPrice")),
                    "high": safe_float(item.get("HighestPrice")),
                    "low": safe_float(item.get("LowestPrice")),
                    "close": safe_float(item.get("ClosingPrice")),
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
                directory[code] = {
                    "name": str(item.get("CompanyName", "")).strip(),
                    "market": "TWO",
                    "date_str": parse_tw_date(item.get("Date", "")),
                    "open": safe_float(item.get("Open")),
                    "high": safe_float(item.get("High")),
                    "low": safe_float(item.get("Low")),
                    "close": safe_float(item.get("Close")),
                    "volume": safe_float(item.get("TradingShares")),
                }
    except Exception:
        pass

    return directory


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_twse_month_rows(stock_id: str, target_date: date) -> tuple[list[dict], str]:
    """向證交所抓取指定月份的每日成交資訊，確保最新交易日完整不缺漏。"""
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

        # 從標題「115年12月 2356 英業達 各日成交資訊」擷取中文名稱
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
    """抓取還原日線並以 TWSE/TPEx 官方資料補齊最新交易日，同時計算均線與漲跌。"""
    directory = fetch_tw_stock_directory()
    info = directory.get(stock_id, {})
    stock_name = info.get("name", "")

    # 預先多抓 420 天以確保 SMA240 年線完整
    fetch_start = start_date - timedelta(days=420)
    fetch_end = end_date + timedelta(days=5)

    # 依市場別優先嘗試上市或上櫃代碼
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

    # 補齊可能尚未被 Yahoo Finance 更新的最近交易日（上市補當月、上櫃補最新收盤日）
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

    # 計算前日收盤、漲跌、漲跌幅、成交量（張）與各期均線
    df["PrevClose"] = df["Close"].shift(1)
    df["Change"] = df["Close"] - df["PrevClose"]
    df["ChangePct"] = (df["Change"] / df["PrevClose"]) * 100
    df["VolLots"] = (df["Volume"] / 1000.0).round().astype(int)

    for period, _ in SMA_CONFIG:
        df[f"SMA{period}"] = df["Close"].rolling(period).mean()
        df[f"SMA{period}_dir"] = (df[f"SMA{period}"] >= df[f"SMA{period}"].shift(1)).astype(int)

    # 切回使用者指定的統計區間
    mask = (df["Date"] >= pd.Timestamp(start_date)) & (df["Date"] <= pd.Timestamp(end_date))
    df = df.loc[mask].copy().reset_index(drop=True)
    df["date_str"] = df["Date"].dt.strftime("%Y/%m/%d")
    weekdays = ["一", "二", "三", "四", "五", "六", "日"]
    df["weekday"] = df["Date"].dt.day_of_week.map(lambda i: weekdays[i])

    return df, stock_name


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_broker_daily(stock_id: str, broker_id: str, start_date: date, end_date: date) -> tuple[pd.DataFrame, str]:
    """向富邦個股分點明細頁抓取每日買賣超張數，同時備援擷取中文股票名稱。"""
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
    """使用 Apache ECharts 渲染高度還原 XQ 風格的深色看盤介面與可拖曳「查價視窗」。"""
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
  .top-left {{
    display: flex;
    align-items: center;
    gap: 10px;
  }}
  .stock-title {{
    color: #FFD54F;
    font-weight: 700;
    font-size: 15px;
  }}
  .tag-mode {{
    color: #B0BEC5;
    font-size: 13px;
  }}
  .date-txt {{
    color: #FFFFFF;
    font-weight: 700;
  }}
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
  .chart-area {{
    position: relative;
    width: 100%;
    height: 850px;
    background: #000000;
  }}
  #main-chart {{
    width: 100%;
    height: 100%;
  }}
  /* 各分點副圖頂部 XQ 狀態條 */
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

  /* XQ 風格可拖曳「查價」浮動視窗 */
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
  .inq-body {{
    padding: 4px 8px 6px 8px;
  }}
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
  .inq-sep {{
    height: 1px;
    background: #454A54;
    margin: 4px 0;
  }}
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
  <!-- 頂部主資訊列 -->
  <div class="top-header">
    <div class="top-left" id="top-info"></div>
    <button class="btn-toggle" id="toggle-inq-btn">隱藏 查價視窗</button>
  </div>
  <!-- 均線資訊列 -->
  <div class="sma-bar" id="sma-bar"></div>

  <!-- 主圖表與三個分點條 -->
  <div class="chart-area">
    <div id="main-chart"></div>
    <div class="broker-strip" id="strip-0" style="top: 326px;"></div>
    <div class="broker-strip" id="strip-1" style="top: 492px;"></div>
    <div class="broker-strip" id="strip-2" style="top: 658px;"></div>

    <!-- XQ 查價浮動視窗 -->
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

  // 1. 頂部資訊列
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

  // 2. 均線列
  document.getElementById("sma-bar").innerHTML = smas.map(s => {{
    const val = r.smas[s.period];
    const dir = r.smaDirs[s.period];
    return `<span style="color:${{s.color}}">SMA${{s.period}} ${{fmtNum(val)}}${{val !== null ? arrowHtml(dir === 1) : ""}}</span>`;
  }}).join("");

  // 3. 三個分點副圖標題條
  brokers.forEach((b, i) => {{
    const net = b.net[idx];
    const cum = b.cum[idx];
    const netCls = net > 0 ? "val-up" : (net < 0 ? "val-dn" : "val-eq");
    const cumArrow = net !== 0 ? arrowHtml(net > 0) : "";
    const netArrow = net !== 0 ? arrowHtml(net > 0) : "";
    document.getElementById(`strip-${{i}}`).innerHTML = `
      <span class="b-tag">分點進出</span>
      <span class="b-tag">追蹤券商</span>
      <span class="b-name">${{b.name}}</span>
      <span class="b-stat">買賣超 <span class="${{netCls}}">${{fmtInt(net)}}</span>${{netArrow}} 張</span>
      <span class="b-stat">累計買賣超 <span class="${{cum >= 0 ? 'val-up' : 'val-dn'}}">${{fmtInt(cum)}}</span>${{cumArrow}} 張</span>
    `;
  }});

  // 4. 查價浮動視窗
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

// 初始化 ECharts（4 區同步子圖）
const chart = echarts.init(document.getElementById("main-chart"), null, {{ renderer: "canvas" }});

const series = [
  {{
    name: "K線",
    type: "candlestick",
    xAxisIndex: 0,
    yAxisIndex: 0,
    data: ohlc,
    itemStyle: {{
      color: "#FF3B30",
      color0: "#00E676",
      borderColor: "#FF3B30",
      borderColor0: "#00E676",
    }},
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
    smooth: false,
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
    data: b.net.map(v => ({{
      value: v,
      itemStyle: {{ color: v >= 0 ? "#FF3B30" : "#00E676" }},
    }})),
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

const option = {{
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
    axisLabel: {{
      show: idx === 3,
      color: "#CFD8DC",
      fontSize: 11,
    }},
    splitLine: {{ show: true, lineStyle: {{ color: "#1C1E24", width: 1 }} }},
    axisPointer: {{
      label: {{
        show: idx === 3,
        backgroundColor: "#2962FF",
        color: "#FFFFFF",
      }},
    }},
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
    // Broker 1 (Bar + Cum)
    {{
      gridIndex: 1,
      position: "right",
      scale: true,
      splitNumber: 3,
      axisLabel: {{ color: "#CFD8DC", fontSize: 11, formatter: axisKFormat }},
      splitLine: {{ lineStyle: {{ color: "#1B1D24" }} }},
      axisLine: {{ show: true, lineStyle: {{ color: "#444854" }} }},
    }},
    {{ gridIndex: 1, position: "left", scale: true, show: false }},
    // Broker 2 (Bar + Cum)
    {{
      gridIndex: 2,
      position: "right",
      scale: true,
      splitNumber: 3,
      axisLabel: {{ color: "#CFD8DC", fontSize: 11, formatter: axisKFormat }},
      splitLine: {{ lineStyle: {{ color: "#1B1D24" }} }},
      axisLine: {{ show: true, lineStyle: {{ color: "#444854" }} }},
    }},
    {{ gridIndex: 2, position: "left", scale: true, show: false }},
    // Broker 3 (Bar + Cum)
    {{
      gridIndex: 3,
      position: "right",
      scale: true,
      splitNumber: 3,
      axisLabel: {{ color: "#CFD8DC", fontSize: 11, formatter: axisKFormat }},
      splitLine: {{ lineStyle: {{ color: "#1B1D24" }} }},
      axisLine: {{ show: true, lineStyle: {{ color: "#444854" }} }},
    }},
    {{ gridIndex: 3, position: "left", scale: true, show: false }},
  ],
  dataZoom: [
    {{
      type: "inside",
      xAxisIndex: [0, 1, 2, 3],
      start: 0,
      end: 100,
    }},
    {{
      type: "slider",
      xAxisIndex: [0, 1, 2, 3],
      bottom: 4,
      height: 18,
      borderColor: "#333844",
      backgroundColor: "#0D0F14",
      fillerColor: "rgba(64, 196, 255, 0.2)",
      textStyle: {{ color: "#CFD8DC", fontSize: 10 }},
      start: 0,
      end: 100,
    }},
  ],
  series,
}};

chart.setOption(option);

// 預設顯示最新一個交易日（最右側）
if (records.length > 0) {{
  updatePanels(records.length - 1);
}}

// 滑鼠移動時同步更新頂部列、分點條與查價視窗
chart.on("updateAxisPointer", function (event) {{
  if (event.axesInfo && event.axesInfo.length > 0) {{
    const idx = event.axesInfo[0].value;
    if (typeof idx === "number") {{
      updatePanels(idx);
    }}
  }}
}});

window.addEventListener("resize", () => chart.resize());

// 查價視窗顯示 / 隱藏切換
const inqBox = document.getElementById("inquiry-box");
const toggleBtn = document.getElementById("toggle-inq-btn");
const closeBtn = document.getElementById("inq-close-btn");

function setInqVisible(visible) {{
  inqBox.style.display = visible ? "block" : "none";
  toggleBtn.textContent = visible ? "隱藏 查價視窗" : "開啟 查價視窗";
}}
toggleBtn.addEventListener("click", () => setInqVisible(inqBox.style.display === "none"));
closeBtn.addEventListener("click", () => setInqVisible(false));

// 查價視窗自由拖曳功能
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
  let nextLeft = e.clientX - offsetX;
  let nextTop = e.clientY - offsetY;
  nextLeft = Math.max(0, Math.min(nextLeft, parent.clientWidth - inqBox.offsetWidth));
  nextTop = Math.max(0, Math.min(nextTop, parent.clientHeight - inqBox.offsetHeight));
  inqBox.style.left = nextLeft + "px";
  inqBox.style.top = nextTop + "px";
}});
document.addEventListener("mouseup", () => {{ isDragging = false; }});
</script>
</body>
</html>
"""
    components.html(html_code, height=920, scrolling=False)


# ================= 側邊欄控制區 =================
with st.sidebar:
    st.markdown("### 籌碼看盤設定")
    stock_id = st.text_input("股票代號", value="2356", max_chars=6).strip()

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

# ================= 主畫面 =================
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

# 底部折疊明細表（方便核對每日開高低收與各分點進出）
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