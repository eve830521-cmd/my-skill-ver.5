"""
Anti-Confirmation-Bias & Memory-Hygiene Engine for Repeated Phase 1~3 Analyses (Zero-Cost).

Implements 4 core mechanisms from `deep_research_integration_plan.md` §4:
  1. Evidence Ledger with TTL expiration (`S=4Q[365d]`, `A/B=2Q[180d]`, `C=1Q[90d]`)
     + Evidence Asymmetry Index (`반대 증거 수 / 지지 증거 수`, mandatory P2 Red-Team after 2 zero-counter runs).
  2. Untested Hypothesis Survival Detector (`무시험 생존 경보`: repeated `[유지]` without Kill-Switch stress).
  3. Earnings Pre-Registration & Post-Release Hit-Rate Scoring (`Weekly_Trend/predictions.md` & `.json`;
     auto-dampens Model A optimism when hit rate < 50% over >=2 scored quarters).
  4. Blind 2-Pass Independence Audit (warns if `blind_judgment.md` is 100% identical 3 times in a row)
     + Track B P3 Delta Research Trigger Detector (price +-15%, >=3 expired evidences, sell/trap trigger).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime
from typing import Any, Optional

TTL_DAYS_BY_TIER = {
    "S": 365,   # 4Q
    "A": 180,   # 2Q
    "B": 180,   # 2Q
    "C": 90,    # 1Q
    "X": 0,
}
TTL_LABEL_BY_TIER = {
    "S": "4Q(365일)",
    "A": "2Q(180일)",
    "B": "2Q(180일)",
    "C": "1Q(90일)",
    "X": "0일(폐기)",
}


def _parse_date(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    m = re.search(r"(20\d{2})[.\-/](\d{1,2})(?:[.\-/](\d{1,2}))?", str(s))
    if not m:
        return None
    try:
        y = int(m.group(1))
        mo = min(12, max(1, int(m.group(2))))
        d = min(28, max(1, int(m.group(3) or 15)))
        return datetime(y, mo, d)
    except Exception:
        return None


def _today(today_str: Optional[str] = None) -> datetime:
    return _parse_date(today_str) or datetime.now()


# ======================================================================================
# 1. Evidence Ledger (TTL + Asymmetry Index)
# ======================================================================================
def ledger_paths(comp_dir: str) -> tuple[str, str]:
    json_p = os.path.join(comp_dir, "2_Translated_DB", "evidence_ledger.json")
    md_p = os.path.join(comp_dir, "Weekly_Trend", "evidence_ledger.md")
    os.makedirs(os.path.dirname(json_p), exist_ok=True)
    os.makedirs(os.path.dirname(md_p), exist_ok=True)
    return json_p, md_p


def load_evidence_ledger(comp_dir: str) -> dict[str, Any]:
    json_p, _ = ledger_paths(comp_dir)
    if os.path.exists(json_p):
        try:
            with open(json_p, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {
        "schema_version": "5.4",
        "updated_at": None,
        "asymmetry_history": [],
        "entries": {},
    }


def _norm_direction(d: Optional[str]) -> str:
    s = str(d or "").strip()
    if s in ("+", "긍정", "지지", "bull", "positive"):
        return "+"
    if s in ("-", "−", "부정", "반증", "반대", "bear", "negative"):
        return "-"
    return "중립"


def refresh_ledger_ttls(ledger: dict[str, Any], today_str: Optional[str] = None) -> dict[str, Any]:
    now = _today(today_str)
    entries = ledger.get("entries") or {}
    support_cnt = 0
    counter_cnt = 0
    expired_ids: list[str] = []

    for eid, ent in entries.items():
        tier = str(ent.get("tier") or "B").upper()
        ttl_days = int(ent.get("ttl_days") or TTL_DAYS_BY_TIER.get(tier, 180))
        last_dt = _parse_date(ent.get("last_verified")) or _parse_date(ent.get("first_registered")) or now
        age_days = max(0, (now - last_dt).days)
        ent["age_days"] = age_days
        ent["ttl_days"] = ttl_days
        ent["ttl_label"] = TTL_LABEL_BY_TIER.get(tier, f"{ttl_days}일")
        if tier == "X" or age_days > ttl_days:
            ent["status"] = "만료→재검증"
            expired_ids.append(eid)
        else:
            ent["status"] = "유효"
            direction = _norm_direction(ent.get("direction"))
            if direction == "+":
                support_cnt += 1
            elif direction == "-":
                counter_cnt += 1

    asym_ratio = round(counter_cnt / support_cnt, 3) if support_cnt > 0 else (1.0 if counter_cnt > 0 else 0.0)
    hist = list(ledger.get("asymmetry_history") or [])
    p2_mandatory = bool(support_cnt > 0 and counter_cnt == 0 and (len(hist) >= 1 and hist[-1].get("counter_cnt", 0) == 0))

    ledger["summary"] = {
        "total_entries": len(entries),
        "active_entries": len(entries) - len(expired_ids),
        "expired_count": len(expired_ids),
        "expired_ids": expired_ids,
        "support_count": support_cnt,
        "counter_count": counter_cnt,
        "asymmetry_ratio": asym_ratio,
        "p2_redteam_mandatory": p2_mandatory,
    }
    return ledger


def render_evidence_ledger_md(corp_name: str, ledger: dict[str, Any]) -> str:
    summ = ledger.get("summary") or {}
    lines = [
        f"# 🧾 [{corp_name}] 증거 원장 & TTL 만료 감사 (`evidence_ledger.md` — v5.4)",
        f"> **최종 갱신**: {ledger.get('updated_at') or '-'} | **활성 근거**: `{summ.get('active_entries', 0)}`건 | "
        f"**만료(`재검증 필요`)**: `{summ.get('expired_count', 0)}`건 | "
        f"**증거 비대칭 지수(반대÷지지)**: **`{summ.get('asymmetry_ratio', 0.0):.2f}`** "
        f"(반대 `{summ.get('counter_count', 0)}` / 지지 `{summ.get('support_count', 0)}`)",
    ]
    if summ.get("p2_redteam_mandatory"):
        lines.append(
            "> 🚨 **[확증편향 경보 — P2 레드팀 의무 발동]**: 반대 증거 비율이 2주기 연속 `0`입니다. "
            "`python ksa_orchestrator.py dr-prompt --corp-name " + corp_name + " --kind p2`로 반증 조사를 실행하십시오."
        )
    lines.extend([
        "",
        "| 근거 ID | 가설 | 유형 | 신뢰등급 | 방향 | 최초 등록 | 최종 검증 | TTL | 상태 | 요약 |",
        "|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|---|",
    ])
    entries = list((ledger.get("entries") or {}).values())
    entries.sort(key=lambda x: (0 if x.get("status") != "유효" else 1, "SABCX".find(str(x.get("tier", "B")))))
    for e in entries:
        st_disp = f"**{e.get('status')}**" if e.get("status") != "유효" else "유효"
        summ_txt = str(e.get("summary") or "").replace("|", "/").replace("\n", " ")[:120]
        lines.append(
            f"| `{e['id']}` | {e.get('hypothesis', '-')} | {e.get('kind', '외부검증')} | **{e.get('tier', 'B')}** | "
            f"{e.get('direction', '중립')} | {e.get('first_registered', '-')} | {e.get('last_verified', '-')} | "
            f"{e.get('ttl_label', '-')} | {st_disp} | {summ_txt} |"
        )
    if not entries:
        lines.append("| `-` | - | - | - | - | - | - | - | - | (등록된 근거 없음 — `dr-ingest` 실행 시 자동 적재) |")
    lines.append("")
    return "\n".join(lines)


def save_evidence_ledger(comp_dir: str, corp_name: str, ledger: dict[str, Any], today_str: Optional[str] = None, record_cycle: bool = False) -> dict[str, Any]:
    now_s = (today_str or datetime.now().strftime("%Y-%m-%d"))[:10]
    refresh_ledger_ttls(ledger, today_str=now_s)
    if record_cycle:
        summ = ledger.get("summary") or {}
        hist = list(ledger.get("asymmetry_history") or [])
        hist.append({
            "date": now_s,
            "support_cnt": summ.get("support_count", 0),
            "counter_cnt": summ.get("counter_count", 0),
            "ratio": summ.get("asymmetry_ratio", 0.0),
        })
        ledger["asymmetry_history"] = hist[-12:]
        refresh_ledger_ttls(ledger, today_str=now_s)

    ledger["updated_at"] = now_s
    json_p, md_p = ledger_paths(comp_dir)
    with open(json_p, "w", encoding="utf-8") as f:
        json.dump(ledger, f, ensure_ascii=False, indent=2)
    with open(md_p, "w", encoding="utf-8") as f:
        f.write(render_evidence_ledger_md(corp_name, ledger))
    return ledger


def sync_dr_claims_to_ledger(
    comp_dir: str,
    corp_name: str,
    claims: list[dict[str, Any]],
    counters: list[dict[str, Any]],
    today_str: Optional[str] = None,
    prune_superseded_dr: bool = True,
) -> dict[str, Any]:
    now_s = (today_str or datetime.now().strftime("%Y-%m-%d"))[:10]
    ledger = load_evidence_ledger(comp_dir)
    entries = ledger.setdefault("entries", {})
    archived_entries = ledger.setdefault("archived_entries", {})

    active_dr_ids: set[str] = set()
    active_ce_ids: set[str] = set()

    for c in claims:
        verdict = c.get("verdict")
        tier = str(c.get("tier") or "B").upper()
        if verdict == "Unverified" or tier == "X":
            continue
        eid = f"DR:{c['id']}"
        active_dr_ids.add(eid)
        old = entries.get(eid) or {}
        pub_dt = _parse_date(c.get("published") or c.get("as_of"))
        verified_date = pub_dt.strftime("%Y-%m-%d") if (pub_dt and c.get("stale")) else now_s
        kind = "사실(공시·통계)" if tier == "S" else ("외부원천(IR·협회)" if tier == "A" else ("의견·센티먼트" if tier == "C" else "추론·2차자료"))
        direction = "-" if verdict == "Contradicted" else _norm_direction(c.get("direction"))
        entries[eid] = {
            "id": eid,
            "hypothesis": old.get("hypothesis") or "DR검증",
            "kind": kind,
            "tier": tier,
            "verdict": verdict,
            "direction": direction,
            "first_registered": old.get("first_registered") or now_s,
            "last_verified": verified_date,
            "file": c.get("file"),
            "file_date": c.get("file_date"),
            "summary": f"{c.get('claim', '')} ({c.get('value', '')}{c.get('unit', '')})".strip(),
            "url": c.get("url"),
        }

    for idx, ce in enumerate(counters, 1):
        ce_hash = hashlib.md5(ce.get("text", "").encode("utf-8")).hexdigest()[:6].upper()
        eid = f"CE-{ce_hash}"
        active_ce_ids.add(eid)
        if eid not in entries:
            tier = str(ce.get("tier") or "B").upper()
            if tier == "X":
                tier = "B"
            entries[eid] = {
                "id": eid,
                "hypothesis": "레드팀반증",
                "kind": "반대증거",
                "tier": tier,
                "verdict": "Partial",
                "direction": "-",
                "first_registered": now_s,
                "last_verified": now_s,
                "file": ce.get("file"),
                "file_date": ce.get("file_date"),
                "summary": ce.get("text", "")[:180],
                "url": ce.get("url"),
            }

    # Archive superseded/removed DR:* and CE-* entries (preserve manual E-* entries intact)
    if prune_superseded_dr and (active_dr_ids or active_ce_ids):
        stale_keys = [
            eid
            for eid in list(entries.keys())
            if (eid.startswith("DR:") and eid not in active_dr_ids)
            or (eid.startswith("CE-") and eid not in active_ce_ids)
        ]
        for eid in stale_keys:
            old_ent = entries.pop(eid)
            old_ent["archived_at"] = now_s
            old_ent["status"] = "아카이브(구버전)"
            archived_entries[eid] = old_ent

    return save_evidence_ledger(comp_dir, corp_name, ledger, today_str=now_s, record_cycle=True)


def check_evidence_id_expired(comp_dir: str, source_str: Optional[str], today_str: Optional[str] = None) -> tuple[bool, str]:
    """Returns (is_expired, message) if `source_str` cites an expired Evidence Ledger ID (`DR:...` or `E-...`)."""
    if not source_str:
        return False, ""
    m = re.search(r"\b(DR:[A-Za-z0-9_\-]+|E-\d{2,5})\b", str(source_str))
    if not m:
        return False, ""
    eid = m.group(1)
    ledger = refresh_ledger_ttls(load_evidence_ledger(comp_dir), today_str=today_str)
    ent = (ledger.get("entries") or {}).get(eid)
    if ent and ent.get("status") != "유효":
        return True, f"근거 `{eid}` TTL 만료({ent.get('age_days')}일 경과 > {ent.get('ttl_label')}) — 재검증 전 밸류에이션 할증 사용 불가"
    return False, ""


# ======================================================================================
# 2. Untested Hypothesis Survival Detector (`무시험 생존 경보`)
# ======================================================================================
def audit_untested_hypotheses(comp_dir: str, ssot: Optional[dict[str, Any]] = None) -> list[str]:
    """
    Flags active hypotheses marked `[유지]` that have survived >=3 timeline updates while
    current operating profit sits comfortably (>1.35x) above Kill-Switch floor (never stress-tested).
    """
    thesis_p = os.path.join(comp_dir, "Weekly_Trend", "thesis_log.md")
    timeline_p = os.path.join(comp_dir, "Weekly_Trend", "company_timeline.md")
    if not os.path.exists(thesis_p):
        return []

    update_rows = 0
    if os.path.exists(timeline_p):
        t_txt = open(timeline_p, "r", encoding="utf-8", errors="ignore").read()
        update_rows = sum(1 for ln in t_txt.splitlines() if ln.strip().startswith("| **20"))

    if update_rows < 3:
        return []

    s2 = (ssot or {}).get("section2") or {}
    q_op = None
    m_op = re.search(r"영업이익\s*[\d,\.]+억→([\d,\.]+)억", str(s2.get("qoq_summary_str") or ""))
    if m_op:
        try:
            q_op = float(m_op.group(1).replace(",", ""))
        except ValueError:
            q_op = None

    tt = open(thesis_p, "r", encoding="utf-8", errors="ignore").read()
    active_part = re.split(r"^##\s+.*(?:아카이브|Archive|폐기\s*로그)", tt, maxsplit=1, flags=re.MULTILINE | re.IGNORECASE)[0]
    warnings: list[str] = []
    for ln in active_part.splitlines():
        s = ln.strip()
        if not (s.startswith("|") and s.endswith("|")):
            continue
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", s[1:-1])]
        if len(cells) < 6 or "가설 ID" in cells[0]:
            continue
        m_hid = re.search(r"\b((?:TH|H)-?\d+)\b", cells[0], flags=re.I)
        if not m_hid:
            continue
        hid = m_hid.group(1).upper()
        status_cell = cells[5]
        if "유지" not in status_cell:
            continue
        # Extract numeric OP floor in Kill-Switch column
        floors = [float(x.replace(",", "")) for x in re.findall(r"(\d[\d,]*(?:\.\d+)?)\s*억", cells[4])]
        untested = False
        if q_op is not None and floors:
            min_floor = min(floors)
            # If 2Q sum floor is ~2x single-Q OP, normalize when comparing
            eff_floor = (min_floor / 2.0) if ("2개 분기" in cells[4] or "2Q" in cells[4] or "2분기 합" in cells[4]) else min_floor
            if eff_floor > 0 and q_op >= eff_floor * 1.35:
                untested = True
        elif not floors:
            untested = True
        if untested:
            warnings.append(
                f"`{hid}` ({update_rows}회 누적 `[유지]`): Kill-Switch 임계치 근접 시험 이력 없음 ➔ **`[무시험 생존(Untested) — 검증 완료 아님]`** 표시 권장"
            )
    return warnings


# ======================================================================================
# 3. Pre-Registration of Predictions & Accuracy Scoring (`predictions.md` / `.json`)
# ======================================================================================
def prediction_paths(comp_dir: str) -> tuple[str, str]:
    json_p = os.path.join(comp_dir, "2_Translated_DB", "predictions.json")
    md_p = os.path.join(comp_dir, "Weekly_Trend", "predictions.md")
    os.makedirs(os.path.dirname(json_p), exist_ok=True)
    os.makedirs(os.path.dirname(md_p), exist_ok=True)
    return json_p, md_p


def load_predictions(comp_dir: str) -> dict[str, Any]:
    json_p, _ = prediction_paths(comp_dir)
    if os.path.exists(json_p):
        try:
            return json.load(open(json_p, "r", encoding="utf-8"))
        except Exception:
            pass
    return {"schema_version": "5.4", "records": []}


def _next_quarter_label(q_label: Optional[str]) -> str:
    m = re.match(r"(20\d{2})\.([1-4])Q", str(q_label or "").strip())
    if not m:
        return "차기분기"
    y, q = int(m.group(1)), int(m.group(2))
    return f"{y + 1}.1Q" if q == 4 else f"{y}.{q + 1}Q"


def _extract_latest_quarter_actuals(ssot: dict[str, Any]) -> tuple[Optional[str], Optional[float], Optional[float]]:
    q = ssot.get("data_quarter") or ((ssot.get("section2") or {}).get("latest_quarter_label"))
    qs = str(((ssot.get("section2") or {}).get("qoq_summary_str")) or "")
    m_rev = re.search(r"매출액\s*[\d,\.]+억→([\d,\.]+)억", qs)
    m_op = re.search(r"영업이익\s*[\d,\.]+억→([\d,\.]+)억", qs)
    rev = float(m_rev.group(1).replace(",", "")) if m_rev else None
    op = float(m_op.group(1).replace(",", "")) if m_op else None
    return (str(q).strip() if q else None), rev, op


def render_predictions_md(corp_name: str, data: dict[str, Any]) -> str:
    stats = data.get("stats") or {}
    hr = stats.get("hit_rate_pct")
    hr_str = f"`{hr:.1f}%` ({stats.get('hits', 0)}/{stats.get('scored', 0)})" if hr is not None else "`미채점 (실적 발표 대기)`"
    lines = [
        f"# 🎯 [{corp_name}] 실적 사전 예측 등록 & 사후 적중률 채점표 (`predictions.md` — v5.4)",
        f"> **누적 적중률**: {hr_str} | **보정 규칙**: 채점 2분기 이상 & 적중률 `< 50%` 시 `🚀 대안 A` 상방 기울기 할증 자동 1단계 감쇠(사후 합리화 차단)",
        "",
        "| 대상 분기 | 사전 등록일 | 예측 매출 Base (억) | 예측 OP Bear~Base (억) | 실제 매출 (억) | 실제 OP (억) | 오차율(OP) | 채점 결과 |",
        "|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|",
    ]
    for r in data.get("records") or []:
        act_rev = f"{r['actual_rev_eok']:,.1f}" if r.get("actual_rev_eok") is not None else "-"
        act_op = f"{r['actual_op_eok']:,.1f}" if r.get("actual_op_eok") is not None else "-"
        err_s = f"{r['op_error_pct']:+.1f}%" if r.get("op_error_pct") is not None else "-"
        lines.append(
            f"| **{r['target_quarter']}** | {r['registered_at']} | {r['pred_rev_base_eok']:,.1f} | "
            f"{r['pred_op_bear_eok']:,.1f} ~ {r['pred_op_base_eok']:,.1f} | {act_rev} | {act_op} | {err_s} | {r.get('verdict', '⏳ 대기')} |"
        )
    if not (data.get("records") or []):
        lines.append("| `-` | - | - | - | - | - | - | (등록된 사전 예측 없음) |")
    lines.append("")
    return "\n".join(lines)


def register_or_score_predictions(
    comp_dir: str,
    corp_name: str,
    ssot: dict[str, Any],
    explicit_quarter: Optional[str] = None,
    pred_rev_base: Optional[float] = None,
    pred_op_base: Optional[float] = None,
    pred_op_bear: Optional[float] = None,
    auto_draft: bool = True,
    today_str: Optional[str] = None,
) -> dict[str, Any]:
    now_s = (today_str or datetime.now().strftime("%Y-%m-%d"))[:10]
    data = load_predictions(comp_dir)
    records: list[dict[str, Any]] = data.setdefault("records", [])
    curr_q, act_rev, act_op = _extract_latest_quarter_actuals(ssot)

    # 1) Score any pending prediction matching `curr_q`
    if curr_q and act_op is not None:
        for r in records:
            if r.get("target_quarter") == curr_q and r.get("actual_op_eok") is None:
                r["actual_rev_eok"] = act_rev
                r["actual_op_eok"] = act_op
                r["scored_at"] = now_s
                base_op = float(r.get("pred_op_base_eok") or 0.0)
                bear_op = float(r.get("pred_op_bear_eok") or 0.0)
                err_pct = ((act_op - base_op) / abs(base_op) * 100.0) if abs(base_op) > 1e-6 else 0.0
                r["op_error_pct"] = round(err_pct, 1)
                low_bound = min(bear_op, base_op * 0.85)
                high_bound = max(base_op * 1.25, bear_op)
                hit = bool(low_bound <= act_op <= high_bound or (act_op > high_bound and base_op > 0))
                r["hit"] = hit
                r["verdict"] = "✅ 적중" if hit else "❌ 미달/빗나감"

    # 2) Explicit registration or auto-draft for next quarter from SSOT implied Base OP
    target_q = explicit_quarter or _next_quarter_label(curr_q)
    existing_q = next((r for r in records if r.get("target_quarter") == target_q), None)
    if explicit_quarter and (pred_op_base is not None or pred_rev_base is not None):
        s3 = ssot.get("section3") or {}
        imp_q_op = round(float(s3.get("implied_op_base_a_eok") or 0.0) / 4.0, 1)
        op_b = float(pred_op_base if pred_op_base is not None else (act_op or imp_q_op or 100.0))
        op_br = float(pred_op_bear if pred_op_bear is not None else round(op_b * 0.80, 1))
        rev_b = float(pred_rev_base if pred_rev_base is not None else (act_rev or round(float((ssot.get("section2") or {}).get("curr_rev_ttm_eok") or 400.0) / 4.0, 1)))
        rec = {
            "target_quarter": target_q,
            "registered_at": now_s,
            "pred_rev_base_eok": round(rev_b, 1),
            "pred_op_base_eok": round(op_b, 1),
            "pred_op_bear_eok": round(op_br, 1),
            "actual_rev_eok": None,
            "actual_op_eok": None,
            "op_error_pct": None,
            "hit": None,
            "verdict": "⏳ 발표 대기",
            "origin": "cli_explicit",
        }
        if existing_q and existing_q.get("actual_op_eok") is None:
            existing_q.update(rec)
        elif not existing_q:
            records.append(rec)
    elif auto_draft and not existing_q and target_q != "차기분기":
        s2 = ssot.get("section2") or {}
        s3 = ssot.get("section3") or {}
        imp_ann_op = float(s3.get("implied_op_base_a_eok") or s2.get("curr_op_ttm_eok") or 0.0)
        ttm_rev = float(s2.get("curr_rev_ttm_eok") or 0.0)
        if imp_ann_op > 0 and ttm_rev > 0:
            q_op_est = round(imp_ann_op / 4.0, 1)
            q_bear_est = round(float(s2.get("op_kill_floor_eok") or (q_op_est * 0.80)), 1)
            records.append({
                "target_quarter": target_q,
                "registered_at": now_s,
                "pred_rev_base_eok": round(ttm_rev / 4.0, 1),
                "pred_op_base_eok": q_op_est,
                "pred_op_bear_eok": min(q_op_est, q_bear_est),
                "actual_rev_eok": None,
                "actual_op_eok": None,
                "op_error_pct": None,
                "hit": None,
                "verdict": "⏳ 발표 대기(SSOT초안)",
                "origin": "ssot_auto_draft",
            })

    scored = [r for r in records if r.get("hit") is not None]
    hits = sum(1 for r in scored if r.get("hit"))
    hit_rate = round(hits / len(scored) * 100.0, 1) if scored else None
    dampen_model_a = bool(len(scored) >= 2 and hit_rate is not None and hit_rate < 50.0)
    data["stats"] = {
        "total_registered": len(records),
        "scored": len(scored),
        "hits": hits,
        "hit_rate_pct": hit_rate,
        "dampen_model_a": dampen_model_a,
    }
    json_p, md_p = prediction_paths(comp_dir)
    with open(json_p, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    with open(md_p, "w", encoding="utf-8") as f:
        f.write(render_predictions_md(corp_name, data))
    return data


# ======================================================================================
# 4. Blind 2-Pass Independence Check & Track B P3 Delta Trigger Detector
# ======================================================================================
def record_and_audit_blind_independence(comp_dir: str) -> dict[str, Any]:
    """Checks if `2_Translated_DB/blind_judgment.md` has been identical across 3 consecutive runs."""
    bj_path = os.path.join(comp_dir, "2_Translated_DB", "blind_judgment.md")
    hist_path = os.path.join(comp_dir, "2_Translated_DB", "blind_history.json")
    if not os.path.exists(bj_path):
        return {"exists": False, "independence_warning": False, "message": ""}

    txt = open(bj_path, "r", encoding="utf-8", errors="ignore").read().strip()
    norm = re.sub(r"\s+", " ", re.sub(r"\d{4}-\d{2}-\d{2}", "", txt)).strip()
    if not norm or "[Pass 1 작성란]" in txt:
        return {"exists": True, "placeholder": True, "independence_warning": False, "message": "blind_judgment.md 초안 미작성 상태"}

    digest_hash = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]
    hist: list[dict[str, str]] = []
    if os.path.exists(hist_path):
        try:
            hist = json.load(open(hist_path, "r", encoding="utf-8"))
        except Exception:
            hist = []

    today_s = datetime.now().strftime("%Y-%m-%d")
    if not hist or hist[-1].get("date") != today_s or hist[-1].get("hash") != digest_hash:
        hist.append({"date": today_s, "hash": digest_hash})
        hist = hist[-10:]
        try:
            json.dump(hist, open(hist_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        except Exception:
            pass

    identical_3x = len(hist) >= 3 and len({h["hash"] for h in hist[-3:]}) == 1
    msg = (
        "⚠️ [블라인드 독립성 의심 경보]: 최근 3회 연속 `blind_judgment.md` 판단 내용이 100% 동일합니다. 과거 결론 복붙 없이 백지에서 재판단하십시오."
        if identical_3x
        else ""
    )
    return {"exists": True, "placeholder": False, "independence_warning": identical_3x, "message": msg, "runs": len(hist)}


def detect_dr_delta_triggers(
    old_ssot: dict[str, Any],
    new_ssot: dict[str, Any],
    ledger: dict[str, Any],
) -> dict[str, Any]:
    """Determines whether Track B warrants running P3 Delta or P2 Red-Team Deep Research."""
    reasons: list[str] = []
    recommended_kinds: list[str] = []

    old_p = float((old_ssot or {}).get("anchor_price") or 0.0)
    new_p = float((new_ssot or {}).get("anchor_price") or 0.0)
    if old_p > 0 and new_p > 0:
        chg_pct = (new_p / old_p - 1.0) * 100.0
        if abs(chg_pct) >= 15.0:
            reasons.append(f"직전 대비 주가 급변동 (`{chg_pct:+.1f}%` ≥ ±15%)")
            recommended_kinds.append("p3")

    summ = (ledger or {}).get("summary") or {}
    if int(summ.get("expired_count") or 0) >= 3:
        reasons.append(f"증거 원장 TTL 만료 근거 `{summ['expired_count']}`건 누적 (≥ 3건)")
        if "p3" not in recommended_kinds:
            recommended_kinds.append("p3")

    if summ.get("p2_redteam_mandatory"):
        reasons.append("반대 증거 비율 2주기 연속 0 (확증편향 차단용 P2 레드팀 의무 발동)")
        if "p2" not in recommended_kinds:
            recommended_kinds.append("p2")

    n_s12 = (new_ssot or {}).get("step1_2_bottleneck") or {}
    o_s12 = (old_ssot or {}).get("step1_2_bottleneck") or {}
    if n_s12.get("scurve_sell_triggered") and not o_s12.get("scurve_sell_triggered"):
        reasons.append("Step 1.2 S-Curve 매도·디레이팅 시그널 신규 발동")
        if "p3" not in recommended_kinds:
            recommended_kinds.append("p3")

    return {
        "triggered": bool(reasons),
        "recommended_kinds": recommended_kinds,
        "reasons": reasons,
    }
