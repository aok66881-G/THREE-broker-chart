import pandas as pd
import streamlit as st

import common

DATE_CHIP_BUY_SOURCES = {
    "外資＋投信買超": ("insti", "both"),
    "全市場外資": ("insti", "foreign"),
    "全市場投信": ("insti", "trust"),
    "特定分點：台灣摩根士丹利（大摩）": ("broker", "1470"),
    "特定分點：美商高盛（高盛）": ("broker", "1480"),
    "特定分點：新加坡商瑞銀": ("broker", "1650"),
    "特定分點：摩根大通（小摩）": ("broker", "8440"),
}

DATE_CHIP_SELL_SOURCES = {
    "外資＋投信賣超": ("insti", "both"),
    "全市場外資": ("insti", "foreign"),
    "全市場投信": ("insti", "trust"),
    "特定分點：台灣摩根士丹利（大摩）": ("broker", "1470"),
    "特定分點：美商高盛（高盛）": ("broker", "1480"),
    "特定分點：新加坡商瑞銀": ("broker", "1650"),
    "特定分點：摩根大通（小摩）": ("broker", "8440"),
}


def compute_date_chip_insti_results(
    valid_dates, history, metric_key, is_buy, market_filter,
    exclude_etf, min_vol_lots, min_lots, directory, require_latest_trust_nonzero=False,
) -> pd.DataFrame:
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
        if not common.pass_common_filters(code, mkt, d_info, market_filter, exclude_etf, min_vol_lots, has_dir):
            continue
        f_vals = [history[d].get(code, {}).get("foreign", 0) for d in valid_dates]
        t_vals = [history[d].get(code, {}).get("trust", 0) for d in valid_dates]
        f_sum, t_sum = sum(f_vals), sum(t_vals)

        # 嚴格鎖定：只要含投信，投信數值絕對不可為 0（買超必正、賣超必負）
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
            "code": code,
            "name": d_info.get("name") or sample.get("name") or "",
            "market": "上市" if mkt == "TW" else ("上櫃" if mkt == "TWO" else "-"),
            "capital_yi": d_info.get("capital_yi"),
            "close": close_v,
            "change_pct": d_info.get("change_pct"),
            "vol_lots": d_info.get("vol_lots"),
            "n_days": n_days,
            "days_metric": act_days,
            "foreign_sum": f_sum,
            "foreign_days": f_days,
            "trust_sum": t_sum,
            "trust_days": t_days,
            "cum_lots": cum_lots,
            "abs_lots": abs(cum_lots),
            "cum_amount": cum_amt,
            "abs_amount": abs(cum_amt) if cum_amt is not None else -1.0,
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
        if not common.pass_common_filters(code, mkt, d_info, market_filter, exclude_etf, min_vol_lots, has_dir):
            continue
        net_lots = item["net"]
        if net_lots == 0 or (is_buy and net_lots <= 0) or ((not is_buy) and net_lots >= 0) or abs(net_lots) < min_lots:
            continue
        close_v = d_info.get("close")
        cum_amt = (net_lots * close_v * 1000.0) if close_v is not None else None
        results.append({
            "code": code,
            "name": d_info.get("name") or item.get("name") or "",
            "market": "上市" if mkt == "TW" else ("上櫃" if mkt == "TWO" else "-"),
            "capital_yi": d_info.get("capital_yi"),
            "close": close_v,
            "change_pct": d_info.get("change_pct"),
            "vol_lots": d_info.get("vol_lots"),
            "buy_lots": item["buy"],
            "sell_lots": item["sell"],
            "cum_lots": net_lots,
            "abs_lots": abs(net_lots),
            "cum_amount": cum_amt,
            "abs_amount": abs(cum_amt) if cum_amt is not None else -1.0,
        })
    return pd.DataFrame(results)


def render_page() -> None:
    with st.sidebar:
        st.markdown("#### 依照日期籌碼設定")
        dc_direction = st.selectbox("買賣方向", ["買超", "賣超"], index=0)
        dc_period_n = st.selectbox("統計區間（交易日）", [5, 10, 20, 40], index=1, format_func=lambda x: f"近 {x} 日")
        is_buy = dc_direction == "買超"
        dc_source_map = DATE_CHIP_BUY_SOURCES if is_buy else DATE_CHIP_SELL_SOURCES
        dc_source_label = st.selectbox("追蹤對象", list(dc_source_map.keys()), index=0)
        dc_req_latest_trust = False
        if dc_source_map[dc_source_label][1] in ("both", "trust"):
            dc_req_latest_trust = st.checkbox(
                f"最新交易日投信也不可為 0（當日須{dc_direction}）",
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

    source_type, metric_key = dc_source_map[dc_source_label]
    directory = common.fetch_tw_stock_directory()

    if source_type == "insti":
        valid_dates, history = common.load_insti_history(dc_period_n)
        if not valid_dates:
            st.error("暫時無法取得法人資料，請稍後重試。")
            st.stop()
        res_df = compute_date_chip_insti_results(
            valid_dates, history, metric_key, is_buy, dc_market_filter,
            dc_exclude_etf, int(dc_min_vol_lots), int(dc_min_lots), directory, dc_req_latest_trust,
        )
        range_lbl = f"統計區間：<b>{valid_dates[-1]} ～ {valid_dates[0]}</b>（共 {len(valid_dates)} 交易日）"
    else:
        td_list = common.get_recent_trading_dates(max_days=dc_period_n + 5)
        broker_map, start_d, end_d = {}, td_list[min(dc_period_n - 1, len(td_list) - 1)], td_list[0]
        for idx_try in range(min(3, len(td_list))):
            ce, cs = td_list[idx_try], td_list[min(idx_try + dc_period_n - 1, len(td_list) - 1)]
            with st.spinner(f"正在查詢【{dc_source_label}】近 {dc_period_n} 日區間買賣超排行..."):
                bmap, _ = common.fetch_fubon_broker_rank_range(metric_key, cs.isoformat(), ce.isoformat(), check_exact_date=False)
            if bmap:
                broker_map, start_d, end_d = bmap, cs, ce
                break
        if not broker_map:
            st.error("暫時無法取得富邦分點區間資料，請稍後再試。")
            st.stop()
        valid_dates = [end_d.strftime("%Y/%m/%d"), start_d.strftime("%Y/%m/%d")]
        res_df = compute_date_chip_broker_results(broker_map, is_buy, dc_market_filter, dc_exclude_etf, int(dc_min_vol_lots), int(dc_min_lots), directory)
        range_lbl = f"統計區間：<b>{start_d.strftime('%Y/%m/%d')} ～ {end_d.strftime('%Y/%m/%d')}</b>（近 {dc_period_n} 交易日）"

    trust_badge = (
        f"｜<span style='color:#FFD54F;'>已鎖定：投信嚴格不為 0（買超必正、賣超必負{'，且最新日同向不為 0' if dc_req_latest_trust else ''}）</span>"
        if (source_type == "insti" and metric_key in ("both", "trust")) else ""
    )
    st.markdown(
        f'<div class="scan-summary"><b>【依照日期籌碼】{dc_source_label}｜近 {dc_period_n} 日{dc_direction}</b>｜{range_lbl}'
        f'｜門檻：日量 ≥ <b>{int(dc_min_vol_lots):,} 張</b>、累計 ≥ <b>{int(dc_min_lots):,} 張</b>｜符合：<b>{len(res_df)} 檔</b>{trust_badge}'
        f'<br><span style="color:#9AA0A6;font-size:12.5px;">累計金額以最新收盤價估算；點擊股票名稱將開新分頁進入分點籌碼看盤。</span></div>',
        unsafe_allow_html=True,
    )
    if res_df.empty:
        st.warning("目前條件下沒有符合的股票，可試著調低最低日成交量或累計張數。")
        st.stop()

    c1, c2, c3 = st.columns([2, 2, 1])
    kw = c1.text_input("快速篩選（輸入代號或股名）", value="", placeholder="例如 2330 或 台積電").strip()
    sort_opt = c2.selectbox(
        "排序方式",
        [
            "累計金額（由大到小）",
            "累計張數（由大到小）",
            "股本（由小到大）",
            "股本（由大到小）",
            "日成交量（由大到小）",
            "漲跌幅（由高到低）",
            "最新收盤價（由高到低）",
            "股票代號（由小到大）",
        ],
        index=0,
    )
    filtered = (
        res_df[res_df["code"].str.contains(kw, case=False, na=False) | res_df["name"].str.contains(kw, case=False, na=False)]
        if kw else res_df.copy()
    )
    sort_map = {
        "累計金額（由大到小）": (["abs_amount", "abs_lots"], [False, False]),
        "累計張數（由大到小）": (["abs_lots", "abs_amount"], [False, False]),
        "股本（由小到大）": (["capital_yi"], [True]),
        "股本（由大到小）": (["capital_yi"], [False]),
        "日成交量（由大到小）": (["vol_lots"], [False]),
        "漲跌幅（由高到低）": (["change_pct"], [False]),
        "最新收盤價（由高到低）": (["close"], [False]),
        "股票代號（由小到大）": (["code"], [True]),
    }
    by_cols, asc_flags = sort_map[sort_opt]
    filtered = filtered.sort_values(by=by_cols, ascending=asc_flags, na_position="last")

    with c3:
        st.markdown("<div style='height:28px;'></div>", unsafe_allow_html=True)
        exp = filtered.copy()
        exp["股本(億)"] = exp["capital_yi"]
        exp["累計金額(萬元)"] = (exp["cum_amount"] / 1e4).round(1)
        cols = (
            ["code", "name", "market", "股本(億)", "close", "change_pct", "vol_lots", "cum_lots", "累計金額(萬元)"]
            + [c for c in ("foreign_sum", "trust_sum", "buy_lots", "sell_lots") if c in exp.columns and exp[c].notna().any()]
            + [d for d in valid_dates[:5] if d in exp.columns]
        )
        st.download_button(
            "匯出 CSV",
            exp[cols].to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig"),
            f"依照日期籌碼_近{dc_period_n}日{dc_direction}_{valid_dates[0].replace('/', '')}.csv",
            "text/csv",
            width="stretch",
        )

    common.render_scan_table(filtered, "date_chip", source_type, metric_key, is_buy, valid_dates, dc_period_n)
