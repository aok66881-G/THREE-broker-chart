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

import app1
import app2
import app3
import app4
import app5
import app6
import app7
import common

common.apply_dark_theme()

# 修正深色主題下系統提示框(st.warning / st.error / st.info)反白難辨識的問題
st.markdown(
    """
    <style>
    [data-testid="stAlert"] {
        background-color: #131B29 !important;
        color: #E8EAED !important;
        border: 1px solid #354764 !important;
    }
    [data-testid="stAlert"] p,
    [data-testid="stAlert"] span {
        color: #E8EAED !important;
    }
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
PAGE_OPTIONS = [
    "分點籌碼看盤",
    "連買連賣選股",
    "依照日期籌碼",
    "三大法人統計",
    "蘭弦大盤",
    "第四副圖三週期選股",
    "週集保大戶看盤",
    "週集保大戶選股",
]


def clean_broker_name(raw_name: str) -> str:
    s = str(raw_name).strip().replace(" ", "").replace("\u3000", "")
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
            matches.append(
                (0 if (name.upper().startswith(q_up) or code.upper().startswith(q_up)) else 1, len(name), code, name)
            )
    matches.sort()
    cands = [(c, n) for _, _, c, n in matches[:30]]
    return (cands[0][0], cands[0][1], cands) if cands else ("", "", [])


def _fetch_fubon_native_brokers() -> tuple[list[dict], list[dict]]:
    firms, branches = [], []
    try:
        resp = requests.get("https://fubon-ebrokerdj.fbs.com.tw/z/zg/zgb/zgb0.djhtm", headers=common.HEADERS, timeout=12)
        resp.encoding = "cp950"
        if not resp.ok:
            return firms, branches
        for m in re.finditer(r"['\"]([0-9A-Fa-f]{16}|[0-9A-Za-z]{4}),([^!;,\"'<>\r\n]{2,18})(![^\"']+)['\"]", resp.text):
            h_raw, h_name = m.group(1).strip(), clean_broker_name(m.group(2))
            h_disp = common.decode_fubon_code(h_raw).upper()
            if not (re.fullmatch(r"[0-9A-Z]{4}", h_disp) and re.search(r"[\u4e00-\u9fff]", h_name)):
                continue
            firms.append({"display_code": h_disp, "bhid": h_raw, "name": h_name})
            branches.append({"firm_code": h_disp, "display_code": h_disp, "param_code": h_raw, "name": h_name})
            for item in m.group(3).split("!"):
                if "," in item:
                    b_raw, b_name = item.split(",", 1)
                    b_disp, b_name = common.decode_fubon_code(b_raw.strip()).upper(), clean_broker_name(b_name)
                    if re.fullmatch(r"[0-9A-Z]{4}", b_disp) and re.search(r"[\u4e00-\u9fff]", b_name):
                        branches.append(
                            {"firm_code": h_disp, "display_code": b_disp, "param_code": b_raw.strip(), "name": b_name}
                        )
    except Exception:
        pass
    return firms, branches


@st.cache_data(ttl=86400, show_spinner=False)
def load_full_broker_directory() -> tuple[list[dict], dict[str, list[dict]]]:
    """合併證交所總公司(brokerList) + 全台分公司(OpenData_BRK02) + 富邦原生分點清單。"""
    with ThreadPoolExecutor(max_workers=3) as ex:
        f_fubon = ex.submit(_fetch_fubon_native_brokers)
        f_heads = ex.submit(common.fetch_json_safe, "https://openapi.twse.com.tw/v1/brokerService/brokerList")
        f_branches = ex.submit(common.fetch_json_safe, "https://openapi.twse.com.tw/v1/opendata/OpenData_BRK02")
        fubon_firms, fubon_branches = f_fubon.result()
        raw_heads, raw_branches = f_heads.result(), f_branches.result()

    if not raw_heads:
        for row in common.fetch_json_safe("https://www.twse.com.tw/rwd/zh/brokerService/brokerList?response=json"):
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
        fc: {fc: {"display_code": fc, "param_code": common.encode_fubon_code(fc), "name": fobj["name"]}}
        for fc, fobj in firms_by_code.items()
    }

    def _assign(raw_code: str, param_code: str, bname: str, hint_firm: str = "") -> None:
        code_up = common.decode_fubon_code(raw_code).upper()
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
                tf = firm_name_to_code.get(pfx) or next(
                    (
                        fc
                        for fn, fc in firm_name_to_code.items()
                        if len(fn) >= 2 and (pfx.startswith(fn) or fn.startswith(pfx))
                    ),
                    None,
                )
        if not tf or tf not in branches_by_firm:
            return
        ftitle = firms_by_code[tf]["name"]
        disp_name = bname
        if (
            code_up != tf
            and "-" not in disp_name
            and disp_name.replace("臺", "台").startswith(ftitle.replace("臺", "台"))
            and len(disp_name) > len(ftitle)
        ):
            disp_name = f"{ftitle}-{disp_name[len(ftitle):].lstrip('-')}"
        branches_by_firm[tf][code_up] = {"display_code": code_up, "param_code": param_code, "name": disp_name}

    for item in raw_branches:
        if isinstance(item, dict):
            rc, bn = _extract_code_name(item)
            if rc and bn:
                _assign(rc, common.encode_fubon_code(rc), bn)
    for fb in fubon_branches:
        _assign(fb["display_code"], fb["param_code"], fb["name"], fb.get("firm_code", ""))

    priority = [
        "1470", "1480", "1650", "8440", "1440", "1590", "8960", "9800", "9600",
        "9200", "9A00", "9100", "6160", "8840", "5920", "8880", "5850", "7000",
    ]
    pmap = {c: i for i, c in enumerate(priority)}
    firm_list = sorted(firms_by_code.values(), key=lambda x: (pmap.get(x["display_code"], 999), x["display_code"]))
    sorted_branches = {
        fc: sorted(bdict.values(), key=lambda x: (0 if x["display_code"] == fc else 1, x["display_code"]))
        for fc, bdict in branches_by_firm.items()
    }
    return firm_list, sorted_branches


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_twse_month_rows(stock_id: str, target_date: date) -> tuple[list[dict], str]:
    url = f"https://www.twse.com.tw/exchangeReport/STOCK_DAY?response=json&date={target_date.strftime('%Y%m01')}&stockNo={stock_id}"
    rows, stock_name = [], ""
    try:
        r = requests.get(url, headers=common.HEADERS, timeout=10)
        data = r.json() if r.ok else {}
        if data.get("stat") != "OK":
            return rows, stock_name
        m = re.search(rf"{re.escape(stock_id)}\s+(\S+)", str(data.get("title", "")))
        if m:
            stock_name = m.group(1).strip()
        for row in data.get("data", []):
            d_str = common.parse_tw_date(row[0])
            o, h, l, c, v = (
                common.safe_float(row[3]),
                common.safe_float(row[4]),
                common.safe_float(row[5]),
                common.safe_float(row[6]),
                common.safe_float(row[1]),
            )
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
    directory = common.fetch_tw_stock_directory()
    info = directory.get(stock_id, {})
    stock_name = info.get("name", "")
    fetch_start = (
        date(2000, 1, 1)
        if freq == "M"
        else (min(start_date - timedelta(days=2000), date(2010, 1, 1)) if freq == "W" else start_date - timedelta(days=420))
    )
    fetch_end = end_date + timedelta(days=5)
    suffixes = (".TWO", ".TW") if info.get("market") == "TWO" else (".TW", ".TWO")

    df, used_suffix = pd.DataFrame(), ""
    for suffix in suffixes:
        try:
            raw = yf.Ticker(f"{stock_id}{suffix}").history(
                start=fetch_start.strftime("%Y-%m-%d"),
                end=fetch_end.strftime("%Y-%m-%d"),
                auto_adjust=True,
            )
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
        patch_df = pd.DataFrame(patch_rows)
        patch_df["Date"] = pd.to_datetime(patch_df["Date"]).dt.normalize()
        newer = patch_df[patch_df["Date"] > df["Date"].max()]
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
    for p, _ in SMA_CONFIG:
        df[f"SMA{p}"] = df["Close"].rolling(p).mean()
        df[f"SMA{p}_dir"] = (df[f"SMA{p}"] >= df[f"SMA{p}"].shift(1)).astype(int)

    df = df[(df["Date"] >= pd.Timestamp(start_date)) & (df["Date"] <= pd.Timestamp(end_date))].copy().reset_index(drop=True)
    df["date_str"] = df["Date"].dt.strftime("%Y/%m/%d")
    wds = ["一", "二", "三", "四", "五", "六", "日"]
    df["weekday"] = df["Date"].dt.day_of_week.map(lambda i: wds[i])
    return df, stock_name


def _fetch_broker_chunk(stock_id: str, bhid: str, branch_param: str, start_d: date, end_d: date) -> tuple[list[dict], str]:
    url = (
        f"https://fubon-ebrokerdj.fbs.com.tw/z/zc/zco/zco0/zco0.djhtm"
        f"?A={stock_id}&BHID={bhid}&b={branch_param}&C=1&D={start_d.strftime('%Y-%m-%d')}&E={end_d.strftime('%Y-%m-%d')}&ver=V3"
    )
    fallback_name = ""
    try:
        resp = requests.get(url, headers=common.HEADERS, timeout=12)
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
            d_str = common.parse_tw_date(cols[0])
            if d_str:
                try:
                    rows.append({"date_str": d_str, "buy": int(cols[1]), "sell": int(cols[2]), "net": int(cols[4])})
                except ValueError:
                    continue
    return rows, fallback_name


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_broker_daily(
    stock_id: str, bhid: str, branch_param: str, branch_display_code: str, start_date: date, end_date: date
) -> tuple[pd.DataFrame, str]:
    chunks, cur_end = [], end_date
    while cur_end >= start_date and len(chunks) < 5:
        cur_start = max(start_date, cur_end - timedelta(days=364))
        chunks.append((cur_start, cur_end))
        cur_end = cur_start - timedelta(days=1)

    bhid_clean = common.decode_fubon_code(bhid).upper()
    disp = branch_display_code.strip()
    bhid_cands = list(dict.fromkeys([bhid_clean, common.encode_fubon_code(bhid_clean)]))
    b_cands = list(
        dict.fromkeys(
            c
            for c in (
                branch_param,
                common.encode_fubon_code(disp.upper()),
                common.encode_fubon_code(disp[:3].upper() + disp[3:].lower()) if len(disp) == 4 else "",
                disp.upper(),
            )
            if c
        )
    )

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
    return (
        (pd.DataFrame(all_rows).drop_duplicates(subset=["date_str"]), fallback_name)
        if all_rows
        else (pd.DataFrame(columns=["date_str", "buy", "sell", "net"]), fallback_name)
    )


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


def render_xq_chart(
    stock_id: str,
    stock_name: str,
    freq_label: str,
    price_df: pd.DataFrame,
    brokers_payload: list[dict],
) -> None:
    records = [
        {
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
            "smas": {str(p): (None if pd.isna(r[f"SMA{p}"]) else round(float(r[f"SMA{p}"]), 2)) for p, _ in SMA_CONFIG},
            "smaDirs": {str(p): (1 if pd.isna(r[f"SMA{p}"]) else int(r[f"SMA{p}_dir"])) for p, _ in SMA_CONFIG},
        }
        for _, r in price_df.iterrows()
    ]

    data_json = json.dumps(
        {
            "stockId": stock_id,
            "stockName": stock_name or stock_id,
            "freqLabel": freq_label,
            "records": records,
            "smas": [{"period": str(p), "color": c} for p, c in SMA_CONFIG],
            "brokers": brokers_payload,
        },
        ensure_ascii=False,
    ).replace("</", "<\\/")

    html_code = f"""<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8"/>
<script src="https://cdn.jsdelivr.net/npm/echarts@5.5.0/dist/echarts.min.js"></script>
<style>
  * {{ box-sizing:border-box; margin:0; padding:0; }}
  body {{ background:#000; color:#E8EAED; font-family:"Microsoft JhengHei",Consolas,monospace; overflow:hidden; user-select:none; }}
  .wrapper {{ width:100%; height:1042px; display:flex; flex-direction:column; background:#000; border:1px solid #3A3D45; outline:none; }}
  .top-header {{ height:34px; flex-shrink:0; background:#08090C; border-bottom:1px solid #2A2D35; padding:0 10px; display:flex; align-items:center; justify-content:space-between; font-size:14px; white-space:nowrap; overflow:hidden; }}
  .top-left {{ display:flex; align-items:center; gap:10px; overflow:hidden; }}
  .top-right {{ display:flex; align-items:center; gap:6px; flex-shrink:0; }}
  .stock-title {{ color:#FFD54F; font-weight:700; font-size:15px; }}
  .tag-mode {{ color:#82B1FF; background:#132036; border:1px solid #2B4570; padding:1px 6px; border-radius:3px; font-size:12px; font-weight:700; }}
  .date-txt {{ color:#FFF; font-weight:700; }} .kv-lbl {{ color:#C5CAE9; margin-right:2px; }}
  .val-up {{ color:#FF4444; font-weight:700; }} .val-dn {{ color:#00E676; font-weight:700; }} .val-eq {{ color:#FFF; font-weight:700; }}
  .btn-toggle {{ background:#1E2430; color:#FFF; border:1px solid #5C667A; border-radius:3px; padding:3px 9px; font-size:12px; cursor:pointer; }}
  .btn-toggle.active-lock {{ border-color:#00E5FF; color:#00E5FF; background:#0A2229; }}
  .sma-bar {{ height:25px; flex-shrink:0; background:#000; border-bottom:1px solid #2B1A1A; padding:0 10px; display:flex; align-items:center; gap:14px; font-size:13px; font-weight:700; white-space:nowrap; overflow:hidden; }}
  .main-body {{ display:flex; flex-direction:row; width:100%; height:980px; flex-shrink:0; background:#000; }}
  .chart-area {{ position:relative; flex:1; min-width:0; height:100%; background:#000; }}
  #main-chart {{ width:100%; height:100%; cursor:crosshair; }}
  .broker-strip {{ position:absolute; left:0; right:68px; height:24px; background:rgba(12,13,18,0.94); border-top:1px solid #7A2929; border-bottom:1px solid #2A2D35; padding:0 8px; display:flex; align-items:center; gap:10px; font-size:12px; pointer-events:none; z-index:5; white-space:nowrap; overflow:hidden; }}
  .broker-strip.sum-strip {{ border-top:1px solid #D4A017; border-bottom:1px solid #6E5A1E; background:rgba(24,19,8,0.95); }}
  .b-tag {{ color:#B0BEC5; }} .b-stat {{ color:#D0D4DC; }}
  .b-name {{ background:#191D26; border:1px solid #4A5162; color:#FFF; padding:1px 6px; font-weight:700; border-radius:2px; }}
  .b-name.sum-name {{ background:#2C230B; border:1px solid #D4A017; color:#FFD54F; }}

  /* 左側精簡固定查價欄（176px），與右側副圖橫條 1:1 水平切齊一直線 */
  #inquiry-panel {{ position:relative; width:176px; flex-shrink:0; height:100%; background:#05070A; border-right:2px solid #4A5162; overflow:hidden; font-size:11.5px; }}
  .inq-blk {{ position:absolute; left:0; right:0; overflow:hidden; }}
  .inq-top-date {{ height:24px; line-height:23px; background:#101726; border-bottom:1px solid #3B4761; padding:0 5px; text-align:center; font-weight:700; color:#00E5FF; font-size:12px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }}
  .inq-sma-hdr {{ height:20px; line-height:18px; background:#0E238A; color:#FFFFFF; font-weight:700; text-align:center; padding:0 4px; font-size:11px; border-top:1px solid #2C48C2; border-bottom:1px solid #1C2E7A; white-space:nowrap; overflow:hidden; }}
  .inq-sec-bar {{ display:block; height:24px; line-height:22px; background:#0E238A; color:#FFFFFF; font-weight:700; text-align:center; padding:0 4px; font-size:11px; border-top:1px solid #7A2929; border-bottom:1px solid #2A2D35; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }}
  .inq-sec-bar.gold-bar {{ background:#4A3608; color:#FFD54F; border-top:1px solid #D4A017; border-bottom:1px solid #6E5A1E; }}
  .inq-blk-body {{ padding-top:4px; }}
  .inq-row-k {{ display:flex; justify-content:space-between; align-items:center; height:19px; line-height:18px; padding:0 6px; border-bottom:1px solid #161A22; gap:4px; white-space:nowrap; }}
  .inq-row-sma {{ display:flex; justify-content:space-between; align-items:center; height:18px; line-height:17px; padding:0 6px; border-bottom:1px solid #161A22; gap:4px; white-space:nowrap; }}
  .inq-row {{ display:flex; justify-content:space-between; align-items:center; height:26px; line-height:24px; padding:0 6px; border-bottom:1px solid #161A22; gap:4px; white-space:nowrap; }}
  .inq-lbl {{ color:#CFD8DC; flex-shrink:0; }}
  .inq-val {{ color:#FFF; font-family:Consolas,monospace; font-weight:700; text-align:right; }}
</style></head><body>
<div class="wrapper" id="chart-wrapper" tabindex="0">
  <div class="top-header">
    <div class="top-left" id="top-info"></div>
    <div class="top-right">
      <button class="btn-toggle active-lock" id="toggle-lock-btn" title="點擊圖表鎖定日期，按 ← / → 鍵可微調">模式：XQ點擊鎖定</button>
      <button class="btn-toggle" id="toggle-inq-btn">隱藏 查價欄</button>
    </div>
  </div>
  <div class="sma-bar" id="sma-bar"></div>
  <div class="main-body">
    <div id="inquiry-panel">
      <div class="inq-blk" id="inq-kline" style="top:0; height:304px;"></div>
      <div class="inq-blk" id="inq-brk-0" style="top:304px; height:156px;"></div>
      <div class="inq-blk" id="inq-brk-1" style="top:460px; height:156px;"></div>
      <div class="inq-blk" id="inq-brk-2" style="top:616px; height:156px;"></div>
      <div class="inq-blk" id="inq-brk-3" style="top:772px; height:208px;"></div>
    </div>
    <div class="chart-area">
      <div id="main-chart"></div>
      <div class="broker-strip" id="strip-0" style="top:304px;"></div>
      <div class="broker-strip" id="strip-1" style="top:460px;"></div>
      <div class="broker-strip" id="strip-2" style="top:616px;"></div>
      <div class="broker-strip sum-strip" id="strip-3" style="top:772px;"></div>
    </div>
  </div>
</div>
<script>
const P = {data_json}, records = P.records, brokers = P.brokers, smas = P.smas;
const dates = records.map(r => r.date), ohlc = records.map(r => [r.open, r.close, r.low, r.high]);
const fNum = (v, d=2) => (v===null||v===undefined||Number.isNaN(v)) ? "--" : Number(v).toFixed(d);
const fInt = v => (v===null||v===undefined||Number.isNaN(v)) ? "--" : Math.round(v).toLocaleString("en-US");
const fSInt = v => (v===null||v===undefined||Number.isNaN(v)) ? "--" : ((Math.round(v)>0?"+":"") + Math.round(v).toLocaleString("en-US"));
const pCls = (v, r) => (v===null||r===null||r===undefined) ? "val-eq" : (v>r ? "val-up" : (v<r ? "val-dn" : "val-eq"));
const arr = up => up ? '<span style="color:#FF4444;margin-left:1px;">↑</span>' : '<span style="color:#00E676;margin-left:1px;">↓</span>';
const kFmt = v => Math.abs(v)>=1000 ? (v/1000).toFixed(Math.abs(v)>=10000?0:1)+"K" : String(Math.round(v));

function updatePanels(idx, cursorPrice = null) {{
  if (idx<0 || idx>=records.length) return;
  const r = records[idx], ref = r.prevClose;
  const cCls = r.change>0 ? "val-up" : (r.change<0 ? "val-dn" : "val-eq"), sg = r.change>0 ? "+" : "";
  const cTxt = r.change===null ? "--" : `${{sg}}${{fNum(r.change)}} (${{sg}}${{fNum(r.changePct)}}%)`;
  const curVal = (cursorPrice!==null && cursorPrice!==undefined && !Number.isNaN(cursorPrice)) ? cursorPrice : r.close;

  document.getElementById("top-info").innerHTML =
    `<span class="stock-title">${{P.stockName}}(${{P.stockId}})</span>` +
    `<span class="tag-mode">${{P.freqLabel}}</span>` +
    `<span class="date-txt">${{r.date}}</span>` +
    `<span><span class="kv-lbl">開</span><span class="${{pCls(r.open,ref)}}">${{fNum(r.open)}}</span></span>` +
    `<span><span class="kv-lbl">高</span><span class="${{pCls(r.high,ref)}}">${{fNum(r.high)}}</span></span>` +
    `<span><span class="kv-lbl">低</span><span class="${{pCls(r.low,ref)}}">${{fNum(r.low)}}</span></span>` +
    `<span><span class="kv-lbl">收</span><span class="${{pCls(r.close,ref)}}">${{fNum(r.close)}} 元</span></span>` +
    `<span><span class="kv-lbl">量</span><span class="val-eq">${{fInt(r.vol)}} 張</span></span>` +
    `<span class="${{cCls}}">${{cTxt}}</span>`;

  document.getElementById("sma-bar").innerHTML = smas.map(s =>
    `<span style="color:${{s.color}}">SMA${{s.period}} ${{fNum(r.smas[s.period])}}${{r.smas[s.period]!==null?arr(r.smaDirs[s.period]===1):""}}</span>`
  ).join("");

  const smaRows = smas.map(s =>
    `<div class="inq-row-sma"><span class="inq-lbl" style="color:${{s.color}}">SMA${{s.period}}</span><span class="inq-val">${{fNum(r.smas[s.period])}}${{r.smas[s.period]!==null?arr(r.smaDirs[s.period]===1):""}}</span></div>`
  ).join("");

  document.getElementById("inq-kline").innerHTML =
    `<div class="inq-top-date">${{r.date}}(${{r.wd}})</div>` +
    `<div class="inq-row-k"><span class="inq-lbl">開</span><span class="inq-val ${{pCls(r.open,ref)}}">${{fNum(r.open)}}</span></div>` +
    `<div class="inq-row-k"><span class="inq-lbl">高</span><span class="inq-val ${{pCls(r.high,ref)}}">${{fNum(r.high)}}</span></div>` +
    `<div class="inq-row-k"><span class="inq-lbl">低</span><span class="inq-val ${{pCls(r.low,ref)}}">${{fNum(r.low)}}</span></div>` +
    `<div class="inq-row-k"><span class="inq-lbl">收</span><span class="inq-val ${{pCls(r.close,ref)}}">${{fNum(r.close)}}</span></div>` +
    `<div class="inq-row-k"><span class="inq-lbl">漲跌</span><span class="inq-val ${{cCls}}">${{r.change===null?"--":sg+fNum(r.change)}}</span></div>` +
    `<div class="inq-row-k"><span class="inq-lbl">漲幅</span><span class="inq-val ${{cCls}}">${{r.changePct===null?"--":sg+fNum(r.changePct)+"%"}}</span></div>` +
    `<div class="inq-row-k"><span class="inq-lbl">游標</span><span class="inq-val" style="color:#00E5FF;">${{fNum(curVal)}}</span></div>` +
    `<div class="inq-row-k"><span class="inq-lbl">量</span><span class="inq-val">${{fInt(r.vol)}}張</span></div>` +
    `<div class="inq-sma-hdr">均線</div>` +
    smaRows;

  brokers.forEach((b, i) => {{
    const n = b.net[idx], c = b.cum[idx], nCls = n>0?"val-up":(n<0?"val-dn":"val-eq"), a = n!==0?arr(n>0):"";
    document.getElementById(`strip-${{i}}`).innerHTML =
      `<span class="b-tag">${{b.isSum?"副圖四":"分點進出"}}</span>` +
      `<span class="b-tag">${{b.isSum?"合計加總":"追蹤券商"}}</span>` +
      `<span class="${{b.isSum?"b-name sum-name":"b-name"}}">${{b.name}}</span>` +
      `<span class="b-stat">買賣超 <span class="${{nCls}}">${{fInt(n)}}</span>${{a}} 張</span>` +
      `<span class="b-stat">累計買賣超 <span class="${{c>=0?"val-up":"val-dn"}}">${{fInt(c)}}</span>${{a}} 張</span>`;

    const barCls = b.isSum ? "inq-sec-bar gold-bar" : "inq-sec-bar";
    const title = b.isSum ? b.shortName : `${{b.shortName}}(${{b.code}})`;
    const blkEl = document.getElementById(`inq-brk-${{i}}`);
    if (blkEl) {{
      blkEl.innerHTML =
        `<div class="${{barCls}}" title="${{title}}">${{title}}</div>` +
        `<div class="inq-blk-body">` +
          `<div class="inq-row"><span class="inq-lbl">買賣超</span><span class="inq-val ${{nCls}}">${{fSInt(n)}}張${{a}}</span></div>` +
          `<div class="inq-row"><span class="inq-lbl">累計</span><span class="inq-val ${{c>=0?"val-up":"val-dn"}}">${{fSInt(c)}}張${{a}}</span></div>` +
        `</div>`;
    }}
  }});
}}

const zeroLine = {{ yAxis:0, lineStyle:{{ color:"#444854", type:"dashed", width:1 }}, label:{{ show:false }} }};
const chart = echarts.init(document.getElementById("main-chart"), null, {{ renderer:"canvas" }});
const series = [{{
  id:"s-kline", name:"K線", type:"candlestick", xAxisIndex:0, yAxisIndex:0, data:ohlc,
  itemStyle:{{ color:"#FF3B30", color0:"#00E676", borderColor:"#FF3B30", borderColor0:"#00E676" }},
  markPoint:{{
    symbol:"none",
    label:{{ color:"#FFF", fontSize:12, fontWeight:"bold", backgroundColor:"rgba(0,0,0,0.65)", padding:[1,4] }},
    data:[
      {{ type:"max", valueDim:"highest", label:{{ position:"top", formatter:p=>p.value.toFixed(2) }} }},
      {{ type:"min", valueDim:"lowest", label:{{ position:"bottom", formatter:p=>p.value.toFixed(2) }} }}
    ]
  }}
}}];
smas.forEach(s => series.push({{
  name:"SMA"+s.period, type:"line", xAxisIndex:0, yAxisIndex:0,
  data:records.map(r=>r.smas[s.period]), showSymbol:false, lineStyle:{{ color:s.color, width:1.15 }}
}}));
brokers.forEach((b, i) => {{
  series.push({{
    id:"s-brk-"+i, name:b.shortName+" 買賣超", type:"bar", xAxisIndex:i+1, yAxisIndex:1+i*2, barMaxWidth:8,
    data:b.net.map(v=>({{ value:v, itemStyle:{{ color:v>=0?"#FF3B30":"#00E676" }} }})),
    markLine:{{ silent:true, symbol:["none","none"], data:[zeroLine] }}
  }});
  series.push({{
    name:b.shortName+" 累計", type:"line", xAxisIndex:i+1, yAxisIndex:2+i*2,
    data:b.cum, showSymbol:false, lineStyle:{{ color:b.isSum?"#FFD54F":"#E8EAED", width:b.isSum?1.65:1.35 }}
  }});
}});
const yAxes = [{{
  gridIndex:0, position:"right", scale:true,
  axisLabel:{{ color:"#FFF", fontSize:11.5, formatter:v=>v.toFixed(1) }},
  splitLine:{{ lineStyle:{{ color:"#221A1A" }} }},
  axisLine:{{ show:true, lineStyle:{{ color:"#444854" }} }}
}}];
[1,2,3,4].forEach(g => {{
  yAxes.push({{
    gridIndex:g, position:"right", scale:true, splitNumber:3,
    axisLabel:{{ color:g===4?"#FFD54F":"#CFD8DC", fontSize:11, formatter:kFmt }},
    splitLine:{{ lineStyle:{{ color:g===4?"#262112":"#1B1D24" }} }},
    axisLine:{{ show:true, lineStyle:{{ color:g===4?"#6E5A1E":"#444854" }} }}
  }});
  yAxes.push({{ gridIndex:g, position:"left", scale:true, show:false }});
}});
chart.setOption({{
  backgroundColor:"#000", animation:false,
  axisPointer:{{ show:false, link:[{{ xAxisIndex:"all" }}], lineStyle:{{ color:"#9AA0A6", width:1, type:"dashed" }}, crossStyle:{{ color:"#9AA0A6", width:1, type:"dashed" }} }},
  tooltip:{{ show:false, trigger:"axis", axisPointer:{{ type:"cross" }}, backgroundColor:"transparent", borderWidth:0, extraCssText:"display:none !important;", formatter:()=>"" }},
  grid:[
    {{ left:8, right:68, top:14, height:280 }},
    {{ left:8, right:68, top:332, height:118 }},
    {{ left:8, right:68, top:488, height:118 }},
    {{ left:8, right:68, top:644, height:118 }},
    {{ left:8, right:68, top:800, height:118 }}
  ],
  xAxis:[0,1,2,3,4].map(idx => ({{
    type:"category", gridIndex:idx, data:dates, boundaryGap:true,
    axisLine:{{ lineStyle:{{ color:"#444854" }} }},
    axisTick:{{ show:idx===4 }},
    axisLabel:{{ show:idx===4, color:"#CFD8DC", fontSize:11 }},
    splitLine:{{ show:true, lineStyle:{{ color:"#1C1E24", width:1 }} }},
    axisPointer:{{ label:{{ show:idx===4, backgroundColor:"#2962FF", color:"#FFF" }} }}
  }})),
  yAxis:yAxes,
  dataZoom:[
    {{ type:"inside", xAxisIndex:[0,1,2,3,4], start:0, end:100 }},
    {{ type:"slider", xAxisIndex:[0,1,2,3,4], bottom:6, height:18, borderColor:"#333844", backgroundColor:"#0D0F14", fillerColor:"rgba(64,196,255,0.2)", textStyle:{{ color:"#CFD8DC", fontSize:10 }}, start:0, end:100 }}
  ],
  series
}});

let lockMode = true;
let lockedIdx = Math.max(0, records.length - 1);
let lockedPrice = records.length > 0 ? records[lockedIdx].close : null;

function applyLockLines(idx, priceVal) {{
  if (!records.length || idx < 0 || idx >= records.length) return;
  const dStr = dates[idx];
  const vLine = {{ xAxis:dStr, lineStyle:{{ color:"#00E5FF", type:"solid", width:1.25 }}, label:{{ show:false }} }};
  const vLineBottom = {{
    xAxis:dStr, lineStyle:{{ color:"#00E5FF", type:"solid", width:1.25 }},
    label:{{ show:true, position:"start", distance:4, formatter:()=>dStr, backgroundColor:"#006978", color:"#FFF", fontWeight:"bold", fontSize:11.5, padding:[2,6], borderRadius:2 }}
  }};
  const kData = [vLine];
  if (priceVal !== null && priceVal !== undefined && !Number.isNaN(priceVal)) {{
    kData.push({{
      yAxis:priceVal, lineStyle:{{ color:"#00E5FF", type:"solid", width:1, opacity:0.75 }},
      label:{{ show:true, position:"end", formatter:()=>Number(priceVal).toFixed(2), backgroundColor:"#006978", color:"#FFF", fontWeight:"bold", fontSize:11, padding:[2,5], borderRadius:2 }}
    }});
  }}
  const mlBase = {{ silent:true, symbol:["none","none"], animation:false, z:12 }};
  const upd = [{{ id:"s-kline", markLine:{{ ...mlBase, data:kData }} }}];
  brokers.forEach((_, i) => {{
    upd.push({{ id:"s-brk-"+i, markLine:{{ ...mlBase, data:[zeroLine, i===brokers.length-1 ? vLineBottom : vLine] }} }});
  }});
  chart.setOption({{ series: upd }});
}}

function clearLockLines() {{
  const mlBase = {{ silent:true, symbol:["none","none"], animation:false }};
  const upd = [{{ id:"s-kline", markLine:{{ ...mlBase, data:[] }} }}];
  brokers.forEach((_, i) => upd.push({{ id:"s-brk-"+i, markLine:{{ ...mlBase, data:[zeroLine] }} }}));
  chart.setOption({{ series: upd }});
}}

const modeBtn = document.getElementById("toggle-lock-btn");
const wrapperEl = document.getElementById("chart-wrapper");

function setLockMode(isLock) {{
  lockMode = isLock;
  modeBtn.textContent = isLock ? "模式：XQ點擊鎖定" : "模式：滑鼠跟隨";
  modeBtn.classList.toggle("active-lock", isLock);
  chart.setOption({{ tooltip:{{ show:!isLock }}, axisPointer:{{ show:!isLock }} }});
  if (isLock) {{ applyLockLines(lockedIdx, lockedPrice); updatePanels(lockedIdx, lockedPrice); }}
  else {{ clearLockLines(); }}
}}

modeBtn.addEventListener("click", () => setLockMode(!lockMode));
if (records.length > 0) {{ applyLockLines(lockedIdx, lockedPrice); updatePanels(lockedIdx, lockedPrice); }}

chart.on("updateAxisPointer", e => {{
  if (lockMode) return;
  if (e.axesInfo && e.axesInfo.length > 0 && typeof e.axesInfo[0].value === "number") {{
    lockedIdx = e.axesInfo[0].value;
    lockedPrice = records[lockedIdx].close;
    updatePanels(lockedIdx, lockedPrice);
  }}
}});

let downPos = null;
const zr = chart.getZr();
zr.on("mousedown", e => {{ downPos = [e.offsetX, e.offsetY]; }});
zr.on("mouseup", e => {{
  if (!downPos) return;
  const dist = Math.hypot(e.offsetX - downPos[0], e.offsetY - downPos[1]);
  downPos = null;
  if (dist > 6) return;
  const pt = [e.offsetX, e.offsetY];
  let hitGrid = -1;
  for (let g = 0; g < 5; g++) {{
    if (chart.containPixel({{ gridIndex: g }}, pt)) {{ hitGrid = g; break; }}
  }}
  if (hitGrid === -1) return;
  const coord = chart.convertFromPixel({{ gridIndex: hitGrid }}, pt);
  if (!coord || Number.isNaN(coord[0])) return;
  lockedIdx = Math.max(0, Math.min(records.length - 1, Math.round(coord[0])));
  lockedPrice = (hitGrid === 0 && !Number.isNaN(coord[1])) ? Number(coord[1]) : records[lockedIdx].close;
  if (!lockMode) setLockMode(true);
  else {{ applyLockLines(lockedIdx, lockedPrice); updatePanels(lockedIdx, lockedPrice); }}
  wrapperEl.focus();
}});

wrapperEl.addEventListener("keydown", e => {{
  if (!records.length) return;
  if (e.key === "ArrowLeft" || e.key === "ArrowRight") {{
    e.preventDefault();
    lockedIdx = Math.max(0, Math.min(records.length - 1, lockedIdx + (e.key === "ArrowLeft" ? -1 : 1)));
    lockedPrice = records[lockedIdx].close;
    if (!lockMode) setLockMode(true);
    else {{ applyLockLines(lockedIdx, lockedPrice); updatePanels(lockedIdx, lockedPrice); }}
  }}
}});

const inqPanel = document.getElementById("inquiry-panel");
const tBtn = document.getElementById("toggle-inq-btn");
tBtn.addEventListener("click", () => {{
  const hidden = inqPanel.style.display === "none";
  inqPanel.style.display = hidden ? "block" : "none";
  tBtn.textContent = hidden ? "隱藏 查價欄" : "開啟 查價欄";
  chart.resize();
}});

window.addEventListener("resize", () => chart.resize());
</script></body></html>"""
    components.html(html_code, height=1052, scrolling=False)


def on_freq_change() -> None:
    fl = st.session_state.get("chart_freq_label", "還原日線")
    preset = "近 6 個月" if fl == "還原日線" else ("近 2 年" if fl == "還原週線" else "近 5 年")
    st.session_state["chart_range_preset"] = preset
    st.session_state["_persist_chart_range_preset"] = preset


def render_broker_selector(slot_num: int, firms: list[dict], branches_by_firm: dict[str, list[dict]], default_firm_code: str) -> dict:
    firm_labels = [f"{f['display_code']} {f['name']}" for f in firms]
    def_idx = next((i for i, f in enumerate(firms) if f["display_code"] == default_firm_code), 0)
    fkey = f"slot_{slot_num}_firm_v5"
    if fkey not in st.session_state or st.session_state[fkey] not in firm_labels:
        st.session_state[fkey] = firm_labels[def_idx]
    cur_label = st.session_state[fkey]
    cur_firm = firms[firm_labels.index(cur_label)]
    cur_cnt = len(branches_by_firm.get(cur_firm["display_code"], []))

    st.markdown(
        f'<div class="subplot-label">副圖 {slot_num} 分點'
        f'<span class="subplot-cnt">（{html_lib.escape(cur_firm["name"])}：共 {cur_cnt} 個據點）</span></div>',
        unsafe_allow_html=True,
    )
    sel_firm = st.selectbox(f"副圖{slot_num}券商", firm_labels, key=fkey, label_visibility="collapsed")
    firm_obj = firms[firm_labels.index(sel_firm)]
    branches = branches_by_firm.get(
        firm_obj["display_code"],
        [{"display_code": firm_obj["display_code"], "param_code": common.encode_fubon_code(firm_obj["display_code"]), "name": firm_obj["name"]}],
    )
    b_labels = [f"{b['display_code']} {b['name']}" for b in branches]
    bkey = f"slot_{slot_num}_br_v5_{firm_obj['display_code']}"
    if bkey not in st.session_state or st.session_state[bkey] not in b_labels:
        st.session_state[bkey] = b_labels[0]
    sel_branch = st.selectbox(f"副圖{slot_num}分點", b_labels, key=bkey, label_visibility="collapsed")
    b_obj = branches[b_labels.index(sel_branch)]
    return {"bhid": firm_obj["bhid"], "param_code": b_obj["param_code"], "display_code": b_obj["display_code"], "name": b_obj["name"]}


def render_chart_page() -> None:
    # 防止切換其他功能分頁後，Streamlit 自動清除未渲染元件的 session_state 導致股票代號變空白
    if "chart_stock_id" not in st.session_state or not str(st.session_state.get("chart_stock_id", "")).strip():
        st.session_state["chart_stock_id"] = st.session_state.get("_persist_chart_stock_id") or "3090"
    if "chart_freq_label" not in st.session_state or st.session_state["chart_freq_label"] not in FREQ_OPTIONS:
        st.session_state["chart_freq_label"] = st.session_state.get("_persist_chart_freq_label", "還原日線")
    if "chart_range_preset" not in st.session_state or st.session_state["chart_range_preset"] not in RANGE_PRESETS:
        st.session_state["chart_range_preset"] = st.session_state.get("_persist_chart_range_preset", "近 6 個月")

    with st.sidebar:
        st.markdown("#### 籌碼看盤設定")
        directory = common.fetch_tw_stock_directory()
        raw_q = st.text_input("股票代號或股名", key="chart_stock_id", placeholder="輸入代號或股名（如 3090、日電貿）").strip()
        if raw_q:
            st.session_state["_persist_chart_stock_id"] = raw_q

        resolved_code, resolved_name, cands = resolve_stock_input(raw_q, directory)
        if len(cands) > 1:
            clabels = [f"{c} {n}" for c, n in cands]
            resolved_code, resolved_name = cands[clabels.index(st.selectbox("找到多筆股票，請選擇", clabels, index=0))]
        stock_id = resolved_code
        if stock_id:
            st.markdown(
                f'<div class="resolved-chip">查詢標的：{html_lib.escape(f"{stock_id} {resolved_name}".strip())}</div>',
                unsafe_allow_html=True,
            )

        freq_choice = st.radio(
            "主圖週期",
            list(FREQ_OPTIONS.keys()),
            key="chart_freq_label",
            horizontal=True,
            on_change=on_freq_change,
        )
        st.session_state["_persist_chart_freq_label"] = freq_choice
        freq_code, freq_title = FREQ_OPTIONS[freq_choice]

        today = date.today()
        preset = st.selectbox("統計區間", RANGE_PRESETS, key="chart_range_preset")
        st.session_state["_persist_chart_range_preset"] = preset
        days_map = {"近 3 個月": 90, "近 6 個月": 180, "近 1 年": 365, "近 2 年": 730, "近 3 年": 1095, "近 5 年": 1825}
        if preset in days_map:
            start_date, end_date = today - timedelta(days=days_map[preset]), today
        else:
            start_date = st.date_input("起始日期", value=today - timedelta(days=180))
            end_date = st.date_input("結束日期", value=today)

        st.markdown("---")
        st.markdown("#### 追蹤分點設定（全券商詳細分點）")
        all_firms, branches_by_firm = load_full_broker_directory()
        total_br = sum(len(v) for v in branches_by_firm.values())
        st.markdown(
            f'<div class="broker-meta">已載入全台 {len(all_firms)} 家券商、共 {total_br} 個分點據點（下拉可打字搜尋）</div>',
            unsafe_allow_html=True,
        )

        b1_sel = render_broker_selector(1, all_firms, branches_by_firm, "1470")
        b2_sel = render_broker_selector(2, all_firms, branches_by_firm, "1480")
        b3_sel = render_broker_selector(3, all_firms, branches_by_firm, "1650")
        st.markdown('<div class="sum-hint">副圖四：自動將【副圖 1 + 副圖 2 + 副圖 3】買賣超與累計走勢加總呈現</div>', unsafe_allow_html=True)

        if st.button("清除快取並重新抓取", width="stretch"):
            st.cache_data.clear()
            st.rerun()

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
            bdf, fb_name = fetch_broker_daily(
                stock_id, b_sel["bhid"], b_sel["param_code"], b_sel["display_code"], start_date, end_date
            )
            stock_name = stock_name or fb_name
            merged = align_broker_to_price(price_df, bdf, freq=freq_code)
            sum_net = sum_net + merged["net"].values
            brokers_payload.append(
                {
                    "name": f"{b_sel['name']} ({b_sel['display_code']})",
                    "shortName": b_sel["name"],
                    "code": b_sel["display_code"],
                    "net": merged["net"].tolist(),
                    "cum": merged["cum_net"].tolist(),
                    "isSum": False,
                }
            )
            aligned_tables.append((f"副圖{idx_b}_{b_sel['name']}", merged))
            time.sleep(0.18)

        sum_cum = sum_net.cumsum()
        brokers_payload.append(
            {
                "name": f"副圖1~3加總（{b1_sel['name']} + {b2_sel['name']} + {b3_sel['name']}）",
                "shortName": "副圖1~3加總",
                "code": "SUM",
                "net": sum_net.astype(int).tolist(),
                "cum": sum_cum.astype(int).tolist(),
                "isSum": True,
            }
        )

    render_xq_chart(stock_id, stock_name or resolved_name, freq_title, price_df, brokers_payload)

    with st.expander(f"查看{freq_title}行情與分點籌碼明細表（含副圖1~3加總，由新到舊）"):
        table = price_df[["date_str", "Open", "High", "Low", "Close", "VolLots"]].rename(
            columns={"date_str": "日期", "Open": "開", "High": "高", "Low": "低", "Close": "收", "VolLots": "量(張)"}
        )
        for col in ("開", "高", "低", "收"):
            table[col] = table[col].round(2)
        for lk, mdf in aligned_tables:
            table[f"{lk}_買賣超"], table[f"{lk}_累計"] = mdf["net"].values, mdf["cum_net"].values
        table["副圖1~3合計_買賣超"], table["副圖1~3合計_累計"] = sum_net.astype(int).values, sum_cum.astype(int).values
        st.dataframe(table.iloc[::-1], width="stretch", hide_index=True)


# ================= 網站主入口（路由分發） =================
qp_stock = str(st.query_params.get("stock", "")).strip()
if "init_done" not in st.session_state:
    init_stock = qp_stock if qp_stock else "3090"
    st.session_state["init_done"] = True
    st.session_state["page_mode"] = "分點籌碼看盤"
    st.session_state["chart_stock_id"] = init_stock
    st.session_state["_persist_chart_stock_id"] = init_stock
    st.session_state["chart_freq_label"] = "還原日線"
    st.session_state["_persist_chart_freq_label"] = "還原日線"
    st.session_state["chart_range_preset"] = "近 6 個月"
    st.session_state["_persist_chart_range_preset"] = "近 6 個月"

if "page_mode" not in st.session_state or st.session_state["page_mode"] not in PAGE_OPTIONS:
    st.session_state["page_mode"] = "分點籌碼看盤"

with st.sidebar:
    st.markdown("### 功能分頁")
    page_mode = st.radio(
        "選擇功能",
        PAGE_OPTIONS,
        key="page_mode",
        label_visibility="collapsed",
    )
    st.markdown("---")

if page_mode == "分點籌碼看盤":
    render_chart_page()
elif page_mode == "連買連賣選股":
    app1.render_page()
elif page_mode == "依照日期籌碼":
    app2.render_page()
elif page_mode == "三大法人統計":
    app3.render_page()
elif page_mode == "蘭弦大盤":
    app4.render_app4()
elif page_mode == "第四副圖三週期選股":
    app5.render_page(load_full_broker_directory)
elif page_mode == "週集保大戶看盤":
    app6.render_page()
elif page_mode == "週集保大戶選股":
    app7.render_page()
