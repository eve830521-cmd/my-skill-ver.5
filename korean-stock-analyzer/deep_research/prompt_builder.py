"""
Company-Specific Gemini Deep Research Prompt Builder (Zero-Cost · Gemini AI Pro App Manual Run).

Design rules (anti-distortion / anti-anchoring):
  1. FACTS ONLY: Only DART 사업보고서 verbatim slots (사업의 개요 · 주요 제품 · 원재료 · 매출/수주) are injected.
     Internal opinions (목표가, 밴드, bm_core_driver, Kill-Switch, 선반영 점수) are NEVER injected.
  2. ARCHETYPE MODULES: Sector-specific neutral question sets (A/B/B2/C/D/E/F) from `archetypes.json`;
     multi-segment companies append `--extra-modules`.
  3. BIDIRECTIONAL: Every task requests BOTH supporting and contradicting evidence.
  4. THREE PURPOSES: P1 블라인드 기초조사 / P2 레드팀(가설 반증 전용) / P3 델타(이후 변화분) / P4 의사결정 불확실성(버핏).
  5. LINT GATE: forbidden judgment words, internal price leakage, archetype mismatch, schema presence.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from typing import Any, Optional

DR_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(DR_DIR)

PROMPT_KINDS = ("p1", "p2", "p3", "p4")
KIND_LABEL = {
    "p1": "P1 블라인드 기초조사",
    "p2": "P2 레드팀·프리모템 (가설 반증 전용)",
    "p3": "P3 델타 (직전 조사 이후 변화분)",
    "p4": "P4 의사결정 핵심 불확실성 (버핏)",
}

OUTPUT_SCHEMA = """## 출력 형식 (반입 자동검증용 — 반드시 준수)
본문은 위 과제 순서대로 작성하고, 맨 끝에 아래 3개 부록을 **정확히 이 제목과 열 순서로** 포함하라.

### 부록 A. 주장 원장
| ID | 주장(한 문장) | 수치 | 단위 | 기준시점 | 원천 기관/문서명 | 발행일 | URL | 1차/2차 | 방향(+/−/중립) |
|---|---|---|---|---|---|---|---|---|---|

- 본문에서 사용한 모든 정량 수치는 부록 A에 1행씩 기록하라. URL은 실제로 열어 확인한 원문 주소만 기입하라.
- `1차`는 법정공시·정부통계·규제기관·기업 공식 IR·학술 원문, `2차`는 언론·증권사·재인용 자료다.
- URL을 확인하지 못한 주장은 부록 A에 넣지 말고 부록 C로 옮겨라.

### 부록 B. 반대 증거 목록
- 최소 5개. 각 항목: `- [근거 요약] (출처 기관/문서, 발행일, URL)` 형식.

### 부록 C. 확인 불가 항목
- `[미검증 추정]` 표기와 함께 나열하고, 이 항목의 수치는 결론 근거로 사용하지 마라.
"""

COMMON_EXECUTION_BANNER = """※ 실행 주의 (추가비용 0원 · 확증편향 차단):
- **Custom Gem을 선택하지 말고**, 반드시 일반 Gemini 대화창(`gemini.google.com`)에서 **[Deep Research]** 모드를 활성화한 뒤 본 의뢰서를 그대로 실행하라.
- 과거 대화 기록으로 인한 확증편향·낙관 편향 오염을 막기 위해 Gemini 설정의 **'개인 맥락(지난 대화 참조)'을 끄거나 임시 채팅**에서 실행하고, P1(기초조사)과 P2(레드팀)는 반드시 **서로 다른 새 채팅**에서 분리 실행하라."""

COMMON_PRINCIPLES = """## 0. 조사 원칙
- 나는 이 기업에 대해 아직 결론을 내리지 않았다. 긍정·부정 어느 쪽도 가정하지 말고 증거가 가리키는 대로 서술하라.
- 증권사 투자의견·목표가는 수집 대상이 아니다. 증권사·언론 자료는 원출처(공시·통계·기업 IR)를 추적하는 단서로만 사용하라.
- 출처 우선순위: {sources} > 글로벌 고객·경쟁사 공식 IR·학회·표준기구 > 주요 언론·증권사 > 블로그·커뮤니티·영상(정량 근거 사용 금지).
- 같은 보도자료나 리포트를 재인용한 기사들은 독립 출처가 아니다. 하나로 묶고 원출처를 찾아라.
- 출처 없는 "업계에 따르면" 류 수치, 분모(TAM 범위·연도·단위)가 불명확한 점유율·침투율은 `[미검증 추정]`으로 분리하라.
- 모든 수치에는 기준시점을 붙이고, 12개월이 지난 시장 데이터는 "구데이터"라고 표시하라.
"""


# --------------------------------------------------------------------------------------
# Loading helpers
# --------------------------------------------------------------------------------------
def load_archetypes() -> dict[str, Any]:
    with open(os.path.join(DR_DIR, "archetypes.json"), "r", encoding="utf-8") as f:
        return json.load(f)


def _load_ssot(comp_dir: str) -> dict[str, Any]:
    p = os.path.join(comp_dir, "2_Translated_DB", "valuation_metrics.json")
    if not os.path.exists(p):
        return {}
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def dr_dirs(comp_dir: str) -> dict[str, str]:
    d = {
        "prompts": os.path.join(comp_dir, "2_Translated_DB", "deep_research", "prompts"),
        "work": os.path.join(comp_dir, "2_Translated_DB", "deep_research"),
        "inbox": os.path.join(comp_dir, "1_Raw_Data", "deep_research"),
    }
    for p in d.values():
        os.makedirs(p, exist_ok=True)
    readme = os.path.join(d["inbox"], "README_반입방법.md")
    if not os.path.exists(readme):
        with open(readme, "w", encoding="utf-8") as f:
            f.write(
                "# Deep Research 결과 반입 폴더\n\n"
                "- 제미나이 Deep Research 결과를 Google Docs로 내보낸 뒤 `.md`(권장) 또는 `.pdf`로 이 폴더에 저장하세요.\n"
                "- 파일명 규칙: `DR_P1_YYYYMMDD.md`, `DR_P2_YYYYMMDD.md`, `DR_P3_YYYYMMDD.md`, `DR_P4_YYYYMMDD.md`\n"
                "- 저장 후 `python ksa_orchestrator.py dr-ingest --corp-name <기업명>` 실행 → 주장 단위 검증 결과가 "
                "`2_Translated_DB/deep_research/dr_claims_verified.md`에 생성됩니다.\n"
                "- 이 폴더의 PDF는 `verbatim_extracts.md` 원문 발췌 대상에서 자동 제외됩니다(검증 전 2차 자료).\n"
            )
    return d


# --------------------------------------------------------------------------------------
# DART fact slot extraction (verbatim, no opinion)
# --------------------------------------------------------------------------------------
_DATE_IN_NAME = re.compile(r"(20\d{2})[.\-_]?(\d{2})[.\-_]?(\d{2})")
_REPORT_RANK = {"사업보고서": 3, "반기보고서": 2, "분기보고서": 1}


def _report_candidates(comp_dir: str) -> tuple[list[tuple[str, str, int]], list[str]]:
    raw = os.path.join(comp_dir, "1_Raw_Data")
    out = []
    broken = []
    if not os.path.isdir(raw):
        return out, broken
    for fn in sorted(os.listdir(raw)):
        fp = os.path.join(raw, fn)
        if not (os.path.isfile(fp) and fn.lower().endswith(".pdf")):
            continue
        sz = os.path.getsize(fp)
        if sz < 10_000:  # skip broken / 0-byte downloads and report them explicitly
            broken.append(f"{fn} ({sz}B)")
            continue
        kind = next((k for k in _REPORT_RANK if k in fn), None)
        if not kind:
            continue
        m = _DATE_IN_NAME.search(fn)
        dt = "".join(m.groups()) if m else "00000000"
        out.append((fp, dt, _REPORT_RANK[kind]))
    out.sort(key=lambda x: (x[1], x[2]), reverse=True)
    return out, broken


def _clean_dart_text(t: str) -> str:
    t = re.sub(r"전자공시시스템 dart\.fss\.or\.kr\s*\n?\s*Page \d+", " ", t)
    t = re.sub(r"[ \t]+", " ", t)
    # join hard-wrapped lines inside sentences
    t = re.sub(r"(?<=[가-힣A-Za-z0-9,\(\)])\n(?=[가-힣A-Za-z0-9\(])", "", t)
    t = re.sub(r"\n\s*\n+", "\n", t)
    return t.strip()


def _slice(text: str, start_pat: str, end_pats: list[str], cap: int) -> str:
    m = re.search(start_pat, text)
    if not m:
        return ""
    s = m.start()
    e = len(text)
    for ep in end_pats:
        m2 = re.compile(ep).search(text, m.end())
        if m2 and m2.start() < e:
            e = m2.start()
    chunk = text[s:e].strip()
    if len(chunk) > cap:
        chunk = chunk[:cap].rsplit("\n", 1)[0] + " …(이하 생략)"
    return chunk


def extract_dart_business_facts(comp_dir: str) -> dict[str, Any]:
    """Extract verbatim `II. 사업의 내용` slots from the newest usable DART filing PDF."""
    try:
        import pymupdf  # type: ignore
    except Exception:  # pragma: no cover
        try:
            import fitz as pymupdf  # type: ignore
        except Exception:
            return {"available": False, "reason": "PyMuPDF 미설치"}

    candidates, broken_pdfs = _report_candidates(comp_dir)
    for fp, dt, _rank in candidates:
        try:
            with pymupdf.open(fp) as doc:
                full = "".join(p.get_text() for p in doc)
        except Exception:
            continue
        # choose body occurrence (not TOC): the occurrence with the longest span until `III. 재무에 관한`
        best = ""
        for m in re.finditer(r"II\. 사업의 내용", full):
            end = full.find("III. 재무에 관한", m.end())
            seg = full[m.start(): end if end > 0 else m.start() + 60000]
            if len(seg) > len(best):
                best = seg
        if len(best) < 2500:
            continue
        body = _clean_dart_text(best)
        slots = {
            "사업의 개요": _slice(body, r"1\.\s*사업의 개요", [r"\n2\.\s*주요 제품", r"\n라\.\s*조직도"], 2000),
            "주요 제품·매출 비중": _slice(body, r"2\.\s*주요 제품", [r"\n3\.\s*원재료", r"\n나\.\s*주요 제품 등의 가격"], 1400),
            "원재료·생산": _slice(body, r"3\.\s*원재료", [r"\n4\.\s*매출", r"\n다\.\s*생산"], 800),
            "매출·수주": _slice(body, r"4\.\s*매출", [r"\n5\.\s*위험관리", r"\n5\.\s*"], 900),
        }
        slots = {k: v for k, v in slots.items() if v}
        if not slots:
            continue
        return {
            "available": True,
            "source_file": os.path.basename(fp),
            "source_date": dt,
            "slots": slots,
            "broken_pdfs": broken_pdfs,
        }
    return {
        "available": False,
        "broken_pdfs": broken_pdfs,
        "reason": "1_Raw_Data에 사용 가능한 DART 정기보고서 PDF(10KB 이상) 없음 — korean-dart MCP `get_periodic_report`로 "
        "'II. 사업의 내용'을 확보해 `2_Translated_DB/deep_research/dr_facts.md`에 붙여넣으십시오.",
    }


def load_or_build_facts(comp_dir: str, refresh: bool = False) -> tuple[str, dict[str, Any]]:
    """Returns (facts_markdown, meta). User-edited `dr_facts.md` takes precedence unless refresh."""
    work = dr_dirs(comp_dir)["work"]
    facts_md = os.path.join(work, "dr_facts.md")
    _, broken_pdfs = _report_candidates(comp_dir)
    if os.path.exists(facts_md) and not refresh:
        txt = open(facts_md, "r", encoding="utf-8").read().strip()
        if txt:
            return txt, {"available": True, "source_file": "dr_facts.md (사용자 편집/캐시)", "broken_pdfs": broken_pdfs}
    meta = extract_dart_business_facts(comp_dir)
    if not meta.get("available"):
        return "", meta
    parts = [
        f"> 출처: DART `{meta['source_file']}` 원문 발췌(회사 자체 기술). 회사의 경쟁력·시장 전망 서술은 **검증 대상**이며 사실로 전제하지 말 것."
    ]
    for k, v in meta["slots"].items():
        parts.append(f"#### {k}\n{v}")
    txt = "\n\n".join(parts)
    with open(facts_md, "w", encoding="utf-8") as f:
        f.write(txt + "\n")
    return txt, meta


# --------------------------------------------------------------------------------------
# Hypothesis extraction for P2 (sanitized: no prices / no trading rules)
# --------------------------------------------------------------------------------------
_PRICE_RE = re.compile(r"(?<![억조만])\b\d[\d,]*(?:\.\d+)?\s*원")
_RETURN_TARGET_RE = re.compile(r"\+\d{2,3}\s*%?\s*[~～\-]\s*\+?\d{2,3}\s*%\s*수익률")
_TRADING_WORDS = re.compile(r"(목표주가|목표가|매수가|매도가|매수밴드|매도밴드|안전핀|Base|Bull|Bear|대안\s*[AB]|할증|SOP|PEG|텐배거|매수\s*추천)", re.I)
_JUDGMENT_NEUTRALIZERS = [
    (re.compile(r"독점적\s*지위|독점력|독점"), "시장 지위"),
    (re.compile(r"수혜주|수혜"), "수요 영향"),
    (re.compile(r"초저평가|저평가"), "밸류에이션 괴리"),
    (re.compile(r"급등|폭등"), "상승"),
    (re.compile(r"필승|대박|확실한|확실"), ""),
]


def sanitize_hypothesis(text: str) -> str:
    t = re.sub(r"<br\s*/?>", " ", text, flags=re.I)
    t = t.replace("**", "").replace("`", "")
    t = _PRICE_RE.sub("", t)
    t = _RETURN_TARGET_RE.sub("", t)
    t = _TRADING_WORDS.sub("", t)
    for pat, repl in _JUDGMENT_NEUTRALIZERS:
        t = pat.sub(repl, t)
    t = re.sub(r"\(\s*\)", "", t)
    t = re.sub(r"\s{2,}", " ", t).strip(" ·,")
    return t


def extract_active_hypotheses(comp_dir: str, limit: int = 5) -> list[tuple[str, str]]:
    p = os.path.join(comp_dir, "Weekly_Trend", "thesis_log.md")
    if not os.path.exists(p):
        return []
    lines = open(p, "r", encoding="utf-8").read().splitlines()
    out: list[tuple[str, str]] = []
    in_active = False
    thesis_in_col0 = False
    for ln in lines:
        if ln.startswith("## "):
            in_active = ("활성" in ln) or ("Active" in ln)
            thesis_in_col0 = False
            continue
        if not in_active or not ln.strip().startswith("|"):
            continue
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cells) < 2:
            continue
        # Skip separator row
        if all(re.fullmatch(r"[:\-\s]+", c) for c in cells if c):
            continue
        # Detect header row layout: "| 가설 ID 및 핵심 투자 가설 | 최초 수립일 / 최근 갱신일 | ..."
        if any(k in cells[0] for k in ("가설 ID", "가설", "#")) and any(
            k in cells[1] for k in ("수립일", "갱신일", "기록일", "일자", "날짜")
        ):
            thesis_in_col0 = True
            continue
        m = re.search(r"\b((?:TH|H)-?\d+)\b", cells[0].replace("*", ""), flags=re.I)
        if not m:
            continue
        hid = m.group(1).upper()
        c1_clean = sanitize_hypothesis(cells[1])
        use_col0 = thesis_in_col0 or bool(re.fullmatch(r"[\d\.\-/\s~→➔]+", c1_clean))
        if use_col0:
            raw_txt = re.sub(r"^\s*[\*`]*\b(?:TH|H)-?\d+\b[\*`]*\s*[:\-]?\s*", "", cells[0], count=1, flags=re.I)
            raw_txt = re.sub(r"^\s*\[[^\]]+\]\s*[\*`]*\s*[:\-]?\s*", lambda mo: mo.group(0), raw_txt)
            hyp_text = sanitize_hypothesis(raw_txt)
        else:
            hyp_text = c1_clean
        out.append((hid, hyp_text))
        if len(out) >= limit:
            break
    return out


# --------------------------------------------------------------------------------------
# Archetype resolution & lint
# --------------------------------------------------------------------------------------
_E_HINT = re.compile(r"(증권업|투자매매업|투자중개업|보험업|은행업|여신|위탁매매|순자본비율|NCR|지급여력|K-ICS|예탁금)")
_F_HINT = re.compile(r"(의약품|임상|원료의약|완제의약|수액|바이오시밀러|신약|품목허가|약가|식약처)")
_B2_HINT = re.compile(r"(테스트\s*소켓|검사용?\s*소켓|Test\s*Socket|프로브|리노핀|LEENO\s*PIN|웨이퍼\s*테스트|패키지\s*테스트|테이프아웃|테스트\s*외주)", re.I)
_FIN_CORP_RE = re.compile(r"(증권|은행|보험|화재|생명|금융지주|캐피탈)$")
_BIO_CORP_RE = re.compile(r"(제약|바이오|생명과학|약품|파마|테라퓨틱스|사이언스)$")


def resolve_modules(
    ssot: dict[str, Any],
    archetype: Optional[str],
    extra: Optional[str],
    facts: str = "",
    corp_name: str = "",
) -> tuple[list[str], list[str], list[str]]:
    warns: list[str] = []
    errs: list[str] = []
    ip = ssot.get("input_params") or {}
    explicit = (archetype or ip.get("dr_archetype") or "").strip().upper()
    saved_sec = (ip.get("sector_type") or "").strip().upper()

    e_hits = set(_E_HINT.findall(facts))
    f_hits = set(_F_HINT.findall(facts))
    b2_hits = set(_B2_HINT.findall(facts))

    if explicit:
        sec = explicit
    else:
        # Auto-detect E (금융), F (제약·바이오), B2 (테스트 소모성) when legacy sector_type was left at default A/B
        if len(e_hits) >= 2 or (_FIN_CORP_RE.search(corp_name) and (len(e_hits) >= 1 or not saved_sec)):
            sec = "E"
            if saved_sec and saved_sec != "E":
                warns.append(f"[아키타입 자동 보정] DART/기업명 금융 특성({sorted(e_hits)[:3]}) 감지 → 기존 `{saved_sec}` 대신 모듈 `E`(금융) 적용")
        elif len(f_hits) >= 2 or (_BIO_CORP_RE.search(corp_name) and (len(f_hits) >= 1 or not saved_sec)):
            sec = "F"
            if saved_sec and saved_sec != "F":
                warns.append(f"[아키타입 자동 보정] DART/기업명 제약·바이오 특성({sorted(f_hits)[:3]}) 감지 → 기존 `{saved_sec}` 대신 모듈 `F`(제약·바이오) 적용")
        elif len(b2_hits) >= 2 and saved_sec in ("", "A", "B"):
            sec = "B2"
            warns.append(f"[아키타입 세분화] 테스트·검사 소모성 특성({sorted(b2_hits)[:3]}) 감지 → 모듈 `B2` 적용")
        elif saved_sec:
            sec = saved_sec
        else:
            sec = ""
            errs.append(
                "[아키타입 미정 — 사용자 확인 필요] SSOT 업종 유형(sector_type)과 DART 원문 슬롯이 모두 없어 임의 업종 배정을 중단합니다. "
                "`--archetype <A|B|B2|C|D|E|F>`를 지정하십시오."
            )

    mods = [sec] if sec else []
    for x in (extra or "").split(","):
        x = x.strip().upper()
        if x and x not in mods:
            mods.append(x)
    return mods, warns, errs


def lint_prompt(
    dynamic_parts: dict[str, str],
    modules: list[str],
    arche: dict[str, Any],
    facts: str,
    full_body: str = "",
    ssot: Optional[dict[str, Any]] = None,
) -> dict[str, list[str]]:
    errors: list[str] = []
    warns: list[str] = []
    common = arche.get("common", {})
    forb = common.get("forbidden_terms", [])
    bidir = common.get("bidirectional_markers", [])
    for name in ("hypotheses", "focus", "tasks"):
        txt = dynamic_parts.get(name, "")
        hits = [w for w in forb if w in txt]
        if hits:
            errors.append(f"[판단어 주입] `{name}`에 금지어 {hits} 포함 — 중립 표현으로 교체 필요")
        if name in ("hypotheses", "focus") and _PRICE_RE.search(txt):
            errors.append(f"[내부 가격 유출] `{name}`에 원(₩) 단위 가격 수치 포함 — 제거 필요")
        if name in ("hypotheses", "focus") and _RETURN_TARGET_RE.search(txt):
            errors.append(f"[수익률 목표 주입] `{name}`에 목표 수익률 문구 포함 — 제거 필요")
        if name in ("hypotheses", "focus") and _TRADING_WORDS.search(txt):
            errors.append(f"[매매 규칙 유출] `{name}`에 목표가/밴드/대안 등 매매 용어 포함 — 제거 필요")

    # Check internal SSOT target price leakage in dynamic parts
    if ssot:
        s3 = ssot.get("section3") or {}
        leaked_targets = []
        for tk in ("base_auto", "bull_auto", "base_auto_a", "bull_auto_a"):
            tv = s3.get(tk)
            if tv and int(round(float(tv))) >= 1000:
                t_fmt = f"{int(round(float(tv))):,}"
                if t_fmt in dynamic_parts.get("focus", "") or t_fmt in dynamic_parts.get("hypotheses", ""):
                    leaked_targets.append(f"{tk}={t_fmt}")
        if leaked_targets:
            errors.append(f"[내부 목표가 유출] 동적 슬롯에 SSOT 목표가({', '.join(leaked_targets)})가 노출됨")

    # archetype mismatch on tasks & user-provided focus
    mods_def = arche.get("modules", {})
    for m in modules:
        if m not in mods_def:
            errors.append(f"[아키타입 미정] 모듈 `{m}`이 라이브러리에 없음 (사용 가능: {', '.join(mods_def)})")
            continue
        mis_focus = [w for w in mods_def[m].get("mismatch_terms", []) if w in dynamic_parts.get("focus", "")]
        if mis_focus:
            warns.append(f"[아키타입 불일치 의심] 추가 질문에 모듈 `{m}`과 무관한 용어 {mis_focus} 포함")
        mis_tasks = [w for w in mods_def[m].get("mismatch_terms", []) if len(modules) == 1 and w in dynamic_parts.get("tasks", "")]
        if mis_tasks:
            errors.append(f"[아키타입 오염] 모듈 `{m}` 과제에 타 업종 전용 용어 {mis_tasks} 혼입")

    # Bidirectional check on tasks
    task_lines = [ln.strip() for ln in dynamic_parts.get("tasks", "").splitlines() if ln.strip()]
    if task_lines and bidir:
        unidir = [ln[:55] for ln in task_lines if not any(bm in ln for bm in bidir)]
        if len(unidir) > len(task_lines) // 2:
            warns.append(f"[양방향성 점검] 단방향 질문 비중 높음 ({len(unidir)}/{len(task_lines)}건)")

    # Output schema check
    if full_body:
        for req_sec in ("### 부록 A. 주장 원장", "### 부록 B. 반대 증거 목록", "### 부록 C. 확인 불가 항목"):
            if req_sec not in full_body:
                errors.append(f"[출력 스키마 누락] `{req_sec}` 섹션이 프롬프트에서 누락됨")

    # facts-based sanity: does DART text suggest E/F but archetype differs?
    if facts:
        if len(set(_E_HINT.findall(facts))) >= 2 and "E" not in modules:
            warns.append("[업종 재확인] DART 원문에 금융업 지표(증권/보험/NCR 등)가 다수 — 모듈 `E`(금융) 지정 검토")
        if len(set(_F_HINT.findall(facts))) >= 2 and "F" not in modules:
            warns.append("[업종 재확인] DART 원문에 제약·바이오 지표(의약품/임상/약가 등)가 다수 — 모듈 `F`(제약·바이오) 지정 검토")
        for m in modules:
            mis = {w for w in mods_def.get(m, {}).get("mismatch_terms", []) if w in facts}
            if len(mis) >= 2:
                warns.append(f"[업종 재확인] DART 원문에 모듈 `{m}`과 어울리지 않는 용어 {sorted(mis)} 다수 — 이종 사업부면 `--extra-modules` 추가")
    else:
        warns.append("[팩트 슬롯 없음] DART 원문 발췌가 비어 있어 기업 고유 맥락이 약함 — dr_facts.md 보강 권장")
    return {"errors": errors, "warnings": warns}


# --------------------------------------------------------------------------------------
# Prompt assembly
# --------------------------------------------------------------------------------------
def _module_tasks_md(modules: list[str], arche: dict[str, Any], corp: str) -> tuple[str, str, list[str], str]:
    mods_def = arche.get("modules", {})
    blocks, flat, sources, nlm_parts = [], [], [], []
    for m in modules:
        md = mods_def.get(m)
        if not md:
            continue
        blocks.append(f"### 모듈 {m}: {md['name']}")
        for i, t in enumerate(md["tasks"], 1):
            q = t.replace("{corp}", corp)
            blocks.append(f"{i}. {q}")
            flat.append(q)
        for s in md.get("primary_sources", []):
            if s not in sources:
                sources.append(s)
        if md.get("notebooklm_keywords"):
            nlm_parts.append(md["notebooklm_keywords"])
    return "\n".join(blocks), "\n".join(flat), sources, "; ".join(nlm_parts)


def _neutralize_focus(focus: str) -> str:
    f = focus.strip()
    if not f:
        return ""
    if not any(k in f for k in ("반대", "양방향", "긍정·부정", "증거와")):
        f += " (긍정 증거와 부정 증거를 모두 제시하라)"
    return f


def _last_dr_date(comp_dir: str) -> Optional[str]:
    inbox = dr_dirs(comp_dir)["inbox"]
    dates = []
    for fn in os.listdir(inbox):
        m = _DATE_IN_NAME.search(fn)
        if fn.upper().startswith("DR_") and m:
            dates.append("-".join(m.groups()))
    return max(dates) if dates else None


def build_prompt(
    corp_name: str,
    comp_dir: str,
    kind: str,
    archetype: Optional[str] = None,
    extra_modules: Optional[str] = None,
    focus: str = "",
    since: Optional[str] = None,
    refresh_facts: bool = False,
) -> dict[str, Any]:
    kind = kind.lower()
    if kind not in PROMPT_KINDS:
        raise ValueError(f"kind must be one of {PROMPT_KINDS}")
    arche = load_archetypes()
    ssot = _load_ssot(comp_dir)
    code = ssot.get("stock_code") or (ssot.get("input_params") or {}).get("code") or "-"
    facts, facts_meta = load_or_build_facts(comp_dir, refresh=refresh_facts)
    modules, warns0, errs0 = resolve_modules(ssot, archetype, extra_modules, facts=facts, corp_name=corp_name)
    if facts_meta.get("broken_pdfs"):
        warns0.append(f"[손상/0바이트 PDF 감지] 1_Raw_Data 내 다운로드 실패 파일 제외됨: {facts_meta['broken_pdfs']}")
    tasks_md, tasks_flat, sources, nlm_kw = _module_tasks_md(modules, arche, corp_name)
    focus_n = _neutralize_focus(focus)
    today = datetime.now().strftime("%Y-%m-%d")
    principles = COMMON_PRINCIPLES.format(sources=" · ".join(sources) or "법정공시·정부통계·기업 공식 IR")
    facts_block = facts if facts else "(DART 원문 슬롯 없음 — 공개 자료로 사업 구조부터 확인하라)"
    hyps: list[tuple[str, str]] = []
    hyp_txt = ""

    head = f"[Deep Research 의뢰서 · {KIND_LABEL[kind]}] {corp_name} ({code}) — 작성일 {today}\n\n{COMMON_EXECUTION_BANNER}"
    if kind == "p1":
        body = f"""{head}

{principles}
## 1. 대상 기업 사실 정보
{facts_block}

## 2. 조사 과제
{tasks_md}

### 공통 과제
- 최근 3년간 {corp_name}에 대한 시장의 지배적 시각(컨센서스 내러티브)은 무엇이었고, 실제 실적·공시가 그 시각과 어긋난 사례가 있었는가?
- 이 기업의 가치를 크게 훼손할 수 있는 시나리오 3가지와, 각각을 조기에 포착할 관측 가능한 선행지표(데이터 출처 포함)를 제시하라.
{('- [추가 조사 요청] ' + focus_n) if focus_n else ''}

{OUTPUT_SCHEMA}"""
    elif kind == "p2":
        hyps = extract_active_hypotheses(comp_dir)
        if not hyps and not focus_n:
            raise ValueError("P2 레드팀은 thesis_log.md 활성 가설(H1~) 또는 --focus 가설 문장이 필요합니다.")
        hyp_lines = [f"- {hid}: \"{txt}\"" for hid, txt in hyps]
        if focus_n:
            hyp_lines.append(f"- H*: \"{focus.strip()}\"")
        hyp_txt = "\n".join(hyp_lines)
        body = f"""{head}

{principles}
## 1. 검증 대상 가설 (어떤 투자자가 세운 가설이며, 가격·목표치는 의도적으로 제외했다)
{hyp_txt}

## 2. 대상 기업 사실 정보 (요약)
{facts_block[:2500]}

## 3. 조사 과제 — 반증 전용
1. 각 가설이 **틀렸다는 것을 보여주는 증거만** 1차 출처 중심으로 수집하라. 지지 증거는 수집하지 마라.
2. 반증 증거가 없으면 해당 가설에 "반증 증거 발견 못 함"이라고 명시하라. 억지 반론·막연한 비관론은 금지한다.
3. 각 가설을 깨뜨릴 수 있는 **관측 가능한 선행지표와 임계값**(데이터 출처·발표 주기 포함)을 제시하라.
4. 가설들이 서로 같은 원인에 의존하고 있다면(상관된 가설) 그 공통 원인을 지적하라.
5. 업종 특성상 다음 관점에서의 반증을 우선 확인하라:
{tasks_md}

{OUTPUT_SCHEMA}
- 부록 A의 `방향` 열은 가설에 대한 영향(−: 반증, 중립: 판단 불가)으로 기록하라."""
    elif kind == "p3":
        since_d = since or _last_dr_date(comp_dir) or (ssot.get("generated_at") or "")[:10] or "최근 3개월"
        body = f"""{head}

{principles}
## 1. 대상 기업 사실 정보 (요약)
{facts_block[:2000]}

## 2. 조사 과제 — {since_d} 이후 변화분만
- {since_d} 이후 새로 발표된 사실만 조사하라: {corp_name}의 공시·실적·IR, 주요 고객·경쟁사의 발표, 정책·규제 확정 사항, 업계 공식 통계.
- 각 변화가 아래 업종 관점에서 긍정·부정·중립 중 무엇인지와 그 근거를 제시하라(이전 자료의 반복 요약 금지).
{tasks_md}
{('- [추가 조사 요청] ' + focus_n) if focus_n else ''}

{OUTPUT_SCHEMA}"""
    else:  # p4
        body = f"""{head}

{principles}
## 1. 대상 기업 사실 정보 (요약)
{facts_block[:2500]}

## 2. 조사 과제 — 의사결정 핵심 불확실성
- 이 기업에 대한 투자 판단(신규 매수·보유·관망)을 **어느 방향으로든** 바꿀 수 있는 핵심 불확실성 3가지를 선정하라.
- 각 불확실성에 대해: ① 현재까지의 증거(긍정·부정 각각), ② 해소 시점(이벤트·발표 일정), ③ 관측 가능한 지표와 데이터 출처를 제시하라.
- 업종 관점 참고:
{tasks_md}
{('- [추가 조사 요청] ' + focus_n) if focus_n else ''}

{OUTPUT_SCHEMA}"""

    dyn = {"hypotheses": hyp_txt, "focus": focus_n, "tasks": tasks_flat}
    lint = lint_prompt(dyn, modules, arche, facts, full_body=body, ssot=ssot)
    lint["errors"] = errs0 + lint["errors"]
    lint["warnings"] = warns0 + lint["warnings"]
    nlm_query = (
        f"{corp_name} ({code}) primary filings & global peer verification ({datetime.now().year}): "
        f"{nlm_kw or 'business segments, primary KPIs, competitive landscape, and downside risks'}"
        + (f" | Focus: {focus.strip()}" if focus.strip() else "")
    )
    return {
        "corp_name": corp_name,
        "code": code,
        "kind": kind,
        "modules": modules,
        "facts_meta": facts_meta,
        "hypotheses": hyps,
        "prompt": re.sub(r"\n{3,}", "\n\n", body).strip() + "\n",
        "notebooklm_deep_query": nlm_query,
        "lint": lint,
    }


USAGE_GUIDE = """[실행 방법 — 추가비용 0원 · Gemini AI Pro 앱]
 1) gemini.google.com 접속 → 새 채팅 (Custom Gem 사용 금지)
    · 설정에서 '개인 맥락/지난 대화 참조'를 끄거나 임시 채팅 사용 (과거 대화 낙관 편향 차단)
    · P1과 P2는 반드시 서로 다른 새 채팅에서 실행
 2) 도구/모드에서 [Deep Research] 선택 → 프롬프트 파일 내용 전체 붙여넣기
 3) 제시되는 '연구 계획'을 확인 — 업종과 무관한 항목(예: 소비재 기업인데 웨이퍼 조사)은 '계획 수정'으로 삭제 후 시작
 4) 완료 → [Google Docs로 내보내기] → 파일 › 다운로드 › Markdown(.md) 또는 PDF
 5) {inbox}\\DR_{KIND}_{DATE}.md 로 저장
 6) python ksa_orchestrator.py dr-ingest --corp-name {corp}
 (대안) 안티그래비티에서 'NotebookLM 딥리서치로 출처 확인해줘' → notebooks MCP research_start(mode='deep') 0원 출처 수집"""
