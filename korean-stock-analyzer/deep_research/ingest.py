"""
Deep Research Output Ingest & Claim-Level Credibility Verification (Zero-Cost).

Pipeline per claim (부록 A 주장 원장 or citation fallback):
  1. Source tier by URL domain (`source_registry.json`): S / A / B / C / X(no URL)
  2. Citation existence spot-check (S·A all, B 30% deterministic sample): fetch URL, confirm the number appears
  3. Independence: distinct registrable domains reporting the same value+unit (circular re-reporting collapsed)
  4. DART consistency: financial claims (매출/영업이익) compared with SSOT TTM / latest-quarter figures
  5. Freshness: >12M market data flagged stale
  -> Verdict: Verified / Partial / Unverified / Contradicted
Outputs: 2_Translated_DB/deep_research/dr_claims.json, dr_claims_verified.md, digest section text.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import ssl
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Optional
from urllib.parse import urlparse

DR_DIR = os.path.dirname(os.path.abspath(__file__))
_URL_RE = re.compile(r"https?://[^\s\)\]\>\|\"'`]+")
_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\((https?://[^\s\)]+)\)")
_FILE_DATE_RE = re.compile(r"(20\d{2})[.\-_]?(\d{2})[.\-_]?(\d{2})")
_FILE_KIND_RE = re.compile(r"(?:^|[_\-\s])(P[1-4])(?:[_\-\s.]|$)", re.I)
_SECOND_LEVEL = {"co.kr", "or.kr", "go.kr", "ac.kr", "re.kr", "ne.kr", "com.tw", "co.jp", "or.jp", "com.cn", "co.uk", "com.au", "europa.eu"}
VERDICT_ORDER = {"Contradicted": 0, "Verified": 1, "Partial": 2, "Unverified": 3}


def _extract_file_date_and_kind(filepath: str) -> tuple[str, str]:
    """Extract YYYYMMDD date and DR kind (P1~P4/DR) from filename (fallback to mtime)."""
    base = os.path.basename(filepath)
    m_dt = _FILE_DATE_RE.search(base)
    if m_dt:
        fdate = "".join(m_dt.groups())
    else:
        try:
            fdate = datetime.fromtimestamp(os.path.getmtime(filepath)).strftime("%Y%m%d")
        except Exception:
            fdate = "00000000"
    m_kd = _FILE_KIND_RE.search(base)
    fkind = m_kd.group(1).upper() if m_kd else "DR"
    return fdate, fkind


def _date_sort_key(item: dict[str, Any]) -> int:
    raw = str(item.get("file_date") or "").strip()
    return int(raw) if raw.isdigit() else 0


# --------------------------------------------------------------------------------------
# Registry / tiering
# --------------------------------------------------------------------------------------
def load_registry() -> dict[str, Any]:
    with open(os.path.join(DR_DIR, "source_registry.json"), "r", encoding="utf-8") as f:
        return json.load(f)


def host_of(url: str) -> str:
    try:
        h = (urlparse(url).hostname or "").lower()
    except Exception:
        return ""
    return h[4:] if h.startswith("www.") else h


def registrable_domain(host: str) -> str:
    parts = host.split(".")
    if len(parts) >= 3 and ".".join(parts[-2:]) in _SECOND_LEVEL:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def classify_url_tier(url: Optional[str], registry: Optional[dict[str, Any]] = None) -> str:
    if not url:
        return "X"
    reg = registry or load_registry()
    h = host_of(url)
    if not h:
        return "X"
    for tier in ("C", "S", "A", "B"):  # C first so blog.naver.com is not swallowed by naver.com rules
        for dom in reg["tiers"].get(tier, []):
            if h == dom or h.endswith("." + dom):
                return tier
    return reg.get("default_unknown_tier", "B")


# --------------------------------------------------------------------------------------
# Parsing DR outputs
# --------------------------------------------------------------------------------------
def read_dr_file(path: str) -> str:
    if path.lower().endswith(".pdf"):
        try:
            import pymupdf  # type: ignore
        except Exception:  # pragma: no cover
            import fitz as pymupdf  # type: ignore
        with pymupdf.open(path) as doc:
            parts = []
            for p in doc:
                parts.append(p.get_text())
                for ln in p.get_links() or []:  # keep hyperlink targets (Docs exports hide URLs behind text)
                    if ln.get("uri"):
                        parts.append(f" {ln['uri']} ")
            return "\n".join(parts)
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return f.read()


def _section(text: str, title_pat: str) -> str:
    m = re.search(rf"^#+\s*.*{title_pat}.*$", text, flags=re.M)
    if not m:
        m = re.search(rf"^\**\s*{title_pat}.*$", text, flags=re.M)
    if not m:
        return ""
    nxt = re.search(r"^#+\s+", text[m.end():], flags=re.M)
    return text[m.end(): m.end() + nxt.start()] if nxt else text[m.end():]


def _first_url(s: str) -> Optional[str]:
    m = _MD_LINK_RE.search(s)
    if m:
        return m.group(2).rstrip(".,;")
    m = _URL_RE.search(s)
    return m.group(0).rstrip(".,;") if m else None


def _clean_cell(c: str) -> str:
    c = _MD_LINK_RE.sub(lambda m: m.group(1) or m.group(2), c)
    return c.replace("**", "").replace("\\|", "/").strip()


def parse_claim_table(text: str) -> list[dict[str, Any]]:
    sec = _section(text, r"부록\s*A")
    if not sec:
        return []
    rows = []
    for ln in sec.splitlines():
        s = ln.strip()
        if not (s.startswith("|") and s.count("|") >= 6):
            continue
        raw_cells = [c for c in s.strip("|").split("|")]
        cells = [_clean_cell(c) for c in raw_cells]
        if not cells or re.fullmatch(r":?-{2,}:?", cells[0].replace(" ", "")) or cells[0] in ("ID", "id"):
            continue
        while len(cells) < 10:
            cells.append("")
        url = _first_url(s)
        rows.append(
            {
                "id": cells[0] or f"R{len(rows) + 1}",
                "claim": cells[1],
                "value": cells[2],
                "unit": cells[3],
                "as_of": cells[4],
                "source_name": cells[5],
                "published": cells[6],
                "url": url,
                "primary_flag": cells[8],
                "direction": cells[9] or "중립",
                "origin": "appendix_a",
            }
        )
    return rows


def parse_counter_evidence(text: str) -> list[dict[str, Any]]:
    sec = _section(text, r"부록\s*B")
    out = []
    for ln in sec.splitlines():
        s = ln.strip()
        if not re.match(r"^([-*•]|\d+[.)])\s+", s):
            continue
        out.append({"text": _clean_cell(re.sub(r"^([-*•]|\d+[.)])\s+", "", s))[:400], "url": _first_url(s)})
    return out


def parse_citation_fallback(text: str) -> list[dict[str, Any]]:
    """When the DR output ignored the schema: numbered source list + sentences with [n] markers and digits."""
    src_map: dict[str, str] = {}
    for m in re.finditer(r"^\s*\[?(\d{1,3})[\].)]\s+.*?(https?://\S+)", text, flags=re.M):
        src_map[m.group(1)] = m.group(2).rstrip(".,;)")
    rows = []
    for sent in re.split(r"(?<=[.!?。다])\s+", text):
        if not re.search(r"\d", sent) or len(sent) > 400:
            continue
        refs = re.findall(r"\[(\d{1,3})\]", sent)
        url = next((src_map[r] for r in refs if r in src_map), None) or _first_url(sent)
        if not url:
            continue
        num = re.search(r"\d[\d,]*(?:\.\d+)?\s*(%|억|조|만|배|개월|달러|원|USD|bn|B|M)?", sent)
        rows.append(
            {
                "id": f"F{len(rows) + 1}",
                "claim": re.sub(r"\s+", " ", sent).strip()[:300],
                "value": num.group(0).strip() if num else "",
                "unit": "",
                "as_of": "",
                "source_name": "",
                "published": "",
                "url": url,
                "primary_flag": "",
                "direction": "중립",
                "origin": "citation_fallback",
            }
        )
    return rows


# --------------------------------------------------------------------------------------
# Verification helpers
# --------------------------------------------------------------------------------------
def _num_variants(value: str) -> list[str]:
    m = re.search(r"-?\d[\d,]*(?:\.\d+)?", value or "")
    if not m:
        return []
    raw = m.group(0)
    plain = raw.replace(",", "")
    vs = {raw, plain}
    try:
        f = float(plain)
        if f.is_integer() and abs(f) >= 1000:
            vs.add(f"{int(f):,}")
        if "." in plain:
            vs.add(plain.rstrip("0").rstrip("."))
    except ValueError:
        pass
    return [v for v in vs if len(v.replace(",", "").replace(".", "").replace("-", "")) >= 2 or "." in v]


def _num_float(value: str) -> Optional[float]:
    m = re.search(r"-?\d[\d,]*(?:\.\d+)?", value or "")
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


_CACHE_TTL_DAYS = 7


def _load_fetch_cache(path: str) -> dict[str, Any]:
    if os.path.exists(path):
        try:
            return json.load(open(path, "r", encoding="utf-8"))
        except Exception:
            return {}
    return {}


def fetch_url_text(url: str, timeout: int = 10) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36",
            "Accept-Language": "ko,en;q=0.8",
        },
    )
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            ctype = r.headers.get("Content-Type", "")
            data = r.read(2_500_000)
            if "pdf" in ctype.lower() or url.lower().endswith(".pdf"):
                try:
                    import pymupdf  # type: ignore

                    with pymupdf.open(stream=data, filetype="pdf") as doc:
                        txt = " ".join(p.get_text() for p in doc)
                except Exception:
                    return {"status": r.status, "ok": True, "text": None, "note": "pdf_unparsed"}
            else:
                enc = r.headers.get_content_charset() or "utf-8"
                raw = data.decode(enc, errors="replace")
                raw = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw)
                txt = html.unescape(re.sub(r"<[^>]+>", " ", raw))
            return {"status": r.status, "ok": True, "text": re.sub(r"\s+", " ", txt)[:400_000]}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "ok": False, "text": None, "note": f"HTTP {e.code}"}
    except Exception as e:  # DNS / timeout / SSL
        msg = type(e).__name__
        dead = any(k in str(e).lower() for k in ("name or service", "getaddrinfo", "nodename", "no address"))
        return {"status": 0, "ok": False, "text": None, "note": msg, "dead": dead}


def _sampled(claim: dict[str, Any], pct: int = 30) -> bool:
    h = int(hashlib.md5(f"{claim.get('id')}|{claim.get('url')}".encode()).hexdigest(), 16)
    return (h % 100) < pct


_Q_PATTERNS = lambda y, q: [  # noqa: E731
    rf"{q}Q\s*'?{str(y)[2:]}\b", rf"{str(y)[2:]}\.?\s*{q}Q", rf"{y}\.?\s*{q}Q", rf"{y}년\s*{q}분기", rf"{q}Q{str(y)[2:]}",
]


def _ssot_fin_refs(ssot: dict[str, Any]) -> dict[str, Any]:
    s2 = ssot.get("section2") or {}
    refs: dict[str, Any] = {"rev": [], "op": [], "quarter": ssot.get("data_quarter"), "q_rev": None, "q_op": None}
    for k, bucket in (("curr_rev_ttm_eok", "rev"), ("mid_cycle_rev_eok", "rev"), ("curr_op_ttm_eok", "op"), ("mid_cycle_op_eok", "op")):
        if s2.get(k):
            refs[bucket].append(float(s2[k]))
    qs = s2.get("qoq_summary_str") or ""
    m1 = re.search(r"매출액\s*[\d,\.]+억→([\d,\.]+)억", qs)
    m2 = re.search(r"영업이익\s*[\d,\.]+억→([\d,\.]+)억", qs)
    if m1:
        refs["q_rev"] = float(m1.group(1).replace(",", ""))
        refs["rev"].append(refs["q_rev"])
    if m2:
        refs["q_op"] = float(m2.group(1).replace(",", ""))
        refs["op"].append(refs["q_op"])
    return refs


def _to_eok(value: str, unit: str, claim: str) -> Optional[float]:
    v = _num_float(value)
    if v is None:
        return None
    u = f"{unit} {value}"
    if "조" in u:
        return v * 10000
    if "억" in u:
        return v
    if "백만" in u:
        return v / 100
    if re.search(r"억\s*원", claim) and "%" not in u:
        return v
    return None


def dart_consistency(claim: dict[str, Any], refs: dict[str, Any]) -> Optional[str]:
    txt = claim.get("claim", "")
    metric = "op" if "영업이익" in txt else ("rev" if re.search(r"매출(액)?", txt) else None)
    if not metric or "%" in (claim.get("unit", "") + claim.get("value", "")):
        return None
    val = _to_eok(claim.get("value", ""), claim.get("unit", ""), txt)
    if val is None or val <= 0:
        return None
    if any(abs(val - r) / r <= 0.03 for r in refs[metric] if r):
        return "match"
    q = refs.get("quarter") or ""
    mq = re.match(r"(20\d{2})\.(\d)Q", q)
    if mq:
        y, qq = mq.groups()
        if any(re.search(p, txt + " " + claim.get("as_of", "")) for p in _Q_PATTERNS(y, qq)):
            ref = refs["q_op"] if metric == "op" else refs["q_rev"]
            if ref and abs(val - ref) / ref > 0.03:
                return "mismatch"
    return None


_FORECAST_OR_SHARE_RE = re.compile(r"(시장\s*전망|전망치|CAGR|TAM|시장\s*규모|점유율\s*1위|글로벌\s*점유율|예상치|성장할\s*전망)", re.I)
_CONCRETE_ACTION_RE = re.compile(r"(공시|계약\s*체결|수주\s*공시|착공|취득|소각|배당\s*결정|품목\s*허가|승인|재무제표|사업보고서|분기보고서|반기보고서)")
_CORP_IR_DOMAINS = {"samsung.com", "skhynix.com", "tsmc.com", "investor.tsmc.com", "micron.com", "intel.com", "appliedmaterials.com", "lamresearch.com", "asml.com", "tel.com", "kla.com", "nvidia.com"}
_PR_WIRE_DOMAINS = {"prnewswire.com", "businesswire.com", "globenewswire.com", "newswire.co.kr"}
_PEN_OR_SHARE_RE = re.compile(r"(침투율|보급률|점유율|전환율)")
_TAM_DENOM_RE = re.compile(r"(TAM|분모|전체\s*시장|출하량\s*기준|매출\s*기준|웨이퍼\s*기준|대수\s*기준|20\d{2}년\s*기준|글로벌\s*[가-힣A-Za-z]+\s*시장)", re.I)


def apply_conflict_and_tam_rules(claim: dict[str, Any], corp_name: str = "") -> list[str]:
    """
    Applies §5-1 conflict-of-interest adjustment and TAM denominator check:
      - Corporate self-IR / PR newswire claims about market forecasts or market share downgrade to Tier B.
      - Penetration / market-share (%) claims without explicit TAM scope/year set `tam_denominator_ok = False`.
    """
    notes: list[str] = []
    txt = f"{claim.get('claim', '')} {claim.get('source_name', '')} {claim.get('as_of', '')}"
    dom = claim.get("domain") or ""
    url_low = (claim.get("url") or "").lower()

    is_pr_or_self_ir = (
        dom in _PR_WIRE_DOMAINS
        or dom in _CORP_IR_DOMAINS
        or "/ir" in url_low
        or "newsroom" in url_low
        or (corp_name and corp_name in str(claim.get("source_name") or ""))
    )
    is_reg_filing = any(k in dom for k in ("dart.fss.or.kr", "kind.krx.co.kr", "sec.gov", "go.kr", "clinicaltrials.gov", "fda.gov"))
    if (
        not is_reg_filing
        and is_pr_or_self_ir
        and claim.get("tier") in ("S", "A")
        and _FORECAST_OR_SHARE_RE.search(txt)
        and not _CONCRETE_ACTION_RE.search(txt)
    ):
        claim["tier"] = "B"
        claim["conflict_downgraded"] = True
        notes.append("이해상충 보정(기업 자체 전망·점유율 → B등급 하향)")

    is_pct = "%" in f"{claim.get('unit', '')} {claim.get('value', '')}"
    if is_pct and _PEN_OR_SHARE_RE.search(txt):
        has_denom = bool(_TAM_DENOM_RE.search(txt) or (claim.get("as_of") and len(str(claim.get("as_of")).strip()) >= 4 and "기준" in txt))
        claim["tam_denominator_ok"] = has_denom
        if not has_denom:
            notes.append("분모(TAM 범위·연도·기준) 미명시 — S-Curve 할증 직접 채택 제한")
    else:
        claim["tam_denominator_ok"] = True
    return notes
def _age_months(s: str) -> Optional[int]:
    m = re.search(r"(20\d{2})[.\-/년\s]*(\d{1,2})?", s or "")
    if not m:
        return None
    y = int(m.group(1))
    mo = int(m.group(2)) if m.group(2) and 1 <= int(m.group(2)) <= 12 else 6
    now = datetime.now()
    return (now.year - y) * 12 + (now.month - mo)


# --------------------------------------------------------------------------------------
# Main verification
# --------------------------------------------------------------------------------------
def verify_claims(
    claims: list[dict[str, Any]],
    ssot: dict[str, Any],
    work_dir: str,
    offline: bool = False,
    sample_pct_b: int = 30,
) -> list[dict[str, Any]]:
    reg = load_registry()
    fresh_m = int((reg.get("freshness_months") or {}).get("market", 12))
    refs = _ssot_fin_refs(ssot)
    cache_path = os.path.join(work_dir, "url_fetch_cache.json")
    cache = _load_fetch_cache(cache_path)
    today = datetime.now()

    corp_name = str(ssot.get("corp_name") or "")
    pre_notes: dict[int, list[str]] = {}
    for idx_c, c in enumerate(claims):
        c["tier"] = classify_url_tier(c.get("url"), reg)
        c["domain"] = registrable_domain(host_of(c["url"])) if c.get("url") else ""
        pre_notes[idx_c] = apply_conflict_and_tam_rules(c, corp_name=corp_name)

    # independence groups (value+unit normalized)
    groups: dict[str, set[str]] = {}
    for c in claims:
        nv = _num_float(c.get("value", ""))
        if nv is None or not c["domain"] or c["tier"] in ("C", "X"):
            continue
        key = f"{nv:g}|{(c.get('unit') or '').strip()}"
        groups.setdefault(key, set()).add(c["domain"])

    to_fetch = []
    for c in claims:
        need = c["tier"] in ("S", "A") or (c["tier"] == "B" and _sampled(c, sample_pct_b))
        c["spot_checked"] = bool(need and c.get("url") and not offline)
        if c["spot_checked"]:
            ent = cache.get(c["url"])
            fresh = ent and (today - datetime.fromisoformat(ent["at"])).days <= _CACHE_TTL_DAYS
            if not fresh:
                to_fetch.append(c["url"])
    if to_fetch:
        uniq = list(dict.fromkeys(to_fetch))
        with ThreadPoolExecutor(max_workers=8) as ex:
            for u, res in zip(uniq, ex.map(fetch_url_text, uniq)):
                cache[u] = {"at": today.isoformat(timespec="seconds"), **res}
        # keep cache small: store text only for 7d, trimmed
        try:
            json.dump(cache, open(cache_path, "w", encoding="utf-8"), ensure_ascii=False)
        except Exception:
            pass

    for idx_c, c in enumerate(claims):
        notes: list[str] = list(pre_notes.get(idx_c, []))
        nv = _num_float(c.get("value", ""))
        key = f"{nv:g}|{(c.get('unit') or '').strip()}" if nv is not None else None
        c["independent_domains"] = len(groups.get(key, set())) if key else (1 if c["domain"] else 0)
        fetch = cache.get(c["url"]) if c.get("spot_checked") else None
        num_found: Optional[bool] = None
        if fetch:
            if fetch.get("ok") and fetch.get("text"):
                vars_ = _num_variants(c.get("value", ""))
                num_found = any(v in fetch["text"] for v in vars_) if vars_ else None
                c["fetch"] = "ok"
            elif fetch.get("ok"):
                c["fetch"] = "ok_unparsed"
            elif fetch.get("status") in (404, 410) or fetch.get("dead"):
                c["fetch"] = "dead"
            else:
                c["fetch"] = f"blocked({fetch.get('note') or fetch.get('status')})"
        else:
            c["fetch"] = "not_checked"
        c["number_in_source"] = num_found
        dc = dart_consistency(c, refs)
        c["dart_check"] = dc
        age = _age_months(c.get("published") or c.get("as_of") or "")
        c["stale"] = bool(age is not None and age > fresh_m)

        tier = c["tier"]
        if dc == "mismatch":
            verdict = "Contradicted"
            notes.append("DART 확정치와 3% 초과 불일치")
        elif tier == "X" or c["fetch"] == "dead":
            verdict = "Unverified"
            notes.append("인용 실재성 실패(URL 없음/소멸) — 폐기")
            c["tier"] = "X"
        elif tier == "C":
            verdict = "Unverified"
            notes.append("C등급 — 센티먼트 참고만, 수치 사용 금지")
        elif dc == "match":
            verdict = "Verified"
            notes.append("DART 확정치 ±3% 정합")
        elif tier == "S":
            if num_found is False:
                verdict = "Partial"
                notes.append("원문에서 수치 미발견 — 수동 확인 필요")
            elif c["fetch"].startswith("blocked") or c["fetch"] == "not_checked":
                verdict = "Partial" if c["fetch"] != "not_checked" or not offline else "Partial"
                notes.append("원문 접속 확인 불가 — 수동 확인 필요")
            else:
                verdict = "Verified"
        elif tier == "A":
            if num_found:
                verdict = "Verified"
            elif c["independent_domains"] >= 2:
                verdict = "Verified"
                notes.append("독립 출처 2개 이상")
            else:
                verdict = "Partial"
                notes.append("단일 A등급 출처·원문 수치 미확인")
        else:  # B
            if num_found is False:
                verdict = "Unverified"
                notes.append("표본 점검에서 원문 수치 미발견")
            elif c["independent_domains"] >= 2:
                verdict = "Verified"
                notes.append("독립 B출처 2개 이상(재인용 묶음 후)")
            else:
                verdict = "Unverified"
                notes.append("단일 2차 출처 — 원출처 확인 전 수치 사용 금지")
        if c["stale"] and verdict == "Verified":
            verdict = "Partial"
            notes.append(f"구데이터(>{fresh_m}개월)")
        if c.get("tam_denominator_ok") is False and verdict == "Verified":
            verdict = "Partial"
        c["verdict"] = verdict
        c["notes"] = "; ".join(notes)
    claims.sort(
        key=lambda x: (
            VERDICT_ORDER.get(x["verdict"], 9),
            "SABCX".find(x["tier"]),
            -_date_sort_key(x),
        )
    )
    return claims


# --------------------------------------------------------------------------------------
# Reporting
# --------------------------------------------------------------------------------------
def _md_row(c: dict[str, Any]) -> str:
    def esc(s: Any) -> str:
        return str(s or "").replace("|", "/").replace("\n", " ")[:160]

    url = c.get("url") or ""
    return (
        f"| `DR:{c['id']}` | {esc(c['claim'])} | {esc(c.get('value'))} {esc(c.get('unit'))} | {esc(c.get('as_of') or c.get('published'))} | "
        f"**{c['tier']}** | {c.get('independent_domains', 0)} | {esc(c.get('fetch'))} | {esc(c.get('direction'))} | {esc(c['notes'])} | {esc(url)} |"
    )


def render_report(corp: str, files: list[str], claims: list[dict[str, Any]], counters: list[dict[str, Any]]) -> str:
    cnt = {k: sum(1 for c in claims if c["verdict"] == k) for k in VERDICT_ORDER}
    tiers = {t: sum(1 for c in claims if c["tier"] == t) for t in "SABCX"}
    hdr = "| 근거 ID | 주장 | 수치 | 기준시점 | 등급 | 독립출처 | 원문점검 | 방향 | 판정 사유 | URL |\n|---|---|---|---|:-:|:-:|---|:-:|---|---|"
    lines = [
        f"# 🔬 [{corp}] Deep Research 주장 단위 검증 결과",
        f"> 생성: {datetime.now().strftime('%Y-%m-%d %H:%M')} | 원본: {', '.join(os.path.basename(f) for f in files)}",
        f"> 판정: ✅ Verified {cnt['Verified']} · 🟡 Partial {cnt['Partial']} · ⛔ Unverified {cnt['Unverified']} · ❌ Contradicted {cnt['Contradicted']} | 등급: S {tiers['S']} · A {tiers['A']} · B {tiers['B']} · C {tiers['C']} · X {tiers['X']}",
        "",
        "## 사용 규칙",
        "- **SSOT·밸류에이션 플래그 근거**(`--penetration-source \"DR:<ID>\"`, `--slope-evidence`, `--lead-kpi-gate`)로는 **Verified + S/A 등급**만 인용 가능.",
        "- Partial은 보고서 서술에서 `(DR 부분검증)` 꼬리표와 함께 정성 근거로만, Unverified/X는 **수치 인용 금지**.",
        "- Contradicted와 부록 B 반대 증거는 Phase 2 레드팀·블라인드 대조표에 **반드시 1개 이상 인용**.",
        "",
    ]
    sections = [
        ("❌ Contradicted (DART 불일치 — 레드팀 필수 검토)", "Contradicted"),
        ("✅ Verified", "Verified"),
        ("🟡 Partial (수동 확인 후 정성 근거로만)", "Partial"),
        ("⛔ Unverified / X (수치 사용 금지)", "Unverified"),
    ]
    for title, v in sections:
        rows = [c for c in claims if c["verdict"] == v]
        lines.append(f"## {title} — {len(rows)}건")
        if rows:
            lines.append(hdr)
            lines.extend(_md_row(c) for c in rows)
        lines.append("")
    lines.append(f"## ⚖️ 부록 B 반대 증거 — {len(counters)}건")
    for ce in counters:
        lines.append(f"- [{classify_url_tier(ce.get('url'))}] {ce['text']}")
    if not counters:
        lines.append("- (반대 증거 없음 — 프롬프트 스키마 미준수 가능성. P2 레드팀 실행 권장)")
    return "\n".join(lines) + "\n"


def render_digest_section(claims: list[dict[str, Any]], counters: list[dict[str, Any]], max_chars: int = 6500) -> str:
    """Compact digest block with recency-first ordering, deduplication, and ≥25% counter-evidence quota."""
    def _recency_tier_key(c: dict[str, Any]) -> tuple[int, int]:
        return (-_date_sort_key(c), "SABCX".find(str(c.get("tier") or "X")))

    neg = sorted(
        [c for c in claims if c["verdict"] == "Contradicted" or str(c.get("direction", "")).strip() in ("−", "-", "부정")],
        key=_recency_tier_key,
    )
    neg_ids = {id(c) for c in neg}
    pos = sorted(
        [c for c in claims if c["verdict"] == "Verified" and id(c) not in neg_ids and c["tier"] in ("S", "A", "B")],
        key=_recency_tier_key,
    )
    part = sorted(
        [c for c in claims if c["verdict"] == "Partial" and id(c) not in neg_ids],
        key=_recency_tier_key,
    )
    out = ["| 근거 ID | 판정 | 등급 | 방향 | 주장 (수치) |", "|---|:-:|:-:|:-:|---|"]

    def row(c: dict[str, Any]) -> str:
        return f"| `DR:{c['id']}` | {c['verdict']} | {c['tier']} | {c.get('direction', '')} | {str(c['claim'])[:150].replace('|', '/')} ({c.get('value', '')}{c.get('unit', '')}) |"

    budget_pos = max(1, int(len(pos) + len(part)))
    neg_quota = max(len(neg), int(0.25 * (budget_pos + len(counters))) + 1)

    dedup_chosen: list[dict[str, Any]] = []
    seen_claim_sig: set[str] = set()
    for c in (neg[:neg_quota] + pos + part):
        sig = re.sub(r"\s+", " ", f"{str(c.get('claim', ''))[:90]}|{c.get('value', '')}|{c.get('unit', '')}").strip().lower()
        if sig in seen_claim_sig:
            continue
        seen_claim_sig.add(sig)
        dedup_chosen.append(c)

    sorted_counters = sorted(
        counters,
        key=lambda ce: (-_date_sort_key(ce), "SABCX".find(str(ce.get("tier") or classify_url_tier(ce.get("url"))))),
    )
    ce_lines: list[str] = []
    seen_ce: set[str] = set()
    for ce in sorted_counters:
        norm_t = re.sub(r"\s+", " ", str(ce.get("text") or "")).strip().lower()[:140]
        if not norm_t or norm_t in seen_ce:
            continue
        seen_ce.add(norm_t)
        ce_tier = ce.get("tier") or classify_url_tier(ce.get("url"))
        ce_lines.append(f"- [반대증거·{ce_tier}] {ce['text'][:200]}")

    body = "\n".join(out + [row(c) for c in dedup_chosen])
    txt = body + ("\n\n**부록 B 반대 증거**\n" + "\n".join(ce_lines) if ce_lines else "")
    if len(txt) > max_chars:
        txt = txt[:max_chars].rsplit("\n", 1)[0] + "\n…(이하 생략 — 전체는 dr_claims_verified.md)"
    return txt


def ingest_company(comp_dir: str, corp: str, ssot: dict[str, Any], offline: bool = False, files: Optional[list[str]] = None) -> dict[str, Any]:
    inbox = os.path.join(comp_dir, "1_Raw_Data", "deep_research")
    work = os.path.join(comp_dir, "2_Translated_DB", "deep_research")
    os.makedirs(work, exist_ok=True)
    if files is None:
        files = sorted(
            os.path.join(inbox, f)
            for f in (os.listdir(inbox) if os.path.isdir(inbox) else [])
            if os.path.isfile(os.path.join(inbox, f))
            and f.lower().endswith((".md", ".txt", ".pdf"))
            and not f.startswith("README")
        )
    all_claims: list[dict[str, Any]] = []
    counters: list[dict[str, Any]] = []
    per_file = []
    for fp in files:
        txt = read_dr_file(fp)
        fdate, fkind = _extract_file_date_and_kind(fp)
        tag = re.sub(r"[^A-Za-z0-9]", "", os.path.splitext(os.path.basename(fp))[0])[-14:]
        rows = parse_claim_table(txt)
        mode = "appendix_a"
        if not rows:
            rows = parse_citation_fallback(txt)
            mode = "citation_fallback"
        for r in rows:
            r["id"] = f"{tag}-{r['id']}"
            r["file"] = os.path.basename(fp)
            r["file_date"] = fdate
            r["dr_kind"] = fkind
        ce = parse_counter_evidence(txt)
        for ce_it in ce:
            ce_it["tier"] = classify_url_tier(ce_it.get("url"))
            ce_it["file"] = os.path.basename(fp)
            ce_it["file_date"] = fdate
            ce_it["dr_kind"] = fkind
        per_file.append(
            {
                "file": os.path.basename(fp),
                "file_date": fdate,
                "dr_kind": fkind,
                "claims": len(rows),
                "counter": len(ce),
                "mode": mode,
            }
        )
        all_claims.extend(rows)
        counters.extend(ce)
    claims = verify_claims(all_claims, ssot, work, offline=offline)
    counters.sort(key=lambda ce: (-_date_sort_key(ce), "SABCX".find(str(ce.get("tier") or "X"))))
    report = render_report(corp, files, claims, counters)
    with open(os.path.join(work, "dr_claims_verified.md"), "w", encoding="utf-8") as f:
        f.write(report)
    with open(os.path.join(work, "dr_claims.json"), "w", encoding="utf-8") as f:
        json.dump(
            {"generated_at": datetime.now().isoformat(timespec="seconds"), "files": per_file, "claims": claims, "counter_evidence": counters},
            f,
            ensure_ascii=False,
            indent=2,
        )
    digest_txt = render_digest_section(claims, counters)
    with open(os.path.join(work, "dr_digest_section.md"), "w", encoding="utf-8") as f:
        f.write(digest_txt + "\n")
    try:
        from .anti_bias import sync_dr_claims_to_ledger

        ledger = sync_dr_claims_to_ledger(comp_dir, corp, claims, counters)
    except Exception:
        ledger = {}
    return {"files": per_file, "claims": claims, "counter_evidence": counters, "ledger_summary": ledger.get("summary") if isinstance(ledger, dict) else {}}


def lookup_verified_claim(comp_dir: str, claim_id: str) -> Optional[dict[str, Any]]:
    p = os.path.join(comp_dir, "2_Translated_DB", "deep_research", "dr_claims.json")
    if not os.path.exists(p):
        return None
    try:
        data = json.load(open(p, "r", encoding="utf-8"))
    except Exception:
        return None
    cid = claim_id.replace("DR:", "").strip()
    found = next((dict(c) for c in data.get("claims", []) if c.get("id") == cid), None)
    if found is not None:
        try:
            from .anti_bias import check_evidence_id_expired

            expired, exp_msg = check_evidence_id_expired(comp_dir, f"DR:{cid}")
            found["ttl_expired"] = expired
            if exp_msg:
                found["ttl_note"] = exp_msg
        except Exception:
            found["ttl_expired"] = False
    return found
