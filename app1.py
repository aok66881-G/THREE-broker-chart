import pandas as pd
import streamlit as st

import common

SCAN_SOURCES = {
    "全市場外資": ("insti", "foreign"),
    "全市場投信": ("insti", "trust"),
    "特定分點：台灣摩根士丹利（大摩）": ("broker", "1470"),
    "特定分點：美商高盛（高盛）": ("broker", "1480"),
    "特定分點：新加坡商瑞銀": ("broker", "1650"),
    "特定分點：摩根大通（小摩）": ("broker", "8440"),
}


def compute_streak_results(
    valid_dates, history, source_type, metric_key, direction,
    min_days, market_filter, exclude_etf, min_vol_lots, min_lots, directory,
) -> pd.DataFrame:
    if not valid_dates:
        return pd.DataFrame()
    has_dir, results = len(directory) > 0, []
    for code, item in history[valid_dates[0]].items():
        d_info = directory.get(code, {})
        mkt = item.get("market") or d_info.get("market") or ""
        if not common.pass_common_filters(code, mkt, d_info, market_filter, exclude_etf, min_vol_lots, has_dir):
            continue
        daily_vals = [
            0 if history[d].get(code) is None else (history[d][code][metric_key] if source_type == "insti" else history[d][code]["net"])
            for d in valid_dates
        ]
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
            "code": code,
            "name": d_info.get("name") or item.get("name") or "",
            "market": "上市" if mkt == "TW" else ("上櫃" if mkt == "TWO" else "-"),
            "capital_yi": d_info.get("capital_yi"),
            "close": close_v,
            "change_pct": d_info.get("change_pct"),
            "vol_lots": d_info.get("vol_lots"),
            "streak": streak,
            "is_max_streak": streak == len(valid_dates),
            "cum_lots": cum_lots,
            "abs_lots": abs(cum_lots),
            "cum_amount": cum_amt,
            "abs_amount": abs(cum_amt) if cum_amt is not None else -1.0,
        }
        for i, d_str in enumerate(valid_dates[:5]):
            row[d_str] = daily_vals[i]
        results.append(row)
    return pd.DataFrame(results)


def render_page() -> None:
    with st.sidebar:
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

    source_type, metric_key = SCAN_SOURCES[scan_source_label]
    fetch_days = 12 if min_days >= 8 else 10
    directory = common.fetch_tw_stock_directory()
    valid_dates, history = (
        common.load_insti_history(fetch_days) if source_type == "insti"
        else common.load_broker_rank_history(metric_key, fetch_days)
    )
    if not valid_dates:
        st.error("暫時無法取得籌碼資料，請稍後按左側「清除快取並重新抓取」再試一次。")
        st.stop()

    res_df = compute_streak_results(
        valid_dates, history, source_type, metric_key, direction,
        min_days, market_filter, exclude_etf, int(min_vol_lots), int(min_lots), directory,
    )
    st.markdown(
        f'<div class="scan-summary"><b>【{scan_source_label}】{direction} {min_days} 天以上</b>｜基準日：<b>{valid_dates[0]}</b>'
        f'｜門檻：日量 ≥ <b>{int(min_vol_lots):,} 張</b>、累計 ≥ <b>{int(min_lots):,} 張</b>｜符合：<b>{len(res_df)} 檔</b>'
        f'<br><span style="color:#9AA0A6;font-size:12.5px;">累計金額以最新收盤價估算；點擊股票名稱將開新分頁進入分點籌碼看盤。</span></div>',
        unsafe_allow_html=True,
    )
    if res_df.empty:
        st.warning("目前條件下沒有符合的股票，可試著調低連續天數、日成交量或累計張數。")
        st.stop()

    c1, c2, c3 = st.columns([2, 2, 1])
    kw = c1.text_input("快速篩選（輸入代號或股名）", value="", placeholder="例如 2330 或 台積電").strip()
    sort_opt = c2.selectbox(
        "排序方式",
        [
            "累計金額（由大到小）",
            "累計張數（由大到小）",
            "連續天數（由多到少）",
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
        "累計張數（由大到小）": (["abs_lots", "streak"], [False, False]),
        "連續天數（由多到少）": (["streak", "abs_amount"], [False, False]),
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
        cols = ["code", "name", "market", "股本(億)", "close", "change_pct", "vol_lots", "streak", "cum_lots", "累計金額(萬元)"] + [d for d in valid_dates[:5] if d in exp.columns]
        st.download_button(
            "匯出 CSV",
            exp[cols].to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig"),
            f"連買連賣_{direction}{min_days}天_{valid_dates[0].replace('/', '')}.csv",
            "text/csv",
            width="stretch",
        )

    common.render_scan_table(filtered, "streak", source_type, metric_key, direction == "連買", valid_dates)
