import html as html_lib
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta

import pandas as pd
import requests
import streamlit as st
from bs4 import BeautifulSoup

import common

_THREAD_LOCAL = threading.local()

DEFAULT_HEADERS = getattr(
    common,
    "HEADERS",
    {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        )
    },
)


def _get_session() -> requests.Session:
    if not hasattr(_THREAD_LOCAL, "session"):
        s = requests.Session()
        s.headers.update(DEFAULT_HEADERS)
        _THREAD_LOCAL.session = s
    return _THREAD_LOCAL.session


def _inject_app7_dark_css() -> None:
    """深色高對比樣式，避免 textarea／提示框／檔案上傳區反白。"""
    st.markdown(
        """
        <style>
        [data-testid="stTextArea"] textarea,
        [data-testid="stSidebar"] textarea,
        [data-baseweb="textarea"] textarea {
            background-color: #141923 !important;
            color: #F1F5F9 !important;
            -webkit-text-fill-color: #F1F5F9 !important;
            caret-color: #FFD54F !important;
        }
        [data-testid="stTextArea"] textarea::placeholder,
        [data-testid="stSidebar"] textarea::placeholder {
            color: #8A94A6 !important;
            -webkit-text-fill-color: #8A94A6 !important;
            opacity: 1 !important;
        }
        [data-baseweb="textarea"],
        [data-testid="stTextArea"] > div > div {
            background-color: #141923 !important;
            border: 1px solid #3E4759 !important;
            border-radius: 6px !important;
        }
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


def _parse_num_str(s: str) -> float | None:
    cleaned = str(s or "").replace(",", "").replace("%", "").replace("+", "").strip()
    if not cleaned or cleaned in ("--", "-", "N/A", "NA"):
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _quarter_label(dt: date | pd.Timestamp) -> str:
    y = int(dt.year)
    m = int(dt.month)
    if m <= 3:
        return f"{y} Q1"
    if m <= 6:
        return f"{y} Q2"
    if m <= 9:
        return f"{y} Q3"
    return f"{y} Q4"


def _parse_q_header_to_date(text: str) -> pd.Timestamp | None:
    """解析富邦 zcr 常見季度標題，如 115Q3 / 115.3Q / 2026Q3。"""
    t = str(text or "").strip().upper().replace(" ", "")
    m = re.match(r"^(\d{2,4})[\./]?([1-4])Q$", t)
    if not m:
        m = re.match(r"^(\d{2,4})[\./]?Q([1-4])$", t)
    if not m:
        return None
    y_raw, q_num = int(m.group(1)), int(m.group(2))
    year = y_raw + 1911 if y_raw < 1911 else y_raw
    md_map = {1: (3, 31), 2: (6, 30), 3: (9, 30), 4: (12, 31)}
    mo, dy = md_map[q_num]
    return pd.Timestamp(year, mo, dy)


def _parse_level_bounds(level_str: str) -> tuple[str, float, float]:
    """解析 FinMind 集保持股分級字串，回傳 (類型, 最低股數, 最高股數)。"""
    s = str(level_str or "").strip().lower()
    if s in ("total", "合計") or "total" in s or "合計" in s:
        return "total", 0.0, float("inf")
    if "diff" in s or "差異" in s or "調整" in s:
        return "skip", 0.0, 0.0
    nums = [int(x) for x in re.findall(r"\d+", s.replace(",", ""))]
    if not nums:
        return "skip", 0.0, 0.0
    if "more" in s or "以上" in s or ">" in s or len(nums) == 1:
        return "tier", float(nums[0]), float("inf")
    return "tier", float(nums[0]), float(nums[1])


def _parse_custom_stocks(raw_text: str) -> list[str]:
    tokens = re.findall(r"\b\d{4,6}[A-Za-z]?\b", raw_text.upper())
    return list(dict.fromkeys(tokens))


def _load_uploaded_stocks(uploaded_file) -> list[str]:
    if uploaded_file is None:
        return []
    name = uploaded_file.name.lower()
    try:
        if name.endswith(".csv"):
            df = pd.read_csv(uploaded_file, dtype=str)
            joined = " ".join(df.fillna("").astype(str).values.flatten().tolist())
            return _parse_custom_stocks(joined)
        if name.endswith((".xlsx", ".xls")):
            xls = pd.read_excel(uploaded_file, sheet_name=None, dtype=str)
            parts = []
            for df in xls.values():
                parts.extend(df.fillna("").astype(str).values.flatten().tolist())
            return _parse_custom_stocks(" ".join(parts))
        raw = uploaded_file.read().decode("utf-8", errors="ignore")
        return _parse_custom_stocks(raw)
    except Exception:
        return []


# ================= 全市場行情快照（批次候選池） =================
@st.cache_data(ttl=1800, show_spinner=False)
def _load_market_snapshot() -> dict[str, dict]:
    """取得全市場最新成交量(張)、成交值(元)、收盤價與市場別。"""
    directory = common.fetch_tw_stock_directory()
    snap: dict[str, dict] = {}
    for sid, info in directory.items():
        code = str(sid).strip().upper()
        vol_sh = common.safe_float(info.get("volume"))
        close_p = common.safe_float(info.get("close"))
        vol_lots = int(round(vol_sh / 1000.0)) if vol_sh is not None else None
        val_twd = (vol_sh * close_p) if (vol_sh is not None and close_p is not None) else None
        snap[code] = {
            "name": info.get("name", ""),
            "market": info.get("market", ""),
            "close": close_p,
            "vol_lots": vol_lots,
            "trade_val": val_twd,
        }

    if len(snap) < 1200:
        with ThreadPoolExecutor(max_workers=2) as ex:
            f_twse = ex.submit(common.fetch_json_safe, "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL")
            f_tpex = ex.submit(
                common.fetch_json_safe, "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes"
            )
            twse_rows = f_twse.result() or []
            tpex_rows = f_tpex.result() or []

        for row in twse_rows:
            if not isinstance(row, dict):
                continue
            code = str(row.get("Code", "")).strip().upper()
            if not code:
                continue
            tv = common.safe_float(row.get("TradeVolume"))
            ta = common.safe_float(row.get("TradeValue"))
            cp = common.safe_float(row.get("ClosingPrice"))
            snap.setdefault(
                code,
                {
                    "name": str(row.get("Name", "")).strip(),
                    "market": "TW",
                    "close": cp,
                    "vol_lots": int(round(tv / 1000.0)) if tv is not None else None,
                    "trade_val": ta if ta is not None else ((tv * cp) if (tv and cp) else None),
                },
            )
        for row in tpex_rows:
            if not isinstance(row, dict):
                continue
            code = str(row.get("SecuritiesCompanyCode", "")).strip().upper()
            if not code:
                continue
            ts = common.safe_float(row.get("TradingShares"))
            ta = common.safe_float(row.get("TransactionAmount"))
            cp = common.safe_float(row.get("Close"))
            snap.setdefault(
                code,
                {
                    "name": str(row.get("CompanyName", "")).strip(),
                    "market": "TWO",
                    "close": cp,
                    "vol_lots": int(round(ts / 1000.0)) if ts is not None else None,
                    "trade_val": ta if ta is not None else ((ts * cp) if (ts and cp) else None),
                },
            )
    return snap


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_twse_latest_foreign_bulk() -> tuple[dict[str, dict], str]:
    """上市外資最新一日持股比率批次備援（單次請求，零 Token 消耗）。"""
    sess = _get_session()
    today = date.today()
    for delta in range(0, 8):
        d = today - timedelta(days=delta)
        if d.weekday() >= 5:
            continue
        d_str = d.strftime("%Y%m%d")
        url = f"https://www.twse.com.tw/rwd/zh/fund/MI_QFIIS?response=json&selectType=ALLBUT0999&date={d_str}"
        try:
            resp = sess.get(url, timeout=15)
            data = resp.json() if resp.ok else {}
        except Exception:
            continue
        if data.get("stat") != "OK":
            continue
        fields = [str(f) for f in (data.get("fields") or [])]
        rows = data.get("data") or []
        if not rows or not fields:
            continue
        idx_code = next((i for i, f in enumerate(fields) if "證券代號" in f), 0)
        idx_shares = next((i for i, f in enumerate(fields) if "外資及陸資持有股數" in f or "全體外資及陸資持有股數" in f), -1)
        idx_ratio = next((i for i, f in enumerate(fields) if "外資及陸資持股比率" in f or "持股比率" in f), -1)
        if idx_ratio < 0:
            continue
        out: dict[str, dict] = {}
        dt_fmt = d.strftime("%Y/%m/%d")
        for r in rows:
            if len(r) <= max(idx_code, idx_ratio):
                continue
            sid = str(r[idx_code]).strip().upper()
            ratio = _parse_num_str(r[idx_ratio])
            shares = _parse_num_str(r[idx_shares]) if (idx_shares >= 0 and len(r) > idx_shares) else None
            if sid and ratio is not None:
                out[sid] = {
                    "dt_str": dt_fmt,
                    "pct": round(ratio, 2),
                    "lots": int(round(shares / 1000.0)) if shares is not None else None,
                }
        if out:
            return out, dt_fmt
    return {}, ""


# ================= 基本面資料：EPS & 營業毛利率 =================
@st.cache_data(ttl=3600, show_spinner=False)
def _fetch_quarterly_financials_finmind(stock_id: str, token: str = "") -> tuple[pd.DataFrame, str, bool]:
    """從 FinMind 抓取近 4 年單季 EPS 與營業毛利率（GrossProfit / Revenue * 100）。"""
    start_d = (date.today() - timedelta(days=365 * 4 + 180)).strftime("%Y-%m-%d")
    params = {
        "dataset": "TaiwanStockFinancialStatements",
        "data_id": stock_id,
        "start_date": start_d,
    }
    if token.strip():
        params["token"] = token.strip()
    try:
        resp = _get_session().get("https://api.finmindtrade.com/api/v4/data", params=params, timeout=18)
        payload = resp.json()
    except Exception as exc:
        return pd.DataFrame(), f"連線失敗：{exc}", False

    status = payload.get("status")
    msg = str(payload.get("msg", ""))
    rate_limited = status in (402, 429) or ("limit" in msg.lower())
    data = payload.get("data") or []
    if status != 200 or not data:
        return pd.DataFrame(), f"FinMind 財報異常（{status}: {msg}）", rate_limited

    df = pd.DataFrame(data)
    if df.empty or not {"date", "type", "value"}.issubset(df.columns):
        return pd.DataFrame(), "FinMind 財報欄位不完整", False

    df = df.drop_duplicates(subset=["date", "type"], keep="last")
    piv = df.pivot(index="date", columns="type", values="value").reset_index()
    piv["dt"] = pd.to_datetime(piv["date"]).dt.normalize()
    piv = piv.sort_values("dt", ascending=False).reset_index(drop=True)

    out_rows = []
    for _, r in piv.iterrows():
        eps_val = common.safe_float(r.get("EPS")) if "EPS" in piv.columns else None
        gp_val = common.safe_float(r.get("GrossProfit")) if "GrossProfit" in piv.columns else None
        rev_val = common.safe_float(r.get("Revenue")) if "Revenue" in piv.columns else None
        gm_val = (gp_val / rev_val * 100.0) if (gp_val is not None and rev_val not in (None, 0)) else None
        if eps_val is None and gm_val is None:
            continue
        out_rows.append(
            {
                "dt": r["dt"],
                "q_str": _quarter_label(r["dt"]),
                "eps": round(float(eps_val), 2) if eps_val is not None else None,
                "gm": round(float(gm_val), 2) if gm_val is not None else None,
            }
        )
    if not out_rows:
        return pd.DataFrame(), "FinMind 無可用 EPS／毛利率欄位", False
    return pd.DataFrame(out_rows).sort_values("dt", ascending=False).reset_index(drop=True), "FinMind", False


@st.cache_data(ttl=3600, show_spinner=False)
def _fetch_quarterly_financials_fubon(stock_id: str) -> tuple[pd.DataFrame, str]:
    """備援來源：富邦財務比率季表（約近 8 季，欄位解析採寬容比對）。"""
    url = f"https://fubon-ebrokerdj.fbs.com.tw/z/zc/zcr/zcr_{stock_id}.djhtm"
    try:
        resp = _get_session().get(url, timeout=15)
        resp.encoding = "cp950"
        if not resp.ok:
            return pd.DataFrame(), f"富邦財報連線失敗（HTTP {resp.status_code}）"
    except Exception as exc:
        return pd.DataFrame(), f"富邦財報連線失敗：{exc}"

    soup = BeautifulSoup(resp.text, "html.parser")
    q_dates: list[pd.Timestamp] = []
    gm_vals: list[float | None] = []
    eps_vals: list[float | None] = []

    for tr in soup.find_all("tr"):
        cells = [c.get_text(strip=True) for c in tr.find_all(["td", "th"])]
        if len(cells) < 4:
            continue
        head = cells[0].replace(" ", "")
        parsed_hdrs = [_parse_q_header_to_date(c) for c in cells[1:]]
        if sum(1 for x in parsed_hdrs if x is not None) >= 3 and not q_dates:
            q_dates = [x for x in parsed_hdrs if x is not None]
            continue
        if ("營業毛利率" in head or head == "毛利率") and not gm_vals and q_dates:
            gm_vals = [_parse_num_str(c) for c in cells[1 : 1 + len(q_dates)]]
        elif ("每股稅後盈餘" in head or "每股盈餘" in head or head.upper() == "EPS") and not eps_vals and q_dates:
            eps_vals = [_parse_num_str(c) for c in cells[1 : 1 + len(q_dates)]]

    if not q_dates or (not gm_vals and not eps_vals):
        return pd.DataFrame(), "富邦財報解析無資料"

    rows = []
    for i, dt_ts in enumerate(q_dates):
        ev = eps_vals[i] if i < len(eps_vals) else None
        gv = gm_vals[i] if i < len(gm_vals) else None
        if ev is None and gv is None:
            continue
        rows.append({"dt": dt_ts, "q_str": _quarter_label(dt_ts), "eps": ev, "gm": gv})
    if not rows:
        return pd.DataFrame(), "富邦財報無有效季度數值"
    return pd.DataFrame(rows).sort_values("dt", ascending=False).reset_index(drop=True), "富邦zcr(備援)"


def _evaluate_eps_xs(q_df: pd.DataFrame, data_offset: int, max_history: int) -> dict:
    """精準轉譯 XS《EPS 成長動能偵測（位移 + 季度 + 連續性 + 容忍微幅衰退）》邏輯。"""
    base = {
        "eps_ok": False,
        "eps_q": "--",
        "eps_cur": None,
        "eps_pre": None,
        "eps_growth": None,
        "eps_yoy": None,
        "eps_cond": "無資料",
        "eps_consec": 0,
    }
    if q_df is None or q_df.empty:
        return base

    eps_rows = q_df.dropna(subset=["eps"]).sort_values("dt", ascending=False).reset_index(drop=True)
    if len(eps_rows) <= data_offset + 1:
        return base

    eps_vals = [float(v) for v in eps_rows["eps"].tolist()]
    q_str = str(eps_rows.iloc[data_offset]["q_str"])
    eps_cur = eps_vals[data_offset]
    eps_pre = eps_vals[data_offset + 1]
    eps_growth = round(eps_cur - eps_pre, 2)

    eps_ly = eps_vals[data_offset + 4] if len(eps_vals) > data_offset + 4 else 0.0
    eps_yoy = round((eps_cur - eps_ly) / abs(eps_ly) * 100.0, 2) if eps_ly != 0 else 0.0

    cond_neg_to_pos = (eps_pre < 0) and (eps_cur > 0)
    cond_neg_conv = (eps_pre < 0) and (eps_cur < 0) and (eps_cur > eps_pre)
    cond_pos_grow = (eps_pre > 0) and (eps_cur > eps_pre)
    cond_slight_dec = (eps_cur < eps_pre) and (eps_yoy >= -10.0)

    eps_ok = False
    cond_name = "不符合"
    if cond_neg_to_pos:
        eps_ok, cond_name = True, "負轉正"
    elif cond_neg_conv:
        eps_ok, cond_name = True, "負數收斂"
    elif cond_pos_grow:
        eps_ok, cond_name = True, "正數持續成長"
    elif cond_slight_dec:
        eps_ok, cond_name = True, "年增微幅衰退(10%內)"

    consec = 0
    if eps_ok:
        consec = 1
        last_eps = eps_pre
        for i in range(1, max_history + 1):
            hist_idx = data_offset + i + 1
            if hist_idx >= len(eps_vals):
                break
            eps_hist = eps_vals[hist_idx]
            if eps_hist == 0:
                break

            n2p = (eps_hist < 0) and (last_eps > 0)
            nc = (eps_hist < 0) and (last_eps < 0) and (last_eps > eps_hist)
            pg = (eps_hist > 0) and (last_eps > 0) and (last_eps > eps_hist)
            sd = False
            if last_eps < eps_hist:
                ly_idx = data_offset + i + 4
                eps_ly_hist = eps_vals[ly_idx] if ly_idx < len(eps_vals) else 0.0
                yoy_hist = ((last_eps - eps_ly_hist) / abs(eps_ly_hist) * 100.0) if eps_ly_hist != 0 else 0.0
                if yoy_hist >= -10.0:
                    sd = True

            if not (n2p or nc or pg or sd):
                break
            consec += 1
            last_eps = eps_hist

    return {
        "eps_ok": eps_ok,
        "eps_q": q_str,
        "eps_cur": round(eps_cur, 2),
        "eps_pre": round(eps_pre, 2),
        "eps_growth": eps_growth,
        "eps_yoy": eps_yoy,
        "eps_cond": cond_name,
        "eps_consec": int(consec),
    }


def _evaluate_gm_xs(q_df: pd.DataFrame, data_offset: int) -> dict:
    """精準轉譯 XS《營業毛利率成長與穩健偵測（10% 寬容版）》邏輯。"""
    base = {
        "gm_ok": False,
        "gm_q": "--",
        "gm_cur": None,
        "gm_pre": None,
        "gm_status": "無資料",
        "gm_neg_to_pos": 0,
        "gm_chg": None,
    }
    if q_df is None or q_df.empty:
        return base

    gm_rows = q_df.dropna(subset=["gm"]).sort_values("dt", ascending=False).reset_index(drop=True)
    if len(gm_rows) <= data_offset + 1:
        return base

    q_str = str(gm_rows.iloc[data_offset]["q_str"])
    gm_cur = float(gm_rows.iloc[data_offset]["gm"])
    gm_last = float(gm_rows.iloc[data_offset + 1]["gm"])

    gm_ok = False
    gm_status = "不符合"
    if gm_cur > 0:
        if gm_cur >= gm_last:
            gm_ok, gm_status = True, "毛利率季增"
        elif gm_cur >= gm_last * 0.9:
            gm_ok, gm_status = True, "毛利率正常衰退"

    gm_neg_to_pos = 1 if (gm_last < 0 and gm_cur >= 0) else 0
    gm_chg = round(gm_cur - gm_last, 2)

    return {
        "gm_ok": gm_ok,
        "gm_q": q_str,
        "gm_cur": round(gm_cur, 2),
        "gm_pre": round(gm_last, 2),
        "gm_status": gm_status,
        "gm_neg_to_pos": int(gm_neg_to_pos),
        "gm_chg": gm_chg,
    }


# ================= 週集保 & 外資持股比例 =================
@st.cache_data(ttl=3600, show_spinner=False)
def _fetch_tdcc_finmind(
    stock_id: str,
    start_date: date,
    big_min_lots: int,
    retail_max_lots: int,
    token: str = "",
) -> tuple[pd.DataFrame, str, bool]:
    params = {
        "dataset": "TaiwanStockHoldingSharesPer",
        "data_id": stock_id,
        "start_date": start_date.strftime("%Y-%m-%d"),
    }
    if token.strip():
        params["token"] = token.strip()
    try:
        resp = _get_session().get("https://api.finmindtrade.com/api/v4/data", params=params, timeout=18)
        payload = resp.json()
    except Exception as exc:
        return pd.DataFrame(), f"連線失敗：{exc}", False

    status = payload.get("status")
    msg = str(payload.get("msg", ""))
    rate_limited = status in (402, 429) or ("limit" in msg.lower())
    data = payload.get("data") or []
    if status != 200 or not data:
        return pd.DataFrame(), f"FinMind 集保異常（{status}: {msg}）", rate_limited

    df_raw = pd.DataFrame(data)
    if df_raw.empty or "HoldingSharesLevel" not in df_raw.columns:
        return pd.DataFrame(), "FinMind 無集保資料", False

    big_min_shares = big_min_lots * 1000.0
    retail_max_shares = retail_max_lots * 1000.0
    records = []
    for d_str, grp in df_raw.groupby("date", sort=True):
        big_units, big_pct = 0.0, 0.0
        retail_units, retail_pct = 0.0, 0.0
        total_people, total_units = 0, 0.0
        sum_tier_people, sum_tier_units = 0, 0.0
        for _, r in grp.iterrows():
            kind, lo, hi = _parse_level_bounds(r.get("HoldingSharesLevel", ""))
            ppl = int(float(r.get("people", 0) or 0))
            unit = float(r.get("unit", 0) or 0)
            pct = float(r.get("percent", 0) or 0)
            if kind == "total":
                total_people, total_units = ppl, unit
                continue
            if kind == "skip":
                continue
            sum_tier_people += ppl
            sum_tier_units += unit
            if lo >= big_min_shares:
                big_units += unit
                big_pct += pct
            if hi <= retail_max_shares:
                retail_units += unit
                retail_pct += pct
        if total_people <= 0:
            total_people = sum_tier_people
        if total_units <= 0:
            total_units = sum_tier_units
        if total_units > 0:
            big_pct = round(big_units / total_units * 100.0, 2)
            retail_pct = round(retail_units / total_units * 100.0, 2)
        else:
            big_pct = round(big_pct, 2)
            retail_pct = round(retail_pct, 2)
        if big_pct <= 0 or total_people <= 0:
            continue
        records.append(
            {
                "tdcc_dt": pd.to_datetime(d_str).normalize(),
                "big_pct": big_pct,
                "retail_pct": retail_pct,
                "total_people": int(total_people),
            }
        )
    if not records:
        return pd.DataFrame(), "FinMind 無有效集保週資料", False
    out = pd.DataFrame(records).drop_duplicates(subset=["tdcc_dt"], keep="last").sort_values("tdcc_dt").reset_index(drop=True)
    return out, "FinMind", False


@st.cache_data(ttl=3600, show_spinner=False)
def _fetch_tdcc_norway_fallback(stock_id: str) -> tuple[pd.DataFrame, str]:
    url = f"https://norway.twsthr.info/StockHolders.aspx?stock={stock_id}"
    try:
        resp = _get_session().get(url, timeout=16)
        if not resp.ok:
            return pd.DataFrame(), f"HTTP {resp.status_code}"
    except Exception as exc:
        return pd.DataFrame(), str(exc)

    soup = BeautifulSoup(resp.text, "html.parser")
    records = []
    for tr in soup.find_all("tr"):
        tds = [td.get_text(strip=True) for td in tr.find_all("td")]
        if len(tds) < 10:
            continue
        date_cell = next((c for c in tds[:4] if re.fullmatch(r"\d{8}", c)), "")
        if not date_cell:
            continue
        idx = tds.index(date_cell)
        if idx + 6 >= len(tds):
            continue
        total_people = _parse_num_str(tds[idx + 2])
        big_pct = _parse_num_str(tds[idx + 5])
        if None in (total_people, big_pct) or big_pct <= 0 or total_people <= 0:
            continue
        records.append(
            {
                "tdcc_dt": pd.to_datetime(date_cell, format="%Y%m%d").normalize(),
                "big_pct": round(big_pct, 2),
                "retail_pct": round(max(0.0, 100.0 - big_pct), 2),
                "total_people": int(round(total_people)),
            }
        )
    if not records:
        return pd.DataFrame(), "神秘金字塔無資料"
    out = pd.DataFrame(records).drop_duplicates(subset=["tdcc_dt"], keep="last").sort_values("tdcc_dt").reset_index(drop=True)
    return out, "神秘金字塔(備援≥400/<400)"


@st.cache_data(ttl=3600, show_spinner=False)
def _fetch_foreign_shareholding_finmind(stock_id: str, start_date: date, token: str = "") -> tuple[pd.DataFrame, bool]:
    params = {
        "dataset": "TaiwanStockShareholding",
        "data_id": stock_id,
        "start_date": (start_date - timedelta(days=14)).strftime("%Y-%m-%d"),
    }
    if token.strip():
        params["token"] = token.strip()
    try:
        resp = _get_session().get("https://api.finmindtrade.com/api/v4/data", params=params, timeout=16)
        payload = resp.json()
    except Exception:
        return pd.DataFrame(), False

    status = payload.get("status")
    msg = str(payload.get("msg", ""))
    rate_limited = status in (402, 429) or ("limit" in msg.lower())
    data = payload.get("data") or []
    if status != 200 or not data:
        return pd.DataFrame(), rate_limited

    df = pd.DataFrame(data)
    if df.empty or "date" not in df.columns or "ForeignInvestmentSharesRatio" not in df.columns:
        return pd.DataFrame(), False

    df["dt"] = pd.to_datetime(df["date"]).dt.normalize()
    df["fi_pct"] = pd.to_numeric(df["ForeignInvestmentSharesRatio"], errors="coerce")
    if "ForeignInvestmentShares" in df.columns:
        df["fi_lots"] = (pd.to_numeric(df["ForeignInvestmentShares"], errors="coerce") / 1000.0).round(0)
    else:
        df["fi_lots"] = None
    out = df[["dt", "fi_pct", "fi_lots"]].dropna(subset=["fi_pct"]).drop_duplicates(subset=["dt"], keep="last")
    return out.sort_values("dt").reset_index(drop=True), False


def _lookup_fi_on_or_before(fi_df: pd.DataFrame, target_dt: pd.Timestamp) -> tuple[float | None, int | None, str]:
    if fi_df is None or fi_df.empty or target_dt is None:
        return None, None, "--"
    sub = fi_df[fi_df["dt"] <= target_dt]
    if sub.empty:
        return None, None, "--"
    row = sub.iloc[-1]
    pct = round(float(row["fi_pct"]), 2)
    lots = int(round(float(row["fi_lots"]))) if pd.notna(row["fi_lots"]) else None
    return pct, lots, row["dt"].strftime("%Y/%m/%d")


def _compute_tdcc_metrics(
    tdcc_df: pd.DataFrame,
    fi_df: pd.DataFrame,
    ratio_thresh: float,
    detect_weeks: int,
    fi_bulk_item: dict | None = None,
) -> dict:
    """計算腳本 A 連增指標、本週/上週、本月/上月以及對應的外資持股比例變化。"""
    # 自動排除無效 0 值或重複日期（等同 XS 的 base_shift=1，自動避開尚未入庫的當週 N/A）
    df = tdcc_df[(tdcc_df["big_pct"] > 0) & (tdcc_df["total_people"] > 0)].copy()
    df = df.drop_duplicates(subset=["tdcc_dt"], keep="last").sort_values("tdcc_dt").reset_index(drop=True)
    if df.empty:
        return {}

    n = len(df)
    r0 = df.iloc[-1]
    r1 = df.iloc[-2] if n >= 2 else None
    r2 = df.iloc[-3] if n >= 3 else None

    d0 = r0["tdcc_dt"]
    d1 = r1["tdcc_dt"] if r1 is not None else None

    big_wow = round(float(r0["big_pct"] - r1["big_pct"]), 2) if r1 is not None else None
    big_wow_prev = round(float(r1["big_pct"] - r2["big_pct"]), 2) if (r1 is not None and r2 is not None) else None
    big_2w_sum = round(big_wow + big_wow_prev, 2) if (big_wow is not None and big_wow_prev is not None) else None

    # 腳本 A：自動偵測連增週數（從最新有效集保週往回數，上限 detect_weeks）
    consec_up = 0
    l_cum_diff = 0.0
    for i in range(detect_weeks):
        idx_cur = n - 1 - i
        idx_prev = idx_cur - 1
        if idx_prev < 0:
            break
        cur_p = float(df.iloc[idx_cur]["big_pct"])
        prev_p = float(df.iloc[idx_prev]["big_pct"])
        if cur_p > 0 and prev_p > 0:
            diff_i = cur_p - prev_p
            is_up = (diff_i > 0) if ratio_thresh == 0 else (diff_i >= ratio_thresh)
            if is_up:
                consec_up += 1
                l_cum_diff += diff_i
            else:
                break
        else:
            break

    retail_wow = round(float(r0["retail_pct"] - r1["retail_pct"]), 2) if r1 is not None else None
    retail_status = "增加" if (retail_wow or 0) > 0 else ("減少" if (retail_wow or 0) < 0 else "持平")

    tot_wow = int(r0["total_people"] - r1["total_people"]) if r1 is not None else None
    tot_status = "增加" if (tot_wow or 0) > 0 else ("減少" if (tot_wow or 0) < 0 else "持平")

    # 自然月：本月最新集保 vs 上月最後一期集保
    cur_ym = (int(d0.year), int(d0.month))
    prev_m_rows = df[df["tdcc_dt"].apply(lambda ts: (int(ts.year), int(ts.month)) < cur_ym)]
    rm_prev = prev_m_rows.iloc[-1] if not prev_m_rows.empty else None
    dm_prev = rm_prev["tdcc_dt"] if rm_prev is not None else None

    big_mom = round(float(r0["big_pct"] - rm_prev["big_pct"]), 2) if rm_prev is not None else None
    tot_mom = int(r0["total_people"] - rm_prev["total_people"]) if rm_prev is not None else None
    retail_mom = round(float(r0["retail_pct"] - rm_prev["retail_pct"]), 2) if rm_prev is not None else None

    # 外資持股比例（對齊最新一日與集保統計日）
    fi_latest_pct, fi_latest_lots, fi_latest_dt = None, None, "--"
    if fi_df is not None and not fi_df.empty:
        fl = fi_df.iloc[-1]
        fi_latest_pct = round(float(fl["fi_pct"]), 2)
        fi_latest_lots = int(round(float(fl["fi_lots"]))) if pd.notna(fl["fi_lots"]) else None
        fi_latest_dt = fl["dt"].strftime("%Y/%m/%d")
    elif fi_bulk_item:
        fi_latest_pct = fi_bulk_item.get("pct")
        fi_latest_lots = fi_bulk_item.get("lots")
        fi_latest_dt = fi_bulk_item.get("dt_str", "--")

    fi_d0_pct, _, _ = _lookup_fi_on_or_before(fi_df, d0)
    fi_d1_pct, _, _ = _lookup_fi_on_or_before(fi_df, d1)
    fi_dm_pct, _, _ = _lookup_fi_on_or_before(fi_df, dm_prev)

    fi_wow_pt = round(fi_d0_pct - fi_d1_pct, 2) if (fi_d0_pct is not None and fi_d1_pct is not None) else None
    fi_mom_pt = round(fi_d0_pct - fi_dm_pct, 2) if (fi_d0_pct is not None and fi_dm_pct is not None) else None

    return {
        "tdcc_df": df,
        "fi_df": fi_df,
        "tdcc_date": d0.strftime("%Y/%m/%d"),
        "prev_w_date": d1.strftime("%Y/%m/%d") if d1 is not None else "--",
        "prev_m_date": dm_prev.strftime("%Y/%m/%d") if dm_prev is not None else "--",
        "big_pct": round(float(r0["big_pct"]), 2),
        "big_wow": big_wow,
        "big_mom": big_mom,
        "retail_pct": round(float(r0["retail_pct"]), 2),
        "retail_wow": retail_wow,
        "retail_mom": retail_mom,
        "retail_status": retail_status,
        "total_people": int(r0["total_people"]),
        "tot_wow": tot_wow,
        "tot_mom": tot_mom,
        "tot_status": tot_status,
        "consec_up": int(consec_up),
        "l_cum_diff": round(l_cum_diff, 2),
        "big_2w_sum": big_2w_sum,
        "fi_latest_pct": fi_latest_pct,
        "fi_latest_lots": fi_latest_lots,
        "fi_latest_dt": fi_latest_dt,
        "fi_wow_pt": fi_wow_pt,
        "fi_mom_pt": fi_mom_pt,
    }


def _compute_range_diff(
    rec: dict,
    range_mode: str,
    n_weeks: int,
    n_months: int,
    custom_start: date,
    custom_end: date,
) -> dict:
    """依模式二（近 N 週／近 N 月／指定日期範圍）即時重算區間增減，不需重抓資料。"""
    df: pd.DataFrame = rec["tdcc_df"]
    fi_df: pd.DataFrame = rec["fi_df"]
    empty = {
        "r_ok": False,
        "r_start": "--",
        "r_end": "--",
        "r_big_diff": None,
        "r_tot_diff": None,
        "r_retail_diff": None,
        "r_fi_diff": None,
    }
    if df.empty or len(df) < 2:
        return empty

    if range_mode == "近 N 週":
        end_row = df.iloc[-1]
        start_idx = len(df) - 1 - n_weeks
        if start_idx < 0:
            return empty
        start_row = df.iloc[start_idx]
    elif range_mode == "近 N 月":
        end_row = df.iloc[-1]
        ed = end_row["tdcc_dt"]
        total_m = ed.year * 12 + (ed.month - 1) - n_months
        ty, tm = divmod(total_m, 12)
        tm += 1
        sub = df[df["tdcc_dt"].apply(lambda ts: (int(ts.year), int(ts.month)) <= (ty, tm))]
        if sub.empty:
            return empty
        start_row = sub.iloc[-1]
    else:
        sub_end = df[df["tdcc_dt"] <= pd.Timestamp(custom_end)]
        if sub_end.empty:
            return empty
        end_row = sub_end.iloc[-1]
        sub_start = df[df["tdcc_dt"] <= pd.Timestamp(custom_start)]
        if sub_start.empty:
            return empty
        start_row = sub_start.iloc[-1]
        if end_row["tdcc_dt"] <= start_row["tdcc_dt"]:
            return empty

    fi_e, _, _ = _lookup_fi_on_or_before(fi_df, end_row["tdcc_dt"])
    fi_s, _, _ = _lookup_fi_on_or_before(fi_df, start_row["tdcc_dt"])
    fi_diff = round(fi_e - fi_s, 2) if (fi_e is not None and fi_s is not None) else None

    return {
        "r_ok": True,
        "r_start": start_row["tdcc_dt"].strftime("%Y/%m/%d"),
        "r_end": end_row["tdcc_dt"].strftime("%Y/%m/%d"),
        "r_big_diff": round(float(end_row["big_pct"] - start_row["big_pct"]), 2),
        "r_tot_diff": int(end_row["total_people"] - start_row["total_people"]),
        "r_retail_diff": round(float(end_row["retail_pct"] - start_row["retail_pct"]), 2),
        "r_fi_diff": fi_diff,
    }


def _match_dir_threshold(val: float | None, mode: str, thresh: float) -> bool:
    if val is None:
        return False
    if mode == "增加":
        return val > thresh
    if mode == "減少":
        return val < -thresh
    return True


def _jump_to_app6_cb(stock_id: str) -> None:
    st.session_state["app6_stock_input"] = stock_id
    st.session_state["_persist_app6_stock_id"] = stock_id
    st.session_state["app6_freq_mode"] = "還原週線"
    st.session_state["_persist_app6_freq_mode"] = "還原週線"
    st.session_state["app6_range_preset"] = "近 2 年"
    st.session_state["_persist_app6_range_preset"] = "近 2 年"
    st.session_state["page_mode"] = "週集保大戶看盤"


def _jump_to_main_chart_cb(stock_id: str) -> None:
    st.session_state["chart_stock_id"] = stock_id
    st.session_state["_persist_chart_stock_id"] = stock_id
    st.session_state["chart_freq_label"] = "還原週線"
    st.session_state["_persist_chart_freq_label"] = "還原週線"
    st.session_state["chart_range_preset"] = "近 2 年"
    st.session_state["_persist_chart_range_preset"] = "近 2 年"
    st.session_state["page_mode"] = "分點籌碼看盤"


def _worker_fetch_stock(
    sid: str,
    use_eps: bool,
    use_gm: bool,
    data_offset: int,
    max_history: int,
    tdcc_start: date,
    big_lots: int,
    retail_lots: int,
    ratio_thresh: float,
    detect_weeks: int,
    token: str,
    fi_bulk_item: dict | None,
) -> dict:
    res: dict = {"sid": sid, "rate_limited": False, "tdcc_src": "", "fin_src": ""}
    # 階段一：先抓基本面（若勾選 EPS 或毛利率）
    if use_eps or use_gm:
        q_df, fin_src, rl = _fetch_quarterly_financials_finmind(sid, token=token)
        if rl:
            res["rate_limited"] = True
        if q_df.empty:
            q_df, fin_src = _fetch_quarterly_financials_fubon(sid)
        res["fin_src"] = fin_src
        eps_info = _evaluate_eps_xs(q_df, data_offset, max_history)
        gm_info = _evaluate_gm_xs(q_df, data_offset)
        res.update(eps_info)
        res.update(gm_info)
        res["fund_ok"] = (eps_info["eps_ok"] if use_eps else True) and (gm_info["gm_ok"] if use_gm else True)
        if not res["fund_ok"]:
            return res
    else:
        res["fund_ok"] = True
        res.update(_evaluate_eps_xs(pd.DataFrame(), data_offset, max_history))
        res.update(_evaluate_gm_xs(pd.DataFrame(), data_offset))

    # 階段二：僅針對通過基本面的個股抓取週集保與外資持股比例
    tdcc_df, tdcc_src, rl_tdcc = _fetch_tdcc_finmind(sid, tdcc_start, big_lots, retail_lots, token=token)
    if rl_tdcc:
        res["rate_limited"] = True
    if tdcc_df.empty:
        tdcc_df, tdcc_src = _fetch_tdcc_norway_fallback(sid)
    res["tdcc_src"] = tdcc_src
    if tdcc_df.empty:
        return res

    fi_df, rl_fi = _fetch_foreign_shareholding_finmind(sid, tdcc_start, token=token)
    if rl_fi:
        res["rate_limited"] = True

    metrics = _compute_tdcc_metrics(tdcc_df, fi_df, ratio_thresh, detect_weeks, fi_bulk_item=fi_bulk_item)
    res.update(metrics)
    return res


def render_page(*args, **kwargs) -> None:
    _inject_app7_dark_css()
    st.markdown("### 週集保大戶選股（基本面 EPS／毛利率 → 週集保大戶・總人數・外資比例）")

    snap = _load_market_snapshot()

    # 讀取預設 Token（優先 Secrets，其次共用 app6 輸入的 Token）
    default_token = ""
    try:
        default_token = str(st.secrets.get("FINMIND_TOKEN", "")).strip()
    except Exception:
        default_token = ""
    if not default_token:
        default_token = str(st.session_state.get("app6_finmind_token", "")).strip()

    # ================= 左側欄：候選股池與參數 =================
    with st.sidebar:
        st.markdown("#### 基本面與集保參數")
        data_offset = st.selectbox(
            "財報資料位移 (Data_Offset)",
            [0, 1],
            index=0,
            format_func=lambda x: "0：最新一期" if x == 0 else "1：前一季",
            key="app7_data_offset",
        )
        max_history = st.number_input(
            "最大連續搜尋季數 (MaxHistory)", min_value=2, max_value=16, value=10, step=1, key="app7_max_hist"
        )

        st.markdown("---")
        big_lots = st.selectbox(
            "大戶定義張數 (L_param)", [400, 600, 800, 1000], index=0, format_func=lambda x: f"≥ {x} 張", key="app7_L"
        )
        retail_lots = st.selectbox(
            "散戶定義張數 (S_param)",
            [10, 20, 50, 100, 200, 400],
            index=3,
            format_func=lambda x: f"≤ {x} 張" if x < 400 else "< 400 張",
            key="app7_S",
        )
        ratio_thresh = st.number_input(
            "連增單週門檻 ratio (%)",
            min_value=0.0,
            max_value=20.0,
            value=0.0,
            step=0.1,
            format="%.2f",
            help="0 代表 > 0 即算連增；例如填 0.5 代表單週增幅 ≥ 0.5% 才算連增。",
            key="app7_ratio",
        )
        detect_weeks = st.number_input(
            "最大偵測連增週數", min_value=2, max_value=20, value=8, step=1, key="app7_detect_w"
        )

        st.markdown("---")
        st.markdown("#### 候選股池來源")
        pool_mode = st.radio(
            "掃描範圍",
            ["自訂股票代號清單（貼上或上傳）", "全市場成交值前 N 檔", "全市場成交量前 N 檔"],
            key="app7_pool_mode",
        )
        include_etf = st.checkbox("包含 ETF（00 開頭）", value=False, key="app7_include_etf")
        min_vol_lots = st.number_input(
            "成交量大於(張)", min_value=0, max_value=200000, value=300, step=100, key="app7_min_vol"
        )

        custom_text = ""
        uploaded_file = None
        top_n = 100
        if pool_mode == "自訂股票代號清單（貼上或上傳）":
            custom_text = st.text_area(
                "貼上股票代號（空白、逗號或換行分隔）",
                height=120,
                placeholder="例如：\n3035 3090 2330\n6805, 2368, 2382",
                key="app7_custom_stocks",
            )
            uploaded_file = st.file_uploader(
                "或上傳名單檔（CSV / XLSX / TXT）",
                type=["csv", "xlsx", "xls", "txt"],
                key="app7_upload_file",
            )
        else:
            top_n = st.slider(
                "掃描前 N 檔（避免觸發 API 上限）",
                min_value=20,
                max_value=300,
                value=80,
                step=20,
                key="app7_top_n",
            )

        st.markdown("---")
        finmind_token = st.text_input(
            "FinMind Token（建議填寫）",
            value=default_token,
            type="password",
            help="免費帳號每小時 600 次請求；無 Token 容易被限流並退回神秘金字塔（僅支援 ≥400 / <400 張且無完整外資歷史比例）。",
            key="app7_finmind_token",
        )
        if st.button("清除快取", width="stretch", key="app7_clear_cache"):
            st.cache_data.clear()
            st.session_state.pop("app7_scan_cache", None)
            st.rerun()

    # ================= 主畫面步驟一：基本面勾選（先過濾體質） =================
    st.markdown("**步驟 1：基本面條件（優先執行，通過者才會進入週集保與外資比例統計）**")
    f1, f2, f3 = st.columns([1.4, 1.0, 1.6])
    with f1:
        use_eps = st.checkbox("套用 EPS 成長動能篩選（負轉正／收斂／成長／YoY≥-10%）", value=True, key="app7_use_eps")
    with f2:
        min_eps_consec = st.number_input(
            "連續成長至少(季)",
            min_value=1,
            max_value=16,
            value=1,
            step=1,
            key="app7_min_eps_consec",
            disabled=not use_eps,
        )
    with f3:
        use_gm = st.checkbox("套用 營業毛利率穩健篩選（季增／10% 寬容正常衰退）", value=True, key="app7_use_gm")

    # ================= 主畫面步驟二：週集保選股邏輯（模式一／模式二） =================
    st.markdown("**步驟 2：週集保大戶與總持股人數條件（單選／複選皆可，週與月資訊全部保留顯示）**")
    screen_mode = st.radio(
        "集保比較模式",
        ["模式一：本週vs上週／本月vs上月（單選或複選）", "模式二：自訂統計範圍（近 N 週／近 N 月／指定日期）"],
        horizontal=True,
        key="app7_screen_mode",
    )

    today = date.today()
    # 模式一控制項
    chk_big_wm = False
    big_wm_rule = "本週增加"
    big_wm_thresh = 0.0
    chk_tot_wm = False
    tot_wm_rule = "本週減少"
    tot_wm_thresh = 0

    # 模式二控制項
    range_type = "近 N 週"
    n_weeks = 1
    n_months = 1
    custom_start = today - timedelta(days=30)
    custom_end = today
    chk_r_big = False
    r_big_dir = "增加"
    r_big_thresh = 0.0
    chk_r_tot = False
    r_tot_dir = "減少"
    r_tot_thresh = 0
    chk_r_fi = False
    r_fi_dir = "增加"
    r_fi_thresh = 0.0

    if screen_mode.startswith("模式一"):
        c_big, c_tot = st.columns(2)
        with c_big:
            with st.container(border=True):
                chk_big_wm = st.checkbox("1. 篩選大戶增減（單選／複選）", value=True, key="app7_chk_big_wm")
                bc1, bc2 = st.columns([1.3, 1.0])
                with bc1:
                    big_wm_rule = st.selectbox(
                        "大戶增減條件",
                        ["本週增加", "本月增加", "本週且本月雙增", "本週減少", "本月減少", "本週且本月雙減"],
                        index=0,
                        key="app7_big_wm_rule",
                        disabled=not chk_big_wm,
                    )
                with bc2:
                    big_wm_thresh = st.number_input(
                        "門檻(點, 絕對值)",
                        min_value=0.0,
                        max_value=50.0,
                        value=0.0,
                        step=0.1,
                        format="%.2f",
                        key="app7_big_wm_thresh",
                        disabled=not chk_big_wm,
                    )
        with c_tot:
            with st.container(border=True):
                chk_tot_wm = st.checkbox("2. 篩選總持股人數（單選／複選）", value=False, key="app7_chk_tot_wm")
                tc1, tc2 = st.columns([1.3, 1.0])
                with tc1:
                    tot_wm_rule = st.selectbox(
                        "總持股人數條件",
                        ["本週減少", "本月減少", "本週且本月雙減", "本週增加", "本月增加", "本週且本月雙增"],
                        index=0,
                        key="app7_tot_wm_rule",
                        disabled=not chk_tot_wm,
                    )
                with tc2:
                    tot_wm_thresh = st.number_input(
                        "門檻(人, 絕對值)",
                        min_value=0,
                        max_value=500000,
                        value=0,
                        step=50,
                        key="app7_tot_wm_thresh",
                        disabled=not chk_tot_wm,
                    )
    else:
        r_top1, r_top2, r_top3 = st.columns([1.4, 1.2, 1.4])
        with r_top1:
            range_type = st.radio(
                "統計方式", ["近 N 週", "近 N 月", "指定日期範圍"], horizontal=True, key="app7_range_type"
            )
        if range_type == "近 N 週":
            with r_top2:
                n_weeks = st.selectbox(
                    "統計週數", list(range(1, 27)), index=0, format_func=lambda x: f"近 {x} 週", key="app7_n_weeks"
                )
        elif range_type == "近 N 月":
            with r_top2:
                n_months = st.selectbox(
                    "統計月數", list(range(1, 13)), index=0, format_func=lambda x: f"近 {x} 月", key="app7_n_months"
                )
        else:
            with r_top2:
                custom_start = st.date_input("起始日期", value=today - timedelta(days=30), key="app7_r_start")
            with r_top3:
                custom_end = st.date_input("結束日期", value=today, key="app7_r_end")

        rc1, rc2, rc3 = st.columns(3)
        with rc1:
            with st.container(border=True):
                chk_r_big = st.checkbox("篩選大戶區間增減", value=True, key="app7_chk_r_big")
                r_big_dir = st.radio("方向 ", ["增加", "減少"], horizontal=True, key="app7_r_big_dir", disabled=not chk_r_big)
                r_big_thresh = st.number_input(
                    "門檻(點)", min_value=0.0, max_value=50.0, value=0.0, step=0.1, format="%.2f",
                    key="app7_r_big_thresh", disabled=not chk_r_big
                )
        with rc2:
            with st.container(border=True):
                chk_r_tot = st.checkbox("篩選總人數區間增減", value=False, key="app7_chk_r_tot")
                r_tot_dir = st.radio("方向  ", ["減少", "增加"], horizontal=True, key="app7_r_tot_dir", disabled=not chk_r_tot)
                r_tot_thresh = st.number_input(
                    "門檻(人)", min_value=0, max_value=500000, value=0, step=50,
                    key="app7_r_tot_thresh", disabled=not chk_r_tot
                )
        with rc3:
            with st.container(border=True):
                chk_r_fi = st.checkbox("篩選外資區間增減", value=False, key="app7_chk_r_fi")
                r_fi_dir = st.radio("方向   ", ["增加", "減少"], horizontal=True, key="app7_r_fi_dir", disabled=not chk_r_fi)
                r_fi_thresh = st.number_input(
                    "門檻(pt)", min_value=0.0, max_value=50.0, value=0.0, step=0.1, format="%.2f",
                    key="app7_r_fi_thresh", disabled=not chk_r_fi
                )

    # ================= 步驟三：排序與啟動掃描 =================
    sort_options = [
        "大戶週增減(pt)",
        "大戶月增減(pt)",
        "總人數週增減(人)",
        "總人數月增減(人)",
        "大戶連增週數",
        "連n週大戶合計(點)",
        "外資週增減(pt)",
        "外資月增減(pt)",
        "外資最新持股比例(%)",
        "雙重綜合（大戶週增＋總人數週減）",
    ]
    if not screen_mode.startswith("模式一"):
        sort_options = ["大戶區間增減(pt)", "總人數區間增減(人)", "外資區間增減(pt)"] + sort_options

    s1, s2, s3 = st.columns([1.8, 1.2, 1.5])
    with s1:
        sort_by = st.selectbox("排序依據", sort_options, index=0, key="app7_sort_by")
    with s2:
        default_asc = 1 if ("人數" in sort_by and "雙重" not in sort_by) else 0
        sort_dir = st.radio("排序方向", ["由大到小", "由小到大"], index=default_asc, horizontal=True, key="app7_sort_dir")
    with s3:
        st.markdown("<div style='height:26px;'></div>", unsafe_allow_html=True)
        run_scan = st.button("開始執行週集保大戶選股", type="primary", width="stretch", key="app7_run_btn")

    # 動態決定需要回溯抓多久的集保歷史
    need_days = 150  # 至少涵蓋 8~12 週與跨月比較
    if not screen_mode.startswith("模式一"):
        if range_type == "近 N 週":
            need_days = max(need_days, n_weeks * 8 + 45)
        elif range_type == "近 N 月":
            need_days = max(need_days, n_months * 32 + 60)
        else:
            need_days = max(need_days, (today - custom_start).days + 45)
    tdcc_start = today - timedelta(days=need_days)

    scan_sig = (
        pool_mode,
        include_etf,
        int(min_vol_lots),
        top_n,
        custom_text.strip(),
        uploaded_file.name if uploaded_file is not None else "",
        big_lots,
        retail_lots,
        float(ratio_thresh),
        int(detect_weeks),
        data_offset,
        int(max_history),
        use_eps,
        use_gm,
        tdcc_start,
    )

    # ================= 執行掃描 =================
    if run_scan:
        with st.status("正在執行【基本面 → 週集保大戶 → 外資持股比例】分階段掃描...", expanded=True) as status:
            if pool_mode.startswith("自訂"):
                sids = _parse_custom_stocks(custom_text)
                if uploaded_file is not None:
                    sids = list(dict.fromkeys(sids + _load_uploaded_stocks(uploaded_file)))
                if not sids:
                    status.update(label="請貼上或上傳至少 1 檔股票代號。", state="error")
                    return
                if not include_etf:
                    sids = [s for s in sids if not s.startswith("00")]
                if int(min_vol_lots) > 0:
                    before_cnt = len(sids)
                    sids = [s for s in sids if (snap.get(s, {}).get("vol_lots") or 0) > int(min_vol_lots)]
                    st.write(f"已依成交量 > {int(min_vol_lots)} 張濾除 {before_cnt - len(sids)} 檔。")
            else:
                key_metric = "trade_val" if "成交值" in pool_mode else "vol_lots"
                eligible = []
                for sid, info in snap.items():
                    if not re.fullmatch(r"\d{4,6}[A-Za-z]?", sid):
                        continue
                    if not include_etf and sid.startswith("00"):
                        continue
                    vl = info.get("vol_lots") or 0
                    if int(min_vol_lots) > 0 and vl <= int(min_vol_lots):
                        continue
                    mv = info.get(key_metric) or 0
                    eligible.append((sid, mv))
                eligible.sort(key=lambda x: x[1], reverse=True)
                sids = [sid for sid, _ in eligible[:top_n]]

            if not sids:
                status.update(label="候選股池為空，請調整名單或調低成交量門檻。", state="error")
                return

            st.write(f"步驟 1/2：讀取上市外資最新持股批次快照（零 Token 備援）並開始掃描 **{len(sids)}** 檔...")
            fi_bulk_map, fi_bulk_dt = _fetch_twse_latest_foreign_bulk()

            prog = st.progress(0.0)
            results: list[dict] = []
            rate_limited_any = False
            fund_pass_cnt = 0
            done_cnt = 0

            with ThreadPoolExecutor(max_workers=4) as ex:
                futs = {
                    ex.submit(
                        _worker_fetch_stock,
                        sid,
                        use_eps,
                        use_gm,
                        data_offset,
                        int(max_history),
                        tdcc_start,
                        big_lots,
                        retail_lots,
                        float(ratio_thresh),
                        int(detect_weeks),
                        finmind_token,
                        fi_bulk_map.get(sid),
                    ): sid
                    for sid in sids
                }
                for fut in as_completed(futs):
                    done_cnt += 1
                    prog.progress(done_cnt / len(sids))
                    try:
                        rec = fut.result()
                    except Exception:
                        continue
                    if rec.get("rate_limited"):
                        rate_limited_any = True
                    if rec.get("fund_ok"):
                        fund_pass_cnt += 1
                        if "tdcc_df" in rec:
                            results.append(rec)

            st.session_state["app7_scan_cache"] = {
                "sig": scan_sig,
                "scanned_cnt": len(sids),
                "fund_pass_cnt": fund_pass_cnt,
                "records": results,
                "rate_limited": rate_limited_any,
                "fi_bulk_dt": fi_bulk_dt,
                "scanned_at": time.strftime("%H:%M:%S"),
                "tdcc_start": tdcc_start,
            }
            status.update(
                label=(
                    f"掃描完成！共掃描 {len(sids)} 檔 → 基本面過關 {fund_pass_cnt} 檔 → "
                    f"成功取得週集保 {len(results)} 檔。"
                ),
                state="complete",
                expanded=False,
            )

    # ================= 篩選與結果呈現（即時套用免重抓） =================
    cache = st.session_state.get("app7_scan_cache")
    if not cache:
        st.markdown(
            '<div style="background:#131B29;border:1px solid #2B4570;color:#DCE7F9;padding:12px 14px;border-radius:6px;font-size:14px;">'
            '設定好基本面與集保條件後，請點擊「<b>開始執行週集保大戶選股</b>」。'
            "（貼心提醒：若需完整季財報、自訂 400/100 張門檻與歷史外資比例，建議於左側欄填入免費 FinMind Token。）"
            "</div>",
            unsafe_allow_html=True,
        )
        return

    if cache["tdcc_start"] > tdcc_start:
        st.markdown(
            '<div style="background:#291F0D;border:1px solid #8C6D1F;color:#FFE082;padding:10px 14px;border-radius:6px;font-size:13.5px;margin-bottom:8px;">'
            "你選擇的統計範圍早於上次抓取起日，請重新點擊「<b>開始執行週集保大戶選股</b>」補抓歷史資料。"
            "</div>",
            unsafe_allow_html=True,
        )

    if cache.get("rate_limited"):
        st.markdown(
            '<div style="background:#291F0D;border:1px solid #8C6D1F;color:#FFE082;padding:10px 14px;border-radius:6px;font-size:13.5px;margin-bottom:8px;">'
            "偵測到 FinMind 免費額度達上限：部分個股已自動切換為備援來源（神秘金字塔 ≥400/&lt;400 張、富邦財報、證交所最新外資），"
            "建議於左側欄填入免費 FinMind Token 或分批縮小名單。"
            "</div>",
            unsafe_allow_html=True,
        )

    rows = []
    tdcc_dates_seen = set()
    prev_w_seen = set()
    prev_m_seen = set()
    r_span_seen = set()
    fallback_cnt = 0

    for rec in cache["records"]:
        sid = rec["sid"]
        if use_eps and rec.get("eps_consec", 0) < int(min_eps_consec):
            continue

        if "神秘金字塔" in str(rec.get("tdcc_src", "")):
            fallback_cnt += 1

        tdcc_dates_seen.add(rec["tdcc_date"])
        prev_w_seen.add(rec["prev_w_date"])
        prev_m_seen.add(rec["prev_m_date"])

        if screen_mode.startswith("模式一"):
            big_ok = True
            if chk_big_wm:
                bw, bm = rec["big_wow"], rec["big_mom"]
                if big_wm_rule == "本週增加":
                    big_ok = _match_dir_threshold(bw, "增加", big_wm_thresh)
                elif big_wm_rule == "本月增加":
                    big_ok = _match_dir_threshold(bm, "增加", big_wm_thresh)
                elif big_wm_rule == "本週且本月雙增":
                    big_ok = _match_dir_threshold(bw, "增加", big_wm_thresh) and _match_dir_threshold(bm, "增加", big_wm_thresh)
                elif big_wm_rule == "本週減少":
                    big_ok = _match_dir_threshold(bw, "減少", big_wm_thresh)
                elif big_wm_rule == "本月減少":
                    big_ok = _match_dir_threshold(bm, "減少", big_wm_thresh)
                elif big_wm_rule == "本週且本月雙減":
                    big_ok = _match_dir_threshold(bw, "減少", big_wm_thresh) and _match_dir_threshold(bm, "減少", big_wm_thresh)

            tot_ok = True
            if chk_tot_wm:
                tw, tm = rec["tot_wow"], rec["tot_mom"]
                if tot_wm_rule == "本週減少":
                    tot_ok = _match_dir_threshold(tw, "減少", tot_wm_thresh)
                elif tot_wm_rule == "本月減少":
                    tot_ok = _match_dir_threshold(tm, "減少", tot_wm_thresh)
                elif tot_wm_rule == "本週且本月雙減":
                    tot_ok = _match_dir_threshold(tw, "減少", tot_wm_thresh) and _match_dir_threshold(tm, "減少", tot_wm_thresh)
                elif tot_wm_rule == "本週增加":
                    tot_ok = _match_dir_threshold(tw, "增加", tot_wm_thresh)
                elif tot_wm_rule == "本月增加":
                    tot_ok = _match_dir_threshold(tm, "增加", tot_wm_thresh)
                elif tot_wm_rule == "本週且本月雙增":
                    tot_ok = _match_dir_threshold(tw, "增加", tot_wm_thresh) and _match_dir_threshold(tm, "增加", tot_wm_thresh)

            if not (big_ok and tot_ok):
                continue
            r_info = {"r_ok": True, "r_start": "--", "r_end": "--", "r_big_diff": None, "r_tot_diff": None, "r_retail_diff": None, "r_fi_diff": None}
        else:
            r_info = _compute_range_diff(rec, range_type, int(n_weeks), int(n_months), custom_start, custom_end)
            if not r_info["r_ok"]:
                continue
            r_span_seen.add(f"{r_info['r_start']}→{r_info['r_end']}")
            if chk_r_big and not _match_dir_threshold(r_info["r_big_diff"], r_big_dir, r_big_thresh):
                continue
            if chk_r_tot and not _match_dir_threshold(r_info["r_tot_diff"], r_tot_dir, r_tot_thresh):
                continue
            if chk_r_fi and not _match_dir_threshold(r_info["r_fi_diff"], r_fi_dir, r_fi_thresh):
                continue

        info = snap.get(sid, {})
        row = {
            "代號": sid,
            "股名": info.get("name", ""),
            "市場": "上市" if info.get("market") == "TW" else ("上櫃" if info.get("market") == "TWO" else ""),
            "收盤": round(float(info["close"]), 2) if info.get("close") is not None else None,
            "成交量(張)": info.get("vol_lots"),
            # 固定顯示「週」與「月」全部集保資訊
            "大戶比例(%)": rec["big_pct"],
            "大戶週增減(pt)": rec["big_wow"],
            "大戶月增減(pt)": rec["big_mom"],
            "總持股人數": rec["total_people"],
            "總人數週增減(人)": rec["tot_wow"],
            "總人數月增減(人)": rec["tot_mom"],
        }
        if not screen_mode.startswith("模式一"):
            row["區間起訖"] = f"{r_info['r_start']}→{r_info['r_end']}"
            row["大戶區間增減(pt)"] = r_info["r_big_diff"]
            row["總人數區間增減(人)"] = r_info["r_tot_diff"]
            row["外資區間增減(pt)"] = r_info["r_fi_diff"]

        # 外資持股比例
        row["外資最新持股比例(%)"] = rec["fi_latest_pct"]
        row["外資週增減(pt)"] = rec["fi_wow_pt"]
        row["外資月增減(pt)"] = rec["fi_mom_pt"]
        row["外資持股張數"] = rec["fi_latest_lots"]

        # 腳本 A（1~8 純顯示欄位）
        row["大戶連增週數"] = rec["consec_up"]
        row["連n週大戶合計(點)"] = rec["l_cum_diff"]
        row["連2週大戶合計(點)"] = rec["big_2w_sum"]
        row["散戶增減(點)"] = rec["retail_wow"]
        row["散戶增減狀態"] = rec["retail_status"]
        row["總人數增減狀態"] = rec["tot_status"]
        row["最新集保日期"] = rec["tdcc_date"]

        # 腳本 1：EPS（1~7 欄位）
        row["EPS季度"] = rec["eps_q"]
        row["本季 EPS"] = rec["eps_cur"]
        row["上一季 EPS"] = rec["eps_pre"]
        row["EPS 季增(元)"] = rec["eps_growth"]
        row["EPS 年增率(%)"] = rec["eps_yoy"]
        row["EPS 篩選條件"] = rec["eps_cond"]
        row["連續n季成長"] = rec["eps_consec"]

        # 腳本 2：營業毛利率（1~6 欄位）
        row["毛利率季度"] = rec["gm_q"]
        row["本季營業毛利率%"] = rec["gm_cur"]
        row["上季營業毛利率%"] = rec["gm_pre"]
        row["毛利率狀態"] = rec["gm_status"]
        row["毛利率負轉正"] = rec["gm_neg_to_pos"]
        row["毛利率季變動(pt)"] = rec["gm_chg"]

        rows.append(row)

    latest_tdcc_txt = "、".join(sorted(tdcc_dates_seen)[:2]) if tdcc_dates_seen else "--"
    prev_w_txt = "、".join(sorted(prev_w_seen - {"--"})[:2]) if (prev_w_seen - {"--"}) else "--"
    prev_m_txt = "、".join(sorted(prev_m_seen - {"--"})[:2]) if (prev_m_seen - {"--"}) else "--"
    span_info = f" ｜ 區間：{html_lib.escape('、'.join(sorted(r_span_seen)[:2]))}" if r_span_seen else ""
    fb_note = f"（含備援集保 {fallback_cnt} 檔）" if fallback_cnt > 0 else "（FinMind 完整分級）"

    st.markdown(
        f'<div style="color:#E8EAED;font-size:13.5px;margin:4px 0 8px 0;">'
        f'<b>實際集保基準：</b><span style="background:#1B2230;border:1px solid #364154;color:#90CAF9;padding:2px 7px;border-radius:4px;">'
        f'最新 {html_lib.escape(latest_tdcc_txt)} ｜ 週比 {html_lib.escape(prev_w_txt)} ｜ 月比 {html_lib.escape(prev_m_txt)}{span_info}</span>'
        f' ｜ <b>結果：</b><span style="background:#1B2230;border:1px solid #364154;color:#FFD54F;font-weight:700;padding:2px 7px;border-radius:4px;">{len(rows)} 檔</span>'
        f' <span style="color:#9AA0A6;font-size:12px;">（掃描 {cache["scanned_cnt"]} → 基本面過關 {cache["fund_pass_cnt"]} → {html_lib.escape(fb_note)}・{html_lib.escape(cache["scanned_at"])}）</span>'
        f"</div>",
        unsafe_allow_html=True,
    )

    if not rows:
        st.markdown(
            '<div style="background:#291F0D;border:1px solid #8C6D1F;color:#FFE082;padding:12px 14px;border-radius:6px;font-size:14px;">'
            "目前條件下篩選出 <b>0 檔</b>，請嘗試放寬門檻、改為單選，或取消其中一項基本面勾選。"
            "</div>",
            unsafe_allow_html=True,
        )
        return

    res_df = pd.DataFrame(rows)
    ascending = sort_dir == "由小到大"
    if sort_by == "雙重綜合（大戶週增＋總人數週減）":
        r_big = res_df["大戶週增減(pt)"].rank(ascending=False, na_option="bottom")
        r_tot = res_df["總人數週增減(人)"].rank(ascending=True, na_option="bottom")
        res_df["_combo"] = (r_big + r_tot) / 2.0
        res_df = res_df.sort_values("_combo", ascending=not ascending).drop(columns=["_combo"]).reset_index(drop=True)
    elif sort_by in res_df.columns:
        res_df = res_df.sort_values(sort_by, ascending=ascending, na_position="last").reset_index(drop=True)

    # 快速跳轉看盤 & 下載
    j1, j2, j3, j4 = st.columns([2.2, 1.4, 1.4, 1.0])
    with j1:
        pick_opts = [f"{r['代號']} {r['股名']}".strip() for _, r in res_df.iterrows()]
        picked = st.selectbox("選擇個股前往看盤", pick_opts, label_visibility="collapsed", key="app7_jump_pick")
        picked_code = picked.split()[0]
    with j2:
        st.button("前往週集保看盤(app6)", on_click=_jump_to_app6_cb, args=(picked_code,), width="stretch", key="app7_go_app6")
    with j3:
        st.button("前往分點籌碼看盤", on_click=_jump_to_main_chart_cb, args=(picked_code,), width="stretch", key="app7_go_main")
    with j4:
        csv_bytes = res_df.to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig")
        st.download_button(
            "下載 CSV",
            data=csv_bytes,
            file_name=f"週集保大戶選股_{latest_tdcc_txt.replace('/', '')}.csv",
            mime="text/csv",
            width="stretch",
            key="app7_dl_csv",
        )

    st.dataframe(res_df, width="stretch", hide_index=True, height=580)

    with st.expander(f"快速複製代號（共 {len(res_df)} 檔，可貼入 XQ 觀察名單）"):
        st.code("\n".join(f"{sid}.TW" for sid in res_df["代號"].tolist()), language="text")
