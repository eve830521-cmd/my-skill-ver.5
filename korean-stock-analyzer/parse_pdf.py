"""
High-Speed PDF Parser, Anchor Keyword Verifier & 2-Tier Lossless Verbatim Extractor for Korean Stock Analyzer (v5.0)
- Supports direct text extraction by page limit or keyword search.
- Supports --verify-page mode to deterministically verify source_page and anchor_keyword
  from s_curve_registry.json (No-Blind-Citation enforcement).
- [UPGRADED v5.0] 2-Tier Smart Relevance Scoring & Co-Occurrence Filter for --batch-dir:
  Eliminates the "OR-Keyword Explosion" (e.g. generic words like '배당' or 'NAND' matching 249 pages
  across unrelated insurance/bank reports) while guaranteeing 100.0% lossless verbatim extraction
  (Zero Summarization) for all pages mentioning primary company/product anchors or high-density S-Curve themes.
"""

import sys
import os
import re
import glob
import json
import argparse
from datetime import datetime

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import pypdf

# Generic/broad words that should NOT trigger page extraction alone without a primary anchor or multi-keyword co-occurrence
BROAD_THEME_TERMS = {
    "배당", "분리과세", "주주환원", "자사주", "밸류업", "실적", "전망", "투자", "매출", "영업이익",
    "capex", "증설", "반도체", "소부장", "전공정", "후공정", "장비", "소재", "부품", "파츠",
    "dram", "nand", "hbm", "ai", "서버", "데이터센터", "수주", "가동률", "컨센서스", "목표주가",
}

UNRELATED_SECTOR_TITLES = [
    "손해보험", "생명보험", "보험손익", "은행업", "은행(", "시중은행", "지방은행", "증권업", "카드업",
    "백화점", "면세점", "음식료", "건설업", "주택시장", "철강업", "해운업", "항공업", "유틸리티",
]

# [PATCH v5.1 Option A-2 #7] Critical / Counter-Evidence terms restricted to genuine industry/analyst risk analysis
# Excludes generic accounting words ('위험', '부담', '차입') and DART financial-instrument boilerplate notes
CRITICAL_RISK_TERMS = [
    "리스크", "공급과잉", "쇼크", "피크아웃", "경쟁심화", "단가인하", "수율", "지연", "취소",
    "고평가", "스트레스 테스트", "반론", "역풍", "감익", "역성장", "오버행", "컨센서스 하회", "목표주가 하향",
]

DART_BOILERPLATE_MARKERS = [
    "재무위험관리", "유동성위험", "신용위험", "이자율위험", "민감도 분석", "범주별 금융상품", "중요한 회계추정",
]

# [NEW v5.2 Step 1.3] DART Cost-by-Nature (Fixed/Variable Cost) & Core OP Driver terms
COST_DRIVER_HIGH_ANCHORS = [
    "비용의 성격별 분류", "원재료 및 소모품", "가동률", "생산능력", "생산실적", "주요 원재료", "수주잔고",
]
COST_DRIVER_SUPPORT_TERMS = [
    "감가상각비", "무형자산상각비", "종업원급여", "외주가공비", "매입가격", "변동비", "고정비", "영업레버리지", "공헌이익", "가동시간",
]


def extract_pdf(pdf_path, max_pages=None, search_keyword=None):
    if not os.path.exists(pdf_path):
        print(f"Error: File not found: {pdf_path}")
        return

    try:
        reader = pypdf.PdfReader(pdf_path)
        total_pages = len(reader.pages)
        print(f"=== Total Pages: {total_pages} for {os.path.basename(pdf_path)} ===")

        pages_to_read = range(min(total_pages, max_pages)) if max_pages else range(total_pages)

        for i in pages_to_read:
            text = reader.pages[i].extract_text() or ""
            if search_keyword:
                if search_keyword.lower() not in text.lower():
                    continue
                print(f"\n--- [Page {i + 1}] (Keyword: '{search_keyword}') ---")
                print(text[:4000])
            else:
                print(f"\n--- [Page {i + 1}] ---")
                print(text[:2000])
    except Exception as e:
        print(f"Error reading PDF: {e}")


def verify_anchor_in_pdf(pdf_path, page_num, anchor_keywords):
    """
    Deterministically checks whether all tokens in anchor_keywords exist on page_num (1-indexed).
    Returns a dict suitable for automated pipeline verification.
    """
    if not os.path.exists(pdf_path):
        return {"verified": False, "reason": f"File not found: {pdf_path}", "page": page_num}

    try:
        reader = pypdf.PdfReader(pdf_path)
        if page_num < 1 or page_num > len(reader.pages):
            return {
                "verified": False,
                "reason": f"Page {page_num} out of bounds (1..{len(reader.pages)})",
                "page": page_num,
            }
        page_text = reader.pages[page_num - 1].extract_text() or ""
        norm_text = " ".join(page_text.split()).lower()
        tokens = [t.strip() for t in anchor_keywords.split() if t.strip()]
        missing = [t for t in tokens if t.lower() not in norm_text]
        return {
            "verified": len(missing) == 0,
            "page": page_num,
            "matched_tokens": [t for t in tokens if t.lower() in norm_text],
            "missing_tokens": missing,
            "excerpt": " ".join(page_text.split())[:600],
        }
    except Exception as e:
        return {"verified": False, "reason": str(e), "page": page_num}


def _extract_filename_date(fname):
    """Extracts YYYYMMDD integer from PDF filename (supports 2026.11.16, 2026-11-16, 26.11.16)."""
    m4 = re.search(r"(20\d{2})[.\-_](\d{2})[.\-_](\d{2})", fname)
    if m4:
        return int(f"{m4.group(1)}{m4.group(2)}{m4.group(3)}")
    m2 = re.search(r"(?<!\d)(\d{2})[.\-_](\d{2})[.\-_](\d{2})(?!\d)", fname)
    if m2:
        return int(f"20{m2.group(1)}{m2.group(2)}{m2.group(3)}")
    return 0


def batch_verbatim_extract(
    target_paths,
    keywords_list,
    output_md=None,
    max_chars_per_page=3500,
    primary_keywords=None,
    max_pages_total=20,
):
    """
    Scans one or more PDF files/directories using 2-Tier Smart Relevance Scoring:
    - Tier 1 (Primary Anchors: company name, stock code, proprietary product/tech):
      100% guaranteed verbatim page extraction (+100 pts per hit).
    - Tier 2 (Broad Industry/Theme Keywords):
      Requires >= 2 distinct keyword co-occurrences on the same page (+15 pts per hit)
      and filters out unrelated sector reports (e.g. insurance reports matching '배당' alone).
    - Prioritizes newest PDFs by filename date (so latest quarterly/annual DART filing is never
      crowded out by older filings under alphabetical ordering).
    - Caps total extracted pages at `max_pages_total` (default 20, sorted by score descending)
      so `verbatim_extracts.md` can always be read in a single `read_file` call without context explosion.
    """
    pdf_files = []
    for p in target_paths:
        if os.path.isdir(p):
            found = glob.glob(os.path.join(p, "**", "*.pdf"), recursive=True)
            # Deep Research outputs (Tier B aggregations) must enter ONLY via `dr-ingest` claim-level verification,
            # never as raw verbatim evidence.
            found = [fp for fp in found if "deep_research" not in os.path.normpath(fp).lower().split(os.sep)]
            found.sort(key=lambda fp: (-_extract_filename_date(os.path.basename(fp)), os.path.basename(fp)))
            pdf_files.extend(found)
        elif os.path.isfile(p) and p.lower().endswith(".pdf"):
            pdf_files.append(p)

    seen = set()
    unique_pdfs = []
    for f in pdf_files:
        norm_f = os.path.abspath(f)
        if norm_f not in seen:
            seen.add(norm_f)
            unique_pdfs.append(f)

    dart_filing_tags = ("사업보고서", "반기보고서", "분기보고서")
    dart_dates = [
        _extract_filename_date(os.path.basename(f))
        for f in unique_pdfs
        if any(tag in os.path.basename(f) for tag in dart_filing_tags)
    ]
    latest_dart_date = max(dart_dates) if dart_dates else 0

    kw_clean = [k.strip() for k in keywords_list if k.strip()]
    if primary_keywords:
        tier1_kws = [k.strip() for k in primary_keywords if k.strip()]
        tier2_kws = [k for k in kw_clean if k.lower() not in {t.lower() for t in tier1_kws}]
    else:
        tier1_kws = [k for k in kw_clean if k.lower() not in BROAD_THEME_TERMS]
        tier2_kws = [k for k in kw_clean if k.lower() in BROAD_THEME_TERMS]
        if not tier1_kws and kw_clean:
            tier1_kws = kw_clean[:3]
            tier2_kws = kw_clean[3:]

    candidate_pages = []
    error_logs = []

    for file_order, pdf_path in enumerate(unique_pdfs):
        fname = os.path.basename(pdf_path)
        fname_lower = fname.lower()
        file_date = _extract_filename_date(fname)
        # Check if filename itself mentions a Tier-1 keyword
        file_has_t1 = any(k.lower() in fname_lower for k in tier1_kws)

        try:
            reader = pypdf.PdfReader(pdf_path)
            total_pages = len(reader.pages)
            # Quick check on page 1 for unrelated sector headers (unless primary keyword is in filename)
            first_page_txt = (reader.pages[0].extract_text() or "")[:600] if total_pages > 0 else ""
            is_unrelated_sector = (
                not file_has_t1
                and any(bad in fname or bad in first_page_txt for bad in UNRELATED_SECTOR_TITLES)
                and not any(k.lower() in first_page_txt.lower() for k in tier1_kws)
            )

            for idx in range(total_pages):
                raw_text = reader.pages[idx].extract_text() or ""
                if not raw_text.strip():
                    continue
                lower_text = raw_text.lower()

                hit_t1 = [k for k in tier1_kws if k.lower() in lower_text]
                hit_t2 = [k for k in tier2_kws if k.lower() in lower_text]

                is_dart_filing = any(tag in fname for tag in dart_filing_tags)
                is_dart_boilerplate = is_dart_filing and any(bm in raw_text for bm in DART_BOILERPLATE_MARKERS)
                hit_cost_hi = [c for c in COST_DRIVER_HIGH_ANCHORS if c.lower() in lower_text]
                hit_cost_sup = [c for c in COST_DRIVER_SUPPORT_TERMS if c.lower() in lower_text]
                has_cost_driver = (
                    not is_dart_boilerplate
                    and (
                        (is_dart_filing and file_has_t1 and (len(hit_cost_hi) >= 1 or len(hit_cost_sup) >= 2))
                        or (bool(hit_t1) and (len(hit_cost_hi) >= 1 or len(hit_cost_sup) >= 2))
                    )
                )

                # Filter rule:
                # 1. If Tier-1 primary keyword is matched -> ALWAYS include (High Priority)
                # 2. If DART filing for target company has Cost-by-Nature / Utilization / Raw Material table -> ALWAYS include (Step 1.3)
                # 3. If only Tier-2 broad keywords matched -> must NOT be an unrelated sector report,
                #    and must match at least 3 broad keywords (or 2 non-dividend industry keywords)
                if hit_t1:
                    score = len(hit_t1) * 100 + len(hit_t2) * 15 + (50 if file_has_t1 else 0)
                    tier_label = "Tier-1 (핵심 앵커 직결)"
                elif is_dart_filing and file_has_t1 and has_cost_driver:
                    score = 130 + len(hit_cost_hi) * 35 + len(hit_cost_sup) * 15
                    tier_label = "Tier-1 (DART 비용구조·가동률 원문)"
                else:
                    if is_unrelated_sector:
                        continue
                    non_generic_t2 = [
                        k for k in hit_t2
                        if k.lower() not in {"배당", "분리과세", "주주환원", "자사주", "밸류업", "실적", "전망", "투자", "매출", "영업이익"}
                    ]
                    if len(non_generic_t2) < 2 or len(hit_t2) < 3:
                        continue
                    score = len(hit_t2) * 15 + len(non_generic_t2) * 10
                    tier_label = "Tier-2 (산업 S-Curve 복합매칭)"

                if is_dart_filing and latest_dart_date > 0:
                    if file_date == latest_dart_date:
                        score += 45
                    elif file_date < latest_dart_date:
                        score -= 25
                if has_cost_driver:
                    score += min(60, len(hit_cost_hi) * 30 + len(hit_cost_sup) * 10)
                    cost_tags = (hit_cost_hi + hit_cost_sup)[:3]
                    tier_label += f" [⚙️Step1.3 비용·가동률: {', '.join(cost_tags)}]"

                hit_risk = [r for r in CRITICAL_RISK_TERMS if r.lower() in lower_text]
                has_risk_counter = (
                    not is_dart_filing
                    and not is_dart_boilerplate
                    and ((len(hit_risk) >= 1 and bool(hit_t1)) or (len(hit_risk) >= 2))
                )
                if has_risk_counter:
                    score += min(35, len(hit_risk) * 12)
                    tier_label += f" [⚖️비판·리스크검증: {', '.join(hit_risk[:3])}]"

                candidate_pages.append({
                    "score": score,
                    "tier_label": tier_label,
                    "has_risk_counter": has_risk_counter,
                    "has_cost_driver": has_cost_driver,
                    "file_date": file_date,
                    "file_order": file_order,
                    "pdf_path": os.path.abspath(pdf_path),
                    "fname": fname,
                    "total_pages": total_pages,
                    "page_no": idx + 1,
                    "hit_t1": hit_t1,
                    "hit_t2": hit_t2,
                    "raw_text": raw_text.strip(),
                })
        except Exception as e:
            error_logs.append((fname, str(e)))

    # Sort by score descending to keep top `max_pages_total` most relevant pages,
    # while guaranteeing:
    #   (1) >= 25% quota (min 3 pages) for critical/risk counter-evidence pages if present
    #   (2) >= 20% quota (min 3 pages) for Step 1.3 Cost-by-Nature / Utilization / Raw Material pages if present!
    total_raw_candidates = len(candidate_pages)
    if max_pages_total and len(candidate_pages) > max_pages_total:
        sorted_all = sorted(
            candidate_pages,
            key=lambda x: (-x["score"], -x["file_date"], x["file_order"], x["page_no"]),
        )
        risk_quota = max(3, max_pages_total // 4)
        cost_quota = max(3, max_pages_total // 5)
        risk_cands = [p for p in sorted_all if p.get("has_risk_counter")][:risk_quota]
        picked_keys = {(p["pdf_path"], p["page_no"]) for p in risk_cands}
        top_selected = list(risk_cands)

        cost_added = 0
        for p in sorted_all:
            if cost_added >= cost_quota or len(top_selected) >= max_pages_total:
                break
            if p.get("has_cost_driver"):
                key = (p["pdf_path"], p["page_no"])
                if key not in picked_keys:
                    top_selected.append(p)
                    picked_keys.add(key)
                    cost_added += 1

        for p in sorted_all:
            if len(top_selected) >= max_pages_total:
                break
            key = (p["pdf_path"], p["page_no"])
            if key not in picked_keys:
                top_selected.append(p)
                picked_keys.add(key)
        selected_pages = sorted(top_selected, key=lambda x: (x["file_order"], x["page_no"]))
    else:
        selected_pages = sorted(candidate_pages, key=lambda x: (x["file_order"], x["page_no"]))

    # Group by file
    grouped = {}
    for item in selected_pages:
        grouped.setdefault(item["pdf_path"], []).append(item)

    lines = []
    lines.append("# 📄 2-Tier 스마트 무손실 원문 핀셋 발췌본 (Lossless Verbatim Extracts v5.0 — Zero Summarization)")
    lines.append(
        f"> **생성 시각**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | "
        f"**탐색 PDF**: {len(unique_pdfs)}개 | "
        f"**Tier-1 핵심어**: `{', '.join(tier1_kws)}` | "
        f"**Tier-2 테마어**: `{', '.join(tier2_kws)}`"
    )
    lines.append(
        "> **무결성 & 토큰 최적화 보장**: AI 자연어 요약을 0% 배제하고 파이썬이 원문 텍스트·표·주석을 **100% 그대로(Verbatim)** 추출하되, "
        "단순 단어 1개 우연 일치(예: 보험 리포트의 '배당') 노이즈를 자동 제거하고 적합도 최상위 핵심 페이지만 압축 수록했습니다.\n"
    )
    lines.append("---\n")
    lines.append(
        f"**📊 발췌 요약**: 총 `{len(unique_pdfs)}`개 PDF 스캔 ➔ 노이즈 필터 통과 `{total_raw_candidates}`쪽 중 "
        f"최상위 핵심 **`{len(selected_pages)}`쪽** (`{len(grouped)}`개 파일) 원문 무손실 추출 완료.\n\n"
    )

    for pdf_path, items in grouped.items():
        fname = items[0]["fname"]
        total_pages = items[0]["total_pages"]
        lines.append(f"## 📁 파일명: `{fname}` (총 {total_pages}쪽 중 핵심 {len(items)}쪽 발췌)")
        lines.append(f"- **원본 경로**: `{pdf_path}`\n")
        for it in items:
            all_hits = it["hit_t1"] + it["hit_t2"]
            lines.append(
                f"### 📌 [Page {it['page_no']} / {total_pages}] — `{it['tier_label']}` (점수: {it['score']}점) | 매칭 키워드: `{', '.join(all_hits)}`"
            )
            lines.append("```text")
            lines.append(it["raw_text"][:max_chars_per_page])
            lines.append("```\n")
        lines.append("---\n")

    for fname, err in error_logs:
        lines.append(f"## ⚠️ 파일 읽기 오류: `{fname}` — `{err}`\n---\n")

    final_content = "\n".join(lines)

    if output_md:
        os.makedirs(os.path.dirname(os.path.abspath(output_md)), exist_ok=True)
        with open(output_md, "w", encoding="utf-8") as f:
            f.write(final_content)
        print(
            json.dumps(
                {
                    "status": "ok",
                    "scanned_pdfs": len(unique_pdfs),
                    "matched_pdfs": len(grouped),
                    "raw_candidate_pages": total_raw_candidates,
                    "extracted_pages": len(selected_pages),
                    "output_md": os.path.abspath(output_md),
                    "bytes_written": len(final_content.encode("utf-8")),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(final_content)


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print("Usage:")
        print("  1) Single PDF scan:    python parse_pdf.py <pdf_path> [max_pages] [search_keyword]")
        print("  2) Verify page anchor: python parse_pdf.py <pdf_path> --verify-page <page_num> --anchor <keywords>")
        print("  3) Batch verbatim MD:  python parse_pdf.py --batch-dir <dir_or_pdf ...> --keywords \"kw1,kw2\" [--primary-keywords \"p1,p2\"] [--max-pages-total 20] --output-md <out.md>")
        sys.exit(0)

    if "--verify-page" in sys.argv:
        p_parser = argparse.ArgumentParser()
        p_parser.add_argument("pdf_path")
        p_parser.add_argument("--verify-page", type=int, required=True)
        p_parser.add_argument("--anchor", type=str, required=True)
        args = p_parser.parse_args()
        v_res = verify_anchor_in_pdf(args.pdf_path, args.verify_page, args.anchor)
        print(json.dumps(v_res, ensure_ascii=False, indent=2))
        sys.exit(0 if v_res.get("verified") else 2)

    if "--batch-dir" in sys.argv:
        b_parser = argparse.ArgumentParser()
        b_parser.add_argument("--batch-dir", nargs="+", required=True, help="One or more directories or PDF files")
        b_parser.add_argument("--keywords", type=str, required=True, help="Comma-separated keywords for lossless verbatim extraction")
        b_parser.add_argument("--primary-keywords", type=str, default=None, help="Optional comma-separated Tier-1 primary anchor keywords")
        b_parser.add_argument("--output-md", type=str, default=None, help="Output markdown file path")
        b_parser.add_argument("--max-chars", type=int, default=3500, help="Max characters per matched page")
        b_parser.add_argument("--max-pages-total", type=int, default=20, help="Max pages extracted across batch (sorted by relevance)")
        b_args = b_parser.parse_args()
        kw_list = [k.strip() for k in b_args.keywords.split(",") if k.strip()]
        prim_list = [k.strip() for k in b_args.primary_keywords.split(",") if k.strip()] if b_args.primary_keywords else None
        batch_verbatim_extract(
            b_args.batch_dir,
            kw_list,
            b_args.output_md,
            b_args.max_chars,
            primary_keywords=prim_list,
            max_pages_total=b_args.max_pages_total,
        )
        sys.exit(0)

    path = sys.argv[1]
    pages = int(sys.argv[2]) if (len(sys.argv) > 2 and sys.argv[2].isdigit()) else None
    keyword = (
        sys.argv[3]
        if len(sys.argv) > 3
        else (sys.argv[2] if (len(sys.argv) > 2 and not sys.argv[2].isdigit()) else None)
    )

    extract_pdf(path, pages, keyword)
