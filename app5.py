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


def _first_day_months_ago(ref_date: date, months_ago: int) -> date:
    total_m = ref_date.year * 12 + (ref_date.month - 1) - months_ago
    y, m = divmod(total_m, 12)
    return date(y, m + 1, 1)


def _compute_period_key(dt_series: pd.Series, freq: str) -> pd.Series:
    if freq == "W":
        return dt_series.dt.to_period("W-SUN").astype(str)
    if freq == "M":
        return dt_series.dt.to_period("M").astype(str)
    return dt_series.dt.strftime("%Y/%m/%d")


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_tw_trading_dates(start_date: date, end_date: date) -> list[str]:
    """取得台股實際交易日曆（確保無進出日補 0，與看盤第四副圖 100% 對齊）。"""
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
                if len(dates_set) >= 20:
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


def _parse_int_cell(text: str) -> int | None:
    s = text.replace(",", "").replace("+", "").strip()
    if not s or s in ("--", "-", "N/A"):
        return None
    try:
        return int(float(s))
    except ValueError:
        return None


def _build_fubon_param_candidates(bhid: str, branch_param: str, branch_display_code: str) -> tuple[list[str], list[str]]:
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

    # 預設同步「分點籌碼看盤」目前的券商選擇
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


def _evaluate_period(
    series: pd.Series,
    n: int,
    op: str,
    compare_mode: str,
    enforce_sign: bool,
    min_abs_lots: int,
) -> tuple[bool, int, int]:
    """
    評估單一週期條件：
      series: 按時間由舊到新排列的第四副圖買賣超序列（已補 0）
      回傳: (是否符合, 當期買賣超, 前 N 期基準值)
    """
    if len(series) < n + 1:
        return False, 0, 0

    latest = int(series.iloc[-1])
    prev_slice = series.iloc[-(n + 1) : -1]

    if compare_mode == "前N期累計加總":
        ref_val = int(prev_slice.sum())
    else:
        # 預設：創近 N 期單期新高（大於每一期）或新低（小於每一期）
        ref_val = int(prev_slice.max()) if op == "大於" else int(prev_slice.min())

    if abs(latest) < min_abs_lots:
        return False, latest, ref_val

    if op == "大於":
        ok = (latest > ref_val) and (latest > 0 if enforce_sign else True)
    else:
        ok = (latest < ref_val) and (latest < 0 if enforce_sign else True)

    return ok, latest, ref_val


def _jump_to_chart_cb(stock_id: str, brokers: list[dict]) -> None:
    st.session_state["chart_stock_id"] = stock_id
    for idx, b in enumerate(brokers, start=1):
        st.session_state[f"slot_{idx}_firm_v5"] = b["firm_label"]
        st.session_state[f"slot_{idx}_br_v5_{b['firm_code']}"] = b["branch_label"]
    st.session_state["page_mode"] = "分點籌碼看盤"


def _parse_custom_stocks(raw_text: str) -> list[str]:
    tokens = re.findall(r"\b\d{4,6}[A-Za-z]?\b", raw_text.upper())
    return list(dict.fromkeys(tokens))


def render_page(load_brokers_fn) -> None:
    st.markdown("### 第四副圖・三大週期分點選股（日／週／月）")

    all_firms, branches_by_firm = load_brokers_fn()
    directory = common.fetch_tw_stock_directory()

    # ================= 左側欄：第四副圖分點 & 掃描來源 =================
    with st.sidebar:
        st.markdown("#### 第四副圖分點設定（可隨時切換）")
        b1_sel = _render_app5_broker_selector(1, all_firms, branches_by_firm, "1470")
        b2_sel = _render_app5_broker_selector(2, all_firms, branches_by_firm, "1480")
        b3_sel = _render_app5_broker_selector(3, all_firms, branches_by_firm, "1650")
        brokers = [b1_sel, b2_sel, b3_sel]
        st.markdown(
            '<div class="sum-hint">選股依據：【副圖 1 + 副圖 2 + 副圖 3】合計買賣超（第四副圖）</div>',
            unsafe_allow_html=True,
        )

        st.markdown("---")
        st.markdown("#### 候選股池來源")
        pool_mode = st.radio(
            "掃描範圍",
            ["三大分點近期活躍股（全市場自動抓）", "自訂股票代號清單"],
            key="app5_pool_mode",
        )
        include_etf = st.checkbox("包含 ETF（00 開頭）", value=False, key="app5_include_etf")

        custom_text = ""
        max_scan = 120
        if pool_mode == "三大分點近期活躍股（全市場自動抓）":
            max_scan = st.slider(
                "最大掃描檔數（依近期進出量排序）",
                min_value=30,
                max_value=250,
                value=120,
                step=10,
                key="app5_max_scan",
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

    # ================= 主畫面：三大週期條件面板 =================
    st.caption(
        f"目前第四副圖組合：**{b1_sel['name']} ({b1_sel['display_code']})** ＋ "
        f"**{b2_sel['name']} ({b2_sel['display_code']})** ＋ "
        f"**{b3_sel['name']} ({b3_sel['display_code']})**"
    )

    c_day, c_week, c_month = st.columns(3)

    with c_day:
        with st.container(border=True):
            use_day = st.checkbox("套用日（日線買賣超）", value=True, key="app5_use_day")
            d_col1, d_col2 = st.columns(2)
            with d_col1:
                day_op = st.radio("日條件", ["大於", "小於"], horizontal=True, key="app5_day_op", disabled=not use_day)
            with d_col2:
                day_n = st.selectbox(
                    "近幾日",
                    list(range(1, 10)),
                    index=0,
                    format_func=lambda x: f"近 {x} 日",
                    key="app5_day_n",
                    disabled=not use_day,
                )

    with c_week:
        with st.container(border=True):
            use_week = st.checkbox("套用週（週線買賣超）", value=False, key="app5_use_week")
            w_col1, w_col2 = st.columns(2)
            with w_col1:
                week_op = st.radio("週條件", ["大於", "小於"], horizontal=True, key="app5_week_op", disabled=not use_week)
            with w_col2:
                week_n = st.selectbox(
                    "近幾週",
                    list(range(1, 10)),
                    index=0,
                    format_func=lambda x: f"近 {x} 週",
                    key="app5_week_n",
                    disabled=not use_week,
                )

    with c_month:
        with st.container(border=True):
            use_month = st.checkbox("套用月（月線買賣超）", value=False, key="app5_use_month")
            m_col1, m_col2 = st.columns(2)
            with m_col1:
                month_op = st.radio("月條件", ["大於", "小於"], horizontal=True, key="app5_month_op", disabled=not use_month)
            with m_col2:
                month_n = st.selectbox(
                    "近幾月",
                    list(range(1, 7)),
                    index=0,
                    format_func=lambda x: f"近 {x} 月",
                    key="app5_month_n",
                    disabled=not use_month,
                )

    # 進階比較基準（抓完資料後可即時切換，免重抓）
    opt_c1, opt_c2, opt_c3, opt_c4 = st.columns([2.2, 1.8, 1.3, 1.5])
    with opt_c1:
        compare_mode = st.radio(
            "比較基準",
            ["創近N期單期極值（超越前N期每期）", "前N期累計加總"],
            horizontal=True,
            key="app5_compare_mode",
        )
        cmp_key = "前N期累計加總" if compare_mode == "前N期累計加總" else "極值"
    with opt_c2:
        enforce_sign = st.checkbox(
            "大於須為買超(>0)／小於須為賣超(<0)",
            value=True,
            key="app5_enforce_sign",
        )
    with opt_c3:
        min_abs_lots = st.number_input(
            "當期最小張數(絕對值)",
            min_value=0,
            max_value=100000,
            value=10,
            step=10,
            key="app5_min_lots",
        )
    with opt_c4:
        st.markdown("<div style='height:26px;'></div>", unsafe_allow_html=True)
        run_scan = st.button("開始執行選股掃描", type="primary", width="stretch", key="app5_run_btn")

    if not (use_day or use_week or use_month):
        st.warning("請至少勾選一個週期（日／套用週／套用月）。")
        return

    broker_sig = tuple((b["bhid"], b["param_code"], b["display_code"]) for b in brokers)
    pool_sig = (pool_mode, include_etf, max_scan, custom_text.strip())
    full_sig = (broker_sig, pool_sig)

    # ================= 執行資料抓取 =================
    if run_scan:
        today = date.today()
        # 確保往前含括 6 個完整月份 + 本月，1 次請求即可同時支撐日/週/月即時篩選
        start_date = _first_day_months_ago(today, 6)

        with st.status("正在建立交易日曆與候選股池...", expanded=True) as status:
            trading_dates = _fetch_tw_trading_dates(start_date, today)
            if not trading_dates:
                status.update(label="無法取得台股交易日曆，請稍後再試。", state="error")
                return

            if pool_mode == "自訂股票代號清單":
                candidates = _parse_custom_stocks(custom_text)
                if not candidates:
                    status.update(label="請在左側欄貼上至少 1 檔股票代號。", state="error")
                    return
            else:
                st.write("步驟 1/2：讀取三大分點近期買賣超排行（近 1 日／5 日／20 日）...")
                score_map: dict[str, int] = {}
                tasks = [(b, d) for b in brokers for d in (1, 5, 20)]
                with ThreadPoolExecutor(max_workers=6) as ex:
                    futs = {
                        ex.submit(_fetch_zgb_candidates, b["bhid"], b["param_code"], b["display_code"], d): d
                        for b, d in tasks
                    }
                    for fut in as_completed(futs):
                        d_win = futs[fut]
                        weight = 3 if d_win == 1 else (2 if d_win == 5 else 1)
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

                ranked = sorted(score_map.items(), key=lambda x: x[1], reverse=True)
                candidates = [sid for sid, _ in ranked[:max_scan]]

            st.write(f"步驟 2/2：抓取 **{len(candidates)}** 檔候選股的三大分點歷史明細（{start_date} ～ {today}）...")
            prog = st.progress(0.0)
            stock_data: dict[str, dict] = {}
            max_broker_date = ""
            done_cnt = 0

            with ThreadPoolExecutor(max_workers=8) as ex:
                futs = {
                    ex.submit(_fetch_stock_sum_daily, sid, brokers, start_date, today): sid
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

            # 避免盤後尚未公布當日分點時，把今天誤算成 0 張
            if max_broker_date:
                aligned_dates = [d for d in trading_dates if d <= max_broker_date]
                if max_broker_date not in aligned_dates:
                    aligned_dates.append(max_broker_date)
                    aligned_dates.sort()
            else:
                aligned_dates = trading_dates

            st.session_state["app5_scan_cache"] = {
                "sig": full_sig,
                "brokers": brokers,
                "aligned_dates": aligned_dates,
                "stock_data": stock_data,
                "scanned_count": len(candidates),
                "scanned_at": time.strftime("%H:%M:%S"),
            }
            status.update(
                label=f"掃描完成！共抓取 {len(stock_data)} 檔有效資料（最新籌碼日：{aligned_dates[-1]}）。現在切換大於/小於或日/週/月數皆即時更新！",
                state="complete",
                expanded=False,
            )

    # ================= 即時篩選與結果顯示 =================
    cache = st.session_state.get("app5_scan_cache")
    if not cache:
        st.info("請於上方設定條件並點擊「**開始執行選股掃描**」。完成一次抓取後，調整日／週／月期數或大於／小於皆會即時重算。")
        return

    if cache["sig"] != full_sig:
        st.warning("偵測到你已更換**第四副圖分點**或**候選股池設定**，請重新點擊「**開始執行選股掃描**」以更新籌碼資料。")

    aligned_dates: list[str] = cache["aligned_dates"]
    dt_index = pd.to_datetime(aligned_dates)
    week_keys = _compute_period_key(pd.Series(dt_index), "W").values
    month_keys = _compute_period_key(pd.Series(dt_index), "M").values
    latest_date_str = aligned_dates[-1]
    latest_week_key = week_keys[-1]
    latest_month_key = month_keys[-1]

    st.markdown(
        f"**最新籌碼資料日：** `{latest_date_str}` ｜ "
        f"**當週：** `{latest_week_key}` ｜ "
        f"**當月：** `{latest_month_key}` ｜ "
        f"**已快取標的：** `{len(cache['stock_data'])}` 檔（抓取時間 `{cache['scanned_at']}`）"
    )

    rows = []
    for sid, payload in cache["stock_data"].items():
        sum_map: dict[str, int] = payload["sum"]
        daily_vals = [sum_map.get(d, 0) for d in aligned_dates]
        d_series = pd.Series(daily_vals, dtype="int64")

        df_tmp = pd.DataFrame({"val": daily_vals, "wk": week_keys, "mo": month_keys})
        w_series = df_tmp.groupby("wk", sort=False)["val"].sum().reset_index(drop=True)
        m_series = df_tmp.groupby("mo", sort=False)["val"].sum().reset_index(drop=True)

        d_ok, d_cur, d_ref = _evaluate_period(d_series, day_n, day_op, cmp_key, enforce_sign, int(min_abs_lots))
        w_ok, w_cur, w_ref = _evaluate_period(w_series, week_n, week_op, cmp_key, enforce_sign, int(min_abs_lots))
        m_ok, m_cur, m_ref = _evaluate_period(m_series, month_n, month_op, cmp_key, enforce_sign, int(min_abs_lots))

        if (use_day and not d_ok) or (use_week and not w_ok) or (use_month and not m_ok):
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
            "當日合計(張)": d_cur,
            f"前{day_n}日基準": d_ref,
            "當週合計(張)": w_cur,
            f"前{week_n}週基準": w_ref,
            "當月合計(張)": m_cur,
            f"前{month_n}月基準": m_ref,
            f"{cache['brokers'][0]['name']}(日)": b1_latest,
            f"{cache['brokers'][1]['name']}(日)": b2_latest,
            f"{cache['brokers'][2]['name']}(日)": b3_latest,
        }
        rows.append(row)

    # 條件摘要標籤
    cond_tags = []
    if use_day:
        cond_tags.append(f"日：{day_op}近 {day_n} 日")
    if use_week:
        cond_tags.append(f"週：{week_op}近 {week_n} 週")
    if use_month:
        cond_tags.append(f"月：{month_op}近 {month_n} 月")

    if not rows:
        st.info(f"條件【{' ＋ '.join(cond_tags)}】目前篩選出 **0** 檔股票，可嘗試放寬期數、取消部份週期或調低最小張數。")
        return

    res_df = pd.DataFrame(rows)
    # 依啟用的主要週期與方向自動排序
    if use_day:
        sort_col, asc = "當日合計(張)", (day_op == "小於")
    elif use_week:
        sort_col, asc = "當週合計(張)", (week_op == "小於")
    else:
        sort_col, asc = "當月合計(張)", (month_op == "小於")
    res_df = res_df.sort_values(sort_col, ascending=asc).reset_index(drop=True)

    st.success(f"條件【{' ＋ '.join(cond_tags)}】共篩選出 **{len(res_df)}** 檔個股")

    # 一鍵跳轉到看盤頁（同步第四副圖三大分點）＋ 下載 CSV
    j1, j2, j3 = st.columns([2.5, 1.8, 1.2])
    with j1:
        pick_options = [f"{r['代號']} {r['股名']}".strip() for _, r in res_df.iterrows()]
        picked = st.selectbox("選擇個股前往看盤", pick_options, label_visibility="collapsed", key="app5_jump_pick")
        picked_code = picked.split()[0]
    with j2:
        st.button(
            "切換至「分點籌碼看盤」查看（同步分點）",
            on_click=_jump_to_chart_cb,
            args=(picked_code, cache["brokers"]),
            width="stretch",
            key="app5_jump_btn",
        )
    with j3:
        csv_bytes = res_df.to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig")
        st.download_button(
            "下載 CSV",
            data=csv_bytes,
            file_name=f"第四副圖選股_{latest_date_str.replace('/', '')}.csv",
            mime="text/csv",
            width="stretch",
            key="app5_dl_csv",
        )

    st.dataframe(res_df, width="stretch", hide_index=True, height=560)

    with st.expander("快速複製代號（可貼入 XQ 觀察名單）"):
        st.code("\n".join(f"{sid}.TW" for sid in res_df["代號"].tolist()), language="text")
