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

st.markdown(
    """
    <style>
        .stApp, [data-testid="stAppViewContainer"], [data-testid="stHeader"] { background-color: #000000 !important; color: #E8EAED !important; }
        [data-testid="stSidebar"] { background-color: #111317 !important; border-right: 1px solid #2A2D35; }
        [data-testid="stSidebar"] * { color: #E8EAED !important; }
        [data-testid="stSidebar"] input, [data-testid="stSidebar"] [data-baseweb="select"] > div {
            background-color: #1B1F27 !important; color: #FFFFFF !important; border-color: #3A3F4B !important;
        }
        [data-testid="stSidebar"] button { background-color: #232834 !important; color: #FFFFFF !important; border: 1px solid #444B5A !important; }
        .block-container { padding: 3.2rem 0.9rem 1.0rem 0.9rem !important; max-width: 100% !important; }
        #MainMenu, footer { visibility: hidden; }
        .resolved-chip { background: #141B29; border: 1px solid #2F4468; color: #FFD54F !important; padding: 4px 8px; border-radius: 4px; font-size: 12.5px; margin: -6px 0 10px 0; font-weight: 700; }
        .broker-meta { color: #81C784 !important; font-size: 11.5px; margin: -6px 0 8px 0; }
        .subplot-label { color: #90CAF9 !important; font-size: 13px; font-weight: 700; margin: 8px 0 2px 0; }
        .subplot-cnt { color: #9AA0A6 !important; font-size: 11.5px; font-weight: 400; margin-left: 4px; }
        .sum-hint { background: rgba(255,213,79,0.1); border: 1px solid rgba(255,213,79,0.45); color: #FFD54F !important; padding: 6px 9px; border-radius: 4px; font-size: 12px; margin: 8px 0 10px 0; }
        .scan-summary { background: #0D1016; border: 1px solid #2A2F3A; border-left: 4px solid #FFD54F; padding: 10px 14px; border-radius: 4px; margin-bottom: 12px; font-size: 14px; line-height: 1.6; color: #E8EAED; }
        .scan-table-wrap { width: 100%; overflow-x: auto; border: 1px solid #2B303B; border-radius: 4px; background: #07090D; }
        table.scan-table { width: 100%; border-collapse: collapse; font-family: "Microsoft JhengHei", Consolas, monospace; font-size: 13.5px; color: #E8EAED; white-space: nowrap; }
        table.scan-table thead th { background: #141821; color: #CFD8DC; font-weight: 700; padding: 9px 10px; border-bottom: 2px solid #39404F; text-align: right; position: sticky; top: 0; }
        table.scan-table thead th.left, table.scan-table tbody td.left { text-align: left; }
        table.scan-table thead th.center, table.scan-table tbody td.center { text-align: center; }
        table.scan-table tbody td { padding: 8px 10px; border-bottom: 1px solid #1C2029; text-align: right; }
        table.scan-table tbody tr:hover { background: #181E2A; }
        a.stk-link { color: #FFD54F !important; font-weight: 700; text-decoration: none; }
        a.stk-link:hover { color: #FFF59D !important; text-decoration: underline; }
        .mkt-tw { background: #1B2A44; color: #82B1FF; padding: 2px 6px; border-radius: 3px; font-size: 11.5px; }
        .mkt-two { background: #2C1F3D; color: #CE93D8; padding: 2px 6px; border-radius: 3px; font-size: 11.5px; }
        .badge-buy { background: rgba(255,59,48,0.18); color: #FF5252; border: 1px solid rgba(255,82,82,0.55); padding: 2px 8px; border-radius: 12px; font-weight: 700; font-size: 12px; }
        .badge-sell { background: rgba(0,230,118,0.15); color: #00E676; border: 1px solid rgba(0,230,118,0.5); padding: 2px 8px; border-radius: 12px; font-weight: 700; font-size: 12px; }
        .sub-days { color: #9AA0A6; font-size: 11.5px; font-weight: 400; margin-left: 3px; }
        .num-up { color: #FF5252; font-weight: 700; }
        .num-dn { color: #00E676; font-weight: 700; }
        .num-eq { color: #CFD8DC; }
        .amt-up { color: #FF8A80; font-weight: 700; }
        .amt-dn { color: #69F0AE; font-weight: 700; }
    </style>
    """,
    unsafe_allow_html=True,
)

FALLBACK_FIRMS = [
    ("1470", "台灣摩根士丹利"), ("1480", "美商高盛"), ("1650", "新加坡商瑞銀"), ("8440", "摩根大通"),
    ("1440", "美林"), ("1590", "花旗環球"), ("8960", "香港上海匯豐"), ("9800", "元大"),
    ("9600", "富邦"), ("9200", "凱基"), ("9A00", "永豐金"), ("9100", "群益金鼎"),
    ("6160", "中國信託"), ("8840", "玉山"), ("5920", "元富"), ("8880", "國泰"),
    ("5850", "統一"), ("7000", "兆豐"), ("9300", "華南永昌"), ("8150", "台新"),
    ("5380", "第一金"), ("7790", "國票"), ("1020", "合庫"),
]

SCAN_SOURCES = {
    "全市場整體外資（三大法人）": ("insti", "foreign"),
    "全市場投信（三大法人，不為0）": ("insti", "trust"),
    "特定分點：台灣摩根士丹利（大摩）": ("broker", "1470"),
    "特定分點：美商高盛（高盛）": ("broker", "1480"),
    "特定分點：新加坡商瑞銀": ("broker", "1650"),
    "特定分點：摩根大通（小摩）": ("broker", "8440"),
}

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

FREQ_OPTIONS = {"還原日線": ("D", "還原日線圖"), "還原週線": ("W", "還原週線圖"), "還原月線": ("M", "還原月線圖")}
RANGE_PRESETS = ["近 3 個月", "近 6 個月", "近 1 年", "近 2 年", "近 3 年", "近 5 年", "自訂日期"]
SMA_CONFIG = [(5, "#FF8A65"), (10, "#4FC3F7"), (20, "#66BB6A"), (60, "#FFD54F"), (120, "#FFA726"), (240, "#E040FB")]
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"}


# =====================================================================
# 共用工具
# =====================================================================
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
        s = str(val).replace(",", "").replace("+", "").strip()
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


def clean_broker_name(raw_name: str) -> str:
    s = str(raw_name).strip().replace(" ", "").replace(" ", "")
    m = re.match(r"^(.+?)(?:綜合)?證券(?:股份)?有限公司(.+?)(?:分公司)?$", s)
    if m:
        return f"{m.group(1).strip()}-{m.group(2).strip()}" if m.group(2).strip() else m.group(1).strip()
    s = re.sub(r"(?:綜合)?證券(?:股份)?有限公司$", "", s)
    return re.sub(r"(?:股份)?有限公司$", "", s).strip()


def _extract_code_name(item: dict) -> tuple[str, str]:
    code = next((str(item[k]).strip() for k in ("Code", "code", "證券商代號", "券商代號", "分公司代號") if item.get(k)), "")
    if not code:
        code = next((str(v).strip() for k, v in item.items() if v and ("code" in k.lower() or "代號" in k)), "")
    name = next((str(item[k]).strip() for k in ("Name", "name", "證券商名稱", "券商名稱", "分公司名稱") if item.get(k)), "")
    if not name:
        name = next((str(v).strip() for k, v in item.items() if v and ("name" in k.lower() or "名稱" in k)), "")
    return code, clean_broker_name(name)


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


# =====================================================================
# 全上市櫃股票目錄 ＋ 全台券商與 800+ 詳細分點清單
# =====================================================================
@st.cache_data(ttl=14400, show_spinner=False)
def fetch_tw_stock_directory() -> dict[str, dict]:
    directory: dict[str, dict] = {}
    for url, mkt, k_code, k_name, k_o, k_h, k_l, k_c, k_chg, k_vol in [
        ("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL", "TW", "Code", "Name", "OpeningPrice", "HighestPrice", "LowestPrice", "ClosingPrice", "Change", "TradeVolume"),
        ("https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes", "TWO", "SecuritiesCompanyCode", "CompanyName", "Open", "High", "Low", "Close", "Change", "TradingShares"),
    ]:
        for item in _fetch_json_safe(url, timeout=10):
            if not isinstance(item, dict):
                continue
            code = str(item.get(k_code, "")).strip()
            if not code:
                continue
            close_v, chg_v, vol_sh = safe_float(item.get(k_c)), safe_float(item.get(k_chg)), safe_float(item.get(k_vol))
            chg_pct = (chg_v / (close_v - chg_v)) * 100 if (close_v is not None and chg_v is not None and (close_v - chg_v) > 0) else None
            directory[code] = {
                "name": str(item.get(k_name, "")).strip(), "market": mkt, "date_str": parse_tw_date(item.get("Date", "")),
                "open": safe_float(item.get(k_o)), "high": safe_float(item.get(k_h)), "low": safe_float(item.get(k_l)),
                "close": close_v, "change": chg_v, "change_pct": chg_pct,
                "volume": vol_sh, "vol_lots": int(round(vol_sh / 1000.0)) if vol_sh is not None else None,
            }
    return directory


def resolve_stock_input(query: str, directory: dict[str, dict]) -> tuple[str, str, list[tuple[str, str]]]:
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
    cands = [(c, n) for _, _, c, n in matches[:30]]
    return (cands[0][0], cands[0][1], cands) if cands else ("", "", [])


def _fetch_fubon_native_brokers() -> tuple[list[dict], list[dict]]:
    """從富邦 zgb0.djhtm 內嵌字串擷取原生券商與詳細分點編碼（輔助備援）。"""
    firms, branches = [], []
    try:
        resp = requests.get("https://fubon-ebrokerdj.fbs.com.tw/z/zg/zgb/zgb0.djhtm", headers=HEADERS, timeout=12)
        resp.encoding = "cp950"
        if not resp.ok:
            return firms, branches
        text = resp.text
        for m in re.finditer(r"['\"]([0-9A-Fa-f]{16}|[0-9A-Za-z]{4}),([^!;,\"'<>\r\n]{2,18})(![^\"']+)['\"]", text):
            h_raw, h_name = m.group(1).strip(), clean_broker_name(m.group(2))
            h_disp = decode_fubon_code(h_raw).upper()
            if not (re.fullmatch(r"[0-9A-Z]{4}", h_disp) and re.search(r"[\u4e00-\u9fff]", h_name)):
                continue
            firms.append({"display_code": h_disp, "bhid": h_raw, "name": h_name})
            branches.append({"firm_code": h_disp, "display_code": h_disp, "param_code": h_raw, "name": h_name})
            for item in m.group(3).split("!"):
                if "," in item:
                    b_raw, b_name = item.split(",", 1)
                    b_disp, b_name = decode_fubon_code(b_raw.strip()).upper(), clean_broker_name(b_name)
                    if re.fullmatch(r"[0-9A-Z]{4}", b_disp) and re.search(r"[\u4e00-\u9fff]", b_name):
                        branches.append({"firm_code": h_disp, "display_code": b_disp, "param_code": b_raw.strip(), "name": b_name})
    except Exception:
        pass
    return firms, branches


@st.cache_data(ttl=86400, show_spinner=False)
def load_full_broker_directory_v4() -> tuple[list[dict], dict[str, list[dict]]]:
    """合併證交所官方總公司(brokerList) + 全台分公司(OpenData_BRK02) + 富邦原生分點清單。"""
    with ThreadPoolExecutor(max_workers=3) as ex:
        f_fubon = ex.submit(_fetch_fubon_native_brokers)
        f_heads = ex.submit(_fetch_json_safe, "https://openapi.twse.com.tw/v1/brokerService/brokerList")
        f_branches = ex.submit(_fetch_json_safe, "https://openapi.twse.com.tw/v1/opendata/OpenData_BRK02")
        fubon_firms, fubon_branches = f_fubon.result()
        raw_heads, raw_branches = f_heads.result(), f_branches.result()

    if not raw_heads:
        for row in _fetch_json_safe("https://www.twse.com.tw/rwd/zh/brokerService/brokerList?response=json"):
            if isinstance(row, list) and len(row) >= 2:
                raw_heads.append({"Code": row[0], "Name": row[1]})

    firms_by_code: dict[str, dict] = {}
    for item in raw_heads:
        if isinstance(item, dict):
            code, name = _extract_code_name(item)
            if len(code) == 4 and name:
                firms_by_code[code.upper()] = {"display_code": code.upper(), "bhid": code.upper(), "name": name}
    for code, name in FALLBACK_FIRMS:
        firms_by_code.setdefault(code.upper(), {"display_code": code.upper(), "bhid": code.upper(), "name": name})
    for ff in fubon_firms:
        fc = ff["display_code"]
        if fc in firms_by_code:
            firms_by_code[fc]["bhid"] = ff["bhid"]
        else:
            firms_by_code[fc] = ff

    firm_name_to_code = {v["name"].replace("臺", "台"): k for k, v in firms_by_code.items()}
    branches_by_firm: dict[str, dict[str, dict]] = {
        fc: {fc: {"display_code": fc, "param_code": encode_fubon_code(fc), "name": fobj["name"]}}
        for fc, fobj in firms_by_code.items()
    }

    def _assign(raw_code: str, param_code: str, bname: str, hint_firm: str = "") -> None:
        code_up = decode_fubon_code(raw_code).upper()
        if len(code_up) != 4 or not bname:
            return
        tf = hint_firm if (hint_firm and hint_firm in firms_by_code) else None
        if not tf:
            if code_up in firms_by_code:
                tf = code_up
            elif (code_up[:3] + "0") in firms_by_code:
                tf = code_up[:3] + "0"
            elif (code_up[:2] + "00") in firms_by_code:
                tf = code_up[:2] + "00"
            else:
                pfx = bname.split("-")[0].replace("臺", "台").strip()
                tf = firm_name_to_code.get(pfx) or next((fc for fn, fc in firm_name_to_code.items() if len(fn) >= 2 and (pfx.startswith(fn) or fn.startswith(pfx))), None)
        if not tf or tf not in branches_by_firm:
            return
        ftitle = firms_by_code[tf]["name"]
        disp_name = bname
        if code_up != tf and "-" not in disp_name and disp_name.replace("臺", "台").startswith(ftitle.replace("臺", "台")) and len(disp_name) > len(ftitle):
            disp_name = f"{ftitle}-{disp_name[len(ftitle):].lstrip('-')}"
        branches_by_firm[tf][code_up] = {"display_code": code_up, "param_code": param_code, "name": disp_name}

    for item in raw_branches:
        if isinstance(item, dict):
            rc, bn = _extract_code_name(item)
            if rc and bn:
                _assign(rc, encode_fubon_code(rc), bn)
    for fb in fubon_branches:
        _assign(fb["display_code"], fb["param_code"], fb["name"], fb.get("firm_code", ""))

    priority = ["1470", "1480", "1650", "8440", "1440", "1590", "8960", "9800", "9600", "9200", "9A00", "9100", "6160", "8840", "5920", "8880", "5850", "7000"]
    pmap = {c: i for i, c in enumerate(priority)}
    firm_list = sorted(firms_by_code.values(), key=lambda x: (pmap.get(x["display_code"], 999), x["display_code"]))
    sorted_branches = {
        fc: sorted(bdict.values(), key=lambda x: (0 if x["display_code"] == fc else 1, x["display_code"]))
        for fc, bdict in branches_by_firm.items()
    }
    return firm_list, sorted_branches


@st.cache_data(ttl=7200, show_spinner=False)
def get_recent_trading_dates(max_days: int = 55) -> list[date]:
    td_set: set[date] = set()
    today = date.today()
    for ticker in ("^TWII", "2330.TW"):
        try:
            hist = yf.Ticker(ticker).history(start=(today - timedelta(days=110)).strftime("%Y-%m-%d"), end=(today + timedelta(days=2)).strftime("%Y-%m-%d"))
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
# 分頁 A：分點籌碼看盤（日／週／月 K 線、分點抓取、副圖四加總、ECharts）
# =====================================================================
@st.cache_data(ttl=1800, show_spinner=False)
def fetch_twse_month_rows(stock_id: str, target_date: date) -> tuple[list[dict], str]:
    url = f"https://www.twse.com.tw/exchangeReport/STOCK_DAY?response=json&date={target_date.strftime('%Y%m01')}&stockNo={stock_id}"
    rows, stock_name = [], ""
    try:
        r = requests.get(url, headers=HEADERS, timeout=10)
        data = r.json() if r.ok else {}
        if data.get("stat") != "OK":
            return rows, stock_name
        m = re.search(rf"{re.escape(stock_id)}\s+(\S+)", str(data.get("title", "")))
        if m:
            stock_name = m.group(1).strip()
        for row in data.get("data", []):
            d_str, o, h, l, c, v = parse_tw_date(row[0]), safe_float(row[3]), safe_float(row[4]), safe_float(row[5]), safe_float(row[6]), safe_float(row[1])
            if d_str and None not in (o, h, l, c):
                rows.append({"Date": pd.Timestamp(d_str), "Open": o, "High": h, "Low": l, "Close": c, "Volume": v or 0.0})
    except Exception:
        pass
    return rows, stock_name


def compute_period_key(dt_series: pd.Series, freq: str) -> pd.Series:
    if freq == "W":
        return dt_series.dt.to_period("W-SUN").astype(str)
    if freq == "M":
        return dt_series.dt.to_period("M").astype(str)
    return dt_series.dt.strftime("%Y/%m/%d")


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_price_data(stock_id: str, start_date: date, end_date: date, freq: str = "D") -> tuple[pd.DataFrame, str]:
    directory = fetch_tw_stock_directory()
    info = directory.get(stock_id, {})
    stock_name = info.get("name", "")
    fetch_start = date(2000, 1, 1) if freq == "M" else (min(start_date - timedelta(days=2000), date(2010, 1, 1)) if freq == "W" else start_date - timedelta(days=420))
    fetch_end = end_date + timedelta(days=5)
    suffixes = (".TWO", ".TW") if info.get("market") == "TWO" else (".TW", ".TWO")

    df, used_suffix = pd.DataFrame(), ""
    for suffix in suffixes:
        try:
            raw = yf.Ticker(f"{stock_id}{suffix}").history(start=fetch_start.strftime("%Y-%m-%d"), end=fetch_end.strftime("%Y-%m-%d"), auto_adjust=True)
            if not raw.empty:
                df = raw.reset_index()
                df["Date"] = pd.to_datetime(df["Date"]).dt.tz_localize(None).dt.normalize()
                df = df[["Date", "Open", "High", "Low", "Close", "Volume"]].copy()
                used_suffix = suffix
                break
        except Exception:
            continue
    if df.empty:
        return pd.DataFrame(), stock_name

    patch_rows = []
    if used_suffix == ".TW":
        twse_rows, twse_name = fetch_twse_month_rows(stock_id, end_date)
        stock_name = stock_name or twse_name
        patch_rows.extend(twse_rows)
    if info.get("date_str") and None not in (info.get("open"), info.get("high"), info.get("low"), info.get("close")):
        patch_rows.append({"Date": pd.Timestamp(info["date_str"]), "Open": info["open"], "High": info["high"], "Low": info["low"], "Close": info["close"], "Volume": info.get("volume") or 0.0})
    if patch_rows:
        patch_df = pd.DataFrame(patch_rows)
        patch_df["Date"] = pd.to_datetime(patch_df["Date"]).dt.normalize()
        newer = patch_df[patch_df["Date"] > df["Date"].max()]
        if not newer.empty:
            df = pd.concat([df, newer], ignore_index=True)

    df = df.drop_duplicates(subset=["Date"], keep="last").sort_values("Date").reset_index(drop=True)
    df["period_key"] = compute_period_key(df["Date"], freq)
    if freq in ("W", "M"):
        df = df.groupby("period_key", sort=False, as_index=False).agg(Date=("Date", "last"), Open=("Open", "first"), High=("High", "max"), Low=("Low", "min"), Close=("Close", "last"), Volume=("Volume", "sum")).sort_values("Date").reset_index(drop=True)

    df["PrevClose"] = df["Close"].shift(1)
    df["Change"] = df["Close"] - df["PrevClose"]
    df["ChangePct"] = (df["Change"] / df["PrevClose"]) * 100
    df["VolLots"] = (df["Volume"] / 1000.0).round().astype(int)
    for p, _ in SMA_CONFIG:
        df[f"SMA{p}"] = df["Close"].rolling(p).mean()
        df[f"SMA{p}_dir"] = (df[f"SMA{p}"] >= df[f"SMA{p}"].shift(1)).astype(int)

    df = df[(df["Date"] >= pd.Timestamp(start_date)) & (df["Date"] <= pd.Timestamp(end_date))].copy().reset_index(drop=True)
    df["date_str"] = df["Date"].dt.strftime("%Y/%m/%d")
    wds = ["一", "二", "三", "四", "五", "六", "日"]
    df["weekday"] = df["Date"].dt.day_of_week.map(lambda i: wds[i])
    return df, stock_name


def _fetch_broker_chunk(stock_id: str, bhid: str, branch_param: str, start_d: date, end_d: date) -> tuple[list[dict], str]:
    url = f"https://fubon-ebrokerdj.fbs.com.tw/z/zc/zco/zco0/zco0.djhtm?A={stock_id}&BHID={bhid}&b={branch_param}&C=1&D={start_d.strftime('%Y-%m-%d')}&E={end_d.strftime('%Y-%m-%d')}&ver=V3"
    fallback_name = ""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=12)
        resp.encoding = "cp950"
        if not resp.ok:
            return [], fallback_name
    except requests.RequestException:
        return [], fallback_name
    soup = BeautifulSoup(resp.text, "html.parser")
    m = re.search(rf"([\u4e00-\u9fffA-Za-z0-9\-]+)\s*\({re.escape(stock_id)}\)", soup.get_text(" ", strip=True))
    if m:
        fallback_name = m.group(1).strip()
    rows = []
    for tr in soup.find_all("tr"):
        cols = [td.get_text(strip=True).replace(",", "") for td in tr.find_all("td")]
        if len(cols) >= 5 and ("/" in cols[0] or "-" in cols[0]):
            d_str = parse_tw_date(cols[0])
            if d_str:
                try:
                    rows.append({"date_str": d_str, "buy": int(cols[1]), "sell": int(cols[2]), "net": int(cols[4])})
                except ValueError:
                    continue
    return rows, fallback_name


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_broker_daily(stock_id: str, bhid: str, branch_param: str, branch_display_code: str, start_date: date, end_date: date) -> tuple[pd.DataFrame, str]:
    chunks, cur_end = [], end_date
    while cur_end >= start_date and len(chunks) < 5:
        cur_start = max(start_date, cur_end - timedelta(days=364))
        chunks.append((cur_start, cur_end))
        cur_end = cur_start - timedelta(days=1)

    bhid_clean = decode_fubon_code(bhid).upper()
    disp = branch_display_code.strip()
    bhid_cands = list(dict.fromkeys([bhid_clean, encode_fubon_code(bhid_clean)]))
    b_cands = list(dict.fromkeys(c for c in (branch_param, encode_fubon_code(disp.upper()), encode_fubon_code(disp[:3].upper() + disp[3:].lower()) if len(disp) == 4 else "", disp.upper()) if c))

    all_rows, fallback_name = [], ""
    used_pair = (bhid_cands[0], b_cands[0])
    for idx_c, (cs, ce) in enumerate(chunks):
        rows, fname = _fetch_broker_chunk(stock_id, used_pair[0], used_pair[1], cs, ce)
        fallback_name = fallback_name or fname
        if idx_c == 0 and not rows and (len(b_cands) > 1 or len(bhid_cands) > 1):
            found = False
            for bh_try in bhid_cands:
                for b_try in b_cands:
                    if (bh_try, b_try) == used_pair:
                        continue
                    r_try, f_try = _fetch_broker_chunk(stock_id, bh_try, b_try, cs, ce)
                    fallback_name = fallback_name or f_try
                    if r_try:
                        rows, used_pair, found = r_try, (bh_try, b_try), True
                        break
                    time.sleep(0.10)
                if found:
                    break
        all_rows.extend(rows)
        if len(chunks) > 1:
            time.sleep(0.12)
    return (pd.DataFrame(all_rows).drop_duplicates(subset=["date_str"]), fallback_name) if all_rows else (pd.DataFrame(columns=["date_str", "buy", "sell", "net"]), fallback_name)


def align_broker_to_price(price_df: pd.DataFrame, bdf: pd.DataFrame, freq: str) -> pd.DataFrame:
    if bdf.empty:
        out = price_df[["period_key", "date_str"]].copy()
        for col in ("buy", "sell", "net", "cum_net"):
            out[col] = 0
        return out
    tmp = bdf.copy()
    tmp["period_key"] = compute_period_key(pd.to_datetime(tmp["date_str"]), freq)
    agg = tmp.groupby("period_key", as_index=False)[["buy", "sell", "net"]].sum()
    merged = price_df[["period_key", "date_str"]].merge(agg, on="period_key", how="left").fillna(0)
    for col in ("buy", "sell", "net"):
        merged[col] = merged[col].astype(int)
    merged["cum_net"] = merged["net"].cumsum()
    return merged


def render_xq_chart(stock_id: str, stock_name: str, freq_label: str, price_df: pd.DataFrame, brokers_payload: list[dict]) -> None:
    records = []
    for _, r in price_df.iterrows():
        records.append({
            "date": r["date_str"], "wd": r["weekday"],
            "open": round(float(r["Open"]), 2), "high": round(float(r["High"]), 2),
            "low": round(float(r["Low"]), 2), "close": round(float(r["Close"]), 2),
            "prevClose": None if pd.isna(r["PrevClose"]) else round(float(r["PrevClose"]), 2),
            "change": None if pd.isna(r["Change"]) else round(float(r["Change"]), 2),
            "changePct": None if pd.isna(r["ChangePct"]) else round(float(r["ChangePct"]), 2),
            "vol": int(r["VolLots"]),
            "smas": {str(p): (None if pd.isna(r[f"SMA{p}"]) else round(float(r[f"SMA{p}"]), 2)) for p, _ in SMA_CONFIG},
            "smaDirs": {str(p): (1 if pd.isna(r[f"SMA{p}"]) else int(r[f"SMA{p}_dir"])) for p, _ in SMA_CONFIG},
        })
    data_json = json.dumps({
        "stockId": stock_id, "stockName": stock_name or stock_id, "freqLabel": freq_label,
        "records": records, "smas": [{"period": str(p), "color": c} for p, c in SMA_CONFIG], "brokers": brokers_payload,
    }, ensure_ascii=False)

    html_code = f"""<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8"/>
<script src="https://cdn.jsdelivr.net/npm/echarts@5.5.0/dist/echarts.min.js"></script>
<style>
  * {{ box-sizing:border-box; margin:0; padding:0; }}
  body {{ background:#000; color:#E8EAED; font-family:"Microsoft JhengHei",Consolas,monospace; overflow:hidden; user-select:none; }}
  .wrapper {{ width:100%; height:1042px; display:flex; flex-direction:column; background:#000; border:1px solid #3A3D45; }}
  .top-header {{ height:34px; background:#08090C; border-bottom:1px solid #2A2D35; padding:0 10px; display:flex; align-items:center; justify-content:space-between; font-size:14px; white-space:nowrap; overflow:hidden; }}
  .top-left {{ display:flex; align-items:center; gap:10px; }}
  .stock-title {{ color:#FFD54F; font-weight:700; font-size:15px; }}
  .tag-mode {{ color:#82B1FF; background:#132036; border:1px solid #2B4570; padding:1px 6px; border-radius:3px; font-size:12px; font-weight:700; }}
  .date-txt {{ color:#FFF; font-weight:700; }} .kv-lbl {{ color:#C5CAE9; margin-right:2px; }}
  .val-up {{ color:#FF4444; font-weight:700; }} .val-dn {{ color:#00E676; font-weight:700; }} .val-eq {{ color:#FFF; font-weight:700; }}
  .btn-toggle {{ background:#1E2430; color:#FFF; border:1px solid #5C667A; border-radius:3px; padding:3px 9px; font-size:12px; cursor:pointer; }}
  .sma-bar {{ height:25px; background:#000; border-bottom:1px solid #2B1A1A; padding:0 10px; display:flex; align-items:center; gap:14px; font-size:13px; font-weight:700; white-space:nowrap; overflow:hidden; }}
  .chart-area {{ position:relative; width:100%; height:980px; background:#000; }}
  #main-chart {{ width:100%; height:100%; }}
  .broker-strip {{ position:absolute; left:0; right:68px; height:24px; background:rgba(12,13,18,0.94); border-top:1px solid #7A2929; border-bottom:1px solid #2A2D35; padding:0 10px; display:flex; align-items:center; gap:12px; font-size:12.5px; pointer-events:none; z-index:5; white-space:nowrap; overflow:hidden; }}
  .broker-strip.sum-strip {{ border-top:1px solid #D4A017; background:rgba(24,19,8,0.95); }}
  .b-tag {{ color:#B0BEC5; }} .b-stat {{ color:#D0D4DC; }}
  .b-name {{ background:#191D26; border:1px solid #4A5162; color:#FFF; padding:1px 8px; font-weight:700; border-radius:2px; }}
  .b-name.sum-name {{ background:#2C230B; border:1px solid #D4A017; color:#FFD54F; }}
  #inquiry-box {{ position:absolute; top:22px; left:56%; width:240px; background:rgba(8,9,12,0.95); border:2px solid #9AA0A6; box-shadow:0 6px 22px rgba(0,0,0,0.85); z-index:20; font-size:12px; }}
  .inq-header {{ background:linear-gradient(180deg,#CFD6DF,#99A3B0); color:#111; font-weight:700; padding:3px 8px; display:flex; justify-content:space-between; align-items:center; cursor:move; }}
  .inq-close {{ background:#D32F2F; color:#FFF; border:none; width:18px; height:18px; line-height:16px; font-weight:700; cursor:pointer; border-radius:2px; }}
  .inq-body {{ padding:4px 8px 6px 8px; }}
  .inq-row {{ display:flex; justify-content:space-between; align-items:center; padding:1px 0; border-bottom:1px solid #1C1F26; }}
  .inq-row:last-child {{ border-bottom:none; }}
  .inq-lbl {{ color:#CFD8DC; }} .inq-val {{ color:#FFF; font-family:Consolas,monospace; font-weight:700; }}
  .inq-sep {{ height:1px; background:#454A54; margin:3px 0; }}
  .inq-broker-grp {{ border:1px solid #7A2929; background:rgba(30,12,12,0.35); padding:2px 5px; margin-top:3px; }}
  .inq-broker-grp.sum-grp {{ border:1px solid #D4A017; background:rgba(45,34,8,0.45); }}
  .inq-broker-title {{ color:#FFD54F; font-size:11px; font-weight:700; border-bottom:1px solid #3A2222; padding-bottom:1px; margin-bottom:1px; }}
</style></head><body>
<div class="wrapper">
  <div class="top-header"><div class="top-left" id="top-info"></div><button class="btn-toggle" id="toggle-inq-btn">隱藏 查價視窗</button></div>
  <div class="sma-bar" id="sma-bar"></div>
  <div class="chart-area">
    <div id="main-chart"></div>
    <div class="broker-strip" id="strip-0" style="top:304px;"></div>
    <div class="broker-strip" id="strip-1" style="top:460px;"></div>
    <div class="broker-strip" id="strip-2" style="top:616px;"></div>
    <div class="broker-strip sum-strip" id="strip-3" style="top:772px;"></div>
    <div id="inquiry-box"><div class="inq-header" id="inq-drag-handle"><span>查價</span><button class="inq-close" id="inq-close-btn">×</button></div><div class="inq-body" id="inq-body"></div></div>
  </div>
</div>
<script>
const P = {data_json}, records = P.records, brokers = P.brokers, smas = P.smas;
const dates = records.map(r => r.date), ohlc = records.map(r => [r.open, r.close, r.low, r.high]);
const fNum = (v, d=2) => (v===null||v===undefined||Number.isNaN(v)) ? "--" : Number(v).toFixed(d);
const fInt = v => (v===null||v===undefined||Number.isNaN(v)) ? "--" : Math.round(v).toLocaleString("en-US");
const fSInt = v => (v===null||v===undefined||Number.isNaN(v)) ? "--" : ((Math.round(v)>0?"+":"") + Math.round(v).toLocaleString("en-US"));
const pCls = (v, r) => (v===null||r===null||r===undefined) ? "val-eq" : (v>r ? "val-up" : (v<r ? "val-dn" : "val-eq"));
const arr = up => up ? '<span style="color:#FF4444;margin-left:2px;">↑</span>' : '<span style="color:#00E676;margin-left:2px;">↓</span>';
const kFmt = v => Math.abs(v)>=1000 ? (v/1000).toFixed(Math.abs(v)>=10000?0:1)+"K" : String(Math.round(v));

function updatePanels(idx) {{
  if (idx<0 || idx>=records.length) return;
  const r = records[idx], ref = r.prevClose;
  const cCls = r.change>0 ? "val-up" : (r.change<0 ? "val-dn" : "val-eq"), sg = r.change>0 ? "+" : "";
  const cTxt = r.change===null ? "--" : `${{sg}}${{fNum(r.change)}} (${{sg}}${{fNum(r.changePct)}}%)`;
  document.getElementById("top-info").innerHTML = `<span class="stock-title">${{P.stockName}}(${{P.stockId}})</span><span class="tag-mode">${{P.freqLabel}}</span><span class="date-txt">${{r.date}}</span><span><span class="kv-lbl">開</span><span class="${{pCls(r.open,ref)}}">${{fNum(r.open)}}</span></span><span><span class="kv-lbl">高</span><span class="${{pCls(r.high,ref)}}">${{fNum(r.high)}}</span></span><span><span class="kv-lbl">低</span><span class="${{pCls(r.low,ref)}}">${{fNum(r.low)}}</span></span><span><span class="kv-lbl">收</span><span class="${{pCls(r.close,ref)}}">${{fNum(r.close)}} 元</span></span><span><span class="kv-lbl">量</span><span class="val-eq">${{fInt(r.vol)}} 張</span></span><span class="${{cCls}}">${{cTxt}}</span>`;
  document.getElementById("sma-bar").innerHTML = smas.map(s => `<span style="color:${{s.color}}">SMA${{s.period}} ${{fNum(r.smas[s.period])}}${{r.smas[s.period]!==null?arr(r.smaDirs[s.period]===1):""}}</span>`).join("");
  brokers.forEach((b, i) => {{
    const n = b.net[idx], c = b.cum[idx], nCls = n>0?"val-up":(n<0?"val-dn":"val-eq"), a = n!==0?arr(n>0):"";
    document.getElementById(`strip-${{i}}`).innerHTML = `<span class="b-tag">${{b.isSum?"副圖四":"分點進出"}}</span><span class="b-tag">${{b.isSum?"合計加總":"追蹤券商"}}</span><span class="${{b.isSum?"b-name sum-name":"b-name"}}">${{b.name}}</span><span class="b-stat">買賣超 <span class="${{nCls}}">${{fInt(n)}}</span>${{a}} 張</span><span class="b-stat">累計買賣超 <span class="${{c>=0?"val-up":"val-dn"}}">${{fInt(c)}}</span>${{a}} 張</span>`;
  }});
  const smaRows = smas.map(s => `<div class="inq-row"><span class="inq-lbl" style="color:${{s.color}}">SMA${{s.period}}</span><span class="inq-val">${{fNum(r.smas[s.period])}}${{r.smas[s.period]!==null?arr(r.smaDirs[s.period]===1):""}}</span></div>`).join("");
  const bRows = brokers.map(b => {{
    const n = b.net[idx], c = b.cum[idx], nCls = n>0?"val-up":(n<0?"val-dn":"val-eq"), a = n!==0?arr(n>0):"";
    return `<div class="${{b.isSum?"inq-broker-grp sum-grp":"inq-broker-grp"}}"><div class="inq-broker-title">${{b.isSum?b.shortName:`${{b.shortName}}（${{b.code}}）`}}</div><div class="inq-row"><span class="inq-lbl">買賣超</span><span class="inq-val ${{nCls}}">${{fSInt(n)}} 張${{a}}</span></div><div class="inq-row"><span class="inq-lbl">累計買賣超</span><span class="inq-val ${{c>=0?"val-up":"val-dn"}}">${{fSInt(c)}} 張${{a}}</span></div></div>`;
  }}).join("");
  document.getElementById("inq-body").innerHTML = `<div class="inq-row"><span class="inq-lbl">時間</span><span class="inq-val">${{r.date}}(${{r.wd}})</span></div><div class="inq-row"><span class="inq-lbl">商品名稱</span><span class="inq-val" style="color:#FFD54F;">${{P.stockName}}</span></div><div class="inq-row"><span class="inq-lbl">開</span><span class="inq-val ${{pCls(r.open,ref)}}">${{fNum(r.open)}}</span></div><div class="inq-row"><span class="inq-lbl">高</span><span class="inq-val ${{pCls(r.high,ref)}}">${{fNum(r.high)}}</span></div><div class="inq-row"><span class="inq-lbl">低</span><span class="inq-val ${{pCls(r.low,ref)}}">${{fNum(r.low)}}</span></div><div class="inq-row"><span class="inq-lbl">收</span><span class="inq-val ${{pCls(r.close,ref)}}">${{fNum(r.close)}}</span></div><div class="inq-row"><span class="inq-lbl">漲跌</span><span class="inq-val ${{cCls}}">${{r.change===null?"--":sg+fNum(r.change)}}</span></div><div class="inq-row"><span class="inq-lbl">漲跌幅</span><span class="inq-val ${{cCls}}">${{r.changePct===null?"--":sg+fNum(r.changePct)+"%"}}</span></div><div class="inq-row"><span class="inq-lbl">成交量</span><span class="inq-val">${{fInt(r.vol)}} 張</span></div><div class="inq-sep"></div>${{smaRows}}${{bRows}}`;
}}

const chart = echarts.init(document.getElementById("main-chart"), null, {{ renderer:"canvas" }});
const series = [{{
  name:"K線", type:"candlestick", xAxisIndex:0, yAxisIndex:0, data:ohlc,
  itemStyle:{{ color:"#FF3B30", color0:"#00E676", borderColor:"#FF3B30", borderColor0:"#00E676" }},
  markPoint:{{ symbol:"none", label:{{ color:"#FFF", fontSize:12, fontWeight:"bold", backgroundColor:"rgba(0,0,0,0.65)", padding:[1,4] }},
    data:[{{ type:"max", valueDim:"highest", label:{{ position:"top", formatter:p=>p.value.toFixed(2) }} }}, {{ type:"min", valueDim:"lowest", label:{{ position:"bottom", formatter:p=>p.value.toFixed(2) }} }}] }}
}}];
smas.forEach(s => series.push({{ name:"SMA"+s.period, type:"line", xAxisIndex:0, yAxisIndex:0, data:records.map(r=>r.smas[s.period]), showSymbol:false, lineStyle:{{ color:s.color, width:1.15 }} }}));
brokers.forEach((b, i) => {{
  series.push({{ name:b.shortName+" 買賣超", type:"bar", xAxisIndex:i+1, yAxisIndex:1+i*2, barMaxWidth:8, data:b.net.map(v=>({{ value:v, itemStyle:{{ color:v>=0?"#FF3B30":"#00E676" }} }})), markLine:{{ silent:true, symbol:"none", lineStyle:{{ color:"#444854", type:"dashed", width:1 }}, label:{{ show:false }}, data:[{{ yAxis:0 }}] }} }});
  series.push({{ name:b.shortName+" 累計", type:"line", xAxisIndex:i+1, yAxisIndex:2+i*2, data:b.cum, showSymbol:false, lineStyle:{{ color:b.isSum?"#FFD54F":"#E8EAED", width:b.isSum?1.65:1.35 }} }});
}});
const yAxes = [{{ gridIndex:0, position:"right", scale:true, axisLabel:{{ color:"#FFF", fontSize:11.5, formatter:v=>v.toFixed(1) }}, splitLine:{{ lineStyle:{{ color:"#221A1A" }} }}, axisLine:{{ show:true, lineStyle:{{ color:"#444854" }} }} }}];
[1,2,3,4].forEach(g => {{
  yAxes.push({{ gridIndex:g, position:"right", scale:true, splitNumber:3, axisLabel:{{ color:g===4?"#FFD54F":"#CFD8DC", fontSize:11, formatter:kFmt }}, splitLine:{{ lineStyle:{{ color:g===4?"#262112":"#1B1D24" }} }}, axisLine:{{ show:true, lineStyle:{{ color:g===4?"#6E5A1E":"#444854" }} }} }});
  yAxes.push({{ gridIndex:g, position:"left", scale:true, show:false }});
}});
chart.setOption({{
  backgroundColor:"#000", animation:false,
  axisPointer:{{ link:[{{ xAxisIndex:"all" }}], lineStyle:{{ color:"#9AA0A6", width:1, type:"dashed" }}, crossStyle:{{ color:"#9AA0A6", width:1, type:"dashed" }} }},
  tooltip:{{ trigger:"axis", axisPointer:{{ type:"cross" }}, backgroundColor:"transparent", borderWidth:0, extraCssText:"display:none !important;", formatter:()=>"" }},
  grid:[{{ left:8, right:68, top:14, height:280 }}, {{ left:8, right:68, top:332, height:118 }}, {{ left:8, right:68, top:488, height:118 }}, {{ left:8, right:68, top:644, height:118 }}, {{ left:8, right:68, top:800, height:118 }}],
  xAxis:[0,1,2,3,4].map(idx => ({{ type:"category", gridIndex:idx, data:dates, boundaryGap:true, axisLine:{{ lineStyle:{{ color:"#444854" }} }}, axisTick:{{ show:idx===4 }}, axisLabel:{{ show:idx===4, color:"#CFD8DC", fontSize:11 }}, splitLine:{{ show:true, lineStyle:{{ color:"#1C1E24", width:1 }} }}, axisPointer:{{ label:{{ show:idx===4, backgroundColor:"#2962FF", color:"#FFF" }} }} }})),
  yAxis:yAxes,
  dataZoom:[{{ type:"inside", xAxisIndex:[0,1,2,3,4], start:0, end:100 }}, {{ type:"slider", xAxisIndex:[0,1,2,3,4], bottom:6, height:18, borderColor:"#333844", backgroundColor:"#0D0F14", fillerColor:"rgba(64,196,255,0.2)", textStyle:{{ color:"#CFD8DC", fontSize:10 }}, start:0, end:100 }}],
  series
}});
if (records.length>0) updatePanels(records.length-1);
chart.on("updateAxisPointer", e => {{ if (e.axesInfo && e.axesInfo.length>0 && typeof e.axesInfo[0].value==="number") updatePanels(e.axesInfo[0].value); }});
window.addEventListener("resize", () => chart.resize());
const inqBox = document.getElementById("inquiry-box"), tBtn = document.getElementById("toggle-inq-btn");
const setVis = v => {{ inqBox.style.display = v?"block":"none"; tBtn.textContent = v?"隱藏 查價視窗":"開啟 查價視窗"; }};
tBtn.addEventListener("click", () => setVis(inqBox.style.display==="none"));
document.getElementById("inq-close-btn").addEventListener("click", () => setVis(false));
let drag=false, ox=0, oy=0;
document.getElementById("inq-drag-handle").addEventListener("mousedown", e => {{ drag=true; ox=e.clientX-inqBox.offsetLeft; oy=e.clientY-inqBox.offsetTop; }});
document.addEventListener("mousemove", e => {{ if (!drag) return; const p=inqBox.parentElement; inqBox.style.left=Math.max(0,Math.min(e.clientX-ox,p.clientWidth-inqBox.offsetWidth))+"px"; inqBox.style.top=Math.max(0,Math.min(e.clientY-oy,p.clientHeight-inqBox.offsetHeight))+"px"; }});
document.addEventListener("mouseup", () => {{ drag=false; }});
</script></body></html>"""
    components.html(html_code, height=1052, scrolling=False)


# =====================================================================
# 分頁 B & C 共用抓取：全市場三大法人（單日快取）＋ 富邦分點排行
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
        for row in data["data"]:
            if len(row) > max(idx_f1, idx_f2, idx_it) and str(row[0]).strip():
                result[str(row[0]).strip()] = {
                    "name": str(row[1]).strip(), "market": "TW",
                    "foreign": int(round((safe_int(row[idx_f1]) + safe_int(row[idx_f2])) / 1000.0)),
                    "trust": int(round(safe_int(row[idx_it]) / 1000.0)),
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
            for row in tables[0]["data"]:
                if len(row) > idx_it and str(row[0]).strip():
                    f_sh = safe_int(row[idx_ft]) if (idx_ft is not None and len(row) > idx_ft) else (safe_int(row[idx_f1]) + safe_int(row[idx_f2]))
                    result[str(row[0]).strip()] = {"name": str(row[1]).strip(), "market": "TWO", "foreign": int(round(f_sh / 1000.0)), "trust": int(round(safe_int(row[idx_it]) / 1000.0))}
            if result:
                return result
    except Exception:
        pass
    try:
        roc_d = f"{d.year - 1911}/{d.month:02d}/{d.day:02d}"
        r = requests.get(f"https://www.tpex.org.tw/web/stock/3insti/daily_trade/3itrade_hedge_result.php?l=zh-tw&o=json&se=EW&t=D&d={roc_d}", headers=HEADERS, timeout=10)
        for row in (r.json().get("aaData", []) if r.ok else []):
            if len(row) > 13 and str(row[0]).strip():
                result[str(row[0]).strip()] = {"name": str(row[1]).strip(), "market": "TWO", "foreign": int(round(safe_int(row[10]) / 1000.0)), "trust": int(round(safe_int(row[13]) / 1000.0))}
    except Exception:
        pass
    return result


@st.cache_data(ttl=14400, show_spinner=False)
def fetch_insti_day_cached(d_iso: str) -> dict[str, dict]:
    d = date.fromisoformat(d_iso)
    with ThreadPoolExecutor(max_workers=2) as ex:
        tw, two = ex.submit(fetch_twse_t86_single, d).result(), ex.submit(fetch_tpex_insti_single, d).result()
    time.sleep(0.18)
    return {**tw, **two}


def load_insti_history(target_days: int) -> tuple[list[str], dict[str, dict[str, dict]]]:
    valid_dates, history = [], {}
    pb = st.progress(0.0, text=f"正在載入近 {target_days} 個交易日三大法人資料...")
    try:
        for d in get_recent_trading_dates(max_days=target_days + 12):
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
                result[parsed[0]] = {"name": parsed[1], "buy": int(round(safe_float(grp[1].get_text(strip=True)) or 0)), "sell": int(round(safe_float(grp[2].get_text(strip=True)) or 0)), "net": int(round(net_v))}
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


# =====================================================================
# 分頁 B（連買連賣）與 分頁 C（依照日期籌碼）計算與共用表格渲染
# =====================================================================
def compute_streak_results(valid_dates, history, source_type, metric_key, direction, min_days, market_filter, exclude_etf, min_vol_lots, min_lots, directory) -> pd.DataFrame:
    if not valid_dates:
        return pd.DataFrame()
    has_dir, results = len(directory) > 0, []
    for code, item in history[valid_dates[0]].items():
        d_info = directory.get(code, {})
        mkt = item.get("market") or d_info.get("market") or ""
        if not pass_common_filters(code, mkt, d_info, market_filter, exclude_etf, min_vol_lots, has_dir):
            continue
        daily_vals = [0 if history[d].get(code) is None else (history[d][code][metric_key] if source_type == "insti" else history[d][code]["net"]) for d in valid_dates]
        streak = 0
        for v in daily_vals:
            if (direction == "連買" and v > 0) or (direction == "連賣" and v < 0):
                streak += 1
            else:
                break
        if streak < min_days:
            continue
        cum_lots = sum(daily_vals[:streak])
        if cum_lots == 0 or abs(cum_lots) < min_lots:
            continue
        close_v = d_info.get("close")
        cum_amt = (cum_lots * close_v * 1000.0) if close_v is not None else None
        row = {
            "code": code, "name": d_info.get("name") or item.get("name") or "", "market": "上市" if mkt == "TW" else ("上櫃" if mkt == "TWO" else "-"),
            "close": close_v, "change_pct": d_info.get("change_pct"), "vol_lots": d_info.get("vol_lots"),
            "streak": streak, "is_max_streak": streak == len(valid_dates),
            "cum_lots": cum_lots, "abs_lots": abs(cum_lots), "cum_amount": cum_amt, "abs_amount": abs(cum_amt) if cum_amt is not None else -1.0,
        }
        for i, d_str in enumerate(valid_dates[:5]):
            row[d_str] = daily_vals[i]
        results.append(row)
    return pd.DataFrame(results)


def compute_date_chip_insti_results(valid_dates, history, metric_key, is_buy, market_filter, exclude_etf, min_vol_lots, min_lots, directory, require_latest_trust_nonzero=False) -> pd.DataFrame:
    if not valid_dates:
        return pd.DataFrame()
    all_codes = {}
    for d_str in valid_dates:
        for code, rec in history[d_str].items():
            all_codes.setdefault(code, rec)
    has_dir, n_days, results = len(directory) > 0, len(valid_dates), []

    for code, sample in all_codes.items():
        d_info = directory.get(code, {})
        mkt = sample.get("market") or d_info.get("market") or ""
        if not pass_common_filters(code, mkt, d_info, market_filter, exclude_etf, min_vol_lots, has_dir):
            continue
        f_vals = [history[d].get(code, {}).get("foreign", 0) for d in valid_dates]
        t_vals = [history[d].get(code, {}).get("trust", 0) for d in valid_dates]
        f_sum, t_sum = sum(f_vals), sum(t_vals)

        # 嚴格防呆：只要含投信，投信數值絕對不可為 0（買超必正、賣超必負）
        if metric_key in ("both", "trust"):
            if t_sum == 0 or (is_buy and t_sum <= 0) or ((not is_buy) and t_sum >= 0):
                continue
            if require_latest_trust_nonzero and (t_vals[0] == 0 or (is_buy and t_vals[0] <= 0) or ((not is_buy) and t_vals[0] >= 0)):
                continue

        if metric_key == "both":
            if (is_buy and not (f_sum > 0 and t_sum > 0)) or ((not is_buy) and not (f_sum < 0 and t_sum < 0)):
                continue
            f_days = sum(1 for v in f_vals if (v > 0 if is_buy else v < 0))
            t_days = sum(1 for v in t_vals if (v > 0 if is_buy else v < 0))
            if f_days <= 0 or t_days <= 0:
                continue
            cum_lots, daily_vals = f_sum + t_sum, [f + t for f, t in zip(f_vals, t_vals)]
            act_days = sum(1 for v in daily_vals if (v > 0 if is_buy else v < 0))
        elif metric_key == "foreign":
            if f_sum == 0 or (is_buy and f_sum <= 0) or ((not is_buy) and f_sum >= 0):
                continue
            cum_lots, daily_vals, t_days = f_sum, f_vals, 0
            f_days = act_days = sum(1 for v in f_vals if (v > 0 if is_buy else v < 0))
        else:
            t_days = sum(1 for v in t_vals if (v > 0 if is_buy else v < 0))
            if t_days <= 0:
                continue
            cum_lots, daily_vals, f_days, act_days = t_sum, t_vals, 0, t_days

        if cum_lots == 0 or abs(cum_lots) < min_lots:
            continue
        close_v = d_info.get("close")
        cum_amt = (cum_lots * close_v * 1000.0) if close_v is not None else None
        row = {
            "code": code, "name": d_info.get("name") or sample.get("name") or "", "market": "上市" if mkt == "TW" else ("上櫃" if mkt == "TWO" else "-"),
            "close": close_v, "change_pct": d_info.get("change_pct"), "vol_lots": d_info.get("vol_lots"),
            "n_days": n_days, "days_metric": act_days, "foreign_sum": f_sum, "foreign_days": f_days, "trust_sum": t_sum, "trust_days": t_days,
            "cum_lots": cum_lots, "abs_lots": abs(cum_lots), "cum_amount": cum_amt, "abs_amount": abs(cum_amt) if cum_amt is not None else -1.0,
        }
        for i, d_str in enumerate(valid_dates[:5]):
            row[d_str] = daily_vals[i]
        results.append(row)
    return pd.DataFrame(results)


def compute_date_chip_broker_results(broker_map, is_buy, market_filter, exclude_etf, min_vol_lots, min_lots, directory) -> pd.DataFrame:
    has_dir, results = len(directory) > 0, []
    for code, item in broker_map.items():
        d_info = directory.get(code, {})
        mkt = d_info.get("market") or ""
        if not pass_common_filters(code, mkt, d_info, market_filter, exclude_etf, min_vol_lots, has_dir):
            continue
        net_lots = item["net"]
        if net_lots == 0 or (is_buy and net_lots <= 0) or ((not is_buy) and net_lots >= 0) or abs(net_lots) < min_lots:
            continue
        close_v = d_info.get("close")
        cum_amt = (net_lots * close_v * 1000.0) if close_v is not None else None
        results.append({
            "code": code, "name": d_info.get("name") or item.get("name") or "", "market": "上市" if mkt == "TW" else ("上櫃" if mkt == "TWO" else "-"),
            "close": close_v, "change_pct": d_info.get("change_pct"), "vol_lots": d_info.get("vol_lots"),
            "buy_lots": item["buy"], "sell_lots": item["sell"], "cum_lots": net_lots, "abs_lots": abs(net_lots),
            "cum_amount": cum_amt, "abs_amount": abs(cum_amt) if cum_amt is not None else -1.0,
        })
    return pd.DataFrame(results)


def render_scan_table(df: pd.DataFrame, mode: str, source_type: str, metric_key: str, is_buy: bool, valid_dates: list[str], period_n: int = 10) -> None:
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
            f'<td>{close_str}</td><td class="{pct_cls}">{pct_str}</td><td>{vol_str}</td>{extra_tds}'
            f'<td class="{"num-up" if cl > 0 else ("num-dn" if cl < 0 else "num-eq")}">{cl:+,}</td>'
            f'<td class="{ca_cls}">{format_twd_amount(ca)}</td>{day_tds}</tr>'
        )

    th_days = "".join(f"<th>{d[5:]}</th>" for d in disp_dates)
    st.markdown(
        f'<div class="scan-table-wrap"><table class="scan-table"><thead><tr>'
        f'<th class="left">股票（點擊開新分頁看圖）</th><th class="center">市場</th><th>最新收盤</th><th>漲跌幅</th><th>成交量(張)</th>'
        f'{extra_ths}<th>{lots_hdr}</th><th>累計金額(估)</th>{th_days}</tr></thead>'
        f'<tbody>{"".join(rows_html)}</tbody></table></div>',
        unsafe_allow_html=True,
    )


# =====================================================================
# 初始化與側邊欄控制
# =====================================================================
qp_stock = st.query_params.get("stock", "").strip()
if "init_done" not in st.session_state:
    st.session_state["init_done"] = True
    st.session_state["page_mode"] = "分點籌碼看盤"
    st.session_state["chart_stock_id"] = qp_stock if qp_stock else "3090"
    st.session_state["chart_freq_label"] = "還原日線"
    st.session_state["chart_range_preset"] = "近 6 個月"


def on_freq_change() -> None:
    fl = st.session_state.get("chart_freq_label", "還原日線")
    st.session_state["chart_range_preset"] = "近 6 個月" if fl == "還原日線" else ("近 2 年" if fl == "還原週線" else "近 5 年")


def render_broker_selector(slot_num: int, firms: list[dict], branches_by_firm: dict[str, list[dict]], default_firm_code: str) -> dict:
    firm_labels = [f"{f['display_code']} {f['name']}" for f in firms]
    def_idx = next((i for i, f in enumerate(firms) if f["display_code"] == default_firm_code), 0)
    fkey = f"slot_{slot_num}_firm_v4"
    cur_label = st.session_state.get(fkey, firm_labels[def_idx])
    cur_firm = firms[firm_labels.index(cur_label) if cur_label in firm_labels else def_idx]
    cur_cnt = len(branches_by_firm.get(cur_firm["display_code"], []))

    st.markdown(f'<div class="subplot-label">副圖 {slot_num} 分點<span class="subplot-cnt">（{html_lib.escape(cur_firm["name"])}：共 {cur_cnt} 個據點）</span></div>', unsafe_allow_html=True)
    sel_firm = st.selectbox(f"副圖{slot_num}券商", firm_labels, index=def_idx, key=fkey, label_visibility="collapsed")
    firm_obj = firms[firm_labels.index(sel_firm)]
    branches = branches_by_firm.get(firm_obj["display_code"], [{"display_code": firm_obj["display_code"], "param_code": encode_fubon_code(firm_obj["display_code"]), "name": firm_obj["name"]}])
    b_labels = [f"{b['display_code']} {b['name']}" for b in branches]
    sel_branch = st.selectbox(f"副圖{slot_num}分點", b_labels, index=0, key=f"slot_{slot_num}_br_v4_{firm_obj['display_code']}", label_visibility="collapsed")
    b_obj = branches[b_labels.index(sel_branch)]
    return {"bhid": firm_obj["bhid"], "param_code": b_obj["param_code"], "display_code": b_obj["display_code"], "name": b_obj["name"]}


with st.sidebar:
    st.markdown("### 功能分頁")
    page_mode = st.radio("選擇功能", ["分點籌碼看盤", "連買連賣選股", "依照日期籌碼"], key="page_mode", label_visibility="collapsed")
    st.markdown("---")

    if page_mode == "分點籌碼看盤":
        st.markdown("#### 籌碼看盤設定")
        directory = fetch_tw_stock_directory()
        raw_q = st.text_input("股票代號或股名", key="chart_stock_id", placeholder="輸入代號或股名（如 3090、日電貿）").strip()
        resolved_code, resolved_name, cands = resolve_stock_input(raw_q, directory)
        if len(cands) > 1:
            clabels = [f"{c} {n}" for c, n in cands]
            resolved_code, resolved_name = cands[clabels.index(st.selectbox("找到多筆股票，請選擇", clabels, index=0))]
        stock_id = resolved_code
        if stock_id:
            st.markdown(f'<div class="resolved-chip">查詢標的：{html_lib.escape(f"{stock_id} {resolved_name}".strip())}</div>', unsafe_allow_html=True)

        freq_choice = st.radio("主圖週期", list(FREQ_OPTIONS.keys()), key="chart_freq_label", horizontal=True, on_change=on_freq_change)
        freq_code, freq_title = FREQ_OPTIONS[freq_choice]

        today = date.today()
        preset = st.selectbox("統計區間", RANGE_PRESETS, key="chart_range_preset")
        days_map = {"近 3 個月": 90, "近 6 個月": 180, "近 1 年": 365, "近 2 年": 730, "近 3 年": 1095, "近 5 年": 1825}
        if preset in days_map:
            start_date, end_date = today - timedelta(days=days_map[preset]), today
        else:
            start_date = st.date_input("起始日期", value=today - timedelta(days=180))
            end_date = st.date_input("結束日期", value=today)

        st.markdown("---")
        st.markdown("#### 追蹤分點設定（全券商詳細分點）")
        all_firms, branches_by_firm = load_full_broker_directory_v4()
        total_br = sum(len(v) for v in branches_by_firm.values())
        st.markdown(f'<div class="broker-meta">已載入全台 {len(all_firms)} 家券商、共 {total_br} 個分點據點（下拉可打字搜尋）</div>', unsafe_allow_html=True)

        b1_sel = render_broker_selector(1, all_firms, branches_by_firm, "1470")
        b2_sel = render_broker_selector(2, all_firms, branches_by_firm, "1480")
        b3_sel = render_broker_selector(3, all_firms, branches_by_firm, "1650")
        st.markdown('<div class="sum-hint">副圖四：自動將【副圖 1 + 副圖 2 + 副圖 3】買賣超與累計走勢加總呈現</div>', unsafe_allow_html=True)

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
        dc_period_n = st.selectbox("統計區間（交易日）", [5, 10, 20, 40], index=1, format_func=lambda x: f"近 {x} 日")
        dc_source_map = DATE_CHIP_BUY_SOURCES if dc_direction == "近 N 日買超" else DATE_CHIP_SELL_SOURCES
        dc_source_label = st.selectbox("追蹤對象", list(dc_source_map.keys()), index=0)
        dc_req_latest_trust = False
        if dc_source_map[dc_source_label][1] in ("both", "trust"):
            dc_req_latest_trust = st.checkbox(f"最新交易日投信也不可為 0（當日須{'買超' if dc_direction == '近 N 日買超' else '賣超'}）", value=False)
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

    with st.spinner(f"正在抓取 {stock_id} {resolved_name}（{freq_title}）與三大分點籌碼..."):
        price_df, stock_name = fetch_price_data(stock_id, start_date, end_date, freq=freq_code)
        if price_df.empty:
            st.error(f"找不到股票 `{stock_id}` 在此區間的行情資料，請確認代號或調整統計區間。")
            st.stop()

        brokers_payload, aligned_tables = [], []
        sum_net = pd.Series(0, index=price_df.index, dtype="int64")
        for idx_b, b_sel in enumerate([b1_sel, b2_sel, b3_sel], start=1):
            bdf, fb_name = fetch_broker_daily(stock_id, b_sel["bhid"], b_sel["param_code"], b_sel["display_code"], start_date, end_date)
            stock_name = stock_name or fb_name
            merged = align_broker_to_price(price_df, bdf, freq=freq_code)
            sum_net = sum_net + merged["net"].values
            brokers_payload.append({"name": f"{b_sel['name']} ({b_sel['display_code']})", "shortName": b_sel["name"], "code": b_sel["display_code"], "net": merged["net"].tolist(), "cum": merged["cum_net"].tolist(), "isSum": False})
            aligned_tables.append((f"副圖{idx_b}_{b_sel['name']}", merged))
            time.sleep(0.18)

        sum_cum = sum_net.cumsum()
        brokers_payload.append({
            "name": f"副圖1~3加總（{b1_sel['name']} + {b2_sel['name']} + {b3_sel['name']}）",
            "shortName": "副圖1~3加總", "code": "SUM",
            "net": sum_net.astype(int).tolist(), "cum": sum_cum.astype(int).tolist(), "isSum": True,
        })

    render_xq_chart(stock_id, stock_name or resolved_name, freq_title, price_df, brokers_payload)

    with st.expander(f"查看{freq_title}行情與分點籌碼明細表（含副圖1~3加總，由新到舊）"):
        table = price_df[["date_str", "Open", "High", "Low", "Close", "VolLots"]].rename(columns={"date_str": "日期", "Open": "開", "High": "高", "Low": "低", "Close": "收", "VolLots": "量(張)"})
        for col in ("開", "高", "低", "收"):
            table[col] = table[col].round(2)
        for lk, mdf in aligned_tables:
            table[f"{lk}_買賣超"], table[f"{lk}_累計"] = mdf["net"].values, mdf["cum_net"].values
        table["副圖1~3合計_買賣超"], table["副圖1~3合計_累計"] = sum_net.astype(int).values, sum_cum.astype(int).values
        st.dataframe(table.iloc[::-1], width="stretch", hide_index=True)

elif page_mode == "連買連賣選股":
    source_type, metric_key = SCAN_SOURCES[scan_source_label]
    fetch_days = 12 if min_days >= 8 else 10
    directory = fetch_tw_stock_directory()
    valid_dates, history = load_insti_history(fetch_days) if source_type == "insti" else load_broker_rank_history(metric_key, fetch_days)
    if not valid_dates:
        st.error("暫時無法取得籌碼資料，請稍後按左側「清除快取並重新抓取」再試一次。")
        st.stop()

    res_df = compute_streak_results(valid_dates, history, source_type, metric_key, direction, min_days, market_filter, exclude_etf, int(min_vol_lots), int(min_lots), directory)
    st.markdown(f'<div class="scan-summary"><b>【{scan_source_label}】{direction} {min_days} 天以上</b>｜基準日：<b>{valid_dates[0]}</b>｜門檻：日量 ≥ <b>{int(min_vol_lots):,} 張</b>、累計 ≥ <b>{int(min_lots):,} 張</b>｜符合：<b>{len(res_df)} 檔</b><br><span style="color:#9AA0A6;font-size:12.5px;">累計金額以最新收盤價估算；點擊股票名稱將開新分頁進入分點籌碼看盤。</span></div>', unsafe_allow_html=True)
    if res_df.empty:
        st.warning("目前條件下沒有符合的股票，可試著調低連續天數、日成交量或累計張數。")
        st.stop()

    c1, c2, c3 = st.columns([2, 2, 1])
    kw = c1.text_input("快速篩選（輸入代號或股名）", value="", placeholder="例如 2330 或 台積電").strip()
    sort_opt = c2.selectbox("排序方式", ["累計金額（由大到小）", "累計張數（由大到小）", "連續天數（由多到少）", "日成交量（由大到小）", "漲跌幅（由高到低）", "最新收盤價（由高到低）", "股票代號（由小到大）"], index=0)
    filtered = res_df[res_df["code"].str.contains(kw, case=False, na=False) | res_df["name"].str.contains(kw, case=False, na=False)] if kw else res_df.copy()
    sort_map = {
        "累計金額（由大到小）": (["abs_amount", "abs_lots"], [False, False]), "累計張數（由大到小）": (["abs_lots", "streak"], [False, False]),
        "連續天數（由多到少）": (["streak", "abs_amount"], [False, False]), "日成交量（由大到小）": (["vol_lots"], [False]),
        "漲跌幅（由高到低）": (["change_pct"], [False]), "最新收盤價（由高到低）": (["close"], [False]), "股票代號（由小到大）": (["code"], [True]),
    }
    filtered = filtered.sort_values(*sort_map[sort_opt], na_position="last")
    with c3:
        st.markdown("<div style='height:28px;'></div>", unsafe_allow_html=True)
        exp = filtered.copy()
        exp["累計金額(萬元)"] = (exp["cum_amount"] / 1e4).round(1)
        cols = ["code", "name", "market", "close", "change_pct", "vol_lots", "streak", "cum_lots", "累計金額(萬元)"] + [d for d in valid_dates[:5] if d in exp.columns]
        st.download_button("匯出 CSV", exp[cols].to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig"), f"連買連賣_{direction}{min_days}天_{valid_dates[0].replace('/', '')}.csv", "text/csv", width="stretch")

    render_scan_table(filtered, "streak", source_type, metric_key, direction == "連買", valid_dates)

else:
    dc_source_map = DATE_CHIP_BUY_SOURCES if dc_direction == "近 N 日買超" else DATE_CHIP_SELL_SOURCES
    source_type, metric_key = dc_source_map[dc_source_label]
    is_buy = dc_direction == "近 N 日買超"
    directory = fetch_tw_stock_directory()

    if source_type == "insti":
        valid_dates, history = load_insti_history(dc_period_n)
        if not valid_dates:
            st.error("暫時無法取得三大法人資料，請稍後重試。")
            st.stop()
        res_df = compute_date_chip_insti_results(valid_dates, history, metric_key, is_buy, dc_market_filter, dc_exclude_etf, int(dc_min_vol_lots), int(dc_min_lots), directory, dc_req_latest_trust)
        range_lbl = f"統計區間：<b>{valid_dates[-1]} ～ {valid_dates[0]}</b>（共 {len(valid_dates)} 交易日）"
    else:
        td_list = get_recent_trading_dates(max_days=dc_period_n + 5)
        broker_map, start_d, end_d = {}, td_list[min(dc_period_n - 1, len(td_list) - 1)], td_list[0]
        for idx_try in range(min(3, len(td_list))):
            ce, cs = td_list[idx_try], td_list[min(idx_try + dc_period_n - 1, len(td_list) - 1)]
            with st.spinner(f"正在查詢【{dc_source_label}】近 {dc_period_n} 日區間買賣超排行..."):
                bmap, _ = fetch_fubon_broker_rank_range(metric_key, cs.isoformat(), ce.isoformat(), check_exact_date=False)
            if bmap:
                broker_map, start_d, end_d = bmap, cs, ce
                break
        if not broker_map:
            st.error("暫時無法取得富邦分點區間資料，請稍後再試。")
            st.stop()
        valid_dates = [end_d.strftime("%Y/%m/%d"), start_d.strftime("%Y/%m/%d")]
        res_df = compute_date_chip_broker_results(broker_map, is_buy, dc_market_filter, dc_exclude_etf, int(dc_min_vol_lots), int(dc_min_lots), directory)
        range_lbl = f"統計區間：<b>{start_d.strftime('%Y/%m/%d')} ～ {end_d.strftime('%Y/%m/%d')}</b>（近 {dc_period_n} 交易日）"

    act_w = "買超" if is_buy else "賣超"
    trust_badge = f"｜<span style='color:#FFD54F;'>已鎖定：投信嚴格不為 0（買超必正、賣超必負{'，且最新日同向不為 0' if dc_req_latest_trust else ''}）</span>" if (source_type == "insti" and metric_key in ("both", "trust")) else ""
    st.markdown(f'<div class="scan-summary"><b>【依照日期籌碼】{dc_source_label}｜近 {dc_period_n} 日{act_w}</b>｜{range_lbl}｜門檻：日量 ≥ <b>{int(dc_min_vol_lots):,} 張</b>、累計 ≥ <b>{int(dc_min_lots):,} 張</b>｜符合：<b>{len(res_df)} 檔</b>{trust_badge}<br><span style="color:#9AA0A6;font-size:12.5px;">累計金額以最新收盤價估算；點擊股票名稱將開新分頁進入分點籌碼看盤。</span></div>', unsafe_allow_html=True)
    if res_df.empty:
        st.warning("目前條件下沒有符合的股票，可試著調低最低日成交量或累計張數。")
        st.stop()

    c1, c2, c3 = st.columns([2, 2, 1])
    kw = c1.text_input("快速篩選（輸入代號或股名）", value="", placeholder="例如 2330 或 台積電").strip()
    sort_opt = c2.selectbox("排序方式", ["累計金額（由大到小）", "累計張數（由大到小）", "日成交量（由大到小）", "漲跌幅（由高到低）", "最新收盤價（由高到低）", "股票代號（由小到大）"], index=0)
    filtered = res_df[res_df["code"].str.contains(kw, case=False, na=False) | res_df["name"].str.contains(kw, case=False, na=False)] if kw else res_df.copy()
    sort_map = {
        "累計金額（由大到小）": (["abs_amount", "abs_lots"], [False, False]), "累計張數（由大到小）": (["abs_lots", "abs_amount"], [False, False]),
        "日成交量（由大到小）": (["vol_lots"], [False]), "漲跌幅（由高到低）": (["change_pct"], [False]),
        "最新收盤價（由高到低）": (["close"], [False]), "股票代號（由小到大）": (["code"], [True]),
    }
    filtered = filtered.sort_values(*sort_map[sort_opt], na_position="last")
    with c3:
        st.markdown("<div style='height:28px;'></div>", unsafe_allow_html=True)
        exp = filtered.copy()
        exp["累計金額(萬元)"] = (exp["cum_amount"] / 1e4).round(1)
        cols = ["code", "name", "market", "close", "change_pct", "vol_lots", "cum_lots", "累計金額(萬元)"] + [c for c in ("foreign_sum", "trust_sum", "buy_lots", "sell_lots") if c in exp.columns and exp[c].notna().any()] + [d for d in valid_dates[:5] if d in exp.columns]
        st.download_button("匯出 CSV", exp[cols].to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig"), f"依照日期籌碼_近{dc_period_n}日{act_w}_{valid_dates[0].replace('/', '')}.csv", "text/csv", width="stretch")

    render_scan_table(filtered, "date_chip", source_type, metric_key, is_buy, valid_dates, dc_period_n)
