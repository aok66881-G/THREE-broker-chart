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
        .broker-meta {
            color: #9AA0A6 !important;
            font-size: 11.5px;
            margin-top: -6px;
            margin-bottom: 8px;
        }
        .subplot-label {
            color: #90CAF9 !important;
            font-size: 13px;
            font-weight: 700;
            margin-top: 8px;
            margin-bottom: 2px;
        }
        .subplot-cnt {
            color: #9AA0A6 !important;
            font-size: 11.5px;
            font-weight: 400;
            margin-left: 4px;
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

# 常用總公司保底清單（當外部接口暫時異常時備援）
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
    """將富邦 16 碼十六進位編碼（如 0038003800340041）還原為可讀代碼（如 884A）。"""
    s = str(raw_code).strip()
    if len(s) == 16 and re.fullmatch(r"(?:00[0-9A-Fa-f]{2}){4}", s):
        try:
            return "".join(chr(int(s[i : i + 4], 16)) for i in range(0, 16, 4))
        except ValueError:
            return s
    return s


def encode_fubon_code(code: str, preserve_case: bool = True) -> str:
    """將含英文字母的分點代碼（如 884A、9A9g）轉為富邦 DJ 16 碼查詢格式；純數字維持原樣。"""
    s = str(code).strip()
    if re.fullmatch(r"\d{4}", s):
        return s
    if len(s) == 16 and re.fullmatch(r"(?:00[0-9A-Fa-f]{2}){4}", s):
        return s
    if re.fullmatch(r"[0-9A-Za-z]{4}", s):
        target = s if preserve_case else s.upper()
        return "".join(f"{ord(ch):04X}" for ch in target)
    return s


def clean_broker_name(raw_name: str) -> str:
    """整理券商與分點名稱（去除多餘空格與冗長公司全銜）。"""
    s = str(raw_name).strip().replace(" ", "").replace(" ", "")
    m = re.match(r"^(.+?)(?:綜合)?證券(?:股份)?有限公司(.+?)(?:分公司)?$", s)
    if m:
        firm_part = m.group(1).strip()
        branch_part = m.group(2).strip()
        return f"{firm_part}-{branch_part}" if branch_part else firm_part
    s = re.sub(r"(?:綜合)?證券(?:股份)?有限公司$", "", s)
    s = re.sub(r"(?:股份)?有限公司$", "", s)
    return s.strip()


def _extract_code_name_from_dict(item: dict) -> tuple[str, str]:
    """相容證交所 OpenAPI 英文欄位（Code/Name）與中文欄位（證券商代號/證券商名稱）。"""
    code = ""
    name = ""
    for k in ("Code", "code", "證券商代號", "券商代號", "分公司代號"):
        if item.get(k):
            code = str(item[k]).strip()
            break
    if not code:
        for k, v in item.items():
            if v and ("code" in k.lower() or "代號" in k):
                code = str(v).strip()
                break

    for k in ("Name", "name", "證券商名稱", "券商名稱", "分公司名稱"):
        if item.get(k):
            name = str(item[k]).strip()
            break
    if not name:
        for k, v in item.items():
            if v and ("name" in k.lower() or "名稱" in k):
                name = str(v).strip()
                break

    return code, clean_broker_name(name)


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
# 全台券商總公司 ＋ 詳細分點完整清單（串接證交所官方雙 OpenAPI）
# =====================================================================
def _fetch_json_safe(url: str, timeout: int = 12) -> list:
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


@st.cache_data(ttl=86400, show_spinner=False)
def load_all_broker_directory() -> tuple[list[dict], dict[str, list[dict]]]:
    """
    透過證交所官方雙 OpenAPI 一次取得全台所有券商總公司與 800+ 詳細分點：
    - 總公司：https://openapi.twse.com.tw/v1/brokerService/brokerList
    - 分公司：https://openapi.twse.com.tw/v1/opendata/OpenData_BRK02
    """
    with ThreadPoolExecutor(max_workers=2) as ex:
        f_heads = ex.submit(_fetch_json_safe, "https://openapi.twse.com.tw/v1/brokerService/brokerList")
        f_branches = ex.submit(_fetch_json_safe, "https://openapi.twse.com.tw/v1/opendata/OpenData_BRK02")
        raw_heads = f_heads.result()
        raw_branches = f_branches.result()

    # 若 OpenAPI 總公司清單未回傳，改用證交所 RWD 接口備援
    if not raw_heads:
        raw_heads_rwd = _fetch_json_safe("https://www.twse.com.tw/rwd/zh/brokerService/brokerList?response=json")
        for row in raw_heads_rwd:
            if isinstance(row, list) and len(row) >= 2:
                raw_heads.append({"Code": row[0], "Name": row[1]})

    firms_by_code: dict[str, dict] = {}

    # 1. 建立總公司表
    for item in raw_heads:
        if not isinstance(item, dict):
            continue
        code, name = _extract_code_name_from_dict(item)
        if not code or len(code) != 4 or not name:
            continue
        code_up = code.upper()
        firms_by_code[code_up] = {
            "display_code": code_up,
            "bhid": code_up,
            "name": name,
        }

    # 補齊保底清單（避免外資或常用大券商缺漏）
    for code, name in FALLBACK_FIRMS:
        code_up = code.upper()
        if code_up not in firms_by_code:
            firms_by_code[code_up] = {
                "display_code": code_up,
                "bhid": code_up,
                "name": name,
            }

    # 建立標準化總公司名稱對照（供名稱備援歸戶）
    firm_name_to_code: dict[str, str] = {}
    for fc, fobj in firms_by_code.items():
        norm = fobj["name"].replace("臺", "台")
        firm_name_to_code[norm] = fc

    # 初始化每個總公司的分點集合（先把總公司本身放進去）
    branches_by_firm: dict[str, dict[str, dict]] = {}
    for fc, fobj in firms_by_code.items():
        branches_by_firm[fc] = {
            fc: {
                "display_code": fc,
                "param_code": encode_fubon_code(fc, preserve_case=True),
                "name": fobj["name"],
            }
        }

    # 2. 將 OpenData_BRK02 全部 800+ 分公司精準歸戶到對應總公司
    for item in raw_branches:
        if not isinstance(item, dict):
            continue
        raw_code, bname = _extract_code_name_from_dict(item)
        if not raw_code or len(raw_code) != 4 or not bname:
            continue

        code_up = raw_code.upper()
        target_firm = None

        # 規則 1：完全命中總公司代碼
        if code_up in firms_by_code:
            target_firm = code_up
        # 規則 2：前 3 碼 + '0'（適用玉山 884A->8840、元富 5921->5920、中國信託 616A->6160、國泰 8888->8880 等）
        elif (code_up[:3] + "0") in firms_by_code:
            target_firm = code_up[:3] + "0"
        # 規則 3：前 2 碼 + '00'（適用元大 9811->9800、凱基 9268->9200、富邦 9658->9600、永豐金 9A95->9A00、群益 918G->9100 等）
        elif (code_up[:2] + "00") in firms_by_code:
            target_firm = code_up[:2] + "00"
        # 規則 4：依分點名稱「總公司-分點」前綴比對
        else:
            prefix_name = bname.split("-")[0].replace("臺", "台").strip()
            if prefix_name in firm_name_to_code:
                target_firm = firm_name_to_code[prefix_name]
            else:
                for fn, fc in firm_name_to_code.items():
                    if len(fn) >= 2 and (prefix_name.startswith(fn) or fn.startswith(prefix_name)):
                        target_firm = fc
                        break

        if target_firm and target_firm in branches_by_firm:
            # 確保顯示格式統一為「總公司-分點」（若原名稱不含 '-' 且非總公司本身，自動補上好讀格式）
            firm_title = firms_by_code[target_firm]["name"]
            disp_bname = bname
            if code_up != target_firm and "-" not in disp_bname:
                if disp_bname.replace("臺", "台").startswith(firm_title.replace("臺", "台")) and len(disp_bname) > len(firm_title):
                    suffix_part = disp_bname[len(firm_title) :].lstrip("-")
                    disp_bname = f"{firm_title}-{suffix_part}"

            branches_by_firm[target_firm][code_up] = {
                "display_code": code_up,
                "param_code": encode_fubon_code(raw_code, preserve_case=True),
                "raw_code": raw_code,
                "name": disp_bname,
            }

    # 3. 排序總公司（最常用外資與大券商排前面，其餘依代碼）與各總公司旗下分點
    priority_order = [
        "1470", "1480", "1650", "8440", "1440", "1590", "8960",
        "9800", "9600", "9200", "9A00", "9100", "6160", "8840", "5920", "8880", "5850", "7000",
    ]
    priority_map = {c: idx for idx, c in enumerate(priority_order)}

    firm_list = list(firms_by_code.values())
    firm_list.sort(key=lambda x: (priority_map.get(x["display_code"], 999), x["display_code"]))

    sorted_branches: dict[str, list[dict]] = {}
    for fc, bdict in branches_by_firm.items():
        blist = list(bdict.values())
        blist.sort(key=lambda x: (0 if x["display_code"] == fc else 1, x["display_code"]))
        sorted_branches[fc] = blist

    return firm_list, sorted_branches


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
    """抓取個股特定分點每日買賣超（自動處理長區間分段與英數分點代碼大小寫編碼）。"""
    chunks: list[tuple[date, date]] = []
    cur_end = end_date
    while cur_end >= start_date and len(chunks) < 5:
        cur_start = max(start_date, cur_end - timedelta(days=364))
        chunks.append((cur_start, cur_end))
        cur_end = cur_start - timedelta(days=1)

    all_rows: list[dict] = []
    fallback_name = ""

    # BHID 始終使用總公司 4 碼（如 8840、9A00），b 依富邦規則支援純數字與 16 碼編碼（含大小寫備援）
    bhid_clean = decode_fubon_code(bhid).upper()
    disp = branch_display_code.strip()

    b_candidates: list[str] = []
    for cand in (
        branch_param,
        encode_fubon_code(disp.upper(), preserve_case=True),
        encode_fubon_code(disp[:3].upper() + disp[3:].lower(), preserve_case=True) if len(disp) == 4 else "",
        disp.upper(),
    ):
        if cand and cand not in b_candidates:
            b_candidates.append(cand)

    used_b = b_candidates[0]
    for idx_c, (cs, ce) in enumerate(chunks):
        rows, fname = _fetch_broker_chunk(stock_id, bhid_clean, used_b, cs, ce)
        if fname and not fallback_name:
            fallback_name = fname

        # 若為含英文字母分點且第一組編碼無資料，自動嘗試備用大小寫編碼
        if idx_c == 0 and not rows and len(b_candidates) > 1:
            for b_try in b_candidates[1:]:
                rows_try, fname_try = _fetch_broker_chunk(stock_id, bhid_clean, b_try, cs, ce)
                if fname_try and not fallback_name:
                    fallback_name = fname_try
                if rows_try:
                    rows = rows_try
                    used_b = b_try
                    break
                time.sleep(0.12)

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


def render_broker_selector(
    slot_num: int,
    firms: list[dict],
    branches_by_firm: dict[str, list[dict]],
    default_firm_code: str,
) -> dict:
    """渲染單一副圖的「券商總公司 → 完整詳細分點列表」二層可搜尋下拉選單。"""
    firm_labels = [f"{f['display_code']} {f['name']}" for f in firms]
    default_idx = next((i for i, f in enumerate(firms) if f["display_code"] == default_firm_code), 0)

    # 先取得當前所選總公司以顯示其詳細據點總數
    cur_firm_key = f"slot_{slot_num}_firm_v2"
    cur_firm_label = st.session_state.get(cur_firm_key, firm_labels[default_idx])
    cur_idx = firm_labels.
