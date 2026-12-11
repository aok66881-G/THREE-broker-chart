import html as html_lib
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import streamlit as st

import common


def _load_foreign_holding_pair(valid_dates: list[str], period_n: int) -> tuple[dict[str, float], dict[str, float], str, str]:
    """抓取最新日與 N 日前的外資持股比率（只需抓 2 天，切 60 日也能秒讀）。"""
    latest_map: dict[str, float] = {}
    latest_date_str = valid_dates[0]
    for d_str in valid_dates[:3]:
        m = common.fetch_foreign_holding_day(d_str.replace("/", "-"))
        if m:
            latest_map = m
            latest_date_str = d_str
            break

    # 往回對齊 N 個交易日前的日期（對應 XS 的 foreign_ratio[Length]）
    all_td = [d.strftime("%Y/%m/%d") for d in common.get_recent_trading_dates(max_days=period_n + 15)]
    try:
        base_idx = all_td.index(latest_date_str)
    except ValueError:
        base_idx = 0

    prev_map: dict[str, float] = {}
    prev_date_str = valid_dates[-1]
    for step in range(period_n, min(period_n + 4, len(all_td) - base_idx)):
        cand_str = all_td[base_idx + step]
        m = common.fetch_foreign_holding_day(cand_str.replace("/", "-"))
        if m:
            prev_map = m
            prev_date_str = cand_str
            break

    return latest_map, prev_map, latest_date_str, prev_date_str


def compute_insti_stats(
    valid_dates: list[str],
    history: dict[str, dict[str, dict]],
    fh_now: dict[str, float],
    fh_prev: dict[str, float],
    directory: dict[str, dict],
    market_filter: str,
    exclude_etf: bool,
    min_vol_lots: int,
    cap_filter: str,
    direction: str,
    dir_basis: str,
    fh_diff_filter: str,
    f_trend_filter: str,
    inst_trend_filter: str,
    turn_filter: str,
    mf_cache: dict[str, int | None],
) -> pd.DataFrame:
    if not valid_dates:
        return pd.DataFrame()

    all_codes: dict[str, dict] = {}
    for d_str in valid_dates:
        for code, rec in history[d_str].items():
            all_codes.setdefault(code, rec)

    has_dir = len(directory) > 0
    latest_d = valid_dates[0]
    prev_d = valid_dates[1] if len(valid_dates) > 1 else valid_dates[0]
    results = []

    for code, sample in all_codes.items():
        d_info = directory.get(code, {})
        mkt = sample.get("market") or d_info.get("market") or ""
        if not common.pass_common_filters(code, mkt, d_info, market_filter, exclude_etf, min_vol_lots, has_dir):
            continue

        cap_yi = d_info.get("capital_yi")
        if cap_filter != "全部":
            if cap_yi is None:
                continue
            if cap_filter == "20億以下" and cap_yi > 20:
                continue
            if cap_filter == "20～50億" and not (20 < cap_yi <= 50):
                continue
            if cap_filter == "50～100億" and not (50 < cap_yi <= 100):
                continue
            if cap_filter == "100億以上" and cap_yi <= 100:
                continue

        f_sum = sum(history[d].get(code, {}).get("foreign", 0) for d in valid_dates)
        t_sum = sum(history[d].get(code, {}).get("trust", 0) for d in valid_dates)
        d_sum = sum(history[d].get(code, {}).get("dealer", 0) for d in valid_dates)
        inst_sum = f_sum + t_sum + d_sum

        rec_now = history[latest_d].get(code, {})
        rec_prev = history[prev_d].get(code, {})
        f_1d, f_prev = rec_now.get("foreign", 0), rec_prev.get("foreign", 0)
        inst_1d = rec_now.get("total", f_1d + rec_now.get("trust", 0) + rec_now.get("dealer", 0))
        inst_prev = rec_prev.get("total", f_prev + rec_prev.get("trust", 0) + rec_prev.get("dealer", 0))

        foreign_trend = 1 if f_1d > f_prev else 0
        inst_trend = 1 if inst_1d > inst_prev else 0
        sync_turn = 1 if (f_prev < 0 and f_1d > 0 and inst_prev < 0 and inst_1d > 0) else 0

        fh_cur = fh_now.get(code)
        fh_old = fh_prev.get(code)
        fh_diff = round(fh_cur - fh_old, 2) if (fh_cur is not None and fh_old is not None) else None

        # 買超／賣超篩選
        if direction != "全部":
            basis_val = inst_sum if dir_basis == "N日法人買賣超" else (f_sum if dir_basis == "N日外資買超" else fh_diff)
            if basis_val is None:
                continue
            if direction == "買超" and basis_val <= 0:
                continue
            if direction == "賣超" and basis_val >= 0:
                continue

        # 逐欄篩選條件
        if fh_diff_filter == "增加 (> 0)" and (fh_diff is None or fh_diff <= 0):
            continue
        if fh_diff_filter == "減少 (< 0)" and (fh_diff is None or fh_diff >= 0):
            continue
        if f_trend_filter == "1（今日 > 昨日）" and foreign_trend != 1:
            continue
        if f_trend_filter == "0（今日 ≤ 昨日）" and foreign_trend != 0:
            continue
        if inst_trend_filter == "1（今日 > 昨日）" and inst_trend != 1:
            continue
        if inst_trend_filter == "0（今日 ≤ 昨日）" and inst_trend != 0:
            continue
        if turn_filter == "1（同步負轉正）" and sync_turn != 1:
            continue
        if turn_filter == "0" and sync_turn != 0:
            continue

        results.append({
            "code": code,
            "name": d_info.get("name") or sample.get("name") or "",
            "market": "上市" if mkt == "TW" else ("上櫃" if mkt == "TWO" else "-"),
            "capital_yi": cap_yi,
            "close": d_info.get("close"),
            "change_pct": d_info.get("change_pct"),
            "vol_lots": d_info.get("vol_lots"),
            "fh_cur": fh_cur,
            "fh_diff": fh_diff,
            "inst_nd": inst_sum,
            "foreign_nd": f_sum,
            "trust_nd": t_sum,
            "dealer_nd": d_sum,
            "main_force_nd": mf_cache.get(code),
            "foreign_trend": foreign_trend,
            "inst_trend": inst_trend,
            "sync_turn": sync_turn,
        })

    return pd.DataFrame(results)


def render_insti_stats_table(df: pd.DataFrame, period_n: int) -> None:
    rows_html = []
    for _, r in df.iterrows():
        code = html_lib.escape(str(r["code"]))
        name = html_lib.escape(str(r["name"]))
        mkt = r["market"]
        cap_str = f"{float(r['capital_yi']):,.2f}" if pd.notna(r["capital_yi"]) else "--"
        close_str = f"{float(r['close']):.2f}" if pd.notna(r["close"]) else "--"

        if pd.notna(r["change_pct"]):
            pct = float(r["change_pct"])
            pct_cls = "num-up" if pct > 0 else ("num-dn" if pct < 0 else "num-eq")
            pct_str = f"{pct:+.2f}%"
        else:
            pct_cls, pct_str = "num-eq", "--"

        fh_cur_str = f"{float(r['fh_cur']):.2f}%" if pd.notna(r["fh_cur"]) else "--"
        if pd.notna(r["fh_diff"]):
            fd = float(r["fh_diff"])
            fd_cls = "num-up" if fd > 0 else ("num-dn" if fd < 0 else "num-eq")
            fd_str = f"{fd:+.2f}"
        else:
            fd_cls, fd_str = "num-eq", "--"

        def _fmt_signed_cell(val) -> str:
            if pd.isna(val):
                return '<td class="num-eq">--</td>'
            v = int(val)
            cls = "num-up" if v > 0 else ("num-dn" if v < 0 else "num-eq")
            return f'<td class="{cls}">{v:+,}</td>'

        ft_badge = '<span class="flag-on">1</span>' if int(r["foreign_trend"]) == 1 else '<span class="flag-off">0</span>'
        it_badge = '<span class="flag-on">1</span>' if int(r["inst_trend"]) == 1 else '<span class="flag-off">0</span>'
        turn_badge = '<span class="flag-turn">1</span>' if int(r["sync_turn"]) == 1 else '<span class="flag-off">0</span>'

        rows_html.append(
            f'<tr>'
            f'<td class="left"><a href="?stock={code}" target="_blank" class="stk-link">{code} {name}</a></td>'
            f'<td class="center"><span class="{"mkt-tw" if mkt == "上市" else "mkt-two"}">{mkt}</span></td>'
            f'<td class="cap-val">{cap_str}</td>'
            f'<td>{close_str}</td>'
            f'<td class="{pct_cls}">{pct_str}</td>'
            f'<td>{fh_cur_str}</td>'
            f'<td class="{fd_cls}">{fd_str}</td>'
            f'{_fmt_signed_cell(r["inst_nd"])}'
            f'{_fmt_signed_cell(r["foreign_nd"])}'
            f'{_fmt_signed_cell(r["trust_nd"])}'
            f'{_fmt_signed_cell(r["dealer_nd"])}'
            f'{_fmt_signed_cell(r["main_force_nd"])}'
            f'<td class="center">{ft_badge}</td>'
            f'<td class="center">{it_badge}</td>'
            f'<td class="center">{turn_badge}</td>'
            f'</tr>'
        )

    st.markdown(
        f'<div class="scan-table-wrap"><table class="scan-table"><thead><tr>'
        f'<th class="left">股票（點擊開新分頁看圖）</th>'
        f'<th class="center">市場</th>'
        f'<th>股本(億)</th>'
        f'<th>最新收盤</th>'
        f'<th>漲跌幅</th>'
        f'<th>今日外資持股%</th>'
        f'<th>外資持股增減({period_n}日)</th>'
        f'<th>{period_n}日法人買賣超</th>'
        f'<th>{period_n}日外資買超</th>'
        f'<th>{period_n}日投信買超</th>'
        f'<th>{period_n}日自營商</th>'
        f'<th>{period_n}日主力(前20補抓)</th>'
        f'<th class="center">外資動能</th>'
        f'<th class="center">法人動能</th>'
        f'<th class="center">負轉正</th>'
        f'</tr></thead><tbody>{"".join(rows_html)}</tbody></table></div>',
        unsafe_allow_html=True,
    )


def render_page() -> None:
    with st.sidebar:
        st.markdown("#### 三大法人統計設定")
        direction = st.selectbox("買賣方向", ["買超", "賣超", "全部"], index=0)
        period_n = st.selectbox("統計日期（交易日）", [5, 10, 20, 40, 60], index=0, format_func=lambda x: f"近 {x} 日")
        dir_basis = st.selectbox("方向判斷基準", ["N日法人買賣超", "N日外資買超", "外資持股增減"], index=0)

        st.markdown("---")
        st.markdown("#### 各欄位篩選選單")
        market_filter = st.selectbox("市場別", ["全部（上市＋上櫃）", "僅上市", "僅上櫃"], index=0)
        cap_filter = st.selectbox("股本區間", ["全部", "20億以下", "20～50億", "50～100億", "100億以上"], index=0)
        fh_diff_filter = st.selectbox("外資持股增減", ["全部", "增加 (> 0)", "減少 (< 0)"], index=0)
        f_trend_filter = st.selectbox("外資買超動能", ["全部", "1（今日 > 昨日）", "0（今日 ≤ 昨日）"], index=0)
        inst_trend_filter = st.selectbox("法人買超動能", ["全部", "1（今日 > 昨日）", "0（今日 ≤ 昨日）"], index=0)
        turn_filter = st.selectbox("負轉正（外資＆法人同步）", ["全部", "1（同步負轉正）", "0"], index=0)
        exclude_etf = st.checkbox("排除 ETF（00 開頭）", value=True)
        min_vol_lots = st.number_input("最低日成交量（張）", min_value=0, max_value=500000, value=500, step=100)

        st.markdown("---")
        if st.button("清除快取並重新抓取最新盤後", width="stretch"):
            st.cache_data.clear()
            st.session_state.pop("app3_mf_store", None)
            st.rerun()

    directory = common.fetch_tw_stock_directory()
    valid_dates, history = common.load_insti_history(period_n)
    if not valid_dates:
        st.error("暫時無法取得三大法人資料，請稍後按左側「清除快取並重新抓取」再試一次。")
        st.stop()

    with st.spinner("正在載入全市場外資持股比率..."):
        fh_now, fh_prev, fh_latest_d, fh_prev_d = _load_foreign_holding_pair(valid_dates, period_n)

    start_iso = valid_dates[-1].replace("/", "-")
    end_iso = valid_dates[0].replace("/", "-")
    range_key = f"{start_iso}_{end_iso}"
    mf_store = st.session_state.setdefault("app3_mf_store", {})
    mf_cache: dict[str, int | None] = mf_store.setdefault(range_key, {})

    res_df = compute_insti_stats(
        valid_dates=valid_dates,
        history=history,
        fh_now=fh_now,
        fh_prev=fh_prev,
        directory=directory,
        market_filter=market_filter,
        exclude_etf=exclude_etf,
        min_vol_lots=int(min_vol_lots),
        cap_filter=cap_filter,
        direction=direction,
        dir_basis=dir_basis,
        fh_diff_filter=fh_diff_filter,
        f_trend_filter=f_trend_filter,
        inst_trend_filter=inst_trend_filter,
        turn_filter=turn_filter,
        mf_cache=mf_cache,
    )

    mf_count = sum(1 for v in mf_cache.values() if v is not None)
    st.markdown(
        f'<div class="scan-summary"><b>【三大法人統計】近 {period_n} 日｜方向：{direction}（基準：{dir_basis}）</b>'
        f'｜統計區間：<b>{valid_dates[-1]} ～ {valid_dates[0]}</b>（外資持股對比：{fh_prev_d} → {fh_latest_d}）'
        f'｜符合：<b>{len(res_df)} 檔</b>（已補抓主力：<b>{mf_count} 檔</b>）'
        f'<br><span style="color:#9AA0A6;font-size:12.5px;">動能 1＝今日買賣超 > 昨日；負轉正 1＝外資與三大法人同步由昨日賣轉今日買；點擊股票名稱開新分頁看圖。</span></div>',
        unsafe_allow_html=True,
    )

    if res_df.empty:
        st.warning("目前篩選條件下沒有符合的股票，請放寬側邊欄的欄位條件。")
        st.stop()

    sort_col_map = {
        f"外資持股增減({period_n}日)": "fh_diff",
        "今日外資持股%": "fh_cur",
        f"{period_n}日法人買賣超": "inst_nd",
        f"{period_n}日外資買超": "foreign_nd",
        f"{period_n}日投信買超": "trust_nd",
        f"{period_n}日自營商": "dealer_nd",
        f"{period_n}日主力買超": "main_force_nd",
        "股本(億)": "capital_yi",
        "最新收盤": "close",
        "漲跌幅": "change_pct",
        "外資動能": "foreign_trend",
        "法人動能": "inst_trend",
        "負轉正": "sync_turn",
        "股票代號": "code",
    }

    c1, c2, c3, c4, c5 = st.columns([1.8, 1.8, 1.1, 1.8, 1.0])
    kw = c1.text_input("快速篩選（代號或股名）", value="", placeholder="例如 2330 或 台積電").strip()
    sort_label = c2.selectbox("排序欄位", list(sort_col_map.keys()), index=0)
    sort_dir = c3.selectbox("排序順序", ["由大到小", "由小到大"], index=0)

    filtered = (
        res_df[res_df["code"].str.contains(kw, case=False, na=False) | res_df["name"].str.contains(kw, case=False, na=False)]
        if kw else res_df.copy()
    )
    sort_by = sort_col_map[sort_label]
    is_asc = sort_dir == "由小到大"
    filtered = filtered.sort_values(by=[sort_by, "inst_nd"], ascending=[is_asc, False], na_position="last")

    # 方案 B：補抓目前前 20 檔富邦區間主力買賣超
    with c4:
        st.markdown("<div style='height:28px;'></div>", unsafe_allow_html=True)
        if st.button("補抓目前前 20 檔主力買賣超", width="stretch"):
            top20_codes = filtered["code"].head(20).tolist()
            pb = st.progress(0.0, text=f"正在向富邦補抓前 {len(top20_codes)} 檔近 {period_n} 日主力買賣超...")
            try:
                def _task(stk_code: str) -> tuple[str, int | None]:
                    return stk_code, common.fetch_fubon_stock_main_force(stk_code, start_iso, end_iso)

                with ThreadPoolExecutor(max_workers=4) as ex:
                    for idx_done, (stk_c, mf_val) in enumerate(ex.map(_task, top20_codes), start=1):
                        mf_cache[stk_c] = mf_val
                        pb.progress(idx_done / max(len(top20_codes), 1), text=f"補抓富邦主力進度：{idx_done} / {len(top20_codes)} 檔")
            finally:
                pb.empty()
            st.rerun()

    with c5:
        st.markdown("<div style='height:28px;'></div>", unsafe_allow_html=True)
        exp = filtered.rename(columns={
            "code": "代號", "name": "股名", "market": "市場", "capital_yi": "股本(億)",
            "close": "收盤", "change_pct": "漲跌幅%", "fh_cur": "今日外資持股%",
            "fh_diff": f"外資持股增減({period_n}日)", "inst_nd": f"{period_n}日法人買賣超",
            "foreign_nd": f"{period_n}日外資買超", "trust_nd": f"{period_n}日投信買超",
            "dealer_nd": f"{period_n}日自營商", "main_force_nd": f"{period_n}日主力買超",
            "foreign_trend": "外資買超動能", "inst_trend": "法人買超動能", "sync_turn": "負轉正",
        })
        exp_cols = [
            "代號", "股名", "市場", "股本(億)", "收盤", "漲跌幅%", "今日外資持股%",
            f"外資持股增減({period_n}日)", f"{period_n}日法人買賣超", f"{period_n}日外資買超",
            f"{period_n}日投信買超", f"{period_n}日自營商", f"{period_n}日主力買超",
            "外資買超動能", "法人買超動能", "負轉正",
        ]
        st.download_button(
            "匯出 CSV",
            exp[exp_cols].to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig"),
            f"三大法人統計_近{period_n}日_{valid_dates[0].replace('/', '')}.csv",
            "text/csv",
            width="stretch",
        )

    render_insti_stats_table(filtered, period_n)
