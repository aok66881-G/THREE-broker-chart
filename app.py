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

        .resolved-chip {
            background: #141B29;
            border: 1px solid #2F4468;
            color: #FFD54F !important;
            padding: 4px 8px;
            border-radius: 4px;
            font-size: 12.5px;
            margin-top: -6px;
            margin-bottom: 10px;
            font-weight: 700;
        }
        .subplot-label {
            color: #90CAF9 !important;
            font-size: 13px;
            font-weight: 700;
            margin-top: 8px;
            margin-bottom: 2px;
        }
        .sum-hint {
            background: rgba(255, 213, 79, 0.1);
            border: 1px solid rgba(255, 213, 79, 0.45);
            color: #FFD54F !important;
            padding: 6px 9px;
            border-radius: 4px;
            font-size: 12px;
            margin-top: 8px;
            margin-bottom: 10px;
        }

        /* 選股結果深色表格樣式 */
        .scan-summary {
            background: #0D1016;
            border: 1px solid #2A2F3A;
            border-left: 4px solid #FFD54F;
            padding: 10px 14px;
            border-radius: 4px;
            margin-bottom: 12px;
            font-size: 14px;
            line-height: 1.6;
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
        .sub-days {
            color: #9AA0A6;
            font-size: 11.5px;
            font-weight: 400;
            margin-left: 3px;
        }
        .num-up { color: #FF5252; font-weight: 700; }
        .num-dn { color: #00E676; font-weight: 700; }
        .num-eq { color: #CFD8DC; }
        .amt-up { color: #FF8A80; font-weight: 700; }
        .amt-dn { color: #69F0AE; font-weight: 700; }
    </style>
    """,
    unsafe_allow_html=True,
)

# 常用總公司保底清單（當外部券商清單暫時無回應時備援）
FALLBACK_FIRMS = [
    ("1470", "台灣摩根士丹利"),
    ("1480", "美商高盛"),
    ("1650", "新加坡商瑞銀"),
    ("8440", "摩根大通"),
    ("1440", "美林"),
    ("1590", "花旗環球"),
    ("8960", "香港上海匯豐"),
    ("9800", "元大"),
    ("9600", "富邦"),
    ("9200", "凱基"),
    ("9A00", "永豐金"),
    ("9100", "群益金鼎"),
    ("6160", "中國信託"),
    ("8880", "國泰"),
    ("5850", "統一"),
    ("7000", "兆豐"),
    ("9300", "華南永昌"),
    ("5920", "元富"),
    ("8150", "台新"),
    ("5380", "第一金"),
    ("7790", "國票"),
    ("8840", "玉山"),
    ("1020", "合庫"),
]

# 分頁 B【連買連賣選股】追蹤對象
SCAN_SOURCES = {
    "全市場整體外資（三大法人）": ("insti", "foreign"),
    "全市場投信（三大法人，不為0）": ("insti", "trust"),
    "特定分點：台灣摩根士丹利（大摩）": ("broker", "1470"),
    "特定分點：美商高盛（高盛）": ("broker", "1480"),
    "特定分點：新加坡商瑞銀": ("broker", "1650"),
    "特定分點：摩根大通（小摩）": ("broker", "8440"),
}

# 分頁 C【依照日期籌碼】追蹤對象
DATE_CHIP_BUY_SOURCES = {
    "外資＋投信買超（近N日都有佈局，投信必>0）": ("insti", "both"),
    "全市場整體外資（三大法人）": ("insti", "foreign"),
    "全市場投信（三大法人，投信必>0）": ("insti", "trust"),
    "特定分點：台灣摩根士丹利（大摩）": ("broker", "1470"),
    "特定分點：美商高盛（高盛）": ("broker", "1480"),
    "特定分點：新加坡商瑞銀": ("broker", "1650"),
    "特定分點：摩根大通（小摩）": ("broker", "8440"),
}

DATE_CHIP_SELL_SOURCES = {
    "外資＋投信賣超（近N日都有賣出，投信必<0）": ("insti", "both"),
    "全市場整體外資（三大法人）": ("insti", "foreign"),
    "全市場投信（三大法人，投信必<0）": ("insti", "trust"),
    "特定分點：台灣摩根士丹利（大摩）": ("broker", "1470"),
    "特定分點：美商高盛（高盛）": ("broker", "1480"),
    "特定分點：新加坡商瑞銀": ("broker", "1650"),
    "特定分點：摩根大通（小摩）": ("broker", "8440"),
}

FREQ_OPTIONS = {
    "還原日線": ("D", "還原日線圖"),
    "還原週線": ("W", "還原週線圖"),
    "還原月線": ("M", "還原月線圖"),
}

RANGE_PRESETS = ["近 3 個月", "近 6 個月", "近 1 年", "近 2 年", "近 3 年", "近 5 年", "自訂日期"]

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


def format_twd_amount(amount_twd: float | None) -> str:
    """將新台幣金額轉為易讀格式（億 / 萬）。"""
    if amount_twd is None or pd.isna(amount_twd):
        return "--"
    if abs(amount_twd) >= 1e8:
        return f"{amount_twd / 1e8:+,.2f} 億"
    return f"{amount_twd / 1e4:+,.0f} 萬"


def decode_fubon_code(raw_code: str) -> str:
    """將富邦 16 碼十六進位編碼（如 0036003100360041）還原為可讀代碼（如 616A）。"""
    s = str(raw_code).strip()
    if len(s) == 16 and re.fullmatch(r"(?:00[0-9A-Fa-f]{2}){4}", s):
        try:
            return "".join(chr(int(s[i : i + 4], 16)) for i in range(0, 16, 4))
        except ValueError:
            return s
    return s


def encode_fubon_code(code: str) -> str:
    """將含英文字母的分點代碼（如 616A、9A9P）轉為富邦 DJ 查詢參數格式。"""
    s = str(code).strip()
    if re.fullmatch(r"\d{4}", s):
        return s
    if len(s) == 16 and re.fullmatch(r"(?:00[0-9A-Fa-f]{2}){4}", s):
        return s
    if re.fullmatch(r"[0-9A-Za-z]{4}", s):
        return "".join(f"{ord(ch):04X}" for ch in s.upper())
    return s


@st.cache_data(ttl=14400, show_spinner=False)
def fetch_tw_stock_directory() -> dict[str, dict]:
    """一次取得全上市、上櫃股票中文名稱、市場別、最新收盤價、漲跌幅與日成交量（張）。"""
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
                vol_shares = safe_float(item.get("TradeVolume"))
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
                    "volume": vol_shares,
                    "vol_lots": int(round(vol_shares / 1000.0)) if vol_shares is not None else None,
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
                vol_shares = safe_float(item.get("TradingShares"))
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
                    "volume": vol_shares,
                    "vol_lots": int(round(vol_shares / 1000.0)) if vol_shares is not None else None,
                }
    except Exception:
        pass

    return directory


def resolve_stock_input(query: str, directory: dict[str, dict]) -> tuple[str, str, list[tuple[str, str]]]:
    """支援輸入股票代號、完整股名或關鍵字，自動解析對應股票（回傳 code, name, 候選清單）。"""
    q = query.strip()
    if not q:
        return "", "", []

    # 若輸入格式為「3090 日電貿」則取出代號
    m_lead = re.match(r"^(\d{4,6}[A-Za-z]?)\s+(.+)$", q)
    if m_lead:
        code = m_lead.group(1).upper()
        name = directory.get(code, {}).get("name") or m_lead.group(2).strip()
        return code, name, [(code, name)]

    q_up = q.upper()

    # 1. 代號完全符合
    if q_up in directory:
        return q_up, directory[q_up].get("name", ""), [(q_up, directory[q_up].get("name", ""))]

    # 2. 若為純代號格式但不在清單（例如新掛牌或興櫃），直接放行查詢
    if re.fullmatch(r"\d{4,6}[A-Za-z]?", q_up):
        return q_up, "", [(q_up, "")]

    # 3. 股名完全符合
    for code, info in directory.items():
        if info.get("name", "").strip().upper() == q_up:
            return code, info["name"], [(code, info["name"])]

    # 4. 股名或代號模糊比對（開頭符合者排前面）
    matches: list[tuple[int, str, str]] = []
    for code, info in directory.items():
        name = info.get("name", "").strip()
        if not name:
            continue
        if q_up in name.upper() or q_up in code.upper():
            priority = 0 if (name.upper().startswith(q_up) or code.upper().startswith(q_up)) else 1
            matches.append((priority, code, name))

    matches.sort(key=lambda x: (x[0], len(x[2]), x[1]))
    candidates = [(c, n) for _, c, n in matches[:30]]
    if candidates:
        return candidates[0][0], candidates[0][1], candidates

    return "", "", []


# =====================================================================
# 全台券商與詳細分點清單（結合富邦原生表單 ＋ 證交所官方全據點目錄）
# =====================================================================
@st.cache_data(ttl=86400, show_spinner=False)
def fetch_twse_all_branches() -> dict[str, list[dict]]:
    """向證交所取得全台所有證券商總公司與各分點官方名單，依總公司名稱分組。"""
    grouped: dict[str, list[dict]] = {}
    urls = [
        "https://www.twse.com.tw/rwd/zh/brokerService/brokerList?response=json",
        "https://www.twse.com.tw/brokerService/brokerList?response=json",
    ]
    rows = []
    for url in urls:
        try:
            r = requests.get(url, headers=HEADERS, timeout=10)
            if r.ok:
                data = r.json()
                rows = data.get("data", [])
                if rows:
                    break
        except Exception:
            continue

    for row in rows:
        if len(row) < 2:
            continue
        code = str(row[0]).strip().upper()
        name = str(row[1]).strip()
        if not code or not name or len(code) != 4:
            continue
        firm_base = name.split("-")[0].strip()
        grouped.setdefault(firm_base, []).append(
            {
                "display_code": code,
                "param_code": encode_fubon_code(code),
                "name": name,
            }
        )

    return grouped


def _extract_selects_from_fubon_html(html_text: str) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """從富邦 zgb0.djhtm 擷取「券商總公司」與「該券商旗下詳細分點」下拉選項。"""
    soup = BeautifulSoup(html_text, "html.parser")
    selects = soup.find_all("select")
    firm_opts: list[tuple[str, str]] = []
    branch_opts: list[tuple[str, str]] = []

    firm_idx = -1
    for i, sel in enumerate(selects):
        sel_name = str(sel.get("name", "")).lower()
        opts = [
            (str(o.get("value", "")).strip(), o.get_text(strip=True))
            for o in sel.find_all("option")
            if str(o.get("value", "")).strip() and o.get_text(strip=True) not in ("請選擇", "")
        ]
        # 判斷是否為主券商總公司選單
        if "broker" in sel_name and "branch" not in sel_name and len(opts) >= 15:
            firm_opts = opts
            firm_idx = i
            break
        if len(opts) >= 30 and any(k in "".join(t for _, t in opts) for k in ("元大", "富邦", "高盛", "摩根")):
            firm_opts = opts
            firm_idx = i
            break

    # 尋找對應的分點下拉選單
    for i, sel in enumerate(selects):
        sel_name = str(sel.get("name", "")).lower()
        if "branch" in sel_name or (firm_idx >= 0 and i == firm_idx + 1):
            opts = [
                (str(o.get("value", "")).strip(), o.get_text(strip=True))
                for o in sel.find_all("option")
                if str(o.get("value", "")).strip() and o.get_text(strip=True) not in ("請選擇", "")
            ]
            # 排除誤抓到年份／月份選單
            if opts and not all(re.fullmatch(r"\d{1,3}", t) for _, t in opts):
                branch_opts = opts
                break

    return firm_opts, branch_opts


@st.cache_data(ttl=86400, show_spinner=False)
def fetch_all_broker_firms() -> list[dict]:
    """取得全台券商總公司清單（優先富邦原生代碼，補齊證交所清單與常用外資順序）。"""
    firms_by_code: dict[str, dict] = {}
    twse_grouped = fetch_twse_all_branches()

    # 1. 優先抓富邦原生券商總表（確保 BHID 參數 100% 吻合富邦接口）
    try:
        resp = requests.get(
            "https://fubon-ebrokerdj.fbs.com.tw/z/zg/zgb/zgb0.djhtm",
            headers=HEADERS,
            timeout=10,
        )
        resp.encoding = "cp950"
        if resp.ok:
            firm_opts, _ = _extract_selects_from_fubon_html(resp.text)
            for param_val, fname in firm_opts:
                disp_code = decode_fubon_code(param_val)
                firms_by_code[disp_code] = {
                    "display_code": disp_code,
                    "bhid": param_val,
                    "name": fname,
                }
    except Exception:
        pass

    # 2. 若富邦未回傳完整清單，補入證交所總公司名單
    for firm_base, branches in twse_grouped.items():
        # 找出總公司代表代碼（名稱完全等於 firm_base 或結尾為 0）
        head = next((b for b in branches if b["name"] == firm_base), branches[0])
        disp_code = head["display_code"]
        if disp_code not in firms_by_code:
            firms_by_code[disp_code] = {
                "display_code": disp_code,
                "bhid": disp_code,
                "name": firm_base,
            }

    # 3. 補入常用保底清單
    for code, fname in FALLBACK_FIRMS:
        if code not in firms_by_code:
            firms_by_code[code] = {
                "display_code": code,
                "bhid": code,
                "name": fname,
            }

    # 排序：先放最常用幾家外資與大券商方便點選，其餘依代碼排序
    priority_order = ["1470", "1480", "1650", "8440", "1440", "1590", "8960", "9800", "9600", "9200", "6160", "9A00"]
    priority_map = {c: idx for idx, c in enumerate(priority_order)}

    firm_list = list(firms_by_code.values())
    firm_list.sort(key=lambda x: (priority_map.get(x["display_code"], 999), x["display_code"]))
    return firm_list


@st.cache_data(ttl=86400, show_spinner=False)
def fetch_branches_for_firm(bhid: str, firm_display_code: str, firm_name: str) -> list[dict]:
    """取得指定券商旗下的所有詳細分點列表（先抓富邦原生分點，再合併證交所完整據點）。"""
    branches_map: dict[str, dict] = {}

    # 1. 優先向富邦查詢該總公司的原生分點下拉選單（可直接拿到富邦精確參數值）
    try:
        url = f"https://fubon-ebrokerdj.fbs.com.tw/z/zg/zgb/zgb0.djhtm?a={bhid}&b={bhid}"
        resp = requests.get(url, headers=HEADERS, timeout=10)
        resp.encoding = "cp950"
        if resp.ok:
            _, branch_opts = _extract_selects_from_fubon_html(resp.text)
            for param_val, bname in branch_opts:
                disp_code = decode_fubon_code(param_val)
                branches_map[disp_code] = {
                    "display_code": disp_code,
                    "param_code": param_val,
                    "name": bname,
                }
    except Exception:
        pass

    # 2. 合併證交所官方分點清單（確保像 中國信託-三重、中國信託-中壢 等所有據點都齊全）
    twse_grouped = fetch_twse_all_branches()
    clean_firm = firm_name.split("（")[0].split("-")[0].strip()

    matched_twse: list[dict] = []
    if clean_firm in twse_grouped:
        matched_twse = twse_grouped[clean_firm]
    else:
        # 嘗試用前 3 碼或相近名稱對應（如「群益」對應「群益金鼎」）
        prefix3 = firm_display_code[:3]
        for g_name, g_list in twse_grouped.items():
            if any(b["display_code"] == firm_display_code for b in g_list) or (
                len(clean_firm) >= 2 and (clean_firm in g_name or g_name in clean_firm)
            ):
                matched_twse = g_list
                break
        if not matched_twse and len(prefix3) == 3:
            for g_list in twse_grouped.values():
                for b in g_list:
                    if b["display_code"].startswith(prefix3):
                        matched_twse.append(b)

    for b in matched_twse:
        dc = b["display_code"]
        if dc not in branches_map:
            branches_map[dc] = b

    # 3. 至少保證總公司本身在清單最前面
    if firm_display_code not in branches_map:
        branches_map[firm_display_code] = {
            "display_code": firm_display_code,
            "param_code": bhid,
            "name": firm_name,
        }

    branch_list = list(branches_map.values())
    branch_list.sort(key=lambda x: (0 if x["display_code"] == firm_display_code else 1, x["display_code"]))
    return branch_list


@st.cache_data(ttl=7200, show_spinner=False)
def get_recent_trading_dates(max_days: int = 55) -> list[date]:
    """取得最近台股實際交易日清單（由新到舊），自動避開假日並補齊最新收盤日。"""
    trading_dates: set[date] = set()
    today = date.today()
    fetch_start = today - timedelta(days=110)
    fetch_end = today + timedelta(days=2)

    for ticker in ("^TWII", "2330.TW"):
        try:
            hist = yf.Ticker(ticker).history(
                start=fetch_start.strftime("%Y-%m-%d"),
                end=fetch_end.strftime("%Y-%m-%d"),
            )
            if not hist.empty:
                for ts in hist.index:
                    trading_dates.add(pd.Timestamp(ts).tz_localize(None).date())
                break
        except Exception:
            continue

    directory = fetch_tw_stock_directory()
    sample_info = directory.get("2330") or (next(iter(directory.values())) if directory else None)
    if sample_info and sample_info.get("date_str"):
        try:
            latest_d = pd.Timestamp(sample_info["date_str"]).date()
            if latest_d <= today:
                trading_dates.add(latest_d)
        except Exception:
            pass

    if today.weekday() < 5:
        trading_dates.add(today)

    if len(trading_dates) < max_days:
        for offset in range(0, max_days * 2):
            d = today - timedelta(days=offset)
            if d.weekday() < 5:
                trading_dates.add(d)

    return sorted(trading_dates, reverse=True)[:max_days]


def pass_common_filters(
    code: str,
    mkt: str,
    dir_info: dict,
    market_filter: str,
    exclude_etf: bool,
    min_vol_lots: int,
    has_directory: bool,
) -> bool:
    """共用條件：排除權證、ETF、市場別與最低日成交量（張）。"""
    if len(code) >= 6 and not code.startswith("00"):
        return False
    if exclude_etf and code.startswith("00"):
        return False
    if market_filter == "僅上市" and mkt != "TW":
        return False
    if market_filter == "僅上櫃" and mkt != "TWO":
        return False
    if has_directory and min_vol_lots > 0:
        vol_lots = dir_info.get("vol_lots")
        if vol_lots is None or vol_lots < min_vol_lots:
            return False
    return True


# =====================================================================
# 分頁 A：分點籌碼看盤（日／週／月 K 線、分點抓取、副圖四加總與 ECharts 繪圖）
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


def compute_period_key(dt_series: pd.Series, freq: str) -> pd.Series:
    """依週期（D / W / M）產生對齊鍵值，讓 K 線與分點進出完美同步。"""
    if freq == "W":
        return dt_series.dt.to_period("W-SUN").astype(str)
    if freq == "M":
        return dt_series.dt.to_period("M").astype(str)
    return dt_series.dt.strftime("%Y/%m/%d")


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_price_data(stock_id: str, start_date: date, end_date: date, freq: str = "D") -> tuple[pd.DataFrame, str]:
    """抓取還原日線並補齊官方最新交易日，依 freq（D/W/M）轉換週期後計算均線與漲跌。"""
    directory = fetch_tw_stock_directory()
    info = directory.get(stock_id, {})
    stock_name = info.get("name", "")

    # 依週期保留足夠前置天數，確保 SMA240 / SMA60 完整
    if freq == "M":
        fetch_start = date(2000, 1, 1)
    elif freq == "W":
        fetch_start = min(start_date - timedelta(days=2000), date(2010, 1, 1))
    else:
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

    # 先以官方日報補齊最新交易日，確保本週／本月 K 棒最新不漏日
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

    # 依週期轉換（還原日／還原週／還原月）
    df["period_key"] = compute_period_key(df["Date"], freq)
    if freq in ("W", "M"):
        df = (
            df.groupby("period_key", sort=False, as_index=False)
            .agg(
                Date=("Date", "last"),
                Open=("Open", "first"),
                High=("High", "max"),
                Low=("Low", "min"),
                Close=("Close", "last"),
                Volume=("Volume", "sum"),
            )
            .sort_values("Date")
            .reset_index(drop=True)
        )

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


def _fetch_broker_chunk(
    stock_id: str,
    bhid: str,
    branch_param: str,
    start_d: date,
    end_d: date,
) -> tuple[list[dict], str]:
    """向富邦 zco0.djhtm 抓取單一區段的分點每日進出。"""
    url = (
        "https://fubon-ebrokerdj.fbs.com.tw/z/zc/zco/zco0/zco0.djhtm"
        f"?A={stock_id}&BHID={bhid}&b={branch_param}"
        f"&C=1&D={start_d.strftime('%Y-%m-%d')}&E={end_d.strftime('%Y-%m-%d')}&ver=V3"
    )
    fallback_name = ""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=12)
        resp.encoding = "cp950"
        if not resp.ok:
            return [], fallback_name
    except requests.RequestException:
        return [], fallback_name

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
    return rows, fallback_name


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_broker_daily(
    stock_id: str,
    bhid: str,
    branch_param: str,
    branch_display_code: str,
    start_date: date,
    end_date: date,
) -> tuple[pd.DataFrame, str]:
    """抓取個股特定分點每日買賣超（自動處理長區間分段與英數分點代碼編碼重試）。"""
    # 若區間超過 1 年（如週線／月線），按年切段抓取確保歷史資料完整
    chunks: list[tuple[date, date]] = []
    cur_end = end_date
    while cur_end >= start_date and len(chunks) < 5:
        cur_start = max(start_date, cur_end - timedelta(days=364))
        chunks.append((cur_start, cur_end))
        cur_end = cur_start - timedelta(days=1)

    all_rows: list[dict] = []
    fallback_name = ""

    # 嘗試主要參數，若含英文字母且抓不到則自動切換另一種編碼重試
    bhid_candidates = [bhid]
    enc_bhid = encode_fubon_code(bhid)
    dec_bhid = decode_fubon_code(bhid)
    for c in (dec_bhid, enc_bhid):
        if c not in bhid_candidates:
            bhid_candidates.append(c)

    b_candidates = [branch_param]
    enc_b = encode_fubon_code(branch_display_code)
    dec_b = decode_fubon_code(branch_param)
    for c in (enc_b, dec_b):
        if c not in b_candidates:
            b_candidates.append(c)

    used_pair = (bhid_candidates[0], b_candidates[0])
    for idx_c, (cs, ce) in enumerate(chunks):
        rows, fname = _fetch_broker_chunk(stock_id, used_pair[0], used_pair[1], cs, ce)
        if fname and not fallback_name:
            fallback_name = fname

        # 第一段若無資料且為英數代碼分點，嘗試備用編碼組合
        if idx_c == 0 and not rows and (len(b_candidates) > 1 or len(bhid_candidates) > 1):
            found = False
            for bh_try in bhid_candidates:
                for b_try in b_candidates:
                    if (bh_try, b_try) == used_pair:
                        continue
                    rows_try, fname_try = _fetch_broker_chunk(stock_id, bh_try, b_try, cs, ce)
                    if fname_try and not fallback_name:
                        fallback_name = fname_try
                    if rows_try:
                        rows = rows_try
                        used_pair = (bh_try, b_try)
                        found = True
                        break
                    time.sleep(0.12)
                if found:
                    break

        all_rows.extend(rows)
        if len(chunks) > 1:
            time.sleep(0.15)

    if not all_rows:
        return pd.DataFrame(columns=["date_str", "buy", "sell", "net"]), fallback_name

    return pd.DataFrame(all_rows).drop_duplicates(subset=["date_str"]), fallback_name


def align_broker_to_price(price_df: pd.DataFrame, bdf: pd.DataFrame, freq: str) -> pd.DataFrame:
    """將分點每日明細依主圖週期（日／週／月）加總並對齊到 K 線交易區間。"""
    if bdf.empty:
        out = price_df[["period_key", "date_str"]].copy()
        out["buy"] = 0
        out["sell"] = 0
        out["net"] = 0
        out["cum_net"] = 0
        return out

    tmp = bdf.copy()
    tmp["Date"] = pd.to_datetime(tmp["date_str"])
    tmp["period_key"] = compute_period_key(tmp["Date"], freq)
    agg_bdf = tmp.groupby("period_key", as_index=False)[["buy", "sell", "net"]].sum()

    merged = price_df[["period_key", "date_str"]].merge(agg_bdf, on="period_key", how="left").fillna(0)
    for col in ("buy", "sell", "net"):
        merged[col] = merged[col].astype(int)
    merged["cum_net"] = merged["net"].cumsum()
    return merged


def render_xq_chart(
    stock_id: str,
    stock_name: str,
    freq_label: str,
    price_df: pd.DataFrame,
    brokers_payload: list[dict],
) -> None:
    """使用 Apache ECharts 渲染 XQ 風格看盤介面（主圖 K 線 ＋ 副圖 1~3 ＋ 副圖 4 加總 ＋ 可拖曳查價視窗）。"""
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
        "freqLabel": freq_label,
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
    height: 1042px;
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
  .tag-mode {{
    color: #82B1FF;
    background: #132036;
    border: 1px solid #2B4570;
    padding: 1px 6px;
    border-radius: 3px;
    font-size: 12px;
    font-weight: 700;
  }}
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
  .chart-area {{ position: relative; width: 100%; height: 980px; background: #000000; }}
  #main-chart {{ width: 100%; height: 100%; }}
  .broker-strip {{
    position: absolute;
    left: 0;
    right: 68px;
    height: 24px;
    background: rgba(12, 13, 18, 0.94);
    border-top: 1px solid #7A2929;
    border-bottom: 1px solid #2A2D35;
    padding: 0 10px;
    display: flex;
    align-items: center;
    gap: 12px;
    font-size: 12.5px;
    pointer-events: none;
    z-index: 5;
    white-space: nowrap;
    overflow: hidden;
  }}
  .broker-strip.sum-strip {{
    border-top: 1px solid #D4A017;
    background: rgba(24, 19, 8, 0.95);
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
  .b-name.sum-name {{
    background: #2C230B;
    border: 1px solid #D4A017;
    color: #FFD54F;
  }}
  .b-stat {{ color: #D0D4DC; }}
  #inquiry-box {{
    position: absolute;
    top: 22px;
    left: 56%;
    width: 240px;
    background: rgba(8, 9, 12, 0.95);
    border: 2px solid #9AA0A6;
    box-shadow: 0 6px 22px rgba(0,0,0,0.85);
    z-index: 20;
    font-size: 12px;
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
    padding: 1px 0;
    border-bottom: 1px solid #1C1F26;
  }}
  .inq-row:last-child {{ border-bottom: none; }}
  .inq-lbl {{ color: #CFD8DC; }}
  .inq-val {{ color: #FFFFFF; font-family: Consolas, monospace; font-weight: 700; }}
  .inq-sep {{ height: 1px; background: #454A54; margin: 3px 0; }}
  .inq-broker-grp {{
    border: 1px solid #7A2929;
    background: rgba(30, 12, 12, 0.35);
    padding: 2px 5px;
    margin-top: 3px;
  }}
  .inq-broker-grp.sum-grp {{
    border: 1px solid #D4A017;
    background: rgba(45, 34, 8, 0.45);
  }}
  .inq-broker-title {{
    color: #FFD54F;
    font-size: 11px;
    font-weight: 700;
    border-bottom: 1px solid #3A2222;
    padding-bottom: 1px;
    margin-bottom: 1px;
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
    <div class="broker-strip" id="strip-0" style="top: 304px;"></div>
    <div class="broker-strip" id="strip-1" style="top: 460px;"></div>
    <div class="broker-strip" id="strip-2" style="top: 616px;"></div>
    <div class="broker-strip sum-strip" id="strip-3" style="top: 772px;"></div>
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
    <span class="tag-mode">${{PAYLOAD.freqLabel}}</span>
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
    const tag1 = b.isSum ? "副圖四" : "分點進出";
    const tag2 = b.isSum ? "合計加總" : "追蹤券商";
    const nameCls = b.isSum ? "b-name sum-name" : "b-name";
    document.getElementById(`strip-${{i}}`).innerHTML = `
      <span class="b-tag">${{tag1}}</span>
      <span class="b-tag">${{tag2}}</span>
      <span class="${{nameCls}}">${{b.name}}</span>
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
    const grpCls = b.isSum ? "inq-broker-grp sum-grp" : "inq-broker-grp";
    const titleTxt = b.isSum ? b.shortName : `${{b.shortName}}（${{b.code}}）`;
    return `
      <div class="${{grpCls}}">
        <div class="inq-broker-title">${{titleTxt}}</div>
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
    barMaxWidth: 8,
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
    lineStyle: {{ color: b.isSum ? "#FFD54F" : "#E8EAED", width: b.isSum ? 1.65 : 1.35 }},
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
    {{ left: 8, right: 68, top: 14, height: 280 }},
    {{ left: 8, right: 68, top: 332, height: 118 }},
    {{ left: 8, right: 68, top: 488, height: 118 }},
    {{ left: 8, right: 68, top: 644, height: 118 }},
    {{ left: 8, right: 68, top: 800, height: 118 }},
  ],
  xAxis: [0, 1, 2, 3, 4].map(idx => ({{
    type: "category",
    gridIndex: idx,
    data: dates,
    boundaryGap: true,
    axisLine: {{ lineStyle: {{ color: "#444854" }} }},
    axisTick: {{ show: idx === 4 }},
    axisLabel: {{ show: idx === 4, color: "#CFD8DC", fontSize: 11 }},
    splitLine: {{ show: true, lineStyle: {{ color: "#1C1E24", width: 1 }} }},
    axisPointer: {{ label: {{ show: idx === 4, backgroundColor: "#2962FF", color: "#FFFFFF" }} }},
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
    {{ gridIndex: 4, position: "right", scale: true, splitNumber: 3, axisLabel: {{ color: "#FFD54F", fontSize: 11, formatter: axisKFormat }}, splitLine: {{ lineStyle: {{ color: "#262112" }} }}, axisLine: {{ show: true, lineStyle: {{ color: "#6E5A1E" }} }} }},
    {{ gridIndex: 4, position: "left", scale: true, show: false }},
  ],
  dataZoom: [
    {{ type: "inside", xAxisIndex: [0, 1, 2, 3, 4], start: 0, end: 100 }},
    {{ type: "slider", xAxisIndex: [0, 1, 2, 3, 4], bottom: 6, height: 18, borderColor: "#333844", backgroundColor: "#0D0F14", fillerColor: "rgba(64, 196, 255, 0.2)", textStyle: {{ color: "#CFD8DC", fontSize: 10 }}, start: 0, end: 100 }},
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
    components.html(html_code, height=1052, scrolling=False)


# =====================================================================
# 分頁 B & C 共用底層抓取：全市場三大法人（單日快取）＋ 富邦分點排行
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


@st.cache_data(ttl=14400, show_spinner=False)
def fetch_insti_day_cached(d_iso: str) -> dict[str, dict]:
    """單日上市＋上櫃三大法人快取（分頁 B 與 C 共用，切換區間不重複抓）。"""
    d = date.fromisoformat(d_iso)
    with ThreadPoolExecutor(max_workers=2) as ex:
        f_twse = ex.submit(fetch_twse_t86_single, d)
        f_tpex = ex.submit(fetch_tpex_insti_single, d)
        twse_map = f_twse.result()
        tpex_map = f_tpex.result()

    merged: dict[str, dict] = {}
    merged.update(twse_map)
    merged.update(tpex_map)
    time.sleep(0.20)
    return merged


def load_insti_history(target_days: int) -> tuple[list[str], dict[str, dict[str, dict]]]:
    """依目標交易日數載入三大法人資料並顯示進度條。"""
    candidate_dates = get_recent_trading_dates(max_days=target_days + 12)
    valid_dates: list[str] = []
    history: dict[str, dict[str, dict]] = {}

    progress_bar = st.progress(0.0, text=f"正在載入近 {target_days} 個交易日三大法人資料...")
    try:
        for d in candidate_dates:
            if len(valid_dates) >= target_days:
                break
            day_map = fetch_insti_day_cached(d.isoformat())
            if day_map:
                d_str = d.strftime("%Y/%m/%d")
                valid_dates.append(d_str)
                history[d_str] = day_map
                progress_bar.progress(
                    min(len(valid_dates) / target_days, 1.0),
                    text=f"正在載入全市場三大法人：{len(valid_dates)} / {target_days} 個交易日（最新至 {valid_dates[0]}）",
                )
    finally:
        progress_bar.empty()

    return valid_dates, history


def parse_stock_cell(td) -> tuple[str, str] | None:
    """從富邦 zgb0.djhtm 表格單元格解析股票代號與中文名稱。"""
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


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_fubon_broker_rank_range(
    broker_id: str,
    start_iso: str,
    end_iso: str,
    check_exact_date: bool = False,
) -> tuple[dict[str, dict], str]:
    """向富邦 zgb0.djhtm 抓取單日或指定區間（5/10/20/40日）的分點買賣超排行。"""
    sd = date.fromisoformat(start_iso)
    ed = date.fromisoformat(end_iso)
    e_param = f"{sd.year}-{sd.month}-{sd.day}"
    f_param = f"{ed.year}-{ed.month}-{ed.day}"
    url = (
        f"https://fubon-ebrokerdj.fbs.com.tw/z/zg/zgb/zgb0.djhtm"
        f"?a={broker_id}&b={broker_id}&c=E&e={e_param}&f={f_param}"
    )
    result: dict[str, dict] = {}
    page_date = ""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=12)
        resp.encoding = "cp950"
        if not resp.ok:
            return result, page_date
    except requests.RequestException:
        return result, page_date

    soup = BeautifulSoup(resp.text, "html.parser")
    text_all = soup.get_text(" ", strip=True)

    m_date = re.search(r"資料日期[：:]\s*(\d{4}[/-]?\d{1,2}[/-]?\d{1,2}|\d{3}[/-]\d{1,2}[/-]\d{1,2})", text_all)
    if m_date:
        page_date = parse_tw_date(m_date.group(1)) or ""
        if check_exact_date and page_date and page_date != ed.strftime("%Y/%m/%d"):
            return result, page_date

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
            buy_v = safe_float(grp[1].get_text(strip=True))
            sell_v = safe_float(grp[2].get_text(strip=True))
            net_v = safe_float(grp[3].get_text(strip=True))
            if net_v is None:
                continue
            result[code] = {
                "name": name,
                "buy": int(round(buy_v or 0)),
                "sell": int(round(sell_v or 0)),
                "net": int(round(net_v)),
            }

    time.sleep(0.18)
    return result, page_date


def load_broker_rank_history(broker_id: str, target_days: int = 10) -> tuple[list[str], dict[str, dict[str, dict]]]:
    """往回抓取特定外資分點最近 target_days 個有效交易日的逐日進出排行。"""
    candidate_dates = get_recent_trading_dates(max_days=target_days + 10)
    valid_dates: list[str] = []
    history: dict[str, dict[str, dict]] = {}
    last_sig = None

    progress_bar = st.progress(0.0, text=f"正在載入分點近 {target_days} 個交易日排行...")
    try:
        for d in candidate_dates:
            if len(valid_dates) >= target_days:
                break
            d_iso = d.isoformat()
            day_map, _ = fetch_fubon_broker_rank_range(broker_id, d_iso, d_iso, check_exact_date=True)
            if day_map:
                sig = tuple(sorted((k, v["net"]) for k, v in list(day_map.items())[:15]))
                if sig != last_sig:
                    d_str = d.strftime("%Y/%m/%d")
                    valid_dates.append(d_str)
                    history[d_str] = day_map
                    last_sig = sig
                    progress_bar.progress(
                        min(len(valid_dates) / target_days, 1.0),
                        text=f"正在載入分點排行：{len(valid_dates)} / {target_days} 個交易日",
                    )
    finally:
        progress_bar.empty()

    return valid_dates, history


# =====================================================================
# 分頁 B：連買連賣選股（計算與表格）
# =====================================================================
def compute_streak_results(
    valid_dates: list[str],
    history: dict[str, dict[str, dict]],
    source_type: str,
    metric_key: str,
    direction: str,
    min_days: int,
    market_filter: str,
    exclude_etf: bool,
    min_vol_lots: int,
    min_lots: int,
    directory: dict[str, dict],
) -> pd.DataFrame:
    """依據篩選條件計算連買或連賣天數、累計張數與累計金額（嚴格排除 0）。"""
    if not valid_dates:
        return pd.DataFrame()

    latest_map = history[valid_dates[0]]
    total_days = len(valid_dates)
    has_dir = len(directory) > 0
    results = []

    for code, item in latest_map.items():
        dir_info = directory.get(code, {})
        mkt = item.get("market") or dir_info.get("market") or ""
        if not pass_common_filters(code, mkt, dir_info, market_filter, exclude_etf, min_vol_lots, has_dir):
            continue

        daily_vals = []
        for d_str in valid_dates:
            rec = history[d_str].get(code)
            if rec is None:
                daily_vals.append(0)
            else:
                daily_vals.append(rec[metric_key] if source_type == "insti" else rec["net"])

        streak = 0
        for v in daily_vals:
            if v == 0:
                break
            if direction == "連買" and v > 0:
                streak += 1
            elif direction == "連賣" and v < 0:
                streak += 1
            else:
                break

        if streak < min_days:
            continue

        streak_sum = sum(daily_vals[:streak])
        if streak_sum == 0:
            continue
        if direction == "連買" and streak_sum < min_lots:
            continue
        if direction == "連賣" and abs(streak_sum) < min_lots:
            continue

        close_v = dir_info.get("close")
        cum_amount = (streak_sum * close_v * 1000.0) if close_v is not None else None
        name = dir_info.get("name") or item.get("name") or ""

        row = {
            "code": code,
            "name": name,
            "market": "上市" if mkt == "TW" else ("上櫃" if mkt == "TWO" else "-"),
            "close": close_v,
            "change_pct": dir_info.get("change_pct"),
            "vol_lots": dir_info.get("vol_lots"),
            "streak": streak,
            "is_max_streak": streak == total_days,
            "streak_sum": streak_sum,
            "abs_sum": abs(streak_sum),
            "cum_amount": cum_amount,
            "abs_amount": abs(cum_amount) if cum_amount is not None else -1.0,
        }
        for i, d_str in enumerate(valid_dates):
            row[d_str] = daily_vals[i]
        results.append(row)

    return pd.DataFrame(results)


def render_streak_html_table(df: pd.DataFrame, valid_dates: list[str], direction: str) -> None:
    """渲染分頁 B【連買連賣選股】深色結果表（含成交量、累計張數與累計金額）。"""
    display_dates = valid_dates[:5]
    short_headers = [d[5:] for d in display_dates]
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

        vol_str = f"{int(r['vol_lots']):,}" if pd.notna(r["vol_lots"]) else "--"

        plus_mark = "+" if r["is_max_streak"] else ""
        action_char = "買" if direction == "連買" else "賣"
        badge_cls = "badge-buy" if direction == "連買" else "badge-sell"
        badge_txt = f"連 {int(r['streak'])}{plus_mark} {action_char}"

        sum_val = int(r["streak_sum"])
        sum_cls = "num-up" if sum_val > 0 else ("num-dn" if sum_val < 0 else "num-eq")

        cum_amt = r["cum_amount"]
        amt_str = format_twd_amount(cum_amt)
        amt_cls = "amt-up" if (pd.notna(cum_amt) and cum_amt > 0) else ("amt-dn" if (pd.notna(cum_amt) and cum_amt < 0) else "num-eq")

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
            f"<td>{vol_str}</td>"
            f'<td class="center"><span class="{badge_cls}">{badge_txt}</span></td>'
            f'<td class="{sum_cls}">{sum_val:+,}</td>'
            f'<td class="{amt_cls}">{amt_str}</td>'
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
            <th>成交量(張)</th>
            <th class="center">連續狀態</th>
            <th>{sum_label}</th>
            <th>累計金額(估)</th>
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
# 分頁 C：依照日期籌碼（近 5/10/20/40 日買超／賣超，外資+投信與單分點）
# =====================================================================
def compute_date_chip_insti_results(
    valid_dates: list[str],
    history: dict[str, dict[str, dict]],
    metric_key: str,
    is_buy: bool,
    market_filter: str,
    exclude_etf: bool,
    min_vol_lots: int,
    min_lots: int,
    directory: dict[str, dict],
    require_latest_trust_nonzero: bool = False,
) -> pd.DataFrame:
    """計算【依照日期籌碼】三大法人結果（投信數值嚴格不可為 0，必須正或負才列入統計）。"""
    if not valid_dates:
        return pd.DataFrame()

    all_codes: dict[str, dict] = {}
    for d_str in valid_dates:
        for code, rec in history[d_str].items():
            if code not in all_codes:
                all_codes[code] = rec

    has_dir = len(directory) > 0
    n_days = len(valid_dates)
    results = []

    for code, sample in all_codes.items():
        dir_info = directory.get(code, {})
        mkt = sample.get("market") or dir_info.get("market") or ""
        if not pass_common_filters(code, mkt, dir_info, market_filter, exclude_etf, min_vol_lots, has_dir):
            continue

        f_vals = [history[d].get(code, {}).get("foreign", 0) for d in valid_dates]
        t_vals = [history[d].get(code, {}).get("trust", 0) for d in valid_dates]
        f_sum = sum(f_vals)
        t_sum = sum(t_vals)

        if metric_key in ("both", "trust"):
            if t_sum == 0:
                continue
            if is_buy and t_sum <= 0:
                continue
            if (not is_buy) and t_sum >= 0:
                continue
            if require_latest_trust_nonzero:
                latest_t = t_vals[0]
                if latest_t == 0:
                    continue
                if is_buy and latest_t <= 0:
                    continue
                if (not is_buy) and latest_t >= 0:
                    continue

        if metric_key == "both":
            if is_buy:
                if not (f_sum > 0 and t_sum > 0):
                    continue
                f_days = sum(1 for v in f_vals if v > 0)
                t_days = sum(1 for v in t_vals if v > 0)
            else:
                if not (f_sum < 0 and t_sum < 0):
                    continue
                f_days = sum(1 for v in f_vals if v < 0)
                t_days = sum(1 for v in t_vals if v < 0)

            if f_days <= 0 or t_days <= 0:
                continue

            cum_lots = f_sum + t_sum
            daily_vals = [f + t for f, t in zip(f_vals, t_vals)]
            active_days = sum(1 for v in daily_vals if (v > 0 if is_buy else v < 0))
        elif metric_key == "foreign":
            if f_sum == 0:
                continue
            if is_buy and f_sum <= 0:
                continue
            if (not is_buy) and f_sum >= 0:
                continue
            cum_lots = f_sum
            daily_vals = f_vals
            f_days = sum(1 for v in f_vals if (v > 0 if is_buy else v < 0))
            t_days = 0
            active_days = f_days
        else:
            if t_sum == 0:
                continue
            if is_buy and t_sum <= 0:
                continue
            if (not is_buy) and t_sum >= 0:
                continue
            t_days = sum(1 for v in t_vals if (v > 0 if is_buy else v < 0))
            if t_days <= 0:
                continue
            cum_lots = t_sum
            daily_vals = t_vals
            f_days = 0
            active_days = t_days

        if cum_lots == 0 or abs(cum_lots) < min_lots:
            continue

        close_v = dir_info.get("close")
        cum_amount = (cum_lots * close_v * 1000.0) if close_v is not None else None
        name = dir_info.get("name") or sample.get("name") or ""

        row = {
            "code": code,
            "name": name,
            "market": "上市" if mkt == "TW" else ("上櫃" if mkt == "TWO" else "-"),
            "close": close_v,
            "change_pct": dir_info.get("change_pct"),
            "vol_lots": dir_info.get("vol_lots"),
            "n_days": n_days,
            "days_metric": active_days,
            "foreign_sum": f_sum,
            "foreign_days": f_days,
            "trust_sum": t_sum,
            "trust_days": t_days,
            "cum_lots": cum_lots,
            "abs_lots": abs(cum_lots),
            "cum_amount": cum_amount,
            "abs_amount": abs(cum_amount) if cum_amount is not None else -1.0,
        }
        for i, d_str in enumerate(valid_dates[:5]):
            row[d_str] = daily_vals[i]
        results.append(row)

    return pd.DataFrame(results)


def compute_date_chip_broker_results(
    broker_map: dict[str, dict],
    is_buy: bool,
    market_filter: str,
    exclude_etf: bool,
    min_vol_lots: int,
    min_lots: int,
    directory: dict[str, dict],
) -> pd.DataFrame:
    """計算【依照日期籌碼】單一外資分點區間買賣超結果（含買進、賣出、累計張數與累計金額）。"""
    has_dir = len(directory) > 0
    results = []

    for code, item in broker_map.items():
        dir_info = directory.get(code, {})
        mkt = dir_info.get("market") or ""
        if not pass_common_filters(code, mkt, dir_info, market_filter, exclude_etf, min_vol_lots, has_dir):
            continue

        net_lots = item["net"]
        if net_lots == 0:
            continue
        if is_buy and net_lots <= 0:
            continue
        if (not is_buy) and net_lots >= 0:
            continue
        if abs(net_lots) < min_lots:
            continue

        close_v = dir_info.get("close")
        cum_amount = (net_lots * close_v * 1000.0) if close_v is not None else None
        name = dir_info.get("name") or item.get("name") or ""

        results.append(
            {
                "code": code,
                "name": name,
                "market": "上市" if mkt == "TW" else ("上櫃" if mkt == "TWO" else "-"),
                "close": close_v,
                "change_pct": dir_info.get("change_pct"),
                "vol_lots": dir_info.get("vol_lots"),
                "buy_lots": item["buy"],
                "sell_lots": item["sell"],
                "days_metric": 0,
                "cum_lots": net_lots,
                "abs_lots": abs(net_lots),
                "cum_amount": cum_amount,
                "abs_amount": abs(cum_amount) if cum_amount is not None else -1.0,
            }
        )

    return pd.DataFrame(results)


def render_date_chip_html_table(
    df: pd.DataFrame,
    source_type: str,
    metric_key: str,
    is_buy: bool,
    valid_dates: list[str],
    period_n: int,
) -> None:
    """渲染分頁 C【依照日期籌碼】深色結果表。"""
    display_dates = valid_dates[:5]
    short_headers = [d[5:] for d in display_dates]
    th_days = "".join(f"<th>{h}</th>" for h in short_headers)

    is_broker = source_type == "broker"
    is_both = (source_type == "insti") and (metric_key == "both")

    if is_both:
        extra_ths = f"<th>外資近{period_n}日</th><th>投信近{period_n}日</th>"
    elif is_broker:
        extra_ths = f"<th>近{period_n}日買進</th><th>近{period_n}日賣出</th>"
    else:
        act = "買超" if is_buy else "賣超"
        extra_ths = f'<th class="center">{act}天數</th>'

    lots_hdr = "合計張數(張)" if is_both else "累計張數(張)"
    tail_ths = "" if is_broker else th_days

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

        vol_str = f"{int(r['vol_lots']):,}" if pd.notna(r["vol_lots"]) else "--"

        if is_both:
            fv, tv = int(r["foreign_sum"]), int(r["trust_sum"])
            fd, td_cnt = int(r["foreign_days"]), int(r["trust_days"])
            f_cls = "num-up" if fv > 0 else "num-dn"
            t_cls = "num-up" if tv > 0 else "num-dn"
            act_w = "買" if is_buy else "賣"
            extra_tds = (
                f'<td class="{f_cls}">{fv:+,}<span class="sub-days">({act_w}{fd}日)</span></td>'
                f'<td class="{t_cls}">{tv:+,}<span class="sub-days">({act_w}{td_cnt}日)</span></td>'
            )
        elif is_broker:
            extra_tds = f'<td>{int(r["buy_lots"]):,}</td><td>{int(r["sell_lots"]):,}</td>'
        else:
            badge_cls = "badge-buy" if is_buy else "badge-sell"
            extra_tds = f'<td class="center"><span class="{badge_cls}">{int(r["days_metric"])} / {int(r["n_days"])} 日</span></td>'

        cum_lots = int(r["cum_lots"])
        lots_cls = "num-up" if cum_lots > 0 else ("num-dn" if cum_lots < 0 else "num-eq")

        cum_amt = r["cum_amount"]
        amt_str = format_twd_amount(cum_amt)
        amt_cls = "amt-up" if (pd.notna(cum_amt) and cum_amt > 0) else ("amt-dn" if (pd.notna(cum_amt) and cum_amt < 0) else "num-eq")

        tail_tds = ""
        if not is_broker:
            day_cells = []
            for d_str in display_dates:
                v = int(r[d_str])
                cls = "num-up" if v > 0 else ("num-dn" if v < 0 else "num-eq")
                day_cells.append(f'<td class="{cls}">{v:+,}</td>')
            tail_tds = "".join(day_cells)

        rows_html.append(
            f"<tr>"
            f'<td class="left"><a href="?stock={code}" target="_blank" class="stk-link">{code} {name}</a></td>'
            f'<td class="center"><span class="{mkt_cls}">{mkt}</span></td>'
            f"<td>{close_str}</td>"
            f'<td class="{pct_cls}">{pct_str}</td>'
            f"<td>{vol_str}</td>"
            f"{extra_tds}"
            f'<td class="{lots_cls}">{cum_lots:+,}</td>'
            f'<td class="{amt_cls}">{amt_str}</td>'
            f"{tail_tds}"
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
            <th>成交量(張)</th>
            {extra_ths}
            <th>{lots_hdr}</th>
            <th>累計金額(估)</th>
            {tail_ths}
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
# Session State 與 URL 參數初始化
# =====================================================================
qp_stock = st.query_params.get("stock", "").strip()
if "init_done" not in st.session_state:
    st.session_state["init_done"] = True
    st.session_state["page_mode"] = "分點籌碼看盤"
    st.session_state["chart_stock_id"] = qp_stock if qp_stock else "3090"
    st.session_state["chart_freq_label"] = "還原日線"
    st.session_state["chart_range_preset"] = "近 6 個月"


def on_freq_change() -> None:
    """切換日／週／月週期時，自動切換為最合適的統計區間（使用者仍可手動調整）。"""
    fl = st.session_state.get("chart_freq_label", "還原日線")
    if fl == "還原日線":
        st.session_state["chart_range_preset"] = "近 6 個月"
    elif fl == "還原週線":
        st.session_state["chart_range_preset"] = "近 2 年"
    else:
        st.session_state["chart_range_preset"] = "近 5 年"


def render_broker_selector(slot_num: int, firms: list[dict], default_firm_code: str) -> dict:
    """渲染單一副圖的「券商總公司 → 詳細分點」二層可搜尋下拉選單。"""
    st.markdown(f'<div class="subplot-label">副圖 {slot_num} 分點</div>', unsafe_allow_html=True)

    firm_labels = [f"{f['display_code']} {f['name']}" for f in firms]
    default_idx = next((i for i, f in enumerate(firms) if f["display_code"] == default_firm_code), 0)

    sel_firm_label = st.selectbox(
        f"副圖 {slot_num} 券商",
        firm_labels,
        index=default_idx,
        key=f"slot_{slot_num}_firm",
        label_visibility="collapsed",
    )
    firm_obj = firms[firm_labels.index(sel_firm_label)]

    branches = fetch_branches_for_firm(
        bhid=firm_obj["bhid"],
        firm_display_code=firm_obj["display_code"],
        firm_name=firm_obj["name"],
    )
    branch_labels = [f"{b['display_code']} {b['name']}" for b in branches]

    sel_branch_label = st.selectbox(
        f"副圖 {slot_num} 詳細分點",
        branch_labels,
        index=0,
        key=f"slot_{slot_num}_branch_{firm_obj['display_code']}",
        label_visibility="collapsed",
    )
    branch_obj = branches[branch_labels.index(sel_branch_label)]

    return {
        "bhid": firm_obj["bhid"],
        "param_code": branch_obj["param_code"],
        "display_code": branch_obj["display_code"],
        "name": branch_obj["name"],
    }


# =====================================================================
# 側邊欄主導覽與設定（三個獨立分頁）
# =====================================================================
with st.sidebar:
    st.markdown("### 功能分頁")
    page_mode = st.radio(
        "選擇功能",
        ["分點籌碼看盤", "連買連賣選股", "依照日期籌碼"],
        key="page_mode",
        label_visibility="collapsed",
    )
    st.markdown("---")

    if page_mode == "分點籌碼看盤":
        st.markdown("#### 籌碼看盤設定")
        directory = fetch_tw_stock_directory()

        raw_stock_query = st.text_input(
            "股票代號或股名",
            key="chart_stock_id",
            placeholder="輸入代號或股名（如 3090、日電貿）",
        ).strip()

        resolved_code, resolved_name, candidates = resolve_stock_input(raw_stock_query, directory)
        if len(candidates) > 1:
            cand_labels = [f"{c} {n}" for c, n in candidates]
            picked = st.selectbox("找到多筆股票，請選擇", cand_labels, index=0)
            resolved_code, resolved_name = candidates[cand_labels.index(picked)]

        stock_id = resolved_code
        if stock_id:
            disp_stk = f"{stock_id} {resolved_name}".strip()
            st.markdown(f'<div class="resolved-chip">查詢標的：{html_lib.escape(disp_stk)}</div>', unsafe_allow_html=True)

        # 主圖週期切換（還原日／還原週／還原月）
        freq_choice = st.radio(
            "主圖週期",
            list(FREQ_OPTIONS.keys()),
            key="chart_freq_label",
            horizontal=True,
            on_change=on_freq_change,
        )
        freq_code, freq_title = FREQ_OPTIONS[freq_choice]

        today = date.today()
        preset = st.selectbox("統計區間", RANGE_PRESETS, key="chart_range_preset")
        if preset == "近 3 個月":
            start_date, end_date = today - timedelta(days=90), today
        elif preset == "近 6 個月":
            start_date, end_date = today - timedelta(days=180), today
        elif preset == "近 1 年":
            start_date, end_date = today - timedelta(days=365), today
        elif preset == "近 2 年":
            start_date, end_date = today - timedelta(days=730), today
        elif preset == "近 3 年":
            start_date, end_date = today - timedelta(days=1095), today
        elif preset == "近 5 年":
            start_date, end_date = today - timedelta(days=1825), today
        else:
            start_date = st.date_input("起始日期", value=today - timedelta(days=180))
            end_date = st.date_input("結束日期", value=today)

        st.markdown("---")
        st.markdown("#### 追蹤分點設定（全券商詳細分點）")
        all_firms = fetch_all_broker_firms()
        b1_sel = render_broker_selector(1, all_firms, default_firm_code="1470")
        b2_sel = render_broker_selector(2, all_firms, default_firm_code="1480")
        b3_sel = render_broker_selector(3, all_firms, default_firm_code="1650")

        st.markdown(
            '<div class="sum-hint">副圖四：自動將【副圖 1 + 副圖 2 + 副圖 3】買賣超與累計走勢加總呈現</div>',
            unsafe_allow_html=True,
        )

        if st.button("清除快取並重新抓取", width="stretch"):
            st.cache_data.clear()
            st.rerun()

    elif page_mode == "連買連賣選股":
        st.markdown("#### 連買連賣篩選條件")
        scan_source_label = st.selectbox("追蹤對象", list(SCAN_SOURCES.keys()), index=0)
        direction = st.selectbox("買賣方向", ["連買", "連賣"], index=0)
        min_days = st.selectbox("連續天數（天以上）", [2, 3, 4, 5, 6, 7, 8, 10], index=1)
        market_filter = st.selectbox("市場別", ["全部（上市＋上櫃）", "僅上市", "僅上櫃"], index=0)
        exclude_etf = st.checkbox("排除 ETF（00 開頭）", value=True)
        min_vol_lots = st.number_input("最低日成交量（張）", min_value=0, max_value=500000, value=500, step=100)
        min_lots = st.number_input("最低累計張數（張）", min_value=0, max_value=500000, value=300, step=100)

        st.markdown("---")
        if st.button("清除快取並重新抓取最新盤後", width="stretch"):
            st.cache_data.clear()
            st.rerun()

    else:
        st.markdown("#### 依照日期籌碼設定")
        dc_direction = st.selectbox("買賣方向", ["近 N 日買超", "近 N 日賣超"], index=0)
        dc_period_n = st.selectbox(
            "統計區間（交易日）",
            [5, 10, 20, 40],
            index=1,
            format_func=lambda x: f"近 {x} 日",
        )

        dc_source_map = DATE_CHIP_BUY_SOURCES if dc_direction == "近 N 日買超" else DATE_CHIP_SELL_SOURCES
        dc_source_label = st.selectbox("追蹤對象", list(dc_source_map.keys()), index=0)

        dc_require_latest_trust = False
        if dc_source_map[dc_source_label][1] in ("both", "trust"):
            act_hint = "買超" if dc_direction == "近 N 日買超" else "賣超"
            dc_require_latest_trust = st.checkbox(
                f"最新交易日投信也不可為 0（當日須{act_hint}）",
                value=False,
            )

        dc_market_filter = st.selectbox("市場別", ["全部（上市＋上櫃）", "僅上市", "僅上櫃"], index=0)
        dc_exclude_etf = st.checkbox("排除 ETF（00 開頭）", value=True)
        dc_min_vol_lots = st.number_input("最低日成交量（張）", min_value=0, max_value=500000, value=500, step=100)
        dc_min_lots = st.number_input("最低累計張數（張）", min_value=0, max_value=500000, value=100, step=100)

        st.markdown("---")
        if st.button("清除快取並重新抓取最新盤後", width="stretch"):
            st.cache_data.clear()
            st.rerun()


# =====================================================================
# 主畫面路由
# =====================================================================
if page_mode == "分點籌碼看盤":
    if not stock_id:
        st.warning("找不到符合的股票，請輸入正確的台股代號或中文股名（例如 `3090`、`日電貿`、`台積電`）。")
        st.stop()

    selected_brokers = [b1_sel, b2_sel, b3_sel]

    with st.spinner(f"正在抓取 {stock_id} {resolved_name}（{freq_title}）與三大分點籌碼..."):
        price_df, stock_name = fetch_price_data(stock_id, start_date, end_date, freq=freq_code)
        if price_df.empty:
            st.error(f"找不到股票 `{stock_id}` 在此區間的行情資料，請確認代號或調整統計區間。")
            st.stop()

        brokers_payload = []
        aligned_tables: list[tuple[str, pd.DataFrame]] = []
        sum_net_series = pd.Series(0, index=price_df.index, dtype="int64")

        for idx_b, b_sel in enumerate(selected_brokers, start=1):
            bdf, fallback_name = fetch_broker_daily(
                stock_id=stock_id,
                bhid=b_sel["bhid"],
                branch_param=b_sel["param_code"],
                branch_display_code=b_sel["display_code"],
                start_date=start_date,
                end_date=end_date,
            )
            if not stock_name and fallback_name:
                stock_name = fallback_name

            merged = align_broker_to_price(price_df, bdf, freq=freq_code)
            sum_net_series = sum_net_series + merged["net"].values

            disp_label = f"{b_sel['name']} ({b_sel['display_code']})"
            brokers_payload.append(
                {
                    "name": disp_label,
                    "shortName": b_sel["name"],
                    "code": b_sel["display_code"],
                    "net": merged["net"].tolist(),
                    "cum": merged["cum_net"].tolist(),
                    "isSum": False,
                }
            )
            aligned_tables.append((f"副圖{idx_b}_{b_sel['name']}", merged))
            time.sleep(0.20)

        # 副圖四：將副圖 1~3 買賣超做加總並計算累計
        sum_cum_series = sum_net_series.cumsum()
        sum_title = f"副圖1~3加總（{b1_sel['name']} + {b2_sel['name']} + {b3_sel['name']}）"
        brokers_payload.append(
            {
                "name": sum_title,
                "shortName": "副圖1~3加總",
                "code": "SUM",
                "net": sum_net_series.astype(int).tolist(),
                "cum": sum_cum_series.astype(int).tolist(),
                "isSum": True,
            }
        )

    render_xq_chart(stock_id, stock_name or resolved_name, freq_title, price_df, brokers_payload)

    with st.expander(f"查看{freq_title}行情與分點籌碼明細表（含副圖1~3加總，由新到舊）"):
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
        for label_key, mdf in aligned_tables:
            table[f"{label_key}_買賣超"] = mdf["net"].values
            table[f"{label_key}_累計"] = mdf["cum_net"].values
        table["副圖1~3合計_買賣超"] = sum_net_series.astype(int).values
        table["副圖1~3合計_累計"] = sum_cum_series.astype(int).values
        st.dataframe(table.iloc[::-1], width="stretch", hide_index=True)

elif page_mode == "連買連賣選股":
    # ================= 分頁 B：連買連賣選股 =================
    source_type, metric_key = SCAN_SOURCES[scan_source_label]
    fetch_days = 12 if min_days >= 8 else 10
    directory = fetch_tw_stock_directory()

    if source_type == "insti":
        valid_dates, history = load_insti_history(target_days=fetch_days)
    else:
        valid_dates, history = load_broker_rank_history(broker_id=metric_key, target_days=fetch_days)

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
        min_vol_lots=int(min_vol_lots),
        min_lots=int(min_lots),
        directory=directory,
    )

    extra_note = (
        "<br><span style='color:#9AA0A6;font-size:12.5px;'>註：特定分點模式係針對該券商每日買賣超進榜前段個股計算連續進出；累計金額以最新收盤價估算。</span>"
        if source_type == "broker"
        else "<br><span style='color:#9AA0A6;font-size:12.5px;'>註：累計金額以「累計張數 × 最新收盤價」估算；點擊股票名稱將自動開新分頁顯示完整 K 線與三大分點籌碼。</span>"
    )
    st.markdown(
        f"""
        <div class="scan-summary">
          <b>【{scan_source_label}】{direction} {min_days} 天以上</b>
          ｜資料基準日：<b>{valid_dates[0]}</b>
          ｜篩選門檻：日量 ≥ <b>{int(min_vol_lots):,} 張</b>、累計 ≥ <b>{int(min_lots):,} 張</b>
          ｜符合檔數：<b>{len(res_df)} 檔</b>
          {extra_note}
        </div>
        """,
        unsafe_allow_html=True,
    )

    if res_df.empty:
        st.warning("目前條件下沒有符合的股票，可試著調低「連續天數」、「最低日成交量」或「最低累計張數」。")
        st.stop()

    c1, c2, c3 = st.columns([2, 2, 1])
    with c1:
        kw = st.text_input("快速篩選（輸入代號或股名）", value="", placeholder="例如 2330 或 台積電").strip()
    with c2:
        sort_opt = st.selectbox(
            "排序方式",
            [
                "累計金額（由大到小）",
                "累計張數（由大到小）",
                "連續天數（由多到少）",
                "日成交量（由大到小）",
                "漲跌幅（由高到低）",
                "最新收盤價（由高到低）",
                "股票代號（由小到大）",
            ],
            index=0,
        )

    filtered = res_df.copy()
    if kw:
        filtered = filtered[
            filtered["code"].str.contains(kw, case=False, na=False)
            | filtered["name"].str.contains(kw, case=False, na=False)
        ]

    if sort_opt == "累計金額（由大到小）":
        filtered = filtered.sort_values(["abs_amount", "abs_sum"], ascending=[False, False])
    elif sort_opt == "累計張數（由大到小）":
        filtered = filtered.sort_values(["abs_sum", "streak"], ascending=[False, False])
    elif sort_opt == "連續天數（由多到少）":
        filtered = filtered.sort_values(["streak", "abs_amount"], ascending=[False, False])
    elif sort_opt == "日成交量（由大到小）":
        filtered = filtered.sort_values("vol_lots", ascending=False, na_position="last")
    elif sort_opt == "漲跌幅（由高到低）":
        filtered = filtered.sort_values("change_pct", ascending=False, na_position="last")
    elif sort_opt == "最新收盤價（由高到低）":
        filtered = filtered.sort_values("close", ascending=False, na_position="last")
    else:
        filtered = filtered.sort_values("code", ascending=True)

    with c3:
        st.markdown("<div style='height:28px;'></div>", unsafe_allow_html=True)
        export_df = filtered.copy()
        export_df["累計金額(萬元)"] = (export_df["cum_amount"] / 1e4).round(1)
        export_cols = ["code", "name", "market", "close", "change_pct", "vol_lots", "streak", "streak_sum", "累計金額(萬元)"] + valid_dates[:5]
        csv_bytes = export_df[export_cols].to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig")
        st.download_button(
            label="匯出 CSV",
            data=csv_bytes,
            file_name=f"連買連賣_{scan_source_label}_{direction}{min_days}天_{valid_dates[0].replace('/', '')}.csv",
            mime="text/csv",
            width="stretch",
        )

    render_streak_html_table(filtered, valid_dates, direction)

else:
    # ================= 分頁 C：依照日期籌碼（近 5/10/20/40 日買超／賣超） =================
    dc_source_map = DATE_CHIP_BUY_SOURCES if dc_direction == "近 N 日買超" else DATE_CHIP_SELL_SOURCES
    source_type, metric_key = dc_source_map[dc_source_label]
    is_buy = dc_direction == "近 N 日買超"
    directory = fetch_tw_stock_directory()

    if source_type == "insti":
        valid_dates, history = load_insti_history(target_days=dc_period_n)
        if not valid_dates:
            st.error("暫時無法取得三大法人資料，請稍後按左側「清除快取並重新抓取」再試一次。")
            st.stop()

        res_df = compute_date_chip_insti_results(
            valid_dates=valid_dates,
            history=history,
            metric_key=metric_key,
            is_buy=is_buy,
            market_filter=dc_market_filter,
            exclude_etf=dc_exclude_etf,
            min_vol_lots=int(dc_min_vol_lots),
            min_lots=int(dc_min_lots),
            directory=directory,
            require_latest_trust_nonzero=dc_require_latest_trust,
        )
        date_range_label = f"統計區間：<b>{valid_dates[-1]} ～ {valid_dates[0]}</b>（共 {len(valid_dates)} 交易日）"
    else:
        td_list = get_recent_trading_dates(max_days=dc_period_n + 5)
        broker_map: dict[str, dict] = {}
        start_d, end_d = td_list[min(dc_period_n - 1, len(td_list) - 1)], td_list[0]

        for idx_try in range(min(3, len(td_list))):
            cand_end = td_list[idx_try]
            cand_start = td_list[min(idx_try + dc_period_n - 1, len(td_list) - 1)]
            with st.spinner(f"正在查詢【{dc_source_label}】近 {dc_period_n} 個交易日區間買賣超排行..."):
                bmap, _ = fetch_fubon_broker_rank_range(
                    broker_id=metric_key,
                    start_iso=cand_start.isoformat(),
                    end_iso=cand_end.isoformat(),
                    check_exact_date=False,
                )
            if bmap:
                broker_map = bmap
                start_d, end_d = cand_start, cand_end
                break

        if not broker_map:
            st.error("暫時無法取得富邦分點區間資料，請稍後再試。")
            st.stop()

        valid_dates = [end_d.strftime("%Y/%m/%d"), start_d.strftime("%Y/%m/%d")]
        res_df = compute_date_chip_broker_results(
            broker_map=broker_map,
            is_buy=is_buy,
            market_filter=dc_market_filter,
            exclude_etf=dc_exclude_etf,
            min_vol_lots=int(dc_min_vol_lots),
            min_lots=int(dc_min_lots),
            directory=directory,
        )
        date_range_label = f"統計區間：<b>{start_d.strftime('%Y/%m/%d')} ～ {end_d.strftime('%Y/%m/%d')}</b>（近 {dc_period_n} 交易日）"

    act_word = "買超" if is_buy else "賣超"
    trust_badge = ""
    if source_type == "insti" and metric_key in ("both", "trust"):
        latest_txt = "，且最新交易日投信同向不為 0" if dc_require_latest_trust else ""
        trust_badge = f"｜<span style='color:#FFD54F;'>已鎖定：投信數值嚴格不為 0（買超必正、賣超必負{latest_txt}）</span>"

    extra_note = (
        "<br><span style='color:#9AA0A6;font-size:12.5px;'>註：特定分點模式係取該券商指定區間買賣超進榜前段個股；累計金額以最新收盤價估算。</span>"
        if source_type == "broker"
        else "<br><span style='color:#9AA0A6;font-size:12.5px;'>註：累計金額以「累計張數 × 最新收盤價」估算；點擊股票名稱將自動開新分頁顯示完整 K 線與三大分點籌碼。</span>"
    )

    st.markdown(
        f"""
        <div class="scan-summary">
          <b>【依照日期籌碼】{dc_source_label}｜近 {dc_period_n} 日{act_word}</b>
          ｜{date_range_label}
          ｜篩選門檻：日量 ≥ <b>{int(dc_min_vol_lots):,} 張</b>、累計 ≥ <b>{int(dc_min_lots):,} 張</b>
          ｜符合檔數：<b>{len(res_df)} 檔</b>
          {trust_badge}
          {extra_note}
        </div>
        """,
        unsafe_allow_html=True,
    )

    if res_df.empty:
        st.warning("目前條件下沒有符合的股票，可試著調低「最低日成交量」或「最低累計張數」。")
        st.stop()

    c1, c2, c3 = st.columns([2, 2, 1])
    with c1:
        kw = st.text_input("快速篩選（輸入代號或股名）", value="", placeholder="例如 2330 或 台積電").strip()
    with c2:
        sort_opt = st.selectbox(
            "排序方式",
            [
                "累計金額（由大到小）",
                "累計張數（由大到小）",
                "日成交量（由大到小）",
                "漲跌幅（由高到低）",
                "最新收盤價（由高到低）",
                "股票代號（由小到大）",
            ],
            index=0,
        )

    filtered = res_df.copy()
    if kw:
        filtered = filtered[
            filtered["code"].str.contains(kw, case=False, na=False)
            | filtered["name"].str.contains(kw, case=False, na=False)
        ]

    if sort_opt == "累計金額（由大到小）":
        filtered = filtered.sort_values(["abs_amount", "abs_lots"], ascending=[False, False])
    elif sort_opt == "累計張數（由大到小）":
        filtered = filtered.sort_values(["abs_lots", "abs_amount"], ascending=[False, False])
    elif sort_opt == "日成交量（由大到小）":
        filtered = filtered.sort_values("vol_lots", ascending=False, na_position="last")
    elif sort_opt == "漲跌幅（由高到低）":
        filtered = filtered.sort_values("change_pct", ascending=False, na_position="last")
    elif sort_opt == "最新收盤價（由高到低）":
        filtered = filtered.sort_values("close", ascending=False, na_position="last")
    else:
        filtered = filtered.sort_values("code", ascending=True)

    with c3:
        st.markdown("<div style='height:28px;'></div>", unsafe_allow_html=True)
        export_df = filtered.copy()
        export_df["累計金額(萬元)"] = (export_df["cum_amount"] / 1e4).round(1)
        base_cols = ["code", "name", "market", "close", "change_pct", "vol_lots", "cum_lots", "累計金額(萬元)"]
        extra_exp = [c for c in ("foreign_sum", "trust_sum", "buy_lots", "sell_lots") if c in export_df.columns and export_df[c].notna().any()]
        day_exp = [d for d in valid_dates[:5] if d in export_df.columns]
        csv_bytes = export_df[base_cols + extra_exp + day_exp].to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig")
        st.download_button(
            label="匯出 CSV",
            data=csv_bytes,
            file_name=f"依照日期籌碼_近{dc_period_n}日{act_word}_{valid_dates[0].replace('/', '')}.csv",
            mime="text/csv",
            width="stretch",
        )

    render_date_chip_html_table(
        df=filtered,
        source_type=source_type,
        metric_key=metric_key,
        is_buy=is_buy,
        valid_dates=valid_dates,
        period_n=dc_period_n,
    )
