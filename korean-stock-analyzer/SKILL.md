---
name: korean-stock-analyzer
description: 한국 상장기업 DART 공시 및 글로벌 산업 딥리서치 기반 3-Phase 심층 가치평가 · 원샷 오케스트레이터(ksa_orchestrator.py) · 2-Tier 스마트 무손실 원문 발췌 · SOTP · S-Curve 10% 변곡점 · 3축 구조적 병목(Capa·기술·특허) · Step 1.3 BM 핵심인자·이론/실측 DOL·선행 OP 기울기 & 3중 안티-피크아웃 · 3기준점(QoQ/YoY/TTM) · Mid-Cycle FCF · 2단 Kill-Switch · 3단 마스터 위계 · 핵심 가정 민감도 · K-주주환원스코어카드 · 크로스 시스템(korean cycle) SSOT 연동 마스터 스킬 (v5.3)
---

# 🏛️ Korean Stock Analyzer 마스터 워크플로우 & 템플릿 규격서 (`SKILL.md` v5.3)

이 스킬은 한국 상장기업의 본원적 가치와 실전 매매 타점을 도출하기 위한 **단일 표준 규격서(v5.3)**입니다.
모든 분석은 **『1순위: 보고서 퀄리티 및 수리·회계·논리적 무결성 100% 사수 / 2순위: 원샷 오케스트레이터(`ksa_orchestrator.py`) 기반 토큰·쿼터 소모량 90% 절감(65회 도구 호출 ➔ 4~6회 압축)』** 대원칙을 따릅니다.

---

## ⚡ 제0원칙: v5.3 원샷 오케스트레이터(`ksa_orchestrator.py`) & 4~6턴 완결 파이프라인 규율

과도한 도구 호출(`read_file` 30회, 개별 파이썬 실행 24회)로 주간 한도 13%가 소모되던 문제를 원천 해결하기 위해, 에이전트는 반드시 아래 **4단계 원샷 실행 프로토콜**을 준수해야 합니다:

### 1. [Step 1 — 원샷 준비 명령 (`run_command` 단 1회) & 직전 vs 신규 SSOT 비교표 승인]
- `backtest_valuation.py`, `calc_reverse_dcf.py`, `parse_pdf.py`를 개별적으로 여러 번 실행하지 마십시오.
- `korean-dart` MCP(`search_disclosures`)로 최근 공시를 스캔하고 `1_Raw_Data`/신뢰 리포트에서 **DART `비용의 성격별 분류`(고정비율·당기/전기 변동비율 `--prev-var-cost-ratio`)·가동률 추이·변동비 추이·BM 핵심인자·선행 OP 기울기(`Step 1.3`)·1순위 선행 KPI 게이트(`--lead-kpi-gate`)**를 함께 점검한 직후, 아래 **`ksa_orchestrator.py prep` 명령 단 1회**로 ① 4대 폴더 초기화, ② 기존 SSOT 파라미터 자동 계승, ③ 10년 백테스트 & SOTP/병목/Step 1.3 이론+실측 DOL/K-주주환원/민감도(`2-E`) 연산, ④ 3축 역DCF(보고·오너 증설보정·Mid-Cycle 5Y 정상화 FCF) 연산, ⑤ `korean cycle` 크로스 시스템 기준분기·스윙 등급 드리프트 체크, ⑥ 2-Tier 스마트 무손실 PDF 원문 발췌(`verbatim_extracts.md`), ⑦ **단일 통합 브리핑(`ai_prep_digest.md`) + `[직전 vs 신규 SSOT 비교표]`(`ssot_diff_summary.md`) 생성**을 한 번에 완료합니다:
  ```powershell
  python e:\antigravity-work\my-skill\korean-stock-analyzer\ksa_orchestrator.py prep --corp-name [기업명] [--code 종목코드] [--blind] [신규/변경 파라미터만 추가]
  ```
  - **[0원 기업별 맞춤 Deep Research & 주장 단위 검증 (`dr-prompt` / `dr-ingest` / `predict` — v5.4)]**:
    - `Track A` 정기/신규 분석 전: `python e:\antigravity-work\my-skill\korean-stock-analyzer\ksa_orchestrator.py dr-prompt --corp-name [기업명] --kind p1,p2` 실행 ➔ 생성된 업종별(`A/B/B2/C/D/E/F`) 무앵커링 프롬프트를 일반 제미나이 앱(`gemini.google.com`, Custom Gem 해제 · 개인 맥락 끔/임시 채팅 · P1/P2 새 채팅 분리)의 **`[Deep Research]`** 모드에서 실행 후 `Stock_Research/[기업명]/1_Raw_Data/deep_research/DR_P1_YYYYMMDD.md`로 저장 ➔ `python ... ksa_orchestrator.py dr-ingest --corp-name [기업명]`으로 URL 도메인 등급(`S/A/B/C/X`)·원문 스팟체크·DART 정합 검증 및 `Weekly_Trend/evidence_ledger.md`(TTL 원장) 자동 갱신(출처 재확인은 `notebooks` MCP `research_start(mode="deep")` 0원 병행).
    - 실적 발표 전 사전 등록: `python ... ksa_orchestrator.py predict --corp-name [기업명] --quarter YYYY.XQ --rev-base [매출억] --op-base [OP억] --op-bear [하한억]` (`Weekly_Trend/predictions.md` 기록, 누적 적중률 `<50%` 시 대안 A 기울기 할증 자동 1단계 감쇠).
  - **주요 옵션 (3티어 안전 계승 `v5.4`: 6대 정식 업종 `A/B/B2/C/D/E/F` · `--blind` 2-패스 · `DR:<ID>` S/A 검증 출처 연동)**:
    `--sector-type [A/B/B2/C/D/E/F] --blind --distb-shares [유통주식수] --total-shares [총주식수] --fcf [보고FCF억] --norm-fcf [오너증설보정FCF억] --mid-cycle-fcf [5Y사이클정상화FCF억] --lead-kpi-gate "[1순위선행KPI관측조건]" --non-op-assets [비영업자산억] --net-debt [순차입금억] --rerating-date [YYYY-MM-DD] --dart-exposure [신기술매출비중%] --forward-eps [추정EPS] --forward-eps-g [EPS성장률%] --forward-eps-source "[컨센서스/추정출처]" --clear-forward-eps --expected-dps [배당금] --penetration-pct [1차침투율%] --second-penetration-pct [2차침투율%] --penetration-source "[필수출처:리포트명 p.XX 또는 DR:<ID>]" --bottleneck-grade [S/A/B/C] --bottleneck-months [리드타임개월] --bottleneck-source "[병목근거출처]" --clear-scurve --no-early-ignition --fresh-assumptions --capa-util-pct [가동률%] --shortage-easing --slope-decel --policy-headwind --clear-sell-signals --bm-core-driver "[BM핵심인자]" --fixed-cost-ratio [고정비율%] --var-cost-ratio [변동비율%] --prev-var-cost-ratio [전기변동비율%] --util-trend [up/flat/down] --var-cost-trend [down/flat/up] --op-slope [strong_accel/accel/neutral/decel/contraction] --slope-evidence [high/medium/low] --capa-expand --no-capa-expand --asp-up --no-asp-up --clear-bm-slope --value-trap --no-value-trap --clear-value-trap --payout-ratio [배당성향%] --tsr-pct [총주주환원율%] --buyback-cliff --mezzanine-eok [메자닌잔액억] --mezzanine-pct [희석률%] --related-party-eok [내부거래억] --listed-parent-sales --governance-discount [할인율%] --gov-note "[지배구조주석]" --primary-keywords "핵심어1,핵심어2" --keywords "테마어1,테마어2"`
  - **[SSOT 출처 의무화 (`No-Source-No-Boost`) · PDF 원문 교차검증 & 3티어 안전 계승 가드레일 (`v5.3.2`)]**:
    - 전방 시장 침투율(`--penetration-pct`, `--second-penetration-pct`)은 `VERIFIED_BOTTLENECK_AND_KGOV_DB` 프리패스 없이(`penetration_verified: true` 레지스트리 제외) **반드시 `--penetration-source "[문서명 p.XX / 리서치기관]"`을 함께 입력**해야 하며(`.pdf` 인용 시 페이지 번호 필수, `"추정"`·`"N/A"`·`"VERIFIED_DB"` 차단), 로컬 PDF가 존재하면 코드가 실제 `p.N(±1)` 원문에서 침투율 수치 실존 여부를 교차검증해 **미발견(`pdf_mismatch_blocked`)·페이지 누락(`pdf_page_missing_blocked`)·출처 미기재 시 계승 차단(`0.0%` 초기화) 및 할증 `0%` 강제 박탈**합니다.
    - 기존 `True`로 저장된 불리언 가산 플래그는 `--no-early-ignition` / `--no-capa-expand` / `--no-asp-up`으로 개별 해제하며, Tier A 재무 사실만 남기고 모든 주관적 프리미엄 가정을 백지 재검증할 때는 `--fresh-assumptions`(또는 `--clear-scurve` · `--clear-forward-eps`)를 사용합니다. AI는 `ai_prep_digest.md`에 경보된 출처 미기재 추정치를 DART·리포트 실측 사실로 단정 서술하는 것을 절대 금지합니다.
  - **[Step 1.5 — 가치함정 경보(`⚖️ A/B 분리 판독`) 발생 시 사용자 확정 스위치 선택 (v5.2.2)]**:
    - 기본값(`value_trap_override=None`)은 진짜 가치함정 방어를 위해 **A/B 분리 판독(`dual_split_review`)**을 유지합니다 (`🛡️대안 B` = 유형 B 가치함정 보수 닻 & SOP 매수 보류 vs `🚀대안 A` = 5년 60M 사이클 PBR 정상화 + Step 1.3 영업레버리지).
    - `[직전 vs 신규 SSOT 비교표]` 10초 검수에서 `⚖️ A/B 분리 판독`이 감지되면, 기업 스터디 후 **일시적 선투자·사이클 저점으로 비함정 통일 시 `--no-value-trap`**(`🔄 유형 A-2 확정`: B·A안 및 SOP 모두 5년 사이클 정상화), **진짜 구조적 가치함정 확정 시 `--value-trap`**(`🔴 유형 B 확정`: B·A안 및 SOP 모두 청산가치 하단 잠금), **초기화 시 `--clear-value-trap`**으로 `prep --skip-pdf`를 1회 재실행합니다(확정 스위치 값은 `valuation_metrics.json`에 영구 계승).
  - **[v5.4.2 반도체 섹터 전용(명시적 옵트인) 팹건설 6단계 CAPEX 사이클 연동 (`Step 1.3-B` — 기본값 OFF)]**:
    - **절대 분리 원칙**: 기본값은 무조건 `OFF`이며 비반도체·일반 종목 실행 시 마스터보고서를 전혀 읽지 않습니다(파일 파싱 0회 · 브리핑·SSOT 100% 무변경). 오직 사용자가 **`--semi-capex`** 또는 **`--capex-cycle-phase` / `--capex-report-path`**를 명시적으로 입력한 경우(또는 기존 SSOT에 `semi_capex_enabled: true`가 저장된 반도체 종목 재실행 시; `--clear-capex-cycle`로 언제든 완전 해제)에만 활성화됩니다.
    - **동적 최신 파일 자동 탐색 & 섹션 8 `preBars`/`bars` 파싱 & 2×2 믹스매칭**: ① `E:\antigravity-work\buffett\참고자료\팹건설\` ➔ ② `E:\antigravity-work\korean cycle\02_semiconductor\docs\capex cycle\` (또는 `--capex-report-path`) 내 최신 `.html`/`.md`를 **버전(`ver.N`)·파일명 날짜·수정시각 기준으로 자동 선택**(특정 버전명 하드코딩 금지)하여 **Stage(0~5)·Tier 등급·2차 사이클 고점 선행성·글로벌 메가 팹 확정 관문·6단계 순차 순환매 기각·거시 경고** 및 **섹션 8 `ganttGroups`의 상단 선반영(`preBars`, 진행중/90일내 · `pre_lane_max_cert` `HI>MD>LO>NONE`) & 하단 물리 Gate(`bars`, 진행중)**를 자동 추출합니다. DART 수주잔고·계약부채·가동률·매출 인식 시차와 비판 교차검증해 **2×2 믹스매칭 사분면(`Q1~Q4`)** 및 **Stage 1~5 초선행 1차 프록시 가이드**를 브리핑(`ai_prep_digest*`)과 `auto_tables.md`(`### 📌 [코드 자동 생성 1-D-B]`)에 수록합니다.
    - **5단계 양방향 반영 · `pre_expand` 2중 가드 · `🛡️ 대안 B` 100% 불변**: 오직 **`🚀 대안 A`에만 단독 반영**합니다(`🛡️ 대안 B` 및 신규 SOP 매수가·안전핀 0원 불변). `expand`(+4%/+6%)는 DART 실측 출처(`--capex-evidence`) 필수, **`pre_expand`(+2%/+3%, 순수 선반영 초입 · 절반 할증)**는 ① Stage별 초선행 1차 프록시 출처(`No-Source-No-Boost`) + ② 관문 확신도 가드(활성 `preBars` 최고 확신도가 `MD/LO`뿐이고 `HI` 미존재 시 `0%` 자동 차단 `cert_below_hi_blocked`) 2중 가드 필수. 두 상방 국면 모두 Step 1.3 중복 50% 흡수·통합 상한(`1.12x/1.15x`) + 3중 안티-피크아웃 동일 적용, `neutral`은 `×1.00`, `decel`(-6%/-8%)·`peak_warn`(-10%/-12%)은 비대칭 하향 할인 + **Section 4 `Track 2` 돌파매수 즉시 차단**.
    - **전용 CLI 옵션**: `--semi-capex --fab-stage "[Stage0~5]" --capex-cycle-phase [expand|pre_expand|neutral|decel|peak_warn] --capex-evidence "[DART/Stage프록시 출처]" --capex-report-path "[직접경로]" --clear-capex-cycle`

### 2. [Step 2 — 단일 통합 브리핑 로드 (`read_file` 46KB 한도 내 1회 로드 & 블라인드 2-패스)]
- `auto_tables.md`, `valuation_metrics.json`, `thesis_log.md`, `company_timeline.md`, `verbatim_extracts.md`를 각각 따로 `read_file` 하지 마십시오.
- **`Track A` (`prep --blind`)**: ① **`2_Translated_DB/ai_prep_digest_blind.md`(≤44KB, 과거 가설 격리)**를 1회 읽고 `2_Translated_DB/blind_judgment.md`(7줄 독립 판단)를 먼저 저장한 뒤, ② **`2_Translated_DB/ai_prep_digest_memory.md`(과거 가설·증거 원장 TTL·사전예측 채점)**를 읽어 Phase 2에 **`[블라인드 대조표]`**를 작성합니다.
- **`Track B` (일반 격주 점검)**: **`2_Translated_DB/ai_prep_digest_compact.md`(≤44KB 무손실 1회 로드본)**와 `ai_prep_digest_memory.md`로 `read_file` 바이트 잘림 없이 로드합니다(API 캐시용 전체본 `ai_prep_digest.md`도 동시 생성됨).

### 3. [Step 3 — Track A(전면 작성) vs Track B(격주 핀셋 델타) 분기 실행]
- **⚠️ 절대 저장 경로 고정 (경로 이탈 시 `validate_report.py` 즉시 `[FAIL]`)**:
  - 모든 보고서는 반드시 **`Stock_Research/[기업명]/3_Final_Reports/Phase1_Report.md`**, **`3_Final_Reports/Phase2_Story.md`**, **`3_Final_Reports/Phase3_DCF.md`**에 저장하며, 가설·타임라인은 **`Stock_Research/[기업명]/Weekly_Trend/thesis_log.md`** 및 **`company_timeline.md`**에 저장합니다.
  - 기업 루트(`Stock_Research/[기업명]/Phase*.md`)나 임의 폴더(`3_Reports/` 등)에 보고서 파일을 생성·저장하는 행위를 절대 금지합니다.
- **🏛️ Track A (`신규 기업 최초 분석` / `분기·반기·사업보고서 신규 발표` / `빅 이벤트` / `구버전 v4.x 클린 리빌드`)**:
  - `ai_prep_digest.md` 최상단 `PART D`의 **Phase 1~3 고정 표준 목차 스켈레톤(`## 1.`~`## 8.`)**을 전 종목 100% 동일하게 적용하고, `[코드 자동 생성 1, 1-B, 1-C, 1-D, 2, 2-B, 2-C, 2-D, 3]` 표를 **단 1원도 AI가 임의로 수정하지 않고 그대로 삽입**하여 위 `3_Final_Reports/` 고정 경로에 각각 독립된 `write_file` 호출로 무생략 작성합니다.
- **⚡ Track B (`격주 Global/Weekly Trend 점검` / `수시 공시·주가 반영 업데이트` — 이미 v5.0/v5.1 게이트 및 표준 목차가 완비된 기업)**:
  - **🚫 절대 금지**: 2주 만에 바뀌지 않는 `3_Final_Reports/Phase1_Report.md`나 `Phase3_DCF.md` 전체를 다시 쓰거나(`write_file`), 단순 주가·목표가·매수가 숫자를 고치기 위해 `Phase1`·`Phase3`를 읽고 수동 편집하지 마십시오!
  - **✅ AI 전담 작업 (도구 호출 2~3회)**:
    1) `ai_prep_digest.md`의 신규 PDF 원문 발췌본과 최신 공시를 바탕으로 **`Weekly_Trend/company_timeline.md`**와 **`Weekly_Trend/thesis_log.md`(6열 포퍼식 가설 표)**를 `edit_file`로 핀셋 업데이트합니다.
    2) 핵심 서사나 리드타임 가정이 추가된 경우에만 `3_Final_Reports/Phase2_Story.md`(또는 `3_Final_Reports/Phase3_DCF.md` 시나리오 서술 칼럼)의 해당 문단을 `edit_file`로 보강합니다.
    3) `3_Final_Reports/Phase1_Report.md`와 `Phase3_DCF.md`의 모든 주가·시총·멀티플·역DCF·목표가·3분할 매수가·안전핀·HTML 계산기 태그는 **Step 4의 `build --patch-ssot` 명령이 파이썬 코드로 100% 자동 치환**합니다!

### 4. [Step 4 — 원샷 빌드 & SSOT 자동 패치 & 무결성 검증 (`run_command` 단 1회)]
- 작성 또는 핀셋 수정이 끝나면 `generate_html.py`와 `validate_report.py`를 따로 호출하지 말고 아래 **통합 빌드 명령 단 1줄**을 실행하여 ① `Phase1/Phase3` 내 SSOT 테이블·주가·SOP·HTML 태그 자동 패치, ② `Phase 1~3` HTML 3종 일괄 생성, ③ `validate_report.py` 무결성 검증(`[PASS]`)을 한 번에 완료합니다:
  ```powershell
  python e:\antigravity-work\my-skill\korean-stock-analyzer\ksa_orchestrator.py build --corp-name [기업명] --patch-ssot
  ```

---

## 🤖 2-Tier 모델 역할 분담 및 후속 모델 커스텀 체계 (`model_config.json`)

Gemini AI Pro 환경에서 **1순위(보고서 퀄리티 극대화)**와 **2순위(토큰 효율성 극대화)**를 달성하기 위해 모델을 2개 티어로 운영하며, 구글이 후속 모델(예: `Argon Flash`, `Gemini 5.0` 등)을 발표할 경우 `python ksa_orchestrator.py set-models --tier1 "[신규1순위모델]" --tier2 "[신규2순위모델]"` 명령으로 즉시 커스텀합니다:

| 구분 | 현재 기본 모델 (`model_config.json`) | 핵심 전담 작업 (Best Fit Scenarios) | 원샷 파이프라인 연동 시 예상 주간 쿼터 소모 |
| :--- | :--- | :--- | :---: |
| **👑 1순위 모델 (`Tier-1`)**<br>*최상위 심층 추론 모델* | **`Gemini 4 Neon (High)`**<br>*(향후 4.5/5.0 Pro·Ultra 후속작)* | • **신규 기업 최초 Phase 1~3 심층 분석 (`Track A`)**<br>• **분기·반기·사업보고서 발표 시 전면 리빌드 (`Track A`)**<br>• **Global/Weekly Trend 반영 격주 핀셋 델타 점검 (`Track B`)**<br>• **3축 구조적 병목 리드타임 및 K-주주환원·거버넌스 심층 해독** | • Track A: **`1.5% ~ 2.5%`**<br>• Track B: **`0.8% ~ 1.5%`**<br>*(기존 13% 대비 90% 절감)* |
| **⚡ 2순위 모델 (`Tier-2`)**<br>*고속 구조화 추론·준비 모델* | **`Gemini 4 Hydrogen (High)`**<br>*(향후 4.5/5.0 Flash 후속작)* | • **신규 기업 폴더 생성 및 초기 세팅 (`init`)**<br>• **`주가 = (수급 + 실적) × 기대감` 과거 데이터 역추적 & 4등급 기대감 테마 선별**<br>• **2-Step 극한 쿼터 절약 분업 시 `[Step 1: 공시 스캔 + prep 실행 / --no-value-trap 스위치 확정]`**<br>• **단순 최신 주가 기준 SOP 타점 리프레시 & 보유 종목 모바일 요약본 동기화** | • 폴더생성/SOP갱신: **`0.1% ~ 0.3%`**<br>• 과거역추적: **`0.4% ~ 0.8%`** |

---

## 🔍 Phase 1: 기업 해독기 (`3_Final_Reports/Phase1_Report.md`) 표준 구조 및 필수 게이트

### 📋 Phase 1 필수 섹션 구성 (전 종목 `## 1.`~`## 8.` 고정 헤딩 스켈레톤 강제 · 무생략 작성)
- **구조 통일 규율**: 모든 기업의 `3_Final_Reports/Phase1_Report.md`는 `static_cache_prefix.md` `PART D`에 정의된 **`## 1.` ~ `## 8.` 고정 섹션 번호·순서**를 100% 동일하게 유지해야 하며(임의 섹션 재배치·누락 금지), 최상단 H1 제목에 `(v5.3)`을 표기합니다(`v4.x` 헤더 잔존 또는 `## 1.`~`## 8.`/`Step 1.3` 누락 시 `validate_report.py` 즉시 `[FAIL]` 및 `Track A` 클린 리빌드 강제).
- **상단 헤더**: **`> **분석완료일**: YYYY-MM-DD | **DART 기준 분기**: YYYY.XQ`** (Phase 1·2·3 전 보고서 최상단 제목 직하단 필수 고정 — `build --patch-ssot`가 자동 동기화) + `💡 [핵심 용어 3줄 직관 해설]` + 단일 기준 주가(`anchor_price`) + 지배주주 귀속률(%) + `[글로벌 트렌드 매칭: 게이트 ①/②/③ 또는 N/A 뱃지]`
- **Section 1. 비즈니스 모델(BM) 해부 및 밸류체인 Mermaid 구조도** (Mermaid v10.9.8 문법 준수: 대괄호·소괄호·콜론 포함 노드명 큰따옴표 `id["텍스트[보조]"]`, 파이프 라벨 `-->|"텍스트"|`, 영문 서브그래프 ID `subgraph SG1["한글제목"]`, **단독 소문자 `end` 노드 ID 절대 금지 — `END_NODE` 등 사용**)
- **Section 2. 제품/사업부문별 매출 구성 및 `[Step 1.2] S-Curve 10% 변곡점 · 3축 구조적 병목(Capa·기술·특허) · 해소 리드타임 진단표`**
  - `2.1 S-Curve 신기술 테마 매출 익스포저 산출표`와 함께 `ai_prep_digest.md`의 **`### 📌 [코드 자동 생성 1-B]`** 블록을 원형 그대로 삽입하고 4대 질문(10% 변곡점 / 3축 병목 / 리드타임 / 3대 매도·디레이팅 시그널)을 해독합니다. 단독 매출 미공시 신사업은 R&D 비용 선반영 **'0원 격리 콜옵션 (할증 0%)'**으로 표기합니다 (세부 명세: [`s_curve_spec.md`](file:///e:/antigravity-work/my-skill/korean-stock-analyzer/s_curve_spec.md)).
- **Section 3. 재무 건전성 및 `[Step 1.5] 장부가(Book Value) 구성 해부 & SOTP 20% 분리 게이트`**
  - `ai_prep_digest.md`의 **`### 📌 [코드 자동 생성 1] SOTP 장부 분해 & 4대 레짐 · 3기준점 실적 요약표`**를 원형 그대로 삽입하고, **3기준점 실적(① QoQ · ② 전년동기 단독 YoY 매출/OP/OPM% · ③ TTM YoY)**과 **사이클 위치(`🟢저점 / 🟡중단 / 🟠고점 부근`)**, 비영업자산 비중(`≥20%` 시 SOTP 분리 평가) 및 본업 Core ROIC 유지력을 해부합니다.
- **Section 4. 원가 구조, 영업 레버리지 및 `[Step 1.3]` BM 연계 영업이익 핵심인자 · 이론 vs 실측 DOL · 선행 OP 기울기 진단 (★v5.3 핵심)**
  - `ai_prep_digest.md`의 **`### 📌 [코드 자동 생성 1-D]`**를 원형 그대로 삽입합니다.
  - DART 주석 **`비용의 성격별 분류`**로 산출한 **이론 DOL**과 DART 시계열 **실측 회귀 DOL**을 반드시 나란히 비교해 **조립 인건비 준변동비화·변동비 상승 상쇄 여부**를 감사하며, 전기 대비 변동비율이 `+2.0%p` 이상 상승했는데 본문에 `"변동비율 보합/하락"` 등 반대 서술을 적는 것을 금지합니다(`validate_report.py` 자동 `[FAIL]` 차단).
  - **수출 비중 ≥ 30% 기업 ASP 환율(FX)·믹스 분해 규율 (v5.3)**: 원화 ASP 상승 서술 시 기간 평균 원/달러 환율 변동폭을 병기하여 FX 중립 추정 단가 변화를 역산하고, 동일 사양·달러 단가 상승 미확인 시 `'가격결정력 확증'` 대신 `'믹스+환율 복합 상승(추정)'`으로 절제 표기하며 ASP Kill-Switch에도 환율 조건을 병기합니다.
  - **KR-DOL 연속 배율 (`0.60x~1.40x`)** · **KR-컨센서스 이중가산 흡수** · **3중 한국형 안티-피크아웃 가드레일** 점검 결과를 해독합니다.
- **Section 5. 자본 배분(CapEx, R&D) 및 `[Step 1.8] K-마켓 특수성 · 주주환원 입체 스코어카드 (v5.0)`**
  - **5대 한국 시장 특수성 고정 점검 (`[1-B]` ④-A/B/C 3단 직결)**: ① `④-A` 조세특례제한법 고배당 분리과세 적격성(배당성향 `25%+` & 배당 확대, `--payout-ratio` 우선 판정) + DPS + 총주주환원율(`--tsr-pct`), ② `④-B` 자사주 소각 후 주주환원 절벽(`--buyback-cliff`) 및 메자닌(CB/BW/RCPS) 잠재 희석 오버행(`--mezzanine-eok`, `--mezzanine-pct`), ③ `④-C` 상장 모회사 정상 영업유통(`--listed-parent-sales`, 터널링 0%) vs 오너 개인회사 사익편취 내부거래 분리·거버넌스 할인(`--governance-discount`, `--gov-note`, SSOT 영구 계승·중복할인 차단).
- **Section 6. 핵심 리스크 요인 및 `[Step 3.5] 리스크 간 인과단계(Domino Chain) 구조도`** (`1차 촉발 ➔ 2차 영업·운전자본 전이 ➔ 3차 재무·자본 타격`)
- **Section 7. 6대 정식 업종(+B2) 표준 실적 산출 공식 트리 (유형 A 연속공정 / B 수주장비 · B2 테스트소모성 / C 플랫폼·에이전시 / D 브랜드 소비재 / E 금융[PBR-ROE 70:30 · NCR/PF충당금 · TSR] / F 제약·바이오[PER 65:35 · 약가정책 · 미출시 파이프라인 Base Rate 0원 격리 콜옵션])**
- **Section 8. `[Step 2.0] 4대 레짐 변화 고정 체크` & 최적 밸류에이션 지표 10년 백테스트** (1순위 채택 지표를 Phase 3 주 멀티플로 강제 상속)

---

## 📖 Phase 2: 스토리 리더 (`Phase2_Story.md` & `thesis_log.md`) 표준 구조 및 비판적 수용·반증 게이트

0. **상단 헤더**: **`> **분석완료일**: YYYY-MM-DD | **DART 기준 분기**: YYYY.XQ`** + 단일 기준 주가(`anchor_price`)를 최상단 제목 직하단에 반드시 명기합니다(`--patch-ssot` 시 자동 동기화).
1. **Global Trend 및 외부 딥리서치 '비판적 수용(Critical Verification)' 3대 규율**:
   - **무조건적 수용 금지**: 증권사 리포트(Sell-Side)의 장밋빛 수요 전망·목표주가를 그대로 수용하지 않으며, 반드시 **① DART 실측 가동률·수주잔고·단독 매출 비중(≥30% 미만 시 `0원 격리 콜옵션` `pen_base_boost = 0%` 강제 차단) 대조**, **② `parse_pdf.py`가 의무 발췌한 `[⚖️비판·리스크검증]` 페이지 교차 검증**, **③ 레드팀 역산 Capa 천장 및 수출주 ASP 환율(FX)·믹스 분해 검증**을 통과한 팩트만 채택합니다.
2. **S-Curve 앵커 키워드 실측 대조 (`No-Blind-Citation`)**, **Step 1.2 3축 병목 · 리드타임 심층 검증**, 및 **Step 1.3 BM 핵심인자(가동률·변동비·수주/FX중립 ASP) 선행 OP 기울기 교차검증** 의무 수록.
3. **포퍼식 가설 반증(Falsification) 2-Zone 압축(활성 3~5개 + 아카이브) & 2단 Kill-Switch 6열 표준 테이블 (v5.3)**:
   - 상단 **『활성 핵심 독립 가설』은 반드시 3~5개 이내의 상호 독립(MECE) 가설로만 압축 유지**하고, **각 가설마다 서로 다른 독립 반증 지표(1순위 선행 KPI + 2순위 2분기 합/Base 정합 실적 하한)**를 배정합니다(동일 영업이익 하한 복붙 금지, 매매 규칙/SOP는 가설표에서 제거해 Phase 3 Section 4로 분리).
   - 3번째 열에는 **QoQ · 전년동기 YoY(매출·OP·OPM%) · TTM** 3기준점 추이를 병기하고, 격주 업데이트 시 유사 가설을 신규 행으로 증식시키지 않고 기존 해당 핵심 가설에 병합하며, 폐기·종료 가설은 하단 **`[아카이브]`**에 분리 보관합니다.
4. **블라인드 대조표 & 주장 단위 검증 근거(`DR:<ID>` · `evidence_ledger.md` TTL) 의무 연동 (`v5.4`)**:
   - `prep --blind` 실행 시 `Phase2_Story.md`에 **`## 4. [블라인드 대조표] Pass 1 독립 판단 vs 기존 가설 차이 조정`**(유지/수정/폐기 + `[S]/[A]/[B]` 근거 ID)을 반드시 포함하며(`blind_judgment.md` 미작성 또는 대조표 누락 시 `validate_report.py` `[FAIL]`), `dr_claims_verified.md`의 `Contradicted` 및 부록 B 반대 증거를 최소 1건 이상 인용하고 `Unverified/C/X` 수치는 정량 인용을 전면 금지합니다.

---

## 🎯 Phase 3: 가격 판독기 (`Phase3_DCF.md`) 표준 구조 및 필수 게이트

### 📋 Phase 3 필수 섹션 구성
- **상단 헤더**: 최상단 제목 직하단에 **`> **분석완료일**: YYYY-MM-DD | **DART 기준 분기**: YYYY.XQ | **단일 기준 주가 (Anchor Price)**: ...`**를 명기합니다(`--patch-ssot` 시 자동 통일).
- **Section 1. 역DCF 3축 정밀 판독 (보고 FCF · 오너 증설보정 FCF · Mid-Cycle 5Y 정상화 FCF × Equity/EV/Core EV)**
  - `ai_prep_digest.md`의 **`### 📌 [코드 자동 생성 1-C]`**를 원형 그대로 삽입합니다. 보고 FCF와 오너 FCF가 동일하면 중복 표기 대신 `보고 FCF와 동일`로 분리하고, 시클리컬 업종(유형 A·B)은 **Mid-Cycle 5Y 정상화 FCF** 기준 요구성장률을 나란히 해독하여 호황 정점 '싸 보임 착시'를 차단합니다.
- **Section 2. 가치함정 삼원화 판정(유형 A / A-2 / B · A/B 분리 판독 · `Core NOPAT ROE`) & 사이클 위치(저점/중단/고점 부근) 분리 · 4대 레짐 판독 (v5.3)**
  - 가치함정 판정과 독립적으로 **사이클 위치(`🟢 저점 부근 / 🟡 중간 궤도 / 🟠 고점 부근`)**를 별도 판독합니다.
  - 일회성 ROE 착시 차단(`roe_non_op_distortion`), 기본 `⚖️ A/B 분리 판독`, 사용자 확정 스위치(`--no-value-trap` / `--value-trap` / `--clear-value-trap`) 규칙을 동일하게 적용합니다.
- **Section 3. 시나리오 밸류에이션 (`🛡️대안 B | 🚀대안 A` · 투명 산식) & `[코드 자동 생성 2-E] 핵심 가정 민감도 표` & `[Step 3.0]` & `레드팀 역산 Capa 천장 검증`**
  - **투명 산식 공개 & 민감도 표 (`v5.3`)**: `[코드 자동 생성 2]`는 적용 밴드(`3Y` vs `5Y`), 기준 BPS/EPS, PER/PBR 블렌딩 비중, Bear 채택 기준을 100% 공개하고, 직하단에 **`### 📌 [코드 자동 생성 2-E] 핵심 가정 민감도 & 확률가중 기대가치(25/50/25 고정) 요약표`**를 원형 그대로 삽입하여 큰 손잡이(`p50 중위 vs p65`, `5Y vs 3Y`)와 작은 손잡이(`대안 A` 가중치)의 영향도를 투명하게 대조합니다(확률 `25/50/25`는 확증편향·이중가산 차단을 위해 고정).
  - **`[Step 3.0]` 3요소 비과열 램프업 예외 & 고점 부근 차단 (`v5.3`)**: 기존 3요소 비과열 램프업 예외는 유지하되, **5년 사이클 고점 부근(`OP/매출 5Y중위 ≥ 1.50배` 또는 `Mid-Cycle EV g > +15%` AND `5Y PBR 백분위 ≥ 75%`)** 도달 시에는 QoQ 꺾임 전이라도 램프업 예외를 차단하고 피크 캡을 발동합니다.
  - `A/B안 역할 절대 분리`, `KR-컨센서스 이중가산 흡수`, `주봉 C등급 forward_eps 정지`, `TP1 듀얼 앵커`, `[코드 자동 생성 2-D]` 3요소 참고 평가, `3열 핵심 드라이버 가정` AI 구체 서술 의무(미교체 시 `[FAIL]`) 규율을 모두 준수합니다.
- **Section 3.5. 비관론자 반론(Pre-mortem) & 리스크 도미노(1차➔2차➔3차) & 2단 Kill-Switch(Base 정합 검증)**
- **Section 4. 3단 마스터 의사결정 위계 · 마스터 SOP 실전 액션 플랜(펀더멘털 관측 게이트 · 3분할 매수가 · 이중 안전핀) & 통일 주봉 스윙 (`[2-C]`)**
  - **3단 마스터 의사결정 위계 (v5.3)**: ① **신규 진입 = 가치 닻(`Base`/`Track 2`) 지배**, ② **기보유자 = 가치 상단(`TP1·Bull`) + 2단계 본절 보호핀 + Kill-Switch 지배**(확률가중 기대값 음수 시 보유 사유 1줄 강제 명시), ③ **타이밍·비중 = 주봉 스윙·3요소 전담**.
  - **매수 사다리 관측 게이트**: 눌림목 대기(`is_overvalued`) 및 전 구간 `Buy1~3`에 도달 시점의 선행 KPI 정상 유지·Kill-Switch 미발동 조건을 결합하며, 주봉 스윙 `opm_pts`는 `korean cycle`의 OPM 2차 가속도 공식과 통일합니다.
  - `ai_prep_digest.md`의 **`### 📌 [코드 자동 생성 2-C]`**, **`### 📌 [코드 자동 생성 2-B]`**, **`### 📌 [코드 자동 생성 3]`** HTML 태그를 원형 그대로 삽입합니다.

---

## 🔬 스페셜 애드온 모듈: `주가 = (수급 + 실적) × 기대감` 과거 데이터 역추적 & 기대감 테마 선별 프로토콜 (`Tier-2: 3.8 Flash High` 최적화)

이미 Phase 1~3 보고서가 작성된 기업에 대해 사용자가 **`"[기업명] 주가=(수급+실적)*기대감 관점으로 과거 데이터 분석해줘"`**를 입력하면 다음 4대 가드레일에 따라 분석 후 **`Weekly_Trend/company_timeline.md`**와 **`Weekly_Trend/thesis_log.md`**에 영구 업데이트합니다:

1. **SSOT 숫자 100% 고정 바인딩 (암산 금지)**: `2_Translated_DB/ai_prep_digest.md`(또는 `valuation_metrics.json`)와 `Phase1~3.md`, `1_Raw_Data/`의 실측 수치만 인용합니다.
2. **3단계 고정 마크다운 스키마 출력 강제**:
   - **[Step A] 과거 주요 주가 국면별 `(수급 + 실적) × 기대감` 3요소 분해표** (최소 3~5개 국면: 주가·멀티플 궤적 / 📈실적 Q·P·C·가동률 / 💰수급 외인·기관·자사주·증자·CB / 🔥기대감 멀티플 확장·수축 내러티브)
   - **[Step B] 기대감 자극 핵심 테마 4대 등급 선별 매트릭스**:
     - `👑 1순위: 핵심 리레이팅 테마 (Core Re-rating Theme)`
     - `🚀 2순위: 차세대 S-Curve 발화 테마 (Next S-Curve Ignition Theme)`
     - `🎁 3순위: 0원 격리 콜옵션 테마 (R&D 선반영 · 단독매출 <30% 시 할증 0% · 추격매수 금지)`
     - `❌ 4순위: 가짜 · 소멸 · 피크아웃 테마 (Fake / Exhausted Theme — 재부각 시 익절 기회 활용)`
   - **[Step C] 현재 주가 위치의 `(수급 + 실적) × 기대감` 종합 진단 및 실전 시사점**
3. **영구 장부 분리 파일 쓰기 강제**:
   - `Weekly_Trend/company_timeline.md` 하단에 `## 📊 [심층 부록] 주가 = (수급 + 실적) × 기대감 과거 데이터 역추적 & 기대감 테마 선별` 섹션을 추가/갱신하고,
   - `Weekly_Trend/thesis_log.md` 6열 포퍼식 가설 표에 선별된 핵심 테마별 발화 트리거 및 반증 조건(Kill-Switch)을 등록합니다.

---

## ✅ 최종 출력 직전 핀셋 자가 검증 게이트 (`ksa_orchestrator.py build --patch-ssot`) & Ver.5 전담 푸시 규율
모든 보고서 작성 및 델타 업데이트의 마무리는 반드시 `python e:\antigravity-work\my-skill\korean-stock-analyzer\ksa_orchestrator.py build --corp-name [기업명] --patch-ssot` 실행 결과 **`[PASS]`** 확인으로 종료합니다(모바일 통합요약본은 별도 요청 시에만 `'holding'` 종목 한정으로 `generate_mobile_summary.py` 실행).
향후 v6으로 전면 리프레이밍하기 전까지 모든 GitHub 커밋 & 푸시 작업은 반드시 **`my-skill-ver.5` 저장소(`origin`)**로 수행하며, 기존 v4.3.2 최종본(`my-skill-Ver.4`)과 엄격히 분리하여 영구 보존합니다.
