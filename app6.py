import html as html_lib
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


def _resolve_stock_input(query: str, directory: dict[str, dict]) -> tuple[str, str, str, list[tuple[str, str]]]:
    """支援輸入代號（如 3035）或股名（如 智原），並回傳候選清單。"""
    q = query.strip()
    if not q:
        return "", "", "TW", []

    m_lead = re.match(r"^(\d{4,6}[A-Za-z]?)\s+(.+)$", q)
    if m_lead:
        code = m_lead.group(1).upper()
        info = directory.get(code, {})
        name = info.get("name") or m_lead.group(2).strip()
        return code, name, info.get("market", "TW"), [(code, name)]

    q_up = q.upper()
    if q_up in directory:
        info = directory[q_up]
        return q_up, info.get("name", ""), info.get("market", "TW"), [(q_up, info.get("name", ""))]

    if re.fullmatch(r"\d{4,6}[A-Za-z]?", q_up):
        return q_up, "", "TW", [(q_up, "")]

    for code, info in directory.items():
        if info.get("name", "").strip().upper() == q_up:
            return code, info["name"], info.get("market", "TW"), [(code, info["name"])]

    matches = []
    for code, info in directory.items():
        name = info.get("name", "").strip()
        if name and (q_up in name.upper() or q_up in code.upper()):
            matches.append(
                (0 if (name.upper().startswith(q_up) or code.upper().startswith(q_up)) else 1, len(name), code, name)
            )
    matches.sort()
    cands = [(c, n) for _, _, c, n in matches[:30]]
    if cands:
        c0, n0 = cands[0]
        return c0, n0, directory.get(c0, {}).get("market", "TW"), cands
    return "", "", "TW", []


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


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_price_history(stock_id: str, market: str, start_date: date, end_date: date, freq: str = "D") -> pd.DataFrame:
    """抓取還原日線 OHLCV（並以交易所最新收盤補強當日資料）。"""
    if freq == "M":
        fetch_start = date(2000, 1, 1)
    elif freq == "W":
        fetch_start = min(start_date - timedelta(days=2000), date(2010, 1, 1))
    else:
        fetch_start = start_date - timedelta(days=420)
    fetch_end = end_date + timedelta(days=3)

    symbols = [f"{stock_id}.TWO", f"{stock_id}.TW"] if market == "TWO" else [f"{stock_id}.TW", f"{stock_id}.TWO"]
    df = pd.DataFrame()
    for sym in symbols:
        try:
            raw = yf.Ticker(sym).history(
                start=fetch_start.strftime("%Y-%m-%d"),
                end=fetch_end.strftime("%Y-%m-%d"),
                auto_adjust=True,
            )
            if raw is None or raw.empty:
                continue
            if isinstance(raw.columns, pd.MultiIndex):
                raw.columns = [c[0] for c in raw.columns]
            tmp = raw.reset_index()
            date_col = "Date" if "Date" in tmp.columns else tmp.columns[0]
            tmp["dt"] = pd.to_datetime(tmp[date_col]).dt.tz_localize(None).dt.normalize()
            tmp = tmp.rename(
                columns={"Open": "open", "High": "high", "Low": "low", "Close": "close", "Volume": "volume"}
            )
            tmp = tmp[["dt", "open", "high", "low", "close", "volume"]].dropna(subset=["open", "high", "low", "close"])
            if not tmp.empty:
                df = tmp
                break
        except Exception:
            continue

    if df.empty:
        return pd.DataFrame()

    directory = common.fetch_tw_stock_directory()
    info = directory.get(stock_id, {})
    if info.get("date_str") and None not in (info.get("open"), info.get("high"), info.get("low"), info.get("close")):
        patch_dt = pd.Timestamp(info["date_str"]).normalize()
        if patch_dt > df["dt"].max():
            patch_row = pd.DataFrame(
                [
                    {
                        "dt": patch_dt,
                        "open": float(info["open"]),
                        "high": float(info["high"]),
                        "low": float(info["low"]),
                        "close": float(info["close"]),
                        "volume": float(info.get("volume") or 0.0),
                    }
                ]
            )
            df = pd.concat([df, patch_row], ignore_index=True)

    df["vol_lots"] = (df["volume"].fillna(0) / 1000.0).round(0).astype("int64")
    df = df.drop_duplicates(subset=["dt"], keep="last").sort_values("dt").reset_index(drop=True)
    return df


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
        "start_date": (start_date - timedelta(days=75)).strftime("%Y-%m-%d"),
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
        big_people, big_units, big_pct = 0, 0.0, 0.0
        retail_people, retail_units, retail_pct = 0, 0.0, 0.0
        total_people, total_units = 0, 0.0
        sum_tier_people, sum_tier_units = 0, 0.0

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
    """備援來源：神秘金字塔（大戶 ≥ 400 張與總人數，散戶以 < 400 張推估）。"""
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
    return out, "神秘金字塔（備援模式：大戶 ≥ 400 張／散戶 < 400 張）"


def _add_tdcc_weekly_diffs(tdcc_df: pd.DataFrame) -> pd.DataFrame:
    """在週頻層級計算週增減，讓日 K 展開時同一週的紅綠配色與 XQ 一致。"""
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
    """將日線 OHLCV 合成自然週 K（日期標記該週最後交易日）。"""
    df = price_df.copy()
    df["wk"] = df["dt"] - pd.to_timedelta((df["dt"].dt.weekday + 1) % 7, unit="D")
    return (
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


def _resample_monthly_price(price_df: pd.DataFrame) -> pd.DataFrame:
    """將日線 OHLCV 合成自然月 K（日期標記該月最後交易日）。"""
    df = price_df.copy()
    df["mo"] = df["dt"].dt.to_period("M")
    return (
        df.groupby("mo", sort=True)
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


def _align_price_and_tdcc(
    price_df: pd.DataFrame,
    tdcc_df: pd.DataFrame,
    freq_code: str,
    display_start: date,
    display_end: date,
) -> pd.DataFrame:
    """計算均線、量均線並將每週集保資料對齊至日 K、週 K 或月 K。"""
    if freq_code == "M":
        base = _resample_monthly_price(price_df)
    elif freq_code == "W":
        base = _resample_weekly_price(price_df)
    else:
        base = price_df.copy()

    for win, _ in SMA_CONFIG:
        base[f"SMA{win}"] = base["close"].rolling(win).mean()
        base[f"SMA{win}_dir"] = (base[f"SMA{win}"] >= base[f"SMA{win}"].shift(1)).astype(int)

    base["vma5"] = base["vol_lots"].rolling(5).mean()
    base["vma5_dir"] = (base["vma5"] >= base["vma5"].shift(1)).astype(int)
    base["vma10"] = base["vol_lots"].rolling(10).mean()
    base["vma10_dir"] = (base["vma10"] >= base["vma10"].shift(1)).astype(int)

    base["prev_close"] = base["close"].shift(1)
    base["chg"] = base["close"] - base["prev_close"]
    base["chg_pct"] = (base["chg"] / base["prev_close"]) * 100.0

    base["align_dt"] = base["dt"] + (pd.Timedelta(days=2) if freq_code in ("W", "M") else pd.Timedelta(days=0))
    merged = pd.merge_asof(
        base.sort_values("align_dt"),
        tdcc_df.sort_values("tdcc_dt"),
        left_on="align_dt",
        right_on="tdcc_dt",
        direction="backward",
    )

    if freq_code == "M":
        merged["big_pct_chg"] = merged["big_pct"].diff().round(2)
        merged["big_lots_chg"] = merged["big_lots"].diff().round(1)
        merged["big_people_chg"] = merged["big_people"].diff()
        merged["retail_pct_chg"] = merged["retail_pct"].diff().round(2)
        merged["retail_lots_chg"] = merged["retail_lots"].diff().round(1)
        merged["retail_people_chg"] = merged["retail_people"].diff()
        merged["total_people_chg"] = merged["total_people"].diff()

    merged = merged[
        (merged["dt"] >= pd.Timestamp(display_start)) & (merged["dt"] <= pd.Timestamp(display_end))
    ].reset_index(drop=True)
    wds = ["一", "二", "三", "四", "五", "六", "日"]
    merged["date_str"] = merged["dt"].dt.strftime("%Y/%m/%d")
    merged["weekday"] = merged["dt"].dt.day_of_week.map(lambda i: wds[i])
    return merged


def _calc_tight_bounds(series: pd.Series, is_pct: bool = False) -> tuple[float, float]:
    """計算副圖緊密上下界，讓柱體高低變化像 XQ 一樣明顯。"""
    s = pd.to_numeric(series, errors="coerce").dropna()
    if s.empty:
        return 0.0, 100.0 if is_pct else 10.0
    lo, hi = float(s.min()), float(s.max())
    span = hi - lo
    pad = max(abs(hi) * 0.05, 1.0) if span <= 0 else span * 0.18
    y_min = max(0.0, lo - pad)
    y_max = hi + pad * 0.7
    if is_pct:
        y_max = min(100.0, y_max)
        return round(y_min, 2), round(y_max, 2)
    return round(y_min, 0), round(y_max, 0)


def _render_xq_tdcc_chart(
    stock_id: str,
    stock_name: str,
    freq_title: str,
    merged: pd.DataFrame,
    big_label: str,
    retail_label: str,
    chg_unit: str = "週增減",
) -> None:
    """XQ 暗黑五層介面（v2-對齊）：左側精簡固定查價欄（176px），各區塊標題與右側副圖橫條水平切齊一直線。"""
    records = []
    for _, r in merged.iterrows():
        records.append(
            {
                "date": r["date_str"],
                "wd": r["weekday"],
                "tdccDate": r["tdcc_dt"].strftime("%Y/%m/%d") if pd.notna(r["tdcc_dt"]) else "--",
                "open": round(float(r["open"]), 2),
                "high": round(float(r["high"]), 2),
                "low": round(float(r["low"]), 2),
                "close": round(float(r["close"]), 2),
                "prevClose": None if pd.isna(r["prev_close"]) else round(float(r["prev_close"]), 2),
                "change": None if pd.isna(r["chg"]) else round(float(r["chg"]), 2),
                "changePct": None if pd.isna(r["chg_pct"]) else round(float(r["chg_pct"]), 2),
                "vol": int(r["vol_lots"]),
                "vma5": None if pd.isna(r["vma5"]) else int(round(float(r["vma5"]))),
                "vma5Dir": 1 if pd.isna(r["vma5"]) else int(r["vma5_dir"]),
                "vma10": None if pd.isna(r["vma10"]) else int(round(float(r["vma10"]))),
                "vma10Dir": 1 if pd.isna(r["vma10"]) else int(r["vma10_dir"]),
                "smas": {
                    str(p): (None if pd.isna(r[f"SMA{p}"]) else round(float(r[f"SMA{p}"]), 2))
                    for p, _ in SMA_CONFIG
                },
                "smaDirs": {
                    str(p): (1 if pd.isna(r[f"SMA{p}"]) else int(r[f"SMA{p}_dir"]))
                    for p, _ in SMA_CONFIG
                },
                "bp": None if pd.isna(r["big_pct"]) else round(float(r["big_pct"]), 2),
                "bpChg": None if pd.isna(r["big_pct_chg"]) else round(float(r["big_pct_chg"]), 2),
                "bl": None if pd.isna(r["big_lots"]) else round(float(r["big_lots"]), 1),
                "blChg": None if pd.isna(r["big_lots_chg"]) else round(float(r["big_lots_chg"]), 1),
                "bn": None if pd.isna(r["big_people"]) else int(round(float(r["big_people"]))),
                "bnChg": None if pd.isna(r["big_people_chg"]) else int(round(float(r["big_people_chg"]))),
                "rp": None if pd.isna(r["retail_pct"]) else round(float(r["retail_pct"]), 2),
                "rpChg": None if pd.isna(r["retail_pct_chg"]) else round(float(r["retail_pct_chg"]), 2),
                "rl": None if pd.isna(r["retail_lots"]) else round(float(r["retail_lots"]), 1),
                "rlChg": None if pd.isna(r["retail_lots_chg"]) else round(float(r["retail_lots_chg"]), 1),
                "rn": None if pd.isna(r["retail_people"]) else int(round(float(r["retail_people"]))),
                "rnChg": None if pd.isna(r["retail_people_chg"]) else int(round(float(r["retail_people_chg"]))),
                "tn": None if pd.isna(r["total_people"]) else int(round(float(r["total_people"]))),
                "tnChg": None if pd.isna(r["total_people_chg"]) else int(round(float(r["total_people_chg"]))),
            }
        )

    vol_bars = [
        {"value": int(r["vol_lots"]), "itemStyle": {"color": "#FF3B30" if r["close"] >= r["open"] else "#00E676"}}
        for _, r in merged.iterrows()
    ]

    def _tdcc_bar_series(val_col: str, chg_col: str) -> list:
        bars = []
        for _, r in merged.iterrows():
            val, chg = r[val_col], r[chg_col]
            if pd.isna(val):
                bars.append(None)
                continue
            if pd.isna(chg) or chg == 0:
                color = "#64748B"
            elif chg > 0:
                color = "#D32F2F"
            else:
                color = "#2E7D32"
            bars.append({"value": float(val), "itemStyle": {"color": color}})
        return bars

    big_min, big_max = _calc_tight_bounds(merged["big_pct"], is_pct=True)
    ret_min, ret_max = _calc_tight_bounds(merged["retail_pct"], is_pct=True)
    tot_min, tot_max = _calc_tight_bounds(merged["total_people"], is_pct=False)

    latest_tdcc = merged["tdcc_dt"].dropna()
    latest_tdcc_mmdd = latest_tdcc.iloc[-1].strftime("%m/%d") if not latest_tdcc.empty else "--"

    data_json = json.dumps(
        {
            "stockId": stock_id,
            "stockName": stock_name or stock_id,
            "freqLabel": freq_title,
            "bigLabel": big_label,
            "retailLabel": retail_label,
            "chgUnit": chg_unit,
            "latestTdcc": latest_tdcc_mmdd,
            "records": records,
            "smas": [{"period": str(p), "color": c} for p, c in SMA_CONFIG],
            "volBars": vol_bars,
            "bigBars": _tdcc_bar_series("big_pct", "big_pct_chg"),
            "retailBars": _tdcc_bar_series("retail_pct", "retail_pct_chg"),
            "totalBars": _tdcc_bar_series("total_people", "total_people_chg"),
            "bigBounds": [big_min, big_max],
            "retBounds": [ret_min, ret_max],
            "totBounds": [tot_min, tot_max],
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
  .ver-tag {{ color:#64748B; font-size:11px; border:1px solid #334155; padding:1px 5px; border-radius:3px; }}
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
  .sub-strip {{ position:absolute; left:0; right:68px; height:24px; background:rgba(12,13,18,0.94); border-top:1px solid #7A2929; border-bottom:1px solid #2A2D35; padding:0 8px; display:flex; align-items:center; gap:8px; font-size:11.5px; pointer-events:none; z-index:5; white-space:nowrap; overflow:hidden; }}
  .sub-strip.gold-strip {{ border-top:1px solid #D4A017; border-bottom:1px solid #6E5A1E; background:rgba(24,19,8,0.95); }}
  .b-tag {{ color:#B0BEC5; }} .b-stat {{ color:#D0D4DC; }}
  .b-name {{ background:#191D26; border:1px solid #4A5162; color:#FFF; padding:1px 6px; font-weight:700; border-radius:2px; }}
  .b-name.gold-name {{ background:#2C230B; border:1px solid #D4A017; color:#FFD54F; }}

  /* 左側精簡固定查價欄：各副圖區塊與右側橫條 1:1 水平切齊 */
  #inquiry-panel {{ position:relative; width:176px; flex-shrink:0; height:100%; background:#05070A; border-right:2px solid #4A5162; overflow:hidden; font-size:11.5px; }}
  .inq-blk {{ position:absolute; left:0; right:0; overflow:hidden; }}
  .inq-top-date {{ height:24px; line-height:23px; background:#101726; border-bottom:1px solid #3B4761; padding:0 5px; text-align:center; font-weight:700; color:#00E5FF; font-size:12px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }}
  .inq-sma-hdr {{ height:20px; line-height:18px; background:#0E238A; color:#FFFFFF; font-weight:700; text-align:center; padding:0 4px; font-size:11px; border-top:1px solid #2C48C2; border-bottom:1px solid #1C2E7A; white-space:nowrap; overflow:hidden; }}
  .inq-sec-bar {{ display:block; height:24px; line-height:22px; background:#0E238A; color:#FFFFFF; font-weight:700; text-align:center; padding:0 4px; font-size:11.5px; border-top:1px solid #7A2929; border-bottom:1px solid #2A2D35; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }}
  .inq-sec-bar.gold-bar {{ background:#4A3608; color:#FFD54F; border-top:1px solid #D4A017; border-bottom:1px solid #6E5A1E; }}
  .inq-sec-sub {{ color:#CBD5E1; font-weight:400; font-size:10.5px; margin-left:2px; }}
  .inq-blk-body {{ padding-top:4px; }}
  .inq-row-sm {{ display:flex; justify-content:space-between; align-items:center; height:19px; line-height:18px; padding:0 6px; border-bottom:1px solid #161A22; gap:4px; white-space:nowrap; }}
  .inq-row {{ display:flex; justify-content:space-between; align-items:center; height:26px; line-height:24px; padding:0 6px; border-bottom:1px solid #161A22; gap:4px; white-space:nowrap; }}
  .inq-lbl {{ color:#CFD8DC; flex-shrink:0; }}
  .inq-val {{ color:#FFF; font-family:Consolas,monospace; font-weight:700; text-align:right; }}
</style></head><body>
<div class="wrapper" id="chart-wrapper" tabindex="0">
  <div class="top-header">
    <div class="top-left" id="top-info"></div>
    <div class="top-right">
      <span class="ver-tag">v2-對齊</span>
      <button class="btn-toggle active-lock" id="toggle-lock-btn" title="點擊圖表鎖定日期，按 ← / → 鍵可微調">模式：XQ點擊鎖定</button>
      <button class="btn-toggle" id="toggle-inq-btn">隱藏 查價欄</button>
    </div>
  </div>
  <div class="sma-bar" id="sma-bar"></div>
  <div class="main-body">
    <div id="inquiry-panel">
      <div class="inq-blk" id="inq-kline" style="top:0; height:304px;"></div>
      <div class="inq-blk" id="inq-vol" style="top:304px; height:156px;"></div>
      <div class="inq-blk" id="inq-big" style="top:460px; height:156px;"></div>
      <div class="inq-blk" id="inq-retail" style="top:616px; height:156px;"></div>
      <div class="inq-blk" id="inq-total" style="top:772px; height:208px;"></div>
    </div>
    <div class="chart-area">
      <div id="main-chart"></div>
      <div class="sub-strip" id="strip-0" style="top:304px;"></div>
      <div class="sub-strip" id="strip-1" style="top:460px;"></div>
      <div class="sub-strip" id="strip-2" style="top:616px;"></div>
      <div class="sub-strip gold-strip" id="strip-3" style="top:772px;"></div>
    </div>
  </div>
</div>
<script>
const P = {data_json}, records = P.records, smas = P.smas;
const dates = records.map(r => r.date);
const ohlc = records.map(r => [r.open, r.close, r.low, r.high]);
const fNum = (v, d=2) => (v===null||v===undefined||Number.isNaN(v)) ? "--" : Number(v).toFixed(d);
const fInt = v => (v===null||v===undefined||Number.isNaN(v)) ? "--" : Math.round(v).toLocaleString("en-US");
const fWan = v => (v===null||v===undefined||Number.isNaN(v)) ? "--" : (Math.abs(v)>=10000 ? (v/10000).toFixed(2)+"萬" : Math.round(v).toLocaleString("en-US"));
const pCls = (v, r) => (v===null||r===null||r===undefined) ? "val-eq" : (v>r ? "val-up" : (v<r ? "val-dn" : "val-eq"));
const arr = up => up ? '<span style="color:#FF4444;margin-left:1px;">↑</span>' : '<span style="color:#00E676;margin-left:1px;">↓</span>';
const kFmt = v => Math.abs(v)>=1000 ? (v/1000).toFixed(Math.abs(v)>=10000?0:1)+"K" : String(Math.round(v));
const dBadge = (v, d=0, suf="") => {{
  if (v===null||v===undefined||Number.isNaN(v)) return "";
  if (v===0) return '<span style="color:#9AA0A6;margin-left:2px;">(=)</span>';
  const cls = v>0 ? "val-up" : "val-dn";
  const sg = v>0 ? "+" : "";
  const txt = d>0 ? Number(v).toFixed(d) : Math.round(v).toLocaleString("en-US");
  return `<span class="${{cls}}" style="margin-left:2px;">(${{sg}}${{txt}}${{suf}})</span>`;
}};
const cClsOf = v => (v===null||v===undefined||v===0) ? "val-eq" : (v>0 ? "val-up" : "val-dn");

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

  document.getElementById("strip-0").innerHTML =
    `<span class="b-tag">副圖一</span><span class="b-name">成交量</span>` +
    `<span class="b-stat">量 <span class="val-eq">${{fInt(r.vol)}}</span> 張</span>` +
    `<span class="b-stat" style="color:#FFD54F;">MA5 ${{fInt(r.vma5)}}${{r.vma5!==null?arr(r.vma5Dir===1):""}}</span>` +
    `<span class="b-stat" style="color:#4FC3F7;">MA10 ${{fInt(r.vma10)}}${{r.vma10!==null?arr(r.vma10Dir===1):""}}</span>`;

  document.getElementById("strip-1").innerHTML =
    `<span class="b-tag">副圖二</span><span class="b-name">大戶(${{P.bigLabel}})</span>` +
    `<span class="b-stat">比例 <span class="${{cClsOf(r.bpChg)}}">${{fNum(r.bp)}}%</span>${{dBadge(r.bpChg,2,"%")}}</span>` +
    `<span class="b-stat">張數 <span class="val-eq">${{fWan(r.bl)}}</span></span>` +
    `<span class="b-stat">人數 <span class="val-eq">${{fInt(r.bn)}}</span>${{dBadge(r.bnChg,0,"")}}</span>` +
    `<span class="b-tag">${{r.tdccDate}}</span>`;

  document.getElementById("strip-2").innerHTML =
    `<span class="b-tag">副圖三</span><span class="b-name">散戶(${{P.retailLabel}})</span>` +
    `<span class="b-stat">比例 <span class="${{cClsOf(r.rpChg)}}">${{fNum(r.rp)}}%</span>${{dBadge(r.rpChg,2,"%")}}</span>` +
    `<span class="b-stat">張數 <span class="val-eq">${{fWan(r.rl)}}</span></span>` +
    `<span class="b-stat">人數 <span class="val-eq">${{fInt(r.rn)}}</span>${{dBadge(r.rnChg,0,"")}}</span>`;

  document.getElementById("strip-3").innerHTML =
    `<span class="b-tag">副圖四</span><span class="b-name gold-name">總持股人數(${{P.latestTdcc}})</span>` +
    `<span class="b-stat">總人數 <span class="${{cClsOf(r.tnChg)}}">${{fInt(r.tn)}}</span> 人${{dBadge(r.tnChg,0,"")}}</span>` +
    `<span class="b-tag">統計日 ${{r.tdccDate}}</span>`;

  const smaRows = smas.map(s =>
    `<div class="inq-row-sm"><span class="inq-lbl" style="color:${{s.color}}">SMA${{s.period}}</span><span class="inq-val">${{fNum(r.smas[s.period])}}${{r.smas[s.period]!==null?arr(r.smaDirs[s.period]===1):""}}</span></div>`
  ).join("");

  document.getElementById("inq-kline").innerHTML =
    `<div class="inq-top-date">${{r.date}}(${{r.wd}})</div>` +
    `<div class="inq-row-sm"><span class="inq-lbl">開</span><span class="inq-val ${{pCls(r.open,ref)}}">${{fNum(r.open)}}</span></div>` +
    `<div class="inq-row-sm"><span class="inq-lbl">高</span><span class="inq-val ${{pCls(r.high,ref)}}">${{fNum(r.high)}}</span></div>` +
    `<div class="inq-row-sm"><span class="inq-lbl">低</span><span class="inq-val ${{pCls(r.low,ref)}}">${{fNum(r.low)}}</span></div>` +
    `<div class="inq-row-sm"><span class="inq-lbl">收</span><span class="inq-val ${{pCls(r.close,ref)}}">${{fNum(r.close)}}</span></div>` +
    `<div class="inq-row-sm"><span class="inq-lbl">漲跌</span><span class="inq-val ${{cCls}}">${{r.change===null?"--":sg+fNum(r.change)}}</span></div>` +
    `<div class="inq-row-sm"><span class="inq-lbl">漲幅</span><span class="inq-val ${{cCls}}">${{r.changePct===null?"--":sg+fNum(r.changePct)+"%"}}</span></div>` +
    `<div class="inq-row-sm"><span class="inq-lbl">游標</span><span class="inq-val" style="color:#00E5FF;">${{fNum(curVal)}}</span></div>` +
    `<div class="inq-sma-hdr">均線</div>` +
    smaRows;

  document.getElementById("inq-vol").innerHTML =
    `<div class="inq-sec-bar">成交量</div>` +
    `<div class="inq-blk-body">` +
      `<div class="inq-row"><span class="inq-lbl">量</span><span class="inq-val">${{fInt(r.vol)}}張</span></div>` +
      `<div class="inq-row"><span class="inq-lbl" style="color:#FFD54F;">MA5</span><span class="inq-val">${{fInt(r.vma5)}}張${{r.vma5!==null?arr(r.vma5Dir===1):""}}</span></div>` +
      `<div class="inq-row"><span class="inq-lbl" style="color:#4FC3F7;">MA10</span><span class="inq-val">${{fInt(r.vma10)}}張${{r.vma10!==null?arr(r.vma10Dir===1):""}}</span></div>` +
    `</div>`;

  document.getElementById("inq-big").innerHTML =
    `<div class="inq-sec-bar">大戶<span class="inq-sec-sub">(${{P.bigLabel}})</span></div>` +
    `<div class="inq-blk-body">` +
      `<div class="inq-row"><span class="inq-lbl">統計</span><span class="inq-val" style="color:#9AA0A6;">${{r.tdccDate}}</span></div>` +
      `<div class="inq-row"><span class="inq-lbl">比例</span><span class="inq-val ${{cClsOf(r.bpChg)}}">${{fNum(r.bp)}}%${{dBadge(r.bpChg,2,"%")}}</span></div>` +
      `<div class="inq-row"><span class="inq-lbl">張數</span><span class="inq-val">${{fWan(r.bl)}}張</span></div>` +
      `<div class="inq-row"><span class="inq-lbl">人數</span><span class="inq-val">${{fInt(r.bn)}}${{dBadge(r.bnChg,0,"")}}</span></div>` +
    `</div>`;

  document.getElementById("inq-retail").innerHTML =
    `<div class="inq-sec-bar">散戶<span class="inq-sec-sub">(${{P.retailLabel}})</span></div>` +
    `<div class="inq-blk-body">` +
      `<div class="inq-row"><span class="inq-lbl">比例</span><span class="inq-val ${{cClsOf(r.rpChg)}}">${{fNum(r.rp)}}%${{dBadge(r.rpChg,2,"%")}}</span></div>` +
      `<div class="inq-row"><span class="inq-lbl">張數</span><span class="inq-val">${{fWan(r.rl)}}張</span></div>` +
      `<div class="inq-row"><span class="inq-lbl">人數</span><span class="inq-val">${{fInt(r.rn)}}${{dBadge(r.rnChg,0,"")}}</span></div>` +
    `</div>`;

  document.getElementById("inq-total").innerHTML =
    `<div class="inq-sec-bar gold-bar">總持股人數<span class="inq-sec-sub">(${{P.latestTdcc}})</span></div>` +
    `<div class="inq-blk-body">` +
      `<div class="inq-row"><span class="inq-lbl">統計</span><span class="inq-val" style="color:#9AA0A6;">${{r.tdccDate}}</span></div>` +
      `<div class="inq-row"><span class="inq-lbl">人數</span><span class="inq-val ${{cClsOf(r.tnChg)}}">${{fInt(r.tn)}}${{dBadge(r.tnChg,0,"")}}</span></div>` +
    `</div>`;
}}

const chart = echarts.init(document.getElementById("main-chart"), null, {{ renderer:"canvas" }});
const series = [
  {{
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
  }},
  ...smas.map(s => ({{
    name:"SMA"+s.period, type:"line", xAxisIndex:0, yAxisIndex:0,
    data:records.map(r=>r.smas[s.period]), showSymbol:false, lineStyle:{{ color:s.color, width:1.15 }}
  }})),
  {{ id:"s-vol", name:"成交量", type:"bar", xAxisIndex:1, yAxisIndex:1, data:P.volBars, barMaxWidth:8 }},
  {{ name:"MA5", type:"line", xAxisIndex:1, yAxisIndex:1, data:records.map(r=>r.vma5), showSymbol:false, lineStyle:{{ color:"#FFD54F", width:1.1 }} }},
  {{ name:"MA10", type:"line", xAxisIndex:1, yAxisIndex:1, data:records.map(r=>r.vma10), showSymbol:false, lineStyle:{{ color:"#4FC3F7", width:1.1 }} }},
  {{ id:"s-big", name:"大戶持股%", type:"bar", xAxisIndex:2, yAxisIndex:2, data:P.bigBars, barCategoryGap:"16%" }},
  {{ id:"s-retail", name:"散戶持股%", type:"bar", xAxisIndex:3, yAxisIndex:3, data:P.retailBars, barCategoryGap:"16%" }},
  {{ id:"s-total", name:"總持股人數", type:"bar", xAxisIndex:4, yAxisIndex:4, data:P.totalBars, barCategoryGap:"16%" }}
];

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
  yAxis:[
    {{ gridIndex:0, position:"right", scale:true, axisLabel:{{ color:"#FFF", fontSize:11.5, formatter:v=>v.toFixed(1) }}, splitLine:{{ lineStyle:{{ color:"#221A1A" }} }}, axisLine:{{ show:true, lineStyle:{{ color:"#444854" }} }} }},
    {{ gridIndex:1, position:"right", scale:true, splitNumber:3, axisLabel:{{ color:"#CFD8DC", fontSize:11, formatter:kFmt }}, splitLine:{{ lineStyle:{{ color:"#1B1D24" }} }}, axisLine:{{ show:true, lineStyle:{{ color:"#444854" }} }} }},
    {{ gridIndex:2, position:"right", min:P.bigBounds[0], max:P.bigBounds[1], splitNumber:3, axisLabel:{{ color:"#CFD8DC", fontSize:11, formatter:v=>Number(v).toFixed(1)+"%" }}, splitLine:{{ lineStyle:{{ color:"#1B1D24" }} }}, axisLine:{{ show:true, lineStyle:{{ color:"#444854" }} }} }},
    {{ gridIndex:3, position:"right", min:P.retBounds[0], max:P.retBounds[1], splitNumber:3, axisLabel:{{ color:"#CFD8DC", fontSize:11, formatter:v=>Number(v).toFixed(1)+"%" }}, splitLine:{{ lineStyle:{{ color:"#1B1D24" }} }}, axisLine:{{ show:true, lineStyle:{{ color:"#444854" }} }} }},
    {{ gridIndex:4, position:"right", min:P.totBounds[0], max:P.totBounds[1], splitNumber:3, axisLabel:{{ color:"#FFD54F", fontSize:11, formatter:kFmt }}, splitLine:{{ lineStyle:{{ color:"#262112" }} }}, axisLine:{{ show:true, lineStyle:{{ color:"#6E5A1E" }} }} }}
  ],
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
  const vLine = {{
    xAxis: dStr,
    lineStyle: {{ color:"#00E5FF", type:"solid", width:1.25 }},
    label: {{ show:false }}
  }};
  const vLineBottom = {{
    xAxis: dStr,
    lineStyle: {{ color:"#00E5FF", type:"solid", width:1.25 }},
    label: {{
      show: true, position: "start", distance: 4,
      formatter: () => dStr,
      backgroundColor: "#006978", color: "#FFFFFF",
      fontWeight: "bold", fontSize: 11.5, padding: [2, 6], borderRadius: 2
    }}
  }};
  const kData = [vLine];
  if (priceVal !== null && priceVal !== undefined && !Number.isNaN(priceVal)) {{
    kData.push({{
      yAxis: priceVal,
      lineStyle: {{ color:"#00E5FF", type:"solid", width:1, opacity:0.75 }},
      label: {{
        show: true, position: "end",
        formatter: () => Number(priceVal).toFixed(2),
        backgroundColor: "#006978", color: "#FFFFFF",
        fontWeight: "bold", fontSize: 11, padding: [2, 5], borderRadius: 2
      }}
    }});
  }}
  const mlBase = {{ silent:true, symbol:["none","none"], animation:false, z:12 }};
  chart.setOption({{
    series: [
      {{ id:"s-kline", markLine:{{ ...mlBase, data:kData }} }},
      {{ id:"s-vol", markLine:{{ ...mlBase, data:[vLine] }} }},
      {{ id:"s-big", markLine:{{ ...mlBase, data:[vLine] }} }},
      {{ id:"s-retail", markLine:{{ ...mlBase, data:[vLine] }} }},
      {{ id:"s-total", markLine:{{ ...mlBase, data:[vLineBottom] }} }}
    ]
  }});
}}

function clearLockLines() {{
  const empty = {{ silent:true, symbol:["none","none"], animation:false, data:[] }};
  chart.setOption({{
    series: [
      {{ id:"s-kline", markLine:empty }},
      {{ id:"s-vol", markLine:empty }},
      {{ id:"s-big", markLine:empty }},
      {{ id:"s-retail", markLine:empty }},
      {{ id:"s-total", markLine:empty }}
    ]
  }});
}}

const modeBtn = document.getElementById("toggle-lock-btn");
const wrapperEl = document.getElementById("chart-wrapper");

function setLockMode(isLock) {{
  lockMode = isLock;
  modeBtn.textContent = isLock ? "模式：XQ點擊鎖定" : "模式：滑鼠跟隨";
  modeBtn.classList.toggle("active-lock", isLock);
  chart.setOption({{
    tooltip: {{ show: !isLock }},
    axisPointer: {{ show: !isLock }}
  }});
  if (isLock) {{
    applyLockLines(lockedIdx, lockedPrice);
    updatePanels(lockedIdx, lockedPrice);
  }} else {{
    clearLockLines();
  }}
}}

modeBtn.addEventListener("click", () => setLockMode(!lockMode));

if (records.length > 0) {{
  applyLockLines(lockedIdx, lockedPrice);
  updatePanels(lockedIdx, lockedPrice);
}}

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
  const idx = Math.max(0, Math.min(records.length - 1, Math.round(coord[0])));
  lockedIdx = idx;
  lockedPrice = (hitGrid === 0 && !Number.isNaN(coord[1])) ? Number(coord[1]) : records[idx].close;

  if (!lockMode) {{
    setLockMode(true);
  }} else {{
    applyLockLines(lockedIdx, lockedPrice);
    updatePanels(lockedIdx, lockedPrice);
  }}
  wrapperEl.focus();
}});

wrapperEl.addEventListener("keydown", e => {{
  if (!records.length) return;
  if (e.key === "ArrowLeft" || e.key === "ArrowRight") {{
    e.preventDefault();
    const step = e.key === "ArrowLeft" ? -1 : 1;
    lockedIdx = Math.max(0, Math.min(records.length - 1, lockedIdx + step));
    lockedPrice = records[lockedIdx].close;
    if (!lockMode) {{
      setLockMode(true);
    }} else {{
      applyLockLines(lockedIdx, lockedPrice);
      updatePanels(lockedIdx, lockedPrice);
    }}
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


def _on_app6_freq_change() -> None:
    fl = st.session_state.get("app6_freq_mode", "還原日線")
    preset = "近 6 個月" if fl == "還原日線" else ("近 2 年" if fl == "還原週線" else "近 5 年")
    st.session_state["app6_range_preset"] = preset
    st.session_state["_persist_app6_range_preset"] = preset


def render_page(*args, **kwargs) -> None:
    directory = common.fetch_tw_stock_directory()
    default_token = ""
    try:
        default_token = str(st.secrets.get("FINMIND_TOKEN", "")).strip()
    except Exception:
        default_token = ""

    if "app6_stock_input" not in st.session_state or not str(st.session_state.get("app6_stock_input", "")).strip():
        st.session_state["app6_stock_input"] = (
            st.session_state.get("_persist_app6_stock_id")
            or st.session_state.get("_persist_chart_stock_id")
            or "3090"
        )
    if "app6_freq_mode" not in st.session_state or st.session_state["app6_freq_mode"] not in FREQ_OPTIONS:
        st.session_state["app6_freq_mode"] = st.session_state.get("_persist_app6_freq_mode", "還原日線")
    if "app6_range_preset" not in st.session_state or st.session_state["app6_range_preset"] not in RANGE_PRESETS:
        st.session_state["app6_range_preset"] = st.session_state.get("_persist_app6_range_preset", "近 6 個月")

    with st.sidebar:
        st.markdown("#### 週集保看盤設定")
        raw_q = st.text_input(
            "股票代號或股名",
            key="app6_stock_input",
            placeholder="輸入代號或股名（如 3035、智原）",
        ).strip()
        if raw_q:
            st.session_state["_persist_app6_stock_id"] = raw_q

        stock_id, resolved_name, market, cands = _resolve_stock_input(raw_q, directory)
        if len(cands) > 1:
            clabels = [f"{c} {n}" for c, n in cands]
            picked = st.selectbox("找到多筆股票，請選擇", clabels, index=0, key="app6_multi_pick")
            stock_id, resolved_name = cands[clabels.index(picked)]
            market = directory.get(stock_id, {}).get("market", "TW")

        if stock_id:
            st.markdown(
                f'<div class="resolved-chip">查詢標的：{html_lib.escape(f"{stock_id} {resolved_name}".strip())}</div>',
                unsafe_allow_html=True,
            )

        freq_choice = st.radio(
            "主圖週期",
            list(FREQ_OPTIONS.keys()),
            key="app6_freq_mode",
            horizontal=True,
            on_change=_on_app6_freq_change,
        )
        st.session_state["_persist_app6_freq_mode"] = freq_choice
        freq_code, freq_title = FREQ_OPTIONS[freq_choice]

        today = date.today()
        preset = st.selectbox("統計區間", RANGE_PRESETS, key="app6_range_preset")
        st.session_state["_persist_app6_range_preset"] = preset
        days_map = {
            "近 3 個月": 90,
            "近 6 個月": 180,
            "近 1 年": 365,
            "近 2 年": 730,
            "近 3 年": 1095,
            "近 5 年": 1825,
        }
        if preset in days_map:
            start_date, end_date = today - timedelta(days=days_map[preset]), today
        else:
            start_date = st.date_input("起始日期", value=today - timedelta(days=180), key="app6_start_d")
            end_date = st.date_input("結束日期", value=today, key="app6_end_d")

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
            index=3,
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
        st.markdown(
            '<div class="sum-hint">柱狀配色對齊 XQ：紅柱 = 較上期增加、綠柱 = 較上期減少（日／週線比上週、月線比上月）</div>',
            unsafe_allow_html=True,
        )

        if st.button("清除快取並重新抓取", width="stretch", key="app6_clear_cache"):
            st.cache_data.clear()
            st.rerun()

    if not stock_id:
        st.warning("找不到符合的股票，請輸入正確的台股代號或中文股名（例如 `3035`、`智原`、`3090`）。")
        st.stop()

    with st.spinner(f"正在抓取 {stock_id} {resolved_name}（{freq_title}）與每週集保股權分散資料..."):
        price_df = _fetch_price_history(stock_id, market, start_date, end_date, freq=freq_code)
        if price_df.empty:
            st.error(f"找不到股票 `{stock_id}` 在此區間的行情資料，請確認代號或調整統計區間。")
            st.stop()

        tdcc_df, tdcc_source = _fetch_tdcc_finmind(
            stock_id=stock_id,
            start_date=start_date,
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
                st.error(f"無法取得 `{stock_id}` 集保資料。\n- 主來源：{tdcc_source}\n- 備援來源：{fb_msg}")
                st.stop()

        tdcc_df = _add_tdcc_weekly_diffs(tdcc_df)
        merged = _align_price_and_tdcc(price_df, tdcc_df, freq_code, start_date, end_date)

    if merged.empty:
        st.warning("所選區間內無可繪製資料，請調大統計區間。")
        st.stop()

    big_label = "≥ 400 張" if used_fallback else f"≥ {big_min_lots} 張"
    retail_label = "< 400 張" if (used_fallback or retail_max_lots == 400) else f"≤ {retail_max_lots} 張"

    _render_xq_tdcc_chart(
        stock_id=stock_id,
        stock_name=resolved_name,
        freq_title=freq_title,
        merged=merged,
        big_label=big_label,
        retail_label=retail_label,
        chg_unit="月增減" if freq_code == "M" else "週增減",
    )

    if used_fallback:
        st.caption(
            f"資料來源：{tdcc_source} ｜ 版面：v2-水平對齊（若需自訂 ≤ 50 / ≤ 100 張散戶或 ≥ 1000 張大戶，可於左側欄填入免費 FinMind Token）。"
        )
    else:
        st.caption(f"資料來源：{tdcc_source} ｜ 版面：v2-水平對齊。")

    with st.expander(f"查看{freq_title}每週集保歷史明細表（共 {len(tdcc_df)} 週，由新到舊）"):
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
            file_name=f"{stock_id}_{resolved_name}_週集保明細.csv",
            mime="text/csv",
            key="app6_dl_csv",
        )
        st.dataframe(show_df, width="stretch", hide_index=True, height=380)
