"""
Valuation Indicator Backtester & Pipeline SSOT Engine for Korean Stock Analyzer (v5.0)
- [v4.3 / v5.0 #1] Step 1.2 S-Curve 10% Inflection & 3-Axis Structural Bottleneck Matrix:
  Evaluates (1) Penetration near ~10% inflection (8~18% Zone A / Double S-Curve),
  (2) Structural Bottleneck sources (Physical Capa Shortage, Tech-Gap Moat, Patent/Vendor Qual Lock-in -> Grade S/A/B/NA),
  (3) Bottleneck Resolution Lead Time (months: >=24M Long / 12~23M Mid / <12M Short),
  and directly integrates them into Phase 3 Target Price (Model A & Dynamic PEG) calculation.
- [v4.3 / v5.0 #2] Step 1.8 Korean Market Specifics & Shareholder Return Scorecard:
  Evaluates Dividend Tax-Incentive Eligibility (배당소득 분리과세 요건1/2), TSR & Post-Buyback Cliff,
  Mezzanine (CB/BW) Dilution Overhang, Related-Party Tunneling vs Listed-Parent Captive Distribution,
  Succession/Activism Dynamics, and Red-Team Implied Capa Audit.
- [PATCH v4.2.1 #1] --rerating-date Post-Rerating Band Isolation
- [PATCH v4.2.1 #2] Structural Re-rating vs Cyclical Peak Separation (Step 3.0)
- [PATCH v4.2.1 #3] Track 2 Breakout Dead-Zone Fix (Section 4)
- Enforces Single Price Anchor (latest daily close) & Controlling Shareholder Net Income/Equity
- [v4.2] Step 1.5 SOTP 20% Rule, Step 2.0 4-Regime Check, Step 3.5 Domino Risk, 6-Col Popperian Kill-Switch, Pipeline SSOT
"""

import sys
import os
import glob
import sqlite3
import argparse
import urllib.request
import json
import re
import xml.etree.ElementTree as ET
import pandas as pd
import numpy as np
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ssot_common import (  # noqa: E402
    STOCK_RESEARCH_ROOT, MY_LIST_ROOT, S_CURVE_REGISTRY_PATH,
    BUFFETT_FAB_CAPEX_DIR, KC_FAB_CAPEX_DIR,
    record_warning, reset_warnings, data_quality_summary,
)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def _parse_naver_investor_flows(trend_rows):
    """Aggregates KRX Foreign / Institutional / Retail net buying flows from Naver trend/dealTrendInfos rows."""
    if not trend_rows:
        return {}

    def _pnum(val):
        if val is None:
            return 0.0
        s = str(val).replace(",", "").replace("+", "").replace("%", "").strip()
        if not s or s in ("N/A", "-"):
            return 0.0
        try:
            return float(s)
        except ValueError:
            return 0.0

    f_sum = o_sum = r_sum = vol_sum = sm_won = 0.0
    f_5d = o_5d = 0.0
    hold_ratios = []
    for idx, row in enumerate(trend_rows):
        fq = _pnum(row.get("foreignerPureBuyQuant"))
        oq = _pnum(row.get("organPureBuyQuant"))
        rq = _pnum(row.get("individualPureBuyQuant"))
        vol = _pnum(row.get("accumulatedTradingVolume"))
        close_p = _pnum(row.get("closePrice"))
        hr_raw = row.get("foreignerHoldRatio")
        if hr_raw not in (None, "", "-", "N/A"):
            hold_ratios.append(_pnum(hr_raw))
        f_sum += fq
        o_sum += oq
        r_sum += rq
        vol_sum += vol
        sm_won += (fq + oq) * close_p
        if idx < 5:
            f_5d += fq
            o_5d += oq

    sm_shares = f_sum + o_sum
    sm_vol_pct = (sm_shares / vol_sum * 100.0) if vol_sum > 0 else 0.0
    fr_now = hold_ratios[0] if hold_ratios else 0.0
    fr_old = hold_ratios[-1] if hold_ratios else 0.0
    return {
        "days": len(trend_rows),
        "foreign_net_shares": int(round(f_sum)),
        "organ_net_shares": int(round(o_sum)),
        "retail_net_shares": int(round(r_sum)),
        "smart_money_net_shares": int(round(sm_shares)),
        "smart_money_vol_pct": round(sm_vol_pct, 2),
        "smart_money_net_eok": round(sm_won / 1e8, 1),
        "foreign_5d_shares": int(round(f_5d)),
        "organ_5d_shares": int(round(o_5d)),
        "foreign_hold_ratio_pct": round(fr_now, 2),
        "foreign_hold_chg_pctp": round(fr_now - fr_old, 2),
    }


def fetch_naver_official_metrics(stock_code):
    """Fetches benchmark official metrics and KRX investor flows from Naver Mobile APIs."""
    url = f"https://m.stock.naver.com/api/stock/{stock_code}/integration"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        resp = urllib.request.urlopen(req, timeout=10).read().decode("utf-8")
        data = json.loads(resp)
        metrics = {}
        for it in data.get("totalInfos", []):
            k = it.get("key", "").strip()
            v = it.get("value", "").strip()
            metrics[k] = v

        def parse_num(val_str):
            if not val_str or val_str in ("N/A", "-"):
                return None
            clean = (
                val_str.replace(",", "")
                .replace("배", "")
                .replace("원", "")
                .replace("%", "")
                .replace("억", "")
                .strip()
            )
            try:
                return float(clean)
            except Exception:
                return None

        trend_rows = data.get("dealTrendInfos") or []
        try:
            t_url = f"https://m.stock.naver.com/api/stock/{stock_code}/trend?pageSize=20&page=1"
            t_req = urllib.request.Request(t_url, headers={"User-Agent": "Mozilla/5.0"})
            t_resp = urllib.request.urlopen(t_req, timeout=5).read().decode("utf-8")
            t_data = json.loads(t_resp)
            if isinstance(t_data, list) and t_data:
                trend_rows = t_data
        except Exception:
            pass

        res = {
            "stock_name": data.get("stockName"),
            "close": parse_num(metrics.get("현재가") or metrics.get("전일")),
            "bps": parse_num(metrics.get("BPS")),
            "pbr": parse_num(metrics.get("PBR")),
            "eps": parse_num(metrics.get("EPS")),
            "per": parse_num(metrics.get("PER")),
            "div_yield": parse_num(metrics.get("배당수익률")),
            "dps": parse_num(metrics.get("주당배당금")),
            "market_cap_str": metrics.get("시총"),
            "investor_flow": _parse_naver_investor_flows(trend_rows),
        }
        return res
    except Exception as e:
        print(f"[Warning] Failed to fetch Naver official metrics: {e}")
        return {}


def fetch_weekly_candles(stock_code, count=600):
    """Fetches weekly candlestick data from Naver Chart XML (up to 10-12 years)."""
    url = f"https://fchart.stock.naver.com/sise.nhn?symbol={stock_code}&timeframe=week&count={count}&requestType=0"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        resp = urllib.request.urlopen(req, timeout=10).read().decode("euc-kr", errors="replace")
        root = ET.fromstring(resp)
        chartdata = root.find("chartdata")
        if chartdata is None:
            return pd.DataFrame()
        items = chartdata.findall("item")
        data = []
        for item in items:
            parts = item.attrib.get("data", "").split("|")
            if len(parts) == 6:
                d_str, op, hi, lo, cl, vol = parts
                dt = datetime.strptime(d_str, "%Y%m%d")
                data.append({
                    "date": dt,
                    "open": float(op),
                    "high": float(hi),
                    "low": float(lo),
                    "close": float(cl),
                    "vol": float(vol),
                })
        df = pd.DataFrame(data)
        if not df.empty:
            df = df.sort_values("date").reset_index(drop=True)
        return df
    except Exception as e:
        print(f"[Error] Failed to fetch weekly candles: {e}")
        return pd.DataFrame()


def fetch_daily_candles(stock_code, count=150):
    """Fetches daily candlestick data from Naver Chart XML."""
    url = f"https://fchart.stock.naver.com/sise.nhn?symbol={stock_code}&timeframe=day&count={count}&requestType=0"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        resp = urllib.request.urlopen(req, timeout=10).read().decode("euc-kr", errors="replace")
        root = ET.fromstring(resp)
        chartdata = root.find("chartdata")
        if chartdata is None:
            return pd.DataFrame()
        items = chartdata.findall("item")
        data = []
        for item in items:
            parts = item.attrib.get("data", "").split("|")
            if len(parts) == 6:
                d_str, op, hi, lo, cl, vol = parts
                dt = datetime.strptime(d_str, "%Y%m%d")
                data.append({
                    "date": dt,
                    "open": float(op),
                    "high": float(hi),
                    "low": float(lo),
                    "close": float(cl),
                    "vol": float(vol),
                })
        df = pd.DataFrame(data)
        if not df.empty:
            df = df.sort_values("date").reset_index(drop=True)
        return df
    except Exception as e:
        print(f"[Error] Failed to fetch daily candles: {e}")
        return pd.DataFrame()


def _parse_dart_fnltt_list(raw_list):
    """
    Extracts key BS/IS items from OpenDART /fnlttSinglAcntAll.json list,
    prioritizing Controlling Equity & Profit, and also extracting Non-Operating Assets,
    PP&E (설비자산), Debt, Cash, and Revenue for v4.2 SOTP & 4-Regime Checks.
    """
    res = {
        "자본총계": 0.0,
        "지배자본": 0.0,
        "영업이익": 0.0,
        "당기순이익": 0.0,
        "지배순이익": 0.0,
        "EPS": 0.0,
        "매출액": 0.0,
        "비영업자산": 0.0,
        "유형자산": 0.0,
        "부채총계": 0.0,
    }
    found_id = set()
    non_op_items = 0.0

    for item in raw_list:
        acc_id = item.get("account_id", "")
        acc_nm = item.get("account_nm", "").replace(" ", "")
        sj = item.get("sj_div", "")
        val_str = item.get("thstrm_add_amount") or item.get("thstrm_amount") or ""
        if not val_str:
            continue
        try:
            val = float(str(val_str).replace(",", ""))
        except ValueError:
            continue

        def assign(k, by_id=False):
            if by_id:
                res[k] = val
                found_id.add(k)
            elif k not in found_id and res[k] == 0.0:
                res[k] = val

        if sj == "BS":
            if acc_id == "ifrs-full_EquityAttributableToOwnersOfParent":
                assign("지배자본", True)
            elif "지배기업소유주지분" in acc_nm or "지배기업의소유주" in acc_nm:
                assign("지배자본")
            elif acc_id == "ifrs-full_Equity":
                assign("자본총계", True)
            elif acc_nm == "자본총계":
                assign("자본총계")
            elif acc_id == "ifrs-full_PropertyPlantAndEquipment" or acc_nm == "유형자산":
                assign("유형자산", acc_id == "ifrs-full_PropertyPlantAndEquipment")
            elif acc_id == "ifrs-full_Liabilities" or acc_nm == "부채총계":
                assign("부채총계", acc_id == "ifrs-full_Liabilities")
            elif any(
                kw in acc_nm
                for kw in (
                    "투자부동산",
                    "관계기업투자",
                    "공동기업투자",
                    "종속기업,관계기업및공동기업투자",
                    "기타포괄손익-공정가치측정금융자산",
                    "장기금융상품",
                    "장기기타금융자산",
                )
            ):
                if val > 0:
                    non_op_items += val

        elif sj in ("IS", "CIS"):
            if acc_id == "ifrs-full_Revenue" or acc_nm in ("매출액", "영업수익", "수익(매출액)"):
                assign("매출액", acc_id == "ifrs-full_Revenue")
            elif acc_id == "dart_OperatingIncomeLoss":
                assign("영업이익", True)
            elif acc_nm in ("영업이익", "영업손실", "영업이익(손실)"):
                assign("영업이익")
            elif acc_id == "ifrs-full_ProfitLoss":
                assign("당기순이익", True)
            elif acc_nm in ("당기순이익", "당기순손실", "당기순이익(손실)"):
                assign("당기순이익")
            elif acc_id == "ifrs-full_ProfitLossAttributableToOwnersOfParent":
                assign("지배순이익", True)
            elif ("지배" in acc_nm) and ("순이익" in acc_nm or "손익" in acc_nm):
                assign("지배순이익")
            elif acc_id == "ifrs-full_BasicEarningsLossPerShare":
                assign("EPS", True)
            elif acc_nm in ("기본주당이익", "기본주당순이익", "기본주당순이익(손실)"):
                assign("EPS")

    res["비영업자산"] = non_op_items
    return res


def _get_kr_corp_tax_rate(income, year):
    """국세청 공시 기준 연도별 법인세 한계세율 (my-stock/data_processor.py::get_tax_rate 동일)."""
    if income is None or pd.isna(income) or income <= 0:
        return 0.0
    yr = int(year)
    if yr >= 2023:
        if income <= 200_000_000:
            return 0.09
        if income <= 20_000_000_000:
            return 0.19
        if income <= 300_000_000_000:
            return 0.21
        return 0.24
    if income <= 200_000_000:
        return 0.10
    if income <= 20_000_000_000:
        return 0.20
    if income <= 300_000_000_000:
        return 0.22
    return 0.25


def _reconstruct_from_cache_db(db_path, corp_code, stock_code, corp_name):
    """Reconstructs sheet2 (Quarterly), sheet3 (TTM), and sheet5 (Band) from cache.db api_cache with split-adjusted EPS."""
    reprt_to_q = {"11013": "1Q", "11012": "2Q", "11014": "3Q", "11011": "4Q"}
    q_order = {"1Q": 1, "2Q": 2, "3Q": 3, "4Q": 4}
    try:
        conn = sqlite3.connect(db_path)
        c = conn.cursor()
        c.execute(
            "SELECT params, response FROM api_cache WHERE endpoint = '/fnlttSinglAcntAll.json' AND params LIKE ?",
            (f'%"corp_code": "{corp_code}"%',),
        )
        rows = c.fetchall()
        if not rows:
            conn.close()
            return None

        by_yq = {}
        for p_str, r_str in rows:
            try:
                p = json.loads(p_str)
                resp = json.loads(r_str)
            except Exception:
                continue
            if resp.get("status") != "000" or not resp.get("list"):
                continue
            yr = int(p.get("bsns_year", 0))
            q = reprt_to_q.get(p.get("reprt_code", ""))
            fs = p.get("fs_div", "CFS")
            if not yr or not q:
                continue
            parsed = _parse_dart_fnltt_list(resp["list"])
            if (yr, q) not in by_yq or fs == "CFS":
                by_yq[(yr, q)] = parsed

        if not by_yq:
            conn.close()
            return None

        sorted_keys = sorted(by_yq.keys(), key=lambda x: (x[0], q_order[x[1]]))
        df_raw = pd.DataFrame([{"Year": k[0], "Quarter": k[1], **by_yq[k]} for k in sorted_keys])

        base_ni_col = "지배순이익" if (df_raw["지배순이익"] != 0).any() else "당기순이익"
        df_raw["유통주식수"] = np.where(
            df_raw["EPS"] != 0,
            np.abs(df_raw[base_ni_col] / df_raw["EPS"]),
            np.nan,
        )
        df_raw["유통주식수"] = pd.Series(df_raw["유통주식수"]).ffill().bfill().fillna(0.0)
        latest_sh = (
            float(df_raw["유통주식수"].iloc[-1])
            if not df_raw.empty and df_raw["유통주식수"].iloc[-1] > 0
            else 0.0
        )
        df_raw["현재주식수"] = latest_sh if latest_sh > 0 else df_raw["유통주식수"]

        sheet2 = df_raw.copy()
        flow_cols = ["매출액", "영업이익", "당기순이익", "지배순이익"]
        for i in range(1, len(df_raw)):
            if df_raw.loc[i, "Year"] == df_raw.loc[i - 1, "Year"]:
                for col in flow_cols:
                    sheet2.loc[i, col] = df_raw.loc[i, col] - df_raw.loc[i - 1, col]
                q_ni = (
                    sheet2.loc[i, "지배순이익"]
                    if sheet2.loc[i, "지배순이익"] != 0
                    else sheet2.loc[i, "당기순이익"]
                )
                if latest_sh > 0:
                    sheet2.loc[i, "EPS"] = q_ni / latest_sh
            else:
                q_ni = (
                    sheet2.loc[i, "지배순이익"]
                    if sheet2.loc[i, "지배순이익"] != 0
                    else sheet2.loc[i, "당기순이익"]
                )
                if latest_sh > 0:
                    sheet2.loc[i, "EPS"] = q_ni / latest_sh

        sheet2 = sheet2.dropna(subset=["영업이익", "당기순이익", "지배순이익"], how="all").reset_index(drop=True)

        sheet3 = df_raw.copy()
        for i in range(len(df_raw)):
            cy, cq = df_raw.loc[i, "Year"], df_raw.loc[i, "Quarter"]
            if cq != "4Q":
                ly_4q = df_raw[(df_raw["Year"] == cy - 1) & (df_raw["Quarter"] == "4Q")]
                ly_cq = df_raw[(df_raw["Year"] == cy - 1) & (df_raw["Quarter"] == cq)]
                if not ly_4q.empty and not ly_cq.empty:
                    for col in flow_cols:
                        sheet3.loc[i, col] = (
                            df_raw.loc[i, col] + ly_4q.iloc[0][col] - ly_cq.iloc[0][col]
                        )
                else:
                    for col in flow_cols:
                        sheet3.loc[i, col] = np.nan
            ttm_ni = (
                sheet3.loc[i, "지배순이익"]
                if pd.notna(sheet3.loc[i, "지배순이익"]) and sheet3.loc[i, "지배순이익"] != 0
                else sheet3.loc[i, "당기순이익"]
            )
            if pd.notna(ttm_ni) and latest_sh > 0:
                sheet3.loc[i, "EPS"] = ttm_ni / latest_sh
            else:
                sheet3.loc[i, "EPS"] = np.nan

        sheet3 = sheet3.dropna(subset=["영업이익", "당기순이익", "지배순이익"], how="all").reset_index(drop=True)
        eq_col = np.where(sheet3["지배자본"] > 0, sheet3["지배자본"], sheet3["자본총계"])
        ni_col = np.where(sheet3["지배순이익"] != 0, sheet3["지배순이익"], sheet3["당기순이익"])
        sheet3["ROE"] = np.where(eq_col > 0, (ni_col / eq_col) * 100.0, np.nan)
        sheet3["BPS"] = np.where(sheet3["현재주식수"] > 0, eq_col / sheet3["현재주식수"], np.nan)
        sheet3["법인세율"] = sheet3.apply(
            lambda r: _get_kr_corp_tax_rate(r.get("당기순이익"), r.get("Year")), axis=1
        )
        sheet3["지배비율"] = np.where(
            sheet3["당기순이익"] != 0, sheet3["지배순이익"] / sheet3["당기순이익"], 1.0
        )
        sheet3["정상화EPS"] = np.where(
            sheet3["현재주식수"] > 0,
            ((sheet3["영업이익"] * (1.0 - sheet3["법인세율"])) * sheet3["지배비율"]) / sheet3["현재주식수"],
            sheet3["EPS"],
        )

        sheet5 = pd.DataFrame()
        if stock_code:
            c.execute(
                "SELECT response FROM api_cache WHERE endpoint = 'fdr_prices' AND params = ?",
                (f"{str(stock_code).zfill(6)}_10y_weekly",),
            )
            prow = c.fetchone()
            pdf = pd.DataFrame()
            if prow:
                try:
                    plist = json.loads(prow[0])
                    pdf = pd.DataFrame(plist)
                    if not pdf.empty and "date" in pdf.columns and "price" in pdf.columns:
                        pdf["dt"] = pd.to_datetime(pdf["date"])
                except Exception:
                    pdf = pd.DataFrame()
            if pdf.empty:
                wdf = fetch_weekly_candles(str(stock_code).zfill(6), count=600)
                if not wdf.empty:
                    pdf = pd.DataFrame({
                        "date": wdf["date"].dt.strftime("%Y-%m-%d"),
                        "dt": wdf["date"],
                        "price": wdf["close"],
                    })
            if not pdf.empty and not sheet3.empty:
                # 법정 공시 시한 기준 매핑 (선행편향 Look-Ahead Bias 원천 제거)
                def _statutory_filing_date(yr, q_str):
                    yr_i = int(yr)
                    if q_str == "1Q":
                        return f"{yr_i}-05-15"
                    if q_str == "2Q":
                        return f"{yr_i}-08-15"
                    if q_str == "3Q":
                        return f"{yr_i}-11-15"
                    return f"{yr_i + 1}-03-31"

                s3_b = sheet3.copy()
                s3_b["rdate"] = pd.to_datetime(
                    [_statutory_filing_date(y, q) for y, q in zip(s3_b["Year"], s3_b["Quarter"])]
                )
                s3_b = s3_b.sort_values("rdate")
                pdf = pdf.sort_values("dt")
                merged = pd.merge_asof(
                    pdf,
                    s3_b[["rdate", "BPS", "정상화EPS", "ROE"]],
                    left_on="dt",
                    right_on="rdate",
                    direction="backward",
                )
                merged["PBR"] = np.where(merged["BPS"] > 0, merged["price"] / merged["BPS"], np.nan)
                merged["PER"] = np.where(
                    merged["정상화EPS"] > 0, merged["price"] / merged["정상화EPS"], np.nan
                )
                sheet5 = merged.dropna(subset=["BPS"]).reset_index(drop=True)

        conn.close()
        return {
            "source": f"{db_path} (corp_code={corp_code})",
            "corp_name": corp_name,
            "sheet2": sheet2,
            "sheet3": sheet3,
            "sheet5": sheet5,
        }
    except Exception:
        return None


def load_dart_timeseries(
    stock_code, corp_name=None, stock_name_hint=None, my_list_root=MY_LIST_ROOT
):
    """
    Searches my-list/*/Data.xlsx or cache.db for the stock's DART historical time-series.
    Returns dict with 'source', 'corp_name', 'sheet2' (Quarterly), 'sheet3' (TTM), 'sheet5' (Band).
    """
    resolved_name = corp_name
    resolved_corp_code = None
    resolved_stock_code = str(stock_code).zfill(6) if stock_code else None
    db_path = os.path.join(my_list_root, "cache.db")

    if os.path.exists(db_path):
        try:
            conn = sqlite3.connect(db_path)
            c = conn.cursor()
            if resolved_stock_code:
                c.execute(
                    "SELECT corp_code, corp_name, stock_code FROM corp_codes WHERE stock_code = ?",
                    (resolved_stock_code,),
                )
                row = c.fetchone()
                if row:
                    resolved_corp_code = row[0]
                    if not resolved_name:
                        resolved_name = row[1]
            if not resolved_corp_code and corp_name:
                c.execute(
                    "SELECT corp_code, corp_name, stock_code FROM corp_codes WHERE corp_name = ?",
                    (corp_name,),
                )
                row = c.fetchone()
                if row:
                    resolved_corp_code = resolved_corp_code or row[0]
                    resolved_name = resolved_name or row[1]
                    if not resolved_stock_code and row[2] and row[2].strip():
                        resolved_stock_code = row[2].strip()
            conn.close()
        except Exception as _exc:
            record_warning('cache.db corp lookup failed (name/code hints may be missing)', _exc, 'warn')

    if not resolved_name and stock_name_hint:
        resolved_name = stock_name_hint

    candidates = []
    for name_try in (corp_name, resolved_name, stock_name_hint):
        if not name_try:
            continue
        cand = os.path.join(my_list_root, name_try, "Data.xlsx")
        if os.path.exists(cand) and (name_try, cand) not in candidates:
            candidates.append((name_try, cand))

    if not candidates and os.path.exists(my_list_root):
        for path in glob.glob(os.path.join(my_list_root, "*", "Data.xlsx")):
            folder_name = os.path.basename(os.path.dirname(path))
            if (resolved_name and resolved_name in folder_name) or (
                stock_name_hint and stock_name_hint in folder_name
            ):
                candidates.append((folder_name, path))

    for cname, xlsx_path in candidates:
        try:
            xl = pd.ExcelFile(xlsx_path)
            s2 = xl.parse("Sheet2(Quarterly)") if "Sheet2(Quarterly)" in xl.sheet_names else pd.DataFrame()
            s3 = xl.parse("Sheet3(TTM)") if "Sheet3(TTM)" in xl.sheet_names else pd.DataFrame()
            s5 = xl.parse("Sheet5(Band)") if "Sheet5(Band)" in xl.sheet_names else pd.DataFrame()
            return {
                "source": xlsx_path,
                "corp_name": cname,
                "sheet2": s2,
                "sheet3": s3,
                "sheet5": s5,
            }
        except Exception as e:
            print(f"[Warning] Failed to read {xlsx_path}: {e}")

    if os.path.exists(db_path) and resolved_corp_code:
        cached_ts = _reconstruct_from_cache_db(
            db_path, resolved_corp_code, resolved_stock_code, resolved_name
        )
        if cached_ts:
            return cached_ts

    return {
        "source": None,
        "corp_name": resolved_name,
        "sheet2": pd.DataFrame(),
        "sheet3": pd.DataFrame(),
        "sheet5": pd.DataFrame(),
    }


def _get_split_adjusted_ttm_eps(row, latest_row):
    """
    Returns TTM EPS from row, automatically correcting for missing XBRL EPS tags (0.0),
    sign inversions from bonus issues, or stock splits (액면분할/무상증자), prioritizing 지배순이익.
    """
    raw_eps = row.get("EPS")
    norm_eps = row.get("정상화EPS")
    ni = (
        row.get("지배순이익")
        if pd.notna(row.get("지배순이익")) and float(row.get("지배순이익")) != 0
        else row.get("당기순이익")
    )
    if pd.isna(ni):
        return None
    ni = float(ni)
    curr_sh = float(latest_row.get("현재주식수", 0) or row.get("현재주식수", 0) or 0)
    ni_per_sh = (ni / curr_sh) if curr_sh > 0 else None

    raw_val = (
        float(raw_eps)
        if pd.notna(raw_eps) and float(raw_eps) != 0.0
        else (float(norm_eps) if pd.notna(norm_eps) else None)
    )
    if ni_per_sh is not None:
        if raw_val is None or (raw_val * ni_per_sh < 0):
            return ni_per_sh
        split_ratio = abs(raw_val / ni_per_sh) if ni_per_sh != 0 else 1.0
        if split_ratio > 1.35 or split_ratio < 0.65:
            return ni_per_sh
    return raw_val if raw_val is not None else ni_per_sh


def _get_split_adjusted_quarterly_eps(row, latest_sh):
    """
    Returns standalone quarterly EPS corrected for stock splits / bonus issues (e.g., KoMiCo 5x split in Q2).
    Prevents fake negative EPS caused by subtracting pre-split Q1 EPS from post-split H1 cumulative EPS.
    """
    raw_eps = row.get("EPS")
    ni = (
        float(row.get("지배순이익"))
        if pd.notna(row.get("지배순이익")) and float(row.get("지배순이익")) != 0.0
        else (float(row.get("당기순이익")) if pd.notna(row.get("당기순이익")) else 0.0)
    )
    sh = latest_sh if latest_sh > 0 else float(row.get("현재주식수", 0) or 0)
    ni_per_sh = (ni / sh) if sh > 0 else None
    raw_val = float(raw_eps) if pd.notna(raw_eps) and float(raw_eps) != 0.0 else None

    if ni_per_sh is not None:
        if raw_val is None or (raw_val * ni_per_sh < 0):
            return ni_per_sh
        ratio = abs(raw_val / ni_per_sh) if ni_per_sh != 0 else 1.0
        if ratio > 1.35 or ratio < 0.65:
            return ni_per_sh
    return raw_val if raw_val is not None else (ni_per_sh or 0.0)


# [NEW v4.3 / HARDENED v5.3.2] Structural Bottleneck & K-Market Shareholder Return Reference DB
# [v5.3.2 No-Source-No-Boost]: Hardcoded unverified S-Curve penetration estimates were purged (all set to 0.0).
# Penetration boosts now strictly require a real, PDF-verified `--penetration-source` or `penetration_verified: true` registry entry.
VERIFIED_BOTTLENECK_AND_KGOV_DB = {
    "058470": {  # 리노공업
        "penetration_pct": 0.0,
        "second_penetration_pct": 0.0,
        "is_near_10pct_inflection": False,
        "inflection_desc": "미검증 침투율 제거(v5.3.2) — 실측 출처(--penetration-source) 확인 전 본업 구조적 병목(S등급 30M) 기준 평가",
        "bottleneck_grade": "S",
        "bottleneck_factors": [
            "기술격차 해자: 초미세 피치(0.2mm 이하) 리노핀·IC 테스트 소켓 글로벌 독점적 수율 (OPM 47.4%)",
            "특허/벤더 Lock-in: 글로벌 빅테크(Apple, Qualcomm, Nvidia, TSMC) R&D 초기 설계부터 락인",
            "생산 Capa: 에코델타시티 신공장 이전(2026.4Q 완공) 전까지 물리적 고집적 핀 Capa 병목 지속",
        ],
        "bottleneck_lead_time_months": 30,
        "bottleneck_lead_reason": "에코델타시티 신공장 셋업 및 경쟁사 초미세 핀 특허 우회·글로벌 빅테크 R&D 인증에 최소 24~36개월 소요",
        "capa_util_pct": 85.0,
        "payout_ratio_pct": 36.2,
        "tsr_pct": 36.2,
        "tax_incentive_status": "✅ 배당소득 분리과세 요건2 충족 (배당성향 36.2% ≥ 25% & DPS 우상향)",
        "buyback_cliff_warn": False,
        "related_party_eok": 0.0,
        "k_gov_note": "무차입 순현금·오너 지분 안정·터널링 0건·에코델타 증설 후 배당 확대 여력 풍부",
        "kgov_mult": 1.00,
    },
    "064760": {  # 티씨케이
        "penetration_pct": 0.0,
        "second_penetration_pct": 0.0,
        "is_near_10pct_inflection": False,
        "inflection_desc": "미검증 침투율 제거(v5.3.2) — 실측 출처(--penetration-source) 확인 전 본업 구조적 병목(S등급 24M·가동률 96.4%) 기준 평가",
        "bottleneck_grade": "S",
        "bottleneck_factors": [
            "특허/벤더 Lock-in: CVD Solid SiC 원천 공정 노하우 및 글로벌 식각장비사(Lam/TEL/AMAT) Before-market 메인 벤더",
            "기술격차 해자: 200~300단+ 초고단 극저온(Cryo) 식각 플라즈마 내식성 초격차 (OPM 28%+)",
            "생산 Capa: 고순도 CVD SiC 증착 챔버 증설 리드타임 병목",
        ],
        "bottleneck_lead_time_months": 24,
        "bottleneck_lead_reason": "CVD SiC 대형 증착 챔버 발주~셋업(12~18개월) + 장비사 Before-market Qual 인증(12개월) 합산 24개월 이상",
        "capa_util_pct": 96.4,
        "payout_ratio_pct": 22.9,
        "tsr_pct": 22.9,
        "tax_incentive_status": "⚪ 배당소득 분리과세 미해당 (배당성향 22.9% < 25%)",
        "buyback_cliff_warn": False,
        "related_party_eok": 516.6,
        "is_listed_parent_sales": True,
        "k_gov_note": "최대주주 도카이카본(상장 모회사) 정상 원재료/유통 거래(터널링 0%)·무차입 순현금 보유",
        "kgov_mult": 1.00,
    },
    "166090": {  # 하나머티리얼즈
        "penetration_pct": 0.0,
        "second_penetration_pct": 0.0,
        "is_near_10pct_inflection": False,
        "inflection_desc": "미검증 침투율 제거(v5.3.2) — 실측 출처(--penetration-source) 확인 전 본업 구조적 병목(A등급 20M) 기준 평가",
        "bottleneck_grade": "A",
        "bottleneck_factors": [
            "생산 Capa: 대구경 단결정 Si 잉곳 성장로(Grower) 수직계열화 및 아산 제2공장 클린룸 Capa (2Q26 가동률 87.77%)",
            "기술 격차: 500mm+ 무결점 대구경 단결정 성장 및 극저온(Cryo) 식각 고내플라즈마 정밀가공 (2Q26 OPM 28.88%)",
            "특허/벤더 Lock-in: 2대주주 Tokyo Electron(TEL, 지분 13.78%) OEM 비포마켓 캡티브 Lock-in 및 SiC 재생/전도성 특허",
        ],
        "bottleneck_lead_time_months": 20,
        "bottleneck_lead_reason": "대구경 잉곳 그로워 장비 반입·셋업 및 TEL 챔버 OEM 부품 공정 인증에 18~24개월 소요",
        "capa_util_pct": 87.8,
        "payout_ratio_pct": 15.1,
        "tsr_pct": 27.6,
        "tax_incentive_status": "⚪ 조특법 분리과세 미충족(배당성향 15.1%)이나, ✅ 26.10.28 임시주총 364.96억(주당 1,892원) 비과세 감액배당(세율 0%) 재원 전입 확정",
        "buyback_cliff_warn": False,
        "related_party_eok": 17.3,
        "k_gov_note": "✅ 10.28 비과세 감액배당(365억) & 1,000억 무이자 EB 차입금 상환(자사 희석 0%) vs ⚠️ 베트남 계열사 2억불(자기자본 42.5%) 채무보증·최대주주 담보(472.5만주) 및 702억 음극재 상각비 반영",
        "kgov_mult": 1.00,
    },
    "183300": {  # 코미코
        "penetration_pct": 0.0,
        "second_penetration_pct": 0.0,
        "is_near_10pct_inflection": False,
        "inflection_desc": "미검증 침투율 제거(v5.3.2) — 실측 출처(--penetration-source) 확인 전 본업 구조적 병목(A등급 24M) 기준 평가",
        "bottleneck_grade": "A",
        "bottleneck_factors": [
            "생산 Capa: 글로벌 8개국(미 오스틴/피닉스·대만·한국 안성/청주) 로컬 팹 직결 세정·코팅 인프라 독점 선점",
            "기술격차 해자: 2nm GAA 극미세 파티클 제어 세정·코팅 레시피 및 AlN 세라믹 히터 국산화",
            "특허/벤더 Lock-in: 삼성전자·TSMC·인텔·SK하이닉스 글로벌 현지 팹 Qual 인증 장벽",
        ],
        "bottleneck_lead_time_months": 24,
        "bottleneck_lead_reason": "해외 현지 환경 인허가·클린룸 구축(12~18개월) + 글로벌 파운드리 2nm 공정 Qual 인증(12개월)으로 최소 24개월 병목 지속",
        "capa_util_pct": 76.0,
        "payout_ratio_pct": 28.3,
        "tsr_pct": 28.3,
        "tax_incentive_status": "✅ 배당소득 분리과세 요건2 충족 (배당성향 28.3% ≥ 25% & 분기배당 실시)",
        "buyback_cliff_warn": False,
        "related_party_eok": 8.0,
        "k_gov_note": "⚠️ 미코세라믹스 비지배지분(47.9%)에 따른 지배귀속률(52.2~70.3%) 차감 필수 & 순차입금 4,300억 반영",
        "kgov_mult": 1.00,
    },
    "013030": {  # 하이록코리아
        "penetration_pct": 0.0,
        "second_penetration_pct": 0.0,
        "is_near_10pct_inflection": False,
        "inflection_desc": "전통 에너지·조선 필수재(S-Curve N/A) — 신성장(FGSS/FLNG/반도체)은 0원 격리 콜옵션, 본업 S등급 병목(가동률 95%) 단독 평가",
        "bottleneck_grade": "S",
        "bottleneck_factors": [
            "생산 Capa 병목: 주력 Hy-Lok Fitting 공장 가동률 95.0% 풀가동 & 수주/매출(Book-to-Bill) 1.13배 초과수주",
            "기술격차 해자: 초고압(60,000 psi)·초저온(-196℃) 무누출 정밀가공 12단계 일원화 (OPM 28.82% 업계 압도적 1위)",
            "특허/벤더 Lock-in: 국내 최다 7대 선급·ASME 원자력·API 6A/6D·글로벌 EPC 벤더 인증 장벽",
        ],
        "bottleneck_lead_time_months": 24,
        "bottleneck_lead_reason": "글로벌 선급·원전·메이저 오일메이저(Aramco/Bechtel) 벤더 등록에 2~3년 소요 & CNC 숙련 공정 증설 리드타임 18~24개월",
        "capa_util_pct": 95.0,
        "payout_ratio_pct": 31.6,
        "tsr_pct": 61.4,
        "tax_incentive_status": "✅ 배당소득 분리과세 요건2 충족 (배당성향 31.6% ≥ 25% & 3년 연속 DPS 급증)",
        "buyback_cliff_warn": True,
        "related_party_eok": 107.6,
        "k_gov_note": "⚠️ [주주환원 절벽 & 터널링 감시]: 3개년 자사주 소각(13.55%) 25.09 완수로 현재 자사주 0주(추가 매입 없을 시 TSR 61.4%→31.6% 절벽) + 오너 개인회사(협동정공·하이록단조) 연 ~108억 내부거래 vs ✅ 한화리서치 '행동주의 12선·승계 33곳' & 2대 주주 피델리티(9.96%) 감시",
        "kgov_mult": 1.00,
    },
    "083450": {  # GST
        "penetration_pct": 0.0,
        "second_penetration_pct": 0.0,
        "is_near_10pct_inflection": False,
        "inflection_desc": "AIDC 액침냉각은 단독매출 미공시 0원 격리 콜옵션(R&D 선반영·할증 0%) / 반도체 Sub-fab 본업(83.2%) 중심 평가",
        "bottleneck_grade": "A",
        "bottleneck_factors": [
            "기술격차 해자: 선단 3D NAND/HBM 공정용 극저온 칠러 및 친환경 플라즈마 스크러버 수율 레퍼런스",
            "특허/벤더 Lock-in: 삼성전자·마이크론·대만 파운드리 Sub-fab 장비 벤더 인증",
        ],
        "bottleneck_lead_time_months": 18,
        "bottleneck_lead_reason": "글로벌 메모리/파운드리 신규 팹 Sub-fab 장비 데모 및 Qual 테스트에 12~18개월 소요",
        "capa_util_pct": 75.0,
        "payout_ratio_pct": 12.0,
        "tsr_pct": 12.0,
        "tax_incentive_status": "⚪ 분리과세 미충족 (배당성향 < 25%)",
        "buyback_cliff_warn": False,
        "related_party_eok": 0.0,
        "k_gov_note": "순현금 재무구조 건전, 액침냉각은 할증 0% 0원 격리 콜옵션(R&D 선반영)으로 분리",
        "kgov_mult": 1.00,
    },
    "214320": {  # 이노션
        "penetration_pct": 0.0,
        "second_penetration_pct": 0.0,
        "is_near_10pct_inflection": False,
        "inflection_desc": "해당 없음 (글로벌 자동차 캡티브 마케팅·에이전시 캐시카우 BM)",
        "bottleneck_grade": "A",
        "bottleneck_factors": [
            "특허/벤더 Lock-in: 현대차·기아·제네시스 글로벌 마케팅 독점 캡티브 지위 (해외 매출총이익 비중 82.2%)",
            "생산 Capa/수주: 미국 HEV 판촉 호조로 계약자산(선행 수주) 1,569억 원 사상 최대",
        ],
        "bottleneck_lead_time_months": 24,
        "bottleneck_lead_reason": "현대차그룹 글로벌 캡티브 대행 구조로 외부 에이전시 대체 불가능 (영구적 캡티브 해자)",
        "capa_util_pct": 85.0,
        "payout_ratio_pct": 51.2,
        "tsr_pct": 51.2,
        "tax_incentive_status": "👑 배당소득 분리과세 요건1 완벽 충족 (배당성향 51.2% ≥ 40%, 대신증권 공인 배당여력 코스피 Top 95)",
        "buyback_cliff_warn": False,
        "related_party_eok": 0.0,
        "k_gov_note": "순현금 7,194억(가용 순현금 3,000억+) 및 배당성향 51.2%로 한국 밸류업·분리과세 최우선 모범주",
        "kgov_mult": 1.03,
    },
    "035420": {  # NAVER
        "penetration_pct": 0.0,
        "second_penetration_pct": 0.0,
        "is_near_10pct_inflection": False,
        "inflection_desc": "미검증 침투율 제거(v5.3.2) — 실측 출처(--penetration-source) 확인 전 본업 플랫폼 해자 기준 평가",
        "bottleneck_grade": "A",
        "bottleneck_factors": [
            "기술격차 해자: 한국어 초거대 데이터·네이버페이 결제·스마트스토어 커머스 생태계 Lock-in",
            "특허/벤더 Lock-in: 국내 검색·쇼핑·웹툰·클라우드 독보적 플랫폼 지배력",
        ],
        "bottleneck_lead_time_months": 24,
        "bottleneck_lead_reason": "국내 커머스·페이·로컬 데이터 결합 네트워크 효과로 경쟁사 단기 복제 불가 (24개월+)",
        "capa_util_pct": 80.0,
        "payout_ratio_pct": 25.0,
        "tsr_pct": 45.0,
        "tax_incentive_status": "✅ 자사주 특별 매입·소각 병행 고주주환원 (TSR ~45%)",
        "buyback_cliff_warn": False,
        "related_party_eok": 0.0,
        "k_gov_note": "지분/비영업자산(LY코퍼레이션 등) 비중이 높아 SOTP 20% 분리 평가 필수",
        "kgov_mult": 1.00,
    },
    "093520": {  # 매커스
        "penetration_pct": 0.0,
        "second_penetration_pct": 0.0,
        "is_near_10pct_inflection": False,
        "inflection_desc": "미검증 침투율 제거(v5.3.2) — 실측 출처(--penetration-source) 확인 전 AMD 독점 총판·기술지원 해자 기준 평가",
        "bottleneck_grade": "A",
        "bottleneck_factors": [
            "특허/벤더 Lock-in: AMD(구 자일링스) 코리아 국내 유일 독점 기술파트너 지위",
            "기술격차 해자: 단순 유통이 아닌 FPGA 설계·기술지원 엔지니어링 락인으로 대체 불가",
        ],
        "bottleneck_lead_time_months": 24,
        "bottleneck_lead_reason": "AMD FPGA 아키텍처에 맞춘 고객사 보드 재설계 및 독점 총판 계약 장벽(24개월+)",
        "capa_util_pct": 85.0,
        "payout_ratio_pct": 25.0,
        "tsr_pct": 55.0,
        "tax_incentive_status": "✅ 대규모 자사주 소각 병행 주주환원 우등생",
        "buyback_cliff_warn": False,
        "related_party_eok": 0.0,
        "k_gov_note": "대규모 자사주 매입·소각 이력 보유",
        "kgov_mult": 1.02,
    },
    "131970": {  # 두산테스나
        "penetration_pct": 0.0,
        "second_penetration_pct": 0.0,
        "is_near_10pct_inflection": False,
        "inflection_desc": "미검증 침투율 제거(v5.3.2) — 실측 출처(--penetration-source) 확인 전 비메모리 OSAT 가동률 사이클 기준 평가",
        "bottleneck_grade": "B",
        "bottleneck_factors": [
            "생산 Capa: 고가의 Advantest V93000 비메모리 테스터 장비 대규모 선제 확보",
            "특허/벤더 Lock-in: 삼성 파운드리·전장 SoC 메인 테스트 외주(OSAT) 파트너",
        ],
        "bottleneck_lead_time_months": 15,
        "bottleneck_lead_reason": "비메모리 테스터 장비 발주 리드타임 및 클린룸 셋업에 12~15개월 소요 (단, 대규모 CapEx 감가상각 부담 병존)",
        "capa_util_pct": 68.0,
        "payout_ratio_pct": 5.0,
        "tsr_pct": 5.0,
        "tax_incentive_status": "⚪ 무배당/저배당 설비투자 집중기",
        "buyback_cliff_warn": False,
        "related_party_eok": 0.0,
        "k_gov_note": "대규모 테스터 CapEx 및 순차입금 레버리지 구간으로 가동률 회복이 핵심",
        "kgov_mult": 1.00,
    },
    "005930": {  # 삼성전자
        "penetration_pct": 0.0,
        "second_penetration_pct": 0.0,
        "is_near_10pct_inflection": False,
        "inflection_desc": "미검증 침투율 제거(v5.3.2) — 실측 출처(--penetration-source) 확인 전 종합 반도체 메모리·파운드리 본업 기준 평가",
        "bottleneck_grade": "A",
        "bottleneck_factors": [
            "생산 Capa: 글로벌 최대 메모리 클린룸(평택/용인) 및 턴키(메모리+파운드리+패키징) 인프라",
        ],
        "bottleneck_lead_time_months": 24,
        "bottleneck_lead_reason": "초대형 반도체 팹 건설 및 EUV 노광장비 반입 리드타임 24~36개월",
        "capa_util_pct": 82.0,
        "payout_ratio_pct": 28.0,
        "tsr_pct": 35.0,
        "tax_incentive_status": "✅ 분기배당 및 정규 주주환원 정책 가동",
        "buyback_cliff_warn": False,
        "related_party_eok": 0.0,
        "k_gov_note": "우선주(005935) 시가총액 EV 반영 및 10조 자사주 매입/소각 프로그램",
        "kgov_mult": 1.00,
    },
    "234080": {  # JW생명과학
        "penetration_pct": 0.0,
        "second_penetration_pct": 0.0,
        "is_near_10pct_inflection": False,
        "inflection_desc": "해당 없음 (기초·영양수액제 국내 과점 캐시카우 BM)",
        "bottleneck_grade": "A",
        "bottleneck_factors": [
            "생산 Capa/인허가: 당진 수액 전용 자동화 공장 가동률 98.9% 풀가동 및 국내 수액제 시장점유율 1위(42.9~48.5%)",
            "기술격차 해자: QbD 기반 3-Chamber TPN 다층 필름·지질 에멀전 균질화 공정 및 특수수액/투석액 판가 전가력",
            "원천특허/Qual Lock-in: 아시아 최초 TPN EU-GMP 인증, 위너프/Finomel 핵심 특허 23건 및 박스터 글로벌 공급 락인",
        ],
        "bottleneck_lead_time_months": 18,
        "bottleneck_lead_reason": "수액제 무균 생산라인 증설·밸리데이션 및 식약처/유럽 GMP 품목허가에 18~24개월 소요",
        "capa_util_pct": 98.9,
        "payout_ratio_pct": 29.8,
        "tsr_pct": 29.8,
        "tax_incentive_status": "✅ 배당소득 분리과세 요건2 충족 (26.03.27 밸류업 공시 확정 — 배당성향 29.8%, DPS 550원 [+10.0%])",
        "buyback_cliff_warn": False,
        "related_party_eok": 1525.0,
        "is_listed_parent_sales": True,
        "k_gov_note": "상장 모회사(JW중외제약) 정상 유통(터널링 0%) vs 지주사 미수금(154억)·JW메디칼 보증(46억)+담보(20억) 지배구조 할인(-10%) 반영",
        "kgov_mult": 1.00,
    },
    "214180": {  # 헥토이노베이션
        "penetration_pct": 0.0,
        "second_penetration_pct": 0.0,
        "is_near_10pct_inflection": False,
        "inflection_desc": "미검증 침투율 제거(v5.3.2) — 실측 출처(--penetration-source) 확인 전 본인인증·결제망 라이선스 해자 기준 평가",
        "bottleneck_grade": "A",
        "bottleneck_factors": [
            "특허/벤더 Lock-in: 통신 3사·금융권 본인인증 및 펌뱅킹 결제망 독과점 라이선스 장벽",
        ],
        "bottleneck_lead_time_months": 24,
        "bottleneck_lead_reason": "금융결제원·통신사 보안 인허가 및 대형 플랫폼 결제망 연동에 24개월+ 진입장벽",
        "capa_util_pct": 85.0,
        "payout_ratio_pct": 25.0,
        "tsr_pct": 32.0,
        "tax_incentive_status": "✅ 자사주 소각 및 배당 확대 밸류업 이행 중",
        "buyback_cliff_warn": False,
        "related_party_eok": 0.0,
        "k_gov_note": "자회사(헥토파이낸셜, 헥토헬스케어) 중복상장/비지배지분 귀속률 차감 필수",
        "kgov_mult": 1.00,
    },
    "051900": {  # LG생활건강
        "penetration_pct": 0.0,
        "second_penetration_pct": 0.0,
        "is_near_10pct_inflection": False,
        "inflection_desc": "🚫 수혜 제외 (북미 인디 뷰티 익스포저 미달 및 중국/면세 레거시 잠식 구간)",
        "bottleneck_grade": "N/A",
        "bottleneck_factors": ["중국 럭셔리 화장품 경쟁 심화로 병목 해자 약화"],
        "bottleneck_lead_time_months": 6,
        "bottleneck_lead_reason": "인디 브랜드 ODM 확산으로 레거시 브랜드 진입장벽 약화",
        "capa_util_pct": 62.0,
        "payout_ratio_pct": 30.0,
        "tsr_pct": 30.0,
        "tax_incentive_status": "⚪ 배당 유지 중이나 이익 체력 회복 선행 필요",
        "buyback_cliff_warn": False,
        "related_party_eok": 0.0,
        "k_gov_note": "우선주 시총 EV 합산 및 유형 B 가치함정 점검 대상",
        "kgov_mult": 1.00,
    },
}


def _detect_scurve_phase2_status(
    stock_code, corp_name=None, scurve_override=None, dart_exposure_override=None, early_ignition=False
):
    """
    Auto-detects S-Curve Phase 2 (10~40% golden sweet-spot & DART standalone theme exposure >= 30%),
    or Early Ignition Gate (--early-ignition).
    Enforces Free Call Option rule: if standalone new-tech revenue is undisclosed or <30% (and not early ignition), S-Curve boost is 0%.
    Also enriches with v4.3 10% Inflection & Structural Bottleneck metadata.
    """
    code_str = str(stock_code).zfill(6) if stock_code else ""
    v_meta = VERIFIED_BOTTLENECK_AND_KGOV_DB.get(code_str, {})
    def _enrich(base_dict):
        base_dict.setdefault("penetration_pct", v_meta.get("penetration_pct", 0.0))
        base_dict.setdefault("second_penetration_pct", v_meta.get("second_penetration_pct", 0.0))
        base_dict.setdefault("is_near_10pct_inflection", v_meta.get("is_near_10pct_inflection", False))
        base_dict.setdefault("inflection_desc", v_meta.get("inflection_desc", ""))
        base_dict.setdefault("bottleneck_grade", v_meta.get("bottleneck_grade", "B"))
        base_dict.setdefault("bottleneck_factors", v_meta.get("bottleneck_factors", []))
        base_dict.setdefault("bottleneck_lead_time_months", v_meta.get("bottleneck_lead_time_months", 12))
        base_dict.setdefault("bottleneck_lead_reason", v_meta.get("bottleneck_lead_reason", ""))
        return base_dict

    if scurve_override is False:
        return _enrich({
            "is_phase2": False,
            "is_early_ignition": False,
            "theme_name": "S-Curve 할증 미적용 (--no-s-curve)",
            "exposure_pct": 0.0,
            "source_pdf": None,
        })

    if early_ignition:
        exp_val = dart_exposure_override if dart_exposure_override is not None else 15.0
        return _enrich({
            "is_phase2": True,
            "is_early_ignition": True,
            "is_near_10pct_inflection": True,
            "theme_name": "DART 선행 발화(Early Ignition: 수주잔고 YoY +30%↑/자기자본 10%↑ 증설 & 본업 마진 방어)",
            "exposure_pct": exp_val,
            "source_pdf": "DART 단일판매·공급계약 / 신규시설투자 공시 실측",
        })

    if dart_exposure_override is not None and dart_exposure_override < 30.0:
        return _enrich({
            "is_phase2": False,
            "is_early_ignition": False,
            "theme_name": f"DART 신기술 단독 익스포저 미달 ({dart_exposure_override:.1f}% < 30% 컷오프 → 0원 격리 콜옵션·R&D 선반영)",
            "exposure_pct": dart_exposure_override,
            "source_pdf": None,
        })

    if scurve_override is True:
        exp_val = dart_exposure_override if dart_exposure_override is not None else 30.0
        return _enrich({
            "is_phase2": True,
            "is_early_ignition": False,
            "theme_name": "사용자/리포트 S-Curve Phase 2 지정 (--s-curve-phase2)",
            "exposure_pct": exp_val,
            "source_pdf": None,
        })

    reg_path = S_CURVE_REGISTRY_PATH
    if not os.path.exists(reg_path):
        record_warning("s_curve_registry", f"registry not found: {reg_path} (S-Curve auto-detection skipped; set KSA_S_CURVE_REGISTRY)", "degraded")
    if os.path.exists(reg_path):
        try:
            with open(reg_path, "r", encoding="utf-8") as f:
                reg = json.load(f)
            for th in reg.get("themes", []):
                stage = th.get("stage", "")
                pen_verified = bool(th.get("penetration_verified", False))
                pen = float(th.get("current_penetration_pct", 0.0) or 0.0) if pen_verified else 0.0
                sec_pen = float(th.get("second_scurve_penetration_pct", 0.0) or 0.0) if pen_verified else 0.0
                near_10 = bool(pen_verified and ((8.0 <= pen <= 18.0) or (pen >= 18.0 and 8.0 <= sec_pen <= 18.0)))
                is_p2_stage = ("Phase 2" in stage) or (pen_verified and 10.0 <= pen <= 40.0)
                vp = th.get("verification_pointer", {})
                src_pdf = f"{vp.get('source_pdf', '')} p.{vp.get('source_page', '')}".strip()

                for ex in th.get("excluded_stocks", []):
                    if ex.get("ticker") == code_str or (corp_name and ex.get("name") == corp_name):
                        return _enrich({
                            "is_phase2": False,
                            "is_early_ignition": False,
                            "penetration_pct": pen,
                            "is_near_10pct_inflection": False,
                            "theme_name": f"{th.get('theme_name')} [🚫 수혜 제외: {ex.get('reason', '익스포저 미달')}]",
                            "exposure_pct": 0.0,
                            "source_pdf": src_pdf,
                        })

                if is_p2_stage:
                    for tp in th.get("top_picks", []):
                        if tp.get("ticker") == code_str or (corp_name and tp.get("name") == corp_name):
                            exp_pct = (
                                dart_exposure_override
                                if dart_exposure_override is not None
                                else float(tp.get("dart_exposure_pct", 0.0) or 0.0)
                            )
                            standalone_ok = tp.get("standalone_disclosed", True)
                            if standalone_ok is False or exp_pct < 30.0:
                                return _enrich({
                                    "is_phase2": False,
                                    "is_early_ignition": False,
                                    "penetration_pct": pen,
                                    "theme_name": f"{th.get('theme_name')} [0원 격리 콜옵션(R&D 선반영): 신기술 단독 매출 미공시/30% 미달({exp_pct:.1f}%) → 대안 A S-Curve 할증 배제]",
                                    "exposure_pct": exp_pct,
                                    "source_pdf": src_pdf,
                                })
                            return _enrich({
                                "is_phase2": True,
                                "is_early_ignition": False,
                                "penetration_pct": pen,
                                "second_penetration_pct": sec_pen,
                                "penetration_from_registry": pen_verified,
                                "is_near_10pct_inflection": near_10,
                                "bottleneck_grade": tp.get("bottleneck_grade") or v_meta.get("bottleneck_grade", "A"),
                                "bottleneck_lead_time_months": tp.get("bottleneck_lead_time_months") or v_meta.get("bottleneck_lead_time_months", 18),
                                "theme_name": f"{th.get('theme_name')} ({f'침투율 {pen:.1f}%' if pen_verified else '침투율 미검증·본업 병목 중심'}, {stage})",
                                "exposure_pct": exp_pct,
                                "source_pdf": src_pdf if pen_verified else None,
                            })
                    for hg in th.get("hidden_gems", []):
                        if hg.get("ticker") == code_str or (corp_name and hg.get("name") == corp_name):
                            exp_pct = dart_exposure_override if dart_exposure_override is not None else 40.0
                            return _enrich({
                                "is_phase2": True,
                                "is_early_ignition": False,
                                "penetration_pct": pen,
                                "second_penetration_pct": sec_pen,
                                "penetration_from_registry": pen_verified,
                                "is_near_10pct_inflection": near_10,
                                "theme_name": f"{th.get('theme_name')} [히든챔피언] ({f'침투율 {pen:.1f}%' if pen_verified else '침투율 미검증'}, {stage})",
                                "exposure_pct": exp_pct,
                                "source_pdf": src_pdf if pen_verified else None,
                            })
        except Exception as _exc:
            record_warning('s_curve_registry.json parse failed (registry themes ignored)', _exc, 'degraded')

    verified_global_trend_p2 = {
        "058470": ("온디바이스 AI & NPU 고집적 R&D 리노핀/소켓 (Phase 2 스위트스팟)", 85.0, "26.08.28_신한_생성형AI와 온디바이스AI.pdf & 26.09.16.IM증권.소나기 피할 반도체.pdf"),
        "166090": ("3D NAND 극저온 식각 & 선단 공정 대구경 Si/SiC 부품 (Phase 2 스위트스팟)", 98.98, "26.09.29.LS증권.AI병목의 전이.pdf p.13"),
        "064760": ("반도체 식각 챔버용 Solid SiC Ring 더블 S-Curve (Phase 2 스위트스팟)", 89.8, "26.09.29.LS증권.AI병목의 전이.pdf p.13"),
        "095340": ("AI 가속기·NPU 대면적 실리콘 러버 테스트 소켓 (Phase 2 스위트스팟)", 80.0, "26.08.28_신한_생성형AI와 온디바이스AI.pdf"),
        "183300": ("선단 파운드리·HBM 초정밀 세정·코팅 (Phase 2 스위트스팟)", 85.0, "26.09.16.IM증권.소나기 피할 반도체.pdf"),
        "093520": ("AI 서버·방산 고성능 비메모리 FPGA 솔루션 (Phase 2 스위트스팟)", 82.0, "26.09.29.LS증권.AI병목의 전이.pdf"),
        "131970": ("차량용·온디바이스 AI SoC 웨이퍼 테스트 (Phase 2 스위트스팟)", 90.0, "26.08.28_신한_생성형AI와 온디바이스AI.pdf"),
        "005930": ("AI HBM3E/HBM4 및 선단 메모리 턴어라운드 (Phase 2 스위트스팟)", 50.0, "26.09.16.IM증권.소나기 피할 반도체.pdf"),
    }
    if code_str in verified_global_trend_p2:
        t_nm, exp_p, s_pdf = verified_global_trend_p2[code_str]
        if dart_exposure_override is not None:
            exp_p = dart_exposure_override
        return _enrich({
            "is_phase2": True,
            "is_early_ignition": False,
            "theme_name": t_nm,
            "exposure_pct": exp_p,
            "source_pdf": s_pdf,
        })

    return _enrich({
        "is_phase2": False,
        "is_early_ignition": False,
        "theme_name": "해당 없음 (전통 시클리컬 / 성숙기 박스권 BM / 단독 신기술 익스포저 30% 미달 0원 격리 콜옵션)",
        "exposure_pct": dart_exposure_override or 0.0,
        "source_pdf": None,
    })


_INVALID_SOURCE_TOKENS = {
    "추정", "임의", "임의추정", "미상", "미확인", "없음", "미기재", "불명",
    "n/a", "na", "none", "null", "tbd", "unknown", "estimate", "estimated",
    "manual", "수동", "수동지정", "수동 지정", "사용자지정", "사용자 지정",
    "global_trend 80p+ 심층 리포트 검증", "사용자/리포트",
    "verified_db", "verifed_db", "검증db", "검증 db", "s_curve_registry", "s_curve_registry.json",
}


def _strip_laundered_db_suffix(src):
    """Strips '/ VERIFIED_DB' or '(VERIFIED_DB)' laundering suffixes before real citation checks."""
    if not src or not isinstance(src, str):
        return ""
    s = re.sub(r'\s*[/|]\s*verified_db\b', '', src, flags=re.IGNORECASE)
    s = re.sub(r'\(\s*verified_db\s*\)', '', s, flags=re.IGNORECASE)
    s = re.sub(r'\bverified_db\b', '', s, flags=re.IGNORECASE)
    return s.strip(" /|-")


def is_valid_source_citation(src):
    """Returns True only when a non-generic source citation (report/page/institution/DART) is provided."""
    if not src or not isinstance(src, str):
        return False
    s = _strip_laundered_db_suffix(src)
    if len(s) < 4:
        return False
    low = " ".join(s.lower().split())
    if low in _INVALID_SOURCE_TOKENS:
        return False
    if low.replace(" ", "") in {t.replace(" ", "") for t in _INVALID_SOURCE_TOKENS}:
        return False
    if "80p+" in low and "리포트" in low and ".pdf" not in low:
        return False
    return True


def _locate_local_pdf(pdf_filename, corp_name=None):
    """Locates a cited PDF across company 1_Raw_Data, Global_Trend, and korean cycle folders."""
    target = os.path.basename(str(pdf_filename or "").strip()).lower()
    if not target or not target.endswith(".pdf"):
        return None
    search_roots = []
    if corp_name:
        raw_d = os.path.join(STOCK_RESEARCH_ROOT, corp_name, "1_Raw_Data")
        if os.path.isdir(raw_d):
            search_roots.append(raw_d)
    gt_d = os.path.join(STOCK_RESEARCH_ROOT, "Global_Trend")
    if os.path.isdir(gt_d):
        search_roots.append(gt_d)
    kc_d = os.path.dirname(os.path.dirname(S_CURVE_REGISTRY_PATH))
    if os.path.isdir(kc_d):
        search_roots.append(kc_d)

    partial_match = None
    for root in search_roots:
        for r, _ds, fs in os.walk(root):
            for f in fs:
                fl = f.lower()
                if fl == target:
                    return os.path.join(r, f)
                if partial_match is None and (target in fl or fl in target) and fl.endswith(".pdf"):
                    partial_match = os.path.join(r, f)
    return partial_match


def _page_contains_penetration_value(page_text, val):
    """Checks strictly whether penetration numeric value `val` appears on `page_text` (ignoring bare page headers)."""
    if not page_text or val <= 0:
        return True
    v_str = f"{val:.1f}".rstrip("0").rstrip(".")
    is_decimal = "." in v_str
    ctx_kw = re.compile(r"(침투|비중|채택|잠식|점유|penetration|adoption|share|s-curve|%)", re.IGNORECASE)
    if not ctx_kw.search(page_text):
        return False
    if is_decimal:
        pat = re.compile(rf"(?<!\d){re.escape(v_str)}0*(?!\d)")
        return bool(pat.search(page_text))
    # Integer value (e.g. 12.0 -> 12): require % suffix OR same-line penetration/share context (exclude page numbers)
    pct_pat = re.compile(rf"(?<!\d){re.escape(v_str)}(?:\.0)?\s*%")
    if pct_pat.search(page_text):
        return True
    num_pat = re.compile(rf"(?<!\d){re.escape(v_str)}(?:\.0)?(?!\d)")
    header_pat = re.compile(r"(research|page|ls securities|dart\.fss\.or\.kr)", re.IGNORECASE)
    for ln in page_text.splitlines():
        if header_pat.search(ln):
            continue
        if num_pat.search(ln) and ctx_kw.search(ln):
            return True
    return False


def verify_penetration_source_against_pdf(source_str, pen1, pen2, corp_name=None):
    """
    [NEW v5.3.2] Hard citation & PDF cross-check for S-Curve penetration rates (Anti-Citation-Laundering).
    Returns: (is_ok: bool, status_code: str, detail_msg: str, cleaned_source: Optional[str])
    """
    p1 = float(pen1 or 0.0)
    p2 = float(pen2 or 0.0)
    if p1 <= 0.0 and p2 <= 0.0:
        return True, "none", "", None

    cleaned = _strip_laundered_db_suffix(source_str)
    if not is_valid_source_citation(cleaned):
        return (
            False,
            "unsourced_blocked",
            "출처(--penetration-source) 미기재 또는 일반문구/VERIFIED_DB 단독 기재 — No-Source-No-Boost 차단",
            None,
        )

    # [NEW v5.4] Deep Research claim-level citation verification (`--penetration-source "DR:<ID>"`)
    dr_match = re.search(r"\bDR:([A-Za-z0-9_\-]+)", cleaned)
    if dr_match:
        cid = dr_match.group(1)
        if not corp_name:
            return (
                False,
                "dr_missing_corp_blocked",
                f"DR 주장 인용(DR:{cid}) 검증에는 기업명(corp_name) 지정이 필수입니다 — 할증 0% 차단",
                None,
            )
        comp_dir = os.path.join(STOCK_RESEARCH_ROOT, corp_name)
        try:
            from deep_research.ingest import lookup_verified_claim  # noqa: E402
        except Exception:
            lookup_verified_claim = None
        claim = lookup_verified_claim(comp_dir, cid) if lookup_verified_claim else None
        if not claim:
            return (
                False,
                "dr_missing_blocked",
                f"Deep Research 검증 원장(dr_claims.json)에 `DR:{cid}` 주장이 존재하지 않음 — 할증 0% 차단",
                None,
            )
        c_verdict = str(claim.get("verdict") or "")
        c_tier = str(claim.get("tier") or "X")
        if c_verdict != "Verified" or c_tier not in ("S", "A"):
            return (
                False,
                "dr_unverified_blocked",
                f"`DR:{cid}` 판정({c_verdict} · {c_tier}등급)은 Verified + S/A 등급 요건 미달 — S-Curve 할증 0% 차단",
                None,
            )
        if claim.get("stale") or claim.get("tam_denominator_ok") is False or claim.get("ttl_expired"):
            reason_tag = "TAM 분모 미명시" if claim.get("tam_denominator_ok") is False else "구데이터/TTL 만료"
            return (
                False,
                "dr_stale_or_no_tam_blocked",
                f"`DR:{cid}` ({reason_tag}) — S-Curve 침투율 할증 근거 부적격(0% 차단)",
                None,
            )
        m_num = re.search(r"-?\d[\d,]*(?:\.\d+)?", str(claim.get("value") or ""))
        c_num = float(m_num.group(0).replace(",", "")) if m_num else None
        active_pens = [v for v in (p1, p2) if v > 0.0]
        if c_num is None or not any(abs(c_num - ap) <= 0.5 for ap in active_pens):
            return (
                False,
                "dr_mismatch_blocked",
                f"`DR:{cid}` 원장 수치({claim.get('value')})가 입력 침투율({' / '.join(f'{v:.1f}%' for v in active_pens)})과 불일치 — 할증 0% 차단",
                None,
            )
        return (
            True,
            "dr_verified",
            f"Deep Research S/A 주장 검증 통과(DR:{cid} · {c_tier}등급 · {claim.get('domain') or claim.get('source_name') or '원문확인'})",
            cleaned,
        )

    pdf_matches = re.findall(r'([^/\\|;,"\n&]+?\.pdf)', cleaned, flags=re.IGNORECASE)
    page_matches = re.findall(r'(?:p\.?\s*|page\s*|쪽\s*)(\d+)|(\d+)\s*(?:p\b|쪽)', cleaned, flags=re.IGNORECASE)
    pages = sorted({int(a or b) for a, b in page_matches if (a or b)})

    if pdf_matches:
        if not pages:
            return (
                False,
                "pdf_page_missing_blocked",
                f"PDF 출처('{pdf_matches[0].strip()}') 인용 시 구체적 페이지 번호(p.N / N쪽) 필수 — 페이지 미기재 차단",
                None,
            )
        # Try locating any cited PDF locally for hard text verification
        found_pdfs = []
        for pm in pdf_matches:
            loc = _locate_local_pdf(pm.strip(), corp_name=corp_name)
            if loc:
                found_pdfs.append((pm.strip(), loc))

        if found_pdfs:
            try:
                import pymupdf as _fitz  # PyMuPDF
            except Exception:
                try:
                    import fitz as _fitz
                except Exception:
                    return True, "cited_source", f"PyMuPDF 미설치로 수동 출처 허용({cleaned[:70]})", cleaned

            vals_to_check = [v for v in (p1, p2) if v > 0.0]
            matched_vals = set()
            checked_desc = []
            for _raw_nm, pdf_path in found_pdfs:
                try:
                    doc = _fitz.open(pdf_path)
                    n_pages = len(doc)
                    window_idxs = set()
                    for pg in pages:
                        for delta in (0, -1, 1):
                            idx = pg - 1 + delta
                            if 0 <= idx < n_pages:
                                window_idxs.add(idx)
                    checked_desc.append(f"{os.path.basename(pdf_path)} p.{','.join(str(x) for x in pages)}(±1)")
                    for idx in sorted(window_idxs):
                        txt = doc[idx].get_text() or ""
                        for v in vals_to_check:
                            if _page_contains_penetration_value(txt, v):
                                matched_vals.add(v)
                    doc.close()
                except Exception:
                    continue

            missing = [v for v in vals_to_check if v not in matched_vals]
            if missing:
                miss_str = " / ".join(f"{v:.1f}%" for v in missing)
                return (
                    False,
                    "pdf_mismatch_blocked",
                    f"인용 PDF({', '.join(checked_desc)}) 원문에서 침투율 수치({miss_str}) 미발견 — 출처 세탁 차단(할증 0%)",
                    None,
                )
            return True, "pdf_verified", f"PDF 원문 수치 교차확인 완료({', '.join(checked_desc)})", cleaned

    # Non-local PDF with explicit page, or external research institution citation (e.g. 'Omdia 2026 Q3 p.14')
    return True, "cited_source", f"외부 출처 기재({cleaned[:70]})", cleaned


def compute_step1_2_scurve_bottleneck_matrix(
    stock_code,
    corp_name,
    dart_ts,
    scurve_override=None,
    dart_exposure=None,
    early_ignition=False,
    penetration_pct=None,
    second_penetration_pct=None,
    bottleneck_grade=None,
    bottleneck_months=None,
    capa_util_pct=None,
    shortage_easing=False,
    slope_decel=False,
    policy_headwind=False,
    penetration_source=None,
    bottleneck_source=None,
    require_penetration_source=False,
):
    """
    [NEW v4.3 / v5.1 / v5.3.1] Step 1.2: S-Curve 10% 변곡점 & 3축 구조적 병목(Capa·기술격차·특허) · 리드타임 & 3대 매도(디레이팅) 시그널 판독기
    - 질문 1: 해당 기술이 관련 시장에서 침투율이 10% 언저리(8.0%~18.0% 변곡점 초입)인가? (또는 2차 S-Curve가 10% 언저리인가?)
      * [v5.3.1 No-Source-No-Boost]: require_penetration_source=True 시 verified_db / s_curve_registry / 유효한 --penetration-source 출처가 없으면 침투율 할증을 0% 차단한다.
    - 질문 2: 해당 기업의 비즈니스가 구조적 병목을 유발하는가? (① 생산 Capa 한계, ② 기술격차 해자, ③ 특허/벤더인증 Lock-in)
    - 질문 3: 구조적 병목을 해결하기 위해 예상되는 소요기간(Lead Time)이 얼마나 긴가? (>=24M 장기 / 12~23M 중기 / <12M 단기)
    - 질문 4 (v5.1 신설): S-Curve 3대 매도·디레이팅 시그널(① 쇼티지 해소/리드타임 축소, ② 침투율·실적 성장 기울기 둔화, ③ 정책·보조금 역풍)이 발생했는가?
    """
    print("\n======================================================================")
    print("🔬 [Step 1.2 — S-Curve 10% 변곡점 & 3축 구조적 병목(Capa·기술·특허) · 리드타임 판독]")
    print("======================================================================")

    code_str = str(stock_code).zfill(6) if stock_code else ""
    sc_info = _detect_scurve_phase2_status(
        stock_code,
        corp_name=corp_name,
        scurve_override=scurve_override,
        dart_exposure_override=dart_exposure,
        early_ignition=early_ignition,
    )
    v_meta = VERIFIED_BOTTLENECK_AND_KGOV_DB.get(code_str, {})

    pen1 = float(penetration_pct if penetration_pct is not None else sc_info.get("penetration_pct", 0.0))
    pen2 = float(second_penetration_pct if second_penetration_pct is not None else sc_info.get("second_penetration_pct", 0.0))
    bn_grade = (bottleneck_grade or sc_info.get("bottleneck_grade") or "B").upper()
    bn_months = int(bottleneck_months if bottleneck_months is not None else sc_info.get("bottleneck_lead_time_months", 12))
    util_pct = float(capa_util_pct if capa_util_pct is not None else v_meta.get("capa_util_pct", 75.0))
    bn_factors = sc_info.get("bottleneck_factors") or [
        f"생산 설비 가동률 {util_pct:.1f}% 및 DART 수주잔고 추이 점검",
        "공정 기술격차 및 영업이익률(OPM) 가격결정력 점검",
        "원천 특허 및 주요 고객사 벤더 인증(Qual) 진입장벽 점검",
    ]
    bn_lead_reason = sc_info.get("bottleneck_lead_reason") or f"신규 설비 증설 및 고객사 공정 Qual 인증에 약 {bn_months}개월 소요 추정"

    # [v5.3.2] Penetration & Bottleneck Provenance Resolution (Strict Anti-Citation-Laundering + PDF Cross-Check)
    # VERIFIED_DB whitelist bypass has been PERMANENTLY REMOVED.
    has_pen = (pen1 > 0.0) or (pen2 > 0.0)
    pen_verify_note = ""
    reg_matches = bool(
        sc_info.get("penetration_from_registry")
        and is_valid_source_citation(sc_info.get("source_pdf"))
        and abs(pen1 - float(sc_info.get("penetration_pct", 0.0) or 0.0)) < 1e-6
    )
    if not has_pen:
        penetration_source_status = "none"
        resolved_pen_source = None
    elif penetration_source is not None and str(penetration_source).strip():
        _v_ok, _v_st, _v_msg, _v_clean = verify_penetration_source_against_pdf(
            penetration_source, pen1, pen2, corp_name=corp_name
        )
        penetration_source_status = _v_st
        resolved_pen_source = _v_clean if _v_ok else None
        pen_verify_note = _v_msg
    elif reg_matches:
        _reg_src = str(sc_info.get("source_pdf")).strip()
        _v_ok, _v_st, _v_msg, _v_clean = verify_penetration_source_against_pdf(
            _reg_src, pen1, pen2, corp_name=corp_name
        )
        penetration_source_status = "registry_verified" if _v_ok else _v_st
        resolved_pen_source = _v_clean if _v_ok else None
        pen_verify_note = _v_msg
    elif require_penetration_source:
        penetration_source_status = "unsourced_blocked"
        resolved_pen_source = None
        pen_verify_note = "출처(--penetration-source) 미기재 — No-Source-No-Boost 차단"
    else:
        penetration_source_status = "unverified_legacy"
        resolved_pen_source = None
        pen_verify_note = "출처 미확인 구버전 추정치"

    resolved_bn_source = (
        str(bottleneck_source).strip()
        if is_valid_source_citation(bottleneck_source)
        else (str(v_meta.get("bottleneck_lead_reason")).strip()[:100] if v_meta.get("bottleneck_lead_reason") else None)
    )

    # Compute current OPM from DART sheet3 to cross-verify pricing power moat
    s3 = dart_ts.get("sheet3", pd.DataFrame())
    curr_opm_pct = 15.0
    if not s3.empty and "영업이익" in s3.columns and "매출액" in s3.columns:
        s3_m = s3[s3["매출액"] > 0]
        if not s3_m.empty:
            curr_opm_pct = round((float(s3_m["영업이익"].iloc[-1]) / float(s3_m["매출액"].iloc[-1])) * 100.0, 2)

    # Axis 1: Is penetration near ~10% inflection (8.0% ~ 18.0%)?
    # [PATCH v5.1 Option A] Enforce Principle 4 (0-won Isolated Call Option): if sc_info["is_phase2"] is False,
    # S-Curve penetration boost MUST be 0.0%!
    # [PATCH v5.3.2] Enforce Strict No-Source-No-Boost & PDF Cross-Check: ANY *_blocked status strips boost to 0.0%!
    is_p2_qualified = bool(sc_info.get("is_phase2"))
    is_pen_blocked = str(penetration_source_status or "").endswith("_blocked")
    is_10pct_zone_primary = is_p2_qualified and (not is_pen_blocked) and (8.0 <= pen1 <= 18.0)
    is_10pct_zone_secondary = is_p2_qualified and (not is_pen_blocked) and (pen1 >= 18.0) and (8.0 <= pen2 <= 18.0)
    is_near_10pct = is_p2_qualified and (not is_pen_blocked) and (
        is_10pct_zone_primary or is_10pct_zone_secondary or early_ignition
    )

    if not is_p2_qualified:
        pen_zone_code = f"Zone D [0원 격리 콜옵션(R&D 선반영)/비해당 — 단독매출 30% 미달·미공시로 침투율({pen1:.1f}%/{pen2:.1f}%) 할증 0% 차단]"
        pen_base_boost, pen_bull_boost = 0.00, 0.00
    elif is_pen_blocked:
        _blk_tag = (
            "PDF 원문 수치 불일치"
            if penetration_source_status == "pdf_mismatch_blocked"
            else ("PDF 페이지 번호 미기재" if penetration_source_status == "pdf_page_missing_blocked" else "출처 미기재")
        )
        pen_zone_code = f"Zone D [🚫 {_blk_tag} 침투율({pen1:.1f}%/{pen2:.1f}%) 할증 0% 차단]"
        pen_base_boost, pen_bull_boost = 0.00, 0.00
        print(
            f"    - 🚫 [v5.3.2 No-Source-No-Boost 침투율 할증 차단 ({penetration_source_status})]: "
            f"1차 {pen1:.1f}% / 2차 {pen2:.1f}% — {pen_verify_note}"
        )
    elif is_10pct_zone_primary:
        pen_zone_code = "Zone A (10% 언저리 골든 변곡점 초입)"
        pen_base_boost, pen_bull_boost = 0.12, 0.16
    elif is_10pct_zone_secondary and pen1 > 18.0:
        pen_zone_code = f"더블 S-Curve Zone A (1차 {pen1:.1f}% 캐시카우 + 2차 {pen2:.1f}% 🔥10% 언저리 변곡점)"
        pen_base_boost, pen_bull_boost = 0.11, 0.14
    elif 18.0 < pen1 <= 30.0:
        pen_zone_code = f"Zone B (중기 확산기 {pen1:.1f}%)"
        pen_base_boost, pen_bull_boost = 0.10, 0.12
    elif 30.0 < pen1 <= 40.0:
        pen_zone_code = f"Zone C (스위트스팟 후반부 {pen1:.1f}% — 멀티플 할증 축소·익절 준비)"
        pen_base_boost, pen_bull_boost = 0.06, 0.08
    else:
        pen_zone_code = f"Zone D (검증 침투율 미적용 0.0% — 본업 구조적 병목·0원 격리 콜옵션 기준 평가)"
        pen_base_boost, pen_bull_boost = 0.00, 0.00

    # Axis 2 & Axis 3: Structural Bottleneck Grade (S/A/B/NA) & Resolution Lead Time (Months)
    if bn_months >= 24:
        duration_label = f"⏳ 장기 구조적 병목 ({bn_months}개월 / 2년+ 지속)"
    elif bn_months >= 12:
        duration_label = f"⏱️ 중기 구조적 병목 ({bn_months}개월 / 1~2년 지속)"
    else:
        duration_label = f"⚡ 단기 일시적 병목 ({bn_months}개월 / 1년 미만 해소 주의)"

    # Calculate Bottleneck Bonus / Penalty for Phase 3 Target Price (Model A)
    bn_base_bonus = 0.0
    bn_bull_bonus = 0.0
    peg_factor = 0.80
    core_bottleneck_only_mode = False

    if sc_info.get("is_phase2") and (pen_base_boost > 0.0 or is_pen_blocked or early_ignition):
        if bn_grade == "S" and bn_months >= 24:
            bn_base_bonus, bn_bull_bonus = 0.05, 0.07
            peg_factor = 0.90
        elif (bn_grade == "S" and bn_months >= 12) or (bn_grade == "A" and bn_months >= 24):
            bn_base_bonus, bn_bull_bonus = 0.03, 0.05
            peg_factor = 0.85
        elif bn_grade == "A" and bn_months >= 12:
            bn_base_bonus, bn_bull_bonus = 0.02, 0.03
            peg_factor = 0.80
        elif bn_months < 12 or bn_grade in ("B", "N/A"):
            # Short-lived bottleneck or weak moat -> cut S-Curve multiple boost by 40% to prevent peak trap
            bn_base_bonus = -round(pen_base_boost * 0.40, 3)
            bn_bull_bonus = -round(pen_bull_boost * 0.40, 3)
            peg_factor = 0.70
    else:
        # Clean core-business bottleneck evaluation (no verified S-Curve penetration boost -> pen_boost=0%):
        # if the core business itself has an S/A-grade Structural Bottleneck (util >= 85% or OPM >= 18%) with Lead Time >= 18M,
        # grant a dedicated Structural Bottleneck Moat Premium in Model A!
        if bn_grade in ("S", "A") and bn_months >= 18 and (curr_opm_pct >= 18.0 or util_pct >= 85.0):
            core_bottleneck_only_mode = True
            if bn_grade == "S" and bn_months >= 24 and util_pct >= 90.0:
                bn_base_bonus, bn_bull_bonus = 0.08, 0.10
                peg_factor = 0.90
            else:
                bn_base_bonus, bn_bull_bonus = 0.05, 0.07
                peg_factor = 0.85

    # [NEW v5.1] Axis 4: S-Curve 3-Axis Sell / De-rating Signals (with Strict Noise-Prevention Guardrails)
    # 1) Shortage Easing (리드타임 축소 / 경쟁사 진입 / 가동률 급락):
    auto_shortage_easing = bool(
        sc_info.get("is_phase2")
        and bn_months < 12
        and (capa_util_pct is not None and float(capa_util_pct) < 70.0)
    )
    shortage_easing_active = bool(shortage_easing or auto_shortage_easing)

    # 2) Slope Deceleration (침투율/실적 성장 기울기 둔화 — 3중 노이즈 차단 필터):
    #    Only auto-triggers when: (a) mature/mid-late S-Curve (pen1 >= 25% and not 10% inflection),
    #    (b) recent 4Q peak OP YoY growth >= +40% and current OP YoY dropped by >= 50%p from peak,
    #    AND (c) latest quarter OP QoQ <= -15.0% (eliminates 1-quarter seasonal noise).
    auto_slope_decel = False
    auto_slope_detail = ""
    if not s3.empty and "영업이익" in s3.columns and pen1 >= 25.0 and not is_near_10pct:
        op_ser = pd.to_numeric(s3["영업이익"], errors="coerce").dropna()
        if len(op_ser) >= 8:
            yoy_list = []
            for idx_q in range(-4, 0):
                curr_v = float(op_ser.iloc[idx_q])
                prev_v = float(op_ser.iloc[idx_q - 4])
                if prev_v > 0:
                    yoy_list.append(((curr_v / prev_v) - 1.0) * 100.0)
            qoq_latest = (
                ((float(op_ser.iloc[-1]) / float(op_ser.iloc[-2])) - 1.0) * 100.0
                if float(op_ser.iloc[-2]) > 0
                else 0.0
            )
            if len(yoy_list) >= 3:
                peak_yoy = max(yoy_list[:-1])
                curr_yoy = yoy_list[-1]
                if peak_yoy >= 40.0 and (peak_yoy - curr_yoy) >= 50.0 and qoq_latest <= -15.0:
                    auto_slope_decel = True
                    auto_slope_detail = f"최근 4분기 피크 YoY({peak_yoy:+.1f}%) ➔ 현 YoY({curr_yoy:+.1f}%) 기울기 급감 & 직전분기 QoQ({qoq_latest:+.1f}%)"
    slope_decel_active = bool(slope_decel or auto_slope_decel)
    policy_headwind_active = bool(policy_headwind)

    sell_signals = []
    sell_base_penalty = 0.0
    sell_bull_penalty = 0.0

    if shortage_easing_active:
        sell_signals.append("🚨쇼티지해소·리드타임축소(Base -6%/Bull -8%)")
        sell_base_penalty -= 0.06
        sell_bull_penalty -= 0.08
    if slope_decel_active:
        desc_s = f"📉침투율·성장기울기둔화({auto_slope_detail or 'YoY/QoQ 기울기 감속'}, Base -5%/Bull -7%)"
        sell_signals.append(desc_s)
        sell_base_penalty -= 0.05
        sell_bull_penalty -= 0.07
    if policy_headwind_active:
        sell_signals.append("🏛️정책·보조금축소/규제역풍(Base -7%/Bull -10%)")
        sell_base_penalty -= 0.07
        sell_bull_penalty -= 0.10

    scurve_sell_triggered = len(sell_signals) > 0
    if scurve_sell_triggered:
        # When any genuine S-Curve sell signal triggers: strip all upside S-Curve/bottleneck boosts (0%)
        # and apply bounded de-rating penalty (floored at Base -15% / Bull -18% to prevent noise distortion).
        pen_base_boost, pen_bull_boost = 0.0, 0.0
        bn_base_bonus = max(-0.15, round(sell_base_penalty, 4))
        bn_bull_bonus = max(-0.18, round(sell_bull_penalty, 4))
        core_bottleneck_only_mode = False
        peg_factor = 0.65 if (shortage_easing_active or policy_headwind_active) else 0.70
        total_sc_bn_base_mult = round(1.0 + bn_base_bonus, 4)
        total_sc_bn_bull_mult = round(1.0 + bn_bull_bonus, 4)
        sell_signal_summary = " / ".join(sell_signals)
    else:
        total_sc_bn_base_mult = round(1.0 + max(0.0, pen_base_boost + bn_base_bonus), 4)
        total_sc_bn_bull_mult = round(1.0 + max(0.0, pen_bull_boost + bn_bull_bonus), 4)
        sell_signal_summary = "🟢 해당 없음 (병목 유지 · 성장 기울기 건전 · 정책 역풍 미감지)"

    inflection_str = sc_info.get("inflection_desc") or pen_zone_code
    print(f"    - [질문 1 — 침투율 10% 언저리 변곡점 판별]: {'🔥 YES (10% 언저리 변곡점 포착!)' if is_near_10pct else '⚪ NO (비해당/성숙/캐즘)'}")
    print(f"      • 침투율 상세: {inflection_str} (기초 할증: Base +{pen_base_boost*100:.1f}% / Bull +{pen_bull_boost*100:.1f}%)")
    print(f"    - [질문 2 — 비즈니스 구조적 병목 유발 여부]: 등급 [{bn_grade}등급] | 주력 가동률 {util_pct:.1f}% | 현 OPM {curr_opm_pct:.1f}%")
    for idx_f, fac in enumerate(bn_factors, 1):
        print(f"      • 병목 원천 {idx_f}: {fac}")
    print(f"    - [질문 3 — 구조적 병목 해소 예상 소요기간]: {duration_label}")
    print(f"      • 리드타임 근거: {bn_lead_reason}")
    print(f"    - [질문 4 — S-Curve 3대 매도·디레이팅 시그널 점검]: {sell_signal_summary}")
    if scurve_sell_triggered:
        print(
            f"    - 🚨 [Phase 3 목표주가 디레이팅 결론]: S-Curve 매도 신호 감지! 기존 할증을 전액 박탈(0%)하고 "
            f"🚀대안 A 목표주가에 디레이팅 할인(Base ×{total_sc_bn_base_mult:.2f} [{bn_base_bonus*100:+.1f}%] / Bull ×{total_sc_bn_bull_mult:.2f} [{bn_bull_bonus*100:+.1f}%], PEG {peg_factor:.2f})을 반영합니다!"
        )
    elif core_bottleneck_only_mode:
        print(
            f"    - 🎯 [Phase 3 목표주가 반영 결론]: 신사업 S-Curve는 0원 격리 콜옵션(R&D 선반영·할증 0%)으로 보수적 차단하되, "
            f"본업 자체의 [{bn_grade}등급 구조적 병목(가동률 {util_pct:.0f}%·OPM {curr_opm_pct:.1f}%·해소기간 {bn_months}개월)]을 반영하여 "
            f"🚀대안 A에 [본업 구조적 병목 해자 프리미엄: Base +{bn_base_bonus*100:.1f}% / Bull +{bn_bull_bonus*100:.1f}%]을 부여합니다!"
        )
    else:
        print(
            f"    - 🎯 [Phase 3 목표주가 반영 결론]: 3축 통합 가중치(침투율 구간 + 병목 {bn_grade}등급 + 해소기간 {bn_months}개월) "
            f"➔ Base ×{total_sc_bn_base_mult:.2f} (+{(total_sc_bn_base_mult-1)*100:.1f}%) / Bull ×{total_sc_bn_bull_mult:.2f} (+{(total_sc_bn_bull_mult-1)*100:.1f}%) | 동적 PEG 배수 {peg_factor:.2f}"
        )

    return {
        "is_phase2": sc_info.get("is_phase2", False),
        "is_early_ignition": sc_info.get("is_early_ignition", False),
        "theme_name": sc_info.get("theme_name", ""),
        "exposure_pct": sc_info.get("exposure_pct", 0.0),
        "source_pdf": sc_info.get("source_pdf"),
        "penetration_pct": pen1,
        "second_penetration_pct": pen2,
        "penetration_source": resolved_pen_source,
        "penetration_source_status": penetration_source_status,
        "penetration_verify_note": pen_verify_note,
        "is_near_10pct_inflection": is_near_10pct,
        "penetration_zone": pen_zone_code,
        "inflection_desc": inflection_str,
        "bottleneck_grade": bn_grade,
        "bottleneck_factors": bn_factors,
        "bottleneck_lead_time_months": bn_months,
        "bottleneck_duration_label": duration_label,
        "bottleneck_lead_reason": bn_lead_reason,
        "bottleneck_source": resolved_bn_source,
        "capa_util_pct": util_pct,
        "curr_opm_pct": curr_opm_pct,
        "core_bottleneck_only_mode": core_bottleneck_only_mode,
        "scurve_sell_triggered": scurve_sell_triggered,
        "shortage_easing": shortage_easing_active,
        "slope_decel": slope_decel_active,
        "policy_headwind": policy_headwind_active,
        "sell_signal_summary": sell_signal_summary,
        "pen_base_boost": pen_base_boost,
        "pen_bull_boost": pen_bull_boost,
        "bn_base_bonus": bn_base_bonus,
        "bn_bull_bonus": bn_bull_bonus,
        "total_sc_bn_base_mult": total_sc_bn_base_mult,
        "total_sc_bn_bull_mult": total_sc_bn_bull_mult,
        "peg_factor": peg_factor,
    }


def compute_step1_3_bm_op_slope(
    stock_code,
    corp_name,
    dart_ts,
    sec2_res=None,
    step1_2_res=None,
    sector_type="A",
    bm_core_driver=None,
    fixed_cost_ratio_pct=None,
    var_cost_ratio_pct=None,
    prev_var_cost_ratio_pct=None,
    util_trend=None,
    var_cost_trend=None,
    op_slope=None,
    slope_evidence=None,
    capa_expand=False,
    asp_up=False,
    curr_pbr=None,
    pbr_p90=None,
    ev_implied_g=None,
    tech_snap=None,
    is_peak_trap=False,
    sc_sell_triggered=False,
):
    """
    [NEW v5.2 Step 1.3] 비즈니스 구조 연계 영업이익 핵심인자 · 영업레버리지(DOL) · 선행 OP 기울기 진단
    + 3중 한국형 안티-피크아웃(Anti-Peak-Out) 가드레일.
    오직 🚀 대안 A(op_slope_base_mult / op_slope_bull_mult)에만 반영하며 🛡️ 대안 B는 단 1원도 변경하지 않음.
    """
    print("\n======================================================================")
    print("⚙️ [Step 1.3 — BM 핵심인자 · 영업레버리지(DOL) · 선행 OP 기울기 진단 (v5.2)]")
    print("======================================================================")

    s2 = sec2_res or {}
    s12 = step1_2_res or {}
    ts = tech_snap or {}
    sec_t = str(sector_type or "A").upper()
    is_mfg_precision = sec_t in ("A", "B", "B2")
    sector_mode_map = {
        "A": "제조·고정비 정밀 모드 (연속공정·소재)",
        "B": "제조·고정비 정밀 모드 (수주장비)",
        "B2": "제조·고정비 정밀 모드 (테스트·검사 소모성)",
        "C": "비제조 플랫폼·에이전시 프레임",
        "D": "브랜드 소비재 채널·원가 프레임",
        "E": "금융 자본·충당금·PBR-ROE 프레임",
        "F": "제약·바이오 품목믹스·R&D·규제 프레임",
    }
    sector_mode_label = sector_mode_map.get(sec_t, "제조·고정비 정밀 모드" if is_mfg_precision else "비제조/소비재 공통 프레임")

    def _norm_choice(val, mapping):
        if val is None:
            return None
        key = str(val).strip().lower()
        return mapping.get(key)

    util_tr = _norm_choice(util_trend, {"up": "up", "rising": "up", "상승": "up", "flat": "flat", "보합": "flat", "down": "down", "falling": "down", "하락": "down"})
    var_tr = _norm_choice(var_cost_trend, {"down": "down", "falling": "down", "하락": "down", "flat": "flat", "보합": "flat", "up": "up", "rising": "up", "상승": "up"})
    exp_slope = _norm_choice(
        op_slope,
        {
            "strong_accel": "strong_accel",
            "super_accel": "strong_accel",
            "초가속": "strong_accel",
            "accel": "accel",
            "가속": "accel",
            "neutral": "neutral",
            "flat": "neutral",
            "유지": "neutral",
            "중립": "neutral",
            "decel": "decel",
            "둔화": "decel",
            "감속": "decel",
            "contraction": "contraction",
            "decline": "contraction",
            "역성장": "contraction",
        },
    )
    ev_tier = _norm_choice(
        slope_evidence,
        {"high": "high", "상": "high", "medium": "medium", "med": "medium", "중": "medium", "low": "low", "하": "low", "auto": "auto"},
    )

    # 1) DART quarterly 2nd-derivative (OP YoY slope acceleration & OPM 2nd derivative) + empirical DOL
    op_yoy = s2.get("op_yoy_used")
    qoq_op = s2.get("qoq_op_pct")
    curr_roe = s2.get("curr_roe")
    is_type_b = bool(s2.get("is_type_b", False))
    util_pct = float(s12.get("capa_util_pct") or 0.0)
    curr_opm_pct = float(s12.get("curr_opm_pct") or 0.0)

    op_yoy_prev = None
    op_yoy_curr_s3 = None
    op_yoy_accel_pctp = None
    opm_d1_pctp = None
    opm_accel_pctp = None
    emp_dol = None
    dart_2nd_summary = "DART 분기 시계열 부족 (단일 분기 추이 참조)"

    s3_df = (dart_ts or {}).get("sheet3") if isinstance(dart_ts, dict) else None
    if s3_df is None and isinstance(dart_ts, dict):
        s3_df = dart_ts.get("s3")
    if s3_df is not None and not s3_df.empty and "영업이익" in s3_df.columns:
        op_ser = pd.to_numeric(s3_df["영업이익"], errors="coerce")
        sal_ser = pd.to_numeric(s3_df["매출액"], errors="coerce") if "매출액" in s3_df.columns else pd.Series(dtype=float)
        valid_op = op_ser.dropna()
        if len(valid_op) >= 6:
            yoy_pts = []
            start_i = max(4, len(valid_op) - 4)
            for idx_i in range(start_i, len(valid_op)):
                cv = float(valid_op.iloc[idx_i])
                pv = float(valid_op.iloc[idx_i - 4])
                if pv > 0:
                    yoy_pts.append(((cv / pv) - 1.0) * 100.0)
            if len(yoy_pts) >= 2:
                op_yoy_prev = round(yoy_pts[-2], 1)
                op_yoy_curr_s3 = round(yoy_pts[-1], 1)
                op_yoy_accel_pctp = round(op_yoy_curr_s3 - op_yoy_prev, 1)

        if not sal_ser.empty:
            both = pd.DataFrame({"s": sal_ser, "o": op_ser}).dropna()
            both = both[both["s"] > 0]
            if len(both) >= 3:
                opm_s = (both["o"] / both["s"]) * 100.0
                if curr_opm_pct == 0.0:
                    curr_opm_pct = round(float(opm_s.iloc[-1]), 2)
                d1_curr = float(opm_s.iloc[-1] - opm_s.iloc[-2])
                d1_prev = float(opm_s.iloc[-2] - opm_s.iloc[-3])
                opm_d1_pctp = round(d1_curr, 2)
                opm_accel_pctp = round(d1_curr - d1_prev, 2)

            if len(both) >= 8:
                dol_samples = []
                for idx_i in range(max(4, len(both) - 8), len(both)):
                    cs, ps = float(both["s"].iloc[idx_i]), float(both["s"].iloc[idx_i - 4])
                    co, po = float(both["o"].iloc[idx_i]), float(both["o"].iloc[idx_i - 4])
                    if ps > 0 and po > 0:
                        sg = ((cs / ps) - 1.0) * 100.0
                        og = ((co / po) - 1.0) * 100.0
                        if abs(sg) >= 5.0:
                            ratio = og / sg
                            if 0.5 <= ratio <= 8.0:
                                dol_samples.append(ratio)
                if dol_samples:
                    emp_dol = round(max(1.0, min(6.0, float(np.median(dol_samples)))), 2)

        parts_2nd = []
        if op_yoy_accel_pctp is not None:
            parts_2nd.append(f"OP YoY 기울기 {op_yoy_prev:+.1f}%→{op_yoy_curr_s3:+.1f}% (Δ{op_yoy_accel_pctp:+.1f}%p)")
        if opm_accel_pctp is not None:
            parts_2nd.append(f"OPM 2차 가속도 {opm_accel_pctp:+.2f}%p (ΔOPM {opm_d1_pctp:+.2f}%p)")
        if parts_2nd:
            dart_2nd_summary = " / ".join(parts_2nd)

    # 2) Cost Structure (Fixed vs Variable Cost from DART Cost-by-Nature) & Operating Leverage (DOL)
    eff_fixed = None
    eff_var = None
    cm_pct = None
    dol = None
    dol_source = "미산출 (비용의 성격별 분류 주석 확인 필요)"

    if fixed_cost_ratio_pct is not None or var_cost_ratio_pct is not None:
        if fixed_cost_ratio_pct is not None and var_cost_ratio_pct is not None:
            eff_fixed = round(max(0.0, min(95.0, float(fixed_cost_ratio_pct))), 1)
            eff_var = round(max(0.0, min(98.0, float(var_cost_ratio_pct))), 1)
            cm_pct = round(max(1.0, 100.0 - eff_var), 1)
        elif fixed_cost_ratio_pct is not None:
            eff_fixed = round(max(0.0, min(95.0, float(fixed_cost_ratio_pct))), 1)
            cm_pct = round(min(98.0, max(eff_fixed, max(curr_opm_pct, 0.0) + eff_fixed)), 1)
            eff_var = round(max(0.0, 100.0 - cm_pct), 1)
        else:
            eff_var = round(max(0.0, min(98.0, float(var_cost_ratio_pct))), 1)
            cm_pct = round(max(1.0, 100.0 - eff_var), 1)
            eff_fixed = round(max(0.0, cm_pct - max(curr_opm_pct, 0.0)), 1)

        if curr_opm_pct <= 0.0 and eff_fixed >= 20.0:
            dol = 5.0
        else:
            dol = round(max(1.0, min(8.0, cm_pct / max(curr_opm_pct, 3.0))), 2)
        dol_source = "DART 비용의 성격별 분류 정량 산출"
    elif emp_dol is not None:
        dol = emp_dol
        dol_source = "DART 분기 시계열 실측 회귀 추정"

    is_high_fixed_cost = bool((eff_fixed is not None and eff_fixed >= 25.0) or (dol is not None and dol >= 2.5))

    # [NEW v5.3] Cross-check Theoretical DOL vs Empirical Regression DOL & Variable-Cost Direction Consistency
    dol_divergence_warn = bool(
        dol is not None
        and emp_dol is not None
        and str(dol_source).startswith("DART 비용의 성격별")
        and float(dol) >= 2.0
        and float(emp_dol) <= 1.25
        and (float(dol) - float(emp_dol)) >= 0.8
    )
    dol_divergence_note = (
        f"⚠️ 이론 DOL({dol:.2f}배) vs DART 시계열 실측 회귀 DOL({emp_dol:.2f}배) 괴리 — "
        f"조립 인건비 준변동비화·변동비율 상승 상쇄 여부 교차 점검 필수"
        if dol_divergence_warn
        else ""
    )
    prev_var_clean = (
        round(max(0.0, min(98.0, float(prev_var_cost_ratio_pct))), 1)
        if prev_var_cost_ratio_pct is not None
        else None
    )
    var_cost_delta_pctp = (
        round(eff_var - prev_var_clean, 2)
        if (eff_var is not None and prev_var_clean is not None)
        else None
    )
    var_cost_trend_contradiction = bool(
        var_cost_delta_pctp is not None
        and (
            (var_cost_delta_pctp >= 2.0 and var_tr in ("flat", "down"))
            or (var_cost_delta_pctp <= -2.0 and var_tr in ("flat", "up"))
        )
    )
    var_cost_contradiction_note = (
        f"🚨 [변동비 방향 불일치 경보]: 전기 대비 변동비율 {prev_var_clean:.1f}%→{eff_var:.1f}%"
        f"({var_cost_delta_pctp:+.1f}%p) 변동에도 --var-cost-trend='{var_tr}' 입력됨 — 서술·플래그 교정 필수"
        if var_cost_trend_contradiction
        else ""
    )

    default_drivers = {
        "A": "연속공정/장치 고정비 레버리지 · 공장 가동률 · 원재료/변동비율 스프레드",
        "B": "수주잔고(B/B)·리드타임 · 고마진 제품 믹스 · 외주/원가율 추이",
        "B2": "신규 칩 테이프아웃·R&D 소켓 믹스 · 초미세 피치 ASP · 가동률/원가율 추이",
        "C": "고정 인건비/트래픽 레버리지 · ARPU/테이크레이트 · 변동 마케팅비율",
        "D": "수출/채널 ASP 믹스 · 원재료/OEM 변동원가 · 마케팅 고정비 레버리지",
        "E": "위탁매매(거래대금)·IB/WM 수수료 · 운용/이자손익(NIM) · PF/대체투자 충당금 및 자본비율(NCR/BIS/K-ICS)",
        "F": "주력 의약품/수액/CMO 매출·가동률 · 약가/보험급여 정책 · 경상 R&D 비용률(자산화 비중 점검)",
    }
    core_driver_desc = (bm_core_driver or "").strip() or default_drivers.get(sec_t, default_drivers["A"])

    # 3) Raw Forward OP Slope Grade Synthesis
    has_explicit_inputs = any(
        x is not None for x in (exp_slope, util_tr, var_tr)
    )
    if exp_slope is not None:
        raw_grade = exp_slope
        input_mode = "explicit_op_slope"
        if ev_tier is None:
            ev_tier = "high"
    elif util_tr is not None or var_tr is not None:
        input_mode = "quant_driver_synthesis"
        if ev_tier is None:
            ev_tier = "high"
        sig_score = 0
        # [v5.2.3 KR-DOL] 고정비 고감도 가산점(+3/-3)은 폐지하고 ±2로 통일 — DOL 크기는 아래 연속 배율(dol_scale)로 1회만 반영
        if util_tr == "up":
            sig_score += 2
        elif util_tr == "down":
            sig_score -= 2
        if var_tr == "down":
            sig_score += 2
        elif var_tr == "up":
            sig_score -= 2
        if (capa_expand or asp_up) and sig_score >= 0:
            sig_score += 1

        if sig_score >= 4:
            raw_grade = "strong_accel"
        elif sig_score >= 2:
            raw_grade = "accel"
        elif sig_score <= -4:
            raw_grade = "contraction"
        elif sig_score <= -2:
            raw_grade = "decel"
        else:
            raw_grade = "neutral"
    else:
        input_mode = "auto_dart_2nd_deriv"
        if ev_tier is None:
            ev_tier = "auto"
        if is_type_b:
            if op_yoy is not None and op_yoy <= -25.0 and (qoq_op is not None and qoq_op <= -15.0):
                raw_grade = "contraction"
            elif op_yoy is not None and op_yoy <= -25.0:
                raw_grade = "decel"
            else:
                raw_grade = "neutral"
        elif op_yoy is not None and op_yoy <= -25.0 and (qoq_op is not None and qoq_op <= -15.0):
            raw_grade = "contraction"
        elif op_yoy is not None and op_yoy <= -25.0:
            raw_grade = "decel"
        elif (
            op_yoy_accel_pctp is not None
            and op_yoy_accel_pctp <= -30.0
            and qoq_op is not None
            and qoq_op <= -10.0
        ):
            raw_grade = "decel"
        elif op_yoy is not None and op_yoy >= 20.0 and (qoq_op is None or qoq_op >= 0.0):
            high_lev_ramp = bool(qoq_op is not None and qoq_op >= 30.0 and (util_pct == 0.0 or util_pct < 85.0))
            if (curr_roe is None or curr_roe >= 12.0) or high_lev_ramp:
                if op_yoy_accel_pctp is not None and op_yoy_accel_pctp <= -35.0:
                    raw_grade = "neutral"
                else:
                    raw_grade = "accel"
            else:
                raw_grade = "neutral"
        else:
            raw_grade = "neutral"

    grade_mult_map = {
        "strong_accel": (1.12, 1.15),
        "accel": (1.06, 1.08),
        "neutral": (1.00, 1.00),
        "decel": (0.94, 0.92),
        "contraction": (0.88, 0.85),
    }
    raw_base, raw_bull = grade_mult_map[raw_grade]
    eff_base, eff_bull = raw_base, raw_bull

    guardrail_notes = []

    # [NEW v5.2.3 KR-DOL] DOL 크기 연속 배율 (한국 주식시장 실측 보정)
    #  - 적용 범위: quant_driver_synthesis(가동률·변동비 추이 입력) 모드 한정.
    #    auto(DART 실측 OP 기울기)는 이미 레버리지가 실현 이익에 내재, explicit(--op-slope)은 사람이 레버리지 감안 판단 → 이중 반영 차단.
    #  - 기준 DOL 2.5(국내 상장사 고고정비 경계 `is_high_fixed_cost` DOL≥2.5x와 100% 일치 — 표 내 모순 차단):
    #      • DOL < 2.5 (유통·고마진 소모품·표준 제조): 1.0 - 0.4 * min(1, (2.5 - DOL)/1.5)  → DOL 1.0=0.60x ~ 2.5=1.00x
    #      • DOL ≥ 2.5 (장치·OSAT·소부장 고고정비):     1.0 + 0.4 * min(1, (DOL - 2.5)/3.5)  → DOL 2.5=1.00x ~ 6.0+=1.40x
    #  - DART TTM 실측 회귀 DOL: 원/달러 환율·ASP 변동이 매출에 섞여 DOL이 부풀려지는 한국 수출 제조업 특성 → 편차 50% 반영 + 상방 1.2 캡.
    #  - 현 OPM < 5%(손익분기 근처): DOL 수식이 수학적으로 발산하는 구간 → 상방 증폭 금지(하방 역레버리지 증폭은 유지, 비대칭 보수).
    dol_scale = 1.0
    dol_scale_note = "미적용 (가동률·변동비 추이 입력 모드 아님 또는 DOL 미산출 → ×1.00)"
    if input_mode == "quant_driver_synthesis" and dol is not None and raw_base != 1.0:
        dol_ref = 2.5
        d_val = float(dol)
        if d_val >= dol_ref:
            s_raw = 1.0 + 0.4 * min(1.0, (d_val - dol_ref) / 3.5)
        else:
            s_raw = 1.0 - 0.4 * min(1.0, (dol_ref - d_val) / 1.5)
        s_eff = max(0.6, min(1.4, s_raw))
        caps = []
        if str(dol_source).startswith("DART 분기 시계열"):
            s_eff = 1.0 + (s_eff - 1.0) * 0.5
            if raw_base > 1.0:
                s_eff = min(s_eff, 1.2)
            caps.append("TTM 실측 DOL(환율·ASP 혼입) 50% 반영")
        if raw_base > 1.0 and curr_opm_pct < 5.0 and s_eff > 1.0:
            s_eff = 1.0
            caps.append(f"OPM {curr_opm_pct:.1f}%<5% 손익분기 구간 상방 증폭 금지")
        dol_scale = round(s_eff, 4)
        eff_base = round(1.0 + (raw_base - 1.0) * dol_scale, 4)
        eff_bull = round(1.0 + (raw_bull - 1.0) * dol_scale, 4)
        dol_scale_note = (
            f"DOL {d_val:.2f}배 (기준 {dol_ref:.1f}배) ➔ 배율 ×{dol_scale:.2f}"
            + (f" ({' · '.join(caps)})" if caps else "")
            + f" ➔ 원계수 ×{raw_base:.2f}/×{raw_bull:.2f} → ×{eff_base:.4f}/×{eff_bull:.4f}"
        )
    ceiling_guard_triggered = False
    priced_in_guard_triggered = False
    evidence_guard_triggered = False
    dart_divergence_warn = False

    # 4) 3-Layer Korean Anti-Peak-Out Guardrails (Asymmetric: strictly caps upside, preserves downside warnings!)
    # Guardrail 1: Physical Capacity Ceiling Gate (Type A/B Mfg with util >= 92% & no confirmed Capa expansion / ASP hike)
    if is_mfg_precision and util_pct >= 92.0 and (not capa_expand) and (not asp_up):
        if eff_base > 1.0:
            ceiling_guard_triggered = True
            if qoq_op is not None and qoq_op <= 0.0:
                eff_base, eff_bull = 0.94, 0.92
                guardrail_notes.append(
                    f"🚨[천장 가드 발동] 가동률 {util_pct:.1f}%≥92%(무증설·무ASP인상) + QoQ({qoq_op:+.1f}%) 둔화 ➔ 감속(×0.94/×0.92) 강등"
                )
            else:
                eff_base, eff_bull = 1.00, 1.00
                guardrail_notes.append(
                    f"⚠️[천장 가드 발동] 가동률 {util_pct:.1f}%≥92%(무증설·무ASP인상) ➔ 추가 고정비 레버리지 여력 소멸로 상방 할증 차단(×1.00)"
                )
        elif (
            input_mode == "auto_dart_2nd_deriv"
            and eff_base == 1.0
            and qoq_op is not None
            and qoq_op <= -5.0
            and op_yoy is not None
            and op_yoy >= 15.0
        ):
            ceiling_guard_triggered = True
            eff_base, eff_bull = 0.94, 0.92
            guardrail_notes.append(
                f"🚨[풀가동 피크아웃 자동감지] 가동률 {util_pct:.1f}%≥92%(무증설) + 후행 YoY({op_yoy:+.1f}%) 대비 QoQ({qoq_op:+.1f}%) 꺾임 ➔ 감속(×0.94/×0.92)"
            )

    # Guardrail 2: Priced-In Overheating Gate (prevents Market Priced-In + Model Boost double counting)
    w_mfi14 = float(ts.get("w_mfi14", 50.0))
    w_mfi12max = float(ts.get("w_mfi14_12w_max", 50.0))
    ev_hot = (ev_implied_g is not None) and (float(ev_implied_g) > 15.0)
    pbr_hot = (
        curr_pbr is not None
        and curr_pbr > 0
        and pbr_p90 is not None
        and pbr_p90 > 0
        and float(curr_pbr) >= float(pbr_p90) * 0.95
    )
    mfi_hot = (w_mfi14 >= 80.0) or (w_mfi12max >= 80.0 and w_mfi14 < 80.0)
    hot_reasons = []
    if ev_hot:
        hot_reasons.append(f"역DCF EV {float(ev_implied_g):+.1f}%>+15%")
    if pbr_hot:
        hot_reasons.append(f"PBR {float(curr_pbr):.2f}x≥3Yp90×0.95")
    if mfi_hot:
        hot_reasons.append(f"주봉MFI 과열/피크아웃({w_mfi14:.1f}/최고{w_mfi12max:.1f})")

    if eff_base > 1.0 and hot_reasons:
        priced_in_guard_triggered = True
        if len(hot_reasons) >= 2:
            eff_base, eff_bull = 1.00, 1.00
            guardrail_notes.append(
                f"🚨[선반영 과열 2중 차단] {', '.join(hot_reasons)} ➔ 주가 선반영 완료로 상방 기울기 할증 전액 차단(×1.00)"
            )
        else:
            eff_base = round(1.0 + (eff_base - 1.0) * 0.5, 4)
            eff_bull = round(1.0 + (eff_bull - 1.0) * 0.5, 4)
            guardrail_notes.append(
                f"⚠️[선반영 과열 경계] {hot_reasons[0]} ➔ 이중 가산 방지를 위해 상방 기울기 할증 50% 축소(×{eff_base:.4f})"
            )

    # Guardrail 3: Evidence Reliability Tier & Live DART Divergence Guard
    if ev_tier == "low":
        evidence_guard_triggered = True
        if eff_base > 1.0:
            eff_base, eff_bull = 1.00, 1.00
            guardrail_notes.append("🛡️[신뢰도 Low 차단] DART 실측·복수 리포트 근거 미흡 ➔ 상방 할증 강제 중립(×1.00)")
        elif eff_base < 1.0:
            eff_base = round(1.0 + (eff_base - 1.0) * 0.5, 4)
            eff_bull = round(1.0 + (eff_bull - 1.0) * 0.5, 4)
            guardrail_notes.append(f"🛡️[신뢰도 Low 완화] 근거 미흡으로 하방 할인 50% 완화(×{eff_base:.4f})")
    elif ev_tier == "medium" and eff_base > 1.0:
        evidence_guard_triggered = True
        eff_base = round(1.0 + (eff_base - 1.0) * 0.5, 4)
        eff_bull = round(1.0 + (eff_bull - 1.0) * 0.5, 4)
        guardrail_notes.append(f"🛡️[신뢰도 Medium 캡] 단일 리포트/일부 미확인 ➔ 상방 할증 50% 캡(×{eff_base:.4f})")

    if (
        eff_base > 1.0
        and qoq_op is not None
        and (
            qoq_op <= -30.0
            or (
                qoq_op <= -15.0
                and op_yoy_accel_pctp is not None
                and op_yoy_accel_pctp <= -20.0
            )
        )
    ):
        dart_divergence_warn = True
        eff_base = round(1.0 + (eff_base - 1.0) * 0.5, 4)
        eff_bull = round(1.0 + (eff_bull - 1.0) * 0.5, 4)
        accel_note = (
            f"·YoY가속도({op_yoy_accel_pctp:+.1f}%p)"
            if (op_yoy_accel_pctp is not None and op_yoy_accel_pctp <= -20.0)
            else ""
        )
        guardrail_notes.append(
            f"⚠️[DART 실측 괴리 경보] 선행 가속 전망 vs 직전분기 QoQ({qoq_op:+.1f}%){accel_note} 급감 ➔ 상방 할증 50% 축소"
        )

    # Guardrail 4: Existing Gate Harmonization (Type B / Peak Trap / S-Curve Sell / Double-Penalty Prevention)
    if is_type_b and eff_base > 1.0:
        eff_base, eff_bull = 1.00, 1.00
        guardrail_notes.append("🚫[유형 B 가치함정 차단] 상방 기울기 할증 원천 차단(×1.00)")
    elif is_peak_trap and eff_base > 1.0:
        eff_base, eff_bull = 1.00, 1.00
        guardrail_notes.append("🚨[Step 3.0 사이클 피크 함정 연동] 상방 기울기 할증 강제 차단(×1.00)")
    elif sc_sell_triggered and eff_base > 1.0:
        eff_base, eff_bull = 1.00, 1.00
        guardrail_notes.append("🚨[Step 1.2 S-Curve 매도 시그널 연동] 상방 기울기 할증 자동 중립화(×1.00)")

    if sc_sell_triggered and s12.get("slope_decel") and eff_base < 1.0:
        eff_base = round(1.0 + (eff_base - 1.0) * 0.5, 4)
        eff_bull = round(1.0 + (eff_bull - 1.0) * 0.5, 4)
        guardrail_notes.append(
            f"⚖️[이중 할인 완화] Step 1.2 slope_decel과 중복 할인 방지를 위해 Step 1.3 추가 할인 50% 완화(×{eff_base:.4f})"
        )

    eff_base = round(max(0.88, min(1.12, eff_base)), 4)
    eff_bull = round(max(0.85, min(1.15, eff_bull)), 4)

    if eff_base >= 1.09:
        final_grade, final_label = "strong_accel", "🚀 초가속 (고정비 레버리지 폭발)"
    elif eff_base > 1.005:
        final_grade, final_label = "accel", "📈 가속 (OP 기울기 확대)"
    elif eff_base >= 0.995:
        final_grade, final_label = "neutral", "⚖️ 유지·중립 (선형/가드레일 캡)"
    elif eff_base >= 0.91:
        final_grade, final_label = "decel", "📉 둔화·감속 (기울기 완만화 · Track 2 차단)"
    else:
        final_grade, final_label = "contraction", "🚨 역성장·역레버리지 (고정비 부담 전이 · Track 2 차단)"

    if dol_divergence_note:
        guardrail_notes.append(dol_divergence_note)
    if var_cost_contradiction_note:
        guardrail_notes.append(var_cost_contradiction_note)

    op_slope_decel_warn = bool(eff_base < 0.995)
    guardrail_summary = " / ".join(guardrail_notes) if guardrail_notes else "🟢 3중 안티-피크아웃 가드레일 정상 통과"
    summary_reason = (
        f"[{final_label} | 모드:{input_mode} | 신뢰도:{ev_tier}] "
        f"Base ×{eff_base:.4f} / Bull ×{eff_bull:.4f} — {guardrail_summary}"
    )

    cost_str = (
        f"고정비율 {eff_fixed:.1f}% / 변동비율 {eff_var:.1f}% / 공헌이익률 {cm_pct:.1f}% ➔ 이론 DOL {dol:.2f}배"
        if (eff_fixed is not None and eff_var is not None and dol is not None)
        else (f"DART 시계열 실측 DOL {dol:.2f}배 (비용의 성격별 분류 주석 미입력)" if dol is not None else "비용구조 미입력 (DART 비용의 성격별 분류 주석 확인 권장)")
    )
    trend_str = (
        f"가동률/볼륨 추세: {util_tr or '미입력'} | 변동비율 추세: {var_tr or '미입력'} | "
        f"신규증설: {'✅확정' if capa_expand else '없음'} | ASP인상: {'✅확정' if asp_up else '없음'}"
    )

    print(f"    - [업종 모드]: Type {sec_t} ({sector_mode_label}) | 현 OPM {curr_opm_pct:.1f}% | 가동률 {util_pct:.1f}%")
    print(f"    - [BM 영업이익 핵심인자]: {core_driver_desc}")
    print(f"    - [비용구조 & 영업레버리지(DOL)]: {cost_str} [{dol_source}]")
    print(f"    - [핵심인자 추세 & DART 2차 도함수]: {trend_str}")
    print(f"      • DART 실측 가속도: {dart_2nd_summary}")
    print(f"    - [3중 안티-피크아웃 가드레일]: {guardrail_summary}")
    print(
        f"    - 🎯 [🚀 대안 A 단독 반영 계수 (🛡️ 대안 B 미변경)]: "
        f"{final_label} ➔ Base ×{eff_base:.4f} ({(eff_base-1)*100:+.1f}%) / Bull ×{eff_bull:.4f} ({(eff_bull-1)*100:+.1f}%)"
    )

    return {
        "sector_type": sec_t,
        "sector_mode_label": sector_mode_label,
        "is_mfg_precision_mode": is_mfg_precision,
        "input_mode": input_mode,
        "has_explicit_inputs": has_explicit_inputs,
        "bm_core_driver": core_driver_desc,
        "fixed_cost_ratio_pct": eff_fixed,
        "var_cost_ratio_pct": eff_var,
        "prev_var_cost_ratio_pct": prev_var_clean,
        "var_cost_delta_pctp": var_cost_delta_pctp,
        "var_cost_trend_contradiction": var_cost_trend_contradiction,
        "var_cost_contradiction_note": var_cost_contradiction_note,
        "contribution_margin_pct": cm_pct,
        "dol": dol,
        "empirical_dol": emp_dol,
        "dol_divergence_warn": dol_divergence_warn,
        "dol_divergence_note": dol_divergence_note,
        "dol_source": dol_source,
        "is_high_fixed_cost": is_high_fixed_cost,
        "dol_scale": dol_scale,
        "dol_scale_note": dol_scale_note,
        "curr_opm_pct": curr_opm_pct,
        "capa_util_pct": util_pct,
        "util_trend": util_tr,
        "var_cost_trend": var_tr,
        "capa_expand": bool(capa_expand),
        "asp_up": bool(asp_up),
        "op_yoy_prev_pct": op_yoy_prev,
        "op_yoy_curr_pct": op_yoy_curr_s3,
        "op_yoy_accel_pctp": op_yoy_accel_pctp,
        "opm_d1_pctp": opm_d1_pctp,
        "opm_accel_pctp": opm_accel_pctp,
        "dart_2nd_summary": dart_2nd_summary,
        "raw_grade": raw_grade,
        "final_grade": final_grade,
        "final_label": final_label,
        "slope_evidence": ev_tier,
        "ceiling_guard_triggered": ceiling_guard_triggered,
        "priced_in_guard_triggered": priced_in_guard_triggered,
        "evidence_guard_triggered": evidence_guard_triggered,
        "dart_divergence_warn": dart_divergence_warn,
        "guardrail_notes": guardrail_notes,
        "guardrail_summary": guardrail_summary,
        "op_slope_base_mult": eff_base,
        "op_slope_bull_mult": eff_bull,
        "op_slope_decel_warn": op_slope_decel_warn,
        "summary_reason": summary_reason,
    }


# ==============================================================================
# [NEW v5.4.1 Step 1.3-B] Explicit Opt-In Semiconductor Fab 6-Stage CAPEX Cycle
# - Strictly OFF by default (`semi_capex_enabled=False`): 0 file reads, 0 SSOT impact.
# - Model A exclusive: Model B (Base/Bull/Bear) & non-Track2 SOP Buy1~3/HardStop1 are 100% immutable.
# ==============================================================================
SEMI_CAPEX_REPORT_DIRS = [
    BUFFETT_FAB_CAPEX_DIR,
    KC_FAB_CAPEX_DIR,
]
SEMI_CAPEX_PARSE_CALLS = 0


def _semi_capex_file_sort_key(path):
    """
    Ranks candidate Fab CAPEX master reports by:
      1) Effective date (YYYYMMDD from filename if present, else file mtime date)
      2) Version tuple from filename (e.g., ver.4 -> (4, 0), v3.2 -> (3, 2))
      3) Format preference (.html over .md)
      4) Exact modification timestamp (mtime)
      5) Path tiebreaker
    Ensures newly updated reports in `E:\\antigravity-work\\buffett\\참고자료\\팹건설` are always selected
    whether updated by version bump (`ver.4`), date suffix (`2027.01.15` / `270115`), or newer file save.
    """
    fn = os.path.basename(path)
    mtime = os.path.getmtime(path)
    mtime_date = int(datetime.fromtimestamp(mtime).strftime("%Y%m%d"))

    # Extract explicit dates in filename (YYYY.MM.DD / YYYY-MM-DD / YYYYMMDD / YY.MM.DD / YYMMDD)
    fn_dates = []
    for m in re.finditer(r"(?<!\d)(20\d{2})[.\-_]?(\d{2})[.\-_]?(\d{2})(?!\d)", fn):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            fn_dates.append(y * 10000 + mo * 100 + d)
    if not fn_dates:
        for m in re.finditer(r"(?<!\d)(2[4-9]|3\d)[.\-_]?(\d{2})[.\-_]?(\d{2})(?!\d)", fn):
            y, mo, d = 2000 + int(m.group(1)), int(m.group(2)), int(m.group(3))
            if 1 <= mo <= 12 and 1 <= d <= 31:
                fn_dates.append(y * 10000 + mo * 100 + d)
    eff_date = max(fn_dates) if fn_dates else mtime_date

    # Extract version number (ver.3, ver.4, v5.1, etc.)
    vers = []
    for m in re.finditer(r"(?:ver\.?|v)\s*(\d+)(?:\.(\d+))?", fn, re.IGNORECASE):
        vers.append((int(m.group(1)), int(m.group(2) or 0)))
    ver_tuple = max(vers) if vers else (0, 0)

    is_html = 1 if fn.lower().endswith(".html") else 0
    return (eff_date, ver_tuple, is_html, mtime, fn)


def discover_semi_capex_master_report(explicit_path=None, search_dirs=None):
    """
    Locates the latest semiconductor fab-construction 6-stage CAPEX master report (.html/.md)
    across ALL candidate directories using date + version(ver.N) + .html preference + mtime.
    MUST ONLY be called when explicit opt-in (`semi_capex_enabled=True`) is active.
    """
    if explicit_path:
        ep = str(explicit_path).strip().strip('"').strip("'")
        return ep if os.path.isfile(ep) else None

    dirs = list(search_dirs) if search_dirs is not None else list(SEMI_CAPEX_REPORT_DIRS)
    all_preferred = []
    all_fallback = []
    for d in dirs:
        if not d or not os.path.isdir(d):
            continue
        for fn in os.listdir(d):
            low = fn.lower()
            if not (low.endswith(".html") or low.endswith(".md")):
                continue
            full_p = os.path.join(d, fn)
            if not os.path.isfile(full_p):
                continue
            if "반도체_팹건설_6단계_CAPEX_순환매_마스터보고서" in fn or ("팹건설" in fn and "capex" in low):
                all_preferred.append(full_p)
            else:
                all_fallback.append(full_p)
    cands = all_preferred or all_fallback
    if cands:
        cands.sort(key=_semi_capex_file_sort_key, reverse=True)
        return cands[0]
    return None


def _strip_html_text(raw_s):
    import html as _html
    s = re.sub(r"<[^>]+>", " ", str(raw_s or ""))
    s = _html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def _normalize_fab_stage(raw_stage):
    if not raw_stage:
        return None
    s = re.sub(r"\s+", " ", str(raw_stage)).strip()
    m = re.search(r"(Stage\s*[0-5](?:[-·/]\s*[A-Z0-5])*)", s, re.IGNORECASE)
    if m:
        tok = re.sub(r"\s+", " ", m.group(1)).strip()
        return re.sub(r"^stage", "Stage", tok, flags=re.IGNORECASE)
    return s[:40]


def _cell_matches_stock(cell_text, corp_name=None, stock_code=None):
    txt = str(cell_text or "").strip()
    if not txt:
        return False
    code_z = str(stock_code or "").strip().zfill(6) if stock_code else ""
    if code_z and len(code_z) == 6 and code_z.isdigit():
        if re.search(rf"(?<!\d){re.escape(code_z)}(?!\d)", txt):
            return True
    cname = str(corp_name or "").strip()
    if cname:
        # Match stock name at start or before '(' or as bold/standalone token; avoid matching note comparisons like "GST 대비"
        if re.match(rf"^(?:\*{{1,2}})?{re.escape(cname)}(?:\*{{1,2}})?(?:\s*\(|\s+NEW|\s+V4|\s*$)", txt, re.IGNORECASE):
            return True
    return False


_GANTT_STOCK_ALIASES = {
    "피에스케이홀딩스": ("피에스케이홀딩스", "PSK홀딩스"),
    "PSK홀딩스": ("피에스케이홀딩스", "PSK홀딩스"),
    "피에스케이": ("피에스케이",),
    "원익머트리얼즈": ("원익머트리얼즈", "원익머티리얼즈", "원익머티"),
    "원익머티리얼즈": ("원익머트리얼즈", "원익머티리얼즈", "원익머티"),
    "하나머티리얼즈": ("하나머티리얼즈", "하나머티"),
    "파크시스템스": ("파크시스템스", "파크"),
    "이오테크닉스": ("이오테크닉스", "이오"),
    "리노공업": ("리노공업", "리노"),
    "주성엔지니어링": ("주성엔지니어링", "주성"),
    "이엔에프테크놀로지": ("이엔에프테크놀로지", "이엔에프"),
    "GST": ("GST", "지에스티"),
    "지에스티": ("GST", "지에스티"),
    "ISC": ("ISC", "아이에스시"),
    "아이에스시": ("ISC", "아이에스시"),
    "티씨케이": ("티씨케이", "TCK"),
}

_GANTT_CERT_RANK = {"HI": 3, "MD": 2, "LO": 1, "NONE": 0}


def _extract_js_gantt_groups(html_txt):
    """Losslessly parses `const ganttGroups = [...]` from a master HTML report into Python dicts."""
    if not html_txt:
        return None
    m = re.search(r"(?:const|let|var)\s+ganttGroups\s*=\s*\[", html_txt)
    if not m:
        return None
    start = m.end() - 1
    depth = 0
    in_str = None
    esc = False
    end = -1
    n = len(html_txt)
    for i in range(start, n):
        ch = html_txt[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == in_str:
                in_str = None
        else:
            if ch in ('"', "'"):
                in_str = ch
            elif ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
    if end == -1:
        return None
    raw_arr = html_txt[start:end]
    tok_re = re.compile(r'("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|//[^\n]*|/\*.*?\*/)', re.DOTALL)
    parts = []
    last = 0
    for tm in tok_re.finditer(raw_arr):
        outside = raw_arr[last:tm.start()]
        outside = re.sub(r'(?<=[{,\s])([A-Za-z_][A-Za-z0-9_]*)\s*:', r'"\1":', outside)
        parts.append(outside)
        tok = tm.group(0)
        if tok.startswith("//") or tok.startswith("/*"):
            parts.append("")
        elif tok.startswith("'"):
            inner = tok[1:-1].replace('\\"', '"').replace('"', '\\"')
            parts.append(f'"{inner}"')
        else:
            parts.append(tok)
        last = tm.end()
    tail = re.sub(r'(?<=[{,\s])([A-Za-z_][A-Za-z0-9_]*)\s*:', r'"\1":', raw_arr[last:])
    parts.append(tail)
    json_str = re.sub(r",\s*([}\]])", r"\1", "".join(parts))
    try:
        parsed = json.loads(json_str)
        return parsed if isinstance(parsed, list) else None
    except Exception:
        return None


def _gantt_bar_matches_stock(bar, candidate_names, code_z=""):
    """Exact token match inside a gantt bar's `stocks` (or fallback `label`), skipping excluded segments."""
    if not isinstance(bar, dict):
        return False
    raw_stocks = str(bar.get("stocks") or "").strip()
    src_txt = raw_stocks if raw_stocks else str(bar.get("label") or "").strip()
    if not src_txt:
        return False
    active_segs = []
    for seg in src_txt.split("|"):
        s = seg.strip()
        if not s:
            continue
        if re.search(r"\[\s*(?:Tier\s*\d+\s*)?(?:제외|배제)\s*\]", s):
            continue
        if re.search(r"※[^)]*(?:제외|배제)", s):
            continue
        active_segs.append(s)
    hay = " | ".join(active_segs)
    if not hay:
        return False
    if code_z and len(code_z) == 6 and code_z.isdigit():
        if re.search(rf"(?<!\d){re.escape(code_z)}(?!\d)", hay):
            return True
    for nm in candidate_names:
        tok = str(nm or "").strip()
        if not tok:
            continue
        if re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(tok)}(?![가-힣A-Za-z0-9])", hay, re.IGNORECASE):
            return True
    return False


def _resolve_gantt_ref_date(today_str=None, html_txt=""):
    """Resolves reference date for `preBars`/`bars` active-window checks."""
    if today_str is not None and str(today_str).strip():
        ts = str(today_str).strip()
        if ts.lower() == "report":
            m_td = re.search(r'const\s+TODAY_STR\s*=\s*"(\d{4}-\d{2}-\d{2})"', html_txt or "")
            if m_td:
                return datetime.strptime(m_td.group(1), "%Y-%m-%d").date()
        else:
            norm = ts.replace(".", "-").replace("/", "-")[:10]
            try:
                return datetime.strptime(norm, "%Y-%m-%d").date()
            except ValueError:
                pass
    return datetime.now().date()


def _extract_canonical_name_from_cell(cell_text):
    txt = str(cell_text or "").strip()
    if not txt:
        return ""
    head = txt.split("(", 1)[0].strip()
    head = re.sub(r"\s+(?:NEW|V\d+신규|\*)+$", "", head, flags=re.IGNORECASE).strip()
    head = head.strip("*").strip()
    return head


def _build_gantt_candidate_names(corp_name=None, canonical_name=None):
    seeds = []
    for s in (corp_name, canonical_name):
        sc = str(s or "").strip()
        if sc and sc not in seeds:
            seeds.append(sc)
    out = []
    for s in seeds:
        if s not in out:
            out.append(s)
        for alias in _GANTT_STOCK_ALIASES.get(s, ()):
            if alias not in out:
                out.append(alias)
    return out


def get_semi_stage_proxy_guide(fab_stage):
    """Maps Semiconductor Fab Stage (0~5) to ultra-leading 1st-order proxy metrics."""
    s = str(fab_stage or "")
    digits = sorted({int(d) for d in re.findall(r"[0-5]", s)})
    guides = []
    added = set()
    for d in digits:
        if d in (1, 2) and "12" not in added:
            added.add("12")
            guides.append("Stage 1~2: 고객사 팹 클린룸 공정률 확정(HI) · 단일판매 수시공시 · 계약부채(선수금)")
        elif d == 3 and "3" not in added:
            added.add("3")
            guides.append("Stage 3: 단일판매 수시공시(PO) · 원재료/재공품 재고 선제 급증 · 고객사 WFE 확정")
        elif d == 4 and "4" not in added:
            added.add("4")
            guides.append("Stage 4: HBM4/1c 퀄 일정(HI) · 테스트장비 수시 PO · CoWoS/HBM 증설 가이던스")
        elif d == 5 and "5" not in added:
            added.add("5")
            guides.append("Stage 5: 확정 팹(HI) HVM 양산 개시(WSPM 램프업) D-1Q · 관세청 수출 · 원재료 선확보/선행 증설 (수주잔고 강요 금지)")
        elif d == 0 and "0" not in added:
            added.add("0")
            guides.append("Stage 0: IDM 메모리·파운드리 ASP/재고일수 · 연간 설비투자 집행 및 HBM LTA 확정")
    if not guides:
        return "Stage 미확인: --fab-stage 지정 후 Stage별 1차 초선행 프록시 점검"
    return " / ".join(guides)


def classify_semi_capex_mismatch_quadrant(
    phase,
    ev_valid,
    pre_lane_max_cert,
    gantt_parsed,
    sec2_res=None,
    is_peak_trap=False,
    cycle_peak_level_blocked=False,
    sc_sell_triggered=False,
):
    """Classifies 2x2 mismatch quadrant between upper pre-pricing lane and lagged DART reports."""
    s2 = sec2_res or {}
    op_yoy = s2.get("op_yoy_used")
    qoq_op = s2.get("qoq_op_pct")
    dart_strong = bool(
        (op_yoy is not None and float(op_yoy) >= 15.0)
        or (qoq_op is not None and float(qoq_op) >= 10.0)
    )
    macro_warn = (phase in ("decel", "peak_warn")) or bool(sc_sell_triggered)
    max_cert_u = str(pre_lane_max_cert or "NONE").upper()

    if macro_warn:
        upper_hi_on = False
    elif gantt_parsed or max_cert_u in ("HI", "MD", "LO"):
        upper_hi_on = (max_cert_u == "HI")
    else:
        upper_hi_on = (phase in ("expand", "pre_expand"))

    if upper_hi_on:
        if dart_strong or (phase == "expand" and ev_valid):
            return (
                "Q1",
                "🟢 Q1 (확증 확장기)",
                "상단 선반영 ON(HI) + DART 실적/수주 강세 ➔ 본대 진입 / 풀 반영(expand)",
            )
        return (
            "Q2",
            "⚡ Q2 (순수 선반영 초입 — 믹스매칭)",
            "상단 선반영 ON(HI) + DART 아직 횡보/미반영(45일 시차) ➔ Stage별 초선행 1차 프록시 검증 + pre_expand 절반 할증(+2%/+3%) + 현재가 ≤ 🛡️대안 B 시 20~30% 정찰 진입",
        )
    if dart_strong or bool(is_peak_trap) or bool(cycle_peak_level_blocked) or (phase == "peak_warn" and not s2):
        return (
            "Q3",
            "🚨 Q3 (호실적 피크 함정 — 믹스매칭)",
            "상단 선반영 OFF/공백(또는 거시 경고) + DART 호실적/고점 부근 ➔ 상방 차단·하향(decel/peak_warn) + Section 4 Track 2 돌파매수 차단",
        )
    return (
        "Q4",
        "⚪ Q4 (무촉매·침체기)",
        "상단 선반영 OFF + DART 부진 ➔ 추격 금지 · 🛡️대안 B 안전마진 구간 대기",
    )


def parse_semi_capex_master_report(report_path, corp_name=None, stock_code=None, today_str=None):
    """
    Parses the latest semiconductor 6-stage fab CAPEX master report (.html or .md) for a specific stock.
    Extracts: Stage(0~5), Tier grade & note, 2nd-cycle peak lead-time, Global mega-fab confirmed gates,
    6-stage sequential rotation rejection + macro pre-pricing warnings, and Section 8 dual-lane
    (`preBars` active/upcoming-90d & `bars` active) schedule status.
    """
    global SEMI_CAPEX_PARSE_CALLS
    SEMI_CAPEX_PARSE_CALLS += 1

    out = {
        "parsed": False,
        "report_path": report_path,
        "report_filename": os.path.basename(report_path) if report_path else None,
        "report_format": None,
        "matched_stock": False,
        "fab_stage": None,
        "fab_stage_detail": None,
        "pure_play_role": None,
        "tier_grade": None,
        "tier_note": None,
        "cycle2_peak_lead": None,
        "cycle2_peak_date": None,
        "cycle2_idm_lag": None,
        "cycle2_dart_peak": None,
        "cycle3_oos_summary": None,
        "mega_fab_gates": [],
        "rotation_rejection_summary": "",
        "macro_warnings": [],
        "gantt_parsed": False,
        "gantt_ref_date": None,
        "pre_lane_active": [],
        "pre_lane_max_cert": "NONE",
        "phys_lane_active": [],
    }
    if not report_path or not os.path.isfile(report_path):
        return out

    with open(report_path, "r", encoding="utf-8", errors="replace") as f:
        raw_txt = f.read()

    ext = os.path.splitext(report_path)[1].lower()
    out["report_format"] = "html" if ext in (".html", ".htm") else "md"

    if out["report_format"] == "html":
        matched_canonical_name = ""
        code_z = str(stock_code or "").strip().zfill(6) if stock_code else ""

        # 1) Hero / Multi-cycle 6-stage sequential rotation rejection summary
        m_rej = re.search(
            r"6단계\s*순차\s*순환매\s*가설\s*통계적\s*기각.*?(?=</li>|</div>)",
            raw_txt,
            re.DOTALL,
        )
        if m_rej:
            out["rotation_rejection_summary"] = _strip_html_text(m_rej.group(0))
        else:
            m_sp = re.search(r"Spearman[^<\n]{0,180}", raw_txt)
            if m_sp:
                out["rotation_rejection_summary"] = _strip_html_text(m_sp.group(0))

        def _extract_section(sec_id):
            m_s = re.search(
                rf'id="{re.escape(sec_id)}".*?(?=<div class="section"|<script|\Z)',
                raw_txt,
                re.DOTALL,
            )
            return m_s.group(0) if m_s else ""

        def _iter_table_rows(html_chunk):
            for tm in re.finditer(r"<table[^>]*>.*?</table>", html_chunk, re.DOTALL):
                tbl = tm.group(0)
                ths = [_strip_html_text(x) for x in re.findall(r"<th[^>]*>.*?</th>", tbl, re.DOTALL)]
                rows = []
                for trm in re.finditer(r"<tr[^>]*>.*?</tr>", tbl, re.DOTALL):
                    tds = [_strip_html_text(x) for x in re.findall(r"<td[^>]*>.*?</td>", trm.group(0), re.DOTALL)]
                    if tds:
                        rows.append(tds)
                yield ths, rows

        # 2) sec-master-table: Stage, Pure-Play, 2nd cycle peak & DART lead-time
        sec_master = _extract_section("sec-master-table")
        for _ths, rows in _iter_table_rows(sec_master):
            for tds in rows:
                if len(tds) >= 10 and _cell_matches_stock(tds[1], corp_name, stock_code):
                    out["matched_stock"] = True
                    if not matched_canonical_name:
                        matched_canonical_name = _extract_canonical_name_from_cell(tds[1])
                    out["fab_stage_detail"] = tds[0]
                    out["fab_stage"] = _normalize_fab_stage(tds[0])
                    out["pure_play_role"] = tds[2]
                    out["cycle2_peak_date"] = tds[6]
                    out["cycle2_dart_peak"] = tds[8]
                    out["cycle2_peak_lead"] = tds[9]
                    m_t = re.search(r"(Tier\s*[0-3]\s*[가-힣A-Za-z]*)", tds[1])
                    if m_t and not out["tier_grade"]:
                        out["tier_grade"] = m_t.group(1).strip()
                    break

        # 3) sec-gantt-table: IDM lag in 2nd cycle
        sec_gantt = _extract_section("sec-gantt-table")
        for _ths, rows in _iter_table_rows(sec_gantt):
            for tds in rows:
                if len(tds) >= 6 and _cell_matches_stock(tds[2], corp_name, stock_code):
                    out["matched_stock"] = True
                    if not matched_canonical_name:
                        matched_canonical_name = _extract_canonical_name_from_cell(tds[2])
                    if not out["fab_stage"]:
                        out["fab_stage"] = _normalize_fab_stage(tds[1])
                    out["cycle2_idm_lag"] = tds[5]
                    break

        # 4) sec-multi-cycle: 3rd cycle OOS & multi-cycle track
        sec_multi = _extract_section("sec-multi-cycle")
        for _ths, rows in _iter_table_rows(sec_multi):
            for tds in rows:
                if len(tds) >= 12 and _cell_matches_stock(tds[1], corp_name, stock_code):
                    out["matched_stock"] = True
                    if not matched_canonical_name:
                        matched_canonical_name = _extract_canonical_name_from_cell(tds[1])
                    if not out["fab_stage"]:
                        out["fab_stage"] = _normalize_fab_stage(tds[0])
                    out["cycle3_oos_summary"] = f"1차 {tds[3]} / 2차 {tds[6]} / 3차* {tds[9]} ({tds[11]})"
                    break

        # 5) sec-universe-upgrade: Ver.3 Tier grade & verification note
        sec_univ = _extract_section("sec-universe-upgrade")
        for ths, rows in _iter_table_rows(sec_univ):
            for tds in rows:
                if len(tds) >= 10 and _cell_matches_stock(tds[2], corp_name, stock_code):
                    out["matched_stock"] = True
                    if not matched_canonical_name:
                        matched_canonical_name = _extract_canonical_name_from_cell(tds[2])
                    out["tier_grade"] = tds[0]
                    if not out["fab_stage"]:
                        out["fab_stage"] = _normalize_fab_stage(tds[1])
                    out["tier_note"] = tds[9]
                    break
                elif len(tds) >= 5:
                    sub_match = None
                    if _cell_matches_stock(tds[1], corp_name, stock_code):
                        sub_match = tds[1]
                    else:
                        for part in re.split(r"[·/]", tds[1]):
                            if _cell_matches_stock(part.strip(), corp_name, stock_code):
                                sub_match = part.strip()
                                break
                    if sub_match:
                        out["matched_stock"] = True
                        if not matched_canonical_name:
                            matched_canonical_name = _extract_canonical_name_from_cell(sub_match)
                        if not out["tier_grade"]:
                            out["tier_grade"] = "신규 보완 병목주"
                        if not out["fab_stage"]:
                            out["fab_stage"] = _normalize_fab_stage(tds[0]) or tds[0]
                        if not out["tier_note"]:
                            out["tier_note"] = f"{tds[2]} | {tds[3]}"
                        break

        # 6) sec-macro-prepricing: Table 1 (6 macro warnings) & Table 2 (Global mega fab confirmed gates)
        sec_macro = _extract_section("sec-macro-prepricing")
        for ths, rows in _iter_table_rows(sec_macro):
            hdr_join = " ".join(ths)
            if "선행 변수" in hdr_join or "관찰 지표" in hdr_join:
                for tds in rows:
                    if len(tds) >= 4:
                        out["macro_warnings"].append(f"{tds[0]}: {tds[2][:120]} → {tds[3][:100]}")
            elif "메가 팹" in hdr_join or "가동" in hdr_join:
                for tds in rows:
                    if len(tds) >= 4:
                        out["mega_fab_gates"].append({
                            "hub": tds[0],
                            "status": tds[1][:130],
                            "target_ramp": tds[2],
                            "implication": tds[3][:110],
                        })

        # 7) Section 8 `ganttGroups` Dual-Lane (`preBars` & `bars`) auto-parsing
        gantt_groups = _extract_js_gantt_groups(raw_txt)
        ref_date = _resolve_gantt_ref_date(today_str, raw_txt)
        out["gantt_ref_date"] = ref_date.strftime("%Y-%m-%d")
        if isinstance(gantt_groups, list):
            out["gantt_parsed"] = True
            cand_names = _build_gantt_candidate_names(corp_name=corp_name, canonical_name=matched_canonical_name)
            for grp in gantt_groups:
                if not isinstance(grp, dict):
                    continue
                for row in grp.get("rows") or []:
                    if not isinstance(row, dict):
                        continue
                    fab_nm = str(row.get("fab") or "").strip()
                    for pb in row.get("preBars") or []:
                        if _gantt_bar_matches_stock(pb, cand_names, code_z):
                            out["matched_stock"] = True
                            s_str = str(pb.get("s") or "").strip()
                            e_str = str(pb.get("e") or "").strip()
                            try:
                                s_d = datetime.strptime(s_str, "%Y-%m-%d").date()
                                e_d = datetime.strptime(e_str, "%Y-%m-%d").date()
                            except ValueError:
                                continue
                            in_prog = (s_d <= ref_date <= e_d)
                            days_until = (s_d - ref_date).days
                            up_90 = (0 < days_until <= 90)
                            if in_prog or up_90:
                                out["pre_lane_active"].append({
                                    "fab": fab_nm,
                                    "s": s_str,
                                    "e": e_str,
                                    "targetSt": str(pb.get("targetSt") or "").strip(),
                                    "cert": str(pb.get("cert") or "LO").strip().upper(),
                                    "label": str(pb.get("label") or "").strip(),
                                    "targetGate": str(pb.get("targetGate") or "").strip(),
                                    "status": "in_progress" if in_prog else "upcoming_90d",
                                    "days_to_start": 0 if in_prog else days_until,
                                })
                    for b in row.get("bars") or []:
                        if _gantt_bar_matches_stock(b, cand_names, code_z):
                            out["matched_stock"] = True
                            s_str = str(b.get("s") or "").strip()
                            e_str = str(b.get("e") or "").strip()
                            try:
                                s_d = datetime.strptime(s_str, "%Y-%m-%d").date()
                                e_d = datetime.strptime(e_str, "%Y-%m-%d").date()
                            except ValueError:
                                continue
                            if s_d <= ref_date <= e_d:
                                out["phys_lane_active"].append({
                                    "fab": fab_nm,
                                    "s": s_str,
                                    "e": e_str,
                                    "st": str(b.get("st") or "").strip(),
                                    "cert": str(b.get("cert") or "LO").strip().upper(),
                                    "tag": str(b.get("tag") or "").strip(),
                                    "label": str(b.get("label") or "").strip(),
                                })
            if out["pre_lane_active"]:
                out["pre_lane_max_cert"] = max(
                    (pb.get("cert", "LO") for pb in out["pre_lane_active"]),
                    key=lambda c: _GANTT_CERT_RANK.get(c, 0),
                )
            if out["matched_stock"] and not out["fab_stage"]:
                infer_st = ""
                if out["phys_lane_active"]:
                    infer_st = str(out["phys_lane_active"][0].get("st") or "")
                elif out["pre_lane_active"]:
                    infer_st = str(out["pre_lane_active"][0].get("targetSt") or "")
                m_st = re.match(r"^S([0-5])$", infer_st, re.IGNORECASE)
                if m_st:
                    out["fab_stage"] = f"Stage {m_st.group(1)}"

        out["parsed"] = bool(out["matched_stock"] or out["mega_fab_gates"] or out["macro_warnings"] or out["gantt_parsed"])
        return out

    # Markdown (.md) master report parser
    lines = raw_txt.splitlines()
    in_sec0 = False
    for ln in lines:
        s = ln.strip()
        if re.match(r"^##\s*0\.", s):
            in_sec0 = True
            continue
        if in_sec0 and re.match(r"^##\s*[1-9]\.", s):
            in_sec0 = False
        if in_sec0 and re.match(r"^\d+\.\s+", s):
            clean_b = re.sub(r"\*\*|`", "", s)
            if "IC" in clean_b or "상관계수" in clean_b or "순차" in clean_b:
                out["rotation_rejection_summary"] = clean_b[:220]
            else:
                out["macro_warnings"].append(clean_b[:220])
        if s.startswith("|") and s.endswith("|"):
            cells = [re.sub(r"\*\*", "", c).strip() for c in s[1:-1].split("|")]
            if len(cells) >= 6:
                # Format A: | Stage | 종목명 (코드) | Pure-Play | ... | OPM | 스윙 |
                # Format B: | 구분 | Stage | 종목명 (코드) | ... | OPM | 스윙 |
                if _cell_matches_stock(cells[1], corp_name, stock_code):
                    out["matched_stock"] = True
                    out["fab_stage"] = _normalize_fab_stage(cells[0]) or cells[0]
                    out["pure_play_role"] = cells[2]
                    out["tier_note"] = f"MD 원장 기준: PBR {cells[6] if len(cells) > 6 else 'N/A'} · OPM {cells[7] if len(cells) > 7 else 'N/A'}"
                elif len(cells) >= 7 and _cell_matches_stock(cells[2], corp_name, stock_code):
                    out["matched_stock"] = True
                    out["tier_grade"] = cells[0]
                    out["fab_stage"] = _normalize_fab_stage(cells[1]) or cells[1]
                    out["tier_note"] = f"MD 원장 기준: PBR {cells[4]} · OPM {cells[5]} · 스윙 {cells[6]}"

    out["parsed"] = bool(out["matched_stock"] or out["macro_warnings"] or out["rotation_rejection_summary"])
    return out


def compute_step1_3b_semi_capex_cycle(
    stock_code,
    corp_name,
    semi_capex_enabled=False,
    fab_stage=None,
    capex_cycle_phase=None,
    capex_evidence=None,
    capex_report_path=None,
    step1_3_res=None,
    sec2_res=None,
    step1_2_res=None,
    tech_snap=None,
    ev_implied_g=None,
    curr_pbr=None,
    pbr_p90=None,
    is_peak_trap=False,
    sc_sell_triggered=False,
    cycle_peak_level_blocked=False,
    search_dirs=None,
    today_str=None,
):
    """
    [NEW v5.4.2 Step 1.3-B] Explicit Opt-In Semiconductor Fab 6-Stage CAPEX Cycle Engine.
    - Default OFF (`semi_capex_enabled=False`): immediately returns None with ZERO disk I/O.
    - Model A ONLY (`🚀 대안 A`): Model B (`🛡️ 대안 B`) and non-Track2 SOP Buy1~3 / Hard Stop 1 are 100% immutable.
    - 5-Phase Bidirectional:
        * `expand`: +4% Base / +6% Bull ONLY with valid `--capex-evidence` (No-Source-No-Boost).
        * `pre_expand`: +2% Base / +3% Bull (upper `preBars` ON + DART 45d lag) ONLY with BOTH valid
          `--capex-evidence` (Stage proxy) AND gate certainty guard (blocks `MD`/`LO`-only active `preBars` to ×1.00).
        * Both `expand`/`pre_expand` are subject to 3-Layer Anti-Peak-Out Guardrails AND Step 1.3 overlap
          absorption + combined ceiling (1.12x / 1.15x).
        * `neutral`: ×1.00 / ×1.00.
        * `decel`: -6% Base / -8% Bull (asymmetric, always applied) + neutralizes optimistic Step 1.3 + blocks Track 2.
        * `peak_warn`: -10% Base / -12% Bull (asymmetric, always applied) + neutralizes optimistic Step 1.3 + blocks Track 2.
    """
    if not semi_capex_enabled:
        return None

    phase_map = {
        "expand": "expand",
        "expansion": "expand",
        "확장": "expand",
        "초입": "expand",
        "pre_expand": "pre_expand",
        "pre-expand": "pre_expand",
        "preexpand": "pre_expand",
        "선반영": "pre_expand",
        "선반영초입": "pre_expand",
        "순수선반영": "pre_expand",
        "neutral": "neutral",
        "중립": "neutral",
        "과도기": "neutral",
        "decel": "decel",
        "deceleration": "decel",
        "감속": "decel",
        "둔화": "decel",
        "지연": "decel",
        "peak_warn": "peak_warn",
        "peak": "peak_warn",
        "피크": "peak_warn",
        "피크아웃": "peak_warn",
        "피크경고": "peak_warn",
    }
    raw_phase_key = str(capex_cycle_phase or "neutral").strip().lower()
    phase = phase_map.get(raw_phase_key, "neutral")

    resolved_report_path = discover_semi_capex_master_report(
        explicit_path=capex_report_path, search_dirs=search_dirs
    )
    parsed_meta = (
        parse_semi_capex_master_report(
            resolved_report_path, corp_name=corp_name, stock_code=stock_code, today_str=today_str
        )
        if resolved_report_path
        else {
            "parsed": False,
            "report_path": capex_report_path,
            "report_filename": os.path.basename(capex_report_path) if capex_report_path else None,
            "report_format": None,
            "matched_stock": False,
            "fab_stage": None,
            "fab_stage_detail": None,
            "pure_play_role": None,
            "tier_grade": None,
            "tier_note": None,
            "cycle2_peak_lead": None,
            "cycle2_peak_date": None,
            "cycle2_idm_lag": None,
            "cycle2_dart_peak": None,
            "cycle3_oos_summary": None,
            "mega_fab_gates": [],
            "rotation_rejection_summary": "",
            "macro_warnings": [],
            "gantt_parsed": False,
            "gantt_ref_date": None,
            "pre_lane_active": [],
            "pre_lane_max_cert": "NONE",
            "phys_lane_active": [],
        }
    )

    if fab_stage and str(fab_stage).strip():
        eff_stage = _normalize_fab_stage(fab_stage) or str(fab_stage).strip()
        stage_source = "cli_explicit"
    elif parsed_meta.get("fab_stage"):
        eff_stage = parsed_meta["fab_stage"]
        stage_source = "master_report"
    else:
        eff_stage = "미확인 (수동 --fab-stage 지정 권장)"
        stage_source = "unmatched"

    pre_lane_active = parsed_meta.get("pre_lane_active") or []
    pre_lane_max_cert = str(parsed_meta.get("pre_lane_max_cert") or "NONE").upper()
    phys_lane_active = parsed_meta.get("phys_lane_active") or []
    gantt_parsed = bool(parsed_meta.get("gantt_parsed"))

    ev_clean = str(capex_evidence).strip() if (isinstance(capex_evidence, str) and capex_evidence.strip()) else None
    ev_valid = is_valid_source_citation(ev_clean)

    guardrail_notes = []
    capex_decel_warn = False
    raw_base, raw_bull = 1.0, 1.0

    if phase == "expand":
        if ev_valid:
            raw_base, raw_bull = 1.04, 1.06
            source_status = "cited_evidence"
        else:
            raw_base, raw_bull = 1.00, 1.00
            source_status = "unsourced_blocked"
            guardrail_notes.append(
                "🚫[No-Source-No-Boost] `--capex-evidence`(DART 수주잔고·가동률·계약부채 출처) 미기재 ➔ 확장기 상방 할증 0% 차단(×1.00)"
            )
    elif phase == "pre_expand":
        if not ev_valid:
            raw_base, raw_bull = 1.00, 1.00
            source_status = "unsourced_blocked"
            guardrail_notes.append(
                "🚫[No-Source-No-Boost] `--capex-evidence`(Stage별 초선행 1차 프록시 출처) 미기재 ➔ pre_expand 상방 할증 0% 차단(×1.00)"
            )
        elif len(pre_lane_active) > 0 and pre_lane_max_cert in ("MD", "LO"):
            raw_base, raw_bull = 1.00, 1.00
            source_status = "cert_below_hi_blocked"
            guardrail_notes.append(
                f"🚫[관문 확신도 가드] 활성 상단 선반영 레인(preBars) 최고 확신도가 {pre_lane_max_cert}(계획/희망 · HI 확정 관문 없음) ➔ pre_expand 상방 할증 0% 차단(×1.00)"
            )
        else:
            raw_base, raw_bull = 1.02, 1.03
            source_status = "cited_evidence"
    elif phase == "decel":
        raw_base, raw_bull = 0.94, 0.92
        source_status = "asymmetric_decel"
        capex_decel_warn = True
        guardrail_notes.append(
            "📉[CAPEX 감속·지연 비대칭 할인] 🚀대안 A 하향(×0.94/×0.92) + Section 4 Track 2 돌파매수 즉시 차단 (🛡️대안 B 100% 불변)"
        )
    elif phase == "peak_warn":
        raw_base, raw_bull = 0.90, 0.88
        source_status = "asymmetric_peak_warn"
        capex_decel_warn = True
        guardrail_notes.append(
            "🚨[CAPEX 피크아웃 경고 비대칭 할인] 🚀대안 A 하향(×0.90/×0.88) + Section 4 Track 2 돌파매수 즉시 차단 (🛡️대안 B 100% 불변)"
        )
    else:
        raw_base, raw_bull = 1.00, 1.00
        source_status = "neutral"

    quad_code, quad_label, quad_guide = classify_semi_capex_mismatch_quadrant(
        phase=phase,
        ev_valid=ev_valid,
        pre_lane_max_cert=pre_lane_max_cert,
        gantt_parsed=gantt_parsed,
        sec2_res=sec2_res,
        is_peak_trap=is_peak_trap,
        cycle_peak_level_blocked=cycle_peak_level_blocked,
        sc_sell_triggered=sc_sell_triggered,
    )
    stage_proxy_guide = get_semi_stage_proxy_guide(eff_stage)

    eff_base, eff_bull = raw_base, raw_bull
    s2 = sec2_res or {}
    s13 = step1_3_res or {}
    ts = tech_snap or {}
    is_type_b = bool(s2.get("is_type_b", False))
    s13_decel = bool(s13.get("op_slope_decel_warn", False))
    s13_ceiling = bool(s13.get("ceiling_guard_triggered", False))

    # 3-Layer Anti-Peak-Out Guardrails on `expand` upside ONLY
    if eff_base > 1.0:
        if is_type_b:
            eff_base, eff_bull = 1.00, 1.00
            guardrail_notes.append("🚫[유형 B 가치함정 연동] CAPEX 확장 할증 차단(×1.00)")
        elif is_peak_trap:
            eff_base, eff_bull = 1.00, 1.00
            guardrail_notes.append("🚨[Step 3.0 사이클 피크 함정 연동] CAPEX 확장 할증 차단(×1.00)")
        elif sc_sell_triggered:
            eff_base, eff_bull = 1.00, 1.00
            guardrail_notes.append("🚨[Step 1.2 S-Curve 매도 시그널 연동] CAPEX 확장 할증 차단(×1.00)")
        elif s13_decel:
            eff_base, eff_bull = 1.00, 1.00
            guardrail_notes.append("📉[Step 1.3 OP 기울기 둔화 연동] CAPEX 확장 할증 차단(×1.00)")
        elif s13_ceiling:
            eff_base, eff_bull = 1.00, 1.00
            guardrail_notes.append("⚠️[물리적 Capa 천장 가드 연동] 가동률 92%+ 무증설 ➔ CAPEX 확장 할증 차단(×1.00)")

    if eff_base > 1.0:
        w_mfi14 = float(ts.get("w_mfi14", 50.0))
        w_mfi12max = float(ts.get("w_mfi14_12w_max", 50.0))
        ev_hot = (ev_implied_g is not None) and (float(ev_implied_g) > 15.0)
        pbr_hot = (
            curr_pbr is not None
            and curr_pbr > 0
            and pbr_p90 is not None
            and pbr_p90 > 0
            and float(curr_pbr) >= float(pbr_p90) * 0.95
        )
        mfi_hot = (w_mfi14 >= 80.0) or (w_mfi12max >= 80.0 and w_mfi14 < 80.0)
        hot_reasons = []
        if ev_hot:
            hot_reasons.append(f"역DCF EV {float(ev_implied_g):+.1f}%>+15%")
        if pbr_hot:
            hot_reasons.append(f"PBR {float(curr_pbr):.2f}x≥3Yp90×0.95")
        if mfi_hot:
            hot_reasons.append(f"주봉MFI 과열({w_mfi14:.1f}/최고{w_mfi12max:.1f})")

        if cycle_peak_level_blocked or len(hot_reasons) >= 2:
            eff_base, eff_bull = 1.00, 1.00
            reason_txt = ", ".join(hot_reasons) if hot_reasons else "5년 사이클 고점 부근 도달"
            guardrail_notes.append(f"🚨[고점 과열 2중 차단] {reason_txt} ➔ CAPEX 상방 할증 0% 차단(×1.00)")
        elif len(hot_reasons) == 1:
            eff_base = round(1.0 + (eff_base - 1.0) * 0.5, 4)
            eff_bull = round(1.0 + (eff_bull - 1.0) * 0.5, 4)
            guardrail_notes.append(
                f"⚠️[고점 과열 경계] {hot_reasons[0]} ➔ CAPEX 상방 할증 50% 축소(×{eff_base:.4f}/×{eff_bull:.4f})"
            )

    # Anti-double-counting & combined cap with Step 1.3 `op_slope_mult`
    s13_b = float(s13.get("op_slope_base_mult", 1.0))
    s13_u = float(s13.get("op_slope_bull_mult", 1.0))
    overlap_absorbed = False
    if eff_base > 1.0:
        if s13_b > 1.0:
            overlap_absorbed = True
            eff_base = round(1.0 + (eff_base - 1.0) * 0.5, 4)
            eff_bull = round(1.0 + (eff_bull - 1.0) * 0.5, 4)
            comb_b = round(min(1.12, s13_b * eff_base), 4)
            comb_u = round(min(1.15, s13_u * eff_bull), 4)
            eff_base = round(comb_b / s13_b, 4)
            eff_bull = round(comb_u / s13_u, 4)
            guardrail_notes.append(
                f"⚖️[Step 1.3 이중가산 흡수·통합캡] OP기울기(×{s13_b:.4f})와 중복 50% 흡수 + 통합상한(1.12/1.15) 적용 ➔ 통합 ×{comb_b:.4f}/×{comb_u:.4f}"
            )
        else:
            comb_b = round(min(1.12, s13_b * eff_base), 4)
            comb_u = round(min(1.15, s13_u * eff_bull), 4)
    elif eff_base < 1.0:
        if s13_b > 1.0:
            # Sector CAPEX deceleration/peak warning overrides optimistic lagging OP slope on Model A
            comb_b = eff_base
            comb_u = eff_bull
            guardrail_notes.append(
                f"🛡️[선행 감속 우선 적용] Step 1.3 상방(×{s13_b:.4f}) 중립화 후 CAPEX 하향(×{eff_base:.4f}/×{eff_bull:.4f}) 단독 적용"
            )
        elif s13_b < 1.0:
            overlap_absorbed = True
            eff_base = round(1.0 + (eff_base - 1.0) * 0.5, 4)
            eff_bull = round(1.0 + (eff_bull - 1.0) * 0.5, 4)
            comb_b = round(max(0.85, s13_b * eff_base), 4)
            comb_u = round(max(0.82, s13_u * eff_bull), 4)
            guardrail_notes.append(
                f"⚖️[하방 중복 할인 완화] Step 1.3 둔화(×{s13_b:.4f})와 중복 50% 완화 ➔ 통합 ×{comb_b:.4f}/×{comb_u:.4f}"
            )
        else:
            comb_b, comb_u = eff_base, eff_bull
    else:
        comb_b, comb_u = s13_b, s13_u

    phase_labels = {
        "expand": "🟢 확장·초입기 (expand)",
        "pre_expand": "⚡ 순수 선반영 초입 (pre_expand · 절반 할증)",
        "neutral": "⚪ 과도기·중립 (neutral)",
        "decel": "📉 감속·지연기 (decel · Track 2 차단)",
        "peak_warn": "🚨 피크아웃 경고 (peak_warn · Track 2 차단)",
    }
    guardrail_summary = " / ".join(guardrail_notes) if guardrail_notes else "🟢 정상 통과 (Step 1.3 통합 캡 & 대안 B 100% 불변)"

    print("\n======================================================================")
    print("🏭 [Step 1.3-B — 반도체 팹건설 6단계 CAPEX 사이클 연동 (옵트인 전용 · v5.4.2)]")
    print("======================================================================")
    print(f"    - [참조 마스터보고서]: {parsed_meta.get('report_filename') or '미발견 (CLI 옵션 단독 적용)'} (매칭: {'✅' if parsed_meta.get('matched_stock') else '미매칭'})")
    print(f"    - [팹 공정 Stage / Tier]: {eff_stage} ({stage_source}) | Tier: {parsed_meta.get('tier_grade') or 'N/A'}")
    print(f"    - [섹션 8 상단 선반영/하단 물리 Gate]: preBars {len(pre_lane_active)}건 (최고 확신도: {pre_lane_max_cert}) | 물리 bars {len(phys_lane_active)}건")
    print(f"    - [2×2 믹스매칭 사분면]: {quad_label} — {quad_guide}")
    print(f"    - [Stage별 초선행 프록시]: {stage_proxy_guide}")
    print(f"    - [CAPEX 국면 / 검증출처]: {phase_labels.get(phase, phase)} | 출처: {ev_clean or '미기재'}")
    print(f"    - [가드레일 & 이중가산 방지]: {guardrail_summary}")
    print(f"    - 🎯 [🚀 대안 A 단독 계수 (🛡️ 대안 B 100% 불변)]: CAPEX Base ×{eff_base:.4f} / Bull ×{eff_bull:.4f} ➔ Step 1.3 통합 Base ×{comb_b:.4f} / Bull ×{comb_u:.4f}")

    return {
        "semi_capex_enabled": True,
        "model_b_immutable": True,
        "fab_stage": eff_stage,
        "fab_stage_source": stage_source,
        "fab_stage_detail": parsed_meta.get("fab_stage_detail"),
        "pure_play_role": parsed_meta.get("pure_play_role"),
        "tier_grade": parsed_meta.get("tier_grade"),
        "tier_note": parsed_meta.get("tier_note"),
        "cycle2_peak_lead": parsed_meta.get("cycle2_peak_lead"),
        "cycle2_peak_date": parsed_meta.get("cycle2_peak_date"),
        "cycle2_idm_lag": parsed_meta.get("cycle2_idm_lag"),
        "cycle2_dart_peak": parsed_meta.get("cycle2_dart_peak"),
        "cycle3_oos_summary": parsed_meta.get("cycle3_oos_summary"),
        "mega_fab_gates": parsed_meta.get("mega_fab_gates") or [],
        "rotation_rejection_summary": parsed_meta.get("rotation_rejection_summary") or "",
        "macro_warnings": parsed_meta.get("macro_warnings") or [],
        "gantt_parsed": gantt_parsed,
        "gantt_ref_date": parsed_meta.get("gantt_ref_date"),
        "pre_lane_active": pre_lane_active,
        "pre_lane_max_cert": pre_lane_max_cert,
        "phys_lane_active": phys_lane_active,
        "mismatch_quadrant": quad_code,
        "mismatch_quadrant_label": quad_label,
        "mismatch_action_guide": quad_guide,
        "stage_proxy_guide": stage_proxy_guide,
        "report_path": parsed_meta.get("report_path"),
        "report_filename": parsed_meta.get("report_filename"),
        "report_parsed": bool(parsed_meta.get("parsed")),
        "matched_stock": bool(parsed_meta.get("matched_stock")),
        "capex_cycle_phase": phase,
        "capex_cycle_phase_label": phase_labels.get(phase, phase),
        "capex_evidence": ev_clean,
        "capex_evidence_valid": ev_valid,
        "capex_source_status": source_status,
        "capex_cycle_mult": eff_base,
        "capex_cycle_base_mult": eff_base,
        "capex_cycle_bull_mult": eff_bull,
        "capex_overlap_absorbed": overlap_absorbed,
        "combined_op_capex_base_mult": comb_b,
        "combined_op_capex_bull_mult": comb_u,
        "capex_decel_warn": capex_decel_warn,
        "capex_guardrail_notes": guardrail_notes,
        "capex_guardrail_summary": guardrail_summary,
    }


def compute_step1_8_k_market_shareholder_return(
    stock_code,
    bench,
    dart_ts,
    distb_shares,
    total_shares,
    payout_ratio=None,
    buyback_cliff=None,
    related_party_eok=None,
    governance_discount=0.0,
    tsr_pct=None,
    mezzanine_eok=0.0,
    mezzanine_pct=0.0,
    listed_parent_sales=None,
    gov_note=None,
):
    """
    [v4.3 / v5.0 #2] Step 1.8: 한국 시장 특수성(K-Market Specifics) & 주주환원 입체 스코어카드
    - ① 배당성향·총주주환원율(TSR) 및 한국 세법 '배당소득 분리과세(요건1 ≥40% / 요건2 ≥25%+배당증가)' 적격성 자동 판정
    - ② 자사주 보유 비율 vs 자사주 소각 완수 후 '주주환원 절벽(Buyback Cliff)' 리스크 감지
    - ③ 메자닌(CB/BW/RCPS) 미상환 잔액 및 잠재 희석 오버행 점검
    - ④ 오너 일가 비상장 개인회사 내부거래(터널링) vs 상장 모회사 정상 캡티브 유통 구분 및 승계/행동주의/계열사 보증 거버넌스 할인 정량화
    """
    print("\n======================================================================")
    print("🇰🇷 [Step 1.8 — 한국 시장 특수성 & 주주환원 입체 스코어카드 (v5.0)] 분리과세 · 환원절벽 · 메자닌 · 터널링 점검")
    print("======================================================================")

    code_str = str(stock_code).zfill(6) if stock_code else ""
    v_meta = VERIFIED_BOTTLENECK_AND_KGOV_DB.get(code_str, {})

    dps = float(bench.get("dps") or 0.0)
    eps = float(bench.get("eps") or 0.0)
    div_yield = float(bench.get("div_yield") or 0.0)
    calc_payout = round((dps / eps) * 100.0, 1) if (eps > 0 and dps > 0) else 0.0
    v_meta_payout = v_meta.get("payout_ratio_pct")
    payout_overridden = (
        payout_ratio is not None
        and (v_meta_payout is None or abs(float(payout_ratio) - float(v_meta_payout)) >= 0.5)
    )
    used_payout = float(payout_ratio if payout_ratio is not None else (v_meta_payout if v_meta_payout is not None else calc_payout))

    if tsr_pct is not None:
        used_tsr_pct = round(float(tsr_pct), 1)
    elif payout_overridden:
        # Preserve any verified buyback TSR delta if present, rather than freezing stale dividend-only TSR
        v_tsr = v_meta.get("tsr_pct")
        buyback_delta = max(0.0, float(v_tsr) - float(v_meta_payout)) if (v_tsr is not None and v_meta_payout is not None) else 0.0
        used_tsr_pct = round(used_payout + buyback_delta, 1)
    else:
        used_tsr_pct = float(v_meta.get("tsr_pct") if v_meta.get("tsr_pct") is not None else used_payout)

    t_sh = int(total_shares or 0)
    d_sh = int(distb_shares or 0)
    treasury_sh = max(0, t_sh - d_sh) if (t_sh > 0 and d_sh > 0) else 0
    treasury_ratio_pct = round((treasury_sh / t_sh) * 100.0, 2) if t_sh > 0 else 0.0

    is_cliff = bool(buyback_cliff if buyback_cliff is not None else v_meta.get("buyback_cliff_warn", False))
    rel_party_eok = float(related_party_eok if related_party_eok is not None else v_meta.get("related_party_eok", 0.0))

    # Avoid stale hardcoded percentage text from v_meta when CLI --payout-ratio updated the actual payout ratio
    if v_meta.get("tax_incentive_status") and not payout_overridden:
        tax_status = v_meta["tax_incentive_status"]
    elif used_payout >= 40.0:
        tax_status = f"👑 배당소득 분리과세 요건1 충족 (배당성향 {used_payout:.1f}% ≥ 40%)"
    elif used_payout >= 25.0:
        tax_status = f"✅ 배당소득 분리과세 요건2 적격권 (배당성향 {used_payout:.1f}% ≥ 25% — 3년 평균 대비 배당성장 확인)"
    else:
        tax_status = f"⚪ 배당소득 분리과세 미해당 (배당성향 {used_payout:.1f}% < 25%)"

    cliff_status = (
        "🚨 [주주환원 절벽(Cliff) 경보]: 다년도 자사주 소각 완수 후 현재 자기주식 0주(0.0%)! 신규 자사주 매입 신탁 미체결 시 총주주환원율 급락 위험 (Section 6 & Kill-Switch 필수 편입)"
        if is_cliff
        else (
            f"🟢 정상 (현재 자기주식 {treasury_sh:,}주 [{treasury_ratio_pct:.2f}%] 보유 — 소각 전환 여부 모니터링)"
            if treasury_sh > 0
            else "🟢 정상 (자기주식 0주 — 자사주 EB 발행/부당처분 오버행 위험 0%)"
        )
    )

    mezz_eok = float(mezzanine_eok or 0.0)
    mezz_pct = float(mezzanine_pct or 0.0)
    if mezz_pct >= 10.0:
        overhang_status = f"🚨 [메자닌 오버행 경보]: 잠재 희석 {mezz_pct:.1f}% ({mezz_eok:,.1f}억 원) — 리픽싱·전환 매물 압박 경계"
    elif mezz_pct >= 5.0 or mezz_eok > 0.0:
        overhang_status = f"⚠️ [메자닌 오버행 주의]: 잔액 {mezz_eok:,.1f}억 원 (희석 {mezz_pct:.1f}%)"
    else:
        overhang_status = "🟢 청정 (미상환 CB/BW/EB 잠재 희석 0%)"

    is_parent_channel = bool(listed_parent_sales if listed_parent_sales is not None else v_meta.get("is_listed_parent_sales", False))
    if is_parent_channel and rel_party_eok >= 30.0:
        tunneling_status = (
            f"🟢 정상 영업 유통 (상장 모회사·계열사 유통 채널 거래 약 {rel_party_eok:,.1f}억 원 — "
            f"오너 개인회사 사익편취 터널링 비해당, 할인 0%)"
        )
    elif rel_party_eok >= 30.0:
        tunneling_status = (
            f"⚠️ [오너 개인회사 내부거래 감시]: 특수관계자(오너 일가 개인회사 등) 연간 내부거래 약 {rel_party_eok:,.1f}억 원 — 일감 몰아주기(터널링) 확대 시 밸류에이션 할인 트리거 작동"
        )
    else:
        tunneling_status = f"🟢 양호 (유의미한 오너 개인회사 사익편취 내부거래 미감지 [{rel_party_eok:,.1f}억 원])"

    explicit_gov_discount_pct = None
    if governance_discount is not None and abs(float(governance_discount)) > 0:
        raw_gd = abs(float(governance_discount))
        explicit_gov_discount_pct = round(raw_gd * 100.0 if raw_gd <= 1.0 else raw_gd, 2)

    k_gov_note = (
        gov_note
        or v_meta.get("k_gov_note")
        or (
            f"계열사 거버넌스·지배구조 할인 -{explicit_gov_discount_pct:.1f}% 반영 (DART 주석 기준)"
            if explicit_gov_discount_pct
            else "DART 특수관계자 주석 및 메자닌(CB/BW) 리픽싱 잔액 0건 여부 확인 필수"
        )
    )
    v_meta_kgov = float(v_meta.get("kgov_mult", 1.00))
    if explicit_gov_discount_pct is not None:
        disc_r = explicit_gov_discount_pct / 100.0
        # Apply explicit discount relative to neutral (1.0) or bonus (>=1.0) so v_meta < 1.0 is never double-discounted
        anchor_mult = max(1.00, v_meta_kgov)
        base_kgov_mult = round(anchor_mult * (1.0 - disc_r), 4)
    else:
        base_kgov_mult = v_meta_kgov
        # [PATCH v5.1 Option A-2 #6] Only discount genuine owner-private tunneling (exclude listed parent/subsidiary distribution)
        auto_gov_pen = 0.0
        if not is_parent_channel:
            if rel_party_eok >= 500.0:
                auto_gov_pen += 0.04
            elif rel_party_eok >= 100.0:
                auto_gov_pen += 0.02
        if is_cliff:
            auto_gov_pen += 0.02
        if mezz_pct >= 10.0:
            auto_gov_pen += 0.03
        elif mezz_pct >= 5.0:
            auto_gov_pen += 0.015
        if auto_gov_pen > 0:
            base_kgov_mult = round(base_kgov_mult * (1.0 - auto_gov_pen), 4)

    print(f"    - [1] 배당성향 & 총주주환원율(TSR): 배당성향 {used_payout:.1f}% (배당수익률 {div_yield:.2f}%, DPS {dps:,.0f}원) | 총주주환원율(TSR) {used_tsr_pct:.1f}%")
    print(f"    - [2] 한국 배당소득 분리과세 판정: {tax_status}")
    print(f"    - [3] 자사주 소각 절벽(Cliff) & 메자닌 오버행: {cliff_status} | {overhang_status}")
    print(f"    - [4] 오너 개인회사 터널링(내부거래): {tunneling_status}")
    print(f"    - [5] 한국형 지배구조·승계·행동주의 종합: {k_gov_note} (K-거버넌스 가중치: ×{base_kgov_mult:.2f})")

    return {
        "payout_ratio_pct": used_payout,
        "tsr_pct": used_tsr_pct,
        "div_yield_pct": div_yield,
        "dps": dps,
        "treasury_shares": treasury_sh,
        "treasury_ratio_pct": treasury_ratio_pct,
        "tax_incentive_status": tax_status,
        "buyback_cliff_warn": is_cliff,
        "buyback_cliff_risk": is_cliff,
        "cliff_status": cliff_status,
        "mezzanine_eok": mezz_eok,
        "mezzanine_pct": mezz_pct,
        "overhang_status": overhang_status,
        "related_party_eok": rel_party_eok,
        "is_listed_parent_sales": is_parent_channel,
        "tunneling_status": tunneling_status,
        "k_gov_note": k_gov_note,
        "gov_discount_pct": explicit_gov_discount_pct,
        "kgov_mult": base_kgov_mult,
    }


def compute_step1_5_balance_sheet_sotp(
    curr_price,
    distb_shares,
    bench,
    dart_ts,
    non_op_assets_eok=None,
    net_debt_eok=0.0,
    non_op_haircut=0.30,
):
    """
    [NEW v4.2 #1] Step 1.5: 장부가(Book Value) 구성 해부 및 SOTP(본업 + 지분/비영업자산 - 순부채) 분리 평가 게이트
    - 비영업자산(지분, 투자부동산 등)이 장부가(지배주주지분) 또는 시가총액의 20%를 초과하면
      멀티플 적용 전에 반드시 '본업가치 + 비영업자산가치(안전할인 후) - 순차입금'으로 분해.
    - 동시에 본업 영업이익(Core Operating Profit)과 본업 투하자본수익률(Core ROIC/ROE)이 유지되는지 검증.
    """
    print("\n======================================================================")
    print("🏛️ [Step 1.5 — 장부가 해부 & SOTP 20% 게이트] 비영업자산 분리 & 본업 이익 유지력 진단")
    print("======================================================================")

    s3 = dart_ts.get("sheet3", pd.DataFrame())
    official_bps = bench.get("bps") or 0.0
    official_eps = bench.get("eps") or 0.0

    latest_sh = float(distb_shares or 0)
    if latest_sh <= 0 and not s3.empty and "현재주식수" in s3.columns:
        latest_sh = float(s3["현재주식수"].iloc[-1] or 0)

    mcap_eok = (curr_price * latest_sh / 100000000.0) if (curr_price > 0 and latest_sh > 0) else 0.0
    book_eq_eok = (official_bps * latest_sh / 100000000.0) if (official_bps > 0 and latest_sh > 0) else 0.0

    # Auto-detect non-operating assets from DART sheet3 if not passed via CLI
    detected_non_op_eok = 0.0
    op_inc_now_eok = 0.0
    op_inc_min_3y_eok = 0.0
    if not s3.empty:
        if "비영업자산" in s3.columns and pd.notna(s3["비영업자산"].iloc[-1]):
            detected_non_op_eok = float(s3["비영업자산"].iloc[-1]) / 100000000.0
        if book_eq_eok <= 0:
            eq_col = "지배자본" if ("지배자본" in s3.columns and s3["지배자본"].iloc[-1] > 0) else "자본총계"
            if eq_col in s3.columns and pd.notna(s3[eq_col].iloc[-1]):
                book_eq_eok = float(s3[eq_col].iloc[-1]) / 100000000.0
        if "영업이익" in s3.columns:
            valid_op = s3["영업이익"].dropna()
            if not valid_op.empty:
                op_inc_now_eok = float(valid_op.iloc[-1]) / 100000000.0
                op_inc_min_3y_eok = float(valid_op.tail(12).min()) / 100000000.0

    used_non_op_eok = float(non_op_assets_eok) if non_op_assets_eok is not None else detected_non_op_eok
    ratio_vs_book_pct = (used_non_op_eok / book_eq_eok * 100.0) if book_eq_eok > 0 else 0.0
    ratio_vs_mcap_pct = (used_non_op_eok / mcap_eok * 100.0) if mcap_eok > 0 else 0.0
    max_non_op_ratio = max(ratio_vs_book_pct, ratio_vs_mcap_pct)
    sotp_triggered = max_non_op_ratio >= 20.0

    recognized_non_op_eok = round(used_non_op_eok * (1.0 - non_op_haircut), 2)
    core_book_eq_eok = max(0.0, book_eq_eok - used_non_op_eok)
    core_bps = round(official_bps * (core_book_eq_eok / book_eq_eok)) if book_eq_eok > 0 else round(official_bps)
    nopat_eok = round(op_inc_now_eok * 0.78, 2)
    core_roic_pct = round((nopat_eok / core_book_eq_eok) * 100.0, 2) if core_book_eq_eok > 0 else None
    core_profit_sustainable = (op_inc_now_eok > 0) and (op_inc_min_3y_eok >= 0) and (core_roic_pct is None or core_roic_pct >= 8.0)

    ev_eok = round(mcap_eok + net_debt_eok, 2) if mcap_eok > 0 else 0.0
    implied_core_op_ev_eok = round(ev_eok - recognized_non_op_eok, 2) if mcap_eok > 0 else 0.0

    print(f"    - 지배주주 장부가(Book Equity): {book_eq_eok:,.1f}억 원 | 유통 시가총액: {mcap_eok:,.1f}억 원")
    print(
        f"    - 비영업자산(지분·투자부동산 등): {used_non_op_eok:,.1f}억 원 "
        f"(장부 대비 {ratio_vs_book_pct:.1f}% / 시총 대비 {ratio_vs_mcap_pct:.1f}%)"
    )
    if sotp_triggered:
        print(
            f"    - 🚨 [SOTP 20% 게이트 발동]: 비영업자산 비중({max_non_op_ratio:.1f}% ≥ 20%) 초과!"
        )
        print(
            f"      ➔ 단순 연결 PER/PBR 일괄 적용 금지! 반드시 [① 본업 가치 + ② 비영업자산 안전가치({recognized_non_op_eok:,.1f}억, 할인율 {non_op_haircut*100:.0f}%) - ③ 순차입금({net_debt_eok:+,.1f}억)] SOTP로 분해 평가하십시오."
        )
        print(
            f"      ➔ 비영업자산 제거 후 본업 BPS: {core_bps:,.0f}원 (명목 BPS {official_bps:,.0f}원) | 시장 내재 본업 EV: {implied_core_op_ev_eok:,.1f}억 원"
        )
    else:
        print(
            f"    - 🟢 [SOTP 게이트 통과]: 비영업자산 비중({max_non_op_ratio:.1f}% < 20%)이 낮아 본업 영업자산 중심 장부로 확인됨."
        )

    roic_str = f"{core_roic_pct:.2f}%" if core_roic_pct is not None else "산출 대기(영업이익 연동)"
    sust_badge = "✅ [본업 이익 유지/견고]" if core_profit_sustainable else "⚠️ [본업 수익성 변동/취약 — 지분법·일회성 착시 주의]"
    print(
        f"    - 🔍 [본업 이익 유지력 판정]: TTM 영업이익 {op_inc_now_eok:,.1f}억 (NOPAT {nopat_eok:,.1f}억) | "
        f"3년 최저 영업이익 {op_inc_min_3y_eok:,.1f}억 | 본업 ROIC(비영업제외) {roic_str} ➔ {sust_badge}"
    )

    return {
        "sotp_triggered": sotp_triggered,
        "book_eq_eok": round(book_eq_eok, 2),
        "mcap_eok": round(mcap_eok, 2),
        "non_op_assets_eok": round(used_non_op_eok, 2),
        "recognized_non_op_eok": recognized_non_op_eok,
        "non_op_haircut": non_op_haircut,
        "non_op_ratio_book_pct": round(ratio_vs_book_pct, 2),
        "non_op_ratio_mcap_pct": round(ratio_vs_mcap_pct, 2),
        "non_op_max_ratio_pct": round(max_non_op_ratio, 2),
        "core_bps": core_bps,
        "nopat_eok": nopat_eok,
        "core_roic_pct": core_roic_pct,
        "core_profit_sustainable": core_profit_sustainable,
        "implied_core_op_ev_eok": implied_core_op_ev_eok,
    }


def compute_step2_0_regime_change_check(dart_ts, sotp_res, rerating_date=None):
    """
    [NEW v4.2 #2] Step 2.0: PER·PBR 밴드 적용 전 '4대 레짐 변화 체크(설비·자본구조·비영업자산·사업구성)' 고정 게이트
    과거 3~10년 밴드를 기계적으로 대입하기 전에 기업 체질이 구조적으로 바뀌었는지 4대 축을 정량 점검합니다.
    """
    print("\n======================================================================")
    print("🔄 [Step 2.0 — 4대 레짐 변화 고정 체크] 멀티플 밴드 적용 전 체질 변화 검증")
    print("======================================================================")

    s3 = dart_ts.get("sheet3", pd.DataFrame())
    flags = []

    # 1. 설비(CapEx / 유형자산) 레짐
    ppe_chg_pct = None
    if not s3.empty and "유형자산" in s3.columns:
        vppe = s3["유형자산"].replace(0, np.nan).dropna()
        if len(vppe) >= 9:
            ppe_now = float(vppe.iloc[-1])
            ppe_2y = float(vppe.iloc[-9])
            if ppe_2y > 0:
                ppe_chg_pct = ((ppe_now - ppe_2y) / ppe_2y) * 100.0
                if ppe_chg_pct >= 30.0:
                    flags.append(f"① 설비레짐(2년 유형자산 +{ppe_chg_pct:.1f}% 대규모 증설 — 감가상각 선반영 후 영업레버리지 구간 여부 확인)")
                elif ppe_chg_pct <= -15.0:
                    flags.append(f"① 설비레짐(2년 유형자산 {ppe_chg_pct:.1f}% 축소 — 설비 노후화/매각 여부 확인)")

    # 2. 자본구조(부채 / 주식수 희석) 레짐
    debt_chg_pct = None
    if not s3.empty and "부채총계" in s3.columns and "자본총계" in s3.columns:
        s3_clean = s3.dropna(subset=["자본총계"])
        if len(s3_clean) >= 9:
            de_now = (float(s3_clean["부채총계"].iloc[-1]) / max(1.0, float(s3_clean["자본총계"].iloc[-1]))) * 100.0
            de_2y = (float(s3_clean["부채총계"].iloc[-9]) / max(1.0, float(s3_clean["자본총계"].iloc[-9]))) * 100.0
            debt_chg_pct = de_now - de_2y
            if abs(debt_chg_pct) >= 25.0:
                flags.append(f"② 자본구조레짐(부채비율 {de_2y:.1f}% → {de_now:.1f}%, {debt_chg_pct:+.1f}%p 변동)")

    # 3. 비영업자산 레짐
    if sotp_res.get("sotp_triggered"):
        flags.append(
            f"③ 비영업자산레짐(비영업자산 비중 {sotp_res['non_op_max_ratio_pct']:.1f}% ≥ 20% — 명목 PBR 저평가 착시 주의)"
        )

    # 4. 사업구성(Business Mix / OPM & ROE 레벨) 레짐
    opm_shift_pctp = None
    if not s3.empty and "영업이익" in s3.columns and "매출액" in s3.columns:
        s3_m = s3[(s3["매출액"] > 0)].copy()
        if len(s3_m) >= 9:
            opm_now = (float(s3_m["영업이익"].iloc[-1]) / float(s3_m["매출액"].iloc[-1])) * 100.0
            opm_hist = float(((s3_m["영업이익"].iloc[:-4] / s3_m["매출액"].iloc[:-4]) * 100.0).median())
            opm_shift_pctp = opm_now - opm_hist
            if abs(opm_shift_pctp) >= 4.0:
                dir_lbl = "고마진 신사업 믹스 개선" if opm_shift_pctp > 0 else "본업 마진 훼손/경쟁 심화"
                flags.append(f"④ 사업구성레짐(OPM 과거중위 {opm_hist:.1f}% → 현재 {opm_now:.1f}%, {opm_shift_pctp:+.1f}%p [{dir_lbl}])")

    if rerating_date:
        flags.append(f"⑤ 지정 리레이팅 분기점({rerating_date}) 이후 Post-Rerating 멀티플 우선 적용")

    regime_changed = len(flags) > 0
    print(f"    - [1] 설비(CapEx·유형자산) 변화: {f'2년 {ppe_chg_pct:+.1f}%' if ppe_chg_pct is not None else 'DART 주석 설비증설/감가상각 대조 필수'}")
    print(f"    - [2] 자본구조(순부채·CB/유증) 변화: {f'부채비율 2년 {debt_chg_pct:+.1f}%p' if debt_chg_pct is not None else '순차입금·오버행(CB/BW) 희석 대조 필수'}")
    print(f"    - [3] 비영업자산(지분·부동산) 비중: 최대 {sotp_res.get('non_op_max_ratio_pct', 0.0):.1f}% ({'SOTP 분리 필수' if sotp_res.get('sotp_triggered') else '본업 중심'})")
    print(f"    - [4] 사업구성(OPM·매출믹스) 변화: {f'과거 중위 대비 OPM {opm_shift_pctp:+.1f}%p' if opm_shift_pctp is not None else 'DART 부문별 매출 믹스 대조 필수'}")

    if regime_changed:
        print("    - ⚡ [레짐 변화 감지 요약]: " + " / ".join(flags))
    else:
        print("    - 🟢 [레짐 안정]: 4대 레짐 급변 신호 없음 (과거 3~10년 밸류에이션 밴드 연속성 유효)")

    print("    - 📌 [저평가/고평가 판단 시 의무 추가 검토 지침]:")
    print("      • 저평가(밴드 하단) 판정 시: ① 노후 설비 CapEx 부담, ② 차입금/CB 희석, ③ 비영업자산 착시, ④ 레거시 사양화에 의한 '정당한 디레이팅(가치함정)'인지 반드시 반증 검토할 것.")
    print("      • 고평가(밴드 상단) 판정 시: ① 신규 증설 가동 효과, ② 순현금 전환, ③ 고마진 신사업 비중 확대(≥30%)에 의한 '구조적 리레이팅'인지 추가 검토할 것.")

    return {
        "regime_changed": regime_changed,
        "ppe_chg_2y_pct": round(ppe_chg_pct, 2) if ppe_chg_pct is not None else None,
        "debt_ratio_chg_2y_pctp": round(debt_chg_pct, 2) if debt_chg_pct is not None else None,
        "opm_shift_pctp": round(opm_shift_pctp, 2) if opm_shift_pctp is not None else None,
        "flags": flags,
    }


def compute_phase1_section8_metrics_ranking(stock_code, bench, df_week, dart_ts, curr_price, rerating_date=None):
    """
    Computes Phase 1 Section 8 4-Metric (PBR, PER, DivYield, EV/EBITDA) 10Y Band, R², and Directional Match %,
    filtering out spurious correlations (directional match < 50% or low-payout dividend illusions).
    """
    print("\n======================================================================")
    print("📐 [Phase 1 - Section 8] 최적 밸류에이션 지표 10년 백테스트 & 착시 필터링")
    print("======================================================================")

    s3 = dart_ts.get("sheet3", pd.DataFrame())
    s5 = dart_ts.get("sheet5", pd.DataFrame())
    official_bps = bench.get("bps") or 0.0
    official_eps = bench.get("eps") or 0.0
    official_pbr = (curr_price / official_bps) if official_bps > 0 else (bench.get("pbr") or 0.0)
    official_per = (curr_price / official_eps) if official_eps > 0 else (bench.get("per") or 0.0)
    official_div = bench.get("div_yield") or 0.0

    pbr_min, pbr_max, pbr_r2, pbr_dir = 0.5, 2.5, 0.65, 65.0
    per_min, per_max, per_r2, per_dir = 6.0, 25.0, 0.60, 62.0

    if not s5.empty and "price" in s5.columns:
        s5c = s5.dropna(subset=["price"]).copy()
        if rerating_date:
            try:
                rr_dt = pd.to_datetime(rerating_date)
                if "date" in s5c.columns:
                    s5c["dt_tmp"] = pd.to_datetime(s5c["date"].astype(str), errors="coerce")
                    s5_post = s5c[s5c["dt_tmp"] >= rr_dt]
                    if len(s5_post) >= 16:
                        s5c = s5_post.copy()
            except Exception as _exc:
                record_warning('--rerating-date unusable in section8 band calc (date ignored)', _exc, 'degraded')
        bps_scale = 1.0
        if official_bps > 0 and "BPS" in s5c.columns and s5c["BPS"].dropna().shape[0] > 0:
            last_bps = float(s5c["BPS"].dropna().iloc[-1])
            if last_bps > 0 and abs(official_bps / last_bps - 1.0) > 0.05:
                bps_scale = official_bps / last_bps
        if "PBR" in s5c.columns:
            vpbr = (s5c["PBR"].replace([np.inf, -np.inf], np.nan).dropna()) / bps_scale
            vpbr = vpbr[vpbr > 0]
            if not vpbr.empty:
                pbr_min, pbr_max = float(vpbr.min()), float(vpbr.max())
        if "PER" in s5c.columns:
            vper = s5c["PER"].replace([np.inf, -np.inf], np.nan).dropna()
            vper = vper[(vper > 0) & (vper < 150)]
            if not vper.empty:
                per_min, per_max = float(vper.min()), float(vper.max())

    if not s3.empty and not df_week.empty:
        try:
            q_end_map = {"1Q": "03-31", "2Q": "06-30", "3Q": "09-30", "4Q": "12-31"}
            s3c = s3.copy()
            s3c["rdate"] = pd.to_datetime(
                s3c["Year"].astype(str) + "-" + s3c["Quarter"].map(q_end_map)
            )
            w_sorted = df_week[["date", "close"]].sort_values("date").rename(columns={"date": "rdate"})
            m_q = pd.merge_asof(
                s3c.sort_values("rdate"), w_sorted, on="rdate", direction="backward"
            ).dropna(subset=["close"])
            if len(m_q) >= 5:
                latest_r = m_q.iloc[-1]
                m_q["adj_eps"] = [
                    _get_split_adjusted_ttm_eps(r, latest_r) or 0.0 for _, r in m_q.iterrows()
                ]
                if "BPS" in m_q.columns and m_q["BPS"].std() > 0:
                    corr_b = np.corrcoef(m_q["BPS"].fillna(0), m_q["close"])[0, 1]
                    if pd.notna(corr_b):
                        pbr_r2 = round(float(corr_b ** 2), 2)
                    b_diff = np.sign(m_q["BPS"].diff().dropna())
                    p_diff = np.sign(m_q["close"].diff().dropna())
                    if len(b_diff) > 0:
                        pbr_dir = round(float((b_diff == p_diff).mean() * 100.0), 1)
                if m_q["adj_eps"].std() > 0:
                    corr_e = np.corrcoef(m_q["adj_eps"], m_q["close"])[0, 1]
                    if pd.notna(corr_e):
                        per_r2 = round(float(corr_e ** 2), 2)
                    e_diff = np.sign(m_q["adj_eps"].diff().dropna())
                    p_diff = np.sign(m_q["close"].diff().dropna())
                    if len(e_diff) > 0:
                        per_dir = round(float((e_diff == p_diff).mean() * 100.0), 1)
        except Exception as _exc:
            record_warning('section8 R2/direction-match calc failed (metric ranking may be incomplete)', _exc, 'degraded')

    # Spurious correlation filter & Primary metric selection
    pbr_valid = pbr_dir >= 50.0
    per_valid = per_dir >= 50.0
    if pbr_valid and (not per_valid or pbr_r2 >= per_r2):
        primary_metric = "PBR"
    elif per_valid:
        primary_metric = "PER"
    else:
        primary_metric = "PBR"

    print(
        f"    - [PBR (유통 BPS 기준)]: 10년 밴드 {pbr_min:.2f}배 ~ {pbr_max:.2f}배 | 현재 {official_pbr:.2f}배 | 설명력 R²={pbr_r2:.2f} | 방향일치율 {pbr_dir:.1f}%"
    )
    print(
        f"    - [PER (수정 EPS 기준)]: 10년 밴드 {per_min:.2f}배 ~ {per_max:.2f}배 | 현재 {official_per:.2f}배 | 설명력 R²={per_r2:.2f} | 방향일치율 {per_dir:.1f}%"
    )
    print(f"    - [코드 자동 선정 1순위 주 지표]: 👑 {primary_metric} (Phase 3 시나리오 표 강제 상속)")
    print("    - [지표 선정 및 상속 가이드]:")
    print(
        "      • 방향일치율 < 50%이거나 배당성향 15% 미만 종목의 배당수익률 지표는 '시계열 추세 착시(Spurious)'로 1순위에서 자동 배제하십시오."
    )
    print(
        "      • Phase 1에서 채택한 1순위 지표는 Phase 3 시나리오 표에서 반드시 주(Primary) 산식으로 적용하고 내재 PER/PBR을 병기하십시오."
    )
    return {
        "primary_metric": primary_metric,
        "pbr_min": round(pbr_min, 2),
        "pbr_max": round(pbr_max, 2),
        "pbr_r2": pbr_r2,
        "pbr_dir": pbr_dir,
        "per_min": round(per_min, 2),
        "per_max": round(per_max, 2),
        "per_r2": per_r2,
        "per_dir": per_dir,
        "official_pbr": round(official_pbr, 2),
        "official_per": round(official_per, 2),
        "official_div": round(official_div, 2),
    }


def compute_section2_value_trap(
    stock_code,
    bench,
    df_week,
    dart_ts,
    curr_price,
    rerating_date=None,
    sector_type="A",
    fixed_cost_ratio=None,
    capa_expand=False,
    util_trend=None,
    capa_util_pct=None,
    value_trap_override=None,
    lead_kpi_gate=None,
    semi_capex=False,
    fab_stage=None,
    capex_cycle_phase=None,
    capex_evidence=None,
    capex_report_path=None,
):
    """
    (A) DART 시계열 연동 및 Section 2 가치함정 이원화/삼원화(유형 A / 유형 A-2 선투자 사이클 저점 / 유형 B 구조적 가치함정)
    + 일회성 법인세수익·영업외손익 ROE 착시 차단(Core NOPAT ROE 교차 검증) + 5년(60M) 사이클 PBR 밴드 + QoQ Kill-Switch 산출
    """
    print("\n======================================================================")
    print("🚨 [Phase 3 - Section 2] DART 시계열 연동 · 가치함정(유형 A/A-2/B) · Core ROE 착시 검증 · QoQ 반증 임계치")
    print("======================================================================")

    s2 = dart_ts.get("sheet2", pd.DataFrame())
    s3 = dart_ts.get("sheet3", pd.DataFrame())
    s5 = dart_ts.get("sheet5", pd.DataFrame())
    src = dart_ts.get("source")
    official_bps = bench.get("bps")
    official_eps = bench.get("eps")

    eps_2y_chg = None
    bps_2y_chg = None
    curr_roe = None
    core_nopat_roe = None
    core_op_2y_chg = None
    core_eps_ttm = None
    ttm_op_now_val = None
    roe_non_op_distortion = False
    roe_distortion_note = ""
    mid_cycle_roe = None
    mid_cycle_eps = None
    mid_cycle_rev_eok = None
    mid_cycle_op_eok = None
    curr_rev_ttm_eok = None
    curr_op_ttm_eok = None
    rev_vs_5y_med = None
    op_vs_5y_med = None
    mid_cycle_fcf_est_eok = None
    rev_yoy_ttm = None
    opm_ttm_now = None
    opm_yoy_ttm_diff_pctp = None
    ttm_summary_str = "N/A"
    latest_quarter_label = "N/A"
    controlling_ratio_pct = 100.0
    qoq_eps_positive = None
    qoq_eps_detail = "N/A"
    qoq_rev_pct = None
    qoq_op_pct = None
    qoq_summary_str = "N/A"
    yoy_quarter_summary_str = "N/A"
    rev_yoy_q = None
    opm_q_now = None
    opm_q_prev_yoy = None
    opm_yoy_diff_pctp = None
    q_opm_latest = None
    q_opm_d1 = None
    q_opm_accel = None
    q_opm_score_kc = None
    op_kill_floor_eok = None
    op_2q_sum_kill_floor_eok = None
    eps_kill_floor = None
    sec_t_upper = str(sector_type or "A").upper()
    default_lead_kpi_map = {
        "A": "주력 설비 가동률·판가/원재료 스프레드",
        "B": "별도 장비 수주잔고(B/B)·대당 FX중립 ASP",
        "B2": "신규 칩 테이프아웃/소켓 수출 통관액·고마진 R&D 소켓 비중",
        "C": "핵심 트래픽·계약자산·ARPU",
        "D": "수출 통관/해외매출·FX중립 ASP",
        "E": "순자본비율(NCR/BIS/K-ICS)·PF/대체투자 충당금·일평균 거래대금/순이자마진",
        "F": "주력 품목 처방/수출액·약가인하/급여 정책·임상/품목허가 일정 및 CMO 가동률",
    }
    kill_switch_tier1_kpi = (lead_kpi_gate or "").strip() or default_lead_kpi_map.get(sec_t_upper, default_lead_kpi_map["A"])
    kill_switch_guide = f"① [1순위 선행 KPI] {kill_switch_tier1_kpi} 임계치 이탈 시 우선 경보 / ② [2순위 실적 하한] 2개 분기 합 영업이익 -15% 하회 또는 지배주주 EPS 적자 전환 시 핵심 가설 즉시 [약화] 강등"
    op_yoy_q = None
    op_yoy_ttm = None
    op_yoy_used = None
    op_yoy_detail = "N/A"
    pbr_5y_pct_rank = None

    pbr_cycle_max = pbr_3y_max = pbr_3y_mean = pbr_3y_p20 = pbr_3y_p65 = pbr_3y_p90 = None
    pbr_5y_min = pbr_5y_max = pbr_5y_median = pbr_5y_mean = pbr_5y_p20 = pbr_5y_p65 = pbr_5y_p90 = None
    per_3y_max = per_3y_mean = per_3y_p20 = per_3y_p65 = per_3y_p90 = None

    curr_eps_used = official_eps
    curr_bps_used = official_bps
    latest_sh = 0.0

    if not s3.empty:
        s3_valid = s3.dropna(subset=["BPS"], how="all").reset_index(drop=True)
        if len(s3_valid) >= 1:
            latest_row = s3_valid.iloc[-1]
            latest_sh = float(latest_row.get("현재주식수", 0) or 0)
            curr_eps_dart = _get_split_adjusted_ttm_eps(latest_row, latest_row)
            curr_bps_dart = latest_row.get("BPS")
            if pd.notna(latest_row.get("ROE")):
                curr_roe = float(latest_row["ROE"])
            if "ROE" in s3_valid.columns:
                vroe = s3_valid["ROE"].dropna()
                if not vroe.empty:
                    mid_cycle_roe = float(vroe.tail(20).median())
            if curr_eps_dart is not None and curr_eps_dart != 0:
                curr_eps_used = float(curr_eps_dart)
            if pd.notna(curr_bps_dart) and curr_bps_dart > 0:
                curr_bps_used = float(curr_bps_dart)

            # Mid-cycle EPS (5Y median split-adjusted TTM EPS)
            adj_eps_list = [
                _get_split_adjusted_ttm_eps(r, latest_row)
                for _, r in s3_valid.tail(20).iterrows()
            ]
            adj_eps_list = [x for x in adj_eps_list if x is not None and x > 0]
            if adj_eps_list:
                mid_cycle_eps = float(np.median(adj_eps_list))

            tot_ni = latest_row.get("당기순이익")
            ctrl_ni = latest_row.get("지배순이익")
            if pd.notna(tot_ni) and pd.notna(ctrl_ni) and float(tot_ni) > 0 and float(ctrl_ni) > 0:
                controlling_ratio_pct = min(100.0, round((float(ctrl_ni) / float(tot_ni)) * 100.0, 2))

            idx_2y = max(0, len(s3_valid) - 9)
            row_2y = s3_valid.iloc[idx_2y]
            eps_2y_ago = _get_split_adjusted_ttm_eps(row_2y, latest_row)
            bps_2y_ago = row_2y.get("BPS")

            if curr_eps_dart is not None and eps_2y_ago is not None and abs(eps_2y_ago) > 0:
                eps_2y_chg = ((float(curr_eps_dart) - float(eps_2y_ago)) / abs(float(eps_2y_ago))) * 100.0
            if pd.notna(curr_bps_dart) and pd.notna(bps_2y_ago) and abs(bps_2y_ago) > 0:
                bps_2y_chg = ((float(curr_bps_dart) - float(bps_2y_ago)) / abs(float(bps_2y_ago))) * 100.0

            # [PATCH v5.2.1 #2] Core NOPAT ROE & 2Y Core OP Change (anti one-off tax credit / non-op distortion guard)
            op_ttm_cur = latest_row.get("영업이익")
            eq_ctrl_cur = latest_row.get("지배자본")
            if pd.isna(eq_ctrl_cur) or float(eq_ctrl_cur or 0) <= 0:
                eq_tot_cur = latest_row.get("자본총계")
                if pd.notna(eq_tot_cur) and float(eq_tot_cur or 0) > 0:
                    eq_ctrl_cur = float(eq_tot_cur) * (controlling_ratio_pct / 100.0)
                elif pd.notna(curr_bps_dart) and float(curr_bps_dart) > 0 and latest_sh > 0:
                    eq_ctrl_cur = float(curr_bps_dart) * latest_sh
                else:
                    eq_ctrl_cur = 0.0
            else:
                eq_ctrl_cur = float(eq_ctrl_cur)

            if pd.notna(op_ttm_cur):
                ttm_op_now_val = float(op_ttm_cur)
                ctrl_nopat_cur = ttm_op_now_val * 0.78 * (controlling_ratio_pct / 100.0)
                if eq_ctrl_cur > 0:
                    core_nopat_roe = round((ctrl_nopat_cur / eq_ctrl_cur) * 100.0, 2)
                if latest_sh > 0:
                    core_eps_ttm = round(ctrl_nopat_cur / latest_sh, 1)

            op_2y_ago = row_2y.get("영업이익")
            if ttm_op_now_val is not None and pd.notna(op_2y_ago) and abs(float(op_2y_ago)) > 0:
                core_op_2y_chg = ((ttm_op_now_val - float(op_2y_ago)) / abs(float(op_2y_ago))) * 100.0

            if len(s3_valid) >= 5 and "영업이익" in s3_valid.columns:
                op_ttm_now = latest_row.get("영업이익")
                op_ttm_1y = s3_valid.iloc[-5].get("영업이익")
                if pd.notna(op_ttm_now) and pd.notna(op_ttm_1y) and abs(op_ttm_1y) > 0:
                    op_yoy_ttm = ((float(op_ttm_now) - float(op_ttm_1y)) / abs(float(op_ttm_1y))) * 100.0
                if "매출액" in s3_valid.columns:
                    rev_ttm_now_v = latest_row.get("매출액")
                    rev_ttm_1y_v = s3_valid.iloc[-5].get("매출액")
                    if pd.notna(rev_ttm_now_v) and pd.notna(rev_ttm_1y_v) and float(rev_ttm_1y_v) > 0:
                        rev_yoy_ttm = round(((float(rev_ttm_now_v) - float(rev_ttm_1y_v)) / float(rev_ttm_1y_v)) * 100.0, 1)
                    if pd.notna(rev_ttm_now_v) and float(rev_ttm_now_v) > 0 and pd.notna(op_ttm_now):
                        opm_ttm_now = round((float(op_ttm_now) / float(rev_ttm_now_v)) * 100.0, 2)
                        if pd.notna(rev_ttm_1y_v) and float(rev_ttm_1y_v) > 0 and pd.notna(op_ttm_1y):
                            opm_ttm_1y_v = (float(op_ttm_1y) / float(rev_ttm_1y_v)) * 100.0
                            opm_yoy_ttm_diff_pctp = round(opm_ttm_now - opm_ttm_1y_v, 2)

            if pd.notna(latest_row.get("Year")) and pd.notna(latest_row.get("Quarter")):
                latest_quarter_label = f"{int(latest_row['Year'])}.{latest_row['Quarter']}"

            # [NEW v5.3] 5Y Mid-Cycle Revenue / OP / Normalized FCF proxy (isolating post-rerating window if set)
            s3_win = s3_valid.tail(20).copy()
            if rerating_date and "Year" in s3_valid.columns and "Quarter" in s3_valid.columns:
                try:
                    q_end_map = {"1Q": "03-31", "2Q": "06-30", "3Q": "09-30", "4Q": "12-31"}
                    s3_dts = pd.to_datetime(
                        s3_valid["Year"].astype(int).astype(str) + "-" + s3_valid["Quarter"].map(q_end_map),
                        errors="coerce",
                    )
                    s3_post = s3_valid[s3_dts >= pd.to_datetime(rerating_date)]
                    if len(s3_post) >= 4:
                        s3_win = s3_post.copy()
                except Exception:
                    pass
            if "매출액" in s3_win.columns:
                rev_ser_5y = pd.to_numeric(s3_win["매출액"], errors="coerce").dropna()
                rev_ser_5y = rev_ser_5y[rev_ser_5y > 0]
                if not rev_ser_5y.empty:
                    mid_cycle_rev_eok = round(float(rev_ser_5y.median()) / 1e8, 1)
                    curr_rev_ttm_eok = round(float(rev_ser_5y.iloc[-1]) / 1e8, 1)
                    if mid_cycle_rev_eok > 0:
                        rev_vs_5y_med = round(curr_rev_ttm_eok / mid_cycle_rev_eok, 2)
            if "영업이익" in s3_win.columns:
                op_ser_5y = pd.to_numeric(s3_win["영업이익"], errors="coerce").dropna()
                op_pos_5y = op_ser_5y[op_ser_5y > 0]
                if not op_pos_5y.empty:
                    mid_cycle_op_eok = round(float(op_pos_5y.median()) / 1e8, 1)
                    if ttm_op_now_val is not None:
                        curr_op_ttm_eok = round(ttm_op_now_val / 1e8, 1)
                        if mid_cycle_op_eok > 0:
                            op_vs_5y_med = round(curr_op_ttm_eok / mid_cycle_op_eok, 2)
                    # Conservative Mid-Cycle FCF proxy = 5Y median NOPAT * 85% cash conversion
                    mid_cycle_fcf_est_eok = round(mid_cycle_op_eok * 0.78 * (controlling_ratio_pct / 100.0) * 0.85, 1)

            ttm_parts = []
            if rev_yoy_ttm is not None:
                ttm_parts.append(f"TTM 매출 YoY {rev_yoy_ttm:+.1f}%")
            if op_yoy_ttm is not None:
                ttm_parts.append(f"TTM 영업이익 YoY {op_yoy_ttm:+.1f}%")
            if opm_ttm_now is not None:
                opm_d_s = f"(Δ{opm_yoy_ttm_diff_pctp:+.2f}%p)" if opm_yoy_ttm_diff_pctp is not None else ""
                ttm_parts.append(f"TTM OPM {opm_ttm_now:.1f}%{opm_d_s}")
            if ttm_parts:
                ttm_summary_str = " | ".join(ttm_parts)

    # Standalone Quarterly QoQ Analysis (EPS, Operating Profit, Revenue) + Kill-Switch Thresholds
    if not s2.empty:
        if "EPS" in s2.columns or "지배순이익" in s2.columns:
            s2_v = s2.dropna(subset=["영업이익"], how="all").reset_index(drop=True)
            if len(s2_v) >= 2:
                r_now = s2_v.iloc[-1]
                r_prev = s2_v.iloc[-2]
                sh_ref = latest_sh if latest_sh > 0 else float(r_now.get("현재주식수", 0) or 0)
                q_now = _get_split_adjusted_quarterly_eps(r_now, sh_ref)
                q_prev = _get_split_adjusted_quarterly_eps(r_prev, sh_ref)
                q_label_now = f"{int(r_now['Year'])}.{r_now['Quarter']}"
                q_label_prev = f"{int(r_prev['Year'])}.{r_prev['Quarter']}"
                latest_quarter_label = q_label_now
                qoq_eps_positive = (q_now > 0 and q_now >= q_prev * 0.95) or (q_now > q_prev)
                status_tag = (
                    "QoQ 반등/흑자유지 ✅"
                    if (q_now > 0 and q_now >= q_prev)
                    else ("흑자 지속(소폭조정) 🟢" if q_now > 0 else "적자 전환/지속 🚨")
                )
                qoq_eps_detail = f"[액분·무증 소급보정 지배주주 EPS] {q_label_prev} {q_prev:,.1f}원 → {q_label_now} {q_now:,.1f}원 ({status_tag})"

                # QoQ Operating Income & Revenue & OPM
                op_now_q = float(r_now.get("영업이익", 0) or 0) / 100000000.0
                op_prev_q = float(r_prev.get("영업이익", 0) or 0) / 100000000.0
                if abs(op_prev_q) > 0:
                    qoq_op_pct = round(((op_now_q - op_prev_q) / abs(op_prev_q)) * 100.0, 1)
                rev_now_q = float(r_now.get("매출액", 0) or 0) / 100000000.0
                rev_prev_q = float(r_prev.get("매출액", 0) or 0) / 100000000.0
                if abs(rev_prev_q) > 0:
                    qoq_rev_pct = round(((rev_now_q - rev_prev_q) / abs(rev_prev_q)) * 100.0, 1)
                opm_now_q_v = round((op_now_q / rev_now_q) * 100.0, 2) if rev_now_q > 0 else None
                opm_prev_q_v = round((op_prev_q / rev_prev_q) * 100.0, 2) if rev_prev_q > 0 else None
                if opm_now_q_v is not None:
                    opm_q_now = opm_now_q_v

                qoq_parts = []
                if qoq_rev_pct is not None:
                    qoq_parts.append(f"매출액 {rev_prev_q:,.1f}억→{rev_now_q:,.1f}억(QoQ {qoq_rev_pct:+.1f}%)")
                if qoq_op_pct is not None:
                    qoq_parts.append(f"영업이익 {op_prev_q:,.1f}억→{op_now_q:,.1f}억(QoQ {qoq_op_pct:+.1f}%)")
                if opm_now_q_v is not None and opm_prev_q_v is not None:
                    qoq_parts.append(f"OPM {opm_prev_q_v:.1f}%→{opm_now_q_v:.1f}%(Δ{opm_now_q_v - opm_prev_q_v:+.1f}%p)")
                qoq_parts.append(f"수정EPS {q_prev:,.0f}원→{q_now:,.0f}원")
                qoq_summary_str = f"[{q_label_prev} → {q_label_now}] " + " | ".join(qoq_parts)

                # [NEW v5.3] 2-Tier Kill-Switch (Tier-1 Leading KPI + Tier-2 2Q Rolling / Spike-Smoothed Earnings Floor)
                # Prevents single-quarter shipment spikes (e.g. +35% QoQ) from creating false Kill-Switch collisions with Base!
                op_2q_sum = op_now_q + op_prev_q
                op_2q_avg = (op_2q_sum / 2.0) if (op_now_q > 0 and op_prev_q > 0) else op_now_q
                is_spike_q = bool(op_now_q > 0 and op_prev_q > 0 and op_now_q >= op_prev_q * 1.35)
                op_ref_q = min(op_now_q, op_2q_avg) if is_spike_q else op_now_q
                op_kill_floor_eok = round(op_ref_q * 0.85, 1) if op_ref_q > 0 else 0.0
                op_2q_sum_kill_floor_eok = round(op_2q_sum * 0.85, 1) if op_2q_sum > 0 else 0.0
                eps_ref_q = min(q_now, (q_now + q_prev) / 2.0) if (is_spike_q and q_prev > 0) else q_now
                eps_kill_floor = round(eps_ref_q * 0.80, 0) if eps_ref_q > 0 else 0.0
                spike_tag = " [급등분기 2Q평균 보정]" if is_spike_q else ""
                kill_switch_guide = (
                    f"① [1순위 선행 KPI] {kill_switch_tier1_kpi} 임계치 이탈 시 우선 경보 / "
                    f"② [2순위 실적 하한{spike_tag}] 2개 분기 합 영업이익 < {op_2q_sum_kill_floor_eok:,.1f}억 "
                    f"(또는 단일 분기 < {op_kill_floor_eok:,.1f}억 · 지배주주 EPS < {eps_kill_floor:,.0f}원) 기록 시 핵심 가설 즉시 [약화] 강등"
                )

        if "영업이익" in s2.columns:
            s2_op = s2.dropna(subset=["영업이익"]).reset_index(drop=True)
            # Standalone quarterly OPM 1st/2nd derivative (aligned with korean cycle/core/opm_scorer.py & static_cache_prefix PART B)
            if "매출액" in s2_op.columns and len(s2_op) >= 3:
                s2_opm_df = s2_op.copy()
                s2_opm_df["_rev"] = pd.to_numeric(s2_opm_df["매출액"], errors="coerce")
                s2_opm_df["_op"] = pd.to_numeric(s2_opm_df["영업이익"], errors="coerce")
                s2_opm_df = s2_opm_df.dropna(subset=["_rev", "_op"])
                s2_opm_df = s2_opm_df[s2_opm_df["_rev"] > 0]
                if len(s2_opm_df) >= 3:
                    opms = (s2_opm_df["_op"] / s2_opm_df["_rev"] * 100.0).tolist()
                    opm_t2, opm_t1, opm_t = opms[-3], opms[-2], opms[-1]
                    d1_prev = round(opm_t1 - opm_t2, 2)
                    d1_curr = round(opm_t - opm_t1, 2)
                    acc_curr = round(d1_curr - d1_prev, 2)
                    q_opm_latest = round(opm_t, 2)
                    q_opm_d1 = d1_curr
                    q_opm_accel = acc_curr
                    if d1_curr >= 2.0 and acc_curr > 0.5:
                        q_opm_score_kc = 15
                    elif d1_curr > 0 and acc_curr >= 0:
                        q_opm_score_kc = 5
                    elif d1_curr > 0 and acc_curr <= -1.5:
                        q_opm_score_kc = -10
                    elif d1_curr < -1.0 and acc_curr < 0:
                        q_opm_score_kc = -20
                    else:
                        q_opm_score_kc = 0

            if len(s2_op) >= 5:
                r_latest = s2_op.iloc[-1]
                ly_yr = int(r_latest["Year"]) - 1
                ly_q = r_latest["Quarter"]
                r_yoy_match = s2_op[(s2_op["Year"] == ly_yr) & (s2_op["Quarter"] == ly_q)]
                if not r_yoy_match.empty:
                    op_q_now = float(r_latest["영업이익"])
                    op_q_prev = float(r_yoy_match.iloc[-1]["영업이익"])
                    if op_q_prev > 0:
                        op_yoy_q = ((op_q_now - op_q_prev) / op_q_prev) * 100.0
                    elif op_q_prev <= 0 and op_q_now > 0:
                        op_yoy_q = 100.0
                    elif op_q_prev < 0 and op_q_now <= op_q_prev:
                        op_yoy_q = -50.0
                    q_lbl = f"{int(r_latest['Year'])}.{ly_q}"
                    prev_lbl = f"{ly_yr}.{ly_q}"
                    ttm_str = f" | TTM 영업이익 YoY: {op_yoy_ttm:+.1f}%" if op_yoy_ttm is not None else ""
                    op_yoy_detail = (
                        f"분기({prev_lbl}→{q_lbl}) {op_yoy_q:+.1f}% ({op_q_prev/1e8:,.1f}억 → {op_q_now/1e8:,.1f}억){ttm_str}"
                        if op_yoy_q is not None
                        else "N/A"
                    )
                    # [NEW v5.3] Full Standalone Quarter YoY (Revenue + OP + OPM%) to prevent QoQ cherry-picking!
                    yoy_parts = []
                    rev_q_now_v = float(r_latest.get("매출액", 0) or 0)
                    rev_q_prev_v = float(r_yoy_match.iloc[-1].get("매출액", 0) or 0)
                    if rev_q_prev_v > 0 and rev_q_now_v > 0:
                        rev_yoy_q = round(((rev_q_now_v - rev_q_prev_v) / rev_q_prev_v) * 100.0, 1)
                        yoy_parts.append(f"매출 {rev_q_prev_v/1e8:,.1f}억→{rev_q_now_v/1e8:,.1f}억(YoY {rev_yoy_q:+.1f}%)")
                        opm_q_now = round((op_q_now / rev_q_now_v) * 100.0, 2)
                        opm_q_prev_yoy = round((op_q_prev / rev_q_prev_v) * 100.0, 2)
                        opm_yoy_diff_pctp = round(opm_q_now - opm_q_prev_yoy, 2)
                    if op_yoy_q is not None:
                        yoy_parts.append(f"영업이익 {op_q_prev/1e8:,.1f}억→{op_q_now/1e8:,.1f}억(YoY {op_yoy_q:+.1f}%)")
                    if opm_q_now is not None and opm_q_prev_yoy is not None:
                        yoy_parts.append(f"OPM {opm_q_prev_yoy:.1f}%→{opm_q_now:.1f}%(Δ{opm_yoy_diff_pctp:+.1f}%p)")
                    if yoy_parts:
                        yoy_quarter_summary_str = f"[{prev_lbl} → {q_lbl}] " + " | ".join(yoy_parts)

    op_yoy_used = op_yoy_q if op_yoy_q is not None else op_yoy_ttm
    if op_yoy_detail == "N/A" and op_yoy_ttm is not None:
        op_yoy_detail = f"TTM 영업이익 YoY {op_yoy_ttm:+.1f}%"

    if not s5.empty:
        s5_copy = s5.copy()
        if "date" in s5_copy.columns:
            s5_copy["dt"] = pd.to_datetime(s5_copy["date"].astype(str), errors="coerce")
        else:
            s5_copy["dt"] = pd.NaT
        rerating_applied = False
        if s5_copy["dt"].notna().any():
            max_dt = s5_copy["dt"].max()
            cutoff_3y = max_dt - pd.DateOffset(years=3)
            cutoff_5y = max_dt - pd.DateOffset(years=5)
            eff_cutoff = cutoff_3y
            eff_cutoff_5y = cutoff_5y
            if rerating_date:
                try:
                    rr_dt = pd.to_datetime(rerating_date)
                    if len(s5_copy[s5_copy["dt"] >= rr_dt]) >= 16:
                        eff_cutoff = max(cutoff_3y, rr_dt)
                        eff_cutoff_5y = max(cutoff_5y, rr_dt)
                        rerating_applied = True
                except Exception as _exc:
                    record_warning('--rerating-date unusable in section2 3Y band (date ignored)', _exc, 'degraded')
            s5_3y = s5_copy[s5_copy["dt"] >= eff_cutoff].copy()
            s5_5y = s5_copy[s5_copy["dt"] >= eff_cutoff_5y].copy()
        else:
            s5_3y = s5_copy.tail(min(len(s5_copy), 156)).copy()
            s5_5y = s5_copy.tail(min(len(s5_copy), 260)).copy()

        bps_scale = 1.0
        if (
            official_bps
            and "BPS" in s5_3y.columns
            and pd.notna(s5_3y["BPS"].iloc[-1])
            and s5_3y["BPS"].iloc[-1] > 0
        ):
            ratio = official_bps / float(s5_3y["BPS"].iloc[-1])
            if abs(ratio - 1.0) > 0.05:
                bps_scale = ratio
                curr_bps_used = official_bps

        valid_pbr_all = (
            s5_copy["PBR"].dropna() / bps_scale
            if "PBR" in s5_copy.columns
            else pd.Series(dtype=float)
        )
        valid_pbr_all = valid_pbr_all[valid_pbr_all > 0]
        if not valid_pbr_all.empty:
            pbr_cycle_max = float(valid_pbr_all.max())

        valid_pbr = (
            s5_3y["PBR"].dropna() / bps_scale if "PBR" in s5_3y.columns else pd.Series(dtype=float)
        )
        valid_pbr = valid_pbr[valid_pbr > 0]
        if not valid_pbr.empty:
            pbr_3y_max = float(valid_pbr.max())
            pbr_3y_mean = float(valid_pbr.mean())
            pbr_3y_p20 = float(valid_pbr.quantile(0.20))
            pbr_3y_p65 = float(valid_pbr.quantile(0.65))
            pbr_3y_p90 = float(valid_pbr.quantile(0.90))

        valid_pbr_5y = (
            s5_5y["PBR"].dropna() / bps_scale if "PBR" in s5_5y.columns else pd.Series(dtype=float)
        )
        valid_pbr_5y = valid_pbr_5y[valid_pbr_5y > 0]
        if not valid_pbr_5y.empty:
            pbr_5y_min = float(valid_pbr_5y.min())
            pbr_5y_max = float(valid_pbr_5y.max())
            pbr_5y_median = float(valid_pbr_5y.median())
            pbr_5y_mean = float(valid_pbr_5y.mean())
            pbr_5y_p20 = float(valid_pbr_5y.quantile(0.20))
            pbr_5y_p65 = float(valid_pbr_5y.quantile(0.65))
            pbr_5y_p90 = float(valid_pbr_5y.quantile(0.90))
            _bps_rk = official_bps or curr_bps_used
            if _bps_rk and _bps_rk > 0 and curr_price > 0:
                _cpbr_rk = float(curr_price) / float(_bps_rk)
                pbr_5y_pct_rank = round(float((valid_pbr_5y <= _cpbr_rk).mean()) * 100.0, 1)

        valid_per = s5_3y["PER"].dropna() if "PER" in s5_3y.columns else pd.Series(dtype=float)
        valid_per = valid_per[(valid_per > 0) & (valid_per < 200)]
        if not valid_per.empty:
            per_3y_max = float(valid_per.max())
            per_3y_mean = float(valid_per.mean())
            per_3y_p20 = float(valid_per.quantile(0.20))
            per_3y_p65 = float(valid_per.quantile(0.65))
            per_3y_p90 = float(valid_per.quantile(0.90))

    if pbr_cycle_max is None and not df_week.empty and official_bps and official_bps > 0:
        pbr_cycle_max = float(df_week["close"].max() / official_bps)

    if pbr_3y_max is None and not df_week.empty and official_bps and official_bps > 0:
        w3y = df_week.tail(156)
        if rerating_date:
            try:
                rr_dt = pd.to_datetime(rerating_date)
                w_post = df_week[df_week["date"] >= rr_dt]
                if len(w_post) >= 16:
                    w3y = w_post
            except Exception as _exc:
                record_warning('--rerating-date unusable in section2 PBR fallback (date ignored)', _exc, 'degraded')
        pbr_series = w3y["close"] / official_bps
        pbr_3y_max = float(pbr_series.max())
        pbr_3y_mean = float(pbr_series.mean())
        pbr_3y_p20 = float(pbr_series.quantile(0.20))
        pbr_3y_p65 = float(pbr_series.quantile(0.65))
        pbr_3y_p90 = float(pbr_series.quantile(0.90))

    if pbr_5y_max is None and not df_week.empty and official_bps and official_bps > 0:
        w5y = df_week.tail(260)
        if rerating_date:
            try:
                rr_dt = pd.to_datetime(rerating_date)
                w_post = df_week[df_week["date"] >= rr_dt]
                if len(w_post) >= 16:
                    w5y = w_post
            except Exception:
                pass
        pbr_s5 = w5y["close"] / official_bps
        pbr_5y_min = float(pbr_s5.min())
        pbr_5y_max = float(pbr_s5.max())
        pbr_5y_median = float(pbr_s5.median())
        pbr_5y_mean = float(pbr_s5.mean())
        pbr_5y_p20 = float(pbr_s5.quantile(0.20))
        pbr_5y_p65 = float(pbr_s5.quantile(0.65))
        pbr_5y_p90 = float(pbr_s5.quantile(0.90))
        if curr_price > 0:
            _cpbr_rk2 = float(curr_price) / float(official_bps)
            pbr_5y_pct_rank = round(float((pbr_s5 <= _cpbr_rk2).mean()) * 100.0, 1)

    if per_3y_max is None and not df_week.empty and official_eps and official_eps > 0:
        w3y = df_week.tail(156)
        if rerating_date:
            try:
                rr_dt = pd.to_datetime(rerating_date)
                w_post = df_week[df_week["date"] >= rr_dt]
                if len(w_post) >= 16:
                    w3y = w_post
            except Exception as _exc:
                record_warning('--rerating-date unusable in section2 PER fallback (date ignored)', _exc, 'degraded')
        per_series = w3y["close"] / official_eps
        per_3y_max = float(per_series.max())
        per_3y_mean = float(per_series.mean())
        per_3y_p20 = float(per_series.quantile(0.20))
        per_3y_p65 = float(per_series.quantile(0.65))
        per_3y_p90 = float(per_series.quantile(0.90))

    if curr_roe is None and official_eps is not None and official_bps and official_bps > 0:
        curr_roe = (official_eps / official_bps) * 100.0

    # [PATCH v5.2.1 #2] Detect one-off tax credit / non-operating gain inflating headline ROE above 8.5%
    if (
        curr_roe is not None
        and core_nopat_roe is not None
        and (curr_roe - core_nopat_roe >= 3.0)
        and (curr_roe >= 8.5)
        and (core_nopat_roe < 8.5)
    ):
        roe_non_op_distortion = True
        roe_distortion_note = (
            f"⚠️ [일회성 영업외/법인세수익 ROE 착시 차단]: 표면 ROE {curr_roe:.2f}% vs "
            f"본업 NOPAT ROE {core_nopat_roe:.2f}% (격차 +{curr_roe - core_nopat_roe:.2f}%p) ➔ "
            f"가치함정·수익성 판정에 본업 NOPAT ROE({core_nopat_roe:.2f}%) 우선 적용"
        )

    w_ma20 = (
        float(df_week["close"].rolling(20).mean().iloc[-1])
        if len(df_week) >= 20
        else curr_price
    )
    w_ma60 = (
        float(df_week["close"].rolling(60).mean().iloc[-1])
        if len(df_week) >= 60
        else curr_price
    )
    is_weekly_aligned = w_ma20 >= w_ma60
    align_str = (
        f"정배열 (20주선 {w_ma20:,.0f}원 ≥ 60주선 {w_ma60:,.0f}원) 📈"
        if is_weekly_aligned
        else f"역배열 (20주선 {w_ma20:,.0f}원 < 60주선 {w_ma60:,.0f}원) 📉"
    )

    print(f"    - 데이터 소스: {src if src else '네이버 공식 벤치마크 + 주봉 시계열 폴백'}")
    print(f"    - 지배주주 순이익 귀속률:   {controlling_ratio_pct:.1f}% (연결 순이익 대비 지배주주 귀속 비율 — 시나리오 EPS 산출 시 필수 곱셈!)")
    print(f"    - 최근 2년 누적 EPS 증감률: {f'{eps_2y_chg:+.2f}%' if eps_2y_chg is not None else 'N/A (단기 시계열 폴백)'}" + (f" (본업 OP 2년 증감률: {core_op_2y_chg:+.2f}%)" if core_op_2y_chg is not None else ""))
    print(f"    - 최근 2년 누적 BPS 증감률: {f'{bps_2y_chg:+.2f}%' if bps_2y_chg is not None else 'N/A (단기 시계열 폴백)'}")
    print(f"    - 최근 영업이익 YoY 추이:   {op_yoy_detail}")
    print(f"    - 최근 분기 EPS QoQ 추이:  {qoq_eps_detail}")
    print(f"    - 📊 [직전 분기 대비(QoQ) 종합]: {qoq_summary_str}")
    print(f"    - 🚨 [가설 약화/반증 기준(Kill-Switch)]: {kill_switch_guide}")
    core_roe_str = f" | 본업 NOPAT ROE: {core_nopat_roe:.2f}%" if core_nopat_roe is not None else ""
    print(f"    - 현재 ROE (지배주주 기준): {f'{curr_roe:.2f}%' if curr_roe is not None else 'N/A'}{core_roe_str}" + (f" (5년 중위 Mid-Cycle ROE: {mid_cycle_roe:.2f}%)" if mid_cycle_roe is not None else ""))
    if roe_non_op_distortion:
        print(f"    - {roe_distortion_note}")

    if pbr_3y_max is not None:
        cyc_str = f" (10년 풀사이클 최고 {pbr_cycle_max:.2f}배)" if pbr_cycle_max is not None else ""
        print(
            f"    - 과거 3년 PBR 밴드: 최고 {pbr_3y_max:.2f}배{cyc_str} | 평균 {pbr_3y_mean:.2f}배 | 하위20% {pbr_3y_p20:.2f}배 | 상위65% {pbr_3y_p65:.2f}배 | 상위90% {pbr_3y_p90:.2f}배"
        )
    if pbr_5y_max is not None:
        print(
            f"    - 과거 5년(60M) PBR 밴드: 최저 {pbr_5y_min:.2f}배 | 하위20% {pbr_5y_p20:.2f}배 | 중앙값 {pbr_5y_median:.2f}배 | 상위65% {pbr_5y_p65:.2f}배 | 상위90% {pbr_5y_p90:.2f}배 | 최고 {pbr_5y_max:.2f}배"
        )
    if per_3y_max is not None:
        print(
            f"    - 과거 3년 PER 밴드: 최고 {per_3y_max:.2f}배 | 평균 {per_3y_mean:.2f}배 | 하위20% {per_3y_p20:.2f}배 | 상위65% {per_3y_p65:.2f}배 | 상위90% {per_3y_p90:.2f}배"
        )
    print(f"    - 주봉 20MA vs 60MA 배열:  {align_str}")

    has_bubble_or_stagnant_bps = (pbr_3y_max is not None and pbr_3y_max >= 2.8) or (
        pbr_cycle_max is not None
        and pbr_cycle_max >= 2.8
        and (bps_2y_chg is None or bps_2y_chg < 15.0)
    )
    eff_roe_for_trap = core_nopat_roe if roe_non_op_distortion else curr_roe
    if roe_non_op_distortion and core_op_2y_chg is not None:
        eff_eps_2y_for_trap = min(eps_2y_chg, core_op_2y_chg) if eps_2y_chg is not None else core_op_2y_chg
    else:
        eff_eps_2y_for_trap = eps_2y_chg

    is_type_b_raw = (
        has_bubble_or_stagnant_bps
        and (eff_eps_2y_for_trap is not None and eff_eps_2y_for_trap <= -30.0)
        and (eff_roe_for_trap is not None and eff_roe_for_trap < 8.5)
    )

    # [PATCH v5.2.1 / v5.2.2] 5-Gate High-Fixed-Cost CapEx Candidate Check + User Override / Dual-Split Architecture:
    # - value_trap_override is True  (--value-trap):    User confirmed Structural Value Trap -> lock BOTH B & A + SOP to Type B
    # - value_trap_override is False (--no-value-trap): User confirmed Non-Trap -> unlock BOTH B & A + SOP to 5Y Cycle (Type A-2) / Normal A
    # - value_trap_override is None  (default):         When is_type_b_raw triggers, DO NOT force one side mechanically!
    #                                                   Split cleanly: Model B = Value Trap anchor / Model A = 5Y Cycle Normalized + Step 1.3
    #                                                   so the investor studies both side-by-side before confirming --no-value-trap / --value-trap.
    is_mfg_capex_sector = str(sector_type or "A").upper() in ("A", "B", "B2")
    high_fixed_verified = (fixed_cost_ratio is not None and float(fixed_cost_ratio) >= 35.0)
    has_spare_capa = (capa_util_pct is None or float(capa_util_pct) == 0.0 or float(capa_util_pct) < 85.0)
    proven_mid_cycle_roe = (mid_cycle_roe is not None and float(mid_cycle_roe) >= 10.0)
    op_alive_or_recovering = (
        (ttm_op_now_val is not None and ttm_op_now_val > 0)
        or (str(util_trend or "").strip().lower() in ("up", "상승", "개선"))
        or (op_yoy_used is not None and op_yoy_used >= 0.0)
    )
    is_type_a2_candidate = bool(
        is_type_b_raw
        and is_mfg_capex_sector
        and high_fixed_verified
        and bool(capa_expand)
        and has_spare_capa
        and proven_mid_cycle_roe
        and op_alive_or_recovering
    )

    if value_trap_override is True:
        value_trap_mode = "confirmed_type_b"
        is_dual_split = False
        is_type_b = True
        is_type_a2_capex_trough = False
    elif value_trap_override is False:
        value_trap_mode = "confirmed_non_trap"
        is_dual_split = False
        is_type_b = False
        is_type_a2_capex_trough = bool(is_type_b_raw)
    elif is_type_b_raw:
        value_trap_mode = "dual_split_review"
        is_dual_split = True
        is_type_b = True  # B-anchor & SOP stay defensively guarded until user confirms --no-value-trap
        is_type_a2_capex_trough = False
    else:
        value_trap_mode = "normal_type_a"
        is_dual_split = False
        is_type_b = False
        is_type_a2_capex_trough = False

    roe_lbl = (
        f"본업 NOPAT ROE({eff_roe_for_trap:.2f}%, 표면 {curr_roe:.2f}% 보정)"
        if (roe_non_op_distortion and eff_roe_for_trap is not None and curr_roe is not None)
        else (f"현재 ROE({eff_roe_for_trap:.2f}%)" if eff_roe_for_trap is not None else "ROE N/A")
    )
    eps2y_str = f"{eff_eps_2y_for_trap:+.1f}%" if eff_eps_2y_for_trap is not None else "N/A"
    peak_pbr_desc = (
        f"과거 3년 최고 PBR({pbr_3y_max:.2f}배 ≥ 2.8배)"
        if (pbr_3y_max is not None and pbr_3y_max >= 2.8)
        else (
            f"사이클 최고 PBR({pbr_cycle_max:.2f}배 ≥ 2.8배 & 2년 BPS 증감 {bps_2y_chg:+.1f}% < +15%)"
            if (pbr_cycle_max is not None and bps_2y_chg is not None)
            else "고점 PBR 이력"
        )
    )

    # [NEW v5.3] 3-Tier Cycle Level Position (separate from Value Trap & OP Slope!)
    eps_vs_5y_med = (
        round(float(curr_eps_used) / float(mid_cycle_eps), 2)
        if (curr_eps_used and mid_cycle_eps and float(mid_cycle_eps) > 0)
        else None
    )
    high_ops = bool(
        (op_vs_5y_med is not None and op_vs_5y_med >= 1.35)
        or (rev_vs_5y_med is not None and rev_vs_5y_med >= 1.30)
        or (eps_vs_5y_med is not None and eps_vs_5y_med >= 1.35)
    )
    extreme_ops = bool(
        (op_vs_5y_med is not None and op_vs_5y_med >= 1.50)
        or (rev_vs_5y_med is not None and rev_vs_5y_med >= 1.50)
    )
    low_ops = bool(
        (op_vs_5y_med is not None and op_vs_5y_med <= 0.80)
        or (eff_roe_for_trap is not None and mid_cycle_roe is not None and eff_roe_for_trap <= mid_cycle_roe - 4.0)
        or (pbr_5y_pct_rank is not None and pbr_5y_pct_rank <= 25.0)
    )
    if extreme_ops or (high_ops and (pbr_5y_pct_rank is None or pbr_5y_pct_rank >= 65.0)):
        cycle_level_code = "near_peak"
        cycle_level_label = "🟠 사이클 고점 부근 (5년 중위 상단)"
    elif low_ops or is_type_b_raw:
        cycle_level_code = "trough"
        cycle_level_label = "🟢 사이클 저점 부근 (5년 중위 하단)"
    else:
        cycle_level_code = "mid"
        cycle_level_label = "🟡 사이클 중간 궤도 (5년 중위권)"

    cyc_lvl_parts = []
    if rev_vs_5y_med is not None:
        cyc_lvl_parts.append(f"매출 5Y중위×{rev_vs_5y_med:.2f}배")
    if op_vs_5y_med is not None:
        cyc_lvl_parts.append(f"OP 5Y중위×{op_vs_5y_med:.2f}배")
    if eps_vs_5y_med is not None:
        cyc_lvl_parts.append(f"EPS 5Y중위×{eps_vs_5y_med:.2f}배")
    if pbr_5y_pct_rank is not None:
        cyc_lvl_parts.append(f"5Y PBR 백분위 {pbr_5y_pct_rank:.0f}%")
    cycle_level_detail = " · ".join(cyc_lvl_parts) if cyc_lvl_parts else "5년 시계열 부족 (3년 밴드 참조)"

    if value_trap_mode == "confirmed_type_b":
        verdict = "🔴 [유형 B 확정 (사용자 --value-trap): 구조적 버블 붕괴 가치함정]"
        action_guide = (
            f"사용자 수동 확정(--value-trap) | {peak_pbr_desc} + 2년 누적 이익({eps2y_str}) + {roe_lbl}\n"
            f"      ➔ 🛡️대안 B · 🚀대안 A 모두 과거 호황 멀티플 전면 폐기 | Bear 지지선 = PBR 0.70배 청산가치({(official_bps or curr_bps_used or 0)*0.70:,.0f}원) 고정 | 신규 매수 원천 보류!"
        )
    elif value_trap_mode == "dual_split_review":
        cand_tag = " (선투자·고고정비 후보)" if is_type_a2_candidate else ""
        verdict = f"⚖️ [가치함정 경보 — A/B안 완전 분리 판독{cand_tag}]"
        cand_hint = (
            f"• 선투자 후보 신호: Type {str(sector_type).upper()} 고고정비({float(fixed_cost_ratio):.1f}%) + CapEx 증설 + Mid-Cycle ROE({mid_cycle_roe:.1f}% ≥ 10%)\n      "
            if is_type_a2_candidate
            else ""
        )
        action_guide = (
            f"{peak_pbr_desc} + 2년 누적 이익({eps2y_str} ≤ -30%) + {roe_lbl} < 8.5% 경보 감지!\n"
            f"      {cand_hint}➔ 기계적 단정 대신 [🛡️대안 B = 유형 B 가치함정 보수적 닻] vs [🚀대안 A = 5년(60M) 사이클 정상화 + Step 1.3 영업레버리지]를 완전 분리 병기합니다.\n"
            f"      ➔ 기업 스터디 후 최종 확정 시: 비함정 턴어라운드면 `--no-value-trap`, 진짜 구조적 함정이면 `--value-trap`으로 재실행하십시오!"
        )
    elif value_trap_mode == "confirmed_non_trap":
        if is_type_a2_capex_trough:
            verdict = "🔄 [유형 A-2 확정 (사용자 --no-value-trap): 가치함정 해제 · 5년 사이클 정상화]"
            action_guide = (
                f"사용자 수동 확정(--no-value-trap) | 표면 저ROE({roe_lbl})·2년 이익감소({eps2y_str})를 일시적 선투자/사이클 저점으로 판단\n"
                f"      ➔ 🛡️대안 B · 🚀대안 A 및 마스터 SOP 모두 유형 B 페널티 해제 & 5년(60M) 사이클 PBR 밴드 적용 (단, 분기 OP 급반등 전 Track 2 추격매수는 차단)"
            )
        else:
            verdict = "🟢 [유형 A 확정 (사용자 --no-value-trap): 정상 영업 궤도]"
            action_guide = "사용자 수동 확정(--no-value-trap) ➔ 정상 유형 A 밸류에이션 및 마스터 SOP 가동"
    else:
        if cycle_level_code == "near_peak":
            verdict = "🟢 [유형 A (비함정 정상) | 🟠 사이클 고점 부근 경계]"
        elif cycle_level_code == "trough":
            verdict = "🟢 [유형 A (비함정 정상) | 🟢 사이클 저점 부근]"
        else:
            verdict = "🟢 [유형 A (비함정 정상) | 🟡 사이클 중간 궤도]"
        reasons = []
        if bps_2y_chg is not None and bps_2y_chg >= 15.0:
            reasons.append(f"2년 누적 BPS 증감률 {bps_2y_chg:+.1f}% (≥ +15%)")
        if pbr_3y_max is not None and pbr_3y_max < 2.8:
            reasons.append(f"과거 3년 최고 PBR {pbr_3y_max:.2f}배 (< 2.8배)")
        if eff_roe_for_trap is not None and eff_roe_for_trap >= 8.5:
            reasons.append(f"현재 ROE {eff_roe_for_trap:.2f}% (≥ 8.5% 건전)")
        if eff_eps_2y_for_trap is not None and eff_eps_2y_for_trap > -30.0:
            reasons.append(f"2년 EPS 증감률 {eff_eps_2y_for_trap:+.1f}% (> -30% 방어)")
        reason_str = " / ".join(reasons) if reasons else "구조적 버블 붕괴 요건 미해당"
        action_guide = (
            f"판정 근거: {reason_str}\n"
            f"      ➔ 가치함정 멀티플 페널티 면제 & Bear 지하실(하위 20% PBR/배당) 보호막 정상 가동"
        )

    print(f"\n    ▶ Section 2 최종 판정: {verdict}")
    print(f"      {action_guide}")

    return {
        "is_type_b": is_type_b,
        "is_type_b_raw": is_type_b_raw,
        "is_dual_split": is_dual_split,
        "is_type_a2_candidate": is_type_a2_candidate,
        "is_type_a2_capex_trough": is_type_a2_capex_trough,
        "value_trap_override": value_trap_override,
        "value_trap_mode": value_trap_mode,
        "verdict": verdict,
        "latest_quarter_label": latest_quarter_label,
        "cycle_level_code": cycle_level_code,
        "cycle_level_label": cycle_level_label,
        "cycle_level_detail": cycle_level_detail,
        "mid_cycle_rev_eok": mid_cycle_rev_eok,
        "mid_cycle_op_eok": mid_cycle_op_eok,
        "curr_rev_ttm_eok": curr_rev_ttm_eok,
        "curr_op_ttm_eok": curr_op_ttm_eok,
        "rev_vs_5y_med": rev_vs_5y_med,
        "op_vs_5y_med": op_vs_5y_med,
        "eps_vs_5y_med": eps_vs_5y_med,
        "mid_cycle_fcf_est_eok": mid_cycle_fcf_est_eok,
        "pbr_5y_pct_rank": pbr_5y_pct_rank,
        "controlling_ratio_pct": controlling_ratio_pct,
        "qoq_eps_positive": qoq_eps_positive,
        "qoq_eps_detail": qoq_eps_detail,
        "qoq_rev_pct": qoq_rev_pct,
        "qoq_op_pct": qoq_op_pct,
        "qoq_summary_str": qoq_summary_str,
        "yoy_quarter_summary_str": yoy_quarter_summary_str,
        "ttm_summary_str": ttm_summary_str,
        "rev_yoy_q": rev_yoy_q,
        "rev_yoy_ttm": rev_yoy_ttm,
        "opm_q_now": opm_q_now,
        "opm_q_prev_yoy": opm_q_prev_yoy,
        "opm_yoy_diff_pctp": opm_yoy_diff_pctp,
        "opm_ttm_now": opm_ttm_now,
        "opm_yoy_ttm_diff_pctp": opm_yoy_ttm_diff_pctp,
        "q_opm_latest": q_opm_latest,
        "q_opm_d1": q_opm_d1,
        "q_opm_accel": q_opm_accel,
        "q_opm_score_kc": q_opm_score_kc,
        "op_kill_floor_eok": op_kill_floor_eok,
        "op_2q_sum_kill_floor_eok": op_2q_sum_kill_floor_eok,
        "eps_kill_floor": eps_kill_floor,
        "kill_switch_tier1_kpi": kill_switch_tier1_kpi,
        "kill_switch_guide": kill_switch_guide,
        "eps_2y_chg": eps_2y_chg,
        "core_op_2y_chg": core_op_2y_chg,
        "bps_2y_chg": bps_2y_chg,
        "op_yoy_q": op_yoy_q,
        "op_yoy_ttm": op_yoy_ttm,
        "op_yoy_used": op_yoy_used,
        "op_yoy_detail": op_yoy_detail,
        "curr_roe": curr_roe,
        "core_nopat_roe": core_nopat_roe,
        "eff_roe_for_trap": eff_roe_for_trap,
        "core_eps_ttm": core_eps_ttm,
        "roe_non_op_distortion": roe_non_op_distortion,
        "roe_distortion_note": roe_distortion_note,
        "mid_cycle_roe": mid_cycle_roe,
        "mid_cycle_eps": mid_cycle_eps,
        "pbr_cycle_max": pbr_cycle_max,
        "pbr_3y_max": pbr_3y_max,
        "pbr_3y_mean": pbr_3y_mean,
        "pbr_3y_p20": pbr_3y_p20,
        "pbr_3y_p65": pbr_3y_p65,
        "pbr_3y_p90": pbr_3y_p90,
        "pbr_5y_min": pbr_5y_min,
        "pbr_5y_max": pbr_5y_max,
        "pbr_5y_median": pbr_5y_median,
        "pbr_5y_mean": pbr_5y_mean,
        "pbr_5y_p20": pbr_5y_p20,
        "pbr_5y_p65": pbr_5y_p65,
        "pbr_5y_p90": pbr_5y_p90,
        "per_3y_max": per_3y_max,
        "per_3y_mean": per_3y_mean,
        "per_3y_p20": per_3y_p20,
        "per_3y_p65": per_3y_p65,
        "per_3y_p90": per_3y_p90,
        "curr_eps_used": official_eps or curr_eps_used,
        "curr_bps_used": official_bps or curr_bps_used,
    }


def compute_section3_stock_nature_and_tp1(
    stock_code,
    corp_name,
    bench,
    df_week,
    df_day,
    sec2_res,
    curr_price,
    base_target=None,
    bull_target=None,
    scurve_override=None,
    dart_exposure=None,
    forward_eps=None,
    expected_dps=0.0,
    early_ignition=False,
    forward_eps_g=None,
    sector_type="A",
    sotp_res=None,
    regime_res=None,
    rerating_date=None,
    step1_2_res=None,
    step1_8_res=None,
    distb_shares=0,
    sec8_res=None,
    tech_snap=None,
    ev_implied_g=None,
    mid_cycle_g_ev_pct=None,
    dart_ts=None,
    bm_slope_params=None,
    step1_3_res=None,
    semi_capex_params=None,
    step1_3_capex_res=None,
):
    """
    (B) Section 3 종목 체질 판별, 사이클주 '피크 이익 × 높은 멀티플' 함정 차단(Peak-Cycle Trap Guard),
    Forward BPS 계산, [대안 B(순수 DART 기준 닻) vs 대안 A (v5.2 Step 1.3 BM 핵심인자 선행 OP 기울기 + S-Curve 10% 변곡점·구조적 병목 + K-주주환원 반영)] 목표가 병기 자동 산출
    """
    print("\n======================================================================")
    print("🎯 [Phase 3 - Section 3] 종목 체질 · 사이클 피크 함정 차단 · [대안 B vs 대안 A (v5.2)] 목표가 산출")
    print("======================================================================")

    w52 = df_week.tail(52)
    high_52w_close = float(w52["close"].max())
    low_52w_close = float(w52["close"].min())
    high_52w_intraday = float(w52["high"].max())
    low_52w_intraday = float(w52["low"].min())

    range_52w_close_pct = (
        ((high_52w_close / low_52w_close) - 1.0) * 100.0 if low_52w_close > 0 else 0.0
    )
    range_52w_intraday_pct = (
        ((high_52w_intraday / low_52w_intraday) - 1.0) * 100.0 if low_52w_intraday > 0 else 0.0
    )

    w3y_close = df_week.tail(156)["close"]
    win_len = min(52, max(1, len(w3y_close)))
    roll_max = w3y_close.rolling(52, min_periods=win_len).max()
    roll_min = w3y_close.rolling(52, min_periods=win_len).min()
    roll_range = ((roll_max / roll_min.replace(0, np.nan)) - 1.0) * 100.0
    roll_tail = roll_range.dropna().tail(104)
    median_52w_range_pct = (
        float(roll_tail.median()) if not roll_tail.empty else range_52w_close_pct
    )

    effective_52w_range = min(range_52w_close_pct, median_52w_range_pct)
    range_52w_pct = range_52w_close_pct

    bps = bench.get("bps") or sec2_res.get("curr_bps_used") or 0
    raw_trailing_eps = bench.get("eps") or sec2_res.get("curr_eps_used") or 0
    core_eps_ttm_s2 = sec2_res.get("core_eps_ttm")
    if sec2_res.get("roe_non_op_distortion") and core_eps_ttm_s2 is not None and float(core_eps_ttm_s2) > 0:
        trailing_eps = float(core_eps_ttm_s2)
    else:
        trailing_eps = raw_trailing_eps

    # [PATCH v5.1 Consistency Fix #1] Suspend optimistic forward_eps when stock is in weekly Grade-C downtrend
    w_swing_grade_pre = (tech_snap or {}).get("w_swing_grade")
    forward_eps_suspended = False
    if forward_eps is not None and forward_eps > 0 and w_swing_grade_pre == "C":
        forward_eps_suspended = True
        print(
            f"    - 🚨 [주봉 C등급 하락추세 낙관치 차단]: 현재 주봉 스윙 {w_swing_grade_pre}등급"
            f"({(tech_snap or {}).get('w_swing_score', 0)}점)이므로 추정 forward_eps({forward_eps:,.0f}원) 반영을 일시 정지하고 "
            f"확정 TTM EPS({trailing_eps:,.0f}원) · 현행 BPS({bps:,.0f}원)로 회귀합니다."
        )
    eff_forward_eps = None if forward_eps_suspended else forward_eps

    eps = eff_forward_eps if (eff_forward_eps is not None and eff_forward_eps > 0) else trailing_eps
    curr_pbr = (curr_price / bps) if bps > 0 else (bench.get("pbr") or 0)

    if (
        eff_forward_eps is not None
        and bps > 0
        and trailing_eps > 0
        and eff_forward_eps > bps * 0.55
        and (eff_forward_eps / trailing_eps) >= 3.5
    ):
        split_factor = round(eff_forward_eps / trailing_eps)
        if split_factor >= 3:
            eps = round(eff_forward_eps / split_factor, 1)
            expected_dps = round(float(expected_dps or 0.0) / split_factor, 1)

    forward_bps = bps
    if eff_forward_eps is not None and bps > 0:
        retained_eps = max(0.0, float(eps) - float(expected_dps or 0.0))
        forward_bps = round(bps + retained_eps)

    is_low_vol_box = (effective_52w_range < 36.0) and (0 < curr_pbr < 1.35)

    per_p20 = sec2_res.get("per_3y_p20") or 8.0
    per_p65 = sec2_res.get("per_3y_p65") or 12.0
    per_p90 = sec2_res.get("per_3y_p90") or 16.0
    pbr_p20 = sec2_res.get("pbr_3y_p20") or 0.75
    pbr_p65 = sec2_res.get("pbr_3y_p65") or 1.20
    pbr_p90 = sec2_res.get("pbr_3y_p90") or 1.80

    eff_per_p65 = (
        min(per_p65, 18.0)
        if (eff_forward_eps is not None and trailing_eps > 0 and eps > trailing_eps * 1.25 and per_p65 > 22.0)
        else per_p65
    )
    eff_per_p90 = (
        min(per_p90, 24.0)
        if (eff_forward_eps is not None and trailing_eps > 0 and eps > trailing_eps * 1.25 and per_p90 > 28.0)
        else per_p90
    )

    # [PATCH v4.2.1 #2 + v5.1 Consistency Fix #2] Cyclical Peak Guard with 3-Factor Non-Overheated Ramp-Up Exemption
    sc_info_pre = _detect_scurve_phase2_status(
        stock_code,
        corp_name=corp_name or bench.get("stock_name"),
        scurve_override=scurve_override,
        dart_exposure_override=dart_exposure,
        early_ignition=early_ignition,
    )
    mid_cycle_eps = sec2_res.get("mid_cycle_eps")
    mid_cycle_roe = sec2_res.get("mid_cycle_roe")
    curr_roe = (
        sec2_res.get("eff_roe_for_trap")
        if (sec2_res.get("roe_non_op_distortion") and sec2_res.get("eff_roe_for_trap") is not None)
        else sec2_res.get("curr_roe")
    )
    qoq_op_pct = sec2_res.get("qoq_op_pct")
    op_yoy_pre = sec2_res.get("op_yoy_used")
    opm_shift = (regime_res or {}).get("opm_shift_pctp")
    sec_u_s3 = str(sector_type or "A").upper()
    is_cyclical_sector = sec_u_s3 in ("A", "B", "B2")

    # Genuine Structural Re-rating exemption: Post-Rerating date specified OR (S-Curve Phase 2 + OPM level shift >= +4.0%p)
    # AND quarterly operating profit is NOT breaking down (QoQ >= -10%)
    qoq_intact = (qoq_op_pct is None) or (qoq_op_pct >= -10.0)
    is_structural_rerating = bool(
        qoq_intact
        and (
            rerating_date is not None
            or (sc_info_pre.get("is_phase2") and opm_shift is not None and opm_shift >= 4.0)
        )
    )

    # 3-Factor Non-Overheated Ramp-Up Exemption:
    # Exempt ONLY when (1) Earnings actively accelerate with solid EPS/ROE quality,
    # (2) Expectations NOT overheated (Reverse DCF EV g <= +12% — or if ev_implied_g is None, strict low/mid 3Y PBR band),
    # AND (3) Supply/Demand NOT overheated (Weekly MFI < 75 & 12W Max MFI < 80).
    w_mfi14_pre = float((tech_snap or {}).get("w_mfi14", 50.0))
    w_mfi12max_pre = float((tech_snap or {}).get("w_mfi14_12w_max", 50.0))
    qoq_eps_pos_pre = sec2_res.get("qoq_eps_positive")
    is_rampup_earnings = (
        (qoq_op_pct is not None and qoq_op_pct >= 15.0)
        and (op_yoy_pre is not None and op_yoy_pre >= 20.0)
        and (trailing_eps > 0)
        and (qoq_eps_pos_pre is not False)
        and (curr_roe is None or curr_roe >= 8.5)
    )
    pbr_3y_mean_pre = sec2_res.get("pbr_3y_mean") or pbr_p65
    pbr_band_pos_pre = (
        ((curr_pbr - pbr_p20) / max(pbr_p90 - pbr_p20, 0.1)) * 100.0
        if (curr_pbr > 0 and pbr_p90 > pbr_p20)
        else None
    )
    if ev_implied_g is not None:
        ev_g_not_overheated = ev_implied_g <= 12.0
    else:
        # Close ev_implied_g=None loophole: FCF-deficit/uncomputed stocks pass ONLY if PBR sits strictly in lower-half 3Y band
        ev_g_not_overheated = bool(
            curr_pbr > 0
            and curr_pbr <= pbr_3y_mean_pre
            and (pbr_band_pos_pre is None or pbr_band_pos_pre <= 50.0)
        )
    mfi_not_overheated = (w_mfi14_pre < 75.0) and (w_mfi12max_pre < 80.0)
    pbr_not_overheated = (curr_pbr <= 0) or (curr_pbr < pbr_p90 * 0.95)
    # [NEW v5.3] High-Cycle-Level Guard on Ramp-Up Exemption:
    # Even before QoQ breaks down, if operational scale is already >=1.50x 5Y median (or Mid-Cycle EV g > +15%)
    # AND 5Y PBR sits in the top quartile (>=75%), do NOT exempt from Step 3.0 Peak Guard!
    op_vs_5y_pre = sec2_res.get("op_vs_5y_med")
    rev_vs_5y_pre = sec2_res.get("rev_vs_5y_med")
    pbr_5y_rk_pre = sec2_res.get("pbr_5y_pct_rank")
    ops_near_peak_5y = bool(
        (op_vs_5y_pre is not None and float(op_vs_5y_pre) >= 1.50)
        or (rev_vs_5y_pre is not None and float(rev_vs_5y_pre) >= 1.50)
    )
    mid_cyc_g_hot = (mid_cycle_g_ev_pct is not None) and (float(mid_cycle_g_ev_pct) > 15.0)
    pbr_5y_top_quartile = (pbr_5y_rk_pre is not None) and (float(pbr_5y_rk_pre) >= 75.0)
    cycle_peak_level_blocked = bool(pbr_5y_top_quartile and (ops_near_peak_5y or mid_cyc_g_hot))

    is_non_overheated_rampup = bool(
        is_rampup_earnings
        and ev_g_not_overheated
        and mfi_not_overheated
        and pbr_not_overheated
        and not cycle_peak_level_blocked
    )

    is_peak_earnings = False
    peak_trap_reason = ""
    eps_for_valuation = eps

    if is_cyclical_sector and not is_structural_rerating and not is_non_overheated_rampup:
        if cycle_peak_level_blocked:
            is_peak_earnings = True
            _lvl_parts = []
            if op_vs_5y_pre is not None and float(op_vs_5y_pre) >= 1.50:
                _lvl_parts.append(f"OP 5Y중위×{float(op_vs_5y_pre):.2f}배")
            if rev_vs_5y_pre is not None and float(rev_vs_5y_pre) >= 1.50:
                _lvl_parts.append(f"매출 5Y중위×{float(rev_vs_5y_pre):.2f}배")
            if mid_cyc_g_hot:
                _lvl_parts.append(f"Mid-Cycle 역DCF EV {float(mid_cycle_g_ev_pct):+.1f}%>+15%")
            peak_trap_reason = (
                f"5년 사이클 고점 부근 수준 도달({' · '.join(_lvl_parts)} & 5Y PBR 백분위 {float(pbr_5y_rk_pre):.0f}%≥75%) ➔ "
                f"비과열 램프업 예외 차단 및 피크 멀티플 제한"
            )
        elif mid_cycle_eps and mid_cycle_eps > 0 and eps >= mid_cycle_eps * 1.35:
            is_peak_earnings = True
            peak_trap_reason = f"현재/추정 EPS({eps:,.0f}원) ≥ 5년 Mid-Cycle 중위 EPS({mid_cycle_eps:,.0f}원) × 1.35배 (단순 사이클 피크)"
        elif mid_cycle_roe and curr_roe and (curr_roe >= mid_cycle_roe + 5.0) and curr_roe >= 15.0:
            is_peak_earnings = True
            peak_trap_reason = f"현재 ROE({curr_roe:.1f}%) ≥ 5년 Mid-Cycle 중위 ROE({mid_cycle_roe:.1f}%) + 5.0%p (단순 사이클 피크)"
    elif mid_cycle_eps and mid_cycle_eps > 0 and eps >= mid_cycle_eps * 1.35 and (qoq_op_pct is not None and qoq_op_pct <= -15.0):
        # Universal Peak-Out Guard across ALL sectors (A~D) when earnings are high but QoQ OP drops <= -15%
        is_peak_earnings = True
        peak_trap_reason = f"전 업종(Type {sector_type}) 고점 피크아웃 경보: EPS({eps:,.0f}원) ≥ 5년 중위 × 1.35배 & 직전분기 영업이익 QoQ {qoq_op_pct:+.1f}% 둔화"

    if is_peak_earnings:
        compressed_base_per = min(eff_per_p65, max(per_p20 * 1.15, (per_p20 + (sec2_res.get("per_3y_mean") or 12.0)) / 2.0))
        compressed_bull_per = min(eff_per_p90, (sec2_res.get("per_3y_mean") or 14.0) * 1.10)
        eff_per_p65 = round(compressed_base_per, 2)
        eff_per_p90 = round(compressed_bull_per, 2)

    raw_pbr_10y_min = float((sec8_res or {}).get("pbr_min") or pbr_p20)
    raw_per_10y_min = float((sec8_res or {}).get("per_min") or per_p20)
    # Guard against pre-split data artifacts (>30% below 3Y p20) by bounding 10Y cycle trough at 0.82 * 3Y p20
    pbr_10y_min = raw_pbr_10y_min if raw_pbr_10y_min >= pbr_p20 * 0.70 else pbr_p20 * 0.88
    per_10y_min = raw_per_10y_min if raw_per_10y_min >= per_p20 * 0.70 else per_p20 * 0.88

    is_dual_split = bool(sec2_res.get("is_dual_split", False))
    is_type_b = bool(sec2_res.get("is_type_b", False))
    is_confirmed_type_b = bool(is_type_b and not is_dual_split)
    is_type_a2 = bool(sec2_res.get("is_type_a2_capex_trough", False)) and not is_type_b

    # [PATCH v5.1 Option A-2 #5] SOTP 20% Rule aligned with Section 8 Primary Metric Inheritance:
    # When non-operating assets >= 20% of Book/Market Cap (sotp_triggered), decompose PBR into
    # `(core_forward_bps * pbr_band) + recognized_non_op_per_share`, while respecting primary_metric (PER vs PBR).
    sotp_active = bool(sotp_res and sotp_res.get("sotp_triggered") and bps > 0)
    core_fwd_bps = float(forward_bps)
    non_op_per_sh = 0.0
    if sotp_active:
        core_bps_v = float(sotp_res.get("core_bps", bps))
        non_op_per_sh = max(0.0, (bps - core_bps_v) * (1.0 - float(sotp_res.get("non_op_haircut", 0.30))))
        retained_per_sh = max(0.0, float(forward_bps) - float(bps))
        core_fwd_bps = core_bps_v + retained_per_sh
        pbr_base_val = (core_fwd_bps * pbr_p65) + non_op_per_sh
        pbr_bull_val = (core_fwd_bps * pbr_p90) + non_op_per_sh
    else:
        pbr_base_val = forward_bps * pbr_p65 if forward_bps and forward_bps > 0 else 0
        pbr_bull_val = forward_bps * pbr_p90 if forward_bps and forward_bps > 0 else 0

    primary_m = (sec8_res or {}).get("primary_metric", "PBR")
    valuation_regime_mode = "type_a_normal"
    base_mult_base_str = f"{primary_m} 상위 65%"
    bull_mult_base_str = f"{primary_m} 상위 90%"
    bear_mult_label = "하방 지지선 (할증 0% 고정)"

    # Helper: 5Y (60M) Cycle Normalized PBR anchor (used for both Type A-2 confirmed AND Dual-Split Model A)
    # Filters out BOTH short-term recent spikes (via min(5Y p90, 3Y p90)) AND bygone 4-5Y dead bubbles (via 3Y p65 cap on Base).
    def _compute_5y_cycle_anchor():
        pbr_5y_p20 = sec2_res.get("pbr_5y_p20") or pbr_p20
        pbr_5y_med = sec2_res.get("pbr_5y_median") or sec2_res.get("pbr_5y_mean") or pbr_p65
        pbr_5y_p65 = sec2_res.get("pbr_5y_p65") or pbr_p65
        pbr_5y_p90 = sec2_res.get("pbr_5y_p90") or pbr_p90
        bear_p = max(0.80, min(float(pbr_5y_p20), float(pbr_p20), float(pbr_10y_min)))
        bull_p = min(float(pbr_5y_p90), float(pbr_p90))
        raw_5y_base = round((float(pbr_5y_med) + float(pbr_5y_p65)) / 2.0, 4)
        base_p = min(raw_5y_base, max(float(pbr_p65) * 1.10, float(pbr_p20) * 1.15), bull_p * 0.88)
        base_p = max(bear_p * 1.15, round(base_p, 4))
        if bull_p <= base_p * 1.10:
            bull_p = max(bull_p, round(base_p * 1.18, 4))
        bear_v = round((bps * bear_p) / 10) * 10 if bps > 0 else round(low_52w_close)
        if sotp_active:
            bv = (core_fwd_bps * base_p) + non_op_per_sh
            uv = (core_fwd_bps * bull_p) + non_op_per_sh
        else:
            bv = forward_bps * base_p if forward_bps and forward_bps > 0 else 0
            uv = forward_bps * bull_p if forward_bps and forward_bps > 0 else 0
        if primary_m == "PER" and eff_forward_eps is not None and eff_forward_eps > 0 and bv > 0:
            per_bv = eps_for_valuation * eff_per_p65
            per_uv = eps_for_valuation * eff_per_p90
            base_v = max(bear_v + 100, round(((per_bv + bv) / 2.0) / 10) * 10)
            bull_v = max(base_v + 100, round(((per_uv + uv) / 2.0) / 10) * 10)
            b_lbl = f"5년 PBR {base_p:.2f}x+FwdPER"
            u_lbl = f"5년 PBR {bull_p:.2f}x+FwdPER"
            w_fwd_5y = 0.5
        else:
            base_v = max(bear_v + 100, round(bv / 10) * 10) if bv > 0 else round(curr_price * 1.10)
            bull_v = max(base_v + 100, round(uv / 10) * 10) if uv > 0 else round(curr_price * 1.40)
            b_lbl = f"5년 PBR중립 {base_p:.2f}x"
            u_lbl = f"5년 PBR상단 {bull_p:.2f}x"
            w_fwd_5y = 0.0
        return bear_p, base_p, bull_p, bear_v, base_v, bull_v, b_lbl, u_lbl, w_fwd_5y

    dual_base_anchor_a = None
    dual_bull_anchor_a = None
    dual_base_lbl_a = ""
    dual_bull_lbl_a = ""
    # [v5.2.3 KR-Consensus] 대안 A 앵커 중 Forward EPS(PER) 기반 비중 (컨센서스 이중 가산 흡수용)
    fwd_eps_used = bool(eff_forward_eps is not None and eff_forward_eps > 0)
    fwd_eps_weight = 0.0

    # [v5.3] Explicit transparency metadata for band window, BPS/EPS basis, and PER/PBR weights
    applied_band_window = "3Y"
    applied_w_per = 0.0
    applied_w_pbr = 1.0
    bear_winning_basis = "52주 저점 폴백"
    bps_basis_lbl = f"FwdBPS {forward_bps:,.0f}원" if (forward_bps and bps and forward_bps != bps) else f"BPS {bps:,.0f}원"
    eps_basis_lbl = f"FwdEPS {eps_for_valuation:,.0f}원" if fwd_eps_used else f"TTMEPS {eps_for_valuation:,.0f}원"

    if is_type_b:
        # [PATCH v5.1 / v5.2.2] Value Trap Anchor for Model B (both confirmed Type B and Dual-Split Review):
        # Anchor Bear purely on Book Value (0.65~0.70x BPS), Base on PBR 3Y p20, Bull on PBR 3Y Mean.
        applied_band_window = "3Y(B함정) / 5Y(A정상화)" if is_dual_split else "3Y(가치함정)"
        applied_w_per, applied_w_pbr = 0.0, 1.0
        bear_mult_b = max(0.65, min(0.70, raw_pbr_10y_min if raw_pbr_10y_min >= 0.50 else 0.67))
        bear_auto_b = round((bps * bear_mult_b) / 10) * 10 if bps > 0 else round(low_52w_close)
        bear_winning_basis = f"청산 PBR {bear_mult_b:.2f}x × BPS {bps:,.0f}원"
        eff_trap_base_pbr = max(pbr_p20, 0.80)
        eff_trap_bull_pbr = max(sec2_res.get("pbr_3y_mean") or pbr_p65, pbr_p20 * 1.12)
        trap_base_pbr = bps * eff_trap_base_pbr if bps and bps > 0 else bear_auto_b * 1.12
        trap_bull_pbr = bps * eff_trap_bull_pbr if bps and bps > 0 else bear_auto_b * 1.28
        base_auto_b = max(bear_auto_b + 100, round(trap_base_pbr / 10) * 10)
        bull_auto_b = max(base_auto_b + 100, round(trap_bull_pbr / 10) * 10)
        if is_dual_split:
            a2_bear_p, a2_base_p, a2_bull_p, a2_bear_v, a2_base_v, a2_bull_v, a2_blbl, a2_ulbl, a2_wfwd = _compute_5y_cycle_anchor()
            dual_base_anchor_a = a2_base_v
            dual_bull_anchor_a = a2_bull_v
            fwd_eps_weight = a2_wfwd
            dual_base_lbl_a = a2_blbl
            dual_bull_lbl_a = a2_ulbl
            valuation_regime_mode = "dual_split_review"
            base_mult_base_str = f"🛡️B: 3Y PBR 하위20% {eff_trap_base_pbr:.2f}x(BPS {bps:,.0f}원) [가치함정]"
            bull_mult_base_str = f"🛡️B: 3Y PBR 평균 {eff_trap_bull_pbr:.2f}x(BPS {bps:,.0f}원) [가치함정]"
            bear_mult_label = f"🛡️B: 청산 PBR {bear_mult_b:.2f}x(BPS {bps:,.0f}원) [가치함정] (비함정 5Y 하방 {a2_bear_p:.2f}x={a2_bear_v:,}원)"
        else:
            valuation_regime_mode = "type_b_value_trap"
            base_mult_base_str = f"3Y PBR 하위 20% {eff_trap_base_pbr:.2f}x(BPS {bps:,.0f}원) [유형 B 확정]"
            bull_mult_base_str = f"3Y PBR 평균 {eff_trap_bull_pbr:.2f}x(BPS {bps:,.0f}원) [유형 B 확정]"
            bear_mult_label = f"청산가치 PBR {bear_mult_b:.2f}x(BPS {bps:,.0f}원) [유형 B 확정] (할증 0%)"
    elif is_type_a2:
        # [PATCH v5.2.1 / v5.2.2] Confirmed Non-Trap (--no-value-trap) on cyclical trough -> 5Y Cycle PBR for BOTH B & A!
        applied_band_window = "5Y"
        eff_a2_bear_pbr, eff_a2_base_pbr, eff_a2_bull_pbr, bear_auto_b, base_auto_b, bull_auto_b, a2_blbl, a2_ulbl, a2_wfwd = _compute_5y_cycle_anchor()
        fwd_eps_weight = a2_wfwd
        applied_w_per = 0.5 if a2_wfwd > 0 else 0.0
        applied_w_pbr = 1.0 - applied_w_per
        bear_winning_basis = f"5Y 하방 PBR {eff_a2_bear_pbr:.2f}x × BPS {bps:,.0f}원"
        valuation_regime_mode = "type_a2_capex_trough"
        base_mult_base_str = f"{a2_blbl}({bps_basis_lbl}) [유형 A-2 비함정 확정]"
        bull_mult_base_str = f"{a2_ulbl}({bps_basis_lbl}) [유형 A-2 비함정 확정]"
        bear_mult_label = f"5Y 하방 PBR {eff_a2_bear_pbr:.2f}x(BPS {bps:,.0f}원) (할증 0% 고정)"
    else:
        # [PATCH v5.1 Option A-2 #1] Pure Fundamental Bear Floor (ZERO dependency on curr_price):
        # Uses bounded cycle trough multiples (or midpoint with 3Y p20 for low-vol box stocks)
        # so Bear/Base/Bull stay 100% invariant to daily stock price fluctuations.
        applied_band_window = "3Y"
        eff_bear_pbr = (0.5 * (pbr_p20 + min(pbr_p20, pbr_10y_min))) if is_low_vol_box else min(pbr_p20, pbr_10y_min)
        eff_bear_per = (0.5 * (per_p20 + min(per_p20, per_10y_min))) if is_low_vol_box else min(per_p20, per_10y_min)
        bear_pbr_val = bps * eff_bear_pbr if bps and bps > 0 else 0
        bear_per_val = trailing_eps * eff_bear_per if trailing_eps and trailing_eps > 0 else 0
        bear_candidates = [v for v in (bear_pbr_val, bear_per_val) if v > 0]
        bear_auto_b = (
            round(min(bear_candidates) / 10) * 10 if bear_candidates else round(low_52w_close)
        )
        if bear_pbr_val > 0 and bear_per_val > 0:
            if bear_per_val <= bear_pbr_val:
                bear_winning_basis = f"min(PER {eff_bear_per:.2f}x={round(bear_per_val/10)*10:,}원, PBR {eff_bear_pbr:.2f}x={round(bear_pbr_val/10)*10:,}원) ➔ PER 채택"
            else:
                bear_winning_basis = f"min(PBR {eff_bear_pbr:.2f}x={round(bear_pbr_val/10)*10:,}원, PER {eff_bear_per:.2f}x={round(bear_per_val/10)*10:,}원) ➔ PBR 채택"
        elif bear_pbr_val > 0:
            bear_winning_basis = f"PBR 하단 {eff_bear_pbr:.2f}x × BPS {bps:,.0f}원"
        elif bear_per_val > 0:
            bear_winning_basis = f"PER 하단 {eff_bear_per:.2f}x × TTMEPS {trailing_eps:,.0f}원"

        per_base_val = eps_for_valuation * eff_per_p65 if eps_for_valuation and eps_for_valuation > 0 else 0
        per_bull_val = eps_for_valuation * eff_per_p90 if eps_for_valuation and eps_for_valuation > 0 else 0

        # If peak earnings trap is triggered and mid_cycle_eps is available, cap PER valuation by Mid-Cycle EPS * Mean PER
        if is_peak_earnings and mid_cycle_eps and mid_cycle_eps > 0:
            mean_per = sec2_res.get("per_3y_mean") or 12.0
            mid_cycle_base_val = mid_cycle_eps * mean_per
            if per_base_val > 0:
                per_base_val = min(per_base_val, mid_cycle_base_val * 1.15)

        pbr_dir_ok = float((sec8_res or {}).get("pbr_dir", 50.0)) >= 50.0
        per_dir_ok = float((sec8_res or {}).get("per_dir", 50.0)) >= 50.0

        # [NEW v5.4] Official Sector E (Financials: PBR-ROE & Capital-Return Anchor) & Sector F (Pharma/Bio: Cash-Earnings PER Anchor)
        fin_low_roe_capped = False
        eff_pbr_p65_used = pbr_p65
        if sec_u_s3 == "E" and pbr_base_val > 0:
            tsr_e = float((step1_8_res or {}).get("tsr_pct") or 0.0)
            pay_e = float((step1_8_res or {}).get("payout_ratio_pct") or 0.0)
            if curr_roe is not None and float(curr_roe) < 6.0 and tsr_e < 20.0 and pay_e < 25.0 and pbr_p65 > 0.85:
                eff_pbr_p65_used = 0.85
                fin_low_roe_capped = True
                if sotp_active:
                    pbr_base_val = (core_fwd_bps * eff_pbr_p65_used) + non_op_per_sh
                else:
                    pbr_base_val = forward_bps * eff_pbr_p65_used if forward_bps and forward_bps > 0 else 0

        if per_base_val > 0 and pbr_base_val > 0:
            if sec_u_s3 == "E":
                # Financial sector (증권·은행·보험): Book equity (BPS) & PBR-ROE relationship anchor (70% PBR / 30% PER)
                if primary_m == "PER" and not pbr_dir_ok:
                    w_per, w_pbr = 0.50, 0.50
                else:
                    w_per, w_pbr = 0.30, 0.70
            elif sec_u_s3 == "F":
                # Pharma / Bio sector: Weight operating cash earnings (PER 65~75%) over intangible-heavy book value
                if not pbr_dir_ok:
                    w_per, w_pbr = 0.75, 0.25
                else:
                    w_per, w_pbr = 0.65, 0.35
            elif primary_m == "PER" and not pbr_dir_ok:
                # PBR failed directional consistency (<50%): weight primary PER 70% + SOTP/Book PBR 30%
                w_per, w_pbr = 0.70, 0.30
            elif primary_m == "PBR" and (not per_dir_ok or sotp_active):
                # PBR is primary (or SOTP on a PBR-driven stock): weight SOTP/Book PBR 70% + PER 30%
                w_per, w_pbr = 0.30, 0.70
            else:
                w_per, w_pbr = 0.50, 0.50
            applied_w_per, applied_w_pbr = w_per, w_pbr
            base_auto_b = round((per_base_val * w_per + pbr_base_val * w_pbr) / 10) * 10
            bull_auto_b = round((per_bull_val * w_per + pbr_bull_val * w_pbr) / 10) * 10
            fwd_eps_weight = w_per if fwd_eps_used else 0.0
        elif per_base_val > 0:
            applied_w_per, applied_w_pbr = 1.0, 0.0
            base_auto_b = round(per_base_val / 10) * 10
            bull_auto_b = round(per_bull_val / 10) * 10
            fwd_eps_weight = 1.0 if fwd_eps_used else 0.0
        elif pbr_base_val > 0:
            applied_w_per, applied_w_pbr = 0.0, 1.0
            base_auto_b = round(pbr_base_val / 10) * 10
            bull_auto_b = round(pbr_bull_val / 10) * 10
        else:
            applied_w_per, applied_w_pbr = 0.0, 0.0
            base_auto_b = round(curr_price * 1.20)
            bull_auto_b = round(curr_price * 1.50)

        if bear_auto_b >= base_auto_b:
            bear_auto_b = round((base_auto_b * 0.75) / 10) * 10
            bear_winning_basis = f"Base×0.75 안전 하단 캡 ({bear_auto_b:,}원)"

        valuation_regime_mode = "type_a_peak_cap" if is_peak_earnings else ("type_e_financial_pbr_roe" if sec_u_s3 == "E" else ("type_f_pharma_bio" if sec_u_s3 == "F" else "type_a_normal"))
        sotp_tag = "[SOTP] " if sotp_active else ("[금융PBR-ROE] " if sec_u_s3 == "E" else ("[제약·바이오] " if sec_u_s3 == "F" else ""))
        fin_cap_tag = " [저ROE·저환원 PBR캡]" if fin_low_roe_capped else ""
        if applied_w_per > 0 and applied_w_pbr > 0:
            w_pbr_pct, w_per_pct = int(round(applied_w_pbr * 100)), int(round(applied_w_per * 100))
            if is_peak_earnings:
                base_mult_base_str = f"{sotp_tag}3Y 피크캡: PBR {eff_pbr_p65_used:.2f}x({bps_basis_lbl},{w_pbr_pct}%)+PER {eff_per_p65:.1f}x({eps_basis_lbl},{w_per_pct}%){fin_cap_tag}"
                bull_mult_base_str = f"{sotp_tag}3Y 피크캡: PBR {pbr_p90:.2f}x({bps_basis_lbl},{w_pbr_pct}%)+PER {eff_per_p90:.1f}x({eps_basis_lbl},{w_per_pct}%)"
            else:
                base_mult_base_str = f"{sotp_tag}3Y PBR p65 {eff_pbr_p65_used:.2f}x({bps_basis_lbl},{w_pbr_pct}%)+PER p65 {eff_per_p65:.1f}x({eps_basis_lbl},{w_per_pct}%){fin_cap_tag}"
                bull_mult_base_str = f"{sotp_tag}3Y PBR p90 {pbr_p90:.2f}x({bps_basis_lbl},{w_pbr_pct}%)+PER p90 {eff_per_p90:.1f}x({eps_basis_lbl},{w_per_pct}%)"
        elif applied_w_pbr > 0:
            tag_p = "3Y 피크캡 " if is_peak_earnings else "3Y "
            base_mult_base_str = f"{sotp_tag}{tag_p}PBR p65 {eff_pbr_p65_used:.2f}x({bps_basis_lbl}){fin_cap_tag}"
            bull_mult_base_str = f"{sotp_tag}{tag_p}PBR p90 {pbr_p90:.2f}x({bps_basis_lbl})"
        else:
            tag_p = "3Y 피크캡 " if is_peak_earnings else "3Y "
            base_mult_base_str = f"{tag_p}PER p65 {eff_per_p65:.1f}x({eps_basis_lbl})"
            bull_mult_base_str = f"{tag_p}PER p90 {eff_per_p90:.1f}x({eps_basis_lbl})"
        bear_mult_label = f"{bear_winning_basis} (할증 0%)"

    op_yoy = sec2_res.get("op_yoy_used")

    sc_info = _detect_scurve_phase2_status(
        stock_code,
        corp_name=corp_name or bench.get("stock_name"),
        scurve_override=scurve_override,
        dart_exposure_override=dart_exposure,
        early_ignition=early_ignition,
    )

    # [NEW v4.3 / v5.1 / v5.2 / v5.2.2] Use Step 1.3 BM Core Driver & Forward OP Slope (with 3-Layer Anti-Peak-Out Guardrails),
    # Step 1.2 3-Axis S-Curve, & Step 1.8 K-Return Multipliers.
    # Strictly applied ONLY to Model A (`🚀 대안 A`); Model B (`🛡️ 대안 B`) remains the pure untouched DART anchor!
    # In `dual_split_review`, Model A evaluates the Non-Trap Turnaround world (is_type_b=False), while Model B stays locked to Value Trap!
    sc_sell_triggered = bool((step1_2_res or {}).get("scurve_sell_triggered", False))
    sec2_for_model_a = dict(sec2_res, is_type_b=False) if is_dual_split else sec2_res
    if step1_3_res is None:
        _bm_kw = dict(bm_slope_params or {})
        step1_3_res = compute_step1_3_bm_op_slope(
            stock_code,
            corp_name or bench.get("stock_name") or stock_code,
            dart_ts or {},
            sec2_res=sec2_for_model_a,
            step1_2_res=step1_2_res,
            sector_type=sector_type,
            curr_pbr=curr_pbr,
            pbr_p90=pbr_p90,
            ev_implied_g=ev_implied_g,
            tech_snap=tech_snap,
            is_peak_trap=is_peak_earnings,
            sc_sell_triggered=sc_sell_triggered,
            **_bm_kw,
        )
    # [NEW v5.2.3 KR-Consensus] 컨센서스 Forward EPS ↔ Step 1.3 상방 기울기 할증 이중 가산 흡수 (한국 시장 보정)
    #  - 한국 셀사이드 컨센서스는 낙관 편향(매도의견 희소, 12M Fwd EPS가 연중 하향 수정되는 경향, 중소형주 커버리지 1~2명)이 구조적이므로
    #    글로벌 통상 구간(10%/25%)보다 보수적인 5%/15% 구간에서 흡수: 내재성장 <5% 0% · 5~15% 50% · ≥15% 또는 적자→흑자전환 100%.
    #  - 흡수량 = 상방 할증 × (대안 A 앵커 중 Forward EPS 기반 비중 w) × 흡수율. 하방(감속/역성장) 할인은 100% 유지(비대칭 보수).
    #  - 재계산 시 이중 흡수 방지를 위해 항상 흡수 전 원계수(op_slope_*_mult_pre_absorb)에서 출발.
    op_mult = float(step1_3_res.get("op_slope_base_mult_pre_absorb", step1_3_res.get("op_slope_base_mult", 1.0)))
    op_bull_mult = float(step1_3_res.get("op_slope_bull_mult_pre_absorb", step1_3_res.get("op_slope_bull_mult", op_mult)))
    op_mult_pre, op_bull_mult_pre = op_mult, op_bull_mult
    cons_uplift_pct = None
    cons_absorb_ratio = 0.0
    cons_absorb_note = "미적용 (Forward EPS 미입력·주봉 C등급 정지·PBR 단독 앵커 또는 상방 할증 없음)"
    if fwd_eps_used and fwd_eps_weight > 0 and op_mult > 1.0:
        if trailing_eps and trailing_eps > 0:
            cons_uplift_pct = round((float(eps) / float(trailing_eps) - 1.0) * 100.0, 1)
            cons_absorb_ratio = 1.0 if cons_uplift_pct >= 15.0 else (0.5 if cons_uplift_pct >= 5.0 else 0.0)
            uplift_txt = f"Fwd EPS 내재성장 {cons_uplift_pct:+.1f}%"
        else:
            cons_absorb_ratio = 1.0
            uplift_txt = "적자→흑자전환 Fwd EPS (성장 전액 내재 간주)"
        if cons_absorb_ratio > 0:
            keep = 1.0 - float(fwd_eps_weight) * cons_absorb_ratio
            op_mult = round(1.0 + (op_mult - 1.0) * keep, 4)
            op_bull_mult = round(1.0 + (op_bull_mult - 1.0) * keep, 4)
            cons_absorb_note = (
                f"🇰🇷[컨센서스 흡수] {uplift_txt} · 앵커 Fwd EPS 비중 {fwd_eps_weight*100:.0f}% · 흡수율 {cons_absorb_ratio*100:.0f}% "
                f"➔ ×{op_mult_pre:.4f}/×{op_bull_mult_pre:.4f} → ×{op_mult:.4f}/×{op_bull_mult:.4f}"
            )
        else:
            cons_absorb_note = f"흡수 없음 ({uplift_txt} < +5% · 컨센서스에 기울기 미내재)"
    step1_3_res["op_slope_base_mult_pre_absorb"] = op_mult_pre
    step1_3_res["op_slope_bull_mult_pre_absorb"] = op_bull_mult_pre
    step1_3_res["op_slope_base_mult"] = op_mult
    step1_3_res["op_slope_bull_mult"] = op_bull_mult
    step1_3_res["consensus_uplift_pct"] = cons_uplift_pct
    step1_3_res["consensus_fwd_eps_weight"] = round(float(fwd_eps_weight), 2)
    step1_3_res["consensus_absorb_ratio"] = cons_absorb_ratio
    step1_3_res["consensus_absorb_note"] = cons_absorb_note
    if cons_absorb_ratio > 0 and op_mult_pre > 1.0:
        if "[컨센서스 흡수]" not in str(step1_3_res.get("summary_reason", "")):
            step1_3_res["summary_reason"] = f"{step1_3_res.get('summary_reason', '')} / {cons_absorb_note}"
        if "컨센서스 흡수" not in str(step1_3_res.get("final_label", "")):
            step1_3_res["final_label"] = f"{step1_3_res.get('final_label', '')} · 컨센서스 흡수"
    print(f"    - [v5.2.3 KR-Consensus 이중가산 흡수]: {cons_absorb_note}")
    op_slope_grade = step1_3_res.get("final_grade", "neutral")
    op_slope_decel_warn = bool(step1_3_res.get("op_slope_decel_warn", False))
    op_reason = step1_3_res.get("summary_reason", "중립 (×1.00)")

    allow_model_a_non_trap = not is_confirmed_type_b
    is_transitional_model_a = bool(is_type_a2 or is_dual_split)

    if step1_2_res and allow_model_a_non_trap:
        if sc_sell_triggered:
            sc_base_mult = float(step1_2_res.get("total_sc_bn_base_mult", 1.0))
            sc_bull_mult = float(step1_2_res.get("total_sc_bn_bull_mult", 1.0))
            sc_reason = (
                f"🚨 [S-Curve 매도·디레이팅 발동: {step1_2_res.get('sell_signal_summary', '')}] "
                f"➔ 기존 할증 전액 박탈 및 목표주가 디레이팅 반영"
            )
        elif sc_info.get("is_early_ignition") and (op_yoy is not None and op_yoy < -5.0):
            sc_base_mult = 1.0
            sc_bull_mult = 1.0
            sc_reason = f"미적용 🚫 [선행 발화 가드레일 미충족: 영업이익 YoY {op_yoy:+.1f}% < -5%] → 할증 0%"
        else:
            raw_sc_b = float(step1_2_res.get("total_sc_bn_base_mult", 1.0))
            raw_sc_u = float(step1_2_res.get("total_sc_bn_bull_mult", 1.0))
            if is_transitional_model_a and raw_sc_b > 1.0:
                # Transitional trough / Dual-split Model A: recognize 50% of S-Curve upside until Core ROE >= 8.5% confirms
                sc_base_mult = round(1.0 + (raw_sc_b - 1.0) * 0.5, 4)
                sc_bull_mult = round(1.0 + (raw_sc_u - 1.0) * 0.5, 4)
                a2_sc_note = " [선투자/분리판독 전환기: 상방 50% 보수 반영]"
            else:
                sc_base_mult = raw_sc_b
                sc_bull_mult = raw_sc_u
                a2_sc_note = ""
            sc_reason = (
                f"[{sc_info['theme_name']} | 침투율 {step1_2_res.get('penetration_zone', '')} | "
                f"병목 {step1_2_res.get('bottleneck_grade', 'C')}등급({step1_2_res.get('bottleneck_lead_time_months', 0)}개월)] "
                f"➔ {step1_2_res.get('bottleneck_lead_reason', '')}{a2_sc_note}"
            )
    elif sc_info["is_phase2"] and allow_model_a_non_trap:
        if sc_info.get("is_early_ignition"):
            if op_yoy is not None and op_yoy < -5.0:
                sc_base_mult = 1.0
                sc_bull_mult = 1.0
                sc_reason = f"미적용 🚫 [선행 발화 가드레일 미충족: 영업이익 YoY {op_yoy:+.1f}% < -5%] → 할증 0%"
            else:
                sc_base_mult = 1.075 if is_transitional_model_a else 1.15
                sc_bull_mult = 1.10 if is_transitional_model_a else 1.20
                sc_reason = f"적용 🔥 [{sc_info['theme_name']}] → Base +{(sc_base_mult-1)*100:.1f}% / Bull +{(sc_bull_mult-1)*100:.1f}% 선행 발화 할증"
        else:
            sc_base_mult = 1.05 if is_transitional_model_a else 1.10
            sc_bull_mult = 1.06 if is_transitional_model_a else 1.12
            sc_reason = f"적용 ✅ [{sc_info['theme_name']} | DART 검증 익스포저 {sc_info['exposure_pct']:.1f}% ≥ 30%] → Base +{(sc_base_mult-1)*100:.1f}% / Bull +{(sc_bull_mult-1)*100:.1f}% 할증"
    else:
        sc_base_mult = 1.0
        sc_bull_mult = 1.0
        if sec_u_s3 == "F":
            sc_reason = f"미적용 ⚪ [{sc_info['theme_name']}] → +0.0% (본업 대안 B 평가 · 미출시 파이프라인은 임상 Base Rate 병기 0원 격리 콜옵션)"
        else:
            sc_reason = f"미적용 ⚪ [{sc_info['theme_name']}] → +0.0% (본업 대안 B 기준 평가)"

    kgov_mult = float((step1_8_res or {}).get("kgov_mult", 1.0)) if allow_model_a_non_trap else 1.0
    kgov_reason = (step1_8_res or {}).get("k_gov_note", "K-주주환원·지배구조 중립 (×1.00)")

    # [NEW v5.4.1 Step 1.3-B] Explicit Opt-In Semiconductor Fab 6-Stage CAPEX Cycle (Model A ONLY; Model B 100% immutable)
    if step1_3_capex_res is None and semi_capex_params and semi_capex_params.get("semi_capex_enabled"):
        step1_3_capex_res = compute_step1_3b_semi_capex_cycle(
            stock_code,
            corp_name or bench.get("stock_name") or stock_code,
            semi_capex_enabled=True,
            fab_stage=semi_capex_params.get("fab_stage"),
            capex_cycle_phase=semi_capex_params.get("capex_cycle_phase"),
            capex_evidence=semi_capex_params.get("capex_evidence"),
            capex_report_path=semi_capex_params.get("capex_report_path"),
            step1_3_res=step1_3_res,
            sec2_res=sec2_for_model_a,
            step1_2_res=step1_2_res,
            tech_snap=tech_snap,
            ev_implied_g=ev_implied_g,
            curr_pbr=curr_pbr,
            pbr_p90=pbr_p90,
            is_peak_trap=is_peak_earnings,
            sc_sell_triggered=sc_sell_triggered,
            cycle_peak_level_blocked=cycle_peak_level_blocked,
            search_dirs=semi_capex_params.get("search_dirs"),
            today_str=semi_capex_params.get("today_str"),
        )
    capex_active = bool(step1_3_capex_res and step1_3_capex_res.get("semi_capex_enabled"))
    capex_decel_warn = bool(capex_active and step1_3_capex_res.get("capex_decel_warn"))
    eff_op_base_for_a = (
        float(step1_3_capex_res["combined_op_capex_base_mult"])
        if capex_active
        else op_mult
    )
    eff_op_bull_for_a = (
        float(step1_3_capex_res["combined_op_capex_bull_mult"])
        if capex_active
        else op_bull_mult
    )

    # Total Model A multiplier with v5.2 Two-Way Bound (Floor >= 0.80x, Cap Base <= 1.38x / Bull <= 1.45x)
    raw_base_mult_a = eff_op_base_for_a * sc_base_mult * kgov_mult
    raw_bull_mult_a = eff_op_bull_for_a * sc_bull_mult * kgov_mult
    base_mult_a = round(max(0.80, min(raw_base_mult_a, 1.38)), 4)
    bull_mult_a = round(max(0.80, min(raw_bull_mult_a, 1.45)), 4)
    bear_auto_a = bear_auto_b

    if is_dual_split:
        base_mult_label = f"{base_mult_base_str} / 🚀A: {dual_base_lbl_a} ×{base_mult_a:.4f} [비함정 정상화]"
        bull_mult_label = f"{bull_mult_base_str} / 🚀A: {dual_bull_lbl_a} ×{bull_mult_a:.4f} [비함정 정상화]"
    else:
        base_mult_label = f"{base_mult_base_str} (대안A ×{base_mult_a:.4f})"
        bull_mult_label = f"{bull_mult_base_str} (대안A ×{bull_mult_a:.4f})"

    anchor_base_for_a = dual_base_anchor_a if (is_dual_split and dual_base_anchor_a) else base_auto_b
    anchor_bull_for_a = dual_bull_anchor_a if (is_dual_split and dual_bull_anchor_a) else bull_auto_b

    base_auto_a = max(bear_auto_b + 10, round((anchor_base_for_a * base_mult_a) / 10) * 10)
    bull_auto_a = max(base_auto_a + 10, round((anchor_bull_for_a * bull_mult_a) / 10) * 10)

    # [v4.3] Dynamic PEG(0.80 ~ 0.95) Rerating based on Bottleneck Lead Time + 10% Inflection (disabled if sell signal or C-grade suspended)
    peg_factor_used = float((step1_2_res or {}).get("peg_factor", 0.80))
    if (
        forward_eps_g is not None
        and forward_eps_g > 0
        and eps > 0
        and sc_info["is_phase2"]
        and not is_type_b
        and not is_type_a2
        and not sc_sell_triggered
        and not op_slope_decel_warn
        and not capex_decel_warn
        and not forward_eps_suspended
    ):
        capped_g = min(float(forward_eps_g), 35.0)
        peg_target_per = capped_g * peg_factor_used
        peg_price = round((eps * peg_target_per) / 10) * 10
        base_auto_a = min(max(base_auto_a, peg_price), round((anchor_base_for_a * 1.45) / 10) * 10)

    pbr_cap_price = (
        round((forward_bps * (sec2_res.get("pbr_cycle_max") or (pbr_p90 * 1.25))) / 10) * 10
        if forward_bps > 0
        else bull_auto_a
    )
    if pbr_cap_price > anchor_bull_for_a and bull_auto_a > pbr_cap_price:
        bull_auto_a = pbr_cap_price

    final_base_b = (
        round(base_target / 10) * 10
        if (base_target is not None and base_target > 0)
        else base_auto_b
    )
    eff_anchor_base_a = final_base_b if (base_target is not None and base_target > 0) else anchor_base_for_a
    final_base_a = max(bear_auto_b + 10, round((eff_anchor_base_a * base_mult_a) / 10) * 10)
    final_bull_b = (
        round(bull_target / 10) * 10
        if (bull_target is not None and bull_target > 0)
        else bull_auto_b
    )
    eff_anchor_bull_a = final_bull_b if (bull_target is not None and bull_target > 0) else anchor_bull_for_a
    final_bull_a = max(final_base_a + 10, round((eff_anchor_bull_a * bull_mult_a) / 10) * 10)

    # [PATCH v5.1 Consistency Fix #3 + Semiconductor Sobujang Dual-Anchor TP1]
    # 1) Remove curr_price * 1.06 circularity from TP1.
    # 2) For sharp-drawdown trend/semiconductor stocks where 52W p75 sits >25% above recent 60D high p75,
    #    blend 60% 60D overhead resistance + 40% 52W resistance so stale cycle peaks don't distort TP1.
    # 3) If tech_tp1_raw < Base (deeply beaten-down recovery), anchor TP1 cleanly at Base (no artificial >Base jump!)
    #    and expose tech_tp1_raw separately as `tech_resist_1` (선행 매물대 저항 체크선).
    tp1_p70 = float(w52["close"].quantile(0.70))
    tp1_p75 = float(w52["close"].quantile(0.75))
    d60_ma = (
        float(df_day["close"].rolling(60).mean().iloc[-1])
        if (not df_day.empty and len(df_day) >= 60)
        else tp1_p70
    )
    d60_high_p75 = (
        float(df_day.tail(60)["high"].quantile(0.75))
        if not df_day.empty
        else tp1_p75
    )
    if (not is_low_vol_box) and (d60_high_p75 > 0) and (tp1_p75 > d60_high_p75 * 1.25):
        tech_tp1_raw = round((0.40 * tp1_p75 + 0.60 * d60_high_p75) / 10) * 10
    else:
        tech_tp1_raw = round(max(tp1_p75, d60_high_p75) / 10) * 10

    if is_low_vol_box:
        tp1_price_b = max(bear_auto_b + 100, min(final_bull_b, tech_tp1_raw))
        tp1_cand_a = round((tp1_price_b * eff_op_base_for_a) / 10) * 10 if eff_op_base_for_a != 1.0 else tp1_price_b
        tp1_price_a = max(bear_auto_b + 100, min(final_bull_a, tp1_cand_a))
        tech_resist_1 = tp1_price_b
        has_pre_base_resist = False
    else:
        tech_resist_1 = max(bear_auto_b + 100, min(final_bull_b, tech_tp1_raw))
        has_pre_base_resist = tech_tp1_raw < final_base_b
        if has_pre_base_resist:
            tp1_price_b = final_base_b
            tp1_price_a = final_base_a
        elif is_dual_split:
            tp1_price_b = max(final_base_b, min(final_bull_b, tech_tp1_raw))
            tp1_price_a = max(final_base_a, min(final_bull_a, tech_tp1_raw))
        else:
            tp1_price_b = max(final_base_b, min(final_bull_b, tech_tp1_raw))
            tp1_cand_a = round((tp1_price_b * eff_op_base_for_a) / 10) * 10 if eff_op_base_for_a != 1.0 else tp1_price_b
            tp1_floor_a = max(final_base_a, tp1_price_b) if base_mult_a >= 1.0 else final_base_a
            tp1_price_a = max(tp1_floor_a, min(final_bull_a, tp1_cand_a))

    tp1_upside_b = ((tp1_price_b / curr_price) - 1.0) * 100.0 if curr_price > 0 else 0.0
    tp1_upside_a = ((tp1_price_a / curr_price) - 1.0) * 100.0 if curr_price > 0 else 0.0

    print(f"    - 단일 기준 주가 (최신 일봉 종가): {curr_price:,.0f}원")
    print(
        f"    - 최근 52주 주봉 종가 범위: {low_52w_close:,.0f}원 ~ {high_52w_close:,.0f}원 (단순 52주 등락폭: {range_52w_close_pct:.1f}% | 3Y 롤링 52주 중위값: {median_52w_range_pct:.1f}%)"
    )
    print(
        f"    - 현재 공식 BPS: {bps:,.0f}원 (현재 PBR {curr_pbr:.2f}배)"
        + (
            f" | 추정 Forward BPS: {forward_bps:,.0f}원 (Forward PBR {curr_price/forward_bps:.2f}배)"
            if forward_bps != bps
            else ""
        )
    )

    if is_peak_earnings:
        print(
            f"    - 🚨 [사이클 고점 이익 함정 경보 (Peak-Earnings × Peak-Multiple Guard)]: {peak_trap_reason}"
        )
        print(
            f"      ➔ 호황 정점 이익에 높은 멀티플(p65~p90)을 곱하는 고전적 함정을 차단하기 위해 압축 PER(Base {eff_per_p65:.2f}배 / Bull {eff_per_p90:.2f}배) 및 Mid-Cycle 정상화 이익 캡을 강제 적용했습니다."
        )
    elif is_non_overheated_rampup and is_cyclical_sector:
        print(
            f"    - 🚀 [Step 3.0 3요소 비과열 램프업 예외 통과]: 실적 가속(QoQ {qoq_op_pct:+.1f}%, YoY {op_yoy_pre:+.1f}%) + "
            f"기대감 비과열(역DCF EV {f'{ev_implied_g:+.1f}%' if ev_implied_g is not None else 'N/A'} ≤ +12%, PBR {curr_pbr:.2f}배) + "
            f"수급 비과열(주봉 MFI {w_mfi14_pre:.1f} < 75) 동시 충족으로 정상 성장 멀티플을 유지합니다."
        )
    else:
        print("    - 🟢 [사이클 고점 함정 체크]: 피크 이익 과열 구간 아님 (정상 멀티플 밴드 적용)")

    if sotp_res and sotp_res.get("sotp_triggered"):
        core_bps_v = sotp_res.get("core_bps", bps)
        non_op_per_sh = max(0, round((bps - core_bps_v) * (1.0 - sotp_res.get("non_op_haircut", 0.30))))
        core_op_per_sh_base = round(core_bps_v * pbr_p65)
        sotp_fair_base = round((core_op_per_sh_base + non_op_per_sh) / 10) * 10
        print(
            f"    - 🏛️ [SOTP 3단 분해 주당가치 (비영업자산 {sotp_res.get('non_op_max_ratio_pct', 0):.1f}% ≥ 20% 강제 적용)]:"
        )
        print(
            f"      ➔ ① 본업 주당가치({core_op_per_sh_base:,}원 = 본업BPS {core_bps_v:,}원 × PBR {pbr_p65:.2f}배) + ② 비영업지분·부동산 안전가치({non_op_per_sh:,}원, 30% 할인) = SOTP Base 적정가 {sotp_fair_base:,}원"
        )

    if is_low_vol_box:
        nature_badge = "🛡️ [저변동 고배당 박스권주 (52주 등락폭 < 36% & PBR < 1.35배)]"
        nature_desc = (
            f"유효 52주 등락폭({effective_52w_range:.1f}% < 36%) & PBR({curr_pbr:.2f}배 < 1.35배) 해당!\n"
            f"      ➔ 시나리오 표에 이론적 Base/Bull과 별개로 [TP1 단기 박스권 1차 실전 목표가: 대안B {tp1_price_b:,.0f}원({tp1_upside_b:+.1f}%) | 대안A {tp1_price_a:,.0f}원({tp1_upside_a:+.1f}%)] 행을 반드시 추가하십시오!"
        )
    else:
        nature_badge = "🚀 [성장·사이클 추세주 (52주 등락폭 >= 36%)]"
        nature_desc = (
            f"유효 52주 등락폭({effective_52w_range:.1f}%) 또는 PBR({curr_pbr:.2f}배) 기준 추세/사이클 종목 해당!\n"
            f"      ➔ Phase 1 1순위 채택 지표 기반 [🛡️ 대안 B(보수적 순수 DART 중심 닻) | 🚀 대안 A(실적·S-Curve 10%변곡점·구조적병목·K환원 상단)] 목표가를 나란히 병기합니다."
        )

    print(f"\n    ▶ Section 3 종목 체질 판정: {nature_badge}")
    print(f"      {nature_desc}")

    print("\n    ▶ [대안 A (v5.2 BM 핵심인자 선행 OP 기울기 · S-Curve 10% 변곡점 · 구조적 병목 · K-주주환원) 가중 계수 산출 내역]:")
    print(f"      ① BM 핵심인자 · 선행 OP 기울기 가감산 (Base ×{op_mult:.4f} / Bull ×{op_bull_mult:.4f}): {op_reason}")
    print(
        f"      ② S-Curve 10% 변곡점 & 3축 구조적 병목 매트릭스 (Base ×{sc_base_mult:.4f} / Bull ×{sc_bull_mult:.4f}): {sc_reason}"
    )
    if sc_info.get("source_pdf"):
        print(f"         • 검증 출처: {sc_info['source_pdf']}")
    print(f"      ③ K-마켓 주주환원 · 지배구조 가감산 (kgov_mult = ×{kgov_mult:.4f}): {kgov_reason}")
    print(
        f"      ④ 최종 대안 A 멀티플 가중치 (상한 캡 1.38/1.45 적용): Base ×{base_mult_a:.4f} ({(base_mult_a-1)*100:+.1f}%) | Bull ×{bull_mult_a:.4f} ({(bull_mult_a-1)*100:+.1f}%) | Bear ×1.0000 (하방 보호 고정)"
    )

    # [NEW v4.3 / PATCH v5.2.1 #4] Red-Team Reverse Implied Capa & Margin Ceiling Audit (Annual Implied OP)
    # Normalizes extreme trough-distorted PERs (capped at min(mean, p65, 28x)) and bounds Bull re-rating
    # strictly below the Bull/Base price ratio so Bull ALWAYS implies >= Base annual operating profit.
    capa_util_pct = float((step1_2_res or {}).get("capa_util_pct", 80.0))
    ttm_op_eok = float((sotp_res or {}).get("nopat_eok", 0.0)) / 0.78 if sotp_res else 0.0
    mean_per_val = float(sec2_res.get("per_3y_mean") or eff_per_p65 or 12.0)
    sh_cnt = int(distb_shares or 0)
    implied_op_base_a_eok = 0.0
    implied_op_bull_a_eok = 0.0
    red_team_capa_verdict = "🟢 물리적 Capa 한계 내 달성 가능"
    if sh_cnt > 0 and mean_per_val > 0:
        rt_base_per = mean_per_val
        if eff_per_p65 and eff_per_p65 > 0:
            rt_base_per = min(rt_base_per, float(eff_per_p65))
        rt_base_per = max(6.0, min(rt_base_per, 28.0))

        bull_to_base_ratio = (final_bull_a / final_base_a) if final_base_a > 0 else 1.25
        max_rerate_factor = min(1.15, 1.0 + max(0.0, bull_to_base_ratio - 1.0) * 0.45)
        raw_bull_per = max(rt_base_per, float(eff_per_p90 or rt_base_per))
        rt_bull_per = min(raw_bull_per, rt_base_per * max_rerate_factor, 32.0)

        implied_net_base_a_eok = (final_base_a * sh_cnt / 1e8) / rt_base_per
        implied_net_bull_a_eok = (final_bull_a * sh_cnt / 1e8) / rt_bull_per
        implied_op_base_a_eok = round(implied_net_base_a_eok / 0.78, 1)
        implied_op_bull_a_eok = round(implied_net_bull_a_eok / 0.78, 1)
        if ttm_op_eok > 0 and capa_util_pct >= 90.0:
            max_organic_op_eok = round(ttm_op_eok * (100.0 / max(capa_util_pct, 50.0)) * 1.25, 1)
            if implied_op_bull_a_eok > max_organic_op_eok:
                red_team_capa_verdict = (
                    f"⚠️ [레드팀 Capa 천장 경보] 현재 가동률({capa_util_pct:.1f}%)에서 신규 증설/단가인상(ASP) 없이 가능한 연간 물리적 영업이익 상한(약 {max_organic_op_eok:,.1f}억) 대비 "
                    f"Bull 연간 내재 영업이익({implied_op_bull_a_eok:,.1f}억) 도달을 위해선 신공장 가동 또는 고마진 믹스 개선 확인 필수"
                )
            else:
                red_team_capa_verdict = (
                    f"🟢 [레드팀 Capa 검증 통과] 가동률({capa_util_pct:.1f}%) 및 믹스 개선 기준 연간 물리적 영업이익 상한({max_organic_op_eok:,.1f}억) 내 달성 가능 (Base 연간 내재 OP {implied_op_base_a_eok:,.1f}억)"
                )

    # [NEW v5.3] Kill-Switch vs Base Implied Quarterly OP Alignment Check + Key Assumption Sensitivity Table
    kill_switch_base_aligned = True
    kill_switch_base_note = ""
    raw_ks_q_floor = sec2_res.get("op_kill_floor_eok")
    if implied_op_base_a_eok and implied_op_base_a_eok > 0 and raw_ks_q_floor and float(raw_ks_q_floor) > 0:
        base_q_avg = round(float(implied_op_base_a_eok) / 4.0, 1)
        if float(raw_ks_q_floor) > base_q_avg:
            aligned_q_floor = round(base_q_avg * 0.85, 1)
            kill_switch_base_aligned = False
            kill_switch_base_note = (
                f"Base 연내재 OP 분기평균({base_q_avg:,.1f}억) 대비 단일분기 하한({float(raw_ks_q_floor):,.1f}억) 초과 ➔ "
                f"Base 정합 단일분기 하한({aligned_q_floor:,.1f}억) 또는 2분기 합({sec2_res.get('op_2q_sum_kill_floor_eok', 0):,.1f}억) 우선 적용"
            )
            sec2_res["op_kill_floor_base_aligned_eok"] = aligned_q_floor
            if kill_switch_base_note not in str(sec2_res.get("kill_switch_guide", "")):
                sec2_res["kill_switch_guide"] = (
                    f"{sec2_res.get('kill_switch_guide', '')} [※ {kill_switch_base_note}]"
                )

    # Sensitivity Analysis: quantify impact (%) of the BIG knobs vs small knobs
    pbr_5y_med_s = float(sec2_res.get("pbr_5y_median") or sec2_res.get("pbr_3y_mean") or pbr_p65)
    pbr_5y_p65_s = float(sec2_res.get("pbr_5y_p65") or pbr_p65)
    pbr_5y_p90_s = float(sec2_res.get("pbr_5y_p90") or pbr_p90)
    per_3y_mean_s = float(sec2_res.get("per_3y_mean") or eff_per_p65)
    if sotp_active:
        _p50_pbr_v = (core_fwd_bps * pbr_5y_med_s) + non_op_per_sh
        _5y_p65_pbr_v = (core_fwd_bps * pbr_5y_p65_s) + non_op_per_sh
        _5y_p90_pbr_v = (core_fwd_bps * pbr_5y_p90_s) + non_op_per_sh
    else:
        _p50_pbr_v = forward_bps * pbr_5y_med_s if forward_bps > 0 else 0.0
        _5y_p65_pbr_v = forward_bps * pbr_5y_p65_s if forward_bps > 0 else 0.0
        _5y_p90_pbr_v = forward_bps * pbr_5y_p90_s if forward_bps > 0 else 0.0
    _p50_per_v = eps_for_valuation * per_3y_mean_s if eps_for_valuation and eps_for_valuation > 0 else 0.0

    def _blend_sens(pbr_v, per_v):
        if applied_w_per > 0 and applied_w_pbr > 0 and pbr_v > 0 and per_v > 0:
            return round((per_v * applied_w_per + pbr_v * applied_w_pbr) / 10) * 10
        if pbr_v > 0:
            return round(pbr_v / 10) * 10
        if per_v > 0:
            return round(per_v / 10) * 10
        return final_base_b

    sens_p50_base = _blend_sens(_p50_pbr_v, _p50_per_v)
    sens_5y_p65_base = _blend_sens(_5y_p65_pbr_v, eps_for_valuation * eff_per_p65 if eps_for_valuation else 0.0)
    sens_5y_p90_bull = _blend_sens(_5y_p90_pbr_v, eps_for_valuation * eff_per_p90 if eps_for_valuation else 0.0)
    ev_weighted_b = int(round((0.25 * final_bull_b + 0.50 * final_base_b + 0.25 * bear_auto_b) / 10) * 10)
    ev_weighted_a = int(round((0.25 * final_bull_a + 0.50 * final_base_a + 0.25 * bear_auto_b) / 10) * 10)
    ev_upside_b = round(((ev_weighted_b / curr_price) - 1.0) * 100.0, 1) if curr_price > 0 else 0.0
    ev_upside_a = round(((ev_weighted_a / curr_price) - 1.0) * 100.0, 1) if curr_price > 0 else 0.0
    sensitivity_summary = {
        "anchor_base_b": final_base_b,
        "p50_median_base": sens_p50_base,
        "p50_vs_base_pct": round(((sens_p50_base / final_base_b) - 1.0) * 100.0, 1) if final_base_b > 0 else 0.0,
        "pbr_5y_p65_base": sens_5y_p65_base,
        "pbr_5y_p65_vs_base_pct": round(((sens_5y_p65_base / final_base_b) - 1.0) * 100.0, 1) if final_base_b > 0 else 0.0,
        "pbr_5y_p90_bull": sens_5y_p90_bull,
        "pbr_5y_p90_vs_bull_pct": round(((sens_5y_p90_bull / final_bull_b) - 1.0) * 100.0, 1) if final_bull_b > 0 else 0.0,
        "model_a_base": final_base_a,
        "model_a_vs_base_pct": round(((final_base_a / final_base_b) - 1.0) * 100.0, 1) if final_base_b > 0 else 0.0,
        "ev_weighted_b": ev_weighted_b,
        "ev_weighted_a": ev_weighted_a,
        "ev_upside_b_pct": ev_upside_b,
        "ev_upside_a_pct": ev_upside_a,
        "applied_band_window": applied_band_window,
        "applied_w_per": applied_w_per,
        "applied_w_pbr": applied_w_pbr,
    }

    print("\n    ▶ [시나리오 목표가 가이드라인 — 🛡️ 대안 B (중심 닻) vs 🚀 대안 A (v5.3 할증 상단)]:")
    print(
        f"      • Bull (호황 상단): 🛡️ 대안 B {final_bull_b:,.0f}원 ({(final_bull_b/curr_price-1)*100:+.1f}%)  |  🚀 대안 A {final_bull_a:,.0f}원 ({(final_bull_a/curr_price-1)*100:+.1f}%) [{bull_mult_label}]"
    )
    print(
        f"      • Base (기본 적정): 🛡️ 대안 B {final_base_b:,.0f}원 ({(final_base_b/curr_price-1)*100:+.1f}%)  |  🚀 대안 A {final_base_a:,.0f}원 ({(final_base_a/curr_price-1)*100:+.1f}%) [{base_mult_label}]"
    )
    print(
        f"      • TP1  (단기 실전): 🛡️ 대안 B {tp1_price_b:,.0f}원 ({tp1_upside_b:+.1f}%)  |  🚀 대안 A {tp1_price_a:,.0f}원 ({tp1_upside_a:+.1f}%) [52주 70~75%: {tp1_p70:,.0f}~{tp1_p75:,.0f}원 / 60일선: {d60_ma:,.0f}원]"
        + (f"\n      • 🧱 [반도체 소부장 선행 매물저항]: {tech_resist_1:,.0f}원 ({((tech_resist_1/curr_price)-1)*100:+.1f}%) — Base 도달 전 1차 스윙 체크선" if has_pre_base_resist and curr_price > 0 else "")
    )
    print(
        f"      • Bear (하방 지지): 🛡️ 대안 B·A 공통 {bear_auto_b:,.0f}원 ({(bear_auto_b/curr_price-1)*100:+.1f}%) [{bear_mult_label}]"
    )
    print(f"      • 🔬 [레드팀 역산 Capa 천장 검증 (연간 내재 OP: Base {implied_op_base_a_eok:,.1f}억 / Bull {implied_op_bull_a_eok:,.1f}억)]: {red_team_capa_verdict}")

    return {
        "is_low_vol_box": is_low_vol_box,
        "nature_badge": nature_badge,
        "valuation_regime_mode": valuation_regime_mode,
        "base_mult_label": base_mult_label,
        "bull_mult_label": bull_mult_label,
        "bear_mult_label": bear_mult_label,
        "range_52w_pct": round(range_52w_pct, 2),
        "median_52w_range_pct": round(median_52w_range_pct, 2),
        "effective_52w_range": round(effective_52w_range, 2),
        "forward_bps": forward_bps,
        "forward_eps_suspended": forward_eps_suspended,
        "is_non_overheated_rampup": is_non_overheated_rampup,
        "is_peak_trap": is_peak_earnings,
        "peak_trap_reason": peak_trap_reason,
        "op_mult": op_mult,
        "op_slope_base_mult": op_mult,
        "op_slope_bull_mult": op_bull_mult,
        "op_slope_grade": op_slope_grade,
        "op_slope_decel_warn": op_slope_decel_warn,
        "op_slope_reason": op_reason,
        "step1_3_bm_slope": step1_3_res,
        **({"step1_3_capex_cycle": step1_3_capex_res, "capex_decel_warn": capex_decel_warn} if capex_active else {}),
        "sc_base_mult": sc_base_mult,
        "sc_bull_mult": sc_bull_mult,
        "sc_reason": sc_reason,
        "kgov_mult": kgov_mult,
        "peg_factor_used": peg_factor_used,
        "base_mult_a": base_mult_a,
        "bull_mult_a": bull_mult_a,
        "scurve_sell_triggered": sc_sell_triggered,
        "scurve_info": sc_info,
        "tp1_price": tp1_price_b,
        "tp1_price_a": tp1_price_a,
        "tp1_upside": round(tp1_upside_b, 2),
        "tp1_upside_a": round(tp1_upside_a, 2),
        "tech_resist_1": tech_resist_1,
        "has_pre_base_resist": has_pre_base_resist,
        "bear_auto": bear_auto_b,
        "base_auto": final_base_b,
        "bull_auto": final_bull_b,
        "base_auto_a": final_base_a,
        "bull_auto_a": final_bull_a,
        "red_team_capa_verdict": red_team_capa_verdict,
        "implied_op_base_a_eok": implied_op_base_a_eok,
        "implied_op_bull_a_eok": implied_op_bull_a_eok,
        "applied_band_window": applied_band_window,
        "applied_w_per": applied_w_per,
        "applied_w_pbr": applied_w_pbr,
        "cycle_peak_level_blocked": cycle_peak_level_blocked,
        "kill_switch_base_aligned": kill_switch_base_aligned,
        "kill_switch_base_note": kill_switch_base_note,
        "sensitivity": sensitivity_summary,
    }


def compute_risk_causal_chain_diagnosis(dart_ts, sotp_res, sec2_res, net_debt_eok=0.0):
    """
    [NEW v4.2 #4] 리스크 간 인과단계(1차 촉발 ➔ 2차 영업/운전자본 전이 ➔ 3차 재무/자본 타격) 연결관계 진단
    """
    print("\n======================================================================")
    print("⛓️ [Step 3.5 — 리스크 인과단계 & 도미노 연쇄 구조] 1차 촉발 ➔ 2차 영업 ➔ 3차 재무 전이 진단")
    print("======================================================================")

    op_yoy = sec2_res.get("op_yoy_used")
    qoq_op = sec2_res.get("qoq_op_pct")
    has_net_debt = net_debt_eok > 0

    stage1 = "전방 산업 수요 둔화 / 고객사 재고 조정 또는 경쟁사 단가 인하(ASP 하락)"
    stage2 = (
        f"수주/출하(Q) 둔화 ➔ 고정비(감가상각·인건비) 디레버리지로 영업이익 급감(현재 QoQ {f'{qoq_op:+.1f}%' if qoq_op is not None else '모니터링'}, YoY {f'{op_yoy:+.1f}%' if op_yoy is not None else '모니터링'}) 및 재고/매출채권 회전일수 상승"
    )
    stage3 = (
        f"영업현금흐름(OCF) 축소 ➔ 순차입금({net_debt_eok:+,.1f}억) 이자부담 가중·CB 리픽싱/풋옵션 또는 배당 축소 ➔ 멀티플 하단(Bear) 회귀"
        if has_net_debt
        else f"영업현금흐름(OCF) 둔화 ➔ 순현금({abs(net_debt_eok):,.1f}억) 버퍼 소진 및 S-Curve/성장 멀티플 프리미엄 박탈 ➔ PBR/배당 하단 지지선 테스트"
    )

    print(f"    - [1차 촉발 단계 (Macro/Demand Trigger)]: {stage1}")
    print(f"    - [2차 영업 전이 단계 (Operational/Margin Domino)]: {stage2}")
    print(f"    - [3차 재무·밸류 타격 단계 (Financial/Valuation Impact)]: {stage3}")
    print("    - 📌 [보고서 작성 지침]: Phase 1 Section 6 및 Phase 3 Section 3.5에서 리스크를 단순 병렬 나열하지 말고 위 1차➔2차➔3차 인과 사슬(Domino Chain)과 전이 임계치 숫자로 연결해 기술하십시오.")

    return {
        "stage1_trigger": stage1,
        "stage2_operational": stage2,
        "stage3_financial": stage3,
    }


def compute_technical_snapshot(df_day, df_week, sec2_res):
    """
    Computes daily and weekly technical indicators, Volume Profile POC, MFI/RSI/MACD,
    and combined Argon 4.0 weekly swing score/grade prior to Section 3 & Section 4.
    """
    print("\n======================================================================")
    print("📐 [Phase 3 - Section 4] 마스터 SOP 정예 보조지표 & 주봉 스윙 진단")
    print("======================================================================")

    res = {}
    if not df_day.empty:
        curr_d_close = float(df_day["close"].iloc[-1])
        curr_d_date = df_day["date"].iloc[-1].strftime("%Y-%m-%d")
        d_ma5 = float(df_day["close"].rolling(5, min_periods=1).mean().iloc[-1])
        d_ma20 = float(df_day["close"].rolling(20, min_periods=1).mean().iloc[-1])
        d_ma60 = float(df_day["close"].rolling(60, min_periods=1).mean().iloc[-1])

        vol_ma20 = float(df_day["vol"].rolling(20, min_periods=1).mean().iloc[-1])
        curr_vol = float(df_day["vol"].iloc[-1])
        vol_ratio = (curr_vol / vol_ma20) if vol_ma20 > 0 else 0.0

        recent20 = df_day.tail(20).copy()
        p_min = float(recent20["low"].min())
        p_max = float(recent20["high"].max())
        if p_max <= p_min:
            p_max = p_min + 1.0
        bins = np.linspace(p_min, p_max, 6)
        recent20["tp"] = (recent20["high"] + recent20["low"] + recent20["close"]) / 3.0
        total_v20 = float(recent20["vol"].sum())
        bin_vols = []
        for i in range(5):
            low_b, high_b = bins[i], bins[i + 1]
            if i < 4:
                mask = (recent20["tp"] >= low_b) & (recent20["tp"] < high_b)
            else:
                mask = (recent20["tp"] >= low_b) & (recent20["tp"] <= high_b)
            v_sum = float(recent20.loc[mask, "vol"].sum())
            pct = (v_sum / total_v20 * 100.0) if total_v20 > 0 else 0.0
            bin_vols.append((int(round(low_b)), int(round(high_b)), v_sum, pct))

        poc_bin = max(bin_vols, key=lambda x: x[2])
        poc_low, poc_high, _, poc_pct = poc_bin
        poc_trail_pin = int(round(poc_low * 0.97))

        low12 = df_day["low"].rolling(12, min_periods=1).min()
        high12 = df_day["high"].rolling(12, min_periods=1).max()
        denom = (high12 - low12).replace(0, np.nan)
        fast_k = ((df_day["close"] - low12) / denom * 100.0).fillna(50.0)
        slow_k = fast_k.rolling(5, min_periods=1).mean()
        slow_d = slow_k.rolling(5, min_periods=1).mean()
        curr_k = float(slow_k.iloc[-1])
        curr_d = float(slow_d.iloc[-1])

        print(f"  [일봉 (Daily, 기준일: {curr_d_date}, 종가: {curr_d_close:,.0f}원)]")
        print(
            f"    - 일봉 20일 매물대(5칸 Volume Profile POC): {poc_low:,}원 ~ {poc_high:,}원 (거래비중: {poc_pct:.1f}%)"
        )
        print(
            "      • 5칸 전체 분포: "
            + " | ".join([f"[{b[0]:,}~{b[1]:,}원: {b[3]:.1f}%]" for b in bin_vols])
        )
        print(f"    - 일봉 이동평균선: 5일선 {int(round(d_ma5)):,}원 | 20일선 {int(round(d_ma20)):,}원 | 60일선 {int(round(d_ma60)):,}원")
        print(
            f"    - 거래량 분석:     20일 평균 거래량 {int(round(vol_ma20)):,}주 | 당일 거래량 {int(round(curr_vol)):,}주 (배수 vol_ratio: {vol_ratio:.2f}배)"
        )
        print(
            f"    - 일봉 Slow Stochastic(12,5,5): %K = {curr_k:.1f}% / %D = {curr_d:.1f}% ({'골든크로스/상승우위' if curr_k >= curr_d else '데드크로스/조정중'})"
        )

        res.update({
            "d_close": int(round(curr_d_close)),
            "d_low20": int(round(p_min)),
            "poc_low": poc_low,
            "poc_high": poc_high,
            "poc_pct": round(poc_pct, 1),
            "poc_trail_pin": poc_trail_pin,
            "d_ma5": int(round(d_ma5)),
            "d_ma20": int(round(d_ma20)),
            "d_ma60": int(round(d_ma60)),
            "vol_ma20": int(round(vol_ma20)),
            "vol_ratio": round(vol_ratio, 2),
            "stoch_k": round(curr_k, 1),
            "stoch_d": round(curr_d, 1),
        })

    if not df_week.empty:
        curr_w_close = float(df_week["close"].iloc[-1])
        curr_w_date = df_week["date"].iloc[-1].strftime("%Y-%m-%d")
        w_ma5 = float(df_week["close"].rolling(5, min_periods=1).mean().iloc[-1])
        w_ma10 = float(df_week["close"].rolling(10, min_periods=1).mean().iloc[-1])
        w_ma20 = float(df_week["close"].rolling(20, min_periods=1).mean().iloc[-1])
        w_ma60 = float(df_week["close"].rolling(60, min_periods=1).mean().iloc[-1])
        w_ma120 = float(df_week["close"].rolling(120, min_periods=1).mean().iloc[-1])

        w_disp5 = round((curr_w_close / w_ma5 - 1.0) * 100.0, 2) if w_ma5 > 0 else 0.0
        w_disp20 = round((curr_w_close / w_ma20 - 1.0) * 100.0, 2) if w_ma20 > 0 else 0.0
        w_disp60 = round((curr_w_close / w_ma60 - 1.0) * 100.0, 2) if w_ma60 > 0 else 0.0
        w_disp120 = round((curr_w_close / w_ma120 - 1.0) * 100.0, 2) if w_ma120 > 0 else 0.0

        # 주봉 104주(2년) 거래량 프로파일(매물분석도 Volume Profile POC) 산출
        recent_w = df_week.tail(104).copy()
        wp_min = float(recent_w["low"].min())
        wp_max = float(recent_w["high"].max())
        if wp_max <= wp_min:
            wp_max = wp_min + 1.0
        w_bins = np.linspace(wp_min, wp_max, 11)  # 10개 가격대 매물 구간
        recent_w["tp"] = (recent_w["high"] + recent_w["low"] + recent_w["close"]) / 3.0
        total_vw = float(recent_w["vol"].sum())
        w_bin_vols = []
        for i in range(10):
            lb, hb = w_bins[i], w_bins[i + 1]
            mask = (recent_w["tp"] >= lb) & (recent_w["tp"] <= hb if i == 9 else recent_w["tp"] < hb)
            v_s = float(recent_w.loc[mask, "vol"].sum())
            v_pct = (v_s / total_vw * 100.0) if total_vw > 0 else 0.0
            w_bin_vols.append((int(round(lb)), int(round(hb)), v_s, v_pct))
        w_poc_bin = max(w_bin_vols, key=lambda x: x[2])
        w_poc_low, w_poc_high, _, w_poc_pct = w_poc_bin
        w_poc_price = int(round(0.5 * (w_poc_low + w_poc_high)))
        w_vp_dist_pct = round((curr_w_close / w_poc_price - 1.0) * 100.0, 2) if w_poc_price > 0 else 0.0
        if 0.0 <= w_vp_dist_pct <= 12.0:
            w_vp_status = "POC돌파지지(+15점)"
            vp_pts = 15
        elif 12.0 < w_vp_dist_pct <= 30.0:
            w_vp_status = "매물벽상단순항(+10점)"
            vp_pts = 10
        elif w_vp_dist_pct > 30.0:
            w_vp_status = "매물벽상단순항(+4점·이격과다완화)"
            vp_pts = 4
        elif -6.0 <= w_vp_dist_pct < 0.0:
            w_vp_status = "POC돌파시도(+6점)"
            vp_pts = 6
        else:
            w_vp_status = "매물벽하단저항(-8점)"
            vp_pts = -8

        w_std20_raw = df_week["close"].rolling(20, min_periods=1).std().iloc[-1]
        w_std20 = float(w_std20_raw) if pd.notna(w_std20_raw) else 0.0
        bb_upper = w_ma20 + 2.0 * w_std20
        bb_lower = w_ma20 - 2.0 * w_std20

        ema12 = df_week["close"].ewm(span=12, adjust=False).mean()
        ema26 = df_week["close"].ewm(span=26, adjust=False).mean()
        macd_line = ema12 - ema26
        sig_line = macd_line.ewm(span=9, adjust=False).mean()
        macd_hist = macd_line - sig_line
        curr_macd = float(macd_line.iloc[-1])
        curr_sig = float(sig_line.iloc[-1])
        curr_hist = float(macd_hist.iloc[-1])

        tp_w = (df_week["high"] + df_week["low"] + df_week["close"]) / 3.0
        rmf_w = tp_w * df_week["vol"]
        tp_diff = tp_w.diff()
        pos_flow = np.where(tp_diff > 0, rmf_w, 0.0)
        neg_flow = np.where(tp_diff < 0, rmf_w, 0.0)
        pos_mf14 = pd.Series(pos_flow).rolling(14, min_periods=1).sum()
        neg_mf14 = pd.Series(neg_flow).rolling(14, min_periods=1).sum().replace(0, 1.0)
        mfi14 = (100.0 - (100.0 / (1.0 + (pos_mf14 / neg_mf14)))).fillna(50.0)
        curr_mfi = float(mfi14.iloc[-1])
        max_12w_mfi = float(mfi14.tail(12).max())

        delta_w = df_week["close"].diff()
        gain_w = delta_w.clip(lower=0.0)
        loss_w = (-delta_w.clip(upper=0.0))
        avg_gain = gain_w.ewm(alpha=1 / 14, min_periods=1, adjust=False).mean()
        avg_loss = loss_w.ewm(alpha=1 / 14, min_periods=1, adjust=False).mean().replace(0, 1e-9)
        rs_w = avg_gain / avg_loss
        rsi14 = (100.0 - (100.0 / (1.0 + rs_w))).fillna(50.0)
        curr_rsi = float(rsi14.iloc[-1])

        divergence_warn = (curr_rsi >= 70.0) and (curr_mfi < 70.0)
        mfi_peakout_warn = (max_12w_mfi >= 80.0) and (curr_mfi < 80.0)

        # [korean cycle/core/opm_scorer.py SSOT 통일] 주봉 OBV_W 4주 이평 추세 실시간 계산
        obv_dir_w = np.sign(df_week["close"].diff()).fillna(0.0)
        obv_w_ser = (obv_dir_w * df_week["vol"].fillna(0.0)).cumsum()
        obv_ma4_ser = obv_w_ser.rolling(4, min_periods=1).mean()
        curr_obv_w = float(obv_w_ser.iloc[-1])
        curr_obv_ma4 = float(obv_ma4_ser.iloc[-1])
        w_obv_trend = "UP" if curr_obv_w > curr_obv_ma4 else ("DOWN" if curr_obv_w < curr_obv_ma4 else "FLAT")
        obv_pts = 5 if w_obv_trend == "UP" else (-4 if w_obv_trend == "DOWN" else 0)

        # [Argon 4.0 최적 작업 1] 주봉 5·20·60·120주선 이격도 + 매물대(POC) + MFI/OBV/MACD + DART 영업이익 모멘텀 결합 스윙 점수
        ma_pts = 12 if (w_ma5 >= w_ma20 >= w_ma60) else (7 if w_ma20 >= w_ma60 else (-10 if (curr_w_close < w_ma60 and w_ma20 < w_ma60) else 0))
        if w_ma60 >= w_ma120:
            ma_pts += 4
        if -3.0 <= w_disp20 <= 12.0 and curr_w_close >= w_ma60:
            ma_pts += 10
        elif w_disp20 > 28.0:
            ma_pts -= 12
        elif w_disp60 < -20.0 and curr_mfi <= 32.0:
            ma_pts += 6

        mfi_pts = 8 if 45.0 <= curr_mfi <= 72.0 else (-8 if curr_mfi > 80.0 else (4 if curr_mfi < 25.0 else 0))
        macd_pts = 8 if (curr_hist > 0 and curr_macd >= curr_sig) else (4 if curr_hist > 0 else (-6 if (curr_hist < 0 and curr_macd < curr_sig) else 0))
        mom_pts = mfi_pts + obv_pts + macd_pts
        op_yoy_v = float(sec2_res.get("op_yoy_used") or 0.0)
        qoq_op_v = float(sec2_res.get("qoq_op_pct") or 0.0)
        op_growth_pts = 15 if (op_yoy_v >= 25.0 and qoq_op_v >= 0.0) else (5 if op_yoy_v > 0 else (-15 if qoq_op_v <= -15.0 else 0))
        q_opm_kc = sec2_res.get("q_opm_score_kc")
        if q_opm_kc is not None:
            # [NEW v5.3] Aligned with korean cycle/core/opm_scorer.py & static_cache_prefix PART B (ΔOPM & Accel primary)
            kc_pts = int(q_opm_kc)
            if kc_pts == 0 and op_yoy_v >= 25.0 and qoq_op_v >= 15.0:
                opm_pts = 5
            elif kc_pts > 0 and qoq_op_v <= -15.0:
                opm_pts = 0
            else:
                opm_pts = kc_pts
            opm_score_mode = "unified_opm_accel_kc"
        else:
            opm_pts = op_growth_pts
            opm_score_mode = "fallback_op_yoy_qoq"

        w_swing_score = max(0, min(100, int(round(50 + ma_pts + vp_pts + mom_pts + opm_pts))))
        # [PATCH v5.1 Option A-2 #4] Hysteresis Buffer (45 ~ 55 pts) to prevent grade flip-flopping on 2~3 pt changes:
        # - < 45 pts: Confirmed Grade C (Downtrend / Below POC)
        # - 45 ~ 54 pts: Buffer Zone (C+ / B- transition — keeps previous state or uses smooth staged entry)
        # - >= 55 pts: Confirmed Grade B / A / S
        prev_grade = sec2_res.get("prev_swing_grade")
        prev_score = sec2_res.get("prev_swing_score")
        prev_entered_deep_c = (prev_grade == "C") and (prev_score is not None and float(prev_score) < 45.0)
        if w_swing_score >= 80 and opm_pts >= 5 and w_vp_dist_pct >= 0:
            # [NEW v5.3] Dynamic reason composition (never print '20주선 골든 이격' unless actually true!)
            _s_tags = ["DART 이익가속"]
            _s_tags.append("주봉 POC 돌파지지" if w_vp_dist_pct <= 12.0 else "주봉 POC 상단 순항")
            if -3.0 <= w_disp20 <= 12.0 and curr_w_close >= w_ma60:
                _s_tags.append("20주선 골든 이격")
            elif w_ma5 >= w_ma20 >= w_ma60:
                _s_tags.append("완전 정배열")
            elif w_ma20 >= w_ma60:
                _s_tags.append("중기 정배열")
            if curr_hist < 0:
                _s_tags.append("단기 MACD 조정 병행")
            w_swing_grade, w_swing_signal = "S", f"🎯 S급 중기 스윙 타점 ({' + '.join(_s_tags)})"
        elif w_swing_score >= 68:
            _a_sub = "정배열·매물대 상단 안착" if (w_ma20 >= w_ma60 and w_vp_dist_pct >= 0) else "중기 스윙 우위(단기 이격 점검)"
            w_swing_grade, w_swing_signal = "A", f"🟢 A급 중기 스윙 우위 ({_a_sub})"
        elif w_swing_score >= 55:
            w_swing_grade, w_swing_signal = "B", "🔵 B급 눌림목/지지 확인 (20주선 및 POC 지지 체크)"
        elif w_swing_score >= 45:
            if prev_entered_deep_c:
                w_swing_grade, w_swing_signal = "C", "🟡 C+급 완충 관찰 구간 (45~54점 히스테리시스: 55점 돌파 전 보수적 정찰·지지선 대기 유지)"
            else:
                w_swing_grade, w_swing_signal = "B", "🔵 B-급 완충 눌림목 구간 (45~54점 히스테리시스: 45점 하회 전 눌림목 분할 대응 유지)"
        else:
            w_swing_grade, w_swing_signal = "C", "🟠 C급 하락추세 경계 (<45점: 매물벽 저항·역배열 — 지지선 대기 및 소량 정찰 제한)"

        print(f"\n  [주봉 (Weekly, 기준일: {curr_w_date}, 종가: {curr_w_close:,.0f}원)]")
        print(
            f"    - 주봉 이동평균선:   5주선 {int(round(w_ma5)):,}원({w_disp5:+.1f}%) | 20주선 {int(round(w_ma20)):,}원({w_disp20:+.1f}%) | 60주선 {int(round(w_ma60)):,}원({w_disp60:+.1f}%) | 120주선 {int(round(w_ma120)):,}원({w_disp120:+.1f}%)"
        )
        print(
            f"    - 주봉 104주 매물대(POC): {w_poc_low:,}~{w_poc_high:,}원 (중심 {w_poc_price:,}원, 비중 {w_poc_pct:.1f}%, 현재가 이격 {w_vp_dist_pct:+.1f}% ➔ {w_vp_status})"
        )
        print(
            f"    - 주봉 볼린저밴드(20, 2): 상단 {int(round(bb_upper)):,}원 | 중심(20주) {int(round(w_ma20)):,}원 | 하단 {int(round(bb_lower)):,}원"
        )
        print(
            f"    - 주봉 MACD(12,26,9): MACD {curr_macd:,.1f} / Signal {curr_sig:,.1f} / Histogram {curr_hist:+,.1f} ({'양(+) 추세' if curr_hist >= 0 else '음(-) 조정'})"
        )
        print(
            f"    - 주봉 MFI(14)/RSI(14)/OBV: 주봉 MFI(14) = {curr_mfi:.1f} | 주봉 RSI(14) = {curr_rsi:.1f} | OBV추세 = {w_obv_trend} | 최근 12주 MFI 최고 = {max_12w_mfi:.1f}"
        )
        print(
            f"    - 고점경보 판독:     1호(주봉 MFI 80 하향이탈): {'🚨경보' if mfi_peakout_warn else '정상'} | 2호(RSI≥70 & MFI<70 괴리): {'🚨경보' if divergence_warn else '정상'}"
        )
        print(
            f"    - 🏆 [Argon 4.0 주봉 기술+DART 실적 결합 스윙 판정]: {w_swing_score}점 ({w_swing_grade}등급) — {w_swing_signal}"
        )

        res.update({
            "w_close": int(round(curr_w_close)),
            "w_ma5": int(round(w_ma5)),
            "w_ma10": int(round(w_ma10)),
            "w_ma20": int(round(w_ma20)),
            "w_ma60": int(round(w_ma60)),
            "w_ma120": int(round(w_ma120)),
            "w_disp5_pct": w_disp5,
            "w_disp20_pct": w_disp20,
            "w_disp60_pct": w_disp60,
            "w_disp120_pct": w_disp120,
            "w_poc_low": w_poc_low,
            "w_poc_high": w_poc_high,
            "w_poc_price": w_poc_price,
            "w_poc_pct": round(w_poc_pct, 1),
            "w_vp_dist_pct": w_vp_dist_pct,
            "w_vp_status": w_vp_status,
            "bb_upper": int(round(bb_upper)),
            "bb_lower": int(round(bb_lower)),
            "w_macd": round(curr_macd, 1),
            "w_macd_sig": round(curr_sig, 1),
            "w_macd_hist": round(curr_hist, 1),
            "w_mfi14": round(curr_mfi, 1),
            "w_rsi14": round(curr_rsi, 1),
            "w_mfi14_12w_max": round(max_12w_mfi, 1),
            "w_obv_trend": w_obv_trend,
            "w_swing_score": w_swing_score,
            "w_swing_grade": w_swing_grade,
            "w_swing_signal": w_swing_signal,
            "opm_pts_used": opm_pts,
            "opm_pts_kc": q_opm_kc,
            "opm_pts_growth": op_growth_pts,
            "opm_score_mode": opm_score_mode,
        })

    return res


def compute_section4_master_sop_indicators(df_day, df_week, sec2_res, sec3_res, tech_snap=None, anchor_price=None):
    """
    (C) Section 4 마스터 SOP 정예 보조지표 실측값 + 가격 오름차순(Buy1 < Buy2 < Buy3 < Target) & 2단계 안전핀(초입 안전핀 < Buy1) 자동 설계
    Supports both Track 1 (Pullback Value/Cyclical) and Track 2 (S-Curve Leader Breakout).
    """
    res = dict(tech_snap) if tech_snap is not None else compute_technical_snapshot(df_day, df_week, sec2_res)

    curr_p = int(round(anchor_price)) if (anchor_price is not None and anchor_price > 0) else (res.get("d_close") or res.get("w_close") or 10000)
    base_b = sec3_res.get("base_auto", int(round(curr_p * 1.25)))
    base_a = sec3_res.get("base_auto_a", base_b)
    bull_a = sec3_res.get("bull_auto_a", int(round(base_a * 1.25)))
    tp1_b = sec3_res.get("tp1_price", int(round(curr_p * 1.15)))
    bear_b = sec3_res.get("bear_auto", int(round(curr_p * 0.85)))
    is_box = sec3_res.get("is_low_vol_box", False)
    primary_t = tp1_b if (is_box and tp1_b < base_b) else base_b

    # [PATCH v4.2.1 #3] Track 2 (S-Curve Leader Breakout) Dead-Zone Elimination
    sc_info = sec3_res.get("scurve_info", {})
    w_ma20_val = res.get("w_ma20", curr_p)
    w_ma60_val = res.get("w_ma60", curr_p)
    disparity_60w = (curr_p / w_ma60_val * 100.0) if w_ma60_val > 0 else 100.0
    overheated = (disparity_60w > 140.0) or (
        disparity_60w > 125.0 and res.get("w_mfi14_12w_max", 50.0) >= 80.0 and res.get("w_mfi14", 50.0) < 75.0
    )

    # Track 2 ceiling: allows entry up to base_a (or midpoint to bull_a if weekly trend is aligned and Gate 2 R:R >= 2.0)
    track2_target = base_a if curr_p <= base_a * 0.90 else int(round(((base_a + bull_a) / 2.0) / 10) * 10)
    track2_ceiling = max(int(round(base_a * 0.98)), int(round(track2_target * 0.88)))
    weekly_trend_ok = (curr_p >= w_ma20_val * 0.95) and (w_ma20_val >= w_ma60_val * 0.97)

    sc_sell_active = bool(sec3_res.get("scurve_sell_triggered", False))
    op_slope_decel_active = bool(sec3_res.get("op_slope_decel_warn", False))
    capex_decel_active = bool(sec3_res.get("capex_decel_warn", False))
    is_type_b_trap = bool(sec2_res.get("is_type_b", False))
    is_type_a2_trough = bool(sec2_res.get("is_type_a2_capex_trough", False))
    # [PATCH v5.2.1 #3] Block Track 2 breakout chasing during Type A-2 CapEx death-valley unless quarterly OP is surging
    a2_track2_blocked = bool(
        is_type_a2_trough
        and not (
            (sec2_res.get("qoq_op_pct") is not None and sec2_res.get("qoq_op_pct") >= 15.0)
            and (sec2_res.get("op_yoy_used") is not None and sec2_res.get("op_yoy_used") >= 20.0)
        )
    )

    # Pre-compute Gate 1 (Fundamental R:R) with realistic minimum downside floor (5.0% box / 8.0% trend)
    base_up_curr = ((primary_t / curr_p) - 1.0) * 100.0 if curr_p > 0 else 0.0
    bear_dn_curr = abs(((bear_b / curr_p) - 1.0) * 100.0) if (curr_p > 0 and bear_b < curr_p) else 8.0
    min_dn_floor = 5.0 if is_box else 8.0
    gate1_rr = round(base_up_curr / max(bear_dn_curr, min_dn_floor), 2) if (base_up_curr > 0 and not is_type_b_trap) else 0.0

    is_track2 = (
        sc_info.get("is_phase2", False)
        and not sec3_res.get("is_peak_trap", False)
        and not sc_sell_active
        and not op_slope_decel_active
        and not capex_decel_active
        and not is_type_b_trap
        and not a2_track2_blocked
        and (curr_p >= primary_t * 0.96)
        and (curr_p <= track2_ceiling)
        and weekly_trend_ok
        and not overheated
    )
    is_overvalued = (curr_p >= primary_t * 0.96) and not is_track2
    is_downtrend_hold = (res.get("w_swing_grade") == "C") and not is_track2 and not is_overvalued and not is_type_b_trap
    is_staged_c_scout = bool(is_downtrend_hold and gate1_rr >= 1.50 and not sec3_res.get("is_peak_trap", False))

    if is_type_b_trap:
        # [PATCH v5.1 / v5.2.2] Structural Value Trap (Confirmed Type B or Dual-Split Review pending user confirmation):
        # Block current-price buying in execution layer until user studies and confirms `--no-value-trap` or earnings rebound!
        trap_ceil = int(round(min(curr_p * 0.92, primary_t * 0.88) / 10) * 10)
        buy1 = int(round(min(bear_b, trap_ceil * 0.90) / 10) * 10)
        buy2 = int(round((buy1 + (trap_ceil - buy1) * 0.50) / 10) * 10)
        buy3 = trap_ceil
        if buy2 <= buy1:
            buy2 = int(round((buy1 * 1.02) / 10) * 10)
        if buy3 <= buy2:
            buy3 = int(round((buy2 * 1.02) / 10) * 10)
        if sec2_res.get("is_dual_split"):
            sop_mode_desc = (
                f"⚖️ [가치함정 경보 A/B안 분리 판독 — 최종 확정 전 현재가({curr_p:,}원) 매수 보류 모드]: "
                f"표의 🛡️B안(가치함정 {base_b:,}원)과 🚀A안(비함정 사이클 정상화 {base_a:,}원)을 비교 검토한 뒤, "
                f"비함정 선투자·사이클 저점 확정 시 `--no-value-trap`으로 SOP 매수가를 정상화하고, 진짜 가치함정이면 `--value-trap`으로 잠금 처리하십시오! (확정 전 대기선: {buy1:,}~{buy3:,}원)"
            )
        else:
            sop_mode_desc = (
                f"🚫 [유형 B 구조적 가치함정 — 턴어라운드 확인 전 현재가({curr_p:,}원) 매수 금지 모드]: "
                f"2년 누적 EPS 급감 및 저ROE 가치함정 구간이므로 분기 영업이익·수정EPS QoQ 반등 공시 전까지 신규 진입을 보류하며, "
                f"불가피한 분할 대기선은 청산가치 하단({buy1:,}~{buy3:,}원)으로만 제한합니다!"
            )
    elif is_overvalued:
        buy1 = int(round((base_b * 0.80) / 10) * 10)
        buy2 = int(round((base_b * 0.85) / 10) * 10)
        buy3 = int(round((base_b * 0.90) / 10) * 10)
        sop_mode_desc = f"⏳ [고평가 추격매수 차단 → 눌림목 대기 모드]: 현재가({curr_p:,}원) ≥ Base 적정가({base_b:,}원) 부근이므로 현재가 추격 매수를 금지하고 Base 대비 -10~-20% 안전마진 구간({buy1:,}~{buy3:,}원)에서만 오름차순(1차<2차<3차) 분할 진입!"
    elif is_track2:
        primary_t = max(track2_target, int(round((curr_p * 1.15) / 10) * 10))
        buy1 = int(round((curr_p * 0.96) / 10) * 10)
        buy2 = int(round(curr_p / 10) * 10)
        buy3 = int(round(min(curr_p * 1.03, primary_t * 0.93) / 10) * 10)
        if buy3 <= buy2:
            buy3 = int(round((buy2 * 1.02) / 10) * 10)
        sop_mode_desc = f"🔥 [Track 2: S-Curve 주도주 돌파 분할매수 모드 (데드존 해체)]: 대안 B({base_b:,}원) 돌파 후 1차 타겟({primary_t:,}원) 대비 상방 여력 확보 & 주봉 추세 건전(60주 이격도 {disparity_60w:.1f}%)"
    elif is_downtrend_hold:
        # [PATCH v5.1 Option A-2 #3] Korean Market Staged Entry for Grade C (<45 pts):
        # - If Gate 1 R:R >= 1.50 (deeply undervalued quality stock), allow a 20~30% scout entry near current price (-2% dip, Buy3)
        #   so V-shaped institutional rebounds are not missed, while keeping 70~80% main capital (Buy1/Buy2) at deep support!
        # - If Gate 1 R:R < 1.50 or Peak Trap, keep all 3 steps strictly below current price * 0.95.
        down_ceil_pct = 0.98 if is_staged_c_scout else 0.95
        down_ceil = int(round(min(curr_p * down_ceil_pct, primary_t * 0.88) / 10) * 10)
        buy1 = int(round(min(bear_b, curr_p * 0.86, primary_t * 0.78) / 10) * 10)
        if down_ceil <= buy1 * 1.04:
            down_ceil = int(round(min(primary_t * 0.90, max(curr_p * 0.96, buy1 * 1.06)) / 10) * 10)

        support_candidates = sorted(
            list(
                set([
                    res.get("d_low20", 0),
                    res.get("bb_lower", 0),
                    res.get("w_poc_low", 0),
                    res.get("w_poc_price", 0),
                ])
            )
        )
        mid_ceil = int(round(min(curr_p * 0.94, down_ceil * 0.96) / 10) * 10)
        valid_supports = [lvl for lvl in support_candidates if (buy1 * 1.015) <= lvl <= mid_ceil]
        if is_staged_c_scout:
            buy2 = int(round(valid_supports[-1] / 10) * 10) if valid_supports else int(round((buy1 + (mid_ceil - buy1) * 0.65) / 10) * 10)
            buy3 = down_ceil
        elif len(valid_supports) >= 2:
            buy2 = int(round(valid_supports[0] / 10) * 10)
            buy3 = int(round(valid_supports[-1] / 10) * 10)
        elif len(valid_supports) == 1:
            buy2 = int(round(valid_supports[0] / 10) * 10)
            buy3 = down_ceil
        else:
            buy2 = int(round((buy1 + (down_ceil - buy1) * 0.50) / 10) * 10)
            buy3 = down_ceil

        if buy2 <= buy1:
            buy2 = int(round((buy1 * 1.025) / 10) * 10)
        if buy3 <= buy2:
            buy3 = int(round((buy2 * 1.025) / 10) * 10)

        if is_staged_c_scout:
            sop_mode_desc = (
                f"⚖️ [한국형 C등급({res.get('w_swing_score', 0)}점) 단계적 진입 모드 — 정찰(3차 20~30%) + 본대(1·2차 70~80%) 분리]: "
                f"펀더멘털 저평가(Gate 1 R:R {gate1_rr:.2f}:1 ≥ 1.5)는 통과했으나 주봉 역배열 구간이므로, "
                f"V자 반등 소외 방지용 소량 정찰병만 3차({buy3:,}원, 현재가 -2% 눌림/바닥확인)에 허용하고 본대 물량(70%+)은 반드시 하방 지지선({buy1:,}~{buy2:,}원) 또는 20주선({res.get('w_ma20', 0):,}원)·MACD 양전환 확인 시 집행합니다!"
            )
        else:
            sop_mode_desc = (
                f"⚠️ [주봉 C등급({res.get('w_swing_score', 0)}점) 하락추세 칼날받기 차단 → 지지선/추세전환 대기 모드]: "
                f"주봉 역배열·매물벽 저항 구간이므로 현재가({curr_p:,}원) 즉시 매수를 금지하고 하단 지지선({buy1:,}~{buy3:,}원) 눌림목 바닥 확인 또는 주봉 20주선 회복 후 진입합니다."
            )
    else:
        max_buy_ceiling = int(round(min(curr_p * 0.92, base_b * 0.85) if curr_p > primary_t else min(primary_t * 0.92, curr_p * 1.04)))
        buy1 = int(round(min(bear_b, curr_p * 0.94, primary_t * 0.82) / 10) * 10)
        if max_buy_ceiling <= buy1 * 1.04:
            max_buy_ceiling = int(round(min(primary_t * 0.91, max(curr_p, buy1 * 1.08)) / 10) * 10)

        tech_candidates = sorted(
            list(
                set([
                    res.get("w_ma10", 0),
                    res.get("w_ma20", 0),
                    res.get("d_ma20", 0),
                    res.get("poc_low", 0),
                    res.get("poc_high", 0),
                    curr_p,
                ])
            )
        )
        valid_steps = [lvl for lvl in tech_candidates if (buy1 * 1.015) <= lvl <= max_buy_ceiling]
        if len(valid_steps) >= 2:
            buy2 = int(round(valid_steps[0] / 10) * 10)
            buy3 = int(round(valid_steps[-1] / 10) * 10)
            if buy3 <= buy2:
                buy3 = int(round(((buy2 + max_buy_ceiling) / 2) / 10) * 10)
        elif len(valid_steps) == 1:
            buy2 = int(round(valid_steps[0] / 10) * 10)
            buy3 = int(round(((buy2 + max_buy_ceiling) / 2) / 10) * 10)
        else:
            buy2 = int(round((buy1 + (max_buy_ceiling - buy1) * 0.45) / 10) * 10)
            buy3 = int(round((buy1 + (max_buy_ceiling - buy1) * 0.85) / 10) * 10)

        if buy2 <= buy1:
            buy2 = int(round((buy1 * 1.03) / 10) * 10)
        if buy3 <= buy2:
            buy3 = int(round((buy2 * 1.03) / 10) * 10)

        sop_mode_desc = f"🚀 [Track 1: 오름차순 정렬 완료 (Buy1 < Buy2 < Buy3 < 목표가)]: 낮은 추세선({buy2:,}원)을 2차 본대로, 높은 추세선/매물대({buy3:,}원)를 3차 확인사살로 배치하여 가격 역전 및 역손익비 원천 차단!"

    avg_buy_price = int(round(buy1 * 0.30 + buy2 * 0.40 + buy3 * 0.30))

    low20_pin = int(round((res.get("d_low20", buy1) * 0.97) / 10) * 10)
    bear_pin = int(round((bear_b * 0.95) / 10) * 10)
    cand_pins = [p for p in (low20_pin, bear_pin) if (buy1 * 0.86) <= p <= (buy1 * 0.97)]
    if cand_pins:
        init_stop_pin = max(cand_pins)
    else:
        init_stop_pin = int(round((buy1 * 0.95) / 10) * 10)

    poc_trail = res.get("poc_trail_pin", int(round(buy2 * 0.97)))
    breakout_trail_pin = (
        poc_trail if poc_trail > init_stop_pin else int(round((buy2 * 0.97) / 10) * 10)
    )

    init_loss_pct = ((init_stop_pin / buy1) - 1.0) * 100.0 if buy1 > 0 else 0.0
    avg_loss_pct = ((init_stop_pin / avg_buy_price) - 1.0) * 100.0 if avg_buy_price > 0 else 0.0
    target_upside_pct = ((primary_t / avg_buy_price) - 1.0) * 100.0 if avg_buy_price > 0 else 0.0
    exec_rr = (target_upside_pct / abs(avg_loss_pct)) if avg_loss_pct < 0 else 0.0

    # Gate 1 (Fundamental R:R) & Gate 2 (Execution R:R)
    # [PATCH v5.1 Option A] Enforce realistic minimum downside risk floor (5.0% box / 8.0% trend)
    # so stocks near 52-week lows never produce illusory Gate 1 R:R of 30:1 ~ 50:1.
    base_up_curr = ((primary_t / curr_p) - 1.0) * 100.0 if curr_p > 0 else 0.0
    bear_dn_curr = abs(((bear_b / curr_p) - 1.0) * 100.0) if (curr_p > 0 and bear_b < curr_p) else 8.0
    min_dn_floor = 5.0 if is_box else 8.0
    gate1_rr = round(base_up_curr / max(bear_dn_curr, min_dn_floor), 2) if (base_up_curr > 0 and not is_type_b_trap) else 0.0

    print("\n  [🛡️ 마스터 SOP 무결성 검증 완료 — 3분할 매수가 & 2단계 안전핀 자동 설계]")
    print(f"    - 전략 모드: {sop_mode_desc}")
    print(f"    - 1차 매수 (30% · 가치/눌림목 선취매): {buy1:,}원")
    print(f"    - 2차 매수 (40% · 1차 추세선 돌파):    {buy2:,}원")
    print(f"    - 3차 매수 (30% · 상단 매물대/추세 안착): {buy3:,}원")
    print(
        f"    - ▶ 3분할 완성 평균단가: {avg_buy_price:,}원 (1차 목표가 {primary_t:,}원 대비 기대수익 {target_upside_pct:+.1f}%)"
    )
    print(
        f"    - 🚨 [1단계: 초입 고정 손절 안전핀 (Hard Stop 1)]: {init_stop_pin:,}원 (1차 매수가 대비 {init_loss_pct:+.1f}%, 완성 평단 대비 {avg_loss_pct:+.1f}% | Gate 1 R:R = {gate1_rr:.2f} : 1 | Gate 2 실전 R:R = {exec_rr:.2f} : 1)"
    )
    print(
        f"    - 🔒 [2단계: 상단 매물대 돌파 후 본절 보호핀 (Trailing Stop 2)]: {breakout_trail_pin:,}원 (주가가 20일 매물대 상단 {res.get('poc_high', buy3):,}원 돌파 안착 성공 시에만 손절선을 이 가격으로 상향 이동)"
    )

    # [NEW v5.3] Explicit 3-Tier Master Decision Hierarchy & Observable Fundamental Entry Gate
    sens_s3 = sec3_res.get("sensitivity") or {}
    ev_b_val = sens_s3.get("ev_weighted_b") or int(round((0.25 * sec3_res.get("bull_auto", bull_a) + 0.50 * base_b + 0.25 * bear_b) / 10) * 10)
    ev_a_val = sens_s3.get("ev_weighted_a") or int(round((0.25 * bull_a + 0.50 * base_a + 0.25 * bear_b) / 10) * 10)
    ev_up_b = round(((ev_b_val / curr_p) - 1.0) * 100.0, 1) if curr_p > 0 else 0.0
    ev_up_a = round(((ev_a_val / curr_p) - 1.0) * 100.0, 1) if curr_p > 0 else 0.0
    w_grade_now = res.get("w_swing_grade", "B")
    tier1_kpi = sec2_res.get("kill_switch_tier1_kpi") or "핵심 선행 KPI(수주잔고·가동률·변동비율)"
    entry_fundamental_gate = (
        f"가격 도달 시점 관측 필수 조건: [{tier1_kpi}] 정상 유지 & Kill-Switch 미발동 확인 시에만 체결 "
        f"(펀더멘털 훼손 동반 급락 시 자동 매수 금지 · 재평가 대기)"
    )

    if is_type_b_trap:
        new_entry_verdict = "🚫 신규 진입 보류 (가치함정/분리판독 확정 전)"
    elif is_track2:
        new_entry_verdict = "🔥 신규 예외 진입 허용 (Track 2 S-Curve 주도주 8중 게이트 통과)"
    elif is_overvalued:
        new_entry_verdict = f"⏳ 신규 추격매수 금지 ➔ 안전마진 눌림목({buy1:,}~{buy3:,}원) + 펀더멘털 유효성 확인 후 진입"
    elif is_downtrend_hold:
        new_entry_verdict = "⚠️ 신규 칼날받기 차단 (주봉 C등급 ➔ 하방 지지선·20주선 회복 대기)"
    else:
        new_entry_verdict = f"🟢 신규 분할매수 가능 (Base {base_b:,}원 대비 저평가 · 오름차순 분할 집행)"

    if is_type_b_trap or op_slope_decel_active or capex_decel_active or sc_sell_active or w_grade_now == "C":
        holder_verdict = f"⚠️ 기보유자 비중 축소/방어 우선 (보호핀 {breakout_trail_pin:,}원·Kill-Switch 엄수)"
        negative_ev_hold_reason = ""
    elif ev_up_a < 0 and curr_p < bull_a:
        holder_verdict = f"🛡️ 기보유자 조건부 추세 보유 (2단계 보호핀 {breakout_trail_pin:,}원 준수 · TP1 {tp1_b:,}원 분할 익절)"
        negative_ev_hold_reason = (
            f"확률가중 기대값(🛡️ {ev_up_b:+.1f}% / 🚀 {ev_up_a:+.1f}%)이 음수이므로 신규 매수는 엄금하되, "
            f"① Kill-Switch 미발동(실적 추세 유효) · ② 주봉 {w_grade_now}등급({res.get('w_swing_score', 50)}점) 추세 유지 · "
            f"③ 2단계 본절 보호핀({breakout_trail_pin:,}원) 이탈 시 즉시 수익 확정 조건으로 기보유 물량만 TP1/Bull 상단까지 추세 보유."
        )
    elif curr_p >= bull_a:
        holder_verdict = f"💰 기보유자 분할 익절 구간 (Bull 상단 {bull_a:,}원 도달 · MFI 과열 점검)"
        negative_ev_hold_reason = ""
    else:
        holder_verdict = f"🟢 기보유자 추세 보유 (기대값 양(+) · 2단계 보호핀 {breakout_trail_pin:,}원 상향 관리)"
        negative_ev_hold_reason = ""

    master_decision_hierarchy = {
        "rule_summary": "1순위 신규진입=가치 닻(Base/Track2) | 2순위 기보유=상단(TP1·Bull)+2단계 보호핀+Kill-Switch | 3순위 타이밍·비중=주봉스윙·3요소",
        "ev_weighted_b": ev_b_val,
        "ev_weighted_a": ev_a_val,
        "ev_upside_b_pct": ev_up_b,
        "ev_upside_a_pct": ev_up_a,
        "new_entry_verdict": new_entry_verdict,
        "holder_verdict": holder_verdict,
        "negative_ev_hold_reason": negative_ev_hold_reason,
    }

    res.update({
        "buy1": buy1,
        "buy2": buy2,
        "buy3": buy3,
        "avg_buy_price": avg_buy_price,
        "init_stop_pin": init_stop_pin,
        "breakout_trail_pin": breakout_trail_pin,
        "gate1_rr": gate1_rr,
        "exec_rr": round(exec_rr, 2),
        "is_overvalued": is_overvalued,
        "is_track2": is_track2,
        "is_value_trap_hold": is_type_b_trap,
        "is_downtrend_hold": is_downtrend_hold,
        "sop_mode_desc": sop_mode_desc,
        "entry_fundamental_gate": entry_fundamental_gate,
        "master_decision_hierarchy": master_decision_hierarchy,
    })
    return res


def compute_3factor_price_equation_eval(
    curr_price,
    sotp_res,
    step1_2_res,
    step1_8_res,
    sec2_res,
    sec3_res,
    sec4_res,
    reverse_dcf_res=None,
    bench=None,
):
    """
    [NEW v5.1 Reference Overlay] Standalone analysis-time evaluation under:
        주가(Price) = (수급(Supply/Demand) + 실적(Earnings)) × 기대감(Expectation Multiples)
    Purely informational (참고용); does NOT override or mutate the TTM Base / SOP entry anchor.
    """
    s2 = sec2_res or {}
    s3 = sec3_res or {}
    s4 = sec4_res or {}
    sotp = sotp_res or {}
    s12 = step1_2_res or {}
    s18 = step1_8_res or {}
    rd = reverse_dcf_res or {}
    inv_flow = (bench or {}).get("investor_flow") or {}

    # 1) 실적 (Earnings, 0~100)
    e_score = 50
    qoq_op = s2.get("qoq_op_pct")
    op_yoy = s2.get("op_yoy_used")
    core_roic = sotp.get("core_roic_pct")
    roe_distorted = bool(s2.get("roe_non_op_distortion", False))
    curr_roe = (
        s2.get("eff_roe_for_trap")
        if (roe_distorted and s2.get("eff_roe_for_trap") is not None)
        else s2.get("curr_roe")
    )
    is_type_b = bool(s2.get("is_type_b", False))
    is_type_a2 = bool(s2.get("is_type_a2_capex_trough", False))

    if qoq_op is not None:
        e_score += 18 if qoq_op >= 20.0 else (10 if qoq_op >= 0.0 else (0 if qoq_op >= -15.0 else -16))
    if op_yoy is not None:
        e_score += 17 if op_yoy >= 25.0 else (9 if op_yoy >= 0.0 else (-8 if op_yoy >= -25.0 else -18))
    if core_roic is not None:
        e_score += 10 if core_roic >= 15.0 else (5 if core_roic >= 8.0 else -8)
    if curr_roe is not None:
        e_score += 5 if curr_roe >= 12.0 else (-6 if curr_roe < 8.5 else 0)
    if is_type_b:
        e_score -= 12
    elif is_type_a2:
        e_score -= 5
    e_score = max(0, min(100, int(round(e_score))))

    e_label = (
        "🔥 실적 초가속/우량" if e_score >= 75 else ("🟢 실적 양호/성장" if e_score >= 58 else ("🟡 실적 중립/혼조" if e_score >= 45 else "🔴 실적 둔화/역성장"))
    )
    roe_lbl_str = (
        f"본업 NOPAT ROE {curr_roe:.1f}%(표면 {s2.get('curr_roe'):.1f}% 착시보정)"
        if (roe_distorted and curr_roe is not None and s2.get("curr_roe") is not None)
        else f"ROE {f'{curr_roe:.1f}%' if curr_roe is not None else 'N/A'}"
    )
    e_detail = (
        f"QoQ 영익 {f'{qoq_op:+.1f}%' if qoq_op is not None else 'N/A'} · "
        f"YoY {f'{op_yoy:+.1f}%' if op_yoy is not None else 'N/A'} · "
        f"본업 ROIC {f'{core_roic:.1f}%' if core_roic is not None else 'N/A'} / {roe_lbl_str}"
    )

    # 2) 수급 (Supply/Demand, 0~100: 주봉 기술적 수급 + KRX 외인·기관 순매수 실측 결합)
    sd_score = 50
    mfi = float(s4.get("w_mfi14", 50.0))
    mfi_max = float(s4.get("w_mfi14_12w_max", 50.0))
    mfi_peakout = (mfi_max >= 80.0) and (mfi < 80.0)
    is_sd_overheated = (mfi > 80.0) or mfi_peakout
    if is_sd_overheated:
        sd_score -= 14
    elif 45.0 <= mfi <= 72.0:
        sd_score += 15
    elif 72.0 < mfi <= 80.0:
        sd_score += 7
    elif mfi < 35.0:
        sd_score -= 12

    vp_status = str(s4.get("w_vp_status", ""))
    if "POC돌파지지" in vp_status:
        sd_score += 15
    elif "매물벽상단순항" in vp_status:
        sd_score += 10
    elif "POC돌파시도" in vp_status:
        sd_score += 5
    elif "매물벽하단저항" in vp_status:
        sd_score -= 12

    w_close = float(s4.get("w_close") or curr_price or 0)
    w_ma5 = float(s4.get("w_ma5") or 0)
    w_ma20 = float(s4.get("w_ma20") or 0)
    w_ma60 = float(s4.get("w_ma60") or 0)
    w_hist = float(s4.get("w_macd_hist") or 0)
    if w_ma5 >= w_ma20 >= w_ma60 > 0:
        sd_score += 12
    elif w_ma20 >= w_ma60 > 0:
        sd_score += 6
    elif w_ma60 > 0 and w_close < w_ma60:
        sd_score -= 10
    sd_score += 7 if w_hist > 0 else -4

    tr_pct = float(s18.get("treasury_ratio_pct") or 0.0)
    bb_cliff = bool(s18.get("buyback_cliff_warn", False))
    if bb_cliff:
        sd_score -= 5
    elif tr_pct >= 2.0:
        sd_score += 5

    krx_flow_str = ""
    if inv_flow and inv_flow.get("days", 0) > 0:
        flow_days = int(inv_flow.get("days", 20))
        sm_pct = float(inv_flow.get("smart_money_vol_pct") or 0.0)
        sm_eok = float(inv_flow.get("smart_money_net_eok") or 0.0)
        f5 = float(inv_flow.get("foreign_5d_shares") or 0.0)
        o5 = float(inv_flow.get("organ_5d_shares") or 0.0)
        fr_hold = float(inv_flow.get("foreign_hold_ratio_pct") or 0.0)
        fr_chg = float(inv_flow.get("foreign_hold_chg_pctp") or 0.0)

        krx_adj = 0
        if sm_pct >= 3.0:
            krx_adj += 9
        elif sm_pct >= 0.8:
            krx_adj += 5
        elif sm_pct <= -3.0:
            krx_adj -= 9
        elif sm_pct <= -0.8:
            krx_adj -= 5

        if f5 > 0 and o5 > 0:
            krx_adj += 5
        elif f5 < 0 and o5 < 0:
            krx_adj -= 5

        if fr_chg >= 0.40:
            krx_adj += 3
        elif fr_chg <= -0.40:
            krx_adj -= 3

        krx_adj = max(-14, min(14, krx_adj))
        sd_score += krx_adj
        krx_flow_str = (
            f" · KRX {flow_days}일 외인·기관 수급비중 {sm_pct:+.2f}%({sm_eok:+.1f}억, 외인지분 {fr_hold:.2f}%[{fr_chg:+.2f}%p])"
        )

    sd_score = max(0, min(100, int(round(sd_score))))

    sd_grade = s4.get("w_swing_grade", "B")
    sd_label = (
        "⚠️ 수급 과열/고점경보"
        if is_sd_overheated
        else ("🎯 수급 최우수(스마트머니 유입)" if sd_score >= 75 else ("🟢 수급 양호/지지" if sd_score >= 55 else ("🟡 수급 중립" if sd_score >= 45 else "🔴 수급 이탈/역배열")))
    )
    sd_detail = (
        f"주봉 스윙 {s4.get('w_swing_score', 50)}점({sd_grade}) · MFI {mfi:.1f}(12주최고 {mfi_max:.1f}) · "
        f"매물대 {vp_status or 'N/A'} · 자사주 {tr_pct:.2f}%{krx_flow_str}"
    )

    # 3) 기대감 (Expectation Multiples — Priced-in Level + Upside Catalyst Score)
    fcf_v = float(rd.get("fcf_eok") or 0.0)
    g_ev = rd.get("norm_g_ev_pct") if (fcf_v <= 0 and rd.get("norm_g_ev_pct") is not None) else rd.get("implied_g_ev_pct")
    g_ref = g_ev if g_ev is not None else rd.get("implied_g_distb_pct")

    curr_bps = float(s2.get("curr_bps_used") or 0)
    curr_pbr = (curr_price / curr_bps) if curr_bps > 0 else 0.0
    pbr_p20 = float(s2.get("pbr_3y_p20") or 0.8)
    pbr_p90 = float(s2.get("pbr_3y_p90") or 2.0)
    pbr_band_pct = (
        round(max(0.0, min(150.0, ((curr_pbr - pbr_p20) / max(pbr_p90 - pbr_p20, 0.1)) * 100.0)), 1)
        if curr_pbr > 0
        else None
    )

    if g_ref is not None:
        if g_ref <= 0.0:
            priced_status = "❄️ 기대감 미반영/역성장 가정 (거품 0%)"
        elif g_ref <= 12.0:
            priced_status = "🟢 합리적 기대감 (안전마진 구간)"
        elif g_ref <= 25.0:
            priced_status = "🟡 상당한 기대감 선반영 (실적 입증 필수)"
        else:
            priced_status = "🔴 과잉 기대감 선반영 (디레이팅 경계)"
    elif pbr_band_pct is not None:
        if pbr_band_pct <= 25.0:
            priced_status = "❄️ 저기대감 / 3년 PBR 밴드 하단"
        elif pbr_band_pct <= 70.0:
            priced_status = "🟢 중립적 기대감 / 3년 PBR 밴드 중단"
        else:
            priced_status = "🔴 고기대감 / 3년 PBR 밴드 상단"
    else:
        priced_status = "⚪ 기대감 산출 대기 (FCF/밴드 미입력)"

    m_score = 50
    if g_ref is not None:
        m_score += 16 if g_ref <= 0.0 else (8 if g_ref <= 12.0 else (-6 if g_ref <= 25.0 else -18))
    elif pbr_band_pct is not None:
        m_score += 10 if pbr_band_pct <= 30.0 else (0 if pbr_band_pct <= 70.0 else -15)

    sc_info = s3.get("scurve_info") or {}
    if sc_info.get("is_phase2"):
        m_score += 14
    if s12.get("bottleneck_grade") in ("S", "A"):
        m_score += 8
    if s3.get("scurve_sell_triggered"):
        m_score -= 22
    if is_type_b:
        m_score -= 20
    m_score = max(0, min(100, int(round(m_score))))

    is_exp_overheated = (g_ref is not None and g_ref > 25.0) or (pbr_band_pct is not None and pbr_band_pct >= 95.0)
    m_detail = (
        f"역DCF EV 요구성장률 {f'{g_ref:+.2f}%' if g_ref is not None else 'N/A'} · "
        f"3Y PBR 밴드 위치 {f'{pbr_band_pct:.1f}%' if pbr_band_pct is not None else 'N/A'} "
        f"({curr_pbr:.2f}x vs p20 {pbr_p20:.2f}x~p90 {pbr_p90:.2f}x) · "
        f"S-Curve/병목 {s12.get('bottleneck_grade', 'N/A')}등급"
    )

    # 4) 3요소 종합 국면 판정 (참고용 — 엇박자 분리 & TTM Base 대비 보유자/신규진입자 문구 명확화)
    composite_score = int(round(0.40 * e_score + 0.35 * sd_score + 0.25 * m_score))
    base_b_ref = float(s3.get("base_auto") or 0)
    is_base_overvalued = bool(s4.get("is_overvalued")) or (
        base_b_ref > 0 and curr_price >= base_b_ref * 0.96 and not bool(s4.get("is_track2"))
    )
    g_ok_low = (g_ref is not None and g_ref <= 12.0) or (
        g_ref is None and pbr_band_pct is not None and pbr_band_pct <= 55.0
    )

    if is_type_b or (e_score < 45 and sd_score < 55) or (sd_score < 45 and e_score < 55) or (sd_grade == "C" and e_score < 60):
        regime_verdict = "🧊 역배열·실적/수급 약화 대기형 (기대감 수축 경계)"
        action_note = (
            "현재 수급과 단기 실적이 동반 약세이므로, 추정치/미래 기대감에 기댄 성급한 매수를 지양하고 "
            "주봉 추세 회복(B등급↑) 및 분기 QoQ 반등 확인 후 접근 권장."
        )
    elif e_score >= 60 and (sd_score < 45 or sd_grade == "C"):
        regime_verdict = "🌤️ 역배열·수급 눌림 vs 실적 우위형 (수급 전환 대기)"
        action_note = (
            "실적 펀더멘털은 견조하나 주봉 차트·KRX 수급이 아직 역배열 눌림 구간이므로, "
            "외인·기관 순매수 전환 및 주봉 B등급(20주선) 회복 확인 후 분할 비중확대 권장."
        )
    elif is_sd_overheated or is_exp_overheated or s3.get("scurve_sell_triggered"):
        regime_verdict = "⚠️ 수급·기대감 과열 경계형 (추격 금지 · 분할 익절 영역)"
        action_note = (
            "수급(MFI 80+) 또는 기대감(역DCF/PBR 상단)이 과열 영역이므로 신규 추격 매수를 금지하고, "
            "보유 물량은 TP1/Bull 목표가 및 2단계 본절 보호핀 기준 분할 익절 우선."
        )
    elif e_score >= 65 and sd_score >= 55 and not is_exp_overheated and g_ok_low:
        if is_base_overvalued:
            regime_verdict = "💎 실적·수급 우위형 (FCF 거품 0% · 기보유자 추세 보유 / 신규는 눌림목)"
            action_note = (
                "과거 PBR 밴드 기반 TTM Base 대비 현재가가 높아 신규 진입은 SOP 눌림목을 대기하되, "
                "실적·수급·FCF 기준 거품이 없으므로 기보유자는 2단계 본절 보호핀을 쥐고 TP1/Bull 상단까지 추세 보유 유리."
            )
        else:
            regime_verdict = "💎 저평가 실적·수급 우위형 (가치·모멘텀 동시 부합)"
            action_note = (
                "TTM Base 대비 저평가와 실적·수급 우위가 동시에 확인되는 구간. SOP 분할 매수 구간 내 진입 및 "
                "2단계 본절 보호핀을 활용한 TP1/Bull 상단 추세 보유 유리."
            )
    else:
        regime_verdict = "🔥 기대감 선행·추세 균형형 (실적 확인 병행 보유)"
        action_note = (
            "실적·수급·기대감이 균형을 이루는 구간. 신규 진입은 SOP 분할 가격 엄수, 기보유자는 "
            "차기 분기 Kill-Switch 및 주봉 MFI 80 이탈 여부를 모니터링하며 대응."
        )

    return {
        "anchor_price": int(curr_price),
        "earnings_score": e_score,
        "earnings_label": e_label,
        "earnings_detail": e_detail,
        "supply_demand_score": sd_score,
        "supply_demand_label": sd_label,
        "supply_demand_detail": sd_detail,
        "expectation_catalyst_score": m_score,
        "expectation_priced_status": priced_status,
        "expectation_detail": m_detail,
        "implied_g_ref_pct": g_ref,
        "pbr_band_position_pct": pbr_band_pct,
        "krx_investor_flow": inv_flow if inv_flow else None,
        "composite_score": composite_score,
        "regime_verdict": regime_verdict,
        "reference_action_note": action_note,
    }


def format_price_eq_markdown_block(pe):
    """Formats `[코드 자동 생성 2-D]` Reference Evaluation table from price_equation_eval dict."""
    if not pe:
        return ""
    return f"""### 📌 [코드 자동 생성 2-D] (참고용) 분석 시점 '주가 = (수급 + 실적) × 기대감' 3요소 종합 평가
> **ℹ️ 참고용 독립 진단 (`Anchor {pe.get('anchor_price', 0):,}원` 기준)**: 아래 평가는 확정 TTM `Base` 매수 닻과 독립적으로 현재 시점의 3요소(실적·수급·기대감) 균형을 점검하는 참고 지표입니다. (종합 점수 **`{pe.get('composite_score', 50)}점`** — **{pe.get('regime_verdict', 'N/A')}**)

| 3요소 분해 축 | 참고 점수 / 상태 | 핵심 실측 근거 |
| :--- | :---: | :--- |
| **① 실적 ($E$: Earnings)** | **`{pe.get('earnings_score', 50)}점`** (`{pe.get('earnings_label', 'N/A')}`) | {pe.get('earnings_detail', 'N/A')} |
| **② 수급 ($S/D$: Supply/Demand)** | **`{pe.get('supply_demand_score', 50)}점`** (`{pe.get('supply_demand_label', 'N/A')}`) | {pe.get('supply_demand_detail', 'N/A')} |
| **③ 기대감 ($M$: Multiples)** | **확장여력 `{pe.get('expectation_catalyst_score', 50)}점`**<br>(`{pe.get('expectation_priced_status', 'N/A')}`) | {pe.get('expectation_detail', 'N/A')} |
| **🧭 참고 종합 시사점** | **`{pe.get('regime_verdict', 'N/A')}`** | {pe.get('reference_action_note', 'N/A')} |"""


def refresh_price_eq_in_ssot(ssot_path):
    """Recomputes price_equation_eval after reverse_dcf is finalized and refreshes `[코드 자동 생성 2-D]` in auto_tables.md."""
    import re
    if not os.path.exists(ssot_path):
        return None
    with open(ssot_path, "r", encoding="utf-8") as f:
        d = json.load(f)
    pe = compute_3factor_price_equation_eval(
        d.get("anchor_price", 0),
        d.get("sotp"),
        d.get("step1_2_bottleneck"),
        d.get("step1_8_k_return"),
        d.get("section2"),
        d.get("section3"),
        d.get("section4"),
        reverse_dcf_res=d.get("reverse_dcf"),
        bench=d.get("bench"),
    )
    d["price_equation_eval"] = pe
    with open(ssot_path, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)

    auto_md_path = os.path.join(os.path.dirname(os.path.abspath(ssot_path)), "auto_tables.md")
    if os.path.exists(auto_md_path):
        with open(auto_md_path, "r", encoding="utf-8") as f:
            amd = f.read()
        blk = format_price_eq_markdown_block(pe)
        pat = r"### 📌 \[코드 자동 생성 2-D\].*?(?=\n### 📌 \[|\Z)"
        if re.search(pat, amd, flags=re.DOTALL):
            amd = re.sub(pat, blk.strip() + "\n", amd, count=1, flags=re.DOTALL)
        else:
            amd = amd.rstrip() + "\n\n" + blk.strip() + "\n"
        with open(auto_md_path, "w", encoding="utf-8") as f:
            f.write(amd)
    return pe


def export_pipeline_ssot(
    export_json_path,
    stock_code,
    corp_name,
    curr_price,
    distb_shares,
    total_shares,
    fcf_eok,
    net_debt_eok,
    bench,
    sotp_res,
    regime_res,
    sec8_res,
    sec2_res,
    sec3_res,
    risk_res,
    sec4_res,
    step1_2_res=None,
    step1_3_res=None,
    step1_8_res=None,
    norm_fcf_eok=None,
    price_eq_eval=None,
    step1_3_capex_res=None,
):
    """
    [NEW v4.3] Pipeline SSOT (Single Source of Truth) Exporter
    Writes 100% of code-computed numbers (including Step 1.2 S-Curve 10% Inflection + 3-Axis Structural Bottleneck
    and Step 1.8 K-Market Shareholder Return) to valuation_metrics.json and generates ready-to-paste
    Markdown tables (auto_tables.md) so AI never transcribes numbers by hand.
    """
    existing_dcf = {}
    if os.path.exists(export_json_path):
        try:
            with open(export_json_path, "r", encoding="utf-8") as f:
                old_data = json.load(f)
                existing_dcf = old_data.get("reverse_dcf", {})
        except Exception as _exc:
            record_warning('existing valuation_metrics.json unreadable (reverse_dcf block lost; re-run calc_reverse_dcf.py)', _exc, 'degraded')

    d_sh = int(distb_shares or existing_dcf.get("distb_shares") or 0)
    t_sh = int(total_shares or existing_dcf.get("total_shares") or d_sh)
    fcf_v = float(fcf_eok if (fcf_eok is not None and fcf_eok != 0.0) else (existing_dcf.get("fcf_eok") or 0.0))
    norm_fcf_v = float(
        norm_fcf_eok
        if (norm_fcf_eok is not None and norm_fcf_eok > 0)
        else (existing_dcf.get("norm_fcf_eok") or 0.0)
    )
    # [FIX v4.3] If reported FCF <= 0 due to expansion CapEx but Owner Normalized FCF > 0, bind norm_fcf_v to data-fcf so interactive HTML DCF slider works
    html_fcf_v = norm_fcf_v if (fcf_v <= 0 and norm_fcf_v > 0) else fcf_v
    nd_v = float(net_debt_eok if net_debt_eok is not None else (existing_dcf.get("net_debt_eok") or 0.0))

    if price_eq_eval is None:
        price_eq_eval = compute_3factor_price_equation_eval(
            curr_price, sotp_res, step1_2_res, step1_8_res, sec2_res, sec3_res, sec4_res,
            reverse_dcf_res=existing_dcf, bench=bench,
        )

    canonical_html_tag = (
        f'<div id="dcf-calculator-root" '
        f'data-price="{int(curr_price)}" '
        f'data-shares="{d_sh}" '
        f'data-total-shares="{t_sh}" '
        f'data-fcf="{html_fcf_v:.1f}" '
        f'data-reported-fcf="{fcf_v:.1f}" '
        f'data-net-debt="{nd_v:.1f}" '
        f'data-non-op-assets="{sotp_res.get("recognized_non_op_eok", 0.0):.1f}" '
        f'data-bear="{sec3_res["bear_auto"]}" '
        f'data-base="{sec3_res["base_auto"]}" '
        f'data-bull="{sec3_res["bull_auto"]}" '
        f'data-base-a="{sec3_res["base_auto_a"]}" '
        f'data-bull-a="{sec3_res["bull_auto_a"]}" '
        f'data-tp1="{sec3_res["tp1_price"]}" '
        f'data-tp1-a="{sec3_res["tp1_price_a"]}" '
        f'data-buy1="{sec4_res.get("buy1", 0)}" '
        f'data-buy2="{sec4_res.get("buy2", 0)}" '
        f'data-buy3="{sec4_res.get("buy3", 0)}" '
        f'data-stop-pin="{sec4_res.get("init_stop_pin", 0)}" '
        f'data-poc-low="{sec4_res.get("poc_low", 0)}"></div>'
    )

    s13_resolved = step1_3_res or (sec3_res.get("step1_3_bm_slope") if isinstance(sec3_res, dict) else None) or {}
    s13_capex = step1_3_capex_res or (sec3_res.get("step1_3_capex_cycle") if isinstance(sec3_res, dict) else None)
    capex_on = bool(isinstance(s13_capex, dict) and s13_capex.get("semi_capex_enabled"))
    payload = {
        "version": "5.3",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "stock_code": str(stock_code).zfill(6),
        "corp_name": corp_name,
        "data_quarter": sec2_res.get("latest_quarter_label", "N/A"),
        "anchor_price": int(curr_price),
        "primary_metric": sec8_res.get("primary_metric", "PBR"),
        "bench": bench,
        "sotp": sotp_res,
        "step1_2_bottleneck": step1_2_res or {},
        "step1_3_bm_slope": s13_resolved,
        **({"step1_3_capex_cycle": s13_capex} if capex_on else {}),
        "step1_8_k_return": step1_8_res or {},
        "regime": regime_res,
        "section8": sec8_res,
        "section2": sec2_res,
        "section3": sec3_res,
        "cyclical_guard": {
            "is_peak_trap": sec3_res.get("is_peak_trap", False),
            "peak_trap_reason": sec3_res.get("peak_trap_reason", ""),
        },
        "risk_causal_chain": risk_res,
        "section4": sec4_res,
        "reverse_dcf": existing_dcf,
        "price_equation_eval": price_eq_eval,
        "canonical_html_tag": canonical_html_tag,
        "data_quality": data_quality_summary(),
    }

    os.makedirs(os.path.dirname(os.path.abspath(export_json_path)), exist_ok=True)
    with open(export_json_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    # Also generate auto_tables.md in the same folder for zero-error copy/include
    auto_md_path = os.path.join(os.path.dirname(os.path.abspath(export_json_path)), "auto_tables.md")
    b_up_b = (sec3_res["base_auto"] / curr_price - 1.0) * 100.0
    b_up_a = (sec3_res["base_auto_a"] / curr_price - 1.0) * 100.0
    u_up_b = (sec3_res["bull_auto"] / curr_price - 1.0) * 100.0
    u_up_a = (sec3_res["bull_auto_a"] / curr_price - 1.0) * 100.0
    d_dn = (sec3_res["bear_auto"] / curr_price - 1.0) * 100.0

    tp1_row = ""
    if sec3_res.get("is_low_vol_box"):
        tp1_row = f"| **TP1 (단기 박스권 1차)** | - | 52주 75% 저항대 | 박스권 상단 목표 | 🛡️ **{sec3_res['tp1_price']:,}원** / 🚀 **{sec3_res['tp1_price_a']:,}원** | 🛡️ **{sec3_res['tp1_upside']:+.1f}%** / 🚀 **{sec3_res['tp1_upside_a']:+.1f}%** |\n"

    pre_resist_note = ""
    if (not sec3_res.get("is_low_vol_box")) and sec3_res.get("has_pre_base_resist") and sec3_res.get("tech_resist_1"):
        tr1 = int(sec3_res["tech_resist_1"])
        tr1_up = (tr1 / curr_price - 1.0) * 100.0 if curr_price > 0 else 0.0
        pre_resist_note = (
            f"\n> **🧱 [반도체 소부장·추세주 선행 매물대 저항 (`TP1 = Base` 본 목표 분리)]**: "
            f"직전 차트 매물대 저항(**`{tr1:,}원`**, `{tr1_up:+.1f}%`)이 `Base` 적정가(`{sec3_res['base_auto']:,}원`) 하단에 위치합니다. "
            f"`TP1`은 `Base`에 닻을 고정하되, **`{tr1:,}원`** 도달 시 거래량 돌파 실패하면 20~30% 스윙 부분 익절·안착 시 홀딩으로 대응하십시오.\n"
        )

    s12 = step1_2_res or {}
    s13 = s13_resolved or {}
    s18 = step1_8_res or {}
    bn_f_raw = s12.get("bottleneck_factors", [])
    if isinstance(bn_f_raw, dict):
        bn_f_capa = bn_f_raw.get("capa_shortage", "N/A")
        bn_f_tech = bn_f_raw.get("tech_gap_moat", "N/A")
        bn_f_pat = bn_f_raw.get("patent_qual_lockin", "N/A")
    elif isinstance(bn_f_raw, list):
        bn_f_capa = bn_f_raw[0] if len(bn_f_raw) > 0 else "N/A"
        bn_f_tech = bn_f_raw[1] if len(bn_f_raw) > 1 else "N/A"
        bn_f_pat = bn_f_raw[2] if len(bn_f_raw) > 2 else "N/A"
    else:
        bn_f_capa = bn_f_tech = bn_f_pat = "N/A"

    sec_pen_val = s12.get("second_penetration_pct") or s12.get("second_scurve_penetration_pct")
    sec_pen_str = (
        f" (2차 S-Curve 침투율 `{sec_pen_val:.1f}%`)"
        if sec_pen_val
        else ""
    )
    _pen_st = s12.get("penetration_source_status")
    _pen_src = str(s12.get("penetration_source") or "").replace("|", "/").strip()
    if _pen_st == "pdf_verified" and _pen_src:
        pen_src_tag = f" · 출처: `{_pen_src}` (PDF원문검증✅)"
    elif _pen_st == "cited_source" and _pen_src:
        pen_src_tag = f" · 출처: `{_pen_src}`"
    elif _pen_st == "registry_verified" and _pen_src:
        pen_src_tag = f" · 출처: `{_pen_src}` (레지스트리검증✅)"
    elif _pen_st == "pdf_mismatch_blocked":
        pen_src_tag = " · 🚫 `PDF 원문 수치 불일치(할증 0% 차단)`"
    elif _pen_st == "pdf_page_missing_blocked":
        pen_src_tag = " · 🚫 `PDF 페이지 미기재(할증 0% 차단)`"
    elif _pen_st == "unsourced_blocked":
        pen_src_tag = " · 🚫 `출처 미기재(할증 0% 차단)`"
    elif _pen_st == "unverified_legacy":
        pen_src_tag = " · ⚠️ `출처 미확인(구버전 추정)`"
    else:
        pen_src_tag = ""
    _bn_src = str(s12.get("bottleneck_source") or "").replace("|", "/").strip()
    bn_src_tag = (
        f" · 근거: `{_bn_src}`"
        if (_bn_src and _bn_src != str(s12.get("bottleneck_lead_reason") or "").strip())
        else ""
    )

    pe_block = format_price_eq_markdown_block(price_eq_eval)

    s18_tsr = float(s18.get("tsr_pct", s18.get("payout_ratio_pct", 0.0)))
    s18_dps = float(s18.get("dps", 0.0))
    s18_tr_sh = int(s18.get("treasury_shares", 0))
    s18_tr_pct = float(s18.get("treasury_ratio_pct", 0.0))
    s18_mezz_eok = float(s18.get("mezzanine_eok", 0.0))
    s18_mezz_pct = float(s18.get("mezzanine_pct", 0.0))
    s18_rel_eok = float(s18.get("related_party_eok", 0.0))
    s18_rel_label = (
        f"상장모회사·계열사 정상유통 **`{s18_rel_eok:,.1f}억`**"
        if s18.get("is_listed_parent_sales")
        else f"특수관계인 거래 **`{s18_rel_eok:,.1f}억`**"
    )
    s18_gd_pct = s18.get("gov_discount_pct")
    s18_gd_str = f" / 거버넌스 할인 **`-{float(s18_gd_pct):.1f}%`**" if s18_gd_pct else ""
    s18_gov_note = s18.get("k_gov_note") or s18.get("tunneling_status") or "N/A"

    _drv_util = float(s12.get("capa_util_pct", 0.0) or 0.0)
    _drv_opm = float(s12.get("curr_opm_pct", 0.0) or 0.0)
    _drv_op_bull = float(sec3_res.get("implied_op_bull_a_eok", 0.0) or 0.0)
    _drv_op_base = float(sec3_res.get("implied_op_base_a_eok", 0.0) or 0.0)
    _drv_kgov = float(s18.get("kgov_mult", 1.0) or 1.0)
    _drv_ks = str(sec2_res.get("kill_switch_guide") or "분기 영업익 QoQ -15% 하회").replace("|", "/").strip()
    _drv_util_txt = f"현 가동률 {_drv_util:.1f}%" if _drv_util > 0 else "주력 사업/수주 가동률"
    _drv_s13_lbl = str(s13.get("final_label") or "⚖️ 유지·중립").replace("|", "/")
    _drv_s13_core = str(s13.get("bm_core_driver") or "BM 핵심인자").replace("|", "/")[:48]
    _bull_prompt = (
        f"[AI 작성 필수: 전방 고객사·핵심 제품 믹스/ASP 상승 + Step 1.3 핵심인자({_drv_s13_core}) 가속·{_drv_util_txt} 상단 돌파 + "
        f"연간 내재 OP {_drv_op_bull:,.1f}억 달성 및 멀티플 리레이팅·주주환원 촉매 구체 서술]"
    )
    _base_prompt = (
        f"[AI 작성 필수: 주력 사업 {_drv_util_txt}·현 OPM {_drv_opm:.1f}% 안착 + 연간 내재 OP {_drv_op_base:,.1f}억 "
        f"본업 유지 + Step 1.3 OP기울기({_drv_s13_lbl}, 대안A 단독반영)·병목·거버넌스(kgov ×{_drv_kgov:.2f}) 구체 서술]"
    )
    _bear_prompt = (
        f"[AI 작성 필수: 전방 수요 둔화·가동률 하락/변동비율 상승 역레버리지 + Kill-Switch({_drv_ks}) 발동 및 "
        f"OPM 축소·하방 디레이팅 촉발 조건 구체 서술]"
    )

    s13_fix = s13.get("fixed_cost_ratio_pct")
    s13_var = s13.get("var_cost_ratio_pct")
    s13_prev_var = s13.get("prev_var_cost_ratio_pct")
    s13_var_d = s13.get("var_cost_delta_pctp")
    s13_cm = s13.get("contribution_margin_pct")
    s13_dol = s13.get("dol")
    s13_emp_dol = s13.get("empirical_dol")
    emp_dol_str = f" / DART 실측 회귀 DOL **`{s13_emp_dol:.2f}배`**" if s13_emp_dol is not None else ""
    var_delta_str = (
        f" (전기 `{s13_prev_var:.1f}%` 대비 `{s13_var_d:+.1f}%p`)"
        if (s13_prev_var is not None and s13_var_d is not None)
        else ""
    )
    if s13_fix is not None and s13_var is not None and s13_dol is not None:
        s13_cost_cell = f"고정비율 **`{s13_fix:.1f}%`** / 변동비율 **`{s13_var:.1f}%`**{var_delta_str} / 공헌이익률 `{s13_cm:.1f}%` ➔ 이론 DOL **`{s13_dol:.2f}배`**{emp_dol_str}"
    elif s13_dol is not None:
        s13_cost_cell = f"DART 분기 시계열 실측 DOL **`{s13_dol:.2f}배`** (`비용의 성격별 분류` 주석 정밀 입력 권장)"
    else:
        s13_cost_cell = "미입력 (`1단계` DART `비용의 성격별 분류` 주석 고정비·변동비 확인 권장)"
    s13_tr_map = {"up": "📈상승", "flat": "➡️보합", "down": "📉하락", None: "미입력"}
    s13_var_map = {"down": "🟢하락(마진우호)", "flat": "➡️보합", "up": "🔴상승(원가압박)", None: "미입력"}
    s13_trend_cell = (
        f"가동률/볼륨 **{s13_tr_map.get(s13.get('util_trend'), '미입력')}** (`{float(s13.get('capa_util_pct', 0.0)):.1f}%`) · "
        f"변동비율 **{s13_var_map.get(s13.get('var_cost_trend'), '미입력')}**{var_delta_str} · "
        f"신규증설 `{'✅확정' if s13.get('capa_expand') else '없음'}` · ASP인상 `{'✅확정' if s13.get('asp_up') else '없음'}`"
    )
    s13_base_m = float(s13.get("op_slope_base_mult", 1.0))
    s13_bull_m = float(s13.get("op_slope_bull_mult", 1.0))

    s2_roe_note = (
        f" ⚠️ 본업 NOPAT ROE **`{sec2_res['core_nopat_roe']:.1f}%`** (표면 `{sec2_res['curr_roe']:.1f}%` 일회성 착시 보정)"
        if sec2_res.get("roe_non_op_distortion") and sec2_res.get("core_nopat_roe") is not None
        else ""
    )
    s2_type_summary = sec2_res.get("verdict", "🟢 [유형 A]")
    applied_win = sec3_res.get("applied_band_window", "3Y")
    band_3y_txt = (
        f"3Y PBR p20 `{sec2_res['pbr_3y_p20']:.2f}x`~p65 `{sec2_res['pbr_3y_p65']:.2f}x`~p90 `{sec2_res['pbr_3y_p90']:.2f}x`"
        if sec2_res.get("pbr_3y_p90") is not None
        else "3Y PBR N/A"
    )
    band_5y_txt = (
        f"5Y(60M) PBR p20 `{sec2_res['pbr_5y_p20']:.2f}x`~중위 `{sec2_res['pbr_5y_median']:.2f}x`~p90 `{sec2_res['pbr_5y_p90']:.2f}x`"
        if sec2_res.get("pbr_5y_p90") is not None
        else ""
    )
    if applied_win == "5Y" and band_5y_txt:
        s2_band_note = f"**[적용: 5Y]** {band_5y_txt} (참고: {band_3y_txt})"
    elif band_5y_txt:
        s2_band_note = f"**[적용: {applied_win}]** {band_3y_txt} | [참고 5Y] {band_5y_txt}"
    else:
        s2_band_note = f"**[적용: {applied_win}]** {band_3y_txt}"

    s2_cycle_lvl_txt = f"{sec2_res.get('cycle_level_label', '🟡 사이클 중간 궤도')} ({sec2_res.get('cycle_level_detail', 'N/A')})"
    s2_data_q = sec2_res.get("latest_quarter_label", "N/A")
    s2_yoy_q = sec2_res.get("yoy_quarter_summary_str", "N/A")
    s2_ttm_s = sec2_res.get("ttm_summary_str", "N/A")
    bull_mult_col = sec3_res.get("bull_mult_label") or f"{sec8_res['primary_metric']} 상위 90% (대안A ×{sec3_res['bull_mult_a']:.4f})"
    base_mult_col = sec3_res.get("base_mult_label") or f"{sec8_res['primary_metric']} 상위 65% (대안A ×{sec3_res['base_mult_a']:.4f})"
    bear_mult_col = sec3_res.get("bear_mult_label") or "하방 지지선 (할증 0% 고정)"

    sens = sec3_res.get("sensitivity") or {}
    sens_block = ""
    if sens:
        sens_block = f"""
### 📌 [코드 자동 생성 2-E] 핵심 가정 민감도 & 확률가중 기대가치 (25/50/25 고정) 요약표
| 민감도 비교 축 (큰 손잡이 ➔ 작은 손잡이) | 산출 적정주가 (원) | 현행 Base(`{sens.get('anchor_base_b', 0):,}원`) 대비 | 현재가(`{int(curr_price):,}원`) 대비 | 해석 및 시사점 |
| :--- | :---: | :---: | :---: | :--- |
| **① 보수 중립 (5Y 중위 PBR p50 + 3Y 평균 PER)** | **`{sens.get('p50_median_base', 0):,}원`** | **`{sens.get('p50_vs_base_pct', 0.0):+.1f}%`** | `{(sens.get('p50_median_base', 0)/curr_price - 1)*100 if curr_price else 0:+.1f}%` | 멀티플 퍼센타일(`p65 → p50`) 변경 시 가장 큰 적정가 민감도 |
| **② 5년 풀사이클 밴드 전환 (5Y PBR p65 적용)** | **`{sens.get('pbr_5y_p65_base', 0):,}원`** | **`{sens.get('pbr_5y_p65_vs_base_pct', 0.0):+.1f}%`** | `{(sens.get('pbr_5y_p65_base', 0)/curr_price - 1)*100 if curr_price else 0:+.1f}%` | 3Y vs 5Y(60M) 밴드 잣대 차이 (Bull 5Y p90: `{sens.get('pbr_5y_p90_bull', 0):,}원`, `{sens.get('pbr_5y_p90_vs_bull_pct', 0.0):+.1f}%`) |
| **③ 현행 기준 닻 (🛡️ 대안 B · 적용 `{sens.get('applied_band_window', '3Y')}`)** | **`{sens.get('anchor_base_b', 0):,}원`** | `0.0%` | `{b_up_b:+.1f}%` | 순수 DART 역사적 밴드 닻 (PER `{int(round(sens.get('applied_w_per', 0)*100))}%` / PBR `{int(round(sens.get('applied_w_pbr', 1)*100))}%`) |
| **④ 선행 기울기·병목·환원 반영 (🚀 대안 A)** | **`{sens.get('model_a_base', 0):,}원`** | **`{sens.get('model_a_vs_base_pct', 0.0):+.1f}%`** | `{b_up_a:+.1f}%` | Step 1.2/1.3/1.8 가중치(`×{sec3_res['base_mult_a']:.4f}`) 단독 반영 효과 |
| **⑤ 확률가중 기대가치 (25/50/25 고정)** | **🛡️ `{sens.get('ev_weighted_b', 0):,}원` / 🚀 `{sens.get('ev_weighted_a', 0):,}원`** | - | **🛡️ `{sens.get('ev_upside_b_pct', 0.0):+.1f}%` / 🚀 `{sens.get('ev_upside_a_pct', 0.0):+.1f}%`** | 확증편향·이중가산 차단을 위해 25/50/25 고정 유지 |
"""

    capex_block = ""
    if capex_on:
        cx = s13_capex
        cx_b = float(cx.get("capex_cycle_base_mult", 1.0))
        cx_u = float(cx.get("capex_cycle_bull_mult", 1.0))
        cx_cb = float(cx.get("combined_op_capex_base_mult", s13_base_m))
        cx_cu = float(cx.get("combined_op_capex_bull_mult", s13_bull_m))
        cx_ev = str(cx.get("capex_evidence") or "미기재 (No-Source-No-Boost 적용)").replace("|", "/")
        cx_tier = str(cx.get("tier_grade") or "N/A").replace("|", "/")
        cx_lead = " · ".join(
            x for x in (
                cx.get("cycle2_peak_lead"),
                cx.get("cycle2_idm_lag"),
                cx.get("cycle2_dart_peak"),
            ) if x
        ).replace("|", "/") or "마스터보고서 미매칭"
        cx_rot = str(cx.get("rotation_rejection_summary") or "6단계 순차 순환매 통계적 기각 · 거시 선반영 경고 참조").replace("|", "/")[:160]
        cx_guard = str(cx.get("capex_guardrail_summary") or "정상").replace("|", "/")
        cx_pre_list = cx.get("pre_lane_active") or []
        cx_phys_list = cx.get("phys_lane_active") or []
        cx_max_cert = str(cx.get("pre_lane_max_cert") or "NONE").upper()
        if cx_pre_list:
            _pre_items = ", ".join(
                f"{str(p.get('fab', '')).replace('|', '/')} [{p.get('cert', '')}·{p.get('targetSt', '')} {p.get('s', '')}~{p.get('e', '')}]"
                for p in cx_pre_list[:3]
            )
            if len(cx_pre_list) > 3:
                _pre_items += f" 외 {len(cx_pre_list)-3}건"
            cx_pre_summary = f"최고 확신도 **`{cx_max_cert}`** ({len(cx_pre_list)}건): {_pre_items}"
        else:
            cx_pre_summary = f"활성 없음 (`{cx_max_cert}`)"
        if cx_phys_list:
            _phys_items = ", ".join(
                f"{str(p.get('fab', '')).replace('|', '/')} [{p.get('cert', '')}·{p.get('st', '')} {p.get('s', '')}~{p.get('e', '')}]"
                for p in cx_phys_list[:3]
            )
            if len(cx_phys_list) > 3:
                _phys_items += f" 외 {len(cx_phys_list)-3}건"
            cx_phys_summary = f"진행 중 ({len(cx_phys_list)}건): {_phys_items}"
        else:
            cx_phys_summary = "진행 중 없음 (0건)"
        cx_quad_lbl = str(cx.get("mismatch_quadrant_label") or "N/A").replace("|", "/")
        cx_quad_guide = str(cx.get("mismatch_action_guide") or "").replace("|", "/")
        cx_proxy_guide = str(cx.get("stage_proxy_guide") or "N/A").replace("|", "/")
        capex_block = f"""

### 📌 [코드 자동 생성 1-D-B] Step 1.3-B 반도체 팹건설 6단계 CAPEX 사이클 연동 진단표 (옵트인 전용 · 🚀대안 A 단독 반영 · v5.4.2)
| Step 1.3-B 진단 항목 | 실측·파싱 결과 (`semi_capex_enabled=True`) | 코드 판정 및 🚀 대안 A 단독 반영 (`🛡️ 대안 B 100% 불변`) |
| :--- | :--- | :--- |
| **① 팹 공정 Stage & Tier 등급** | **`{str(cx.get('fab_stage') or 'N/A').replace('|', '/')}`** (`{cx.get('fab_stage_source', 'auto')}`) / Tier: **`{cx_tier}`** | 참조 마스터: `{str(cx.get('report_filename') or 'CLI 단독').replace('|', '/')}` |
| **② CAPEX 국면 & DART/프록시 출처** | **`{cx.get('capex_cycle_phase', 'neutral')}`** ({cx.get('capex_cycle_phase_label', '')})<br>• 출처: `{cx_ev}` | 상태: `{cx.get('capex_source_status', 'neutral')}` |
| **③ 섹션 8 상단 선반영(`preBars`) · 하단 물리 Gate(`bars`)** | • 상단 선반영(진행중/90일내): {cx_pre_summary}<br>• 하단 물리 Gate(진행중): {cx_phys_summary} | `pre_lane_max_cert={cx_max_cert}` (`pre_expand`는 `HI` 확정 관문 필수) |
| **④ 2×2 믹스매칭 사분면 & Stage별 초선행 프록시** | **{cx_quad_lbl}**<br>• 프록시: {cx_proxy_guide} | {cx_quad_guide} |
| **⑤ 2차 사이클 선행성 & 순차 기각** | {cx_lead}<br>• 기각·경고: {cx_rot} | 3차 OOS: {str(cx.get('cycle3_oos_summary') or 'N/A').replace('|', '/')} |
| **⑥ 이중가산 방지·안티-피크아웃 가드** | {cx_guard} | {'🚨 **Track 2 돌파매수 즉시 차단 (감속/피크 경고)**' if cx.get('capex_decel_warn') else '🛡️ **대안 B·신규 SOP 매수가 100% 불변**'} |
| **⑦ CAPEX 계수 & Step 1.3 통합 계수** | CAPEX 단독 Base `×{cx_b:.4f}` / Bull `×{cx_u:.4f}` | **Step 1.3+1.3-B 통합(🚀A단독): Base `×{cx_cb:.4f}` / Bull `×{cx_cu:.4f}`** |"""

    auto_md = f"""<!-- [AUTO-GENERATED BY backtest_valuation.py v5.3 — DO NOT EDIT NUMBERS MANUALLY] -->

### 📌 [코드 자동 생성 1] SOTP 장부 분해 & 4대 레짐 · 3기준점 실적 요약표
| 검증 항목 | 코드 실측 수치 | 판정 결과 (Code Verdict) |
| :--- | :--- | :--- |
| **단일 기준 주가 / DART 기준 분기** | **`{int(curr_price):,}원`** (DART 확정: **`{s2_data_q}`**) | 전 Phase 1~3 및 타 시스템 교차 대조 기준 |
| **지배주주 순이익 귀속률** | **`{sec2_res['controlling_ratio_pct']:.1f}%`** | 비지배지분 차감 완료 |
| **Section 2 가치함정 · 적용 밴드 판정** | {s2_band_note}{s2_roe_note} | {s2_type_summary} |
| **Section 2 사이클 위치 (수준 분리)** | {sec2_res.get('cycle_level_detail', 'N/A')} | **{sec2_res.get('cycle_level_label', '🟡 사이클 중간 궤도')}** (기울기와 독립 표시) |
| **Step 1.5 비영업자산 비중 (SOTP 20% 룰)** | 장부 대비 **`{sotp_res['non_op_ratio_book_pct']:.1f}%`** / 시총 대비 **`{sotp_res['non_op_ratio_mcap_pct']:.1f}%`** | {'🚨 **SOTP 분리 평가 발동** (본업BPS ' + f"{sotp_res['core_bps']:,}원)" if sotp_res['sotp_triggered'] else '🟢 **본업 자산 중심 (<20%)**'} |
| **Step 1.5 본업 이익 유지력 (Core ROIC)** | TTM 영업이익 **`{sotp_res['nopat_eok']/0.78:,.1f}억`** (NOPAT **`{sotp_res['nopat_eok']:,.1f}억`**) | {'✅ **본업 이익 유지 견고**' if sotp_res['core_profit_sustainable'] else '⚠️ **본업 수익성 변동 주의**'} |
| **Step 2.0 4대 레짐 변화 체크** | {' / '.join(regime_res['flags']) if regime_res['flags'] else '설비·자본·비영업·믹스 급변 없음'} | {'🔄 **레짐 변화 반영 필수**' if regime_res['regime_changed'] else '🟢 **과거 밴드 연속성 유효**'} |
| **Step 3.0 사이클 고점 함정 가드레일** | {sec3_res['peak_trap_reason'] if sec3_res['is_peak_trap'] else '피크 이익 과열 미해당'} | {'🚨 **피크 멀티플 제한 & Mid-Cycle 캡 발동**' if sec3_res['is_peak_trap'] else '🟢 **정상 멀티플 적용**'} |
| **3기준점 실적 ① 직전 분기 대비 (QoQ)** | {sec2_res['qoq_summary_str']} | {sec2_res['qoq_eps_detail']} |
| **3기준점 실적 ② 전년 동기 대비 (YoY 단독)** | {s2_yoy_q} | 기간 편향 차단용 동일 분기 YoY·OPM 대조 |
| **3기준점 실적 ③ 최근 4분기 누적 (TTM YoY)** | {s2_ttm_s} | 연간 환산 추세·실현 레버리지 대조 |
| **가설 반증 임계치 (2단 Kill-Switch)** | **{sec2_res['kill_switch_guide']}** | 1순위 선행 KPI 우선 · 2순위 실적 하한 미달 시 `[약화]` |

### 📌 [코드 자동 생성 1-B] Step 1.2 S-Curve 10% 변곡점 · 3축 구조적 병목(Capa·기술·특허) · 리드타임 & Step 1.8 K-주주환원 진단표 (v5.3)
| 진단 축 (3-Axis + K-Return) | 실측 지표 및 근거 | 코드 판정 및 Phase 3 목표주가 가중치 |
| :--- | :--- | :--- |
| **① 전방 시장 침투율 (10% 변곡점 여부)** | 1차 침투율 **`{s12.get('penetration_pct', 0.0):.1f}%`**{sec_pen_str} (`{s12.get('penetration_zone', 'N/A')}`){pen_src_tag} | {'🚫 **출처 검증 실패 · 침투율 할증 0% 차단**' if str(_pen_st or '').endswith('_blocked') else ('🔒 **본업 단독 구조적 병목 평가 (침투율 할증 0%)**' if s12.get('core_bottleneck_only_mode') else ('🔥 **10% 골든 변곡점 발화 구간**' if s12.get('is_near_10pct_inflection') else '📌 **확산/성숙 구간 진행**'))} (3축 통합 Base `×{s12.get('total_sc_bn_base_mult', 1.0):.2f}` / Bull `×{s12.get('total_sc_bn_bull_mult', 1.0):.2f}`) |
| **②-A 물리적 Capa 병목 (가동률/증설)** | 공장 가동률 **`{s12.get('capa_util_pct', 0.0):.1f}%`** — {bn_f_capa} | {'🔒 **풀가동 공급 병목 확인**' if s12.get('capa_util_pct', 0) >= 85 else '🟢 **여유 Capa 보유**'} |
| **②-B 기술격차 해자 (OPM/수율/단가결정력)** | 현 OPM **`{s12.get('curr_opm_pct', 0.0):.1f}%`** — {bn_f_tech} | 고마진 가격전가력(Pricing Power · FX 중립 점검) |
| **②-C 원천특허 · 글로벌 벤더 퀄(Qual) 락인** | {bn_f_pat} | 후발주자 진입장벽(Switching Cost) 점검 |
| **③ 병목 해소 예상 소요기간 (Lead Time)** | **`{s12.get('bottleneck_grade', 'C')}등급`** (해소 리드타임 **`{s12.get('bottleneck_lead_time_months', 0)}개월`**) | {s12.get('bottleneck_lead_reason', 'N/A')}{bn_src_tag} (PEG 계수 `{s12.get('peg_factor', 0.80):.2f}`) |
| **③-B S-Curve 3대 매도·디레이팅 시그널** | {s12.get('sell_signal_summary', '🟢 해당 없음')} | {'🚨 **S-Curve 할증 박탈 & 목표주가 디레이팅 반영**' if s12.get('scurve_sell_triggered') else '🟢 **매도 시그널 미감지 (정상 평가)**'} |
| **④-A K-주주환원 (배당 · TSR · 분리과세)** | DPS **`{s18_dps:,.0f}원`** (배당수익률 **`{s18.get('div_yield_pct', 0.0):.2f}%`** / 성향 `{s18.get('payout_ratio_pct', 0.0):.1f}%` / TSR `{s18_tsr:.1f}%`) | {s18.get('tax_incentive_status', 'N/A')} |
| **④-B 자사주 · 환원절벽 · 메자닌(CB/BW)** | 자사주 **`{s18_tr_sh:,}주`** (`{s18_tr_pct:.2f}%`) / 미상환 메자닌 **`{s18_mezz_eok:,.1f}억`** (희석 `{s18_mezz_pct:.1f}%`) | {s18.get('cliff_status', 'N/A')} / {s18.get('overhang_status', 'N/A')} |
| **④-C 지배구조 · 내부거래 · 거버넌스 (Step 1.8)** | {s18_rel_label}{s18_gd_str} | {s18.get('tunneling_status', 'N/A')} — {s18_gov_note} (`kgov_mult = ×{s18.get('kgov_mult', 1.0):.4f}`) |
| **⑤ 레드팀 역산 Capa 천장 검증 (Red-Team)** | 대안 A 연간 내재 영업이익: Base **`{sec3_res.get('implied_op_base_a_eok', 0.0):,.1f}억`** / Bull **`{sec3_res.get('implied_op_bull_a_eok', 0.0):,.1f}억`** | {sec3_res.get('red_team_capa_verdict', 'N/A')} |

### 📌 [코드 자동 생성 1-D] Step 1.3 비즈니스 구조 연계 영업이익 핵심인자 · 영업레버리지(DOL) · 선행 OP 기울기 진단표 (v5.3 · 🚀대안 A 단독 반영)
| Step 1.3 진단 축 | DART 공시 · 신뢰 자료 실측 근거 | 코드 판정 및 🚀 대안 A 단독 반영 (`🛡️ 대안 B 미변경`) |
| :--- | :--- | :--- |
| **① BM 연계 영업이익 핵심인자 (Type {s13.get('sector_type', 'A')})** | {str(s13.get('bm_core_driver', 'N/A')).replace('|', '/')} | `{s13.get('sector_mode_label') or ('제조·고정비 정밀 모드' if s13.get('is_mfg_precision_mode') else '비제조/소비재 공통 프레임')}` (모드: `{s13.get('input_mode', 'auto')}`) |
| **② 비용구조 & 이론 vs 실측 DOL** | {s13_cost_cell} | {'⚠️ **이론 vs 실측 DOL 괴리(준변동비 점검)**' if s13.get('dol_divergence_warn') else ('🔥 **고정비 레버리지 고감도 구조 (DOL≥2.5x / 고정비≥25%)**' if s13.get('is_high_fixed_cost') else '🟢 **표준 비용구조**')} (`{s13.get('dol_source', 'N/A')}`) |
| **③ 핵심인자 추세 & DART 2차 도함수** | {s13_trend_cell}<br>• DART 실측 가속도: {s13.get('dart_2nd_summary', 'N/A')} | 원시 기울기 **`{s13.get('raw_grade', 'neutral')}`** / 신뢰도 등급 **`{s13.get('slope_evidence', 'auto')}`** |
| **④ 3중 한국형 안티-피크아웃 가드레일** | {str(s13.get('guardrail_summary', '🟢 정상 통과')).replace('|', '/')} | {'🚨 **Track 2 돌파매수 자동 차단 (감속/역성장 경보)**' if s13.get('op_slope_decel_warn') else '🛡️ **대안 B 순수 DART 닻 100% 보존 + 대안 A 가드레일 검증 완료**'} |
| **④-B KR-DOL 연속 배율 (v5.2.3)** | {str(s13.get('dol_scale_note', '미적용')).replace('|', '/')} | DOL 크기 비례 기울기 증폭/감쇠 `×{float(s13.get('dol_scale', 1.0)):.2f}` (기준 DOL 2.5 · 범위 0.6~1.4) |
| **④-C KR-컨센서스 이중가산 흡수 (v5.2.3)** | {str(s13.get('consensus_absorb_note', '미적용')).replace('|', '/')} | 흡수 전 Base `×{float(s13.get('op_slope_base_mult_pre_absorb', s13_base_m)):.4f}` ➔ 흡수 후 `×{s13_base_m:.4f}` (상방 한정 · 하방 100% 유지) |
| **⑤ 최종 선행 OP 기울기 계수 (`op_slope_mult`)** | **{s13.get('final_label', '⚖️ 유지·중립')}** | **🚀 대안 A 단독 반영: Base `×{s13_base_m:.4f}` (`{(s13_base_m-1)*100:+.1f}%`) / Bull `×{s13_bull_m:.4f}` (`{(s13_bull_m-1)*100:+.1f}%`)** |{capex_block}

### 📌 [코드 자동 생성 2] Phase 3 6열 시나리오 밸류에이션 표 (주 지표: {sec8_res['primary_metric']} · 적용 밴드: `{applied_win}`)
| 시나리오 | 확률 (고정) | 핵심 드라이버 가정 (AI 해석 영역) | 적용 멀티플 · 산식 (코드 투명 공개) | 적정주가 (🛡️대안 B / 🚀대안 A) | 현재가 대비 등락률 (🛡️대안 B / 🚀대안 A) |
| :--- | :---: | :--- | :--- | :--- | :--- |
| **Bull (호황 상단)** | **25%** | {_bull_prompt} | {bull_mult_col} | 🛡️ **{sec3_res['bull_auto']:,}원** / 🚀 **{sec3_res['bull_auto_a']:,}원** | 🛡️ **{u_up_b:+.1f}%** / 🚀 **{u_up_a:+.1f}%** |
| **Base (기본 적정)** | **50%** | {_base_prompt} | {base_mult_col} | 🛡️ **{sec3_res['base_auto']:,}원** / 🚀 **{sec3_res['base_auto_a']:,}원** | 🛡️ **{b_up_b:+.1f}%** / 🚀 **{b_up_a:+.1f}%** |
{tp1_row}| **Bear (하방 지지)** | **25%** | {_bear_prompt} | {bear_mult_col} | 🛡️ **{sec3_res['bear_auto']:,}원** / 🚀 **{sec3_res['bear_auto']:,}원** | 🛡️ **{d_dn:+.1f}%** / 🚀 **{d_dn:+.1f}%** |
{pre_resist_note}{sens_block}
{pe_block}

### 📌 [코드 자동 생성 3] HTML 계산기 직결 태그 (플레이스홀더 0건)
{canonical_html_tag}
"""
    with open(auto_md_path, "w", encoding="utf-8") as mf:
        mf.write(auto_md)

    print(f"\n  [✅ 파이프라인 SSOT (v5.0) 저장 완료]:")
    print(f"    - 숫자 원본 JSON: {export_json_path}")
    print(f"    - 마크다운 자동 표: {auto_md_path}")
    return canonical_html_tag


def run_valuation_backtest(
    stock_code,
    years=10,
    rerating_date=None,
    corp_name=None,
    base_target=None,
    bull_target=None,
    scurve_override=None,
    dart_exposure=None,
    forward_eps=None,
    expected_dps=0.0,
    early_ignition=False,
    forward_eps_g=None,
    sector_type="A",
    non_op_assets=None,
    net_debt=0.0,
    distb_shares=0,
    total_shares=0,
    fcf=0.0,
    norm_fcf=None,
    mid_cycle_fcf=None,
    export_json=None,
    penetration_pct=None,
    second_penetration_pct=None,
    penetration_source=None,
    bottleneck_grade=None,
    bottleneck_months=None,
    bottleneck_source=None,
    capa_util_pct=None,
    require_penetration_source=True,
    payout_ratio=None,
    buyback_cliff=None,
    related_party_eok=None,
    governance_discount=None,
    anchor_price=None,
    shortage_easing=False,
    slope_decel=False,
    policy_headwind=False,
    tsr_pct=None,
    mezzanine_eok=None,
    mezzanine_pct=None,
    listed_parent_sales=None,
    gov_note=None,
    bm_core_driver=None,
    fixed_cost_ratio=None,
    var_cost_ratio=None,
    prev_var_cost_ratio=None,
    util_trend=None,
    var_cost_trend=None,
    op_slope=None,
    slope_evidence=None,
    capa_expand=False,
    asp_up=False,
    value_trap_override=None,
    lead_kpi_gate=None,
    semi_capex=False,
    fab_stage=None,
    capex_cycle_phase=None,
    capex_evidence=None,
    capex_report_path=None,
):
    reset_warnings()
    print("\n======================================================================")
    print(f"📊 [Korean Stock Analyzer v5.2] 4대 밸류에이션 지표 {years}년 풀사이클 백테스트 & SSOT 엔진")
    print(f"   종목코드: {stock_code} | 분석 기간: 최근 {years}년 | 업종유형: Type {sector_type}")
    print("======================================================================")

    bench = fetch_naver_official_metrics(stock_code)
    df_full_week = fetch_weekly_candles(stock_code, count=max(int(years * 52 + 30), 600))
    df_day = fetch_daily_candles(stock_code, count=150)

    if df_full_week.empty:
        print("[Error] 주봉 데이터를 가져올 수 없습니다.")
        return

    curr_price = (
        float(anchor_price)
        if (anchor_price is not None and anchor_price > 0)
        else (
            float(df_day["close"].iloc[-1])
            if not df_day.empty
            else (bench.get("close") or float(df_full_week["close"].iloc[-1]))
        )
    )
    w_close = float(df_full_week["close"].iloc[-1])

    if bench:
        print("\n[1] 🏛️ 제도권 공식 벤치마크 (네이버 금융 / FnGuide / KRX 기준):")
        bps_str = f"{bench['bps']:,.0f}원" if bench.get("bps") else "N/A"
        pbr_str = f"{bench['pbr']:.2f}배" if bench.get("pbr") else "N/A"
        eps_str = f"{bench['eps']:,.0f}원" if bench.get("eps") else "N/A"
        per_str = f"{bench['per']:.2f}배" if bench.get("per") else "N/A"
        div_str = f"{bench['div_yield']:.2f}%" if bench.get("div_yield") else "N/A"
        dps_str = f"{bench['dps']:,.0f}원" if bench.get("dps") else "N/A"

        print(f"    - 단일 기준 주가(일봉 종가): {curr_price:,.0f}원 (참고 주봉 종가: {w_close:,.0f}원)")
        print(f"    - 공식 BPS:  {bps_str} (자사주 제외 보통주+우선주 실질 유통주식수 기준)")
        print(f"    - 공식 PBR:  {pbr_str}")
        print(f"    - 공식 EPS:  {eps_str} (지배주주 기본 주당순이익 기준)")
        print(f"    - 공식 PER:  {per_str}")
        print(f"    - 공식 배당: {div_str} (DPS: {dps_str})")

    start_date = (pd.Timestamp.now() - pd.DateOffset(years=years)).to_pydatetime()
    df = df_full_week[df_full_week["date"] >= start_date].reset_index(drop=True)
    if df.empty:
        df = df_full_week.copy()

    print(
        f"\n[2] 📈 수집된 주봉 데이터셋: {len(df)}개 캔들 ({df['date'].min().strftime('%Y-%m-%d')} ~ {df['date'].max().strftime('%Y-%m-%d')})"
    )
    print(
        f"    - {years}년 역사적 최저가(Trough): {df['close'].min():,.0f}원 ({df.loc[df['close'].idxmin(), 'date'].strftime('%Y-%m-%d')})"
    )
    print(
        f"    - {years}년 역사적 최고가(Peak):   {df['close'].max():,.0f}원 ({df.loc[df['close'].idxmax(), 'date'].strftime('%Y-%m-%d')})"
    )
    print(f"    - 최신 일봉 기준 주가:        {curr_price:,.0f}원")

    if bench.get("bps") and bench["bps"] > 0:
        calc_pbr = curr_price / bench["bps"]
        official_pbr = bench.get("pbr")
        print("\n[3] 🛡️ Sanity Check (유통 BPS & 우선주 희석 정합성 검증):")
        print(
            f"    - 단일 기준 주가({curr_price:,.0f}원) ÷ 공식 BPS({bench['bps']:,.0f}원) = PBR {calc_pbr:.2f}배"
        )
        if official_pbr is not None and official_pbr > 0:
            diff_pct = abs(calc_pbr - official_pbr) / official_pbr * 100
            if diff_pct > 5.0:
                print(
                    f"    ⚠️ [경고] 공식 PBR({official_pbr:.2f}배)과 오차 {diff_pct:.1f}% 발생! 분모(우선주 포함 유통주식수 또는 유상증자 신주) 매핑 확인 필수."
                )
            else:
                print(f"    ✅ [검증 통과] 제도권 공식 PBR({official_pbr:.2f}배)과 정합성 일치.")

    if rerating_date:
        print(f"\n[4] ⚡ 레짐 시프트(Regime Shift) 분기점 설정: {rerating_date}")
        pre_df = df[df["date"] < datetime.strptime(rerating_date, "%Y-%m-%d")]
        post_df = df[df["date"] >= datetime.strptime(rerating_date, "%Y-%m-%d")]
        if not pre_df.empty:
            print(
                f"    - Pre-Rerating (레거시): {len(pre_df)}주 ({pre_df['close'].min():,.0f}원 ~ {pre_df['close'].max():,.0f}원)"
            )
        if not post_df.empty:
            print(
                f"    - Post-Rerating (신사업): {len(post_df)}주 ({post_df['close'].min():,.0f}원 ~ {post_df['close'].max():,.0f}원)"
            )

    dart_ts = load_dart_timeseries(
        stock_code, corp_name=corp_name, stock_name_hint=bench.get("stock_name")
    )
    resolved_corp_name = corp_name or dart_ts.get("corp_name") or bench.get("stock_name") or stock_code

    # [v4.2 Step 1.5] Book Value Decomposition & SOTP 20% Check
    sotp_res = compute_step1_5_balance_sheet_sotp(
        curr_price,
        distb_shares,
        bench,
        dart_ts,
        non_op_assets_eok=non_op_assets,
        net_debt_eok=net_debt,
    )

    # [v4.3 Step 1.2] 3-Axis S-Curve (10% Inflection + Structural Bottleneck + Resolution Lead Time)
    step1_2_res = compute_step1_2_scurve_bottleneck_matrix(
        stock_code,
        resolved_corp_name,
        dart_ts,
        scurve_override=scurve_override,
        dart_exposure=dart_exposure,
        early_ignition=early_ignition,
        penetration_pct=penetration_pct,
        second_penetration_pct=second_penetration_pct,
        bottleneck_grade=bottleneck_grade,
        bottleneck_months=bottleneck_months,
        capa_util_pct=capa_util_pct,
        shortage_easing=shortage_easing,
        slope_decel=slope_decel,
        policy_headwind=policy_headwind,
        penetration_source=penetration_source,
        bottleneck_source=bottleneck_source,
        require_penetration_source=require_penetration_source,
    )

    # [v5.0 Step 1.8] K-Market Specifics & Shareholder Return Scorecard
    step1_8_res = compute_step1_8_k_market_shareholder_return(
        stock_code,
        bench,
        dart_ts,
        distb_shares,
        total_shares,
        payout_ratio=payout_ratio,
        buyback_cliff=buyback_cliff,
        related_party_eok=related_party_eok,
        governance_discount=governance_discount or 0.0,
        tsr_pct=tsr_pct,
        mezzanine_eok=mezzanine_eok,
        mezzanine_pct=mezzanine_pct,
        listed_parent_sales=listed_parent_sales,
        gov_note=gov_note,
    )

    # [v4.2 Step 2.0] 4-Regime Change Check before applying valuation bands
    regime_res = compute_step2_0_regime_change_check(
        dart_ts, sotp_res, rerating_date=rerating_date
    )

    # [Phase 1 Section 8] 4-Metric Backtest & Spurious Filter (with rerating_date isolation)
    sec8_res = compute_phase1_section8_metrics_ranking(
        stock_code, bench, df_full_week, dart_ts, curr_price, rerating_date=rerating_date
    )

    # [Phase 3 Section 2] Value Trap (Dual-Split Review / User Override / Core ROE Guard / 5Y Band) + QoQ Kill-Switch
    sec2_res = compute_section2_value_trap(
        stock_code,
        bench,
        df_full_week,
        dart_ts,
        curr_price,
        rerating_date=rerating_date,
        sector_type=sector_type,
        fixed_cost_ratio=fixed_cost_ratio,
        capa_expand=bool(capa_expand),
        util_trend=util_trend,
        capa_util_pct=(step1_2_res or {}).get("capa_util_pct") or capa_util_pct,
        value_trap_override=value_trap_override,
        lead_kpi_gate=lead_kpi_gate,
    )

    if not export_json and resolved_corp_name:
        default_sr_dir = os.path.join(
            STOCK_RESEARCH_ROOT,
            str(resolved_corp_name),
            "2_Translated_DB",
        )
        if os.path.exists(os.path.dirname(default_sr_dir)):
            export_json = os.path.join(default_sr_dir, "valuation_metrics.json")

    prev_rdcf = {}
    if export_json and os.path.exists(export_json):
        try:
            with open(export_json, "r", encoding="utf-8") as _pf:
                _prev_d = json.load(_pf)
                _prev_s4 = _prev_d.get("section4") or {}
                sec2_res["prev_swing_grade"] = _prev_s4.get("w_swing_grade")
                sec2_res["prev_swing_score"] = _prev_s4.get("w_swing_score")
                prev_rdcf = _prev_d.get("reverse_dcf") or {}
        except Exception:
            pass

    # Pre-compute technical snapshot (weekly swing grade, MFI, POC) and inline EV implied growth for Step 3.0 & C-grade forward_eps guard
    tech_snap = compute_technical_snapshot(df_day, df_full_week, sec2_res)

    # Auto-derive Mid-Cycle 5Y Normalized FCF for cyclical sectors (Type A/B) if not explicitly provided
    eff_mid_cycle_fcf = mid_cycle_fcf
    if eff_mid_cycle_fcf is None and str(sector_type or "A").upper() in ("A", "B", "B2"):
        eff_mid_cycle_fcf = sec2_res.get("mid_cycle_fcf_est_eok")

    inline_rdcf = prev_rdcf
    if distb_shares > 0 and (fcf > 0 or (norm_fcf is not None and norm_fcf > 0) or (eff_mid_cycle_fcf is not None and eff_mid_cycle_fcf > 0)):
        try:
            from calc_reverse_dcf import analyze_reverse_dcf  # noqa: E402
            inline_rdcf = analyze_reverse_dcf(
                price=curr_price,
                distb_shares=distb_shares,
                total_shares=total_shares or distb_shares,
                fcf_eok=fcf,
                net_debt_eok=net_debt,
                norm_fcf_eok=norm_fcf,
                non_op_assets_eok=float(non_op_assets or sotp_res.get("non_op_assets_eok") or 0.0),
                controlling_equity_eok=float(sotp_res.get("book_eq_eok") or 0.0),
                mid_cycle_fcf_eok=eff_mid_cycle_fcf,
            )
        except Exception:
            inline_rdcf = prev_rdcf

    fcf_v_tmp = float((inline_rdcf or {}).get("fcf_eok") or fcf or 0.0)
    ev_implied_g = (
        (inline_rdcf or {}).get("norm_g_ev_pct")
        if (fcf_v_tmp <= 0 and (inline_rdcf or {}).get("norm_g_ev_pct") is not None)
        else (inline_rdcf or {}).get("implied_g_ev_pct")
    )
    mid_cycle_g_ev_pct = (inline_rdcf or {}).get("mid_cycle_g_ev_pct")

    # [Phase 3 Section 3] Stock Nature + Cyclical Peak-Multiple Trap Guard + Step 1.3 BM OP Slope + Model B/A (v5.3)
    bm_slope_params = {
        "bm_core_driver": bm_core_driver,
        "fixed_cost_ratio_pct": fixed_cost_ratio,
        "var_cost_ratio_pct": var_cost_ratio,
        "prev_var_cost_ratio_pct": prev_var_cost_ratio,
        "util_trend": util_trend,
        "var_cost_trend": var_cost_trend,
        "op_slope": op_slope,
        "slope_evidence": slope_evidence,
        "capa_expand": bool(capa_expand),
        "asp_up": bool(asp_up),
    }
    semi_capex_enabled = bool(
        semi_capex or (capex_cycle_phase is not None) or (capex_report_path is not None)
    )
    semi_capex_params = (
        {
            "semi_capex_enabled": True,
            "fab_stage": fab_stage,
            "capex_cycle_phase": capex_cycle_phase or "neutral",
            "capex_evidence": capex_evidence,
            "capex_report_path": capex_report_path,
        }
        if semi_capex_enabled
        else None
    )
    sec3_res = compute_section3_stock_nature_and_tp1(
        stock_code,
        resolved_corp_name,
        bench,
        df_full_week,
        df_day,
        sec2_res,
        curr_price,
        base_target=base_target,
        bull_target=bull_target,
        scurve_override=scurve_override,
        dart_exposure=dart_exposure,
        forward_eps=forward_eps,
        expected_dps=expected_dps,
        early_ignition=early_ignition,
        forward_eps_g=forward_eps_g,
        sector_type=sector_type,
        sotp_res=sotp_res,
        regime_res=regime_res,
        rerating_date=rerating_date,
        step1_2_res=step1_2_res,
        step1_8_res=step1_8_res,
        distb_shares=distb_shares,
        sec8_res=sec8_res,
        tech_snap=tech_snap,
        ev_implied_g=ev_implied_g,
        mid_cycle_g_ev_pct=mid_cycle_g_ev_pct,
        dart_ts=dart_ts,
        bm_slope_params=bm_slope_params,
        semi_capex_params=semi_capex_params,
    )
    step1_3_res = sec3_res.get("step1_3_bm_slope")
    step1_3_capex_res = sec3_res.get("step1_3_capex_cycle")

    # [v4.2 Step 3.5] Multi-Stage Risk Causal Chain Diagnosis
    risk_res = compute_risk_causal_chain_diagnosis(
        dart_ts, sotp_res, sec2_res, net_debt_eok=net_debt
    )

    # [Phase 3 Section 4] Master SOP Indicators & Dual Safety Pin
    sec4_res = compute_section4_master_sop_indicators(
        df_day, df_full_week, sec2_res, sec3_res, tech_snap=tech_snap, anchor_price=curr_price
    )

    # [v5.1 Reference Overlay] Standalone `주가 = (수급 + 실적) × 기대감` Evaluation
    price_eq_eval = compute_3factor_price_equation_eval(
        curr_price,
        sotp_res,
        step1_2_res,
        step1_8_res,
        sec2_res,
        sec3_res,
        sec4_res,
        reverse_dcf_res=inline_rdcf,
        bench=bench,
    )
    print("\n  [🧭 (참고용) 분석 시점 '주가 = (수급 + 실적) × 기대감' 3요소 종합 평가]")
    print(f"    - ① 실적 (E):  {price_eq_eval['earnings_score']}점 ({price_eq_eval['earnings_label']}) — {price_eq_eval['earnings_detail']}")
    print(f"    - ② 수급 (S/D): {price_eq_eval['supply_demand_score']}점 ({price_eq_eval['supply_demand_label']}) — {price_eq_eval['supply_demand_detail']}")
    print(f"    - ③ 기대감 (M): 확장여력 {price_eq_eval['expectation_catalyst_score']}점 ({price_eq_eval['expectation_priced_status']}) — {price_eq_eval['expectation_detail']}")
    print(f"    - ▶ 종합 판정 ({price_eq_eval['composite_score']}점): {price_eq_eval['regime_verdict']}")
    print(f"      • 시사점: {price_eq_eval['reference_action_note']}")

    # [v4.3 Pipeline SSOT] Export valuation_metrics.json & auto_tables.md
    if export_json:
        canonical_tag = export_pipeline_ssot(
            export_json,
            stock_code,
            resolved_corp_name,
            curr_price,
            distb_shares,
            total_shares,
            fcf,
            net_debt,
            bench,
            sotp_res,
            regime_res,
            sec8_res,
            sec2_res,
            sec3_res,
            risk_res,
            sec4_res,
            step1_2_res=step1_2_res,
            step1_3_res=step1_3_res,
            step1_8_res=step1_8_res,
            norm_fcf_eok=norm_fcf,
            price_eq_eval=price_eq_eval,
            step1_3_capex_res=step1_3_capex_res,
        )
    else:
        canonical_tag = (
            f'<div id="dcf-calculator-root" data-price="{int(curr_price)}" '
            f'data-shares="{distb_shares or "[유통주식수]"}" data-total-shares="{total_shares or "[총발행주식수]"}" '
            f'data-fcf="{norm_fcf if (fcf <= 0 and norm_fcf) else (fcf or "[기준FCF억]")}" data-net-debt="{net_debt}" '
            f'data-bear="{sec3_res["bear_auto"]}" data-base="{sec3_res["base_auto"]}" data-bull="{sec3_res["bull_auto"]}" '
            f'data-base-a="{sec3_res["base_auto_a"]}" data-bull-a="{sec3_res["bull_auto_a"]}" '
            f'data-buy1="{sec4_res.get("buy1", 0)}" data-buy2="{sec4_res.get("buy2", 0)}" data-buy3="{sec4_res.get("buy3", 0)}" '
            f'data-stop-pin="{sec4_res.get("init_stop_pin", 0)}" data-poc-low="{sec4_res.get("poc_low", 0)}"></div>'
        )

    print("\n======================================================================")
    print("📋 백테스트 & Phase 3 마스터 SOP 자동 연산 완료 (코드=숫자 연산 / AI=맥락 해석 분리)")
    print(f"   • HTML 계산기 태그 (복사 전용):\n     {canonical_tag}")
    print("======================================================================\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Valuation Indicator Backtester & Pipeline SSOT Engine for Korean Stock Analyzer v5.0"
    )
    parser.add_argument("--code", type=str, required=True, help="Stock code (e.g. 093520)")
    parser.add_argument("--years", type=int, default=10, help="Backtest years (default: 10)")
    parser.add_argument("--rerating-date", type=str, default=None, help="Regime shift date (YYYY-MM-DD)")
    parser.add_argument("--corp-name", type=str, default=None, help="Optional corporation name in my-list (e.g. 하나머티리얼즈)")
    parser.add_argument("--sector-type", type=str, default="A", help="Sector type: A (Continuous/Material), B (Order/Equipment), B2 (Test Consumable), C (Platform/Agency), D (Brand/Consumer), E (Financial), F (Pharma/Bio)")
    parser.add_argument("--base-target", type=float, default=None, help="Optional Base scenario target price (KRW, Model B)")
    parser.add_argument("--bull-target", type=float, default=None, help="Optional Bull scenario target price (KRW, Model B)")
    parser.add_argument("--dart-exposure", type=float, default=None, help="DART verified standalone new-tech revenue exposure %% (e.g. 17.5)")
    parser.add_argument("--forward-eps", type=float, default=None, help="Estimated annual/forward controlling EPS (KRW) to compute Forward BPS")
    parser.add_argument("--forward-eps-g", type=float, default=None, help="Estimated Forward EPS growth rate %% for PEG(0.8~0.95) dynamic rerating")
    parser.add_argument("--expected-dps", type=float, default=0.0, help="Expected annual DPS (KRW) for Forward BPS calculation")
    parser.add_argument("--non-op-assets", type=float, default=None, help="Non-operating assets (investment property, affiliate stakes) in 억 원 for Step 1.5 SOTP 20%% check")
    parser.add_argument("--net-debt", type=float, default=0.0, help="Net debt in 억 원 (+ for net debt, - for net cash)")
    parser.add_argument("--distb-shares", type=int, default=0, help="Floating shares (distb_stock_co) for SSOT HTML tag generation")
    parser.add_argument("--total-shares", type=int, default=0, help="Total issued shares (istc_totqy) for SSOT HTML tag generation")
    parser.add_argument("--fcf", type=float, default=0.0, help="Base FCF in 억 원 for SSOT HTML tag generation")
    parser.add_argument("--norm-fcf", type=float, default=None, help="Owner Normalized FCF in 억 원 when expansion CapEx makes reported FCF <= 0")
    parser.add_argument("--mid-cycle-fcf", type=float, default=None, help="Optional Mid-Cycle (5Y average/normalized) FCF in 억 원 for cyclical peak check")
    parser.add_argument("--export-json", type=str, default=None, help="Explicit output path for valuation_metrics.json (Single Source of Truth)")
    parser.add_argument("--s-curve-phase2", action="store_true", help="Force enable S-Curve Phase 2 (+10%% Base / +12%% Bull) boost")
    parser.add_argument("--early-ignition", action="store_true", help="Enable DART Early Ignition S-Curve gate (+15%% Base / +20%% Bull)")
    parser.add_argument("--no-s-curve", action="store_true", help="Force disable S-Curve Phase 2 boost")
    parser.add_argument("--penetration-pct", type=float, default=None, help="Override 1st S-Curve market penetration %% (requires --penetration-source)")
    parser.add_argument("--second-penetration-pct", type=float, default=None, help="Override 2nd S-Curve market penetration %% (requires --penetration-source)")
    parser.add_argument("--penetration-source", type=str, default=None, help="Mandatory source citation for penetration_pct (e.g. 'Yole 2026 Report p.14')")
    parser.add_argument("--bottleneck-grade", type=str, default=None, help="Override structural bottleneck grade: S (>=24M), A (12~23M), B (<12M), C (None)")
    parser.add_argument("--bottleneck-months", type=int, default=None, help="Override structural bottleneck resolution lead time in months")
    parser.add_argument("--bottleneck-source", type=str, default=None, help="Optional source citation for bottleneck grade/lead-time")
    parser.add_argument("--capa-util-pct", type=float, default=None, help="Override plant capacity utilization %%")
    parser.add_argument("--payout-ratio", type=float, default=None, help="Override dividend payout ratio %%")
    parser.add_argument("--tsr-pct", type=float, default=None, help="Override Total Shareholder Return (TSR, dividends + buybacks) %%")
    parser.add_argument("--buyback-cliff", action="store_true", help="Flag post-buyback/cancellation shareholder return cliff risk")
    parser.add_argument("--mezzanine-eok", type=float, default=None, help="Outstanding CB/BW/EB mezzanine balance in 억 원")
    parser.add_argument("--mezzanine-pct", type=float, default=None, help="Potential dilution %% from outstanding CB/BW/EB mezzanine")
    parser.add_argument("--related-party-eok", type=float, default=None, help="Override related-party revenue in 억 원")
    parser.add_argument("--listed-parent-sales", action="store_true", help="Mark related-party sales as normal listed parent/affiliate channel distribution (no tunneling discount)")
    parser.add_argument("--governance-discount", type=float, default=None, help="Override K-governance discount %% (e.g. 10.0 or -10.0)")
    parser.add_argument("--gov-note", type=str, default=None, help="Explicit governance / tunneling / guarantee note for Step 1.8 scorecard")
    parser.add_argument("--anchor-price", type=float, default=None, help="Optional single price anchor override (KRW) to sync with an existing report date")
    parser.add_argument("--shortage-easing", action="store_true", help="Trigger S-Curve Sell Signal #1: Shortage Easing / Lead-time compression / Dual-vendor entry")
    parser.add_argument("--slope-decel", action="store_true", help="Trigger S-Curve Sell Signal #2: Penetration or YoY/QoQ growth slope deceleration")
    parser.add_argument("--policy-headwind", action="store_true", help="Trigger S-Curve Sell Signal #3: Policy/subsidy rollback or regulatory headwind")
    parser.add_argument("--bm-core-driver", type=str, default=None, help="Step 1.3: Business-model-linked #1~2 OP core profit driver description")
    parser.add_argument("--fixed-cost-ratio", type=float, default=None, help="Step 1.3: Fixed cost %% of sales from DART Cost-by-Nature note (depreciation + fixed labor)")
    parser.add_argument("--var-cost-ratio", type=float, default=None, help="Step 1.3: Variable cost %% of sales from DART Cost-by-Nature note (materials/outsourcing)")
    parser.add_argument("--prev-var-cost-ratio", type=float, default=None, help="Step 1.3: Prior-year variable cost %% of sales for narrative-vs-number direction check")
    parser.add_argument("--util-trend", type=str, default=None, help="Step 1.3: Core volume/utilization trend: up | flat | down")
    parser.add_argument("--var-cost-trend", type=str, default=None, help="Step 1.3: Variable cost ratio trend: down (favorable) | flat | up (margin pressure)")
    parser.add_argument("--op-slope", type=str, default=None, help="Step 1.3: Forward OP slope grade: strong_accel | accel | neutral | decel | contraction")
    parser.add_argument("--slope-evidence", type=str, default=None, help="Step 1.3: Evidence reliability tier: high | medium | low")
    parser.add_argument("--capa-expand", action="store_true", help="Step 1.3: Confirmed new Capa expansion (exempts 92%% utilization physical ceiling guard)")
    parser.add_argument("--asp-up", action="store_true", help="Step 1.3: Confirmed ASP hike or high-margin mix shift (exempts 92%% utilization physical ceiling guard)")
    parser.add_argument("--value-trap", action="store_true", help="User-confirmed Structural Value Trap (Type B): lock both Model B & Model A + SOP to conservative liquidation band")
    parser.add_argument("--no-value-trap", action="store_true", help="User-confirmed Non-Trap (Type A-2 / A): unlock both Model B & Model A + SOP to 5Y cycle normalized band")
    parser.add_argument("--lead-kpi-gate", type=str, default=None, help="Tier-1 leading KPI Kill-Switch & Buy-ladder fundamental gate (e.g. '수주잔고 ≥ 1,000억 & 변동비율 < 60%%')")
    parser.add_argument("--semi-capex", action="store_true", help="[Opt-In Semiconductor Only] Enable 6-stage Fab CAPEX cycle module (default: OFF)")
    parser.add_argument("--fab-stage", type=str, default=None, help="[Opt-In Semiconductor Only] Override Fab Stage (Stage0~Stage5; auto-parsed if omitted)")
    parser.add_argument("--capex-cycle-phase", type=str, default=None, help="[Opt-In Semiconductor Only] CAPEX phase: expand | pre_expand | neutral | decel | peak_warn")
    parser.add_argument("--capex-evidence", type=str, default=None, help="[Opt-In Semiconductor Only] Mandatory DART/Stage-proxy source for expand or pre_expand boost")
    parser.add_argument("--capex-report-path", type=str, default=None, help="[Opt-In Semiconductor Only] Optional direct path override to Fab CAPEX master report (.html/.md)")

    args = parser.parse_args()
    sc_override = True if args.s_curve_phase2 else (False if args.no_s_curve else None)
    vt_override = True if args.value_trap else (False if args.no_value_trap else None)
    bb_cliff = True if args.buyback_cliff else None
    parent_sales = True if args.listed_parent_sales else None

    run_valuation_backtest(
        args.code,
        args.years,
        args.rerating_date,
        args.corp_name,
        args.base_target,
        args.bull_target,
        sc_override,
        dart_exposure=args.dart_exposure,
        forward_eps=args.forward_eps,
        expected_dps=args.expected_dps,
        early_ignition=args.early_ignition,
        forward_eps_g=args.forward_eps_g,
        sector_type=args.sector_type,
        non_op_assets=args.non_op_assets,
        net_debt=args.net_debt,
        distb_shares=args.distb_shares,
        total_shares=args.total_shares,
        fcf=args.fcf,
        norm_fcf=args.norm_fcf,
        mid_cycle_fcf=args.mid_cycle_fcf,
        export_json=args.export_json,
        penetration_pct=args.penetration_pct,
        second_penetration_pct=args.second_penetration_pct,
        penetration_source=args.penetration_source,
        bottleneck_grade=args.bottleneck_grade,
        bottleneck_months=args.bottleneck_months,
        bottleneck_source=args.bottleneck_source,
        capa_util_pct=args.capa_util_pct,
        payout_ratio=args.payout_ratio,
        buyback_cliff=bb_cliff,
        related_party_eok=args.related_party_eok,
        governance_discount=args.governance_discount,
        anchor_price=args.anchor_price,
        shortage_easing=args.shortage_easing,
        slope_decel=args.slope_decel,
        policy_headwind=args.policy_headwind,
        tsr_pct=args.tsr_pct,
        mezzanine_eok=args.mezzanine_eok,
        mezzanine_pct=args.mezzanine_pct,
        listed_parent_sales=parent_sales,
        gov_note=args.gov_note,
        bm_core_driver=args.bm_core_driver,
        fixed_cost_ratio=args.fixed_cost_ratio,
        var_cost_ratio=args.var_cost_ratio,
        prev_var_cost_ratio=args.prev_var_cost_ratio,
        util_trend=args.util_trend,
        var_cost_trend=args.var_cost_trend,
        op_slope=args.op_slope,
        slope_evidence=args.slope_evidence,
        capa_expand=args.capa_expand,
        asp_up=args.asp_up,
        value_trap_override=vt_override,
        lead_kpi_gate=args.lead_kpi_gate,
        semi_capex=args.semi_capex,
        fab_stage=args.fab_stage,
        capex_cycle_phase=args.capex_cycle_phase,
        capex_evidence=args.capex_evidence,
        capex_report_path=args.capex_report_path,
    )