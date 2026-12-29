import json
import re
from datetime import date, timedelta

import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components
import yfinance as yf
from bs4 import BeautifulSoup

import common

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


def _inject_app6_dark_css() -> None:
    st.markdown(
        """
        <style>
        .app6-banner {
            background: #131B29;
            border: 1px solid #2B4570;
            color: #DCE7F9;
            padding: 10px 14px;
            border-radius: 6px;
            font-size: 13.5px;
            margin-bottom: 10px;
        }
        .app6-warn {
            background: #291F0D;
            border: 1px solid #8C6D1F;
            color: #FFE082;
            padding: 10px 14px;
            border-radius: 6px;
            font-size: 13.5px;
            margin-bottom: 10px;
        }
        .app6-kpi-row {
            display: grid;
            grid-template-columns: repeat(4, 1fr);
            gap: 10px;
            margin-bottom: 10px;
        }
        .app6-kpi-card {
            background: #141923;
            border: 1px solid #2A3242;
            border-radius: 8px;
            padding: 10px 12px;
        }
        .app6-kpi-title {
            color: #9AA0A6;
            font-size: 12px;
            margin-bottom: 4px;
        }
        .app6-kpi-val {
            color: #F1F5F9;
            font-size: 20px;
            font-weight: 700;
            line-height: 1.2;
        }
        .app6-kpi-sub {
            font-size: 12px;
            margin-top: 4px;
            color: #CBD5E1;
        }
        .app6-up { color: #FF5252; font-weight: 700; }
        .app6-dn { color: #00E676; font-weight: 700; }
        .app6-flat { color: #94A3B8; }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _resolve_stock_input(raw_query: str, directory: dict) -> tuple[str, str, str]:
    """支援輸入代號（如 3035）或股名（如 智原）。"""
    q = raw_query.strip().upper()
    if not q:
        return "3035", "智原", "TW"

    if q in directory:
        info = directory[q]
        return q, info.get("name", ""), info.get("market", "TW")

    m = re.search(r"\b(\d{4,6}[A-Za-z]?)\b", q)
    if m:
        sid = m.group(1)
        info = directory.get(sid, {})
        return sid, info.get("name", ""), info.get("market", "TW")

    # 依股名完全比對，再模糊比對
    for sid, info in directory.items():
        if str(info.get("name", "")).strip().upper() == q:
            return sid, info.get("name", ""), info.get("market", "TW")
    for sid, info in directory.items():
        if q in str(info.get("name", "")).strip().upper():
            return sid, info.get("name", ""), info.get("market", "TW")

    return q, "", "TW"


def _parse_level_bounds(level_str: str) -> tuple[str, float, float]:
    """
    解析 FinMind 集保持股分級字串，回傳 (類型, 最低股數, 最高股數)。
    類型: 'total' | 'skip' | 'tier'
    """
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


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_price_history(stock_id: str, market: str, start_date: date, end_date: date) -> pd.DataFrame:
    """抓取還原日線 OHLCV（多抓 420 天以確保 SMA240 計算完整）。"""
    fetch_start = start_date - timedelta(days=420)
    fetch_end = end_date + timedelta(days=2)

    symbols = [f"{stock_id}.TWO", f"{stock_id}.TW"] if market == "TWO" else [f"{stock_id}.TW", f"{stock_id}.TWO"]
    for sym in symbols:
        try:
            df = yf.Ticker(sym).history(
                start=fetch_start.strftime("%Y-%m-%d"),
                end=fetch_end.strftime("%Y-%m-%d"),
                auto_adjust=True,
            )
            if df is None or df.empty:
                continue
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = [c[0] for c in df.columns]
            df = df.reset_index()
            date_col = "Date" if "Date" in df.columns else df.columns[0]
            df["dt"] = pd.to_datetime(df[date_col]).dt.tz_localize(None).dt.normalize()
            df = df.rename(
                columns={
                    "Open": "open",
                    "High": "high",
                    "Low": "low",
                    "Close": "close",
                    "Volume": "volume",
                }
            )
            df = df[["dt", "open", "high", "low", "close", "volume"]].dropna(subset=["open", "high", "low", "close"])
            df["vol_lots"] = (df["volume"].fillna(0) / 1000.0).round(0).astype("int64")
            df = df.sort_values("dt").drop_duplicates(subset=["dt"]).reset_index(drop=True)
            if not df.empty:
                return df
        except Exception:
            continue
    return pd.DataFrame()


@st.cache_data(ttl=3600, show_spinner=False)
def _fetch_tdcc_finmind(
    stock_id: str,
    start_date: date,
    big_min_lots: int,
    retail_max_lots: int,
    token: str = "",
) -> tuple[pd.DataFrame, str]:
    """從 FinMind 抓取完整 15 級週集保股權分散表並彙總大戶／散戶／總持股人數。"""
    params = {
        "dataset": "TaiwanStockHoldingSharesPer",
        "data_id": stock_id,
        "start_date": (start_date - timedelta(days=45)).strftime("%Y-%m-%d"),
    }
    if token.strip():
        params["token"] = token.strip()

    try:
        resp = requests.get(
            "https://api.finmindtrade.com/api/v4/data",
            params=params,
            headers=DEFAULT_HEADERS,
            timeout=20,
        )
        payload = resp.json()
    except Exception as exc:
        return pd.DataFrame(), f"FinMind 連線失敗：{exc}"

    status = payload.get("status")
    msg = str(payload.get("msg", ""))
    data = payload.get("data") or []
    if status != 200 or not data:
        return pd.DataFrame(), f"FinMind 回傳異常（status={status}, msg={msg}）"

    df_raw = pd.DataFrame(data)
    if df_raw.empty or "HoldingSharesLevel" not in df_raw.columns:
        return pd.DataFrame(), "FinMind 無集保資料"

    big_min_shares = big_min_lots * 1000.0
    retail_max_shares = retail_max_lots * 1000.0

    records = []
    for d_str, grp in df_raw.groupby("date", sort=True):
        big_people = 0
        big_units = 0.0
        big_pct = 0.0

        retail_people = 0
        retail_units = 0.0
        retail_pct = 0.0

        total_people = 0
        total_units = 0.0
        sum_tier_people = 0
        sum_tier_units = 0.0

        for _, r in grp.iterrows():
            kind, lo, hi = _parse_level_bounds(r.get("HoldingSharesLevel", ""))
            ppl = int(float(r.get("people", 0) or 0))
            unit = float(r.get("unit", 0) or 0)
            pct = float(r.get("percent", 0) or 0)

            if kind == "total":
                total_people = ppl
                total_units = unit
                continue
            if kind == "skip":
                continue

            sum_tier_people += ppl
            sum_tier_units += unit

            if lo >= big_min_shares:
                big_people += ppl
                big_units += unit
                big_pct += pct
            if hi <= retail_max_shares:
                retail_people += ppl
                retail_units += unit
                retail_pct += pct

        if total_people <= 0:
            total_people = sum_tier_people
        if total_units <= 0:
            total_units = sum_tier_units

        # 以實際股數反算比例更精準（避免四捨五入累計誤差）
        if total_units > 0:
            big_pct = round((big_units / total_units) * 100.0, 2)
            retail_pct = round((retail_units / total_units) * 100.0, 2)
        else:
            big_pct = round(big_pct, 2)
            retail_pct = round(retail_pct, 2)

        records.append(
            {
                "tdcc_dt": pd.to_datetime(d_str).normalize(),
                "big_pct": big_pct,
                "big_lots": round(big_units / 1000.0, 1),
                "big_people": int(big_people),
                "retail_pct": retail_pct,
                "retail_lots": round(retail_units / 1000.0, 1),
                "retail_people": int(retail_people),
                "total_people": int(total_people),
                "total_lots": round(total_units / 1000.0, 1),
            }
        )

    out = pd.DataFrame(records).sort_values("tdcc_dt").reset_index(drop=True)
    return out, "FinMind（完整 15 級集保股權分散表）"


def _parse_num_str(s: str) -> float | None:
    cleaned = str(s or "").replace(",", "").replace("%", "").strip()
    if not cleaned or cleaned in ("--", "-", "N/A"):
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


@st.cache_data(ttl=3600, show_spinner=False)
def _fetch_tdcc_norway_fallback(stock_id: str) -> tuple[pd.DataFrame, str]:
    """備援來源：神秘金字塔（僅提供 >400 張大戶與總人數，散戶以 <400 張推估）。"""
    url = f"https://norway.twsthr.info/StockHolders.aspx?stock={stock_id}"
    try:
        resp = requests.get(url, headers=DEFAULT_HEADERS, timeout=18)
        if not resp.ok:
            return pd.DataFrame(), f"神秘金字塔連線失敗（HTTP {resp.status_code}）"
    except Exception as exc:
        return pd.DataFrame(), f"神秘金字塔連線失敗：{exc}"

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
        # 欄位結構：[日期, 集保總張數, 總股東人數, 平均張數, >400張張數, >400張%, >400張人數, ...]
        if idx + 6 >= len(tds):
            continue
        total_lots = _parse_num_str(tds[idx + 1])
        total_people = _parse_num_str(tds[idx + 2])
        big_lots = _parse_num_str(tds[idx + 4])
        big_pct = _parse_num_str(tds[idx + 5])
        big_people = _parse_num_str(tds[idx + 6])
        if None in (total_lots, total_people, big_lots, big_pct, big_people):
            continue

        retail_pct = round(max(0.0, 100.0 - big_pct), 2)
        retail_lots = round(max(0.0, total_lots - big_lots), 1)
        retail_people = max(0, int(round(total_people - big_people)))
        records.append(
            {
                "tdcc_dt": pd.to_datetime(date_cell, format="%Y%m%d").normalize(),
                "big_pct": round(big_pct, 2),
                "big_lots": round(big_lots, 1),
                "big_people": int(round(big_people)),
                "retail_pct": retail_pct,
                "retail_lots": retail_lots,
                "retail_people": retail_people,
                "total_people": int(round(total_people)),
                "total_lots": round(total_lots, 1),
            }
        )

    if not records:
        return pd.DataFrame(), "神秘金字塔解析無資料"
    out = pd.DataFrame(records).drop_duplicates(subset=["tdcc_dt"]).sort_values("tdcc_dt").reset_index(drop=True)
    return out, "神秘金字塔（備援模式：大戶 ≥ 400 張／散戶以 < 400 張推估）"


def _add_tdcc_weekly_diffs(tdcc_df: pd.DataFrame) -> pd.DataFrame:
    """在週頻層級先計算週增減，確保日 K 展開時同一週的紅綠配色與 XQ 完全一致。"""
    df = tdcc_df.sort_values("tdcc_dt").reset_index(drop=True).copy()
    df["big_pct_chg"] = df["big_pct"].diff().fillna(0.0).round(2)
    df["big_lots_chg"] = df["big_lots"].diff().fillna(0.0).round(1)
    df["big_people_chg"] = df["big_people"].diff().fillna(0).astype("int64")

    df["retail_pct_chg"] = df["retail_pct"].diff().fillna(0.0).round(2)
    df["retail_lots_chg"] = df["retail_lots"].diff().fillna(0.0).round(1)
    df["retail_people_chg"] = df["retail_people"].diff().fillna(0).astype("int64")

    df["total_people_chg"] = df["total_people"].diff().fillna(0).astype("int64")
    return df


def _resample_weekly_price(price_df: pd.DataFrame) -> pd.DataFrame:
    """將日線 OHLCV 合成自然週 K（週一～週五，日期標記該週最後交易日）。"""
    df = price_df.copy()
    df["wk"] = df["dt"] - pd.to_timedelta((df["dt"].dt.weekday + 1) % 7, unit="D")
    wk = (
        df.groupby("wk", sort=True)
        .agg(
            dt=("dt", "last"),
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
            vol_lots=("vol_lots", "sum"),
        )
        .reset_index(drop=True)
    )
    return wk


def _align_price_and_tdcc(
    price_df: pd.DataFrame,
    tdcc_df: pd.DataFrame,
    freq_mode: str,
    display_start: date,
) -> pd.DataFrame:
    """計算均線並將週集保資料對齊到日 K 或週 K。"""
    base = _resample_weekly_price(price_df) if freq_mode == "還原週線" else price_df.copy()

    for win in (5, 10, 20, 60, 120, 240):
        base[f"sma{win}"] = base["close"].rolling(win).mean().round(2)
    base["vma5"] = base["vol_lots"].rolling(5).mean().round(0)
    base["vma10"] = base["vol_lots"].rolling(10).mean().round(0)
    base["prev_close"] = base["close"].shift(1)
    base["chg"] = (base["close"] - base["prev_close"]).round(2)
    base["chg_pct"] = ((base["chg"] / base["prev_close"]) * 100.0).round(2)

    # 週線模式允許 +2 天容差（防集保日期落在週六補班/公告日）
    base["align_dt"] = base["dt"] + (pd.Timedelta(days=2) if freq_mode == "還原週線" else pd.Timedelta(days=0))
    merged = pd.merge_asof(
        base.sort_values("align_dt"),
        tdcc_df.sort_values("tdcc_dt"),
        left_on="align_dt",
        right_on="tdcc_dt",
        direction="backward",
    )

    merged = merged[merged["dt"] >= pd.Timestamp(display_start)].reset_index(drop=True)
    return merged


def _calc_tight_bounds(series: pd.Series, is_pct: bool = False) -> tuple[float, float]:
    """計算副圖緊密上下界，讓柱體高低變化像 XQ 一樣明顯。"""
    s = pd.to_numeric(series, errors="coerce").dropna()
    if s.empty:
        return 0.0, 100.0 if is_pct else 10.0
    lo, hi = float(s.min()), float(s.max())
    span = hi - lo
    if span <= 0:
        pad = max(abs(hi) * 0.05, 1.0)
    else:
        pad = span * 0.18
    y_min = max(0.0, lo - pad)
    y_max = hi + pad * 0.7
    if is_pct:
        y_max = min(100.0, y_max)
        return round(y_min, 2), round(y_max, 2)
    return round(y_min, 0), round(y_max, 0)


def _to_json_list(series: pd.Series, decimals: int | None = None) -> list:
    out = []
    for v in series.tolist():
        if pd.isna(v):
            out.append(None)
        elif decimals is not None:
            out.append(round(float(v), decimals))
        else:
            out.append(int(v) if isinstance(v, (int,)) else float(v))
    return out


def _build_xq_echarts_html(
    merged: pd.DataFrame,
    stock_id: str,
    stock_name: str,
    freq_mode: str,
    big_label: str,
    retail_label: str,
) -> str:
    """產出 XQ 暗黑風格五層連動 ECharts HTML（主圖 K 線 ＋ 成交量 ＋ 大戶 ＋ 散戶 ＋ 總持股人數）。"""
    dates = merged["dt"].dt.strftime("%Y/%m/%d").tolist()
    # ECharts candlestick 資料順序: [open, close, low, high]
    kline_data = [
        [round(float(r.open), 2), round(float(r.close), 2), round(float(r.low), 2), round(float(r.high), 2)]
        for r in merged.itertuples()
    ]

    vol_bars = []
    for r in merged.itertuples():
        color = "#EF5350" if r.close >= r.open else "#26A69A"
        vol_bars.append({"value": int(r.vol_lots), "itemStyle": {"color": color}})

    def _tdcc_bar_series(val_col: str, chg_col: str) -> list:
        bars = []
        for r in merged.itertuples():
            val = getattr(r, val_col)
            chg = getattr(r, chg_col)
            if pd.isna(val):
                bars.append(None)
                continue
            if pd.isna(chg) or chg == 0:
                color = "#64748B"
            elif chg > 0:
                color = "#D32F2F"  # XQ 週增：紅柱
            else:
                color = "#2E7D32"  # XQ 週減：綠柱
            bars.append({"value": float(val), "itemStyle": {"color": color}})
        return bars

    big_bars = _tdcc_bar_series("big_pct", "big_pct_chg")
    retail_bars = _tdcc_bar_series("retail_pct", "retail_pct_chg")
    total_bars = _tdcc_bar_series("total_people", "total_people_chg")

    big_min, big_max = _calc_tight_bounds(merged["big_pct"], is_pct=True)
    ret_min, ret_max = _calc_tight_bounds(merged["retail_pct"], is_pct=True)
    tot_min, tot_max = _calc_tight_bounds(merged["total_people"], is_pct=False)

    meta_rows = []
    for r in merged.itertuples():
        meta_rows.append(
            {
                "dt": r.dt.strftime("%Y/%m/%d"),
                "tdcc_dt": r.tdcc_dt.strftime("%Y/%m/%d") if pd.notna(r.tdcc_dt) else "--",
                "o": round(float(r.open), 2),
                "h": round(float(r.high), 2),
                "l": round(float(r.low), 2),
                "c": round(float(r.close), 2),
                "chg": None if pd.isna(r.chg) else round(float(r.chg), 2),
                "chg_pct": None if pd.isna(r.chg_pct) else round(float(r.chg_pct), 2),
                "vol": int(r.vol_lots),
                "bp": None if pd.isna(r.big_pct) else round(float(r.big_pct), 2),
                "bp_chg": None if pd.isna(r.big_pct_chg) else round(float(r.big_pct_chg), 2),
                "bl": None if pd.isna(r.big_lots) else round(float(r.big_lots), 1),
                "bl_chg": None if pd.isna(r.big_lots_chg) else round(float(r.big_lots_chg), 1),
                "bn": None if pd.isna(r.big_people) else int(r.big_people),
                "bn_chg": None if pd.isna(r.big_people_chg) else int(r.big_people_chg),
                "rp": None if pd.isna(r.retail_pct) else round(float(r.retail_pct), 2),
                "rp_chg": None if pd.isna(r.retail_pct_chg) else round(float(r.retail_pct_chg), 2),
                "rl": None if pd.isna(r.retail_lots) else round(float(r.retail_lots), 1),
                "rl_chg": None if pd.isna(r.retail_lots_chg) else round(float(r.retail_lots_chg), 1),
                "rn": None if pd.isna(r.retail_people) else int(r.retail_people),
                "rn_chg": None if pd.isna(r.retail_people_chg) else int(r.retail_people_chg),
                "tn": None if pd.isna(r.total_people) else int(r.total_people),
                "tn_chg": None if pd.isna(r.total_people_chg) else int(r.total_people_chg),
            }
        )

    latest_tdcc = merged["tdcc_dt"].dropna()
    latest_tdcc_str = latest_tdcc.iloc[-1].strftime("%m/%d") if not latest_tdcc.empty else "--"

    payload = {
        "title": f"{stock_name}({stock_id}) {freq_mode}",
        "bigLabel": big_label,
        "retailLabel": retail_label,
        "latestTdcc": latest_tdcc_str,
        "dates": dates,
        "kline": kline_data,
        "sma5": _to_json_list(merged["sma5"], 2),
        "sma10": _to_json_list(merged["sma10"], 2),
        "sma20": _to_json_list(merged["sma20"], 2),
        "sma60": _to_json_list(merged["sma60"], 2),
        "sma120": _to_json_list(merged["sma120"], 2),
        "sma240": _to_json_list(merged["sma240"], 2),
        "vol": vol_bars,
        "vma5": _to_json_list(merged["vma5"], 0),
        "vma10": _to_json_list(merged["vma10"], 0),
        "bigBars": big_bars,
        "retailBars": retail_bars,
        "totalBars": total_bars,
        "bigBounds": [big_min, big_max],
        "retBounds": [ret_min, ret_max],
        "totBounds": [tot_min, tot_max],
        "meta": meta_rows,
    }
    payload_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")

    return f"""
<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8" />
  <script src="https://cdn.jsdelivr.net/npm/echarts@5.5.1/dist/echarts.min.js"></script>
  <style>
    html, body {{
      margin: 0;
      padding: 0;
      background-color: #0B0E14;
      color: #E2E8F0;
      font-family: "Microsoft JhengHei", "PingFang TC", sans-serif;
      overflow: hidden;
    }}
    #chart {{
      width: 100%;
      height: 840px;
    }}
  </style>
</head>
<body>
  <div id="chart"></div>
  <script>
    const D = {payload_json};
    const chart = echarts.init(document.getElementById('chart'));

    function fmtNum(n, dec = 0) {{
      if (n === null || n === undefined) return '--';
      return Number(n).toLocaleString('en-US', {{ minimumFractionDigits: dec, maximumFractionDigits: dec }});
    }}
    function fmtLotsWan(lots) {{
      if (lots === null || lots === undefined) return '--';
      if (Math.abs(lots) >= 10000) return (lots / 10000).toFixed(2) + '萬張';
      return fmtNum(lots, 0) + '張';
    }}
    function fmtSigned(n, dec = 0, suffix = '') {{
      if (n === null || n === undefined) return '';
      const cls = n > 0 ? '#FF5252' : (n < 0 ? '#00E676' : '#94A3B8');
      const sign = n > 0 ? '+' : '';
      return `<span style="color:${{cls}};font-weight:700;">(${{sign}}${{fmtNum(n, dec)}}${{suffix}})</span>`;
    }}

    const totalLen = D.dates.length;
    const zoomStart = totalLen > 120 ? Math.max(0, Math.round(((totalLen - 120) / totalLen) * 100)) : 0;

    const option = {{
      backgroundColor: '#0B0E14',
      animation: false,
      legend: {{
        top: 4,
        left: 14,
        textStyle: {{ color: '#CBD5E1', fontSize: 12 }},
        data: ['SMA5', 'SMA10', 'SMA20', 'SMA60', 'SMA120', 'SMA240']
      }},
      title: [
        {{ text: D.title, left: 12, top: 26, textStyle: {{ color: '#FFD54F', fontSize: 13, fontWeight: 700 }} }},
        {{ text: '成交量(張)', left: 12, top: '39.5%', textStyle: {{ color: '#CBD5E1', fontSize: 12 }} }},
        {{ text: `週集保大戶持股（${{D.bigLabel}}）`, left: 12, top: '53.2%', textStyle: {{ color: '#FFD54F', fontSize: 12 }} }},
        {{ text: `週集保散戶持股（${{D.retailLabel}}）`, left: 12, top: '67.5%', textStyle: {{ color: '#90CAF9', fontSize: 12 }} }},
        {{ text: `總持股人數（最新集保 ${{D.latestTdcc}}）`, left: 12, top: '81.8%', textStyle: {{ color: '#F8BBD0', fontSize: 12 }} }}
      ],
      axisPointer: {{
        link: [{{ xAxisIndex: 'all' }}],
        lineStyle: {{ color: '#38BDF8', width: 1, type: 'solid' }}
      }},
      tooltip: {{
        trigger: 'axis',
        axisPointer: {{ type: 'cross' }},
        backgroundColor: 'rgba(13, 18, 28, 0.94)',
        borderColor: '#475569',
        borderWidth: 1,
        textStyle: {{ color: '#F1F5F9', fontSize: 12 }},
        position: function (pos, params, el, elRect, size) {{
          const obj = {{ top: 20 }};
          obj[['left', 'right'][+(pos[0] < size.viewSize[0] / 2)]] = 20;
          return obj;
        }},
        formatter: function (params) {{
          if (!params || !params.length) return '';
          const idx = params[0].dataIndex;
          const m = D.meta[idx];
          if (!m) return '';
          const cClr = m.chg > 0 ? '#FF5252' : (m.chg < 0 ? '#00E676' : '#E2E8F0');
          const sign = m.chg > 0 ? '+' : '';
          return `
            <div style="min-width:255px;line-height:1.55;">
              <div style="border-bottom:1px solid #334155;padding-bottom:4px;margin-bottom:5px;font-weight:700;color:#FFD54F;">
                ${{D.title}} ｜ ${{m.dt}}
              </div>
              <div style="display:flex;justify-content:space-between;"><span>開 / 高 / 低 / 收</span><span>${{fmtNum(m.o,2)}} / ${{fmtNum(m.h,2)}} / ${{fmtNum(m.l,2)}} / <b style="color:${{cClr}}">${{fmtNum(m.c,2)}}</b></span></div>
              <div style="display:flex;justify-content:space-between;"><span>漲跌 / 漲跌幅</span><span style="color:${{cClr}};font-weight:700;">${{m.chg !== null ? sign + fmtNum(m.chg,2) + ' (' + sign + fmtNum(m.chg_pct,2) + '%)' : '--'}}</span></div>
              <div style="display:flex;justify-content:space-between;"><span>成交量</span><span>${{fmtNum(m.vol,0)}} 張</span></div>
              <div style="border-top:1px dashed #334155;margin:5px 0;padding-top:4px;color:#94A3B8;font-size:11.5px;">集保統計日：${{m.tdcc_dt}}</div>
              <div style="display:flex;justify-content:space-between;"><span>大戶持股比例</span><span><b>${{fmtNum(m.bp,2)}}%</b> ${{fmtSigned(m.bp_chg,2,'%')}}</span></div>
              <div style="display:flex;justify-content:space-between;"><span>大戶張數 / 人數</span><span>${{fmtLotsWan(m.bl)}} / ${{fmtNum(m.bn,0)}}人 ${{fmtSigned(m.bn_chg,0,'')}}</span></div>
              <div style="display:flex;justify-content:space-between;margin-top:3px;"><span>散戶持股比例</span><span><b>${{fmtNum(m.rp,2)}}%</b> ${{fmtSigned(m.rp_chg,2,'%')}}</span></div>
              <div style="display:flex;justify-content:space-between;"><span>散戶張數 / 人數</span><span>${{fmtLotsWan(m.rl)}} / ${{fmtNum(m.rn,0)}}人 ${{fmtSigned(m.rn_chg,0,'')}}</span></div>
              <div style="display:flex;justify-content:space-between;margin-top:3px;border-top:1px dashed #334155;padding-top:4px;"><span>總持股人數</span><span><b>${{fmtNum(m.tn,0)}} 人</b> ${{fmtSigned(m.tn_chg,0,'')}}</span></div>
            </div>
          `;
        }}
      }},
      grid: [
        {{ left: 16, right: 76, top: '6.5%', height: '30.5%' }},
        {{ left: 16, right: 76, top: '42.0%', height: '9.5%' }},
        {{ left: 16, right: 76, top: '55.8%', height: '10.2%' }},
        {{ left: 16, right: 76, top: '70.1%', height: '10.2%' }},
        {{ left: 16, right: 76, top: '84.4%', height: '10.2%' }}
      ],
      xAxis: [
        {{ type: 'category', gridIndex: 0, data: D.dates, axisLine: {{ lineStyle: {{ color: '#334155' }} }}, axisLabel: {{ show: false }}, axisTick: {{ show: false }} }},
        {{ type: 'category', gridIndex: 1, data: D.dates, axisLine: {{ lineStyle: {{ color: '#334155' }} }}, axisLabel: {{ show: false }}, axisTick: {{ show: false }} }},
        {{ type: 'category', gridIndex: 2, data: D.dates, axisLine: {{ lineStyle: {{ color: '#334155' }} }}, axisLabel: {{ show: false }}, axisTick: {{ show: false }} }},
        {{ type: 'category', gridIndex: 3, data: D.dates, axisLine: {{ lineStyle: {{ color: '#334155' }} }}, axisLabel: {{ show: false }}, axisTick: {{ show: false }} }},
        {{ type: 'category', gridIndex: 4, data: D.dates, axisLine: {{ lineStyle: {{ color: '#475569' }} }}, axisLabel: {{ color: '#CBD5E1', fontSize: 11 }} }}
      ],
      yAxis: [
        {{
          scale: true, gridIndex: 0, position: 'right',
          splitLine: {{ lineStyle: {{ color: '#1E293B', type: 'dashed' }} }},
          axisLabel: {{ color: '#CBD5E1', fontSize: 11 }}
        }},
        {{
          scale: true, gridIndex: 1, position: 'right', splitNumber: 2,
          splitLine: {{ lineStyle: {{ color: '#1E293B', type: 'dashed' }} }},
          axisLabel: {{ color: '#94A3B8', fontSize: 11, formatter: v => v >= 1000 ? (v/1000).toFixed(0) + 'K' : v }}
        }},
        {{
          gridIndex: 2, position: 'right', min: D.bigBounds[0], max: D.bigBounds[1], splitNumber: 2,
          splitLine: {{ lineStyle: {{ color: '#1E293B', type: 'dashed' }} }},
          axisLabel: {{ color: '#FFD54F', fontSize: 11, formatter: v => Number(v).toFixed(1) + '%' }}
        }},
        {{
          gridIndex: 3, position: 'right', min: D.retBounds[0], max: D.retBounds[1], splitNumber: 2,
          splitLine: {{ lineStyle: {{ color: '#1E293B', type: 'dashed' }} }},
          axisLabel: {{ color: '#90CAF9', fontSize: 11, formatter: v => Number(v).toFixed(1) + '%' }}
        }},
        {{
          gridIndex: 4, position: 'right', min: D.totBounds[0], max: D.totBounds[1], splitNumber: 2,
          splitLine: {{ lineStyle: {{ color: '#1E293B', type: 'dashed' }} }},
          axisLabel: {{ color: '#F8BBD0', fontSize: 11, formatter: v => v >= 1000 ? (v/1000).toFixed(1) + 'K' : v }}
        }}
      ],
      dataZoom: [
        {{ type: 'inside', xAxisIndex: [0, 1, 2, 3, 4], start: zoomStart, end: 100 }},
        {{
          type: 'slider', xAxisIndex: [0, 1, 2, 3, 4], start: zoomStart, end: 100,
          bottom: 4, height: 18, borderColor: '#334155', backgroundColor: '#111827',
          fillerColor: 'rgba(56, 189, 248, 0.22)', textStyle: {{ color: '#94A3B8' }}
        }}
      ],
      series: [
        {{
          name: 'K線', type: 'candlestick', xAxisIndex: 0, yAxisIndex: 0, data: D.kline,
          itemStyle: {{ color: '#EF5350', color0: '#26A69A', borderColor: '#EF5350', borderColor0: '#26A69A' }}
        }},
        {{ name: 'SMA5', type: 'line', xAxisIndex: 0, yAxisIndex: 0, data: D.sma5, showSymbol: false, lineStyle: {{ width: 1.2, color: '#FFD54F' }} }},
        {{ name: 'SMA10', type: 'line', xAxisIndex: 0, yAxisIndex: 0, data: D.sma10, showSymbol: false, lineStyle: {{ width: 1.2, color: '#4FC3F7' }} }},
        {{ name: 'SMA20', type: 'line', xAxisIndex: 0, yAxisIndex: 0, data: D.sma20, showSymbol: false, lineStyle: {{ width: 1.3, color: '#CE93D8' }} }},
        {{ name: 'SMA60', type: 'line', xAxisIndex: 0, yAxisIndex: 0, data: D.sma60, showSymbol: false, lineStyle: {{ width: 1.3, color: '#81C784' }} }},
        {{ name: 'SMA120', type: 'line', xAxisIndex: 0, yAxisIndex: 0, data: D.sma120, showSymbol: false, lineStyle: {{ width: 1.2, color: '#FF8A65' }} }},
        {{ name: 'SMA240', type: 'line', xAxisIndex: 0, yAxisIndex: 0, data: D.sma240, showSymbol: false, lineStyle: {{ width: 1.2, color: '#F06292' }} }},

        {{ name: '成交量', type: 'bar', xAxisIndex: 1, yAxisIndex: 1, data: D.vol, barMaxWidth: 10 }},
        {{ name: 'VMA5', type: 'line', xAxisIndex: 1, yAxisIndex: 1, data: D.vma5, showSymbol: false, lineStyle: {{ width: 1, color: '#FFD54F' }} }},
        {{ name: 'VMA10', type: 'line', xAxisIndex: 1, yAxisIndex: 1, data: D.vma10, showSymbol: false, lineStyle: {{ width: 1, color: '#4FC3F7' }} }},

        {{ name: '大戶持股%', type: 'bar', xAxisIndex: 2, yAxisIndex: 2, data: D.bigBars, barCategoryGap: '18%' }},
        {{ name: '散戶持股%', type: 'bar', xAxisIndex: 3, yAxisIndex: 3, data: D.retailBars, barCategoryGap: '18%' }},
        {{ name: '總持股人數', type: 'bar', xAxisIndex: 4, yAxisIndex: 4, data: D.totalBars, barCategoryGap: '18%' }}
      ]
    }};

    chart.setOption(option);
    window.addEventListener('resize', () => chart.resize());
  </script>
</body>
</html>
"""


def render_page(*args, **kwargs) -> None:
    _inject_app6_dark_css()
    st.markdown("### 週集保大戶／散戶／總持股人數看盤介面")

    directory = common.fetch_tw_stock_directory()
    default_token = ""
    try:
        default_token = str(st.secrets.get("FINMIND_TOKEN", "")).strip()
    except Exception:
        default_token = ""

    with st.sidebar:
        st.markdown("#### 集保看盤設定")
        default_stock = st.session_state.get("chart_stock_id", "3035")
        raw_stock = st.text_input(
            "股票代號或股名",
            value=str(default_stock),
            placeholder="例如：3035 或 智原",
            key="app6_stock_input",
        )
        freq_mode = st.radio(
            "K 線週期",
            ["還原日線", "還原週線"],
            horizontal=True,
            key="app6_freq_mode",
        )
        range_label = st.selectbox(
            "顯示區間",
            ["近 6 個月", "近 1 年", "近 2 年", "近 3 年"],
            index=1,
            key="app6_range_preset",
        )

        st.markdown("---")
        st.markdown("#### 集保分級門檻（對齊 XQ）")
        big_min_lots = st.selectbox(
            "大戶持股門檻（以上）",
            [400, 600, 800, 1000],
            index=0,
            format_func=lambda x: f"≥ {x} 張",
            key="app6_big_lots",
        )
        retail_max_lots = st.selectbox(
            "散戶持股門檻（以下）",
            [10, 20, 50, 100, 200, 400],
            index=3,  # 預設 <= 100 張，對齊 XQ 截圖比例
            format_func=lambda x: f"≤ {x} 張" if x < 400 else "< 400 張（全散戶）",
            key="app6_retail_lots",
        )

        st.markdown("---")
        finmind_token = st.text_input(
            "FinMind Token（選填，免限流）",
            value=default_token,
            type="password",
            help="免費帳號即可使用；若遇雲端共用 IP 限流，可至 FinMind 免費註冊取得 Token 貼入。",
            key="app6_finmind_token",
        )

        if st.button("清除集保快取", width="stretch", key="app6_clear_cache"):
            st.cache_data.clear()
            st.rerun()

    stock_id, stock_name, market = _resolve_stock_input(raw_stock, directory)
    days_map = {"近 6 個月": 185, "近 1 年": 365, "近 2 年": 730, "近 3 年": 1095}
    today = date.today()
    display_start = today - timedelta(days=days_map[range_label])

    with st.spinner(f"正在載入 {stock_name}({stock_id}) 價量與每週集保股權分散資料..."):
        price_df = _fetch_price_history(stock_id, market, display_start, today)
        if price_df.empty:
            st.error(f"查無 **{stock_id}** 的股價資料，請確認股票代號或名稱是否正確。")
            return

        tdcc_df, tdcc_source = _fetch_tdcc_finmind(
            stock_id=stock_id,
            start_date=display_start,
            big_min_lots=big_min_lots,
            retail_max_lots=retail_max_lots,
            token=finmind_token,
        )
        used_fallback = False
        if tdcc_df.empty:
            fb_df, fb_msg = _fetch_tdcc_norway_fallback(stock_id)
            if not fb_df.empty:
                tdcc_df = fb_df
                tdcc_source = fb_msg
                used_fallback = True
            else:
                st.error(f"無法取得 **{stock_id}** 集保資料。\n- 主來源：{tdcc_source}\n- 備援來源：{fb_msg}")
                return

        tdcc_df = _add_tdcc_weekly_diffs(tdcc_df)
        merged = _align_price_and_tdcc(price_df, tdcc_df, freq_mode, display_start)

    if merged.empty:
        st.warning("所選區間內無可繪製資料，請調大顯示區間。")
        return

    # 最新一期集保 KPI 卡片
    latest = tdcc_df.iloc[-1]
    latest_dt = latest["tdcc_dt"].strftime("%Y/%m/%d")

    def _chg_html(val: float, dec: int = 2, suffix: str = "") -> str:
        cls = "app6-up" if val > 0 else ("app6-dn" if val < 0 else "app6-flat")
        sign = "+" if val > 0 else ""
        return f'<span class="{cls}">{sign}{val:,.{dec}f}{suffix}</span>'

    big_label = "≥ 400 張" if used_fallback else f"≥ {big_min_lots} 張"
    retail_label = "< 400 張" if (used_fallback or retail_max_lots == 400) else f"≤ {retail_max_lots} 張"

    st.markdown(
        f"""
        <div class="app6-kpi-row">
          <div class="app6-kpi-card">
            <div class="app6-kpi-title">最新集保日期 ／ 標的</div>
            <div class="app6-kpi-val" style="color:#FFD54F;">{stock_name} ({stock_id})</div>
            <div class="app6-kpi-sub">集保統計日：{latest_dt}</div>
          </div>
          <div class="app6-kpi-card">
            <div class="app6-kpi-title">大戶持股比例（{big_label}）</div>
            <div class="app6-kpi-val">{latest['big_pct']:.2f}%</div>
            <div class="app6-kpi-sub">週變動 {_chg_html(latest['big_pct_chg'], 2, '%')} ｜ {latest['big_lots']:,.0f} 張 ｜ {int(latest['big_people']):,} 人</div>
          </div>
          <div class="app6-kpi-card">
            <div class="app6-kpi-title">散戶持股比例（{retail_label}）</div>
            <div class="app6-kpi-val">{latest['retail_pct']:.2f}%</div>
            <div class="app6-kpi-sub">週變動 {_chg_html(latest['retail_pct_chg'], 2, '%')} ｜ {latest['retail_lots']:,.0f} 張 ｜ {int(latest['retail_people']):,} 人</div>
          </div>
          <div class="app6-kpi-card">
            <div class="app6-kpi-title">總持股人數</div>
            <div class="app6-kpi-val">{int(latest['total_people']):,} 人</div>
            <div class="app6-kpi-sub">週變動 {_chg_html(latest['total_people_chg'], 0, ' 人')}</div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if used_fallback:
        st.markdown(
            f'<div class="app6-warn">目前使用備援來源：<b>{tdcc_source}</b>（若需自訂 ≤ 50 / ≤ 100 張散戶或 ≥ 1000 張大戶，建議於左側欄填入免費 FinMind Token）。</div>',
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            f'<div class="app6-banner">資料來源：<b>{tdcc_source}</b> ｜ 柱狀圖配色與 XQ 相同：<span class="app6-up">紅柱 = 較上週增加</span>、<span class="app6-dn">綠柱 = 較上週減少</span>（滾輪可縮放區間）。</div>',
            unsafe_allow_html=True,
        )

    chart_html = _build_xq_echarts_html(
        merged=merged,
        stock_id=stock_id,
        stock_name=stock_name,
        freq_mode=freq_mode,
        big_label=big_label,
        retail_label=retail_label,
    )
    components.html(chart_html, height=855, scrolling=False)

    # 下方提供每週集保歷史明細表與 CSV 下載
    with st.expander(f"查看每週集保歷史明細表（共 {len(tdcc_df)} 週）", expanded=False):
        tbl = tdcc_df.sort_values("tdcc_dt", ascending=False).copy()
        tbl["集保日期"] = tbl["tdcc_dt"].dt.strftime("%Y/%m/%d")
        show_df = pd.DataFrame(
            {
                "集保日期": tbl["集保日期"],
                f"大戶%({big_label})": tbl["big_pct"],
                "大戶%週增減": tbl["big_pct_chg"],
                "大戶張數": tbl["big_lots"],
                "大戶人數": tbl["big_people"],
                "大戶人數週增減": tbl["big_people_chg"],
                f"散戶%({retail_label})": tbl["retail_pct"],
                "散戶%週增減": tbl["retail_pct_chg"],
                "散戶張數": tbl["retail_lots"],
                "散戶人數": tbl["retail_people"],
                "總持股人數": tbl["total_people"],
                "總人數週增減": tbl["total_people_chg"],
            }
        )
        csv_bytes = show_df.to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig")
        st.download_button(
            "下載週集保明細 CSV",
            data=csv_bytes,
            file_name=f"{stock_id}_{stock_name}_週集保明細.csv",
            mime="text/csv",
            key="app6_dl_csv",
        )
        st.dataframe(show_df, width="stretch", hide_index=True, height=380)
