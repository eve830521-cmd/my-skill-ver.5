"""
ksa_orchestrator.py - Unified One-Shot Pipeline Orchestrator for Korean Stock Analyzer (v5.0)

Eliminates multi-step tool-call snowballing (65 tool calls -> 4~6 tool calls) while preserving 100%
of the 18 core accounting/valuation integrity principles.

Subcommands:
  1) init       : Initialize 4 standard folders + 6-column thesis_log.md + company_timeline.md + report skeletons
  2) prep       : Inherit saved SSOT parameters + run backtest_valuation + run calc_reverse_dcf +
                  run 2-Tier lossless PDF verbatim extraction + generate single-read `ai_prep_digest.md`
  3) build      : Deterministically patch SSOT tables/tags/prices in Phase1 & Phase3 (--patch-ssot) +
                  compile Phase 1~3 HTML reports + run validate_report.py
  4) set-models : Customize Tier-1 (Flagship) and Tier-2 (High-Speed) Gemini model names in model_config.json
                  and regenerate 이용방법.md / 이용방법.html
"""

import argparse
import glob
import json
import os
import re
import subprocess
import sys
from datetime import datetime

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SKILL_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE_DIR = os.path.dirname(SKILL_DIR)
sys.path.insert(0, SKILL_DIR)

from ssot_common import (  # noqa: E402
    MY_LIST_ROOT,
    STOCK_RESEARCH_ROOT,
    S_CURVE_REGISTRY_PATH,
    get_model_config,
    update_model_config,
)
from backtest_valuation import (  # noqa: E402
    VERIFIED_BOTTLENECK_AND_KGOV_DB,
    is_valid_source_citation,
    refresh_price_eq_in_ssot,
    run_valuation_backtest,
    verify_penetration_source_against_pdf,
)
from calc_reverse_dcf import (  # noqa: E402
    analyze_reverse_dcf,
    resolve_ctrl_equity,
    update_ssot_json,
)
from parse_pdf import batch_verbatim_extract  # noqa: E402
from validate_report import validate_company, _print as print_validation  # noqa: E402
from deep_research.prompt_builder import (  # noqa: E402
    PROMPT_KINDS,
    USAGE_GUIDE,
    build_prompt as dr_build_prompt,
    dr_dirs,
)
from deep_research.ingest import ingest_company as dr_ingest_company  # noqa: E402
from deep_research.anti_bias import (  # noqa: E402
    audit_untested_hypotheses,
    check_evidence_id_expired,
    detect_dr_delta_triggers,
    load_evidence_ledger,
    load_predictions,
    record_and_audit_blind_independence,
    register_or_score_predictions,
    save_evidence_ledger,
)


def get_company_dir(corp_name):
    return os.path.join(STOCK_RESEARCH_ROOT, corp_name)


def lookup_scurve_keywords(stock_code, corp_name):
    """Finds primary & theme keywords from s_curve_registry.json if available."""
    primary = [corp_name]
    if stock_code:
        primary.append(str(stock_code).zfill(6))
    themes = []
    if os.path.exists(S_CURVE_REGISTRY_PATH):
        try:
            with open(S_CURVE_REGISTRY_PATH, "r", encoding="utf-8") as f:
                reg = json.load(f)
            stocks = reg.get("stocks", {})
            st = stocks.get(str(stock_code).zfill(6), {}) if stock_code else {}
            if not st:
                for k, v in stocks.items():
                    if v.get("name") == corp_name:
                        st = v
                        break
            if st:
                for kw in st.get("anchor_keywords", []):
                    if kw not in primary:
                        primary.append(kw)
                for kw in st.get("scurve_themes", []):
                    if kw not in themes:
                        themes.append(kw)
        except Exception:
            pass
    return primary, themes


def ensure_company_structure(corp_name, stock_code=None):
    """Creates 4 standard folders and initializes Weekly_Trend logs + 2_Translated_DB files."""
    comp_dir = get_company_dir(corp_name)
    subfolders = ["1_Raw_Data", "2_Translated_DB", "3_Final_Reports", "Weekly_Trend"]
    for sf in subfolders:
        os.makedirs(os.path.join(comp_dir, sf), exist_ok=True)

    today = datetime.now().strftime("%Y-%m-%d")
    code_str = f"({str(stock_code).zfill(6)})" if stock_code else ""

    thesis_path = os.path.join(comp_dir, "Weekly_Trend", "thesis_log.md")
    if not os.path.exists(thesis_path):
        thesis_init = f"""# 🎯 {corp_name}{code_str} 포퍼식 반증 투자 가설 로그 (Popperian Falsification Thesis Log — v5.3)

> **최초 생성일**: {today} | **규격**: 6열 표준 포퍼식 반증(2단 Kill-Switch) · 3기준점(QoQ/YoY/TTM) · 활성 핵심 가설 3~5개 압축 (상호 독립 반증지표 필수, SOP 매매규칙 혼입 금지)

## 🔥 활성 핵심 독립 가설 (Active Core Theses — 3~5개 압축 유지)

| 가설 ID (기록일) | 핵심 투자 가설 (Core Thesis) | 📊 3기준점(QoQ · YoY · TTM) 실측 추이 | ✅ 확인 근거 (Bullish Fact) | 🚨 상호 독립 반증 조건 (1순위 선행 KPI · 2순위 2Q합/실적 Kill-Switch) | 판정 상태 |
| :---: | :--- | :--- | :--- | :--- | :---: |
| **H1**<br>({today[2:].replace('-', '.')}) | [본업 수요·물량 사이클 핵심 가설] | [QoQ / 전년동기 YoY / TTM 실측 입력] | [DART/리포트 실측 페이지 근거] | **① 선행 KPI(수주잔고/가동률) 임계치 하회 / ② 2개 분기 합 영업이익 < [숫자]억 시 즉시 [약화]** | `[신규 등록]` |

---

## 📦 아카이브 (폐기 · 병합 완료 가설 이력 로그)

| 가설 ID (폐기/병합일) | 과거 가설 요약 | 폐기/병합 사유 및 근거 | 최종 상태 |
| :---: | :--- | :--- | :---: |
"""
        with open(thesis_path, "w", encoding="utf-8") as f:
            f.write(thesis_init)

    timeline_path = os.path.join(comp_dir, "Weekly_Trend", "company_timeline.md")
    if not os.path.exists(timeline_path):
        timeline_init = f"""# 📅 {corp_name}{code_str} 기업 미시 서사 & 이벤트 누적 타임라인 (`company_timeline.md` — v5.0)

| 기록일자 | 구분 (공시/IR/리포트/점검) | 핵심 이벤트 및 팩트 요약 (숫자·출처 명시) | 가설 영향 및 주가/멀티플 시사점 |
| :---: | :---: | :--- | :--- |
| **{today}** | `초기 세팅` | `{corp_name}{code_str}` 4대 표준 분석 폴더 및 v5.0 SSOT 파이프라인 초기화 완료 | Phase 1~3 최초 심층 분석 대기 |
"""
        with open(timeline_path, "w", encoding="utf-8") as f:
            f.write(timeline_init)

    return comp_dir


def find_latest_global_trend_dir():
    gt_root = os.path.join(STOCK_RESEARCH_ROOT, "Global_Trend")
    if not os.path.exists(gt_root):
        return None
    subdirs = [
        os.path.join(gt_root, d)
        for d in os.listdir(gt_root)
        if os.path.isdir(os.path.join(gt_root, d))
    ]
    if not subdirs:
        return None
    subdirs.sort(key=lambda p: os.path.basename(p), reverse=True)
    return subdirs[0]


def _norm_quarter_tag(q_str):
    """Normalizes quarter strings like '2026Q2', '2026.2Q', '2026-Q2' -> '2026.2Q'."""
    if not q_str:
        return None
    s = str(q_str).strip().upper()
    m = re.match(r"(\d{4})\D*Q([1-4])", s)
    if m:
        return f"{m.group(1)}.{m.group(2)}Q"
    m2 = re.match(r"(\d{4})\D*([1-4])Q", s)
    if m2:
        return f"{m2.group(1)}.{m2.group(2)}Q"
    return s


def latest_statutory_filing_gate(today_dt=None):
    """Returns the most recent statutory KRX/DART quarterly filing deadline cutoff date (<= today)."""
    from datetime import date as _date
    t = today_dt.date() if isinstance(today_dt, datetime) else (today_dt or _date.today())
    y = t.year
    gates = [
        _date(y - 1, 11, 16),
        _date(y, 4, 1),
        _date(y, 5, 16),
        _date(y, 8, 16),
        _date(y, 11, 16),
    ]
    passed = [g for g in gates if g <= t]
    return max(passed) if passed else _date(y - 1, 11, 16)


def ensure_fresh_mystock_excel(corp_name, stock_code=None, my_list_root=None, today_dt=None):
    """
    Auto-refreshes `my-stock/my-list/<기업>/Data.xlsx` once if missing or older than the latest
    statutory filing deadline (4/1, 5/16, 8/16, 11/16). Safe standalone fallback when my-stock is absent.
    """
    if os.environ.get("KSA_SKIP_MYSTOCK_AUTO_REFRESH") == "1":
        return {"refreshed": False, "reason": "env_skipped"}

    from datetime import date as _date
    root_ml = my_list_root or MY_LIST_ROOT
    mystock_root = os.path.dirname(os.path.abspath(root_ml))
    dp_path = os.path.join(mystock_root, "data_processor.py")
    if not os.path.isfile(dp_path):
        return {"refreshed": False, "reason": "mystock_not_installed"}

    t_date = today_dt.date() if isinstance(today_dt, datetime) else (today_dt or _date.today())
    gate = latest_statutory_filing_gate(t_date)

    # Resolve existing Data.xlsx candidate (by corp_name or cache.db stock_code lookup)
    cands = [os.path.join(root_ml, str(corp_name), "Data.xlsx")]
    db_path = os.path.join(root_ml, "cache.db")
    if stock_code and os.path.isfile(db_path):
        try:
            import sqlite3
            with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as con:
                row = con.execute(
                    "SELECT corp_name FROM corp_codes WHERE TRIM(stock_code) = ? ORDER BY modify_date DESC LIMIT 1",
                    (str(stock_code).zfill(6),),
                ).fetchone()
                if row and row[0]:
                    p_alt = os.path.join(root_ml, str(row[0]).strip(), "Data.xlsx")
                    if p_alt not in cands:
                        cands.append(p_alt)
        except Exception:
            pass

    existing = next((p for p in cands if os.path.isfile(p)), None)
    if existing is not None:
        try:
            m_date = _date.fromtimestamp(os.path.getmtime(existing))
            if m_date >= gate:
                return {"refreshed": False, "reason": "up_to_date", "path": existing, "gate": str(gate)}
        except Exception:
            pass

    added_path = False
    try:
        if mystock_root not in sys.path:
            sys.path.insert(0, mystock_root)
            added_path = True
        import data_processor as _ms_dp
        query = str(stock_code).zfill(6) if stock_code else str(corp_name)
        print(f"  [Auto-Refresh] my-stock Data.xlsx 최신화 실행: {corp_name} ({query}) [기준시한: {gate}]")
        out_p = _ms_dp.compile_company_data(query, 2016, t_date.year)
        if out_p:
            return {"refreshed": True, "path": out_p, "gate": str(gate)}
        return {"refreshed": False, "reason": "compile_returned_none"}
    except Exception as exc:
        print(f"  [Warning] my-stock Data.xlsx 자동 최신화 폴백 ({corp_name}): {exc}")
        return {"refreshed": False, "reason": f"error:{type(exc).__name__}"}
    finally:
        if added_path and mystock_root in sys.path:
            sys.path.remove(mystock_root)


def check_korean_cycle_drift(stock_code, corp_name, my_ssot, kc_root=None):
    """
    [NEW v5.3] Cross-System SSOT Drift Check against `korean cycle/*/data/latest_snapshot.json`.
    Detects stale quarter mismatches (e.g. sector 2026.2Q vs stock 2026.3Q) or swing grade divergence.
    """
    root = kc_root or os.path.join(os.path.dirname(WORKSPACE_DIR), "korean cycle")
    code_z = str(stock_code or "").zfill(6)
    my_q = _norm_quarter_tag((my_ssot or {}).get("data_quarter") or ((my_ssot or {}).get("section2") or {}).get("latest_quarter_label"))
    my_s4 = (my_ssot or {}).get("section4") or {}
    my_grade = my_s4.get("w_swing_grade")
    my_score = my_s4.get("w_swing_score")
    res = {
        "found": False,
        "sector": None,
        "kc_quarter": None,
        "my_quarter": my_q,
        "quarter_drift": False,
        "kc_grade": None,
        "kc_score": None,
        "my_grade": my_grade,
        "my_score": my_score,
        "grade_drift": False,
        "kc_updated_at": None,
        "warning_msg": "",
    }
    if not os.path.isdir(root):
        return res

    for snap_p in sorted(glob.glob(os.path.join(root, "*", "data", "latest_snapshot.json"))):
        try:
            with open(snap_p, "r", encoding="utf-8") as f:
                snap = json.load(f)
        except Exception:
            continue
        for st in snap.get("stocks") or []:
            st_code = str(st.get("ticker") or "").zfill(6)
            st_name = str(st.get("name") or "").strip()
            if (code_z and st_code == code_z) or (corp_name and st_name == str(corp_name).strip()):
                kc_q = _norm_quarter_tag(st.get("latest_q"))
                kc_grade = st.get("swing_grade")
                kc_score = st.get("swing_score")
                kc_grade_equiv = "C" if kc_grade == "D" else kc_grade
                q_drift = bool(my_q and kc_q and my_q != "N/A" and kc_q != my_q)
                g_drift = bool(my_grade and kc_grade_equiv and my_grade != kc_grade_equiv)
                msgs = []
                if q_drift:
                    msgs.append(f"기준 분기 시차(섹터 `{kc_q}` vs 종목 `{my_q}`)")
                if g_drift:
                    msgs.append(f"스윙 등급 괴리(섹터 `{kc_grade} {kc_score}점` vs 종목 `{my_grade} {my_score}점`)")
                res.update({
                    "found": True,
                    "sector": snap.get("display_name") or snap.get("sector"),
                    "kc_quarter": kc_q,
                    "quarter_drift": q_drift,
                    "kc_grade": kc_grade,
                    "kc_score": kc_score,
                    "grade_drift": g_drift,
                    "kc_updated_at": snap.get("updated_at"),
                    "warning_msg": (
                        f"⚠️ [크로스 시스템 SSOT 괴리 경보 — korean cycle ({snap.get('sector')})]: "
                        + " · ".join(msgs)
                        + " ➔ 최신 확정 분기 데이터 기준으로 해석하고 섹터 스냅샷 동기화 여부 확인 필수"
                    ) if msgs else "",
                })
                return res
    return res


def append_extended_ssot_tables(ssot_json_path):
    """
    Appends [코드 자동 생성 1-C: 역DCF 3축 요구성장률 표], [코드 자동 생성 2-B: 마스터 SOP + 3단 위계],
    and [코드 자동 생성 2-C: 주봉 스윙 표] to 2_Translated_DB/auto_tables.md.
    """
    if not os.path.exists(ssot_json_path):
        return
    auto_md_path = os.path.join(os.path.dirname(ssot_json_path), "auto_tables.md")
    if not os.path.exists(auto_md_path):
        return

    with open(ssot_json_path, "r", encoding="utf-8") as f:
        d = json.load(f)
    with open(auto_md_path, "r", encoding="utf-8") as f:
        auto_md = f.read()

    dcf = d.get("reverse_dcf", {}) or {}
    s2 = d.get("section2", {}) or {}
    s3 = d.get("section3", {}) or {}
    s4 = d.get("section4", {}) or {}
    anchor = d.get("anchor_price", 0)

    def fmt_pct(val):
        return f"`{val:+.2f}%`" if isinstance(val, (int, float)) else "`N/A (적자/미산출)`"

    rep_fcf = float(dcf.get("fcf_eok") or 0.0)
    norm_fcf_v = dcf.get("norm_fcf_eok")
    has_distinct_owner = bool(norm_fcf_v is not None and float(norm_fcf_v) > 0 and abs(float(norm_fcf_v) - rep_fcf) >= 0.05)
    mc_fcf_v = dcf.get("mid_cycle_fcf_eok")
    has_mid_cycle = bool(mc_fcf_v is not None and float(mc_fcf_v) > 0)

    owner_hdr = (
        f"오너 FCF·증설보정 (`{float(norm_fcf_v):,.1f}억`)"
        if has_distinct_owner
        else "오너 FCF·증설보정 (보고와 동일)"
    )
    def fmt_owner(g_norm):
        return f"**{fmt_pct(g_norm)}**" if has_distinct_owner else "`보고 FCF와 동일`"

    if has_mid_cycle:
        mc_hdr = f" | Mid-Cycle 5Y 정상화 FCF (`{float(mc_fcf_v):,.1f}억`)"
        mc_align = " :---: |"
        mc_eq = f" | **{fmt_pct(dcf.get('mid_cycle_g_distb_pct'))}**"
        mc_ev = f" | **{fmt_pct(dcf.get('mid_cycle_g_ev_pct'))}**"
        mc_cev = f" | **{fmt_pct(dcf.get('mid_cycle_g_core_ev_pct'))}**"
    else:
        mc_hdr = mc_align = mc_eq = mc_ev = mc_cev = ""

    dcf_table = f"""
### 📌 [코드 자동 생성 1-C] Phase 3 Section 1 역DCF 3단 요구성장률 요약표 (WACC `{dcf.get('wacc', 0.09)*100:.1f}%`, 영구성장률 `{dcf.get('terminal_g', 0.02)*100:.1f}%`)
| 평가 기준 (Valuation Basis) | 산출 가치 (억 원) | 보고 FCF (`{rep_fcf:,.1f}억`) 내재 요구성장률 | {owner_hdr}{mc_hdr} | 비고 및 해석 기준 |
| :--- | :---: | :---: | :---: |{mc_align} :--- |
| **① 유통시총 (Floating Equity)** | **`{dcf.get('market_cap_distb_eok', 0.0):,.1f}억`** | **{fmt_pct(dcf.get('implied_g_distb_pct'))}** | {fmt_owner(dcf.get('norm_g_distb_pct'))}{mc_eq} | 자기주식(`{dcf.get('treasury_shares', 0):,}주`) 차감 실질 유통주식수(`{dcf.get('distb_shares', 0):,}주`) 기준 |
| **② 실질 기업가치 (EV)** | **`{dcf.get('ev_distb_eok', 0.0):,.1f}억`** | **{fmt_pct(dcf.get('implied_g_ev_pct'))}** | {fmt_owner(dcf.get('norm_g_ev_pct'))}{mc_ev} | 순차입금(`{dcf.get('net_debt_eok', 0.0):+,.1f}억`) 및 우선주 반영 실질 EV 기준 |
| **③ 본업 기업가치 (Core EV, SOTP)** | **`{dcf.get('core_op_ev_eok', 0.0):,.1f}억`** | **{fmt_pct(dcf.get('implied_g_core_ev_pct'))}** | {fmt_owner(dcf.get('norm_g_core_ev_pct'))}{mc_cev} | {'🚨 SOTP 20% 초과 발동 (비영업 안전가치 차감)' if dcf.get('sotp_triggered') else '🟢 비영업자산 20% 미만 (참고치)'} |
"""

    buy1 = s4.get("buy1", 0)
    buy2 = s4.get("buy2", 0)
    buy3 = s4.get("buy3", 0)
    avg_p = s4.get("avg_buy_price", 0)
    stop1 = s4.get("init_stop_pin", 0)
    stop2 = s4.get("breakout_trail_pin", 0)
    tp1_b = s3.get("tp1_price", 0)
    tp1_a = s3.get("tp1_price_a", tp1_b)
    base_b = s3.get("base_auto", 0)
    base_a = s3.get("base_auto_a", 0)
    bull_a = s3.get("bull_auto_a", 0)
    tech_r1 = s3.get("tech_resist_1")
    has_pre_resist = bool(s3.get("has_pre_base_resist") and tech_r1)
    if s3.get("is_low_vol_box"):
        tp1_row_label = "🎯 1차 목표가 (TP1 박스권)"
        tp1_note = f"박스권 1차 저항 목표 (이론적 Base 🛡️ {base_b:,}원 / 🚀 {base_a:,}원)"
    elif has_pre_resist:
        tp1_row_label = "🎯 1차 목표가 (Base 본목표)"
        tp1_note = (
            f"1차 목표가 = Base(`{base_b:,}원`/`{base_a:,}원`) · "
            f"🧱 선행 매물저항 **`{int(tech_r1):,}원`**(`{(int(tech_r1)/anchor-1)*100 if anchor else 0:+.1f}%`) 도달 시 20~30% 스윙 부분익절 체크"
        )
    else:
        tp1_row_label = "🎯 1차 목표가 (TP1 매물저항)"
        tp1_note = f"매물대 1차 저항 익절 (참고 Base 🛡️ {base_b:,}원 / 🚀 {base_a:,}원)"

    tier1_kpi_short = s2.get("kill_switch_tier1_kpi") or "핵심 선행 KPI"
    fund_gate_tag = f" + **[관측 게이트: {tier1_kpi_short} 정상 & Kill-Switch 미발동 확인 시에만 체결]**"

    if s4.get("is_value_trap_hold"):
        if s2.get("is_dual_split"):
            buy2_cond = "⚖️ [A/B 분리 판독 — 확정 전 보류] 스터디 후 비함정이면 `--no-value-trap`으로 SOP 정상화, 진짜 함정이면 `--value-trap` 잠금"
            buy3_cond = f"⚖️ [A/B 분리 판독 — 확정 전 보류] `--no-value-trap` 확정 또는 실적 턴어라운드·20일 POC(`{s4.get('poc_low', 0):,}~{s4.get('poc_high', 0):,}원`) 회복 확인"
        else:
            buy2_cond = f"🚫 [유형 B 가치함정] 분기 영업익·EPS QoQ 반등 공시 전 현재가 매수 보류 (청산가치 하단 대기)"
            buy3_cond = f"🚫 [유형 B 가치함정] 실적 턴어라운드 및 20일 POC(`{s4.get('poc_low', 0):,}~{s4.get('poc_high', 0):,}원`) 회복 확인"
    elif s4.get("is_overvalued"):
        buy2_cond = f"⏳ [눌림목 대기] Base 대비 -15% 안전마진·장기 지지대(104주 POC `{s4.get('w_poc_low', 0):,}~{s4.get('w_poc_high', 0):,}원` / 120주선 `{s4.get('w_ma120', 0):,}원`) 도달{fund_gate_tag}"
        buy3_cond = f"⏳ [눌림목 확인] Base 대비 -10% 안전마진 구간 지지·반등 확인{fund_gate_tag}"
    elif s4.get("is_downtrend_hold"):
        buy2_cond = f"⚠️ [주봉 C등급 역배열 칼날받기 금지] 현재가 추격 보류 · 하단 지지(`{buy2:,}원`) 또는 20주선(`{s4.get('w_ma20', 0):,}원`) 회복 대기{fund_gate_tag}"
        buy3_cond = f"⚠️ [주봉 C등급 대기] 하방 지지(`{buy3:,}원`) 안착 또는 주봉 MACD 양(+)전환(B등급↑) 확인 후 진입{fund_gate_tag}"
    else:
        buy2_cond = f"주봉/일봉 이동평균선(`20일선 {s4.get('d_ma20', 0):,}원 / 20주선 {s4.get('w_ma20', 0):,}원`) 지지 확인{fund_gate_tag}"
        buy3_cond = f"20일 POC 매물대(`{s4.get('poc_low', 0):,}~{s4.get('poc_high', 0):,}원`) 안착 확인{fund_gate_tag}"

    mdh = s4.get("master_decision_hierarchy") or {}
    mdh_lines = []
    if mdh:
        mdh_lines.append(f"> **🏛️ 마스터 의사결정 위계 (v5.3 단일 기준)**: {mdh.get('rule_summary', '')}")
        mdh_lines.append(f"> - **신규 진입 판정**: {mdh.get('new_entry_verdict', 'N/A')}  ")
        mdh_lines.append(f"> - **기보유자 판정**: {mdh.get('holder_verdict', 'N/A')}")
        if mdh.get("negative_ev_hold_reason"):
            mdh_lines.append(f"> - **📌 기대값 음수 시 보유 사유 (필수 명시)**: {mdh['negative_ev_hold_reason']}")
    if s4.get("entry_fundamental_gate"):
        mdh_lines.append(f"> - **🛡️ 매수 사다리 펀더멘털 관측 게이트**: {s4['entry_fundamental_gate']}")
    mdh_banner = ("\n" + "\n".join(mdh_lines)) if mdh_lines else ""

    sop_table = f"""
### 📌 [코드 자동 생성 2-B] Phase 3 Section 4 마스터 SOP 3분할 매수가 & 2단계 안전핀 실행표 (단일 기준 주가 `{anchor:,}원`)
> **🚦 코드 전략 모드 판정**: {s4.get('sop_mode_desc', '표준 3분할 오름차순 매매 모드')}{mdh_banner}

| 실행 단계 (SOP Action Ladder) | 비중 / 구분 | 코드 확정 가격 (원) | 현재가(`{anchor:,}원`) 대비 | 완성 평단(`{avg_p:,}원`) 대비 | 실행 조건 및 기술적/밸류에이션 근거 |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **🚨 1단계 초입 고정 안전핀 (Hard Stop 1)** | **전량 손절선** | **`{stop1:,}원`** | `{(stop1/anchor - 1)*100 if anchor else 0:+.1f}%` | `{(stop1/avg_p - 1)*100 if avg_p else 0:+.1f}%` | `1단계 안전핀({stop1:,}원) < 1차 매수가({buy1:,}원)` 위계 100% 준수 |
| **🟢 1차 매수 (가치/눌림목 선취매)** | **30%** | **`{buy1:,}원`** | `{(buy1/anchor - 1)*100 if anchor else 0:+.1f}%` | `{(buy1/avg_p - 1)*100 if avg_p else 0:+.1f}%` | 하방 지지선(`{s3.get('bear_auto', 0):,}원`) 및 안전마진 확보 구간{fund_gate_tag} |
| **🔵 2차 매수 (추세 확인 본대)** | **40%** | **`{buy2:,}원`** | `{(buy2/anchor - 1)*100 if anchor else 0:+.1f}%` | `{(buy2/avg_p - 1)*100 if avg_p else 0:+.1f}%` | {buy2_cond} |
| **🟣 3차 매수 (매물대 돌파/안착)** | **30%** | **`{buy3:,}원`** | `{(buy3/anchor - 1)*100 if anchor else 0:+.1f}%` | `{(buy3/avg_p - 1)*100 if avg_p else 0:+.1f}%` | {buy3_cond} |
| **⭐ 3분할 완성 평균단가 (Avg Buy)** | **100%** | **`{avg_p:,}원`** | `{(avg_p/anchor - 1)*100 if anchor else 0:+.1f}%` | `0.0%` | **Gate 1 R:R `{s4.get('gate1_rr', 0):.2f}:1` / Gate 2 실전 R:R `{s4.get('exec_rr', 0):.2f}:1`** |
| **🔒 2단계 본절 보호핀 (Trailing Stop 2)** | **익절 보호선** | **`{stop2:,}원`** | `{(stop2/anchor - 1)*100 if anchor else 0:+.1f}%` | `{(stop2/avg_p - 1)*100 if avg_p else 0:+.1f}%` | 매물대 상단(`{s4.get('poc_high', 0):,}원`) 돌파 안착 성공 시 손절선 상향 |
| **{tp1_row_label}** | **분할 익절 1** | **🛡️ `{tp1_b:,}원` / 🚀 `{tp1_a:,}원`** | `🛡️ {(tp1_b/anchor - 1)*100 if anchor else 0:+.1f}% / 🚀 {(tp1_a/anchor - 1)*100 if anchor else 0:+.1f}%` | `🛡️ {(tp1_b/avg_p - 1)*100 if avg_p else 0:+.1f}% / 🚀 {(tp1_a/avg_p - 1)*100 if avg_p else 0:+.1f}%` | {tp1_note} |
| **🚀 2차 목표가 (Bull 상단)** | **최종 익절 2** | **🛡️ `{s3.get('bull_auto', 0):,}원` / 🚀 `{bull_a:,}원`** | `🛡️ {(s3.get('bull_auto', 0)/anchor - 1)*100 if anchor else 0:+.1f}% / 🚀 {(bull_a/anchor - 1)*100 if anchor else 0:+.1f}%` | `🛡️ {(s3.get('bull_auto', 0)/avg_p - 1)*100 if avg_p else 0:+.1f}% / 🚀 {(bull_a/avg_p - 1)*100 if avg_p else 0:+.1f}%` | 주봉 MFI(14) 80 하향이탈 또는 RSI 과열 괴리 시 분할 차익실현 |
"""

    swing_table = f"""
### 📌 [코드 자동 생성 2-C] Argon 4.0 주봉 5·20·60·120주선 이격도 · 매물대(POC) · MFI/MACD · DART 실적 결합 중기 스윙 타점표
| 주봉 5·20·60·120주선 & 이격도(%) | 주봉 104주 최다 매물대(Volume Profile POC) | 주간 수급 (MFI 14W / RSI 14W) | 주봉 MACD (12, 26, 9) | 🏆 중기 스윙 결합 점수 & 타점 판정 |
| :--- | :--- | :--- | :--- | :--- |
| • **5주선**: `{s4.get('w_ma5', 0):,}원` (`{s4.get('w_disp5_pct', 0.0):+.1f}%`)<br>• **20주선**: `{s4.get('w_ma20', 0):,}원` (`{s4.get('w_disp20_pct', 0.0):+.1f}%`)<br>• **60주선**: `{s4.get('w_ma60', 0):,}원` (`{s4.get('w_disp60_pct', 0.0):+.1f}%`)<br>• **120주선**: `{s4.get('w_ma120', 0):,}원` (`{s4.get('w_disp120_pct', 0.0):+.1f}%`) | • **POC 구간**: `{s4.get('w_poc_low', 0):,}~{s4.get('w_poc_high', 0):,}원`<br>• **POC 중심가**: `{s4.get('w_poc_price', 0):,}원` (비중 `{s4.get('w_poc_pct', 0.0):.1f}%`)<br>• **현재가 이격**: `{s4.get('w_vp_dist_pct', 0.0):+.1f}%`<br>• **판정**: **`{s4.get('w_vp_status', 'N/A')}`** | • **주봉 MFI(14)**: **`{s4.get('w_mfi14', 50.0):.1f}`**<br>• **12주 최고 MFI**: `{s4.get('w_mfi14_12w_max', 50.0):.1f}`<br>• **주봉 RSI(14)**: `{s4.get('w_rsi14', 50.0):.1f}` | • **MACD**: `{s4.get('w_macd', 0.0):,.1f}`<br>• **Signal**: `{s4.get('w_macd_sig', 0.0):,.1f}`<br>• **Hist**: **`{s4.get('w_macd_hist', 0.0):+,.1f}`** | • **통합 점수**: **`{s4.get('w_swing_score', 50)}점 ({s4.get('w_swing_grade', 'B')}등급)`**<br>• **최종 시그널**: **{s4.get('w_swing_signal', 'N/A')}** |
"""

    if "[코드 자동 생성 1-C]" not in auto_md:
        auto_md = auto_md + "\n" + dcf_table.strip() + "\n\n" + sop_table.strip() + "\n\n" + swing_table.strip() + "\n"
        with open(auto_md_path, "w", encoding="utf-8") as f:
            f.write(auto_md)


def format_ssot_comparison_table(old_ssot, new_ssot, corp_name):
    """
    [NEW v5.2] Generates a deterministic Markdown `[직전 vs 신규 SSOT 비교표]`
    showing financial parameters, Step 1.2/1.8, Step 1.3 BM Core Driver & Forward OP Slope
    (with 3-Layer Anti-Peak-Out Guardrails), and 🛡️ 대안 B vs 🚀 대안 A target price shifts.
    """
    o = old_ssot or {}
    n = new_ssot or {}
    o_dcf, n_dcf = o.get("reverse_dcf") or {}, n.get("reverse_dcf") or {}
    o_sotp, n_sotp = o.get("sotp") or {}, n.get("sotp") or {}
    o_s12, n_s12 = o.get("step1_2_bottleneck") or {}, n.get("step1_2_bottleneck") or {}
    o_s13, n_s13 = o.get("step1_3_bm_slope") or {}, n.get("step1_3_bm_slope") or {}
    o_cx, n_cx = o.get("step1_3_capex_cycle") or {}, n.get("step1_3_capex_cycle") or {}
    o_s18, n_s18 = o.get("step1_8_k_return") or {}, n.get("step1_8_k_return") or {}
    o_s2, n_s2 = o.get("section2") or {}, n.get("section2") or {}
    o_s3, n_s3 = o.get("section3") or {}, n.get("section3") or {}
    o_s4, n_s4 = o.get("section4") or {}, n.get("section4") or {}

    def _fnum(v, unit="", dec=0, signed=False):
        if v is None or v == "":
            return "N/A"
        try:
            fv = float(v)
            if dec == 0:
                return f"{int(round(fv)):+,}{unit}" if signed else f"{int(round(fv)):,}{unit}"
            return f"{fv:+,.{dec}f}{unit}" if signed else f"{fv:,.{dec}f}{unit}"
        except Exception:
            return str(v)

    def _fdelta(ov, nv, unit="", dec=0):
        try:
            if ov is None or nv is None:
                return "신규 반영" if nv is not None else "-"
            d = float(nv) - float(ov)
            if abs(d) < 1e-6:
                return "유지 (0)"
            if dec == 0:
                return f"`{int(round(d)):+,}{unit}`"
            return f"`{d:+,.{dec}f}{unit}`"
        except Exception:
            return "변경" if ov != nv else "유지"

    def _s13_cost(b):
        if not b:
            return "N/A (v5.1 이전)"
        fx, vr, dl = b.get("fixed_cost_ratio_pct"), b.get("var_cost_ratio_pct"), b.get("dol")
        if fx is not None and vr is not None and dl is not None:
            return f"고정 {fx:.1f}% / 변동 {vr:.1f}% (DOL {dl:.2f}x)"
        if dl is not None:
            return f"실측 DOL {dl:.2f}x"
        return "미입력"

    def _s13_slope(b):
        if not b:
            return "N/A (후행 op_mult)"
        tags = []
        ds = b.get("dol_scale")
        if ds is not None and abs(float(ds) - 1.0) >= 0.005:
            tags.append(f"DOL×{float(ds):.2f}")
        ca = b.get("consensus_absorb_ratio")
        if ca is not None and float(ca) > 0:
            tags.append(f"컨센흡수{int(round(float(ca)*100))}%")
        tag_str = f" [{'·'.join(tags)}]" if tags else ""
        return f"{b.get('final_grade', 'neutral')} (`×{float(b.get('op_slope_base_mult', 1.0)):.4f}` / `×{float(b.get('op_slope_bull_mult', 1.0)):.4f}`){tag_str}"

    def _vt_mode(s2):
        if not s2:
            return "N/A"
        m = s2.get("value_trap_mode")
        if m == "dual_split_review":
            return "⚖️ A/B 분리 판독"
        if m == "confirmed_type_b":
            return "🔴 유형 B 확정 (--value-trap)"
        if m == "confirmed_non_trap":
            return "🔄 비함정 확정 (--no-value-trap)"
        return "🔴 유형 B" if s2.get("is_type_b") else "🟢 유형 A"

    def _s12_pen(b):
        if not b:
            return "N/A"
        p1 = float(b.get("penetration_pct", 0.0) or 0.0)
        p2 = float(b.get("second_penetration_pct", 0.0) or 0.0)
        st = str(b.get("penetration_source_status") or "")
        src = str(b.get("penetration_source") or "").strip()
        pen_txt = f"{p1:.1f}% / {p2:.1f}%" if p2 > 0 else f"{p1:.1f}%"
        if st == "pdf_mismatch_blocked":
            return f"{pen_txt} (🚫PDF원문불일치·차단)"
        if st == "pdf_page_missing_blocked":
            return f"{pen_txt} (🚫PDF페이지누락·차단)"
        if st.endswith("_blocked"):
            return f"{pen_txt} (🚫출처미기재·할증차단)"
        if st == "pdf_verified" and src:
            return f"{pen_txt} (✅PDF검증:{src[:20]})"
        if st == "dr_verified" and src:
            return f"{pen_txt} (🔬DR검증:{src[:20]})"
        if st == "cited_source" and src:
            return f"{pen_txt} (✅{src[:24]})"
        if st == "registry_verified" and src:
            return f"{pen_txt} (📚{src[:24]})"
        if b.get("core_bottleneck_only_mode") and p1 == 0 and p2 == 0:
            return "0.0% (🔒본업병목단독)"
        if (p1 > 0 or p2 > 0) and not src:
            return f"{pen_txt} (⚠️출처미기재)"
        return pen_txt

    rows = [
        ("단일 기준 주가 / DART 기준 분기", f"{_fnum(o.get('anchor_price'), '원')} ({o.get('data_quarter') or (o_s2.get('latest_quarter_label') or 'N/A')})", f"{_fnum(n.get('anchor_price'), '원')} ({n.get('data_quarter') or (n_s2.get('latest_quarter_label') or 'N/A')})", _fdelta(o.get("anchor_price"), n.get("anchor_price"), "원")),
        ("가치함정 판정 / 사이클 위치 (Sec 2)", f"{_vt_mode(o_s2)} / {o_s2.get('cycle_level_label', '-')}", f"{_vt_mode(n_s2)} / {n_s2.get('cycle_level_label', '-')}", "B=함정 / A=정상화 분리" if n_s2.get("is_dual_split") else ("사용자 확정" if n_s2.get("value_trap_override") is not None else f"적용밴드 {n_s3.get('applied_band_window', '3Y')}")),
        ("유통주식수 / 총주식수", f"{_fnum(o_dcf.get('distb_shares'), '주')} / {_fnum(o_dcf.get('total_shares'), '주')}", f"{_fnum(n_dcf.get('distb_shares'), '주')} / {_fnum(n_dcf.get('total_shares'), '주')}", _fdelta(o_dcf.get("distb_shares"), n_dcf.get("distb_shares"), "주")),
        ("보고 / 오너 / Mid-Cycle FCF", f"{_fnum(o_dcf.get('fcf_eok'), '억', 1)} / {_fnum(o_dcf.get('norm_fcf_eok'), '억', 1)} / {_fnum(o_dcf.get('mid_cycle_fcf_eok'), '억', 1)}", f"{_fnum(n_dcf.get('fcf_eok'), '억', 1)} / {_fnum(n_dcf.get('norm_fcf_eok'), '억', 1)} / {_fnum(n_dcf.get('mid_cycle_fcf_eok'), '억', 1)}", _fdelta(o_dcf.get("fcf_eok"), n_dcf.get("fcf_eok"), "억", 1)),
        ("순차입금 (`-` 순현금)", _fnum(o_dcf.get("net_debt_eok"), "억", 1, True), _fnum(n_dcf.get("net_debt_eok"), "억", 1, True), _fdelta(o_dcf.get("net_debt_eok"), n_dcf.get("net_debt_eok"), "억", 1)),
        ("비영업자산 (SOTP 20% 룰)", f"{_fnum(o_sotp.get('non_op_assets_eok'), '억', 1)} ({'발동' if o_sotp.get('sotp_triggered') else '미발동'})", f"{_fnum(n_sotp.get('non_op_assets_eok'), '억', 1)} ({'발동' if n_sotp.get('sotp_triggered') else '미발동'})", _fdelta(o_sotp.get("non_op_assets_eok"), n_sotp.get("non_op_assets_eok"), "억", 1)),
        ("가동률 / 병목등급·리드타임", f"{_fnum(o_s12.get('capa_util_pct'), '%', 1)} / {o_s12.get('bottleneck_grade', 'N/A')}({o_s12.get('bottleneck_lead_time_months', 0)}M)", f"{_fnum(n_s12.get('capa_util_pct'), '%', 1)} / {n_s12.get('bottleneck_grade', 'N/A')}({n_s12.get('bottleneck_lead_time_months', 0)}M)", _fdelta(o_s12.get("capa_util_pct"), n_s12.get("capa_util_pct"), "%p", 1)),
        ("전방 침투율 / 출처 (Step 1.2)", _s12_pen(o_s12), _s12_pen(n_s12), "🚫출처검증실패 차단" if str(n_s12.get("penetration_source_status") or "").endswith("_blocked") else (f"침투0%·병목단독 Base+{float(n_s12.get('bn_base_bonus', 0) or 0)*100:.0f}%/Bull+{float(n_s12.get('bn_bull_bonus', 0) or 0)*100:.0f}%" if n_s12.get("core_bottleneck_only_mode") else f"할증 Base+{float(n_s12.get('pen_base_boost', 0) or 0)*100:.0f}%/Bull+{float(n_s12.get('pen_bull_boost', 0) or 0)*100:.0f}%")),
        ("배당성향 / TSR / kgov", f"{_fnum(o_s18.get('payout_ratio_pct'), '%', 1)} / {_fnum(o_s18.get('tsr_pct'), '%', 1)} / ×{_fnum(o_s18.get('kgov_mult'), '', 2)}", f"{_fnum(n_s18.get('payout_ratio_pct'), '%', 1)} / {_fnum(n_s18.get('tsr_pct'), '%', 1)} / ×{_fnum(n_s18.get('kgov_mult'), '', 2)}", _fdelta(o_s18.get("kgov_mult"), n_s18.get("kgov_mult"), "", 4)),
        ("메자닌(억·희석%) / 내부거래", f"{_fnum(o_s18.get('mezzanine_eok'), '억', 1)}({_fnum(o_s18.get('mezzanine_pct'), '%', 1)}) / {_fnum(o_s18.get('related_party_eok'), '억', 1)}", f"{_fnum(n_s18.get('mezzanine_eok'), '억', 1)}({_fnum(n_s18.get('mezzanine_pct'), '%', 1)}) / {_fnum(n_s18.get('related_party_eok'), '억', 1)}", _fdelta(o_s18.get("mezzanine_eok"), n_s18.get("mezzanine_eok"), "억", 1)),
        ("**⚙️ Step 1.3 비용구조 · DOL**", _s13_cost(o_s13), _s13_cost(n_s13), "🔥 고고정비" if n_s13.get("is_high_fixed_cost") else "표준"),
        ("**⚙️ Step 1.3 선행 OP 기울기 (`🚀A단독`)**", _s13_slope(o_s13), _s13_slope(n_s13), str(n_s13.get("guardrail_summary", "정상"))[:42]),
    ]
    if o_cx.get("semi_capex_enabled") or n_cx.get("semi_capex_enabled"):
        def _cx_str(cx):
            if not cx or not cx.get("semi_capex_enabled"):
                return "OFF (미활성)"
            st = cx.get("fab_stage") or "Stage미상"
            ph = cx.get("capex_cycle_phase") or "neutral"
            mc = cx.get("pre_lane_max_cert") or "NONE"
            qd = cx.get("mismatch_quadrant") or "-"
            bm = float(cx.get("capex_cycle_base_mult", 1.0))
            um = float(cx.get("capex_cycle_bull_mult", 1.0))
            return f"{st} · {ph} · 선반영:{mc} · {qd} (`×{bm:.4f}`/`×{um:.4f}`)"
        cx_qd = n_cx.get("mismatch_quadrant") or "-"
        cx_note = (
            "🔓 해제 완료 (OFF 복귀)"
            if not n_cx.get("semi_capex_enabled")
            else (
                "🚫 출처미기재 차단(×1.00)"
                if n_cx.get("capex_source_status") == "unsourced_blocked"
                else (
                    f"🚫 확신도({n_cx.get('pre_lane_max_cert', 'MD/LO')}<HI) 차단(×1.00)"
                    if n_cx.get("capex_source_status") == "cert_below_hi_blocked"
                    else (
                        f"🚨 {cx_qd} · Track2 차단 · 대안B 불변"
                        if n_cx.get("capex_decel_warn")
                        else f"{cx_qd} · 통합 ×{float(n_cx.get('combined_op_capex_base_mult', 1.0)):.4f} · 대안B 불변"
                    )
                )
            )
        )
        rows.append(("**🏭 Step 1.3-B 팹건설 CAPEX (`🚀A단독`)**", _cx_str(o_cx), _cx_str(n_cx), cx_note))
    rows.extend([
        ("**🛡️ 대안 B 적정가 (Base / Bull)**", f"{_fnum(o_s3.get('base_auto'), '원')} / {_fnum(o_s3.get('bull_auto'), '원')}", f"{_fnum(n_s3.get('base_auto'), '원')} / {_fnum(n_s3.get('bull_auto'), '원')}", f"Base {_fdelta(o_s3.get('base_auto'), n_s3.get('base_auto'), '원')} (순수 DART 닻)"),
        ("**🚀 대안 A 적정가 (Base / Bull)**", f"{_fnum(o_s3.get('base_auto_a'), '원')} / {_fnum(o_s3.get('bull_auto_a'), '원')}", f"{_fnum(n_s3.get('base_auto_a'), '원')} / {_fnum(n_s3.get('bull_auto_a'), '원')}", f"Base {_fdelta(o_s3.get('base_auto_a'), n_s3.get('base_auto_a'), '원')}"),
        ("Bear 하방 / 1단계 안전핀", f"{_fnum(o_s3.get('bear_auto'), '원')} / {_fnum(o_s4.get('init_stop_pin'), '원')}", f"{_fnum(n_s3.get('bear_auto'), '원')} / {_fnum(n_s4.get('init_stop_pin'), '원')}", _fdelta(o_s3.get("bear_auto"), n_s3.get("bear_auto"), "원")),
        ("3분할 매수가 (1차/2차/3차)", f"{_fnum(o_s4.get('buy1'))} / {_fnum(o_s4.get('buy2'))} / {_fnum(o_s4.get('buy3'))}", f"{_fnum(n_s4.get('buy1'))} / {_fnum(n_s4.get('buy2'))} / {_fnum(n_s4.get('buy3'))}", f"Track2: {'허용' if n_s4.get('is_track2') else '차단/대기'}"),
    ])

    vt_mode_n = n_s2.get("value_trap_mode")
    vt_banner = None
    if vt_mode_n == "dual_split_review":
        vt_banner = (
            "> **⚖️ 가치함정 판정 안내 (Step 1 승인 시 스위치 선택)**: 현재 **A/B 분리 판독** 상태입니다 (`🛡️대안 B` 가치함정 보수 닻 vs `🚀대안 A` 5년 사이클 정상화). "
            "스터디 후 비함정 선투자·사이클 저점이면 `--no-value-trap`으로 B·A안·SOP를 5년 사이클 기준으로 통일하고, 진짜 구조적 가치함정이면 `--value-trap`으로 잠금 재실행하세요!"
        )
    elif vt_mode_n == "confirmed_non_trap":
        vt_banner = (
            "> **🔄 가치함정 판정 확정 (`--no-value-trap`)**: 사용자 확정 비함정 모드 — `🛡️대안 B` · `🚀대안 A` · 마스터 SOP 모두 5년(60M) 사이클 PBR 정상화 통일 적용 (초기화: `--clear-value-trap`)"
        )
    elif vt_mode_n == "confirmed_type_b":
        vt_banner = (
            "> **🔴 가치함정 판정 확정 (`--value-trap`)**: 사용자 확정 유형 B 구조적 가치함정 — `🛡️대안 B` · `🚀대안 A` · 마스터 SOP 모두 보수적 청산가치 하단 잠금 (초기화: `--clear-value-trap`)"
        )

    lines = [
        f"## 📊 [{corp_name}] 직전 vs 신규 SSOT 비교표 (v5.3 — Step 1 승인 검증용)",
        f"> **BM 영업이익 핵심인자 (Step 1.3)**: {n_s13.get('bm_core_driver', 'N/A')}  ",
        f"> **안티-피크아웃 가드레일**: {n_s13.get('guardrail_summary', 'N/A')}",
    ]
    if n_cx.get("semi_capex_enabled"):
        lines.append(
            f"> **🏭 2×2 믹스매칭 진단 (Step 1.3-B)**: **{n_cx.get('mismatch_quadrant_label', 'N/A')}** — {n_cx.get('mismatch_action_guide', '')}  "
        )
        lines.append(
            f"> **📡 Stage별 초선행 1차 프록시**: {n_cx.get('stage_proxy_guide', 'N/A')}"
        )
    cs_chk = n.get("cross_system_check") or {}
    if cs_chk.get("warning_msg"):
        lines.append(f"> {cs_chk['warning_msg']}")
    if vt_banner:
        lines.append(vt_banner)
    lines.extend([
        "",
        "| 핵심 SSOT 항목 | 직전 SSOT (`prev`) | 신규 SSOT (`v5.3`) | 변동폭 / 판정 메모 |",
        "| :--- | :--- | :--- | :--- |",
    ])
    for lbl, ov, nv, dv in rows:
        lines.append(f"| {lbl} | {ov} | {nv} | {dv} |")

    prov = n.get("ssot_provenance") or {}
    blocked = prov.get("blocked_unsourced") or []
    inherited = prov.get("inherited_assumptions") or []
    stale = prov.get("stale_warnings") or []
    miss_src = prov.get("missing_source_warnings") or []
    if blocked or inherited or stale or miss_src:
        lines.append("")
        lines.append("### 🔍 SSOT 자동 계승 · 출처 감사 (Provenance Audit v5.3.1)")
        for b_item in blocked:
            lines.append(
                f"- 🚫 **[출처 미기재 계승/할증 차단]**: `{b_item.get('field')}` "
                f"({b_item.get('old_value')} ➔ {b_item.get('new_value')}) — {b_item.get('reason')}"
            )
        for st_w in stale:
            lines.append(f"- ⏰ **[장기 계승(90일+) 재검증 권고]**: {st_w}")
        for ms_w in miss_src:
            lines.append(f"- ⚠️ **[출처 미기재 추정 가정 주의]**: {ms_w}")
        if inherited:
            inh_parts = []
            for item in inherited:
                age_txt = f", {item['age_days']}일 경과" if item.get("age_days") is not None else ""
                src_txt = f" · 출처:{item['source']}" if item.get("source") else " · 출처:미기재"
                inh_parts.append(f"`{item['field']}={item['value']}`(설정:{item.get('set_at') or '미상'}{age_txt}{src_txt})")
            lines.append(
                "- 📋 **자동 계승된 프리미엄/추정 가정 (리셋: `--fresh-assumptions` / `--clear-scurve` / `--clear-forward-eps`)**: "
                + " / ".join(inh_parts)
            )
    return "\n".join(lines) + "\n"


STALE_ASSUMPTION_DAYS = 90


def _calc_age_days(set_at_str, today_str):
    if not set_at_str or not today_str:
        return None
    try:
        d_set = datetime.strptime(str(set_at_str)[:10], "%Y-%m-%d").date()
        d_now = datetime.strptime(str(today_str)[:10], "%Y-%m-%d").date()
        return max(0, (d_now - d_set).days)
    except Exception:
        return None


def resolve_prep_inheritance(args, old_ssot, today_str=None):
    """
    [NEW v5.3.1] 3-Tier Safe SSOT Inheritance & Provenance Tracker.
      - Tier A (Objective DART / financial / governance SSOT): seamless auto-inheritance.
      - Tier B (Citation-required S-Curve penetration): NEVER auto-inherited without verified DB
        or valid `--penetration-source`; unsourced legacy values are blocked and reset to 0.0%.
      - Tier C (High-impact subjective/premium levers: sc_override, early_ignition, bottleneck,
        forward_eps, op_slope, capa_expand, asp_up): tracked with origin/source/set_at/age_days,
        stale (>90d) warnings, and explicit reset/OFF switches (`--fresh-assumptions`,
        `--clear-scurve`, `--clear-forward-eps`, `--no-early-ignition`, `--no-capa-expand`, `--no-asp-up`).
    """
    today_str = today_str or datetime.now().strftime("%Y-%m-%d")
    old_ssot = old_ssot or {}
    saved_params = old_ssot.get("input_params", {}) or {}
    old_dcf = old_ssot.get("reverse_dcf", {}) or {}
    old_sotp = old_ssot.get("sotp", {}) or {}
    old_s12 = old_ssot.get("step1_2_bottleneck", {}) or {}
    old_s13 = old_ssot.get("step1_3_bm_slope", {}) or {}
    old_cx = old_ssot.get("step1_3_capex_cycle", {}) or {}
    old_s18 = old_ssot.get("step1_8_k_return", {}) or {}
    old_s2 = old_ssot.get("section2", {}) or {}
    old_prov_fields = (old_ssot.get("ssot_provenance") or {}).get("fields") or {}
    old_gen_date = str(old_ssot.get("generated_at") or "")[:10] or None

    code = getattr(args, "code", None) or old_ssot.get("stock_code") or saved_params.get("code")
    if not code:
        return None, None
    code_str = str(code).zfill(6)
    v_meta = VERIFIED_BOTTLENECK_AND_KGOV_DB.get(code_str, {})
    in_verified_db = code_str in VERIFIED_BOTTLENECK_AND_KGOV_DB

    fresh_assumptions = bool(getattr(args, "fresh_assumptions", False))
    clear_scurve = bool(getattr(args, "clear_scurve", False))
    clear_forward_eps = bool(getattr(args, "clear_forward_eps", False))
    clear_bm_slope = bool(getattr(args, "clear_bm_slope", False))

    # --- Tier A: Objective Financial / DART / Governance SSOT ---
    sector_type = getattr(args, "sector_type", None) or saved_params.get("sector_type") or "A"
    rerating_date = getattr(args, "rerating_date", None) or saved_params.get("rerating_date")
    distb_shares = getattr(args, "distb_shares", 0) or old_dcf.get("distb_shares") or saved_params.get("distb_shares") or 0
    total_shares = getattr(args, "total_shares", 0) or old_dcf.get("total_shares") or saved_params.get("total_shares") or distb_shares
    fcf = args.fcf if getattr(args, "fcf", None) is not None else (old_dcf.get("fcf_eok") if old_dcf.get("fcf_eok") is not None else (saved_params.get("fcf") if saved_params.get("fcf") is not None else 0.0))
    norm_fcf = args.norm_fcf if getattr(args, "norm_fcf", None) is not None else (old_dcf.get("norm_fcf_eok") or saved_params.get("norm_fcf"))
    mid_cycle_fcf = (
        getattr(args, "mid_cycle_fcf", None)
        if getattr(args, "mid_cycle_fcf", None) is not None
        else (saved_params.get("mid_cycle_fcf") if saved_params.get("mid_cycle_fcf") is not None else None)
    )
    lead_kpi_gate = getattr(args, "lead_kpi_gate", None) or saved_params.get("lead_kpi_gate")
    net_debt = args.net_debt if getattr(args, "net_debt", None) is not None else (old_dcf.get("net_debt_eok") if old_dcf.get("net_debt_eok") is not None else (saved_params.get("net_debt") if saved_params.get("net_debt") is not None else 0.0))
    non_op_assets = (
        args.non_op_assets
        if getattr(args, "non_op_assets", None) is not None
        else (old_sotp.get("non_op_assets_eok") or old_dcf.get("non_op_assets_eok") or saved_params.get("non_op_assets"))
    )
    dart_exposure = args.dart_exposure if getattr(args, "dart_exposure", None) is not None else (old_s12.get("dart_exposure_pct") or saved_params.get("dart_exposure"))
    expected_dps = args.expected_dps if getattr(args, "expected_dps", None) is not None else (saved_params.get("expected_dps") or 0.0)
    capa_util_pct = args.capa_util_pct if getattr(args, "capa_util_pct", None) is not None else (saved_params.get("capa_util_pct") if saved_params.get("capa_util_pct") is not None else old_s12.get("capa_util_pct"))
    payout_ratio = args.payout_ratio if getattr(args, "payout_ratio", None) is not None else old_s18.get("payout_ratio_pct")
    tsr_pct = args.tsr_pct if getattr(args, "tsr_pct", None) is not None else old_s18.get("tsr_pct")
    buyback_cliff = (
        True
        if getattr(args, "buyback_cliff", False)
        else (old_s18.get("buyback_cliff_warn") if old_s18.get("buyback_cliff_warn") is not None else old_s18.get("buyback_cliff_risk"))
    )
    mezzanine_eok = args.mezzanine_eok if getattr(args, "mezzanine_eok", None) is not None else old_s18.get("mezzanine_eok")
    mezzanine_pct = args.mezzanine_pct if getattr(args, "mezzanine_pct", None) is not None else old_s18.get("mezzanine_pct")
    related_party_eok = args.related_party_eok if getattr(args, "related_party_eok", None) is not None else old_s18.get("related_party_eok")
    listed_parent_sales = (
        True
        if getattr(args, "listed_parent_sales", False)
        else old_s18.get("is_listed_parent_sales")
    )
    governance_discount = args.governance_discount if getattr(args, "governance_discount", None) is not None else old_s18.get("gov_discount_pct")
    _default_gov_note = "DART 특수관계자 주석 및 메자닌(CB/BW) 리픽싱 잔액 0건 여부 확인 필수"
    _old_gov_note = old_s18.get("k_gov_note")
    gov_note = getattr(args, "gov_note", None) or (
        _old_gov_note if (_old_gov_note and _old_gov_note != _default_gov_note) else None
    )
    if getattr(args, "clear_value_trap", False):
        value_trap_override = None
    elif getattr(args, "value_trap", False):
        value_trap_override = True
    elif getattr(args, "no_value_trap", False):
        value_trap_override = False
    else:
        value_trap_override = saved_params.get("value_trap_override")
        if value_trap_override is None and old_s2.get("value_trap_override") is not None:
            value_trap_override = old_s2.get("value_trap_override")
    if getattr(args, "clear_sell_signals", False):
        shortage_easing = False
        slope_decel = False
        policy_headwind = False
    else:
        shortage_easing = True if getattr(args, "shortage_easing", False) else bool(old_s12.get("shortage_easing", False))
        slope_decel = True if getattr(args, "slope_decel", False) else bool(old_s12.get("slope_decel", False))
        policy_headwind = True if getattr(args, "policy_headwind", False) else bool(old_s12.get("policy_headwind", False))

    if clear_bm_slope:
        bm_core_driver = None
        fixed_cost_ratio = None
        var_cost_ratio = None
        prev_var_cost_ratio = None
        util_trend = None
        var_cost_trend = None
    else:
        bm_core_driver = (
            getattr(args, "bm_core_driver", None)
            or saved_params.get("bm_core_driver")
            or (old_s13.get("bm_core_driver") if old_s13.get("has_explicit_inputs") else None)
        )
        fixed_cost_ratio = (
            args.fixed_cost_ratio
            if getattr(args, "fixed_cost_ratio", None) is not None
            else (saved_params.get("fixed_cost_ratio") if saved_params.get("fixed_cost_ratio") is not None else old_s13.get("fixed_cost_ratio_pct"))
        )
        var_cost_ratio = (
            args.var_cost_ratio
            if getattr(args, "var_cost_ratio", None) is not None
            else (saved_params.get("var_cost_ratio") if saved_params.get("var_cost_ratio") is not None else old_s13.get("var_cost_ratio_pct"))
        )
        prev_var_cost_ratio = (
            getattr(args, "prev_var_cost_ratio", None)
            if getattr(args, "prev_var_cost_ratio", None) is not None
            else (saved_params.get("prev_var_cost_ratio") if saved_params.get("prev_var_cost_ratio") is not None else old_s13.get("prev_var_cost_ratio_pct"))
        )
        util_trend = getattr(args, "util_trend", None) or saved_params.get("util_trend") or old_s13.get("util_trend")
        var_cost_trend = getattr(args, "var_cost_trend", None) or saved_params.get("var_cost_trend") or old_s13.get("var_cost_trend")

    # --- Provenance Helpers for Tier B & Tier C ---
    fields_meta = {}
    blocked_unsourced = []
    inherited_assumptions = []
    stale_warnings = []
    missing_source_warnings = []

    def _prev_set_at(key):
        pf = old_prov_fields.get(key) or {}
        return pf.get("set_at") or old_gen_date

    def _record_field(key, val, origin, source=None, set_at=None, active_val=None):
        is_active = active_val if active_val is not None else (val not in (None, False, "", 0, 0.0))
        eff_set_at = set_at if set_at is not None else (today_str if origin == "cli_explicit" else _prev_set_at(key))
        age = _calc_age_days(eff_set_at, today_str) if (is_active and origin.startswith("inherited")) else 0
        fields_meta[key] = {
            "value": val,
            "origin": origin,
            "source": source,
            "set_at": eff_set_at if is_active else None,
            "age_days": age if is_active else None,
        }
        if is_active and origin.startswith("inherited"):
            inherited_assumptions.append({
                "field": key,
                "value": val,
                "origin": origin,
                "source": source,
                "set_at": eff_set_at,
                "age_days": age,
            })
            if age is not None and age > STALE_ASSUMPTION_DAYS:
                stale_warnings.append(
                    f"`{key}={val}` ({eff_set_at} 설정, {age}일 경과) — 최신 분기 공시/리포트 재검증 또는 `--fresh-assumptions` 리셋 권장"
                )

    # --- Tier B: Citation-Required & PDF-Cross-Checked S-Curve Penetration (v5.3.2 — VERIFIED_DB bypass removed) ---
    corp_name_ctx = getattr(args, "corp_name", None) or old_ssot.get("corp_name")
    arg_pen1 = getattr(args, "penetration_pct", None)
    arg_pen2 = getattr(args, "second_penetration_pct", None)
    arg_pen_src = getattr(args, "penetration_source", None)
    old_pen1 = old_s12.get("penetration_pct") if old_s12.get("penetration_pct") is not None else saved_params.get("penetration_pct")
    old_pen2 = old_s12.get("second_penetration_pct") if old_s12.get("second_penetration_pct") is not None else saved_params.get("second_penetration_pct")
    old_pen_src = saved_params.get("penetration_source") or old_s12.get("penetration_source")
    old_pen_status = str(old_s12.get("penetration_source_status") or "")
    old_has_pen = (old_pen1 is not None and float(old_pen1) > 0) or (old_pen2 is not None and float(old_pen2) > 0)

    if clear_scurve or fresh_assumptions:
        penetration_pct = 0.0
        second_penetration_pct = 0.0
        penetration_source = None
        _record_field("penetration_pct", 0.0, "cleared", source=None, active_val=False)
    elif arg_pen1 is not None or arg_pen2 is not None:
        penetration_pct = float(arg_pen1) if arg_pen1 is not None else (float(old_pen1) if (old_pen1 and is_valid_source_citation(old_pen_src)) else 0.0)
        second_penetration_pct = float(arg_pen2) if arg_pen2 is not None else (float(old_pen2) if (old_pen2 and is_valid_source_citation(old_pen_src)) else 0.0)
        same_as_old = (
            abs(float(penetration_pct or 0) - float(old_pen1 or 0)) < 1e-6
            and abs(float(second_penetration_pct or 0) - float(old_pen2 or 0)) < 1e-6
        )
        penetration_source = (
            arg_pen_src.strip() if (isinstance(arg_pen_src, str) and arg_pen_src.strip())
            else (old_pen_src if (same_as_old and is_valid_source_citation(old_pen_src)) else None)
        )
        if penetration_pct > 0 or second_penetration_pct > 0:
            _v_ok, _v_st, _v_msg, _v_clean = verify_penetration_source_against_pdf(
                penetration_source, penetration_pct, second_penetration_pct, corp_name=corp_name_ctx
            )
            if not _v_ok:
                blocked_unsourced.append({
                    "field": "penetration_pct/second_penetration_pct",
                    "old_value": f"{penetration_pct:.1f}% / {second_penetration_pct:.1f}%",
                    "new_value": "할증 0% 차단",
                    "reason": _v_msg,
                })
                _record_field("penetration_pct", f"{penetration_pct:.1f}%/{second_penetration_pct:.1f}%", _v_st, source=None, set_at=today_str)
            else:
                penetration_source = _v_clean
                _record_field("penetration_pct", f"{penetration_pct:.1f}%/{second_penetration_pct:.1f}%", f"cli_{_v_st}", source=penetration_source, set_at=today_str, active_val=True)
        else:
            penetration_source = None
            _record_field("penetration_pct", 0.0, "cli_explicit", source=None, set_at=today_str, active_val=False)
    else:
        if old_has_pen:
            _v_ok, _v_st, _v_msg, _v_clean = verify_penetration_source_against_pdf(
                old_pen_src, float(old_pen1 or 0.0), float(old_pen2 or 0.0), corp_name=corp_name_ctx
            )
            if _v_ok and not old_pen_status.endswith("_blocked"):
                penetration_pct = float(old_pen1 or 0.0)
                second_penetration_pct = float(old_pen2 or 0.0)
                penetration_source = _v_clean
                _record_field("penetration_pct", f"{penetration_pct:.1f}%/{second_penetration_pct:.1f}%", f"inherited_{_v_st}", source=penetration_source)
            else:
                # [v5.3.2 CORE GUARD] Block blind inheritance of unsourced or PDF-mismatched legacy penetration estimates!
                penetration_pct = 0.0
                second_penetration_pct = 0.0
                penetration_source = None
                blocked_unsourced.append({
                    "field": "penetration_pct/second_penetration_pct",
                    "old_value": f"{float(old_pen1 or 0):.1f}% / {float(old_pen2 or 0):.1f}%",
                    "new_value": "0.0% / 0.0%",
                    "reason": f"과거 추정치/세탁 출처 자동 계승 차단(0.0% 초기화): {_v_msg}",
                })
                _record_field("penetration_pct", 0.0, _v_st if not _v_ok else "blocked_unsourced", source=None, active_val=False)
        else:
            penetration_pct = None
            second_penetration_pct = None
            penetration_source = None
            _record_field("penetration_pct", None, "none", source=None, active_val=False)

    # --- Tier C: High-Impact Subjective / Premium Levers (Tracked Inheritance + Reset/OFF Switches) ---
    # 1) S-Curve override & Early Ignition
    if clear_scurve or fresh_assumptions:
        sc_override = None
        early_ignition = False
        _record_field("sc_override", None, "cleared", active_val=False)
        _record_field("early_ignition", False, "cleared", active_val=False)
    else:
        if getattr(args, "s_curve_phase2", False):
            sc_override = True
            _record_field("sc_override", True, "cli_explicit", set_at=today_str)
        elif getattr(args, "no_s_curve", False):
            sc_override = False
            _record_field("sc_override", False, "cli_explicit", set_at=today_str, active_val=False)
        else:
            sc_override = saved_params.get("sc_override")
            _record_field("sc_override", sc_override, "inherited_from_prev" if sc_override is True else "none", active_val=(sc_override is True))

        if getattr(args, "no_early_ignition", False):
            early_ignition = False
            _record_field("early_ignition", False, "cleared", active_val=False)
        elif getattr(args, "early_ignition", False):
            early_ignition = True
            _record_field("early_ignition", True, "cli_explicit", set_at=today_str)
        else:
            early_ignition = bool(saved_params.get("early_ignition", False))
            _record_field("early_ignition", early_ignition, "inherited_from_prev" if early_ignition else "none", active_val=early_ignition)

    # 2) Bottleneck Grade / Months / Source
    arg_bn_grade = getattr(args, "bottleneck_grade", None)
    arg_bn_months = getattr(args, "bottleneck_months", None)
    arg_bn_src = getattr(args, "bottleneck_source", None)
    old_bn_src = saved_params.get("bottleneck_source") or old_s12.get("bottleneck_source")
    if clear_scurve or fresh_assumptions:
        bottleneck_grade = None
        bottleneck_months = None
        bottleneck_source = None
        _record_field("bottleneck_grade", None, "cleared", active_val=False)
    elif arg_bn_grade is not None or arg_bn_months is not None:
        bottleneck_grade = arg_bn_grade or old_s12.get("bottleneck_grade")
        bottleneck_months = arg_bn_months if arg_bn_months is not None else old_s12.get("bottleneck_lead_time_months")
        bottleneck_source = arg_bn_src.strip() if (isinstance(arg_bn_src, str) and arg_bn_src.strip()) else (old_bn_src if is_valid_source_citation(old_bn_src) else None)
        _record_field("bottleneck_grade", f"{bottleneck_grade}({bottleneck_months}M)", "cli_explicit", source=bottleneck_source, set_at=today_str)
    else:
        bottleneck_grade = old_s12.get("bottleneck_grade")
        bottleneck_months = old_s12.get("bottleneck_lead_time_months")
        bottleneck_source = arg_bn_src.strip() if (isinstance(arg_bn_src, str) and arg_bn_src.strip()) else (old_bn_src if is_valid_source_citation(old_bn_src) else None)
        bn_origin = "verified_db" if in_verified_db else ("inherited_from_prev" if bottleneck_grade else "none")
        _record_field("bottleneck_grade", f"{bottleneck_grade}({bottleneck_months}M)" if bottleneck_grade else None, bn_origin, source=bottleneck_source, active_val=(bottleneck_grade in ("S", "A")))
    if bottleneck_grade in ("S", "A") and (not in_verified_db) and (not is_valid_source_citation(bottleneck_source)):
        missing_source_warnings.append(f"`bottleneck_grade={bottleneck_grade}({bottleneck_months}M)`: `--bottleneck-source` 근거 출처 기재 권장")
    if corp_name_ctx and bottleneck_source:
        _bn_exp, _bn_msg = check_evidence_id_expired(get_company_dir(corp_name_ctx), bottleneck_source, today_str=today_str)
        if _bn_exp:
            stale_warnings.append(f"`bottleneck_source` {_bn_msg}")

    # 3) Forward EPS / Growth / Source
    arg_feps = getattr(args, "forward_eps", None)
    arg_feps_g = getattr(args, "forward_eps_g", None)
    arg_feps_src = getattr(args, "forward_eps_source", None)
    old_feps_src = saved_params.get("forward_eps_source")
    if clear_forward_eps or fresh_assumptions:
        forward_eps = None
        forward_eps_g = None
        forward_eps_source = None
        _record_field("forward_eps", None, "cleared", active_val=False)
    elif arg_feps is not None or arg_feps_g is not None:
        forward_eps = arg_feps if arg_feps is not None else saved_params.get("forward_eps")
        forward_eps_g = arg_feps_g if arg_feps_g is not None else saved_params.get("forward_eps_g")
        forward_eps_source = arg_feps_src.strip() if (isinstance(arg_feps_src, str) and arg_feps_src.strip()) else (old_feps_src if (arg_feps is None and is_valid_source_citation(old_feps_src)) else None)
        _record_field("forward_eps", forward_eps, "cli_explicit", source=forward_eps_source, set_at=today_str)
    else:
        forward_eps = saved_params.get("forward_eps")
        forward_eps_g = saved_params.get("forward_eps_g")
        forward_eps_source = arg_feps_src.strip() if (isinstance(arg_feps_src, str) and arg_feps_src.strip()) else old_feps_src
        _record_field("forward_eps", forward_eps, "inherited_from_prev" if forward_eps is not None else "none", source=forward_eps_source, active_val=(forward_eps is not None))
    if forward_eps is not None and not is_valid_source_citation(forward_eps_source):
        missing_source_warnings.append(f"`forward_eps={forward_eps}`: `--forward-eps-source` 출처(예: FnGuide 컨센서스/자체추정) 기재 권장")
    if corp_name_ctx and forward_eps_source:
        _fe_exp, _fe_msg = check_evidence_id_expired(get_company_dir(corp_name_ctx), forward_eps_source, today_str=today_str)
        if _fe_exp:
            stale_warnings.append(f"`forward_eps_source` {_fe_msg}")

    # 4) Step 1.3 Subjective Slope & Ceiling Overrides (op_slope, slope_evidence, capa_expand, asp_up)
    if clear_bm_slope or fresh_assumptions:
        op_slope = None
        slope_evidence = None
        capa_expand = False
        asp_up = False
        _record_field("op_slope", None, "cleared", active_val=False)
        _record_field("capa_expand", False, "cleared", active_val=False)
        _record_field("asp_up", False, "cleared", active_val=False)
    else:
        arg_slope = getattr(args, "op_slope", None)
        arg_ev = getattr(args, "slope_evidence", None)
        if arg_slope is not None:
            op_slope = arg_slope
            _record_field("op_slope", op_slope, "cli_explicit", set_at=today_str)
        else:
            op_slope = saved_params.get("op_slope") or (old_s13.get("raw_grade") if old_s13.get("input_mode") == "explicit_op_slope" else None)
            _record_field("op_slope", op_slope, "inherited_from_prev" if op_slope else "none", active_val=bool(op_slope))

        slope_evidence = (
            arg_ev
            or saved_params.get("slope_evidence")
            or (old_s13.get("slope_evidence") if old_s13.get("slope_evidence") not in (None, "auto") else None)
        )

        # [NEW v5.4] Pre-registration Prediction Calibration: step down optimistic slope when cumulative hit rate < 50% (>=2 quarters)
        if corp_name_ctx and op_slope in ("strong_accel", "accel"):
            _pred_stats = (load_predictions(get_company_dir(corp_name_ctx)).get("stats")) or {}
            if _pred_stats.get("dampen_model_a"):
                _prev_sl = op_slope
                op_slope = "accel" if op_slope == "strong_accel" else "neutral"
                stale_warnings.append(
                    f"📉 [사전예측 적중률 보정] 누적 적중률 {_pred_stats.get('hit_rate_pct')}% (<50%, {_pred_stats.get('scored')}분기) "
                    f"➔ 대안 A 선행 기울기 `{_prev_sl}` → `{op_slope}` 1단계 자동 감쇠"
                )

        if getattr(args, "no_capa_expand", False):
            capa_expand = False
            _record_field("capa_expand", False, "cleared", active_val=False)
        elif getattr(args, "capa_expand", False):
            capa_expand = True
            _record_field("capa_expand", True, "cli_explicit", set_at=today_str)
        else:
            capa_expand = bool(saved_params.get("capa_expand", old_s13.get("capa_expand", False)))
            _record_field("capa_expand", capa_expand, "inherited_from_prev" if capa_expand else "none", active_val=capa_expand)

        if getattr(args, "no_asp_up", False):
            asp_up = False
            _record_field("asp_up", False, "cleared", active_val=False)
        elif getattr(args, "asp_up", False):
            asp_up = True
            _record_field("asp_up", True, "cli_explicit", set_at=today_str)
        else:
            asp_up = bool(saved_params.get("asp_up", old_s13.get("asp_up", False)))
            _record_field("asp_up", asp_up, "inherited_from_prev" if asp_up else "none", active_val=asp_up)

    # 5) [NEW v5.4.1] Explicit Opt-In Semiconductor Fab 6-Stage CAPEX Cycle (Default strictly OFF)
    clear_capex_cycle = bool(getattr(args, "clear_capex_cycle", False))
    cli_semi_capex = bool(
        getattr(args, "semi_capex", False)
        or (getattr(args, "capex_cycle_phase", None) is not None)
        or (getattr(args, "capex_report_path", None) is not None)
    )
    old_semi_capex = bool(old_cx.get("semi_capex_enabled") or saved_params.get("semi_capex_enabled"))
    if clear_capex_cycle:
        semi_capex_enabled = False
        fab_stage = None
        capex_cycle_phase = None
        capex_evidence = None
        capex_report_path = None
        if old_semi_capex:
            _record_field("capex_cycle_phase", None, "cleared", active_val=False)
    elif cli_semi_capex or old_semi_capex:
        semi_capex_enabled = True
        arg_fs = getattr(args, "fab_stage", None)
        arg_ph = getattr(args, "capex_cycle_phase", None)
        arg_ev = getattr(args, "capex_evidence", None)
        arg_rp = getattr(args, "capex_report_path", None)
        fab_stage = arg_fs if arg_fs is not None else saved_params.get("fab_stage")
        capex_report_path = arg_rp if arg_rp is not None else saved_params.get("capex_report_path")
        if fresh_assumptions and not cli_semi_capex:
            capex_cycle_phase = "neutral"
            capex_evidence = None
            _record_field("capex_cycle_phase", "neutral", "cleared", active_val=False)
        else:
            capex_cycle_phase = (
                arg_ph
                if arg_ph is not None
                else (saved_params.get("capex_cycle_phase") or old_cx.get("capex_cycle_phase") or "neutral")
            )
            capex_evidence = (
                arg_ev
                if arg_ev is not None
                else (saved_params.get("capex_evidence") or old_cx.get("capex_evidence"))
            )
            cx_origin = "cli_explicit" if (arg_ph is not None or (cli_semi_capex and not old_semi_capex)) else "inherited_from_prev"
            _record_field(
                "capex_cycle_phase",
                capex_cycle_phase,
                cx_origin,
                source=capex_evidence,
                set_at=today_str if cx_origin == "cli_explicit" else None,
                active_val=(str(capex_cycle_phase).lower() != "neutral"),
            )
            _ph_norm = str(capex_cycle_phase).strip().lower()
            if _ph_norm in ("expand", "expansion", "확장", "초입", "pre_expand", "pre-expand", "preexpand", "선반영", "선반영초입", "순수선반영") and not is_valid_source_citation(capex_evidence):
                _is_pre = _ph_norm in ("pre_expand", "pre-expand", "preexpand", "선반영", "선반영초입", "순수선반영")
                blocked_unsourced.append({
                    "field": f"capex_cycle_phase({'pre_expand' if _is_pre else 'expand'})",
                    "old_value": "pre_expand (+2%/+3%)" if _is_pre else "expand (+4%/+6%)",
                    "new_value": "할증 0% 차단 (×1.00)",
                    "reason": (
                        "반도체 CAPEX 선반영 초입(--capex-cycle-phase pre_expand)는 Stage별 초선행 1차 프록시 출처(--capex-evidence) 필수 (No-Source-No-Boost)"
                        if _is_pre
                        else "반도체 CAPEX 확장기(--capex-cycle-phase expand)는 DART 수주잔고·가동률·계약부채 교차검증 출처(--capex-evidence) 필수 (No-Source-No-Boost)"
                    ),
                })
    else:
        semi_capex_enabled = False
        fab_stage = None
        capex_cycle_phase = None
        capex_evidence = None
        capex_report_path = None

    resolved = {
        "code": code_str,
        "sector_type": sector_type,
        "rerating_date": rerating_date,
        "distb_shares": distb_shares,
        "total_shares": total_shares,
        "fcf": fcf,
        "norm_fcf": norm_fcf,
        "mid_cycle_fcf": mid_cycle_fcf,
        "lead_kpi_gate": lead_kpi_gate,
        "net_debt": net_debt,
        "non_op_assets": non_op_assets,
        "dart_exposure": dart_exposure,
        "forward_eps": forward_eps,
        "forward_eps_g": forward_eps_g,
        "forward_eps_source": forward_eps_source,
        "expected_dps": expected_dps,
        "penetration_pct": penetration_pct,
        "second_penetration_pct": second_penetration_pct,
        "penetration_source": penetration_source,
        "bottleneck_grade": bottleneck_grade,
        "bottleneck_months": bottleneck_months,
        "bottleneck_source": bottleneck_source,
        "capa_util_pct": capa_util_pct,
        "payout_ratio": payout_ratio,
        "tsr_pct": tsr_pct,
        "buyback_cliff": buyback_cliff,
        "mezzanine_eok": mezzanine_eok,
        "mezzanine_pct": mezzanine_pct,
        "related_party_eok": related_party_eok,
        "listed_parent_sales": listed_parent_sales,
        "governance_discount": governance_discount,
        "gov_note": gov_note,
        "sc_override": sc_override,
        "early_ignition": early_ignition,
        "value_trap_override": value_trap_override,
        "shortage_easing": shortage_easing,
        "slope_decel": slope_decel,
        "policy_headwind": policy_headwind,
        "bm_core_driver": bm_core_driver,
        "fixed_cost_ratio": fixed_cost_ratio,
        "var_cost_ratio": var_cost_ratio,
        "prev_var_cost_ratio": prev_var_cost_ratio,
        "util_trend": util_trend,
        "var_cost_trend": var_cost_trend,
        "op_slope": op_slope,
        "slope_evidence": slope_evidence,
        "capa_expand": capa_expand,
        "asp_up": asp_up,
        "semi_capex_enabled": semi_capex_enabled,
        "fab_stage": fab_stage,
        "capex_cycle_phase": capex_cycle_phase,
        "capex_evidence": capex_evidence,
        "capex_report_path": capex_report_path,
    }
    provenance = {
        "schema_version": "5.3.1",
        "audited_at": today_str,
        "fresh_assumptions": fresh_assumptions,
        "blocked_unsourced": blocked_unsourced,
        "inherited_assumptions": inherited_assumptions,
        "stale_warnings": stale_warnings,
        "missing_source_warnings": missing_source_warnings,
        "fields": fields_meta,
    }
    return resolved, provenance


def cmd_prep(args):
    comp_dir = ensure_company_structure(args.corp_name, args.code)
    ssot_path = os.path.join(comp_dir, "2_Translated_DB", "valuation_metrics.json")

    # 1. Load existing SSOT parameters & apply 3-tier safe inheritance (v5.3.1)
    old_ssot = {}
    if os.path.exists(ssot_path):
        try:
            with open(ssot_path, "r", encoding="utf-8") as f:
                old_ssot = json.load(f)
            # Save a backup snapshot before updating so `build --patch-ssot` knows what old numbers to replace
            prev_backup = os.path.join(comp_dir, "2_Translated_DB", "prev_valuation_metrics.json")
            with open(prev_backup, "w", encoding="utf-8") as bf:
                json.dump(old_ssot, bf, ensure_ascii=False, indent=2)
        except Exception:
            old_ssot = {}

    old_dcf = old_ssot.get("reverse_dcf", {}) or {}
    resolved, provenance = resolve_prep_inheritance(args, old_ssot)
    if resolved is None:
        print(f"[Error] 종목코드(--code)가 필요합니다. ({args.corp_name})")
        return 1

    for b_item in provenance.get("blocked_unsourced") or []:
        print(
            f"🚫 [SSOT 안전 계승 가드] {b_item['field']}: {b_item['old_value']} ➔ {b_item['new_value']} ({b_item['reason']})"
        )

    code = resolved["code"]
    sector_type = resolved["sector_type"]
    rerating_date = resolved["rerating_date"]
    distb_shares = resolved["distb_shares"]
    total_shares = resolved["total_shares"]
    fcf = resolved["fcf"]
    norm_fcf = resolved["norm_fcf"]
    mid_cycle_fcf = resolved["mid_cycle_fcf"]
    lead_kpi_gate = resolved["lead_kpi_gate"]
    net_debt = resolved["net_debt"]
    non_op_assets = resolved["non_op_assets"]
    dart_exposure = resolved["dart_exposure"]
    forward_eps = resolved["forward_eps"]
    forward_eps_g = resolved["forward_eps_g"]
    forward_eps_source = resolved["forward_eps_source"]
    expected_dps = resolved["expected_dps"]
    penetration_pct = resolved["penetration_pct"]
    second_penetration_pct = resolved["second_penetration_pct"]
    penetration_source = resolved["penetration_source"]
    bottleneck_grade = resolved["bottleneck_grade"]
    bottleneck_months = resolved["bottleneck_months"]
    bottleneck_source = resolved["bottleneck_source"]
    capa_util_pct = resolved["capa_util_pct"]
    payout_ratio = resolved["payout_ratio"]
    tsr_pct = resolved["tsr_pct"]
    buyback_cliff = resolved["buyback_cliff"]
    mezzanine_eok = resolved["mezzanine_eok"]
    mezzanine_pct = resolved["mezzanine_pct"]
    related_party_eok = resolved["related_party_eok"]
    listed_parent_sales = resolved["listed_parent_sales"]
    governance_discount = resolved["governance_discount"]
    gov_note = resolved["gov_note"]
    sc_override = resolved["sc_override"]
    early_ignition = resolved["early_ignition"]
    value_trap_override = resolved["value_trap_override"]
    shortage_easing = resolved["shortage_easing"]
    slope_decel = resolved["slope_decel"]
    policy_headwind = resolved["policy_headwind"]
    bm_core_driver = resolved["bm_core_driver"]
    fixed_cost_ratio = resolved["fixed_cost_ratio"]
    var_cost_ratio = resolved["var_cost_ratio"]
    prev_var_cost_ratio = resolved["prev_var_cost_ratio"]
    util_trend = resolved["util_trend"]
    var_cost_trend = resolved["var_cost_trend"]
    op_slope = resolved["op_slope"]
    slope_evidence = resolved["slope_evidence"]
    capa_expand = resolved["capa_expand"]
    asp_up = resolved["asp_up"]
    semi_capex_enabled = resolved["semi_capex_enabled"]
    fab_stage = resolved["fab_stage"]
    capex_cycle_phase = resolved["capex_cycle_phase"]
    capex_evidence = resolved["capex_evidence"]
    capex_report_path = resolved["capex_report_path"]

    # 1.5 Ensure my-stock Data.xlsx is fresh past latest statutory filing deadline (no-op if standalone)
    ensure_fresh_mystock_excel(args.corp_name, stock_code=code)

    # 2. Run backtest_valuation
    run_valuation_backtest(
        code,
        years=args.years,
        rerating_date=rerating_date,
        corp_name=args.corp_name,
        base_target=args.base_target,
        bull_target=args.bull_target,
        scurve_override=sc_override,
        dart_exposure=dart_exposure,
        forward_eps=forward_eps,
        expected_dps=expected_dps,
        early_ignition=early_ignition,
        forward_eps_g=forward_eps_g,
        sector_type=sector_type,
        non_op_assets=non_op_assets,
        net_debt=net_debt,
        distb_shares=distb_shares,
        total_shares=total_shares,
        fcf=fcf,
        norm_fcf=norm_fcf,
        mid_cycle_fcf=mid_cycle_fcf,
        export_json=ssot_path,
        penetration_pct=penetration_pct,
        second_penetration_pct=second_penetration_pct,
        penetration_source=penetration_source,
        bottleneck_grade=bottleneck_grade,
        bottleneck_months=bottleneck_months,
        bottleneck_source=bottleneck_source,
        capa_util_pct=capa_util_pct,
        require_penetration_source=True,
        payout_ratio=payout_ratio,
        buyback_cliff=buyback_cliff,
        related_party_eok=related_party_eok,
        governance_discount=governance_discount,
        anchor_price=args.anchor_price,
        shortage_easing=shortage_easing,
        slope_decel=slope_decel,
        policy_headwind=policy_headwind,
        tsr_pct=tsr_pct,
        mezzanine_eok=mezzanine_eok,
        mezzanine_pct=mezzanine_pct,
        listed_parent_sales=listed_parent_sales,
        gov_note=gov_note,
        bm_core_driver=bm_core_driver,
        fixed_cost_ratio=fixed_cost_ratio,
        var_cost_ratio=var_cost_ratio,
        prev_var_cost_ratio=prev_var_cost_ratio,
        util_trend=util_trend,
        var_cost_trend=var_cost_trend,
        op_slope=op_slope,
        slope_evidence=slope_evidence,
        capa_expand=capa_expand,
        asp_up=asp_up,
        value_trap_override=value_trap_override,
        lead_kpi_gate=lead_kpi_gate,
        semi_capex=semi_capex_enabled,
        fab_stage=fab_stage,
        capex_cycle_phase=capex_cycle_phase,
        capex_evidence=capex_evidence,
        capex_report_path=capex_report_path,
    )

    # 3. Run calc_reverse_dcf and merge into valuation_metrics.json
    if os.path.exists(ssot_path):
        with open(ssot_path, "r", encoding="utf-8") as f:
            new_ssot = json.load(f)
        anchor_p = float(new_ssot.get("anchor_price", 0))
        sotp_block = new_ssot.get("sotp", {}) or {}
        if distb_shares <= 0 and new_ssot.get("bench", {}).get("bps"):
            # Fallback if distb_shares was not provided yet
            distb_shares = int(old_dcf.get("distb_shares") or 0)
            total_shares = int(old_dcf.get("total_shares") or distb_shares)

        if anchor_p > 0 and distb_shares > 0:
            ctrl_eq = resolve_ctrl_equity(ssot_path, sotp_block.get("controlling_equity_eok", 0.0))
            eff_mc_fcf = mid_cycle_fcf
            if eff_mc_fcf is None and str(sector_type or "A").upper() in ("A", "B", "B2"):
                eff_mc_fcf = (new_ssot.get("section2") or {}).get("mid_cycle_fcf_est_eok")
            dcf_res = analyze_reverse_dcf(
                price=anchor_p,
                distb_shares=distb_shares,
                total_shares=total_shares or distb_shares,
                fcf_eok=fcf,
                wacc=args.wacc,
                terminal_g=args.terminal,
                years=5,
                net_debt_eok=net_debt,
                norm_fcf_eok=norm_fcf,
                non_op_assets_eok=float(non_op_assets or sotp_block.get("non_op_assets_eok") or 0.0),
                controlling_equity_eok=ctrl_eq,
                mid_cycle_fcf_eok=eff_mc_fcf,
            )
            update_ssot_json(ssot_path, dcf_res)

        refresh_price_eq_in_ssot(ssot_path)

        # Persist input_params, ssot_provenance & run cross-system drift check against korean cycle
        with open(ssot_path, "r", encoding="utf-8") as f:
            final_ssot = json.load(f)
        final_ssot["cross_system_check"] = check_korean_cycle_drift(code, args.corp_name, final_ssot)
        # Reconcile backtest-level *_blocked status into provenance audit
        _fin_s12 = final_ssot.get("step1_2_bottleneck") or {}
        if str(_fin_s12.get("penetration_source_status") or "").endswith("_blocked"):
            if not any(b.get("field") == "penetration_pct/second_penetration_pct" for b in provenance["blocked_unsourced"]):
                provenance["blocked_unsourced"].append({
                    "field": "penetration_pct/second_penetration_pct",
                    "old_value": f"{float(_fin_s12.get('penetration_pct', 0) or 0):.1f}% / {float(_fin_s12.get('second_penetration_pct', 0) or 0):.1f}%",
                    "new_value": "할증 0% 차단",
                    "reason": _fin_s12.get("penetration_verify_note") or "출처(--penetration-source) 검증 실패 — No-Source-No-Boost 차단",
                })
        _fin_cx = final_ssot.get("step1_3_capex_cycle") or {}
        if _fin_cx.get("semi_capex_enabled") and _fin_cx.get("capex_source_status") == "cert_below_hi_blocked":
            if not any(b.get("field") == "capex_cycle_phase(pre_expand)" for b in provenance["blocked_unsourced"]):
                provenance["blocked_unsourced"].append({
                    "field": "capex_cycle_phase(pre_expand)",
                    "old_value": "pre_expand (+2%/+3%)",
                    "new_value": "할증 0% 차단 (×1.00)",
                    "reason": f"활성 상단 선반영 레인(preBars) 최고 확신도({_fin_cx.get('pre_lane_max_cert', 'MD/LO')}) < HI — 확정 관문 부재로 pre_expand 상방 할증 차단",
                })
        final_ssot["ssot_provenance"] = provenance
        # [NEW v5.4] Anti-Confirmation-Bias Audit (Evidence Ledger TTL + Predictions Scoring + Untested Hypotheses + DR Delta Trigger)
        try:
            _ledger = save_evidence_ledger(comp_dir, args.corp_name, load_evidence_ledger(comp_dir))
            _preds = register_or_score_predictions(comp_dir, args.corp_name, final_ssot, auto_draft=True)
            _untested = audit_untested_hypotheses(comp_dir, final_ssot)
            _dr_trig = detect_dr_delta_triggers(old_ssot, final_ssot, _ledger)
            _blind_chk = record_and_audit_blind_independence(comp_dir)
            _raw_d = os.path.join(comp_dir, "1_Raw_Data")
            _zero_pdfs = [
                fn for fn in (os.listdir(_raw_d) if os.path.isdir(_raw_d) else [])
                if fn.lower().endswith(".pdf") and os.path.getsize(os.path.join(_raw_d, fn)) == 0
            ]
            final_ssot["anti_bias_audit"] = {
                "ledger_summary": _ledger.get("summary") or {},
                "prediction_stats": _preds.get("stats") or {},
                "untested_hypotheses": _untested,
                "dr_delta_trigger": _dr_trig,
                "blind_independence": _blind_chk,
                "broken_zero_byte_pdfs": _zero_pdfs,
            }
        except Exception:
            final_ssot["anti_bias_audit"] = {}
        final_ssot["input_params"] = {
            "code": str(code).zfill(6),
            "sector_type": sector_type,
            "rerating_date": rerating_date,
            "distb_shares": distb_shares,
            "total_shares": total_shares,
            "fcf": fcf,
            "norm_fcf": norm_fcf,
            "mid_cycle_fcf": mid_cycle_fcf,
            "net_debt": net_debt,
            "non_op_assets": non_op_assets,
            "dart_exposure": dart_exposure,
            "forward_eps": forward_eps,
            "forward_eps_g": forward_eps_g,
            "forward_eps_source": forward_eps_source,
            "expected_dps": expected_dps,
            "penetration_pct": penetration_pct,
            "second_penetration_pct": second_penetration_pct,
            "penetration_source": penetration_source,
            "bottleneck_grade": bottleneck_grade,
            "bottleneck_months": bottleneck_months,
            "bottleneck_source": bottleneck_source,
            "capa_util_pct": capa_util_pct,
            "sc_override": sc_override,
            "early_ignition": early_ignition,
            "payout_ratio": payout_ratio,
            "tsr_pct": tsr_pct,
            "buyback_cliff": buyback_cliff,
            "mezzanine_eok": mezzanine_eok,
            "mezzanine_pct": mezzanine_pct,
            "related_party_eok": related_party_eok,
            "listed_parent_sales": listed_parent_sales,
            "governance_discount": governance_discount,
            "gov_note": gov_note,
            "bm_core_driver": bm_core_driver,
            "fixed_cost_ratio": fixed_cost_ratio,
            "var_cost_ratio": var_cost_ratio,
            "prev_var_cost_ratio": prev_var_cost_ratio,
            "util_trend": util_trend,
            "var_cost_trend": var_cost_trend,
            "op_slope": op_slope,
            "slope_evidence": slope_evidence,
            "capa_expand": capa_expand,
            "asp_up": asp_up,
            "value_trap_override": value_trap_override,
            "lead_kpi_gate": lead_kpi_gate,
            **(
                {
                    "semi_capex_enabled": True,
                    "fab_stage": fab_stage,
                    "capex_cycle_phase": capex_cycle_phase,
                    "capex_evidence": capex_evidence,
                    "capex_report_path": capex_report_path,
                }
                if semi_capex_enabled
                else {}
            ),
        }
        with open(ssot_path, "w", encoding="utf-8") as f:
            json.dump(final_ssot, f, ensure_ascii=False, indent=2)

        append_extended_ssot_tables(ssot_path)

        diff_md = format_ssot_comparison_table(old_ssot, final_ssot, args.corp_name)
        diff_path = os.path.join(comp_dir, "2_Translated_DB", "ssot_diff_summary.md")
        with open(diff_path, "w", encoding="utf-8") as df:
            df.write(diff_md)
        print("\n" + diff_md)

    # 4. Run 2-Tier Lossless Verbatim PDF Extraction (if PDFs exist and not skipped)
    verbatim_path = os.path.join(comp_dir, "2_Translated_DB", "verbatim_extracts.md")
    if not args.skip_pdf:
        pdf_targets = []
        if args.pdf_dirs:
            pdf_targets.extend(args.pdf_dirs)
        else:
            latest_gt = find_latest_global_trend_dir()
            if latest_gt:
                pdf_targets.append(latest_gt)
            wt_dir = os.path.join(comp_dir, "Weekly_Trend")
            if os.path.exists(wt_dir):
                pdf_targets.append(wt_dir)
            if args.include_raw_pdfs:
                raw_dir = os.path.join(comp_dir, "1_Raw_Data")
                if os.path.exists(raw_dir):
                    pdf_targets.append(raw_dir)

        prim_kws, theme_kws = lookup_scurve_keywords(code, args.corp_name)
        if args.primary_keywords:
            for k in args.primary_keywords.split(","):
                if k.strip() and k.strip() not in prim_kws:
                    prim_kws.append(k.strip())
        if args.keywords:
            for k in args.keywords.split(","):
                if k.strip() and k.strip() not in theme_kws:
                    theme_kws.append(k.strip())
        all_kws = prim_kws + [t for t in theme_kws if t not in prim_kws]
        if pdf_targets and all_kws:
            batch_verbatim_extract(
                pdf_targets,
                all_kws,
                output_md=verbatim_path,
                max_chars_per_page=3200,
                primary_keywords=prim_kws,
                max_pages_total=args.max_pages,
            )

    # 5. Build Consolidated Single-Read Briefing (`2_Translated_DB/ai_prep_digest.md`, plus `--blind` 2-pass split)
    is_blind = bool(getattr(args, "blind", False))
    digest_path = build_ai_prep_digest(comp_dir, args.corp_name, blind=is_blind) if not is_blind else build_ai_prep_digest(comp_dir, args.corp_name, blind=True)
    print("\n======================================================================")
    if is_blind:
        mem_p = os.path.join(comp_dir, "2_Translated_DB", "ai_prep_digest_memory.md")
        bj_p = os.path.join(comp_dir, "2_Translated_DB", "blind_judgment.md")
        print(f"🕶️ [Blind 2-Pass Prep 완료] 확증편향 차단용 블라인드 브리핑 분리 생성:")
        print(f"   1) Pass 1 블라인드 로드 (≤44KB 1회 읽기 보장): {digest_path}")
        print(f"   2) Pass 1 블라인드 핵심판단 7줄 먼저 기록     : {bj_p}")
        print(f"   3) Pass 2 과거 가설·원장 공개 및 대조표 작성  : {mem_p}")
    else:
        compact_p = os.path.join(comp_dir, "2_Translated_DB", "ai_prep_digest_compact.md")
        print(f"🚀 [One-Shot Prep 완료] 단일 통합 브리핑 생성: {digest_path}")
        if os.path.exists(compact_p):
            print(f"   📦 46KB 단일 read_file 최적화 압축본 동시 생성: {compact_p}")
        print("   👉 AI 에이전트는 이제 브리핑 파일 단 1개만 read_file 하십시오!")
    print("======================================================================\n")
    return 0


def _trim_utf8_bytes(text, max_bytes, tail_note="\n…(이하 바이트 한도 내 생략 — 원문 파일 참조)"):
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    note_b = tail_note.encode("utf-8")
    cut = raw[: max(256, max_bytes - len(note_b))].decode("utf-8", errors="ignore")
    cut = cut.rsplit("\n", 1)[0] if "\n" in cut else cut
    return cut + tail_note


def build_ai_prep_digest(comp_dir, corp_name, blind=False):
    """
    Combines Track Verdict + auto_tables.md + Verified DR claims + thesis_log.md + verbatim_extracts.md.
    Also produces <=44KB single-read artifacts (`ai_prep_digest_blind.md` + `ai_prep_digest_memory.md`
    for Blind 2-Pass, and `ai_prep_digest_compact.md` for standard single-call `read_file` <=46,080B).
    """
    rpt_dir = os.path.join(comp_dir, "3_Final_Reports")
    p1_path = os.path.join(rpt_dir, "Phase1_Report.md")
    p2_path = os.path.join(rpt_dir, "Phase2_Story.md")
    p3_path = os.path.join(rpt_dir, "Phase3_DCF.md")

    p1_exists = os.path.exists(p1_path)
    p2_exists = os.path.exists(p2_path)
    p3_exists = os.path.exists(p3_path)

    missing_gates = []
    if p1_exists:
        with open(p1_path, "r", encoding="utf-8") as f:
            t1 = f.read()
        for g in ["Step 1.2", "Step 1.5", "Step 1.8", "Step 2.0", "Step 3.5"]:
            if g not in t1:
                missing_gates.append(f"Phase1:{g}")
        p1_h1 = next((ln for ln in t1.splitlines()[:10] if ln.lstrip().startswith("# ")), "")
        if re.search(r"\bv4\.[0-9]", p1_h1, re.IGNORECASE):
            missing_gates.append("Phase1:구버전(v4.x) 헤더 클린 리빌드 필요")
        missing_secs = [
            str(n) for n in range(1, 9)
            if not re.search(rf"^##\s+(?:Section\s+)?{n}\.", t1, re.MULTILINE)
        ]
        if missing_secs:
            missing_gates.append(f"Phase1:표준 목차(## {', '.join(missing_secs)}.) 누락")
    else:
        missing_gates.append("Phase1_Report.md 없음")

    if p2_exists:
        with open(p2_path, "r", encoding="utf-8") as f:
            t2 = f.read()
        p2_h1 = next((ln for ln in t2.splitlines()[:10] if ln.lstrip().startswith("# ")), "")
        if re.search(r"\bv4\.[0-9]", p2_h1, re.IGNORECASE):
            missing_gates.append("Phase2:구버전(v4.x) 헤더 클린 리빌드 필요")
    else:
        missing_gates.append("Phase2_Story.md 없음")

    if p3_exists:
        with open(p3_path, "r", encoding="utf-8") as f:
            t3 = f.read()
        for g in ["레드팀", "안전핀"]:
            if g not in t3:
                missing_gates.append(f"Phase3:{g}")
        p3_h1 = next((ln for ln in t3.splitlines()[:10] if ln.lstrip().startswith("# ")), "")
        if re.search(r"\bv4\.[0-9]", p3_h1, re.IGNORECASE):
            missing_gates.append("Phase3:구버전(v4.x) 헤더 클린 리빌드 필요")
    else:
        missing_gates.append("Phase3_DCF.md 없음")

    thesis_abs = os.path.join(comp_dir, "Weekly_Trend", "thesis_log.md")
    timeline_abs = os.path.join(comp_dir, "Weekly_Trend", "company_timeline.md")
    path_block = (
        "- **⚠️ 절대 저장 경로 고정 (경로 이탈·임의 폴더 생성 시 `build` 즉시 `[FAIL]`)**:\n"
        f"  - Phase 1: `{p1_path}`\n"
        f"  - Phase 2: `{p2_path}`\n"
        f"  - Phase 3: `{p3_path}`\n"
        f"  - 가설 로그: `{thesis_abs}`\n"
        f"  - 타임라인 : `{timeline_abs}`"
    )

    ssot_json_path = os.path.join(comp_dir, "2_Translated_DB", "valuation_metrics.json")
    vt_digest_note = ""
    capex_digest_section = ""
    if os.path.exists(ssot_json_path):
        try:
            with open(ssot_json_path, "r", encoding="utf-8") as f:
                _ssot_d = json.load(f)
            _cx_d = _ssot_d.get("step1_3_capex_cycle") or {}
            if _cx_d.get("semi_capex_enabled"):
                _cx_lines = [
                    "## [🏭 반도체 팹건설 6단계 CAPEX 사이클 브리핑 (옵트인 전용 · v5.4.2)]",
                    f"- **참조 마스터보고서**: `{_cx_d.get('report_filename') or 'CLI 단독'}` (매칭: `{'✅' if _cx_d.get('matched_stock') else '미매칭'}`)",
                    f"- **Stage · Tier 등급**: **`{_cx_d.get('fab_stage') or 'N/A'}`** (`{_cx_d.get('fab_stage_source', 'auto')}`) | **Tier**: `{_cx_d.get('tier_grade') or 'N/A'}`",
                ]
                _pre_l = _cx_d.get("pre_lane_active") or []
                _phys_l = _cx_d.get("phys_lane_active") or []
                _mc = str(_cx_d.get("pre_lane_max_cert") or "NONE").upper()
                _pre_s = ", ".join(
                    f"{p.get('fab', '')} [{p.get('cert', '')}·{p.get('targetSt', '')} {p.get('s', '')}~{p.get('e', '')}]"
                    for p in _pre_l[:3]
                ) or "활성 없음"
                _phys_s = ", ".join(
                    f"{p.get('fab', '')} [{p.get('cert', '')}·{p.get('st', '')} {p.get('s', '')}~{p.get('e', '')}]"
                    for p in _phys_l[:3]
                ) or "진행 중 없음"
                _cx_lines.append(f"- **섹션 8 상단 선반영(`preBars`, 진행중/90일내)**: 최고 확신도 **`{_mc}`** ({len(_pre_l)}건) — {_pre_s}")
                _cx_lines.append(f"- **섹션 8 하단 물리 Gate(`bars`, 진행중)**: {len(_phys_l)}건 — {_phys_s}")
                _cx_lines.append(f"- **2×2 믹스매칭 사분면 판정**: **{_cx_d.get('mismatch_quadrant_label') or 'N/A'}** — {_cx_d.get('mismatch_action_guide') or ''}")
                _cx_lines.append(f"- **Stage별 초선행 1차 프록시 가이드**: {_cx_d.get('stage_proxy_guide') or 'N/A'}")
                if _cx_d.get("tier_note"):
                    _cx_lines.append(f"  - 검증 노트: {_cx_d['tier_note']}")
                if _cx_d.get("pure_play_role"):
                    _cx_lines.append(f"  - 세부 공정·역할: {_cx_d['pure_play_role']}")
                _c2_parts = [x for x in (_cx_d.get("cycle2_peak_date"), _cx_d.get("cycle2_idm_lag"), _cx_d.get("cycle2_dart_peak"), _cx_d.get("cycle2_peak_lead")) if x]
                if _c2_parts:
                    _cx_lines.append(f"- **2차 사이클 고점 선행성**: {' · '.join(_c2_parts)}")
                if _cx_d.get("cycle3_oos_summary"):
                    _cx_lines.append(f"- **3대 사이클 OOS 요약**: {_cx_d['cycle3_oos_summary']}")
                if _cx_d.get("rotation_rejection_summary"):
                    _cx_lines.append(f"- **6단계 순차 순환매 기각 요약**: {_cx_d['rotation_rejection_summary']}")
                _gates = _cx_d.get("mega_fab_gates") or []
                if _gates:
                    _cx_lines.append("- **글로벌 메가 팹 확정 관문 (4대 허브)**:")
                    for _g in _gates[:4]:
                        _cx_lines.append(f"  - **{_g.get('hub', '')}**: {_g.get('target_ramp', '')} — {_g.get('implication', '')}")
                _mw = _cx_d.get("macro_warnings") or []
                if _mw:
                    _cx_lines.append("- **거시·신용 선반영 경고 요약**:")
                    for _w in _mw[:4]:
                        _cx_lines.append(f"  - {_w}")
                _cx_lines.append(
                    f"- **현재 적용 국면 · 계수 (`🚀대안 A 단독`, `🛡️대안 B 100% 불변`)**: "
                    f"`{_cx_d.get('capex_cycle_phase', 'neutral')}` ({_cx_d.get('capex_cycle_phase_label', '')}) | "
                    f"CAPEX Base `×{float(_cx_d.get('capex_cycle_base_mult', 1.0)):.4f}` / Bull `×{float(_cx_d.get('capex_cycle_bull_mult', 1.0)):.4f}` "
                    f"➔ Step 1.3 통합 `×{float(_cx_d.get('combined_op_capex_base_mult', 1.0)):.4f}` / `×{float(_cx_d.get('combined_op_capex_bull_mult', 1.0)):.4f}`"
                )
                _cx_lines.append(f"  - DART 교차검증 출처: `{_cx_d.get('capex_evidence') or '미기재'}` | 가드레일: {_cx_d.get('capex_guardrail_summary', '')}")
                capex_digest_section = "\n".join(_cx_lines) + "\n"
            _s2 = _ssot_d.get("section2", {}) or {}
            _vtm = _s2.get("value_trap_mode")
            _notes = []
            if _s2.get("roe_non_op_distortion"):
                _notes.append(
                    f"- ⚠️ **[일회성 ROE 착시 보정 활성]**: 표면 ROE({_s2.get('curr_roe', 0):.2f}%) 대비 본업 NOPAT ROE({_s2.get('core_nopat_roe', 0):.2f}%) 괴리 감지 ➔ Phase 3 Section 2에서 일회성 법인세수익/영업외손익 제거 기준 본업 수익성을 명시하십시오."
                )
            if _vtm == "dual_split_review":
                _notes.append(
                    "- ⚖️ **[가치함정 A/B 분리 판독 모드 (`value_trap_mode=dual_split_review`)]**: `🛡️대안 B`(유형 B 가치함정 보수 닻 & SOP 보류) vs `🚀대안 A`(5년 60M 사이클 PBR 정상화 + Step 1.3)를 양립 해독하고, 사용자 스터디 확정 시 `--no-value-trap`(비함정 통일) 또는 `--value-trap`(함정 잠금) 스위치 옵션을 안내하십시오."
                )
            elif _vtm == "confirmed_non_trap":
                _notes.append(
                    "- 🔄 **[유형 A-2 비함정 통일 확정 (`--no-value-trap`)]**: 사용자가 일시적 선투자·사이클 저점으로 확정 ➔ Phase 3 Section 2~4에서 `🛡️대안 B`·`🚀대안 A`·마스터 SOP 모두 5년(60M) 사이클 PBR 정상화 기준으로 통일 서술하십시오 (분기 OP 급반등 전 Track 2 돌파매수는 차단 유지)."
                )
            elif _vtm == "confirmed_type_b":
                _notes.append(
                    "- 🔴 **[유형 B 구조적 가치함정 확정 (`--value-trap`)]**: `🛡️대안 B`·`🚀대안 A`·마스터 SOP 모두 청산가치 PBR 하단 잠금 및 현재가 매수 보류 기준으로 서술하십시오."
                )
            _cs_chk = _ssot_d.get("cross_system_check") or {}
            if _cs_chk.get("warning_msg"):
                _notes.append(f"- {_cs_chk['warning_msg']}")
            _s13_d = _ssot_d.get("step1_3_bm_slope") or {}
            if _s13_d.get("var_cost_contradiction_note"):
                _notes.append(f"- {_s13_d['var_cost_contradiction_note']}")
            if _s13_d.get("dol_divergence_note"):
                _notes.append(f"- {_s13_d['dol_divergence_note']}")
            _s12_d = _ssot_d.get("step1_2_bottleneck") or {}
            _s12_st = str(_s12_d.get("penetration_source_status") or "")
            if _s12_st.endswith("_blocked"):
                _notes.append(
                    f"- 🚫 **[출처 검증 실패 침투율 할증 차단 (`{_s12_st}`)]**: 1차 `{float(_s12_d.get('penetration_pct', 0) or 0):.1f}%` / 2차 `{float(_s12_d.get('second_penetration_pct', 0) or 0):.1f}%` — {_s12_d.get('penetration_verify_note') or '검증 출처 부재로 할증 0% 차단'}. 보고서에 해당 침투율을 실측 사실로 인용하지 마십시오."
                )
            elif (float(_s12_d.get("penetration_pct", 0) or 0) > 0 or float(_s12_d.get("second_penetration_pct", 0) or 0) > 0) and not _s12_d.get("penetration_source") and _s12_st not in ("pdf_verified", "registry_verified", "cited_source", "dr_verified"):
                _notes.append(
                    "- ⚠️ **[출처 미확인 구버전 침투율 주의]**: `step1_2_bottleneck.penetration_source`가 비어 있습니다. DART/리포트 실측치로 단정하지 말고 출처 검증 또는 `--clear-scurve` 초기화를 안내하십시오."
                )
            _prov_d = _ssot_d.get("ssot_provenance") or {}
            for _b_it in _prov_d.get("blocked_unsourced") or []:
                _notes.append(
                    f"- 🚫 **[SSOT 안전 계승 차단]**: `{_b_it.get('field')}` ({_b_it.get('old_value')} ➔ {_b_it.get('new_value')}) — {_b_it.get('reason')}"
                )
            for _st_w in _prov_d.get("stale_warnings") or []:
                _notes.append(f"- ⏰ **[90일+ 장기 계승/보정 경보]**: {_st_w}")
            for _ms_w in _prov_d.get("missing_source_warnings") or []:
                _notes.append(f"- ⚠️ **[출처 미기재 추정 가정 — 실측치로 단정 금지]**: {_ms_w}")
            _ab_d = _ssot_d.get("anti_bias_audit") or {}
            for _zp in _ab_d.get("broken_zero_byte_pdfs") or []:
                _notes.append(f"- 🚨 **[손상/0바이트 PDF 감지]**: `1_Raw_Data/{_zp}` 파일이 0바이트(다운로드 실패)입니다. 재다운로드 또는 삭제하십시오.")
            _lsum = _ab_d.get("ledger_summary") or {}
            if int(_lsum.get("expired_count") or 0) > 0:
                _notes.append(
                    f"- 🧾 **[증거 원장 TTL 만료 경보]**: 만료 근거 `{_lsum['expired_count']}`건(`{', '.join((_lsum.get('expired_ids') or [])[:5])}`) — 재검증 전 밸류에이션 할증 근거 사용 금지 (`Weekly_Trend/evidence_ledger.md`)."
                )
            if _lsum.get("p2_redteam_mandatory"):
                _notes.append(
                    f"- 🚨 **[확증편향 경보 — P2 레드팀 의무 발동]**: 반대 증거 비율이 2주기 연속 `0`입니다 (`dr-prompt --corp-name {corp_name} --kind p2` 실행 필수)."
                )
            for _uw in (_ab_d.get("untested_hypotheses") or [])[:4]:
                _notes.append(f"- 🧪 **[무시험 생존 가설 주의]**: {_uw}")
            _dr_tr = _ab_d.get("dr_delta_trigger") or {}
            if _dr_tr.get("triggered"):
                _notes.append(
                    f"- 🔬 **[Deep Research 트리거 발동 (`{','.join(_dr_tr.get('recommended_kinds') or [])}` 권고)]**: {' / '.join(_dr_tr.get('reasons') or [])}"
                )
            _b_ind = _ab_d.get("blind_independence") or {}
            if _b_ind.get("independence_warning"):
                _notes.append(f"- {_b_ind.get('message')}")
            if _notes:
                vt_digest_note = "\n" + "\n".join(_notes)
        except Exception:
            pass

    if not missing_gates and p1_exists and p2_exists and p3_exists:
        s13_note = (
            ""
            if (p1_exists and "Step 1.3" in t1)
            else "- 💡 **[v5.2 업그레이드 안내]**: 기존 보고서에 `Step 1.3 (BM 핵심인자 · DOL · 선행 OP 기울기)`가 아직 미수록 상태입니다. 정기 리빌드 시 `Track A (v5.2)`로 전면 통합하고, 격주 델타는 `Track B`로 진행 가능합니다.\n"
        )
        track_verdict = (
            "⚡ **[Track B 자격 충족 — 격주 핀셋 델타 점검 가능]**\n"
            "- 기존 `3_Final_Reports/Phase1~3.md`가 모든 v5.0/v5.1/v5.2 필수 게이트 및 표준 목차(`## 1.`~`## 8.`)를 충족합니다.\n"
            + s13_note
            + "- **토큰 90% 절약 지침**: 정기 분기/사업보고서 공시나 전면 리빌드 지시가 아니라면 `Phase1~3.md` 전체를 다시 쓰지(`write_file`) 마십시오!\n"
            "- AI는 `Weekly_Trend/thesis_log.md` 및 `company_timeline.md`(필요 시 `Phase2_Story.md` / `Phase3_DCF.md` 서사 문단)만 `edit_file`로 갱신한 뒤, "
            "`python ksa_orchestrator.py build --corp-name " + corp_name + " --patch-ssot`를 실행하면 `3_Final_Reports/Phase1·Phase3`의 모든 주가·목표가·역DCF·SOP 매수가·HTML 태그가 100% 코드로 자동 패치됩니다!\n"
            + path_block
            + vt_digest_note
        )
    else:
        track_verdict = (
            f"🏛️ **[Track A 필수 — 전면 클린 리빌드 대상]** (사유: `{', '.join(missing_gates)}`)\n"
            "- 신규 분석 기업이거나 기존 보고서가 구버전(`v4.x`) 또는 필수 게이트·표준 목차가 누락된 상태입니다.\n"
            "- 상단 `[STATIC PROMPT CACHE PREFIX — PART D]`의 **Phase 1~3 고정 표준 목차(`## 1.`~`## 8.`)**와 아래 `[2] SSOT 자동 생성 테이블`, `[4] 무손실 원문 발췌본`을 바탕으로 아래 **정확한 절대 경로**에 작성한 뒤 `ksa_orchestrator.py build --corp-name " + corp_name + " --patch-ssot`를 실행하십시오.\n"
            "- **v5.3 필수 규율**: `Phase1~3.md` 최상단 제목에 `(v5.3)` 표기 + 제목 직하단 `> **분석완료일**: YYYY-MM-DD | **DART 기준 분기**: YYYY.XQ` 명기 + Phase 1 Section 4 `Step 1.3`(`[코드 자동 생성 1-D]`) 수록 + 3기준점(QoQ·YoY·TTM) & 민감도 표(`[2-E]`) & 3단 마스터 위계 + 활성 가설 3~5개 압축(상호 독립 반증지표) + Mermaid v10.9.8 규격(단독 `end` 노드 ID 금지, 특수문자/괄호 포함 라벨 큰따옴표 `id[\"텍스트\"]`) 엄수.\n"
            + path_block
            + vt_digest_note
        )

    auto_md_path = os.path.join(comp_dir, "2_Translated_DB", "auto_tables.md")
    auto_md_txt = open(auto_md_path, "r", encoding="utf-8").read() if os.path.exists(auto_md_path) else "(auto_tables.md 없음)"
    if auto_md_txt and "코드 자동 생성 2-D" in auto_md_txt:
        # Strip [코드 자동 생성 2-D] from ai_prep_digest.md so Tier-1 (Argon Medium) focuses strictly on Phase 1~3 core analysis;
        # [2-D] remains in auto_tables.md & valuation_metrics.json for 0-token --patch-ssot and separate Tier-2 (Hydrogen High) use.
        auto_md_txt = re.sub(
            r"\n*### 📌 \[코드 자동 생성 2-D\].*?(?=\n### 📌 \[|\Z)",
            "\n",
            auto_md_txt,
            flags=re.DOTALL,
        )
        auto_md_txt = re.sub(r"\n{3,}", "\n\n", auto_md_txt).strip()

    thesis_path = os.path.join(comp_dir, "Weekly_Trend", "thesis_log.md")
    thesis_txt = open(thesis_path, "r", encoding="utf-8").read() if os.path.exists(thesis_path) else "(thesis_log.md 없음)"

    timeline_path = os.path.join(comp_dir, "Weekly_Trend", "company_timeline.md")
    timeline_txt = open(timeline_path, "r", encoding="utf-8").read()[-4000:] if os.path.exists(timeline_path) else "(company_timeline.md 없음)"

    verbatim_path = os.path.join(comp_dir, "2_Translated_DB", "verbatim_extracts.md")
    verbatim_txt = open(verbatim_path, "r", encoding="utf-8").read() if os.path.exists(verbatim_path) else "(신규 PDF 발췌 없음)"

    dr_sec_path = os.path.join(comp_dir, "2_Translated_DB", "deep_research", "dr_digest_section.md")
    dr_sec_txt = (
        open(dr_sec_path, "r", encoding="utf-8").read().strip()
        if os.path.exists(dr_sec_path)
        else "(반입된 Deep Research 검증 결과 없음 — 분기 Track A 시 `dr-prompt` → Gemini 앱 Deep Research → `dr-ingest` 권장)"
    )
    ledger_md_p = os.path.join(comp_dir, "Weekly_Trend", "evidence_ledger.md")
    ledger_md_txt = open(ledger_md_p, "r", encoding="utf-8").read().strip() if os.path.exists(ledger_md_p) else "(evidence_ledger.md 없음)"
    pred_md_p = os.path.join(comp_dir, "Weekly_Trend", "predictions.md")
    pred_md_txt = open(pred_md_p, "r", encoding="utf-8").read().strip() if os.path.exists(pred_md_p) else "(predictions.md 없음)"

    static_prefix_path = os.path.join(SKILL_DIR, "static_cache_prefix.md")
    static_prefix_txt = (
        open(static_prefix_path, "r", encoding="utf-8").read().strip()
        if os.path.exists(static_prefix_path)
        else "# 🔒 [STATIC PROMPT CACHE PREFIX]"
    )

    digest_content = f"""{static_prefix_txt}

---

# 🧠 [{corp_name}] AI 원샷 통합 브리핑 문서 (`ai_prep_digest.md` — v5.4 Prompt-Cache & Anti-Bias Optimized)
> **생성 시각 (Dynamic Suffix Area)**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
> **프롬프트 캐싱 구조**: 본 문서의 최상단(`[STATIC PROMPT CACHE PREFIX]`, 4,096+ 토큰 스키마·수식 정의서)은 전 종목 100% 고정되어 반복 호출 시 입력 토큰 비용 95% 할인($2.00 ➔ $0.10/1M) 및 캐시 히트를 보장하며, 기업별 가변 데이터는 모두 본 구분선 아래(Suffix)에 배치됩니다.

---

## [1] 🚦 실행 트랙 자동 판정 (Track A vs Track B)
{track_verdict}

---

## [2] 📊 코드 확정 SSOT 마크다운 테이블 (`auto_tables.md` 원본 — 숫자 임의 수정 절대 금지)
{auto_md_txt}
{('\n---\n\n' + capex_digest_section) if capex_digest_section else ''}
---

## [3] 🎯 기존 포퍼식 6열 가설 로그 (`thesis_log.md`) & 최근 타임라인 (`company_timeline.md`)
### 3-1. `Weekly_Trend/thesis_log.md`
{thesis_txt}

### 3-2. `Weekly_Trend/company_timeline.md` (최근 기록)
{timeline_txt}

---

## [4] 📄 2-Tier 스마트 무손실 원문 발췌본 (`verbatim_extracts.md`)
{verbatim_txt}

---

## [5] 🔬 Deep Research 주장 단위 검증 요약 (`dr_claims_verified.md` · 반대 증거 ≥25% 쿼터)
{dr_sec_txt}
"""
    digest_path = os.path.join(comp_dir, "2_Translated_DB", "ai_prep_digest.md")
    with open(digest_path, "w", encoding="utf-8") as f:
        f.write(digest_content)

    # --- Always write <=44KB Memory Pack & Single-Read Compact/Blind Digests (solves 127KB read_file truncation!) ---
    mem_path = os.path.join(comp_dir, "2_Translated_DB", "ai_prep_digest_memory.md")
    mem_content = _trim_utf8_bytes(
        f"""# 🗂️ [{corp_name}] Pass 2 기존 기억·증거 원장·사전예측 대조 팩 (`ai_prep_digest_memory.md`)
> **사용 시점**: `prep --blind` 모드에서는 반드시 Pass 1 `2_Translated_DB/blind_judgment.md`(7줄 블라인드 핵심판단)를 먼저 저장한 **직후에만** 본 파일을 열람하고, Phase 2에 **`## 4. [블라인드 대조표] Pass 1 독립 판단 vs 기존 가설 차이 조정`**(유지/수정/폐기 + 근거 ID)을 작성하십시오.

## 1. 기존 6열 가설 로그 (`Weekly_Trend/thesis_log.md`)
{thesis_txt}

## 2. 증거 원장 & TTL 만료 상태 (`Weekly_Trend/evidence_ledger.md`)
{ledger_md_txt}

## 3. 사전 예측 적중률 채점표 (`Weekly_Trend/predictions.md`)
{pred_md_txt}

## 4. 최근 기업 타임라인 (`Weekly_Trend/company_timeline.md`)
{timeline_txt}
""",
        44_000,
    )
    with open(mem_path, "w", encoding="utf-8") as mf:
        mf.write(mem_content + "\n")

    # Compact single-read core (<=44,000 bytes so `read_file` loads 100% in ONE call without truncation!)
    compact_header = f"""# ⚡ [{corp_name}] 단일 `read_file` 최적화 코어 브리핑 (≤44KB 무손실 1회 로드본 — v5.4)
> **생성 시각**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | **안내**: `read_file` 1회 한도(46KB) 내 전량 로드를 보장합니다. 추가 PDF 원문은 `2_Translated_DB/verbatim_extracts.md`, 과거 가설·원장은 `2_Translated_DB/ai_prep_digest_memory.md`에 분리되어 있습니다.

## [1] 🚦 실행 트랙 판정 & 무결성 주의사항
{track_verdict}

## [2] 📊 코드 확정 SSOT 테이블 (`auto_tables.md` — 숫자 임의 변경 금지)
{auto_md_txt}
{('\n' + capex_digest_section) if capex_digest_section else ''}
## [3] 🔬 Deep Research 주장 단위 검증 요약 (S/A Verified만 밸류에이션 인용 허용 · 반대 증거 ≥25%)
{dr_sec_txt}
"""
    _compact_sec4_hdr = "\n## [4] 📄 핵심 PDF 원문 발췌 (상위·비판 검증 우선)\n"
    rem_budget = max(2_500, 43_800 - len(compact_header.encode("utf-8")) - len(_compact_sec4_hdr.encode("utf-8")))
    compact_verbatim = _trim_utf8_bytes(
        verbatim_txt,
        rem_budget,
        tail_note="\n…(추가 PDF 발췌 페이지는 `2_Translated_DB/verbatim_extracts.md` 참조)",
    )
    compact_path = os.path.join(comp_dir, "2_Translated_DB", "ai_prep_digest_compact.md")
    _compact_out = _trim_utf8_bytes(compact_header + _compact_sec4_hdr + compact_verbatim + "\n", 44_000)
    with open(compact_path, "w", encoding="utf-8") as cf:
        cf.write(_compact_out)

    if blind:
        bj_path = os.path.join(comp_dir, "2_Translated_DB", "blind_judgment.md")
        if not os.path.exists(bj_path):
            with open(bj_path, "w", encoding="utf-8") as bjf:
                bjf.write(
                    f"# 🕶️ [{corp_name}] Pass 1 블라인드 핵심 판단 (과거 thesis_log 열람 전 독립 작성)\n"
                    f"> 작성일: {datetime.now().strftime('%Y-%m-%d')}\n\n"
                    "1. 본업 이익 핵심 동력(DART 실측 기준): [Pass 1 작성란]\n"
                    "2. 현재 사이클 위치 및 선반영 판단: \n"
                    "3. 핵심 긍정 근거(등급·근거ID): \n"
                    "4. 핵심 반대/위험 근거(등급·근거ID): \n"
                    "5. 독립 핵심 가설 초안(최대 3개): \n"
                    "6. 가설 무효화 Kill-Switch 초안: \n"
                    "7. 현 주가 대비 매력도 결론(신규 진입 / 눌림목 대기 / 관망·회피): \n"
                )
        blind_header = f"""# 🕶️ [{corp_name}] Pass 1 블라인드 브리핑 (`ai_prep_digest_blind.md` — 과거 가설·결론 100% 격리)
> **확증편향 차단 프로토콜 (Track A 필수 2-Pass)**:
> 1. **Pass 1 (현재 단계)**: 과거 `thesis_log.md`나 직전 `Phase1~3.md`를 절대 먼저 읽지 말고, 아래 **순수 DART·SSOT 숫자 + 검증된 Deep Research 주장 + 원문 발췌**만 보고 `2_Translated_DB/blind_judgment.md` 7줄을 먼저 독립 작성하십시오.
> 2. **Pass 2 (대조 조정)**: `blind_judgment.md` 저장 후 `2_Translated_DB/ai_prep_digest_memory.md`를 열어 기존 가설과의 차이를 비교하고, `Phase2_Story.md`에 **`## 4. [블라인드 대조표] Pass 1 독립 판단 vs 기존 가설 차이 조정`**(`유지 / 수정 / 폐기` + 근거 ID `[S]/[A]/[B]`)을 수록하십시오.

## [1] 🚦 실행 트랙 & SSOT 감사 경보
{track_verdict}

## [2] 📊 코드 확정 SSOT 테이블 (`auto_tables.md`)
{auto_md_txt}
{('\n' + capex_digest_section) if capex_digest_section else ''}
## [3] 🔬 Deep Research 주장 단위 검증 요약 (반대 증거 ≥25%)
{dr_sec_txt}
"""
        _blind_sec4_hdr = "\n## [4] 📄 핵심 PDF 원문 발췌\n"
        b_rem = max(2_500, 43_800 - len(blind_header.encode("utf-8")) - len(_blind_sec4_hdr.encode("utf-8")))
        blind_verbatim = _trim_utf8_bytes(
            verbatim_txt,
            b_rem,
            tail_note="\n…(추가 원문은 `2_Translated_DB/verbatim_extracts.md` 참조)",
        )
        blind_path = os.path.join(comp_dir, "2_Translated_DB", "ai_prep_digest_blind.md")
        _blind_out = _trim_utf8_bytes(blind_header + _blind_sec4_hdr + blind_verbatim + "\n", 44_000)
        with open(blind_path, "w", encoding="utf-8") as bf:
            bf.write(_blind_out)
        return blind_path

    return digest_path


def extract_section_from_auto_md(auto_md, header_prefix):
    """Extracts a specific `### 📌 [코드 자동 생성 ...]` block from auto_tables.md."""
    pattern = rf"(### 📌 \[{re.escape(header_prefix)}\].*?)(?=\n### 📌 \[|\Z)"
    m = re.search(pattern, auto_md, flags=re.DOTALL)
    return m.group(1).strip() if m else None


_AI_DRIVER_PLACEHOLDER_RE = re.compile(r"\[AI(?:가|\s*작성)[^\]]*\]")


def _extract_scenario_key(cell0):
    low = (cell0 or "").lower()
    if "bull" in low:
        return "bull"
    if "base" in low:
        return "base"
    if "bear" in low:
        return "bear"
    if "tp1" in low:
        return "tp1"
    return None


def _split_md_row(line):
    s = line.strip()
    if not (s.startswith("|") and s.endswith("|")):
        return None
    return [c.strip() for c in re.split(r"(?<!\\)\|", s[1:-1])]


def _is_custom_driver_cell(cell):
    s = (cell or "").strip()
    if not s:
        return False
    if _AI_DRIVER_PLACEHOLDER_RE.search(s):
        return False
    if re.match(r"^(?:전방\s*(?:호황|둔화)/)?가동률\s*(?:상단|하락)\s*서술$", s):
        return False
    if re.match(r"^컨센서스/본업\s*유지\s*서술$", s):
        return False
    return True


def _merge_auto2_section(existing_blk, new_blk):
    """
    Preserves AI-authored Column 3 (`핵심 드라이버 가정`) for Bull/Base/Bear
    (and any custom trailing narrative bullets below the table) when patching
    `[코드 자동 생성 2]`, while refreshing all SSOT numeric columns and notes.
    """
    preserved_drivers = {}
    existing_lines = existing_blk.splitlines()
    table_started = False
    table_ended = False
    trailing_custom_lines = []

    for ln in existing_lines[1:]:
        s = ln.strip()
        if s.startswith("|"):
            table_started = True
            cells = _split_md_row(ln)
            if cells and len(cells) >= 6:
                key = _extract_scenario_key(cells[0])
                if key in ("bull", "base", "bear") and _is_custom_driver_cell(cells[2]):
                    preserved_drivers[key] = cells[2]
        else:
            if table_started:
                table_ended = True
            if table_ended:
                if s.startswith("> **🧱"):
                    continue
                trailing_custom_lines.append(ln)

    out_lines = []
    for ln in new_blk.splitlines():
        if ln.strip().startswith("|"):
            cells = _split_md_row(ln)
            if cells and len(cells) >= 6:
                key = _extract_scenario_key(cells[0])
                if key in preserved_drivers:
                    cells[2] = preserved_drivers[key]
                    ln = "| " + " | ".join(cells) + " |"
        out_lines.append(ln)

    while trailing_custom_lines and not trailing_custom_lines[0].strip():
        trailing_custom_lines.pop(0)
    while trailing_custom_lines and not trailing_custom_lines[-1].strip():
        trailing_custom_lines.pop()

    merged = "\n".join(out_lines).rstrip()
    if trailing_custom_lines:
        merged += "\n\n" + "\n".join(trailing_custom_lines)
    return merged


def _replace_auto_section(text, hdr, new_blk):
    """Replaces either `## 📌 [hdr]` or `### 📌 [hdr]` sections cleanly while preserving heading level and AI-authored scenario drivers."""
    pat = rf"(?P<hashes>#{{2,3}})\s*📌\s*\[{re.escape(hdr)}\].*?(?=\n#{{1,3}}\s|\n---|\Z)"

    def _repl(m):
        hashes = m.group("hashes")
        target_blk = new_blk.strip()
        if hdr == "코드 자동 생성 2":
            target_blk = _merge_auto2_section(m.group(0), target_blk)
        blk_body = re.sub(r"^#{2,3}\s+", f"{hashes} ", target_blk, count=1)
        return blk_body + "\n"

    return re.sub(pat, _repl, text, count=1, flags=re.DOTALL)


_ANCHOR_DECL_LINE_RE = re.compile(
    r"(?:(?:파이프라인\s*SSOT\s*)?단일\s*기준\s*주가|Single\s*Price\s*Anchor|단일\s*기준가|Anchor\s*Price)"
    r"(?:\s*\([^)\n0-9]*\))?"
    r"(?:[*\]`\s])*[:：(]\s*(?:[*`'\"]|\s)*(?P<num>[\d,]+)원"
)
_ANCHOR_TABLE_ROW_RE = re.compile(
    r"^\s*\|\s*(?:[*`'\"]|\s)*(?:단일\s*기준\s*주가|Anchor\s*Price)[^|\n]*\|\s*(?:[*`'\"]|\s)*(?P<num>[\d,]+)원"
)


def _sync_anchor_declarations_and_refs(text, curr_anchor, extra_stale=None):
    """
    Updates explicit `단일 기준 주가` / `Anchor Price` declaration lines in any Phase 1~3 report
    to `curr_anchor` even when prev_valuation_metrics.json was overwritten, and updates stale
    anchor-price occurrences outside historical pre-2026 timeline table rows.
    """
    curr_anchor = int(round(float(curr_anchor)))
    curr_str = f"{curr_anchor:,}원"
    stale_vals = set(int(round(float(x))) for x in (extra_stale or []) if x)
    stale_vals.discard(curr_anchor)

    lines = text.splitlines(keepends=True)
    out_lines = []
    for ln in lines:
        m = _ANCHOR_DECL_LINE_RE.search(ln) or _ANCHOR_TABLE_ROW_RE.search(ln)
        if m:
            try:
                found_val = int(m.group("num").replace(",", ""))
            except ValueError:
                found_val = None
            if found_val and found_val != curr_anchor:
                # Only treat plausible share-price declarations (within 0.25x..4x of curr_anchor)
                if 0.25 * curr_anchor <= found_val <= 4.0 * curr_anchor:
                    stale_vals.add(found_val)
                    ln = ln[: m.start("num")] + f"{curr_anchor:,}" + ln[m.end("num") :]
        out_lines.append(ln)

    patched = "".join(out_lines)
    if stale_vals:
        final_lines = []
        for ln in patched.splitlines(keepends=True):
            stripped = ln.lstrip()
            is_hist_row = (
                stripped.startswith("|")
                and bool(re.search(r"20(?:1\d|2[0-5])", stripped))
                and "2026" not in stripped
            )
            if not is_hist_row:
                for sv in sorted(stale_vals, reverse=True):
                    old_pat = rf"(?<!\d){re.escape(f'{sv:,}')}원"
                    ln = re.sub(old_pat, curr_str, ln)
            final_lines.append(ln)
        patched = "".join(final_lines)
    return patched


def _sync_analysis_completion_date(text, analysis_date):
    """
    Ensures Phase 1~3 reports explicitly display `> **분석완료일**: YYYY-MM-DD`
    right below the top H1 title (converting legacy `작성 기준일` / `분석 기준일` if present).
    """
    if not analysis_date:
        return text
    lines = text.splitlines(keepends=True)
    header_limit = min(len(lines), 30)
    first_h2 = next((i for i, ln in enumerate(lines[:header_limit]) if ln.lstrip().startswith("## ")), header_limit)
    scan_end = max(first_h2, min(len(lines), 12))

    comp_re = re.compile(r"(분석\s*완료일)(\s*[*`]*\s*[:：]\s*[*`]*\s*)(\d{4}[-.]\d{2}[-.]\d{2})")
    for i in range(scan_end):
        ln = lines[i]
        m = comp_re.search(ln)
        if m:
            lines[i] = ln[: m.start(1)] + "분석완료일" + m.group(2) + analysis_date + ln[m.end(3) :]
            return "".join(lines)

    legacy_re = re.compile(r"(작성\s*기준일|분석\s*기준일|보고서\s*기준일)(\s*[*`]*\s*[:：]\s*[*`]*\s*)(\d{4}[-.]\d{2}[-.]\d{2})")
    for i in range(scan_end):
        ln = lines[i]
        if ln.lstrip().startswith("|"):
            continue
        m = legacy_re.search(ln)
        if m:
            lines[i] = ln[: m.start(1)] + "분석완료일" + m.group(2) + analysis_date + ln[m.end(3) :]
            return "".join(lines)

    badge = f"> **분석완료일**: {analysis_date}\n"
    for i, ln in enumerate(lines[:scan_end]):
        if ln.lstrip().startswith("# "):
            nxt_is_blank = (i + 1 < len(lines) and lines[i + 1].strip() == "")
            insert_block = ("\n" + badge) if nxt_is_blank else ("\n" + badge + "\n")
            lines.insert(i + 1, insert_block)
            return "".join(lines)

    return badge + "\n" + text


def patch_ssot_into_reports(comp_dir):
    """
    Deterministically patches SSOT tables, canonical HTML calculator tags, and updated price/SOP numbers
    into Phase1_Report.md, Phase2_Story.md, and Phase3_DCF.md so Track B updates and SSOT sync
    require ZERO manual number editing by the LLM.
    """
    ssot_path = os.path.join(comp_dir, "2_Translated_DB", "valuation_metrics.json")
    prev_path = os.path.join(comp_dir, "2_Translated_DB", "prev_valuation_metrics.json")
    auto_md_path = os.path.join(comp_dir, "2_Translated_DB", "auto_tables.md")

    if not os.path.exists(ssot_path) or not os.path.exists(auto_md_path):
        return

    with open(ssot_path, "r", encoding="utf-8") as f:
        curr_ssot = json.load(f)
    with open(auto_md_path, "r", encoding="utf-8") as f:
        auto_md = f.read()

    prev_ssot = {}
    if os.path.exists(prev_path):
        try:
            with open(prev_path, "r", encoding="utf-8") as f:
                prev_ssot = json.load(f)
        except Exception:
            prev_ssot = {}

    curr_anchor = curr_ssot.get("anchor_price")
    c_tag = curr_ssot.get("canonical_html_tag", "")
    raw_gen = str(curr_ssot.get("generated_at") or "").strip()[:10]
    analysis_date = raw_gen if re.match(r"^\d{4}-\d{2}-\d{2}$", raw_gen) else datetime.now().strftime("%Y-%m-%d")

    # Build numeric replacement pairs (old formatted -> new formatted) if prev_ssot exists
    num_replacements = []
    sop_line_replacement = None
    extra_stale_anchors = []
    if prev_ssot:
        old_p = prev_ssot.get("anchor_price")
        new_p = curr_ssot.get("anchor_price")
        old_s3 = prev_ssot.get("section3", {}) or {}
        new_s3 = curr_ssot.get("section3", {}) or {}
        old_s4 = prev_ssot.get("section4", {}) or {}
        new_s4 = curr_ssot.get("section4", {}) or {}

        # Prevent collision when old_s4['buy2'] == old_p by replacing compound SOP summary strings first
        if old_s4.get("buy1") and old_s4.get("buy2") and old_s4.get("buy3"):
            old_ladder = f"1차 {int(old_s4['buy1']):,}원 / 2차 {int(old_s4['buy2']):,}원 / 3차 {int(old_s4['buy3']):,}원"
            new_ladder = f"1차 {int(new_s4.get('buy1', 0)):,}원 / 2차 {int(new_s4.get('buy2', 0)):,}원 / 3차 {int(new_s4.get('buy3', 0)):,}원"
            if old_ladder != new_ladder:
                sop_line_replacement = (old_ladder, new_ladder)

        for k in ("buy1", "buy2", "buy3", "avg_buy_price", "init_stop_pin", "breakout_trail_pin"):
            ov, nv = old_s4.get(k), new_s4.get(k)
            if ov and nv and ov != nv and ov != old_p:
                num_replacements.append((f"{int(ov):,}원", f"{int(nv):,}원"))

        for k in ("bear_auto", "base_auto", "bull_auto", "base_auto_a", "bull_auto_a", "tp1_price", "tp1_price_a"):
            ov, nv = old_s3.get(k), new_s3.get(k)
            if ov and nv and ov != nv and ov != old_p:
                num_replacements.append((f"{int(ov):,}원", f"{int(nv):,}원"))

        if old_p and new_p and old_p != new_p:
            extra_stale_anchors.append(old_p)

    rpt_dir = os.path.join(comp_dir, "3_Final_Reports")
    all_auto_headers = (
        "코드 자동 생성 1",
        "코드 자동 생성 1-B",
        "코드 자동 생성 1-C",
        "코드 자동 생성 1-D",
        "코드 자동 생성 1-D-B",
        "코드 자동 생성 2",
        "코드 자동 생성 2-E",
        "코드 자동 생성 2-B",
        "코드 자동 생성 2-C",
        "코드 자동 생성 2-D",
    )

    for fname in ("Phase1_Report.md", "Phase2_Story.md", "Phase3_DCF.md"):
        fpath = os.path.join(rpt_dir, fname)
        if not os.path.exists(fpath):
            continue
        with open(fpath, "r", encoding="utf-8") as f:
            txt = f.read()
        orig_txt = txt

        for hdr in all_auto_headers:
            new_blk = extract_section_from_auto_md(auto_md, hdr)
            if new_blk:
                txt = _replace_auto_section(txt, hdr, new_blk)

        if c_tag:
            txt = re.sub(
                r'<div\s+id="dcf-calculator-root"[^>]*>\s*</div>',
                c_tag,
                txt,
                flags=re.DOTALL,
            )

        if fname == "Phase3_DCF.md" and sop_line_replacement:
            txt = txt.replace(sop_line_replacement[0], sop_line_replacement[1])
        for old_str, new_str in num_replacements:
            txt = txt.replace(old_str, new_str)

        if curr_anchor:
            txt = _sync_anchor_declarations_and_refs(
                txt, curr_anchor, extra_stale=extra_stale_anchors
            )
        txt = _sync_analysis_completion_date(txt, analysis_date)

        if fname == "Phase1_Report.md":
            capex_on_now = bool((curr_ssot.get("step1_3_capex_cycle") or {}).get("semi_capex_enabled"))
            capex_blk = extract_section_from_auto_md(auto_md, "코드 자동 생성 1-D-B")
            if capex_on_now and capex_blk and "[코드 자동 생성 1-D-B]" not in txt and "[코드 자동 생성 1-D]" in txt:
                m_1d_end = re.search(
                    r"(?P<blk>#{2,3}\s*📌\s*\[코드 자동 생성 1-D\].*?)(?=\n#{1,3}\s|\n---|\Z)",
                    txt,
                    flags=re.DOTALL,
                )
                if m_1d_end:
                    ins_pos = m_1d_end.end("blk")
                    txt = txt[:ins_pos].rstrip() + "\n\n" + capex_blk + "\n\n" + txt[ins_pos:].lstrip()
            elif (not capex_on_now) and "[코드 자동 생성 1-D-B]" in txt:
                txt = re.sub(
                    r"\n*#{2,3}\s*📌\s*\[코드 자동 생성 1-D-B\].*?(?=\n#{1,3}\s|\n---|\Z)",
                    "\n",
                    txt,
                    count=1,
                    flags=re.DOTALL,
                )

        if fname == "Phase3_DCF.md":
            # Ensure [코드 자동 생성 2-E] Sensitivity table is injected right after [코드 자동 생성 2] if missing
            sens_blk = extract_section_from_auto_md(auto_md, "코드 자동 생성 2-E")
            if sens_blk and "[코드 자동 생성 2-E]" not in txt and "[코드 자동 생성 2]" in txt:
                m_a2_end = re.search(
                    r"(?P<blk>#{2,3}\s*📌\s*\[코드 자동 생성 2\].*?)(?=\n#{1,3}\s|\n---|\Z)",
                    txt,
                    flags=re.DOTALL,
                )
                if m_a2_end:
                    ins_pos = m_a2_end.end("blk")
                    txt = txt[:ins_pos].rstrip() + "\n\n" + sens_blk + "\n\n" + txt[ins_pos:].lstrip()

            # Ensure optional [코드 자동 생성 2-D] Reference 3-Factor table is injected above calculator tag if missing
            pe_blk = extract_section_from_auto_md(auto_md, "코드 자동 생성 2-D")
            if pe_blk and "[코드 자동 생성 2-D]" not in txt:
                anchor_marker = "### 📌 [코드 자동 생성 3]"
                if anchor_marker in txt:
                    txt = txt.replace(anchor_marker, pe_blk + "\n\n---\n\n" + anchor_marker, 1)
                elif c_tag and c_tag in txt:
                    txt = txt.replace(c_tag, pe_blk + "\n\n" + c_tag, 1)
            # Ensure all probe numbers from validate_report.py exist in Phase 3
            s3 = curr_ssot.get("section3", {}) or {}
            s4 = curr_ssot.get("section4", {}) or {}
            probes = [
                curr_ssot.get("anchor_price"),
                s4.get("buy1"),
                s4.get("buy2"),
                s4.get("buy3"),
                s4.get("init_stop_pin"),
                s3.get("base_auto_a"),
                s3.get("tp1_price"),
            ]
            missing_probes = [
                v for v in probes
                if v and (f"{int(round(v)):,}" not in txt and str(int(round(v))) not in txt)
            ]
            if missing_probes:
                sop_blk = extract_section_from_auto_md(auto_md, "코드 자동 생성 2-B")
                if sop_blk and "[코드 자동 생성 2-B]" not in txt and c_tag in txt:
                    txt = txt.replace(c_tag, sop_blk + "\n\n" + c_tag)

        if txt != orig_txt:
            with open(fpath, "w", encoding="utf-8") as f:
                f.write(txt)
            print(f"  [Auto-Patch] {fname} SSOT 수치 및 테이블 자동 동기화 완료.")


def cmd_build(args):
    comp_dir = get_company_dir(args.corp_name)
    if not os.path.exists(comp_dir):
        print(f"[Error] 기업 폴더가 존재하지 않습니다: {comp_dir}")
        return 1

    if args.patch_ssot:
        patch_ssot_into_reports(comp_dir)

    rpt_dir = os.path.join(comp_dir, "3_Final_Reports")
    ssot_path = os.path.join(comp_dir, "2_Translated_DB", "valuation_metrics.json")
    gen_html_script = os.path.join(SKILL_DIR, "generate_html.py")

    for name in ("Phase1_Report", "Phase2_Story", "Phase3_DCF"):
        md_p = os.path.join(rpt_dir, f"{name}.md")
        html_p = os.path.join(rpt_dir, f"{name}.html")
        if os.path.exists(md_p):
            cmd = [sys.executable, gen_html_script, md_p, html_p]
            if os.path.exists(ssot_path):
                cmd.append(ssot_path)
            subprocess.run(cmd, check=False)

    print("\n======================================================================")
    print(f"🔍 [{args.corp_name}] 파이프라인 무결성 최종 검증 (validate_report.py)")
    print("======================================================================")
    res = validate_company(comp_dir)
    print_validation(res)
    return 1 if res.errors else 0


def cmd_init(args):
    comp_dir = ensure_company_structure(args.corp_name, args.code)
    print(f"✅ [{args.corp_name}] 4대 표준 폴더 및 6열 포퍼식 가설 로그 초기화 완료: {comp_dir}")
    if args.code:
        print(f"   종목코드({args.code})가 감지되어 초기 SSOT 백테스트(prep)를 자동 실행합니다...")
        args.years = 10
        args.sector_type = "A"
        args.rerating_date = None
        args.base_target = None
        args.bull_target = None
        args.dart_exposure = None
        args.forward_eps = None
        args.forward_eps_g = None
        args.forward_eps_source = None
        args.expected_dps = None
        args.non_op_assets = None
        args.net_debt = None
        args.distb_shares = 0
        args.total_shares = 0
        args.fcf = None
        args.norm_fcf = None
        args.mid_cycle_fcf = None
        args.lead_kpi_gate = None
        args.s_curve_phase2 = False
        args.early_ignition = False
        args.no_early_ignition = False
        args.no_s_curve = False
        args.penetration_pct = None
        args.second_penetration_pct = None
        args.penetration_source = None
        args.bottleneck_grade = None
        args.bottleneck_months = None
        args.bottleneck_source = None
        args.clear_scurve = False
        args.clear_forward_eps = False
        args.fresh_assumptions = False
        args.capa_util_pct = None
        args.payout_ratio = None
        args.tsr_pct = None
        args.buyback_cliff = False
        args.mezzanine_eok = None
        args.mezzanine_pct = None
        args.related_party_eok = None
        args.listed_parent_sales = False
        args.governance_discount = None
        args.gov_note = None
        args.anchor_price = None
        args.shortage_easing = False
        args.slope_decel = False
        args.policy_headwind = False
        args.clear_sell_signals = False
        args.bm_core_driver = None
        args.fixed_cost_ratio = None
        args.var_cost_ratio = None
        args.prev_var_cost_ratio = None
        args.util_trend = None
        args.var_cost_trend = None
        args.op_slope = None
        args.slope_evidence = None
        args.capa_expand = False
        args.no_capa_expand = False
        args.asp_up = False
        args.no_asp_up = False
        args.clear_bm_slope = False
        args.value_trap = False
        args.no_value_trap = False
        args.clear_value_trap = False
        args.semi_capex = False
        args.fab_stage = None
        args.capex_cycle_phase = None
        args.capex_evidence = None
        args.capex_report_path = None
        args.clear_capex_cycle = False
        args.wacc = 0.09
        args.terminal = 0.02
        args.skip_pdf = True
        args.pdf_dirs = None
        args.include_raw_pdfs = False
        args.primary_keywords = None
        args.keywords = None
        args.max_pages = 15
        args.blind = False
        cmd_prep(args)
    return 0


def cmd_dr_prompt(args):
    comp_dir = ensure_company_structure(args.corp_name, args.code)
    dirs = dr_dirs(comp_dir)
    kinds = [k.strip().lower() for k in (args.kind or "p1").split(",") if k.strip()]
    invalid = [k for k in kinds if k not in PROMPT_KINDS]
    if invalid:
        print(f"[Error] 지원하지 않는 프롬프트 종류: {invalid} (허용: {', '.join(PROMPT_KINDS)})")
        return 1

    today_tag = datetime.now().strftime("%Y%m%d")
    has_lint_error = False
    saved_files = []
    first_nlm_query = ""
    for kd in kinds:
        try:
            res = dr_build_prompt(
                corp_name=args.corp_name,
                comp_dir=comp_dir,
                kind=kd,
                archetype=args.archetype,
                extra_modules=args.extra_modules,
                focus=args.focus or "",
                since=args.since,
                refresh_facts=args.refresh_facts,
            )
        except ValueError as exc:
            print(f"[Error] {kd.upper()} 생성 실패: {exc}")
            return 1

        lint = res["lint"]
        out_p = os.path.join(dirs["prompts"], f"{today_tag}_{kd.upper()}.md")
        with open(out_p, "w", encoding="utf-8") as f:
            f.write(res["prompt"])
        saved_files.append((kd.upper(), out_p, res["modules"], lint))
        if not first_nlm_query:
            first_nlm_query = res.get("notebooklm_deep_query", "")
        if lint.get("errors"):
            has_lint_error = True

    print("\n======================================================================")
    print(f"🔬 [{args.corp_name}] 기업 맞춤형 Deep Research 의뢰서 생성 완료 (추가비용 0원)")
    print("======================================================================")
    for kd_u, fp, mods, lint in saved_files:
        print(f"  • [{kd_u}] 모듈={','.join(mods) or '미정'} ➔ {fp}")
        for w in lint.get("warnings") or []:
            print(f"     ⚠️ {w}")
        for e in lint.get("errors") or []:
            print(f"     ❌ LINT ERROR: {e}")
    if first_nlm_query:
        print(f"\n  • [NotebookLM `mode=\"deep\"` 0원 출처검증 쿼리]:\n    {first_nlm_query}")
    print("\n" + USAGE_GUIDE.format(inbox=dirs["inbox"], KIND=kinds[0].upper(), DATE=today_tag, corp=args.corp_name))
    print("======================================================================\n")
    if has_lint_error and getattr(args, "strict_lint", False):
        return 1
    return 0


def cmd_dr_ingest(args):
    comp_dir = get_company_dir(args.corp_name)
    if not os.path.exists(comp_dir):
        print(f"[Error] 기업 폴더가 존재하지 않습니다: {comp_dir}")
        return 1
    ssot_p = os.path.join(comp_dir, "2_Translated_DB", "valuation_metrics.json")
    ssot = json.load(open(ssot_p, "r", encoding="utf-8")) if os.path.exists(ssot_p) else {"corp_name": args.corp_name}
    res = dr_ingest_company(comp_dir, args.corp_name, ssot, offline=args.offline, files=args.files)
    claims = res.get("claims") or []
    cnt = {v: sum(1 for c in claims if c.get("verdict") == v) for v in ("Verified", "Partial", "Unverified", "Contradicted")}
    print("\n======================================================================")
    print(f"🧪 [{args.corp_name}] Deep Research 주장 단위 검증 & 증거 원장 동기화 완료")
    print("======================================================================")
    print(f"  • 반입 파일 수: {len(res.get('files') or [])}개 | 총 추출 주장: {len(claims)}건 | 반대 증거: {len(res.get('counter_evidence') or [])}건")
    print(f"  • 검증 판정  : ✅ Verified {cnt['Verified']} · 🟡 Partial {cnt['Partial']} · ⛔ Unverified {cnt['Unverified']} · ❌ Contradicted {cnt['Contradicted']}")
    lsum = res.get("ledger_summary") or {}
    if lsum:
        print(f"  • 증거 원장  : 활성 {lsum.get('active_entries', 0)}건 / 만료 {lsum.get('expired_count', 0)}건 / 반대÷지지 비대칭지수 {lsum.get('asymmetry_ratio', 0.0):.2f}")
    print(f"  • 상세 보고서: {os.path.join(comp_dir, '2_Translated_DB', 'deep_research', 'dr_claims_verified.md')}")
    print(f"  • 증거 원장  : {os.path.join(comp_dir, 'Weekly_Trend', 'evidence_ledger.md')}")
    print("======================================================================\n")
    return 0


def cmd_predict(args):
    comp_dir = ensure_company_structure(args.corp_name, None)
    ssot_p = os.path.join(comp_dir, "2_Translated_DB", "valuation_metrics.json")
    ssot = json.load(open(ssot_p, "r", encoding="utf-8")) if os.path.exists(ssot_p) else {"corp_name": args.corp_name}
    data = register_or_score_predictions(
        comp_dir=comp_dir,
        corp_name=args.corp_name,
        ssot=ssot,
        explicit_quarter=args.quarter,
        pred_rev_base=args.rev_base,
        pred_op_base=args.op_base,
        pred_op_bear=args.op_bear,
        auto_draft=True,
    )
    stats = data.get("stats") or {}
    print(
        f"✅ [{args.corp_name}] 실적 사전 예측 등록·채점 완료 "
        f"(등록 {stats.get('total_registered', 0)}건 / 채점 {stats.get('scored', 0)}건 / 적중률 {stats.get('hit_rate_pct') if stats.get('hit_rate_pct') is not None else '미채점'}): "
        f"{os.path.join(comp_dir, 'Weekly_Trend', 'predictions.md')}"
    )
    return 0


def cmd_set_models(args):
    cfg = update_model_config(tier1_name=args.tier1, tier2_name=args.tier2)
    t1 = cfg["tier1_model"]["name"]
    t2 = cfg["tier2_model"]["name"]
    print(f"✅ 모델 설정 업데이트 완료 (model_config.json):")
    print(f"   • 1순위 최상위 모델 (Tier-1): {t1}")
    print(f"   • 2순위 고속 모델   (Tier-2): {t2}")

    conv_script = os.path.join(WORKSPACE_DIR, "convert_guide.py")
    if os.path.exists(conv_script):
        subprocess.run([sys.executable, conv_script], check=False)
    return 0


def main():
    parser = argparse.ArgumentParser(
        description="Unified One-Shot Orchestrator for Korean Stock Analyzer v5.3.1"
    )
    sub = parser.add_subparsers(dest="subcmd", required=True)

    # 1) init
    p_init = sub.add_parser("init", help="Initialize 4 standard folders and logs for a new company")
    p_init.add_argument("--corp-name", required=True, help="Company name (e.g. 삼양식품)")
    p_init.add_argument("--code", default=None, help="Optional 6-digit stock code (e.g. 003230)")

    # 2) prep
    p_prep = sub.add_parser("prep", help="One-shot SSOT backtest + Reverse DCF + 2-Tier PDF verbatim + ai_prep_digest.md")
    p_prep.add_argument("--corp-name", required=True, help="Company name (e.g. 티씨케이)")
    p_prep.add_argument("--code", default=None, help="6-digit stock code (auto-inherited if valuation_metrics.json exists)")
    p_prep.add_argument("--years", type=int, default=10)
    p_prep.add_argument("--sector-type", default=None, help="A, B, B2(Test), C, D, E(Financial), or F(Pharma/Bio)")
    p_prep.add_argument("--blind", action="store_true", help="Blind 2-Pass mode: exclude past thesis_log/timeline from Pass 1 digest (`ai_prep_digest_blind.md`)")
    p_prep.add_argument("--rerating-date", default=None)
    p_prep.add_argument("--base-target", type=float, default=None)
    p_prep.add_argument("--bull-target", type=float, default=None)
    p_prep.add_argument("--dart-exposure", type=float, default=None)
    p_prep.add_argument("--forward-eps", type=float, default=None)
    p_prep.add_argument("--forward-eps-g", type=float, default=None)
    p_prep.add_argument("--forward-eps-source", type=str, default=None, help="Source citation for forward EPS (e.g. 'FnGuide 컨센서스 26.12.03')")
    p_prep.add_argument("--clear-forward-eps", action="store_true", help="Clear inherited forward_eps / forward_eps_g / forward_eps_source")
    p_prep.add_argument("--expected-dps", type=float, default=None)
    p_prep.add_argument("--non-op-assets", type=float, default=None)
    p_prep.add_argument("--net-debt", type=float, default=None)
    p_prep.add_argument("--distb-shares", type=int, default=0)
    p_prep.add_argument("--total-shares", type=int, default=0)
    p_prep.add_argument("--fcf", type=float, default=None)
    p_prep.add_argument("--norm-fcf", type=float, default=None)
    p_prep.add_argument("--mid-cycle-fcf", type=float, default=None, help="Mid-Cycle 5Y normalized FCF (억 원) for cyclical peak check")
    p_prep.add_argument("--lead-kpi-gate", type=str, default=None, help="Tier-1 leading KPI Kill-Switch & Buy-ladder fundamental gate")
    p_prep.add_argument("--s-curve-phase2", action="store_true")
    p_prep.add_argument("--early-ignition", action="store_true")
    p_prep.add_argument("--no-early-ignition", action="store_true", help="Disable previously inherited early_ignition flag")
    p_prep.add_argument("--no-s-curve", action="store_true")
    p_prep.add_argument("--penetration-pct", type=float, default=None, help="1st S-Curve penetration %% (requires --penetration-source for boost)")
    p_prep.add_argument("--second-penetration-pct", type=float, default=None, help="2nd S-Curve penetration %% (requires --penetration-source for boost)")
    p_prep.add_argument("--penetration-source", type=str, default=None, help="Mandatory source citation for penetration_pct (e.g. 'Yole 2026 p.14')")
    p_prep.add_argument("--bottleneck-grade", default=None)
    p_prep.add_argument("--bottleneck-months", type=int, default=None)
    p_prep.add_argument("--bottleneck-source", type=str, default=None, help="Source citation for bottleneck grade & lead time")
    p_prep.add_argument("--clear-scurve", action="store_true", help="Clear inherited penetration / S-Curve / bottleneck assumptions")
    p_prep.add_argument("--fresh-assumptions", action="store_true", help="Keep Tier A DART financial SSOT only; reset all Tier B/C subjective assumptions")
    p_prep.add_argument("--capa-util-pct", type=float, default=None)
    p_prep.add_argument("--payout-ratio", type=float, default=None)
    p_prep.add_argument("--tsr-pct", type=float, default=None)
    p_prep.add_argument("--buyback-cliff", action="store_true")
    p_prep.add_argument("--mezzanine-eok", type=float, default=None)
    p_prep.add_argument("--mezzanine-pct", type=float, default=None)
    p_prep.add_argument("--related-party-eok", type=float, default=None)
    p_prep.add_argument("--listed-parent-sales", action="store_true")
    p_prep.add_argument("--governance-discount", type=float, default=None)
    p_prep.add_argument("--gov-note", type=str, default=None)
    p_prep.add_argument("--anchor-price", type=float, default=None)
    p_prep.add_argument("--shortage-easing", action="store_true", help="S-Curve 매도·디레이팅 ①: 쇼티지 해소 / 리드타임 축소 / 경쟁사 진입 팩트")
    p_prep.add_argument("--slope-decel", action="store_true", help="S-Curve 매도·디레이팅 ②: 침투율·실적 성장 기울기 둔화 (2차 도함수 음전환)")
    p_prep.add_argument("--policy-headwind", action="store_true", help="S-Curve 매도·디레이팅 ③: 정책·보조금 축소 / 관세·규제 역풍 확정")
    p_prep.add_argument("--clear-sell-signals", action="store_true", help="기존 저장된 S-Curve 매도·디레이팅 시그널 플래그 초기화")
    p_prep.add_argument("--bm-core-driver", type=str, default=None, help="Step 1.3: 비즈니스 구조 연계 영업이익 #1~2 핵심인자 서술")
    p_prep.add_argument("--fixed-cost-ratio", type=float, default=None, help="Step 1.3: DART 비용의 성격별 분류 기준 매출 대비 고정비율(%%)")
    p_prep.add_argument("--var-cost-ratio", type=float, default=None, help="Step 1.3: DART 비용의 성격별 분류 기준 매출 대비 변동비율(%%)")
    p_prep.add_argument("--prev-var-cost-ratio", type=float, default=None, help="Step 1.3: 전기/직전연간 매출 대비 변동비율(%%) — 변동비 방향 불일치 자동 검사")
    p_prep.add_argument("--util-trend", type=str, default=None, help="Step 1.3: 가동률·수주·트래픽 핵심 볼륨 추세 (up | flat | down)")
    p_prep.add_argument("--var-cost-trend", type=str, default=None, help="Step 1.3: 변동비 성격 비용 비율 추세 (down=마진개선 | flat | up=원가압박)")
    p_prep.add_argument("--op-slope", type=str, default=None, help="Step 1.3: 선행 영업이익 기울기 전망 등급 (strong_accel | accel | neutral | decel | contraction)")
    p_prep.add_argument("--slope-evidence", type=str, default=None, help="Step 1.3: 근거 신뢰도 등급 (high | medium | low)")
    p_prep.add_argument("--capa-expand", action="store_true", help="Step 1.3: 확정 신규 Capa 증설 보유 (가동률 92%% 천장 가드 해제)")
    p_prep.add_argument("--no-capa-expand", action="store_true", help="Step 1.3: 기존 계승된 capa_expand 플래그 해제")
    p_prep.add_argument("--asp-up", action="store_true", help="Step 1.3: 확정 ASP 인상 / 고마진 믹스 전환 보유 (가동률 92%% 천장 가드 해제)")
    p_prep.add_argument("--no-asp-up", action="store_true", help="Step 1.3: 기존 계승된 asp_up 플래그 해제")
    p_prep.add_argument("--clear-bm-slope", action="store_true", help="기존 저장된 Step 1.3 BM 핵심인자·기울기 오버라이드 초기화")
    p_prep.add_argument("--value-trap", action="store_true", help="사용자 확정: 구조적 가치함정(유형 B) — B안·A안·SOP 모두 보수적 잠금")
    p_prep.add_argument("--no-value-trap", action="store_true", help="사용자 확정: 가치함정 아님(유형 A-2/A) — B안·A안·SOP 모두 5년 사이클 정상화")
    p_prep.add_argument("--clear-value-trap", action="store_true", help="기존 저장된 가치함정 수동 확정 초기화 (A/B안 자동 분리 판독으로 복귀)")
    p_prep.add_argument("--semi-capex", action="store_true", help="[반도체 섹터 전용 · 명시적 옵트인] 팹건설 6단계 CAPEX 사이클 연동 활성화 (기본값 OFF)")
    p_prep.add_argument("--fab-stage", type=str, default=None, help="[반도체 전용] 팹 공정 Stage 직접 지정 (예: Stage 2; 미입력 시 마스터보고서 자동 파싱)")
    p_prep.add_argument("--capex-cycle-phase", type=str, default=None, help="[반도체 전용] CAPEX 국면 (expand | pre_expand | neutral | decel | peak_warn, 기본 neutral)")
    p_prep.add_argument("--capex-evidence", type=str, default=None, help="[반도체 전용] expand/pre_expand 할증 필수 DART 실측·Stage별 초선행 1차 프록시 출처")
    p_prep.add_argument("--capex-report-path", type=str, default=None, help="[반도체 전용] 팹건설 마스터보고서(.html/.md) 직접 경로 오버라이드")
    p_prep.add_argument("--clear-capex-cycle", action="store_true", help="[반도체 전용] 팹건설 CAPEX 사이클 모듈 완전 비활성화 및 SSOT 초기화")
    p_prep.add_argument("--wacc", type=float, default=0.09)
    p_prep.add_argument("--terminal", type=float, default=0.02)
    p_prep.add_argument("--skip-pdf", action="store_true", help="Skip PDF scanning")
    p_prep.add_argument("--pdf-dirs", nargs="+", default=None, help="Explicit PDF folders/files to scan")
    p_prep.add_argument("--include-raw-pdfs", action="store_true", help="Also scan 1_Raw_Data PDFs")
    p_prep.add_argument("--primary-keywords", default=None, help="Comma-separated Tier-1 primary anchor keywords")
    p_prep.add_argument("--keywords", default=None, help="Comma-separated Tier-2 theme keywords")
    p_prep.add_argument("--max-pages", type=int, default=18, help="Max pages in verbatim_extracts.md (default: 18)")

    # 3) build
    p_build = sub.add_parser("build", help="Auto-patch SSOT into Markdown + compile Phase 1~3 HTML + run validate_report.py")
    p_build.add_argument("--corp-name", required=True, help="Company name")
    p_build.add_argument("--patch-ssot", action="store_true", default=True, help="Deterministically patch SSOT numbers/tables into Phase1 & Phase3 (default: True)")
    p_build.add_argument("--no-patch-ssot", action="store_false", dest="patch_ssot", help="Disable automatic SSOT patching")

    # 4) set-models
    p_models = sub.add_parser("set-models", help="Customize Tier-1 and Tier-2 Gemini model names for future releases")
    p_models.add_argument("--tier1", default=None, help="New Tier-1 Flagship model name (e.g. 'Gemini 4.5 Argon')")
    p_models.add_argument("--tier2", default=None, help="New Tier-2 High-Speed model name (e.g. 'Gemini 4.0 Argon Flash')")

    # 5) dr-prompt (Zero-Cost Company-Specific Gemini Deep Research Prompt Generator)
    p_drp = sub.add_parser("dr-prompt", help="Generate bias-linted, sector-tailored Gemini Deep Research prompts (P1/P2/P3/P4)")
    p_drp.add_argument("--corp-name", required=True, help="Company name")
    p_drp.add_argument("--code", default=None, help="Optional 6-digit stock code")
    p_drp.add_argument("--kind", default="p1,p2", help="Comma-separated prompt kinds: p1(블라인드기초), p2(레드팀반증), p3(델타), p4(버핏불확실성)")
    p_drp.add_argument("--archetype", default=None, help="Explicit archetype override: A, B, B2, C, D, E(금융), F(제약바이오)")
    p_drp.add_argument("--extra-modules", default=None, help="Additional modules for multi-segment (>=15%% rev) companies, e.g. 'C,D'")
    p_drp.add_argument("--focus", default="", help="Neutral additional investigation question (bias-linted)")
    p_drp.add_argument("--since", default=None, help="Start date (YYYY-MM-DD) for P3 delta prompt")
    p_drp.add_argument("--refresh-facts", action="store_true", help="Re-extract DART II. 사업의 내용 slots from PDF")
    p_drp.add_argument("--strict-lint", action="store_true", help="Exit with code 1 if bias/archetype lint errors occur")

    # 6) dr-ingest (Claim-Level Verification & Evidence Ledger Sync)
    p_dri = sub.add_parser("dr-ingest", help="Parse Deep Research output, verify claims (URL tier + spot-check + DART), and sync Evidence Ledger")
    p_dri.add_argument("--corp-name", required=True, help="Company name")
    p_dri.add_argument("--offline", action="store_true", help="Skip live HTTP URL spot-checking (offline domain/DART tiering only)")
    p_dri.add_argument("--files", nargs="+", default=None, help="Optional explicit .md/.pdf file paths")

    # 7) predict (Pre-Registration of Quarterly Earnings Predictions & Accuracy Scoring)
    p_pred = sub.add_parser("predict", help="Pre-register quarterly revenue/OP predictions before release and score accuracy")
    p_pred.add_argument("--corp-name", required=True, help="Company name")
    p_pred.add_argument("--quarter", default=None, help="Target quarter label (e.g. 2026.4Q)")
    p_pred.add_argument("--rev-base", type=float, default=None, help="Predicted Base quarterly revenue (억 원)")
    p_pred.add_argument("--op-base", type=float, default=None, help="Predicted Base quarterly operating profit (억 원)")
    p_pred.add_argument("--op-bear", type=float, default=None, help="Predicted Bear floor quarterly operating profit (억 원)")

    args = parser.parse_args()
    if args.subcmd == "init":
        sys.exit(cmd_init(args))
    elif args.subcmd == "prep":
        sys.exit(cmd_prep(args))
    elif args.subcmd == "build":
        sys.exit(cmd_build(args))
    elif args.subcmd == "set-models":
        sys.exit(cmd_set_models(args))
    elif args.subcmd == "dr-prompt":
        sys.exit(cmd_dr_prompt(args))
    elif args.subcmd == "dr-ingest":
        sys.exit(cmd_dr_ingest(args))
    elif args.subcmd == "predict":
        sys.exit(cmd_predict(args))


if __name__ == "__main__":
    main()
