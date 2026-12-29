import html as html_lib
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta

import pandas as pd
import requests
import streamlit as st
import yfinance as yf
from bs4 import BeautifulSoup

import common

_THREAD_LOCAL = threading.local()


def _get_session() -> requests.Session:
    if not hasattr(_THREAD_LOCAL, "session"):
        s = requests.Session()
        s.headers.update(common.HEADERS)
        _THREAD_LOCAL.session = s
    return _THREAD_LOCAL.session


def _inject_app5_dark_css() -> None:
    """修正深色主題下 textarea 白底白字與系統提示框反白問題。"""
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


def _first_day_months_ago(ref_date: date, months_ago: int) -> date:
    total_m = ref_date.year * 12 + (ref_date.month - 1) - months_ago
    y, m = divmod(total_m, 12)
    return date(y, m + 1, 1)


def _calendar_week_sun(d: date) -> date:
    """回傳該日期所屬自然月曆列（週日～週六）的週日日期。"""
    return d - timedelta(days=(d.weekday() + 1) % 7)


def _compute_period_key(dt_series: pd.Series, freq: str) -> pd.Series:
    if freq == "W":
        # 自然月曆週：週日～週六
        return dt_series.apply(lambda ts: _calendar_week_sun(ts.date()).strftime("%Y/%m/%d"))
    if freq == "M":
        # 自然月曆月：1 號～月底
        return dt_series.dt.strftime("%Y/%m")
    return dt_series.dt.strftime("%Y/%m/%d")


def _fmt_kdate_list(kdates: list[str]) -> str:
    """將前 N 根 K 棒日期簡潔格式化（3 根內全列，超過則顯示起訖）。"""
    if not kdates:
        return "--"
    if len(kdates) <= 3:
        return "、".join(kdates)
    return f"{kdates[0]}～{kdates[-1]}（共{len(kdates)}根）"


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_tw_trading_dates(start_date: date, end_date: date) -> list[str]:
    """取得台股實際交易日曆（對應主圖 K 棒日期，無進出日補 0）。"""
    dates_set: set[str] = set()
    for sym in ("^TWII", "0050.TW", "2330.TW"):
        try:
            raw = yf.Ticker(sym).history(
                start=(start_date - timedelta(days=5)).strftime("%Y-%m-%d"),
                end=(end_date + timedelta(days=2)).strftime("%Y-%m-%d"),
                auto_adjust=False,
            )
            if not raw.empty:
                idx = pd.to_datetime(raw.index).tz_localize(None).normalize()
                for ts in idx:
                    if pd.Timestamp(start_date) <= ts <= pd.Timestamp(end_date):
                        dates_set.add(ts.strftime("%Y/%m/%d"))
                if len(dates_set) >= 10:
                    break
        except Exception:
            continue

    directory = common.fetch_tw_stock_directory()
    for info in directory.values():
        ds = info.get("date_str")
        if ds and start_date.strftime("%Y/%m/%d") <= ds <= end_date.strftime("%Y/%m/%d"):
            dates_set.add(ds)
            break

    return sorted(dates_set)


@st.cache_data(ttl=1800, show_spinner=False)
def _load_market_volume_lots() -> dict[str, int]:
    """取得全市場最新一日成交量（單位：張）。"""
    directory = common.fetch_tw_stock_directory()
    vol_lots: dict[str, int] = {}

    for sid, info in directory.items():
        v = info.get("volume")
        if v is not None:
            try:
                vol_lots[sid.upper()] = int(round(float(v) / 1000.0))
            except (TypeError, ValueError):
                continue

    if len(vol_lots) < 1200:
        with ThreadPoolExecutor(max_workers=2) as ex:
            f_twse = ex.submit(
                common.fetch_json_safe,
                "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL",
            )
            f_tpex = ex.submit(
                common.fetch_json_safe,
                "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes",
            )
            twse_rows = f_twse.result() or []
            tpex_rows = f_tpex.result() or []

        for row in twse_rows:
            if isinstance(row, dict):
                code = str(row.get("Code", "")).strip().upper()
                tv = common.safe_float(row.get("TradeVolume"))
                if code and tv is not None:
                    vol_lots.setdefault(code, int(round(tv / 1000.0)))

        for row in tpex_rows:
            if isinstance(row, dict):
                code = str(row.get("SecuritiesCompanyCode", "")).strip().upper()
                ts = common.safe_float(row.get("TradingShares"))
                if code and ts is not None:
                    vol_lots.setdefault(code, int(round(ts / 1000.0)))

    return vol_lots


def _build_kbar_dates_map(trading_dates: list[str]) -> tuple[list[str], list[str], list[str]]:
    """從交易日曆推出主圖的日／週／月 K 棒日期（每期最後一個交易日）。"""
    if not trading_dates:
        return [], [], []
    dt_s = pd.Series(pd.to_datetime(trading_dates))
    df_cal = pd.DataFrame(
        {
            "d": trading_dates,
            "wk": _compute_period_key(dt_s, "W").values,
            "mo": _compute_period_key(dt_s, "M").values,
        }
    )
    d_kdates = trading_dates
    w_kdates = df_cal.groupby("wk", sort=False)["d"].last().tolist()
    m_kdates = df_cal.groupby("mo", sort=False)["d"].last().tolist()
    return d_kdates, w_kdates, m_kdates


def _plan_dynamic_fetch(
    trading_dates: list[str],
    use_day: bool,
    day_n: int,
    day_op: str,
    use_week: bool,
    week_n: int,
    week_op: str,
    use_month: bool,
    month_n: int,
    month_op: str,
    use_sum_day: bool,
    sum_day_n: int,
    sum_day_side: str,
    sum_day_min: int,
    use_sum_week: bool,
    sum_week_n: int,
    sum_week_side: str,
    sum_week_min: int,
    use_sum_month: bool,
    sum_month_n: int,
    sum_month_side: str,
    sum_month_min: int,
) -> tuple[date, tuple[int, ...], str, list[str]]:
    """依勾選週期（含原累計突破與新增合計邏輯）動態計算最小必要抓取起日、zgb0 榜單天期與預覽文字。"""
    today = date.today()
    starts: list[date] = []
    zgb_set: set[int] = set()
    desc_parts: list[str] = []
    preview_parts: list[str] = []

    d_kdates, w_kdates, m_kdates = _build_kbar_dates_map(trading_dates)
    dt_list = [pd.Timestamp(d).date() for d in trading_dates] if trading_dates else [today]
    cal_weeks = sorted({_calendar_week_sun(d) for d in dt_list})
    cal_months = sorted({(d.year, d.month) for d in dt_list})

    first_day_of_week = (
        len(dt_list) >= 2
        and _calendar_week_sun(dt_list[-1]) != _calendar_week_sun(dt_list[-2])
    )
    first_day_of_month = (
        len(dt_list) >= 2
        and (dt_list[-1].year, dt_list[-1].month) != (dt_list[-2].year, dt_list[-2].month)
    )

    # ---------- 原條件：累計買賣超突破／跌破 ----------
    if use_day:
        need_bars = day_n + 2  # 多留 1 日防盤前最新日分點尚未公告
        if len(d_kdates) >= need_bars:
            d_start = pd.Timestamp(d_kdates[-need_bars]).date()
        else:
            d_start = today - timedelta(days=day_n * 2 + 7)
        starts.append(d_start)
        if day_n == 1:
            zgb_set.update((1,))
        elif day_n <= 4:
            zgb_set.update((1, 5))
        else:
            zgb_set.update((1, 5, 10))
        desc_parts.append(f"日K累計{day_op}近{day_n}日")
        if len(d_kdates) >= day_n + 1:
            prev_ks = d_kdates[-(day_n + 1) : -1]
            preview_parts.append(f"日K：{d_kdates[-1]} 累計{day_op} {_fmt_kdate_list(prev_ks)}")

    if use_week:
        need_weeks = week_n + (2 if first_day_of_week else 1)
        if len(cal_weeks) >= need_weeks:
            w_start = cal_weeks[-need_weeks]
        else:
            w_start = _calendar_week_sun(today) - timedelta(weeks=need_weeks)
        starts.append(w_start)

        if week_n == 1:
            zgb_set.update((1, 5))
        elif week_n <= 4:
            zgb_set.update((1, 5, 20))
        else:
            zgb_set.update((1, 5, 20, 60))
        desc_parts.append(f"週K累計{week_op}近{week_n}週")
        if len(w_kdates) >= week_n + 1:
            prev_ks = w_kdates[-(week_n + 1) : -1]
            preview_parts.append(f"週K：{w_kdates[-1]} 累計{week_op} {_fmt_kdate_list(prev_ks)}")

    if use_month:
        need_months = month_n + (2 if first_day_of_month else 1)
        if len(cal_months) >= need_months:
            y0, m0 = cal_months[-need_months]
            m_start = date(y0, m0, 1)
        else:
            m_start = _first_day_months_ago(today, need_months)
        starts.append(m_start)

        if month_n == 1:
            zgb_set.update((1, 5, 20))
        else:
            zgb_set.update((1, 5, 20, 60))
        desc_parts.append(f"月K累計{month_op}近{month_n}月")
        if len(m_kdates) >= month_n + 1:
            prev_ks = m_kdates[-(month_n + 1) : -1]
            preview_parts.append(f"月K：{m_kdates[-1]} 累計{month_op} {_fmt_kdate_list(prev_ks)}")

    # ---------- 新增條件：區間合計買賣超 ----------
    if use_sum_day:
        need_bars = sum_day_n + 2
        if len(d_kdates) >= need_bars:
            sd_start = pd.Timestamp(d_kdates[-need_bars]).date()
        else:
            sd_start = today - timedelta(days=sum_day_n * 2 + 7)
        starts.append(sd_start)
        if sum_day_n == 1:
            zgb_set.update((1,))
        elif sum_day_n <= 5:
            zgb_set.update((1, 5))
        elif sum_day_n <= 10:
            zgb_set.update((1, 5, 10))
        elif sum_day_n <= 20:
            zgb_set.update((1, 5, 10, 20))
        else:
            zgb_set.update((1, 5, 20, 60))
        desc_parts.append(f"近{sum_day_n}日合計{sum_day_side}>{sum_day_min}")
        if len(d_kdates) >= sum_day_n:
            sum_ks = d_kdates[-sum_day_n:]
            preview_parts.append(f"日合計({_fmt_kdate_list(sum_ks)}) {sum_day_side}>{sum_day_min}張")

    if use_sum_week:
        need_weeks = sum_week_n + 1
        if len(cal_weeks) >= need_weeks:
            sw_start = cal_weeks[-need_weeks]
        else:
            sw_start = _calendar_week_sun(today) - timedelta(weeks=need_weeks)
        starts.append(sw_start)
        if sum_week_n == 1:
            zgb_set.update((1, 5))
        elif sum_week_n <= 4:
            zgb_set.update((1, 5, 20))
        else:
            zgb_set.update((1, 5, 20, 60))
        desc_parts.append(f"近{sum_week_n}週合計{sum_week_side}>{sum_week_min}")
        if len(w_kdates) >= sum_week_n:
            sum_ks = w_kdates[-sum_week_n:]
            preview_parts.append(f"週合計({_fmt_kdate_list(sum_ks)}) {sum_week_side}>{sum_week_min}張")

    if use_sum_month:
        need_months = sum_month_n + 1
        if len(cal_months) >= need_months:
            y0, m0 = cal_months[-need_months]
            sm_start = date(y0, m0, 1)
        else:
            sm_start = _first_day_months_ago(today, need_months)
        starts.append(sm_start)
        if sum_month_n == 1:
            zgb_set.update((1, 5, 20))
        else:
            zgb_set.update((1, 5, 20, 60))
        desc_parts.append(f"近{sum_month_n}月合計{sum_month_side}>{sum_month_min}")
        if len(m_kdates) >= sum_month_n:
            sum_ks = m_kdates[-sum_month_n:]
            preview_parts.append(
                f"月合計({_fmt_kdate_list([k[:7] for k in sum_ks])}) {sum_month_side}>{sum_month_min}張"
            )

    fetch_start = min(starts) if starts else (today - timedelta(days=7))
    zgb_days = tuple(sorted(zgb_set)) if zgb_set else (1,)
    return fetch_start, zgb_days, " ＋ ".join(desc_parts), preview_parts


def _parse_int_cell(text: str) -> int | None:
    s = text.replace(",", "").replace("+", "").strip()
    if not s or s in ("--", "-", "N/A"):
        return None
    try:
        return int(float(s))
    except ValueError:
        return None


def _build_fubon_param_candidates(
    bhid: str, branch_param: str, branch_display_code: str
) -> tuple[list[str], list[str]]:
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
    return bhid_cands, b_cands


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_zgb_candidates(bhid: str, branch_param: str, branch_display_code: str, days: int) -> dict[str, int]:
    """從富邦 zgb0 抓取單一分點近 N 日買賣超排行，回傳 {stock_id: abs_net}。"""
    bhid_cands, b_cands = _build_fubon_param_candidates(bhid, branch_param, branch_display_code)
    sess = _get_session()

    for bh_try in bhid_cands:
        for b_try in b_cands:
            url = f"https://fubon-ebrokerdj.fbs.com.tw/z/zg/zgb/zgb0.djhtm?a={bh_try}&b={b_try}&c=E&d={days}"
            try:
                resp = sess.get(url, timeout=12)
                resp.encoding = "cp950"
                if not resp.ok:
                    continue
            except requests.RequestException:
                continue

            soup = BeautifulSoup(resp.text, "html.parser")
            found: dict[str, int] = {}
            for tr in soup.find_all("tr"):
                tds = tr.find_all("td")
                if len(tds) < 4:
                    continue
                i = 0
                while i + 3 < len(tds):
                    cell_html = str(tds[i])
                    cell_txt = tds[i].get_text(strip=True)
                    sid = ""
                    m = re.search(r"GenLink2stk\(['\"](?:AS)?([0-9A-Za-z]{4,6})['\"]", cell_html)
                    if m:
                        sid = m.group(1).upper()
                    else:
                        m2 = re.search(r"Link2Stk\(['\"](?:AS)?([0-9A-Za-z]{4,6})['\"]\)", cell_html)
                        if m2:
                            sid = m2.group(1).upper()
                        else:
                            m3 = re.match(r"^(\d{4,6}[A-Za-z]?)\s*[\u4e00-\u9fffA-Za-z]", cell_txt)
                            if m3:
                                sid = m3.group(1).upper()

                    if sid:
                        buy = _parse_int_cell(tds[i + 1].get_text(strip=True))
                        sell = _parse_int_cell(tds[i + 2].get_text(strip=True))
                        if buy is not None and sell is not None:
                            net_val = buy - sell
                            found[sid] = max(found.get(sid, 0), abs(net_val))
                            i += 4
                            continue
                    i += 1
            if found:
                return found
    return {}


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_single_broker_history(
    stock_id: str,
    bhid: str,
    branch_param: str,
    branch_display_code: str,
    start_date: date,
    end_date: date,
) -> dict[str, int]:
    """抓取單一個股單一分點區間內每日買賣超，回傳 {YYYY/MM/DD: net}。"""
    bhid_cands, b_cands = _build_fubon_param_candidates(bhid, branch_param, branch_display_code)
    sess = _get_session()
    s_str, e_str = start_date.strftime("%Y-%m-%d"), end_date.strftime("%Y-%m-%d")

    for bh_try in bhid_cands:
        for b_try in b_cands:
            url = (
                f"https://fubon-ebrokerdj.fbs.com.tw/z/zc/zco/zco0/zco0.djhtm"
                f"?A={stock_id}&BHID={bh_try}&b={b_try}&C=1&D={s_str}&E={e_str}&ver=V3"
            )
            try:
                resp = sess.get(url, timeout=12)
                resp.encoding = "cp950"
                if not resp.ok:
                    continue
            except requests.RequestException:
                continue

            soup = BeautifulSoup(resp.text, "html.parser")
            daily: dict[str, int] = {}
            for tr in soup.find_all("tr"):
                cols = [td.get_text(strip=True).replace(",", "") for td in tr.find_all("td")]
                if len(cols) >= 5 and ("/" in cols[0] or "-" in cols[0]):
                    d_str = common.parse_tw_date(cols[0])
                    if d_str:
                        try:
                            daily[d_str] = int(cols[4])
                        except ValueError:
                            continue
            if daily:
                return daily
    return {}


def _fetch_stock_sum_daily(
    stock_id: str,
    brokers: list[dict],
    start_date: date,
    end_date: date,
) -> tuple[str, dict[str, int], dict[str, int], dict[str, int], dict[str, int]]:
    """抓取個股三大分點每日買賣超並加總（第四副圖）。"""
    per_b: list[dict[str, int]] = []
    for b in brokers:
        d_map = _fetch_single_broker_history(
            stock_id, b["bhid"], b["param_code"], b["display_code"], start_date, end_date
        )
        per_b.append(d_map)

    sum_map: dict[str, int] = {}
    for d_map in per_b:
        for d_str, val in d_map.items():
            sum_map[d_str] = sum_map.get(d_str, 0) + val

    return stock_id, sum_map, per_b[0], per_b[1], per_b[2]


def _render_app5_broker_selector(
    slot_num: int,
    firms: list[dict],
    branches_by_firm: dict[str, list[dict]],
    default_firm_code: str,
) -> dict:
    firm_labels = [f"{f['display_code']} {f['name']}" for f in firms]
    def_idx = next((i for i, f in enumerate(firms) if f["display_code"] == default_firm_code), 0)

    chart_firm_key = f"slot_{slot_num}_firm_v5"
    fkey = f"app5_slot_{slot_num}_firm"
    if fkey not in st.session_state:
        if chart_firm_key in st.session_state and st.session_state[chart_firm_key] in firm_labels:
            st.session_state[fkey] = st.session_state[chart_firm_key]
        else:
            st.session_state[fkey] = firm_labels[def_idx]

    cur_label = st.session_state[fkey]
    cur_firm = firms[firm_labels.index(cur_label) if cur_label in firm_labels else def_idx]
    cur_cnt = len(branches_by_firm.get(cur_firm["display_code"], []))

    st.markdown(
        f'<div class="subplot-label">副圖 {slot_num} 分點'
        f'<span class="subplot-cnt">（{html_lib.escape(cur_firm["name"])}：共 {cur_cnt} 個據點）</span></div>',
        unsafe_allow_html=True,
    )
    sel_firm = st.selectbox(f"選股副圖{slot_num}券商", firm_labels, key=fkey, label_visibility="collapsed")
    firm_obj = firms[firm_labels.index(sel_firm)]
    fc = firm_obj["display_code"]

    branches = branches_by_firm.get(
        fc,
        [{"display_code": fc, "param_code": common.encode_fubon_code(fc), "name": firm_obj["name"]}],
    )
    b_labels = [f"{b['display_code']} {b['name']}" for b in branches]

    bkey = f"app5_slot_{slot_num}_br_{fc}"
    chart_bkey = f"slot_{slot_num}_br_v5_{fc}"
    if bkey not in st.session_state:
        if chart_bkey in st.session_state and st.session_state[chart_bkey] in b_labels:
            st.session_state[bkey] = st.session_state[chart_bkey]
        else:
            st.session_state[bkey] = b_labels[0]

    sel_branch = st.selectbox(f"選股副圖{slot_num}分點", b_labels, key=bkey, label_visibility="collapsed")
    b_obj = branches[b_labels.index(sel_branch)]
    return {
        "firm_code": fc,
        "firm_label": sel_firm,
        "branch_label": sel_branch,
        "bhid": firm_obj["bhid"],
        "param_code": b_obj["param_code"],
        "display_code": b_obj["display_code"],
        "name": b_obj["name"],
    }


def _evaluate_cum_breakout(
    net_series: pd.Series,
    n: int,
    op: str,
    min_abs_lots: int,
) -> tuple[bool, int | None, int | None]:
    """
    以副圖 4「累計買賣超（黃線）」偵測突破／跌破：
    - 取最近 (n + 1) 根 K 棒計算累計序列 win_cum：
        win_cum.iloc[0]  = 開始統計期（前第 n 根 K 棒）的累計買賣超
        win_cum.iloc[-1] = 當期（最新 K 棒）的累計買賣超
    - 大於：最新 K 棒累計買賣超 > 前 n 根 K 棒每一根的累計買賣超
    - 小於：最新 K 棒累計買賣超 < 前 n 根 K 棒每一根的累計買賣超
    - period_delta = cur_cum - start_cum（當期與開始統計期的累計增減張數）
    回傳: (是否符合, 當期買賣超張數, 近n期增減張數)
    """
    if len(net_series) < n + 1:
        return False, None, None

    win_net = net_series.iloc[-(n + 1) :].reset_index(drop=True)
    win_cum = win_net.cumsum()

    cur_net = int(win_net.iloc[-1])
    cur_cum = int(win_cum.iloc[-1])
    start_cum = int(win_cum.iloc[0])
    period_delta = cur_cum - start_cum
    prev_cums = win_cum.iloc[:-1]

    if op == "大於":
        ok = (cur_cum > int(prev_cums.max())) and (abs(cur_net) >= min_abs_lots)
    else:
        ok = (cur_cum < int(prev_cums.min())) and (abs(cur_net) >= min_abs_lots)

    return ok, cur_net, period_delta


def _evaluate_period_sum(
    net_series: pd.Series,
    n: int,
    side: str,
    min_lots: int,
) -> tuple[bool, int | None]:
    """
    新增邏輯：以副圖 4（三大分點合計）統計最近 n 根 K 棒的合計買賣超：
    - 買超：合計淨張數 > min_lots（預設 0 即買超 > 0）
    - 賣超：合計淨張數 < -min_lots（預設 0 即賣超 > 0，數值為負）
    回傳: (是否符合, 近n期合計買賣超張數)
    """
    if len(net_series) < n:
        return False, None

    period_sum = int(net_series.iloc[-n:].sum())
    if side == "買超":
        ok = period_sum > min_lots
    else:
        ok = period_sum < -min_lots
    return ok, period_sum


def _jump_to_chart_cb(stock_id: str, brokers: list[dict], target_freq_label: str) -> None:
    st.session_state["chart_stock_id"] = stock_id
    st.session_state["chart_freq_label"] = target_freq_label
    st.session_state["chart_range_preset"] = (
        "近 6 個月" if target_freq_label == "還原日線" else ("近 2 年" if target_freq_label == "還原週線" else "近 5 年")
    )
    for idx, b in enumerate(brokers, start=1):
        st.session_state[f"slot_{idx}_firm_v5"] = b["firm_label"]
        st.session_state[f"slot_{idx}_br_v5_{b['firm_code']}"] = b["branch_label"]
    st.session_state["page_mode"] = "分點籌碼看盤"


def _parse_custom_stocks(raw_text: str) -> list[str]:
    tokens = re.findall(r"\b\d{4,6}[A-Za-z]?\b", raw_text.upper())
    return list(dict.fromkeys(tokens))


def render_page(load_brokers_fn) -> None:
    _inject_app5_dark_css()
    st.markdown("### 三大週期分點選股（日／週／月・副圖四累計突破 ＋ 區間合計買賣超）")

    all_firms, branches_by_firm = load_brokers_fn()
    directory = common.fetch_tw_stock_directory()
    vol_lots_map = _load_market_volume_lots()

    # ================= 左側欄：第四副圖分點 & 掃描來源 =================
    with st.sidebar:
        st.markdown("#### 第四副圖分點設定（可隨時切換）")
        b1_sel = _render_app5_broker_selector(1, all_firms, branches_by_firm, "1470")
        b2_sel = _render_app5_broker_selector(2, all_firms, branches_by_firm, "1480")
        b3_sel = _render_app5_broker_selector(3, all_firms, branches_by_firm, "1650")
        brokers = [b1_sel, b2_sel, b3_sel]
        st.markdown(
            '<div class="sum-hint">偵測依據：【副圖 1 + 副圖 2 + 副圖 3】合計買賣超與累計折線（第四副圖）</div>',
            unsafe_allow_html=True,
        )

        st.markdown("---")
        st.markdown("#### 候選股池來源")
        pool_mode = st.radio(
            "掃描範圍",
            ["三大分點對應週期排行（全聯集）", "自訂股票代號清單"],
            key="app5_pool_mode",
        )
        include_etf = st.checkbox("包含 ETF（00 開頭）", value=False, key="app5_include_etf")

        custom_text = ""
        scan_all_union = True
        max_scan = 0
        if pool_mode == "三大分點對應週期排行（全聯集）":
            scan_all_union = st.checkbox("不限檔數（掃描該週期榜單全部聯集）", value=True, key="app5_scan_all")
            if not scan_all_union:
                max_scan = st.slider(
                    "自訂最大掃描檔數",
                    min_value=50,
                    max_value=500,
                    value=200,
                    step=25,
                    key="app5_max_scan_v2",
                )
        else:
            custom_text = st.text_area(
                "貼上股票代號（空白、逗號或換行分隔）",
                height=130,
                placeholder="例如：\n2330 2368 3090\n2317, 2382, 3231",
                key="app5_custom_stocks",
            )

        if st.button("清除快取", width="stretch", key="app5_clear_cache"):
            st.cache_data.clear()
            st.session_state.pop("app5_scan_cache", None)
            st.rerun()

    # ================= 主畫面：邏輯 1（原累計買賣超突破／跌破） =================
    st.caption(
        f"目前第四副圖組合：**{b1_sel['name']} ({b1_sel['display_code']})** ＋ "
        f"**{b2_sel['name']} ({b2_sel['display_code']})** ＋ "
        f"**{b3_sel['name']} ({b3_sel['display_code']})**"
    )

    st.markdown("**條件一（原邏輯）：累計買賣超黃線突破／跌破前 N 根 K 棒**")
    c_day, c_week, c_month = st.columns(3)

    with c_day:
        with st.container(border=True):
            use_day = st.checkbox("套用日（日 K 累計買賣超）", value=True, key="app5_use_day")
            d_col1, d_col2 = st.columns([0.9, 1.15])
            with d_col1:
                day_op = st.radio("日條件", ["大於", "小於"], horizontal=True, key="app5_day_op", disabled=not use_day)
            with d_col2:
                day_n = st.selectbox(
                    "前幾根日K",
                    list(range(1, 10)),
                    index=0,
                    format_func=lambda x: f"近 {x} 日",
                    key="app5_day_n",
                    disabled=not use_day,
                )

    with c_week:
        with st.container(border=True):
            use_week = st.checkbox("套用週（自然月曆週 K 累計買賣超）", value=False, key="app5_use_week")
            w_col1, w_col2 = st.columns([0.9, 1.15])
            with w_col1:
                week_op = st.radio("週條件", ["大於", "小於"], horizontal=True, key="app5_week_op", disabled=not use_week)
            with w_col2:
                week_n = st.selectbox(
                    "前幾根週K",
                    list(range(1, 10)),
                    index=2,
                    format_func=lambda x: f"近 {x} 週",
                    key="app5_week_n",
                    disabled=not use_week,
                )

    with c_month:
        with st.container(border=True):
            use_month = st.checkbox("套用月（自然月曆月 K 累計買賣超）", value=False, key="app5_use_month")
            m_col1, m_col2 = st.columns([0.9, 1.15])
            with m_col1:
                month_op = st.radio("月條件", ["大於", "小於"], horizontal=True, key="app5_month_op", disabled=not use_month)
            with m_col2:
                month_n = st.selectbox(
                    "前幾根月K",
                    list(range(1, 7)),
                    index=0,
                    format_func=lambda x: f"近 {x} 月",
                    key="app5_month_n",
                    disabled=not use_month,
                )

    # ================= 主畫面：邏輯 2（新增：區間合計買超／賣超） =================
    st.markdown("**條件二（新增合計邏輯）：近 N 日／週／月合計買超或賣超（可單獨勾選或與條件一併用）**")
    cs_day, cs_week, cs_month = st.columns(3)

    with cs_day:
        with st.container(border=True):
            use_sum_day = st.checkbox("套用日合計（近 N 日合計）", value=False, key="app5_use_sum_day")
            sd_col1, sd_col2 = st.columns([0.9, 1.15])
            with sd_col1:
                sum_day_side = st.radio(
                    "日合計方向",
                    ["買超", "賣超"],
                    horizontal=True,
                    key="app5_sum_day_side",
                    disabled=not use_sum_day,
                )
            with sd_col2:
                sum_day_n = st.selectbox(
                    "統計日數",
                    list(range(1, 21)) + [30, 40, 60],
                    index=0,
                    format_func=lambda x: f"近 {x} 日",
                    key="app5_sum_day_n",
                    disabled=not use_sum_day,
                )
            sum_day_min = st.number_input(
                "日合計大於(張)",
                min_value=0,
                max_value=1000000,
                value=0,
                step=10,
                key="app5_sum_day_min",
                disabled=not use_sum_day,
            )

    with cs_week:
        with st.container(border=True):
            use_sum_week = st.checkbox("套用週合計（近 N 週合計）", value=False, key="app5_use_sum_week")
            sw_col1, sw_col2 = st.columns([0.9, 1.15])
            with sw_col1:
                sum_week_side = st.radio(
                    "週合計方向",
                    ["買超", "賣超"],
                    horizontal=True,
                    key="app5_sum_week_side",
                    disabled=not use_sum_week,
                )
            with sw_col2:
                sum_week_n = st.selectbox(
                    "統計週數",
                    list(range(1, 13)),
                    index=0,
                    format_func=lambda x: f"近 {x} 週",
                    key="app5_sum_week_n",
                    disabled=not use_sum_week,
                )
            sum_week_min = st.number_input(
                "週合計大於(張)",
                min_value=0,
                max_value=1000000,
                value=0,
                step=10,
                key="app5_sum_week_min",
                disabled=not use_sum_week,
            )

    with cs_month:
        with st.container(border=True):
            use_sum_month = st.checkbox("套用月合計（近 N 月合計）", value=False, key="app5_use_sum_month")
            sm_col1, sm_col2 = st.columns([0.9, 1.15])
            with sm_col1:
                sum_month_side = st.radio(
                    "月合計方向",
                    ["買超", "賣超"],
                    horizontal=True,
                    key="app5_sum_month_side",
                    disabled=not use_sum_month,
                )
            with sm_col2:
                sum_month_n = st.selectbox(
                    "統計月數",
                    list(range(1, 13)),
                    index=0,
                    format_func=lambda x: f"近 {x} 月",
                    key="app5_sum_month_n",
                    disabled=not use_sum_month,
                )
            sum_month_min = st.number_input(
                "月合計大於(張)",
                min_value=0,
                max_value=1000000,
                value=0,
                step=10,
                key="app5_sum_month_min",
                disabled=not use_sum_month,
            )

    # 過濾參數列
    opt_c1, opt_c2, opt_c3 = st.columns([1.4, 1.4, 1.6])
    with opt_c1:
        min_vol_lots = st.number_input(
            "成交量大於(張)",
            min_value=0,
            max_value=100000,
            value=300,
            step=100,
            key="app5_min_vol_lots",
        )
    with opt_c2:
        min_abs_lots = st.number_input(
            "當期買賣超最小張數(條件一)",
            min_value=0,
            max_value=100000,
            value=10,
            step=10,
            key="app5_min_lots",
        )
    with opt_c3:
        st.markdown("<div style='height:26px;'></div>", unsafe_allow_html=True)
        run_scan = st.button("開始執行選股掃描", type="primary", width="stretch", key="app5_run_btn")

    has_any_cond = any((use_day, use_week, use_month, use_sum_day, use_sum_week, use_sum_month))
    if not has_any_cond:
        st.markdown(
            '<div style="background:#291F0D;border:1px solid #8C6D1F;color:#FFE082;padding:10px 14px;border-radius:6px;font-size:14px;">'
            "請至少勾選一個條件（條件一：日／週／月累計突破，或條件二：日／週／月區間合計）。"
            "</div>",
            unsafe_allow_html=True,
        )
        return

    today = date.today()
    cal_dates = _fetch_tw_trading_dates(_first_day_months_ago(today, 14), today)
    req_start_date, req_zgb_days, req_desc, preview_parts = _plan_dynamic_fetch(
        cal_dates,
        use_day,
        day_n,
        day_op,
        use_week,
        week_n,
        week_op,
        use_month,
        month_n,
        month_op,
        use_sum_day,
        sum_day_n,
        sum_day_side,
        int(sum_day_min),
        use_sum_week,
        sum_week_n,
        sum_week_side,
        int(sum_week_min),
        use_sum_month,
        sum_month_n,
        sum_month_side,
        int(sum_month_min),
    )

    broker_sig = tuple((b["bhid"], b["param_code"], b["display_code"]) for b in brokers)
    pool_sig = (pool_mode, include_etf, scan_all_union, max_scan, custom_text.strip())

    # ================= 執行動態資料抓取 =================
    if run_scan:
        with st.status(
            f"依條件【{req_desc}】動態抓取（區間 {req_start_date} ～ {today}）...",
            expanded=True,
        ) as status:
            if not cal_dates:
                status.update(label="無法取得台股交易日曆，請稍後再試。", state="error")
                return

            trading_dates = [d for d in cal_dates if d >= req_start_date.strftime("%Y/%m/%d")]
            if not trading_dates:
                status.update(label="所選區間內無有效交易日，請稍後再試。", state="error")
                return

            if pool_mode == "自訂股票代號清單":
                raw_candidates = _parse_custom_stocks(custom_text)
                if not raw_candidates:
                    status.update(label="請在左側欄貼上至少 1 檔股票代號。", state="error")
                    return
                candidates = raw_candidates
                filtered_out_vol = 0
                fetched_min_vol = 0
            else:
                zgb_label = "、".join(f"{d}日" for d in req_zgb_days)
                st.write(f"步驟 1/2：讀取三大分點對應排行（{zgb_label}）並先濾除成交量 ≤ {int(min_vol_lots)} 張個股...")
                score_map: dict[str, int] = {}
                tasks = [(b, d) for b in brokers for d in req_zgb_days]
                with ThreadPoolExecutor(max_workers=6) as ex:
                    futs = {
                        ex.submit(_fetch_zgb_candidates, b["bhid"], b["param_code"], b["display_code"], d): d
                        for b, d in tasks
                    }
                    for fut in as_completed(futs):
                        d_win = futs[fut]
                        weight = 4 if d_win == 1 else (3 if d_win == 5 else (2 if d_win <= 20 else 1))
                        try:
                            res = fut.result()
                            for sid, abs_net in res.items():
                                if not include_etf and sid.startswith("00"):
                                    continue
                                if not re.fullmatch(r"\d{4,6}[A-Za-z]?", sid):
                                    continue
                                score_map[sid] = score_map.get(sid, 0) + abs_net * weight
                        except Exception:
                            continue

                if not score_map:
                    status.update(label="查無分點排行資料，請確認所選分點近期是否有進出或稍後再試。", state="error")
                    return

                ranked_all = [sid for sid, _ in sorted(score_map.items(), key=lambda x: x[1], reverse=True)]
                if int(min_vol_lots) > 0:
                    candidates = [
                        sid
                        for sid in ranked_all
                        if vol_lots_map.get(sid, -1) > int(min_vol_lots)
                    ]
                    filtered_out_vol = len(ranked_all) - len(candidates)
                else:
                    candidates = ranked_all
                    filtered_out_vol = 0

                fetched_min_vol = int(min_vol_lots)
                if not scan_all_union and max_scan > 0:
                    candidates = candidates[:max_scan]

                if not candidates:
                    status.update(
                        label=f"榜單共有 {len(ranked_all)} 檔，但全部成交量皆 ≤ {int(min_vol_lots)} 張，請調低成交量門檻。",
                        state="error",
                    )
                    return

            st.write(
                f"步驟 2/2：抓取 **{len(candidates)}** 檔候選股（已濾除低量 {filtered_out_vol} 檔）"
                f"於 `{req_start_date}` ～ `{today}` 的三大分點明細..."
            )
            prog = st.progress(0.0)
            stock_data: dict[str, dict] = {}
            max_broker_date = ""
            done_cnt = 0

            with ThreadPoolExecutor(max_workers=8) as ex:
                futs = {
                    ex.submit(_fetch_stock_sum_daily, sid, brokers, req_start_date, today): sid
                    for sid in candidates
                }
                for fut in as_completed(futs):
                    done_cnt += 1
                    prog.progress(done_cnt / len(candidates))
                    try:
                        sid, sum_map, b1_map, b2_map, b3_map = fut.result()
                        if sum_map:
                            local_max = max(sum_map.keys())
                            if local_max > max_broker_date:
                                max_broker_date = local_max
                            stock_data[sid] = {
                                "sum": sum_map,
                                "b1": b1_map,
                                "b2": b2_map,
                                "b3": b3_map,
                            }
                    except Exception:
                        continue

            if not stock_data:
                status.update(label="未抓取到任何分點明細資料，請稍後重試。", state="error")
                return

            if max_broker_date:
                aligned_dates = [d for d in trading_dates if d <= max_broker_date]
                if max_broker_date not in aligned_dates:
                    aligned_dates.append(max_broker_date)
                    aligned_dates.sort()
            else:
                aligned_dates = trading_dates

            st.session_state["app5_scan_cache"] = {
                "broker_sig": broker_sig,
                "pool_sig": pool_sig,
                "brokers": brokers,
                "fetched_start_date": req_start_date,
                "fetched_zgb_days": set(req_zgb_days),
                "fetched_min_vol": fetched_min_vol,
                "fetched_desc": req_desc,
                "aligned_dates": aligned_dates,
                "stock_data": stock_data,
                "scanned_count": len(candidates),
                "scanned_at": time.strftime("%H:%M:%S"),
            }
            status.update(
                label=(
                    f"動態掃描完成！區間 {aligned_dates[0]} ～ {aligned_dates[-1]}（共 {len(aligned_dates)} 個交易日），"
                    f"有效資料 {len(stock_data)} 檔。"
                ),
                state="complete",
                expanded=False,
            )

    # ================= 即時篩選與結果顯示 =================
    cache = st.session_state.get("app5_scan_cache")
    if not cache:
        preview_txt = " ｜ ".join(preview_parts) if preview_parts else req_desc
        st.markdown(
            f'<div style="background:#131B29;border:1px solid #2B4570;color:#DCE7F9;padding:12px 14px;border-radius:6px;font-size:14px;">'
            f'偵測預覽：<b>{html_lib.escape(preview_txt)}</b> ｜ 成交量 &gt; <b>{int(min_vol_lots)}</b> 張'
            f'（預計抓取區間 <span style="color:#FFD54F;">{req_start_date} ～ {today}</span>）。請點擊「<b>開始執行選股掃描</b>」。'
            f"</div>",
            unsafe_allow_html=True,
        )
        return

    need_rescan_reasons = []
    if cache["broker_sig"] != broker_sig:
        need_rescan_reasons.append("已更換第四副圖分點")
    if cache["pool_sig"] != pool_sig:
        need_rescan_reasons.append("已更改候選股池設定")
    if req_start_date < cache["fetched_start_date"] or not set(req_zgb_days).issubset(cache["fetched_zgb_days"]):
        need_rescan_reasons.append(f"勾選週期超過上次抓取區間（上次僅抓 {cache['fetched_desc']}）")
    if int(min_vol_lots) < cache["fetched_min_vol"]:
        need_rescan_reasons.append(f"成交量門檻低於上次抓取條件（上次預篩 > {cache['fetched_min_vol']} 張）")

    if need_rescan_reasons:
        st.markdown(
            f'<div style="background:#291F0D;border:1px solid #8C6D1F;color:#FFE082;padding:10px 14px;border-radius:6px;font-size:14px;margin-bottom:8px;">'
            f'偵測到<b>{"、".join(need_rescan_reasons)}</b>，請重新點擊「<b>開始執行選股掃描</b>」以補抓完整資料。'
            f"</div>",
            unsafe_allow_html=True,
        )

    aligned_dates: list[str] = cache["aligned_dates"]
    dt_index = pd.to_datetime(aligned_dates)
    week_keys = _compute_period_key(pd.Series(dt_index), "W").values
    month_keys = _compute_period_key(pd.Series(dt_index), "M").values
    latest_date_str = aligned_dates[-1]

    d_kdates, w_kdates, m_kdates = _build_kbar_dates_map(aligned_dates)
    cur_d_kdate = d_kdates[-1]
    cur_w_kdate = w_kdates[-1]
    cur_m_kdate = m_kdates[-1]

    # 計算各週期欄位標籤與實際比對說明
    actual_cmp_parts = []
    day_delta_col = f"近{day_n}日增減"
    week_delta_col = f"近{week_n}週增減"
    month_delta_col = f"近{month_n}月增減"
    sum_day_col = f"近{sum_day_n}日合計"
    sum_week_col = f"近{sum_week_n}週合計"
    sum_month_col = f"近{sum_month_n}月合計"

    if use_day and len(d_kdates) >= day_n + 1:
        prev_d_ks = d_kdates[-(day_n + 1) : -1]
        day_delta_col = f"近{day_n}日增減({prev_d_ks[0][5:]}→{cur_d_kdate[5:]})"
        actual_cmp_parts.append(f"日K：{cur_d_kdate} 累計{day_op} {_fmt_kdate_list(prev_d_ks)}")
    if use_week and len(w_kdates) >= week_n + 1:
        prev_w_ks = w_kdates[-(week_n + 1) : -1]
        week_delta_col = f"近{week_n}週增減({prev_w_ks[0][5:]}→{cur_w_kdate[5:]})"
        actual_cmp_parts.append(f"週K：{cur_w_kdate} 累計{week_op} {_fmt_kdate_list(prev_w_ks)}")
    if use_month and len(m_kdates) >= month_n + 1:
        prev_m_ks = m_kdates[-(month_n + 1) : -1]
        month_delta_col = f"近{month_n}月增減({prev_m_ks[0][:7]}→{cur_m_kdate[:7]})"
        actual_cmp_parts.append(f"月K：{cur_m_kdate[:7]} 累計{month_op} {_fmt_kdate_list([k[:7] for k in prev_m_ks])}")

    if use_sum_day and len(d_kdates) >= sum_day_n:
        sum_d_ks = d_kdates[-sum_day_n:]
        sum_day_col = (
            f"近1日合計({sum_d_ks[0][5:]})"
            if sum_day_n == 1
            else f"近{sum_day_n}日合計({sum_d_ks[0][5:]}~{sum_d_ks[-1][5:]})"
        )
        actual_cmp_parts.append(f"日合計({_fmt_kdate_list(sum_d_ks)}) {sum_day_side}>{int(sum_day_min)}張")
    if use_sum_week and len(w_kdates) >= sum_week_n:
        sum_w_ks = w_kdates[-sum_week_n:]
        sum_week_col = (
            f"近1週合計({sum_w_ks[0][5:]})"
            if sum_week_n == 1
            else f"近{sum_week_n}週合計({sum_w_ks[0][5:]}~{sum_w_ks[-1][5:]})"
        )
        actual_cmp_parts.append(f"週合計({_fmt_kdate_list(sum_w_ks)}) {sum_week_side}>{int(sum_week_min)}張")
    if use_sum_month and len(m_kdates) >= sum_month_n:
        sum_m_ks = m_kdates[-sum_month_n:]
        sum_month_col = (
            f"近1月合計({sum_m_ks[0][:7]})"
            if sum_month_n == 1
            else f"近{sum_month_n}月合計({sum_m_ks[0][:7]}~{sum_m_ks[-1][:7]})"
        )
        actual_cmp_parts.append(
            f"月合計({_fmt_kdate_list([k[:7] for k in sum_m_ks])}) {sum_month_side}>{int(sum_month_min)}張"
        )

    rows = []
    for sid, payload in cache["stock_data"].items():
        vol_lots = vol_lots_map.get(sid)
        if int(min_vol_lots) > 0 and (vol_lots is None or vol_lots <= int(min_vol_lots)):
            continue

        sum_map: dict[str, int] = payload["sum"]
        daily_vals = [sum_map.get(d, 0) for d in aligned_dates]
        d_net_series = pd.Series(daily_vals, dtype="int64")

        df_tmp = pd.DataFrame({"val": daily_vals, "wk": week_keys, "mo": month_keys})
        w_net_series = df_tmp.groupby("wk", sort=False)["val"].sum().reset_index(drop=True)
        m_net_series = df_tmp.groupby("mo", sort=False)["val"].sum().reset_index(drop=True)

        # 條件一（原累計突破）
        d_ok, d_cur_net, d_delta = (
            _evaluate_cum_breakout(d_net_series, day_n, day_op, int(min_abs_lots))
            if use_day
            else (True, None, None)
        )
        w_ok, w_cur_net, w_delta = (
            _evaluate_cum_breakout(w_net_series, week_n, week_op, int(min_abs_lots))
            if use_week
            else (True, None, None)
        )
        m_ok, m_cur_net, m_delta = (
            _evaluate_cum_breakout(m_net_series, month_n, month_op, int(min_abs_lots))
            if use_month
            else (True, None, None)
        )

        # 條件二（新增區間合計）
        sd_ok, sd_sum = (
            _evaluate_period_sum(d_net_series, sum_day_n, sum_day_side, int(sum_day_min))
            if use_sum_day
            else (True, None)
        )
        sw_ok, sw_sum = (
            _evaluate_period_sum(w_net_series, sum_week_n, sum_week_side, int(sum_week_min))
            if use_sum_week
            else (True, None)
        )
        sm_ok, sm_sum = (
            _evaluate_period_sum(m_net_series, sum_month_n, sum_month_side, int(sum_month_min))
            if use_sum_month
            else (True, None)
        )

        if not (d_ok and w_ok and m_ok and sd_ok and sw_ok and sm_ok):
            continue

        info = directory.get(sid, {})
        b1_latest = payload["b1"].get(latest_date_str, 0)
        b2_latest = payload["b2"].get(latest_date_str, 0)
        b3_latest = payload["b3"].get(latest_date_str, 0)

        row = {
            "代號": sid,
            "股名": info.get("name", ""),
            "市場": "上市" if info.get("market") == "TW" else ("上櫃" if info.get("market") == "TWO" else ""),
            "最新收盤": round(float(info["close"]), 2) if info.get("close") is not None else None,
            "成交量(張)": int(vol_lots) if vol_lots is not None else None,
        }
        if use_day:
            row[f"當日買賣超({cur_d_kdate[5:]})"] = d_cur_net
            row[day_delta_col] = d_delta
        if use_week:
            row[f"當週買賣超({cur_w_kdate[5:]})"] = w_cur_net
            row[week_delta_col] = w_delta
        if use_month:
            row[f"當月買賣超({cur_m_kdate[:7]})"] = m_cur_net
            row[month_delta_col] = m_delta

        if use_sum_day:
            row[sum_day_col] = sd_sum
        if use_sum_week:
            row[sum_week_col] = sw_sum
        if use_sum_month:
            row[sum_month_col] = sm_sum

        row[f"{cache['brokers'][0]['name']}(日)"] = b1_latest
        row[f"{cache['brokers'][1]['name']}(日)"] = b2_latest
        row[f"{cache['brokers'][2]['name']}(日)"] = b3_latest
        rows.append(row)

    cond_tags = []
    if use_day:
        cond_tags.append(f"日K累計：{day_op}近 {day_n} 日")
    if use_week:
        cond_tags.append(f"週K累計：{week_op}近 {week_n} 週")
    if use_month:
        cond_tags.append(f"月K累計：{month_op}近 {month_n} 月")
    if use_sum_day:
        cond_tags.append(f"近 {sum_day_n} 日合計：{sum_day_side} > {int(sum_day_min)} 張")
    if use_sum_week:
        cond_tags.append(f"近 {sum_week_n} 週合計：{sum_week_side} > {int(sum_week_min)} 張")
    if use_sum_month:
        cond_tags.append(f"近 {sum_month_n} 月合計：{sum_month_side} > {int(sum_month_min)} 張")
    if int(min_vol_lots) > 0:
        cond_tags.append(f"成交量 > {int(min_vol_lots)} 張")

    # 頂部實際比對資訊（深色高對比，避免 code 標籤過亮）
    cmp_text = html_lib.escape(" ｜ ".join(actual_cmp_parts) if actual_cmp_parts else "--")
    st.markdown(
        f'<div style="color:#E8EAED;font-size:14px;margin:4px 0 8px 0;">'
        f'<b>實際偵測區間：</b><span style="background:#1B2230;border:1px solid #364154;color:#90CAF9;padding:2px 7px;border-radius:4px;">{cmp_text}</span>'
        f' ｜ <b>最後結果：</b><span style="background:#1B2230;border:1px solid #364154;color:#FFD54F;font-weight:700;padding:2px 7px;border-radius:4px;">{len(rows)} 檔</span>'
        f' ／ <b>已掃描：</b><span style="background:#1B2230;border:1px solid #364154;color:#CFD8DC;padding:2px 7px;border-radius:4px;">{len(cache["stock_data"])} 檔</span>'
        f' <span style="color:#9AA0A6;font-size:12.5px;">（{html_lib.escape(cache["scanned_at"])}）</span>'
        f"</div>",
        unsafe_allow_html=True,
    )

    if not rows:
        st.markdown(
            f'<div style="background:#291F0D;border:1px solid #8C6D1F;color:#FFE082;padding:12px 14px;border-radius:6px;font-size:14px;">'
            f'條件【<b>{html_lib.escape(" ＋ ".join(cond_tags))}</b>】｜ 最後篩選結果：'
            f'<span style="color:#FF8A65;font-size:18px;font-weight:700;margin:0 4px;">0</span> 檔'
            f'<span style="color:#E6CE8A;margin-left:8px;">（自 {len(cache["stock_data"])} 檔中篩選，可放寬期數或調低張數門檻）</span>'
            f"</div>",
            unsafe_allow_html=True,
        )
        return

    res_df = pd.DataFrame(rows)
    if use_day:
        sort_col = day_delta_col
        asc = day_op == "小於"
        jump_freq_label = "還原日線"
    elif use_week:
        sort_col = week_delta_col
        asc = week_op == "小於"
        jump_freq_label = "還原週線"
    elif use_month:
        sort_col = month_delta_col
        asc = month_op == "小於"
        jump_freq_label = "還原月線"
    elif use_sum_day:
        sort_col = sum_day_col
        asc = sum_day_side == "賣超"
        jump_freq_label = "還原日線"
    elif use_sum_week:
        sort_col = sum_week_col
        asc = sum_week_side == "賣超"
        jump_freq_label = "還原週線"
    else:
        sort_col = sum_month_col
        asc = sum_month_side == "賣超"
        jump_freq_label = "還原月線"

    res_df = res_df.sort_values(sort_col, ascending=asc).reset_index(drop=True)

    # 高對比深綠結果總計卡片（絕對不會白底白字）
    st.markdown(
        f'<div style="background:#0E2419;border:1px solid #2E7D32;color:#E8F5E9;padding:10px 14px;border-radius:6px;font-size:14px;margin-bottom:10px;">'
        f'條件【<b style="color:#FFFFFF;">{html_lib.escape(" ＋ ".join(cond_tags))}</b>】｜ 最後篩選結果：'
        f'<span style="color:#FFD54F;font-size:19px;font-weight:700;margin:0 4px;">{len(res_df)}</span> 檔'
        f'<span style="color:#A5D6A7;margin-left:8px;">（自 {len(cache["stock_data"])} 檔中選出，依 {html_lib.escape(sort_col)} 排序）</span>'
        f"</div>",
        unsafe_allow_html=True,
    )

    j1, j2, j3 = st.columns([2.5, 1.9, 1.1])
    with j1:
        pick_options = [f"{r['代號']} {r['股名']}".strip() for _, r in res_df.iterrows()]
        picked = st.selectbox("選擇個股前往看盤", pick_options, label_visibility="collapsed", key="app5_jump_pick")
        picked_code = picked.split()[0]
    with j2:
        st.button(
            f"切換至「分點籌碼看盤」查看（同步{jump_freq_label}與分點）",
            on_click=_jump_to_chart_cb,
            args=(picked_code, cache["brokers"], jump_freq_label),
            width="stretch",
            key="app5_jump_btn",
        )
    with j3:
        csv_bytes = res_df.to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig")
        st.download_button(
            "下載 CSV",
            data=csv_bytes,
            file_name=f"三大週期分點選股_{latest_date_str.replace('/', '')}.csv",
            mime="text/csv",
            width="stretch",
            key="app5_dl_csv",
        )

    st.dataframe(res_df, width="stretch", hide_index=True, height=560)

    with st.expander(f"快速複製代號（共 {len(res_df)} 檔，可貼入 XQ 觀察名單）"):
        st.code("\n".join(f"{sid}.TW" for sid in res_df["代號"].tolist()), language="text")
