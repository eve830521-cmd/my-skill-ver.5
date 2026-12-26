# 🔬 [GST] Deep Research 주장 단위 검증 결과
> 생성: 2026-12-24 14:51 | 원본: DR_P2_20261221.md
> 판정: ✅ Verified 3 · 🟡 Partial 2 · ⛔ Unverified 20 · ❌ Contradicted 2 | 등급: S 0 · A 4 · B 23 · C 0 · X 0

## 사용 규칙
- **SSOT·밸류에이션 플래그 근거**(`--penetration-source "DR:<ID>"`, `--slope-evidence`, `--lead-kpi-gate`)로는 **Verified + S/A 등급**만 인용 가능.
- Partial은 보고서 서술에서 `(DR 부분검증)` 꼬리표와 함께 정성 근거로만, Unverified/X는 **수치 인용 금지**.
- Contradicted와 부록 B 반대 증거는 Phase 2 레드팀·블라인드 대조표에 **반드시 1개 이상 인용**.

## ❌ Contradicted (DART 불일치 — 레드팀 필수 검토) — 2건
| 근거 ID | 주장 | 수치 | 기준시점 | 등급 | 독립출처 | 원문점검 | 방향 | 판정 사유 | URL |
|---|---|---|---|:-:|:-:|---|:-:|---|---|
| `DR:DRP220261221-A12` | 유니셈 2026년 3분기 누적 제품 매출은 칠러 1,630억원(3,550대), 스크러버 1,108억원(962대)이다. | 1,630 / 1,108 억원 | 2026-9M | **B** | 1 | blocked(HTTP 403) | − | DART 확정치와 3% 초과 불일치 | https://biz.dima.tools/bizno/1248142101 |
| `DR:DRP220261221-A22` | SK하이닉스는 2026년 3분기 매출 104.6조원·순현금 98.7조원을 기록했으며 용인 1기 팹에 21.6조원 추가 투자를 의결했다. | 104.6 / 21.6 조원 | 2026-3Q / 2026-02 | **B** | 1 | not_checked | 중립 | DART 확정치와 3% 초과 불일치 | https://news.skhynix.co.kr/q3-2026-business-results/ |

## ✅ Verified — 3건
| 근거 ID | 주장 | 수치 | 기준시점 | 등급 | 독립출처 | 원문점검 | 방향 | 판정 사유 | URL |
|---|---|---|---|:-:|:-:|---|:-:|---|---|
| `DR:DRP220261221-A20` | 삼성전자 2026년 3분기 시설투자(CapEx)는 29조원이며 3분기 누적 56.9조원이다. | 29 / 56.9 조원 | 2026-3Q / 9M | **A** | 1 | ok | 중립 |  | https://news.samsung.com/global/samsung-electronics-announces-third-quarter-2026-results |
| `DR:DRP220261221-A25` | NVIDIA 최신 AI 서버(Vera Rubin 등)는 최대 45℃ 온수를 사용하는 직접 액체 냉각(DLC 콜드플레이트)을 표준으로 채택했다. | 45 ℃ | 2026-06 | **A** | 1 | ok | − |  | https://blogs.nvidia.com/blog/liquid-cooling-ai-factories/ |
| `DR:DRP220261221-A01` | GST 2026년 3분기 단독 연결 매출액은 전년 동기 대비 77% 증가했다. | 1,379 억원 | 2026-3Q | **B** | 1 | not_checked | 중립 | DART 확정치 ±3% 정합 | https://www.vegannews.co.kr/news/article.html?no=406233 |

## 🟡 Partial (수동 확인 후 정성 근거로만) — 2건
| 근거 ID | 주장 | 수치 | 기준시점 | 등급 | 독립출처 | 원문점검 | 방향 | 판정 사유 | URL |
|---|---|---|---|:-:|:-:|---|:-:|---|---|
| `DR:DRP220261221-A23` | SEMI 4Q26 전망 기준 글로벌 팹 장비 지출 성장률은 2026년 +41%($176B)에서 2027년 +23%($214B)로 둔화된다. | 41 → 23 % YoY ($176B→$214B) | 2026-4Q | **A** | 1 | blocked(HTTP 403) | − | 단일 A등급 출처·원문 수치 미확인 | https://www.semi.org/en/products-services/market-data/world-fab-forecast |
| `DR:DRP220261221-A24` | SEMI 2026년 4월 300mm 전망 역시 2026년 +18%($133B)에서 2027년 +14%($151B)로 성장률 감속을 제시했다. | 18 → 14 % YoY ($133B→$151B) | 2026-04 | **A** | 1 | blocked(HTTP 403) | − | 단일 A등급 출처·원문 수치 미확인 | https://www.semi.org/en/semi-press-release/semi-projects-double-digit-growth-in-global-300mm-fab-equipment-spending-for-2026-and-2027 |

## ⛔ Unverified / X (수치 사용 금지) — 20건
| 근거 ID | 주장 | 수치 | 기준시점 | 등급 | 독립출처 | 원문점검 | 방향 | 판정 사유 | URL |
|---|---|---|---|:-:|:-:|---|:-:|---|---|
| `DR:DRP220261221-A02` | GST 2026년 3분기 단독 연결 영업이익 증가율(+63.5%)이 매출 증가율(+77%)을 하회했다. | 269.9 억원 (+63.5% YoY) | 2026-3Q | **B** | 1 | not_checked | − | 단일 2차 출처 — 원출처 확인 전 수치 사용 금지 | https://www.vegannews.co.kr/news/article.html?no=406233 |
| `DR:DRP220261221-A03` | GST 2026년 1~9월 누적 연결 매출액은 3,530억원, 영업이익은 626.4억원(OPM 17.7%)이다. | 3,530 / 626.4 억원 | 2026-9M | **B** | 1 | not_checked | − | 단일 2차 출처 — 원출처 확인 전 수치 사용 금지 | https://www.vegannews.co.kr/news/article.html?no=406233 |
| `DR:DRP220261221-A04` | GST 2026년 2분기 매출은 +2% 증가했으나 영업이익은 전년 동기 대비 15% 감소했다. | -15 % YoY | 2026-2Q | **B** | 1 | not_checked | − | 단일 2차 출처 — 원출처 확인 전 수치 사용 금지 | http://www.dailyinvest.kr/news/articleView.html?idxno=71970 |
| `DR:DRP220261221-A05` | GST 2026년 2분기 단독 매출액은 992억원이다. | 992 억원 | 2026-2Q | **B** | 1 | not_checked | 중립 | 단일 2차 출처 — 원출처 확인 전 수치 사용 금지 | http://www.dailyinvest.kr/news/articleView.html?idxno=71970 |
| `DR:DRP220261221-A06` | GST 2026년 6월 말 수주잔고는 968억원으로 3분기 단독 매출의 0.70배 수준이다. | 968 억원 | 2026-06-30 | **B** | 1 | ok | − | 단일 2차 출처 — 원출처 확인 전 수치 사용 금지 | https://files-scs.pstatic.net/2026/08/20/Yj1oHDJzPC/GST_%EA%B8%B0%EC%97%85%EB%B3%B4%EA%B3%A0%EC%84%9C_20260821.pdf |
| `DR:DRP220261221-A07` | GST 2026년 상반기 연결 매출액은 2,151억원, 영업이익은 357억원, 수출 비중은 61.6%이다. | 2,151 / 357 / 61.6 억원 / 억원 / % | 2026-1H | **B** | 1 | not_checked | 중립 | 단일 2차 출처 — 원출처 확인 전 수치 사용 금지 | https://files-scs.pstatic.net/2026/08/20/Yj1oHDJzPC/GST_%EA%B8%B0%EC%97%85%EB%B3%B4%EA%B3%A0%EC%84%9C_20260821.pdf |
| `DR:DRP220261221-A08` | GST는 2025년 결산 현금배당 총액 116억원(주당 650원), 배당성향 25.68%를 기록했다. | 25.68 % (116억원) | 2025-FY | **B** | 1 | not_checked | − | 단일 2차 출처 — 원출처 확인 전 수치 사용 금지 | https://c-journal.co.kr/huff_profileView.jsp?num=440572 |
| `DR:DRP220261221-A09` | GST는 2026년 11월 27일 50억원 규모 자사주 취득 신탁계약 해지 및 주식소각을 결정했다. | 50 억원 | 2026-11-27 | **B** | 1 | ok | 중립 | 단일 2차 출처 — 원출처 확인 전 수치 사용 금지 | https://www.infostockdaily.co.kr/news/articleView.html?idxno=219149 |
| `DR:DRP220261221-A10` | GST는 2026년 11월 5일 기준 시가총액 6,745억원, P/OP 9.9배를 기록했다. | 9.9 배 (6,745억원) | 2026-11-05 | **B** | 1 | ok | 중립 | 단일 2차 출처 — 원출처 확인 전 수치 사용 금지 | https://nodium.kr/s/083450/ |
| `DR:DRP220261221-A11` | 경쟁사 유니셈은 2026년 3분기 매출 908억원, 영업이익 128억원(+632.4% YoY, OPM 14.09%)을 기록했다. | 908 / 128 억원 (14.09%) | 2026-3Q | **B** | 1 | not_checked | − | 단일 2차 출처 — 원출처 확인 전 수치 사용 금지 | https://marketin.edaily.co.kr/News/ReadE?newsId=02250086645646376 |
| `DR:DRP220261221-A13` | 국내 칠러 경쟁사 에프에스티는 2026년 3분기 매출이 39.27% 증가했으나 영업손실 폭이 96.33% 확대되었다. | 96.33 % (영업손실 확대) | 2026-3Q | **B** | 1 | not_checked | 중립 | 단일 2차 출처 — 원출처 확인 전 수치 사용 금지 | http://www.dailyinvest.kr/news/articleView.html?idxno=72850 |
| `DR:DRP220261221-A14` | Atlas Copco Vacuum Technique은 2026년 3분기 유기적 수주 +82% YoY, 매출 +28% YoY, OPM 22.2%(3Q25 18.5%)를 기록했다. | 82 / 22.2 % / % | 2026-3Q | **B** | 1 | not_checked | − | 단일 2차 출처 — 원출처 확인 전 수치 사용 금지 | https://www.atlascopcogroup.com/content/dam/atlas-copco/group/documents/investors/financial-publications/english/quarterly-results-presentation-q3-2026-en.pdf |
| `DR:DRP220261221-A15` | Atlas Copco 그룹은 2026년 1~9월 환율 변동으로 영업이익에 -1,510 MSEK의 부정적 영향을 받았다. | -1,510 MSEK | 2026-9M | **B** | 1 | not_checked | − | 단일 2차 출처 — 원출처 확인 전 수치 사용 금지 | https://www.atlascopcogroup.com/content/dam/atlas-copco/group/documents/investors/financial-publications/english/20261022-en-q3-2026-dd.pdf |
| `DR:DRP220261221-A16` | Atlas Copco Vacuum Technique의 2024년 연간 영업이익률은 21.1%였다(구데이터). | 21.1 % | 2024-FY (구데이터) | **B** | 1 | not_checked | 중립 | 단일 2차 출처 — 원출처 확인 전 수치 사용 금지 | https://www.atlascopcogroup.com/content/dam/brands/atlas-copco-group/cision/20250320_Annual_report_2024__incl._sustainability_report_and_corporate_governance_re |
| `DR:DRP220261221-A17` | Atlas Copco(ATCO A)는 P/E 24.75배, EV/EBITDA 20.35배, PBR 7.81배에서 거래된다. | 24.75 / 20.35 배 | 2026-4Q | **B** | 1 | not_checked | 중립 | 단일 2차 출처 — 원출처 확인 전 수치 사용 금지 | https://www.stockopedia.com/share-prices/atlas-copco-ab-STO:ATCO%20A/ |
| `DR:DRP220261221-A18` | Ebara Precision Electronics 부문은 2026년 3분기 수주 +112.2% YoY를 기록했고 연간 수주 전망을 500억엔 상향했다. | 112.2 % YoY | 2026-3Q | **B** | 1 | not_checked | − | 단일 2차 출처 — 원출처 확인 전 수치 사용 금지 | https://finance.biggo.com/news/JP_6361.T_2026-12-02 |
| `DR:DRP220261221-A19` | Ebara는 2025년 매출 9,583억엔·EBITDA 마진 15.5%에도 운전자본·CapEx 부담으로 FCFE -515억엔 적자를 기록했다. | -515 억엔 (FCFE) | 2025-FY | **B** | 1 | not_checked | − | 단일 2차 출처 — 원출처 확인 전 수치 사용 금지 | https://www.smartkarma.com/insights/primer-ebara-corp-6361-jp-aug-2026 |
| `DR:DRP220261221-A21` | 삼성전자 미국 테일러 팹 본격 양산은 장비 납품·현장 작업 지연으로 2027년 10월로 6개월 이상 연기될 전망이다. | 2027-10 년-월 (6개월+ 지연) | 2026-12 | **B** | 1 | not_checked | − | 단일 2차 출처 — 원출처 확인 전 수치 사용 금지 | https://kbench.com/?q=node/284071 |
| `DR:DRP220261221-A26` | 글로벌 액침냉각 시장은 2026년 약 9.31억 달러 규모로 추정되나 전용 탱크·맞춤형 서버·유럽 PFAS 규제 장벽에 직면해 있다. | 9.31 억 달러 | 2026-03 | **B** | 1 | not_checked | − | 단일 2차 출처 — 원출처 확인 전 수치 사용 금지 | https://www.supercomputing.news/emerging/data-center-cooling-crisis-immersion-billion-air-obsolete |
| `DR:DRP220261221-A27` | 테슬라·스페이스X의 텍사스 '테라팹(Terafab)'은 2026년 8월 24조원 규모로 공식화된 초기 건설 계획 단계다. | 24 조원 | 2026-08 | **B** | 1 | not_checked | − | 단일 2차 출처 — 원출처 확인 전 수치 사용 금지 | https://www.aitimes.com/news/articleView.html?idxno=213655 |

## ⚖️ 부록 B 반대 증거 — 6건
- [A] NVIDIA 차세대 AI 서버의 45℃ 온수 DLC 표준 채택과 액침냉각 도입 장벽: NVIDIA 공식 발표상 Vera Rubin 등 차세대 AI 팩토리는 기존 인프라와 호환되는 45℃ 온수 직접 액체 냉각(DLC)을 표준으로 채택한 반면, 액침냉각은 전용 탱크·맞춤형 서버·유럽 PFAS 규제 장벽에 직면해 있고 GST의 DART 상용 공급 공시도 부재해 H4 발화 가능성을 반증함 (NVIDIA 공식 블로그 2026-06-21 https://blogs.nvidia.com/blog/liquid-cooling-ai-factories/ / Supercomputing News 2026-03-12 https://www.supercomputing.news/emerging/data-center-cooling-crisis
- [B] 매출 폭증기에도 영업레버리지(DOL > 1) 미작동 및 2분기 이익 역성장: GST는 2Q26 매출 +2%에도 영업이익이 -15% 감소했으며, 3Q26 매출이 +77% 급증했을 때도 영업이익은 +63.5% 증가에 그쳐(탄력성 0.82배) 고정비 레버리지 지속 가설(H1)과 비용 통제 가설(H3)을 정면 반증함 (비건뉴스 2026-11-17 https://www.vegannews.co.kr/news/article.html?no=406233 / 데일리인베스트 2026-08-26 http://www.dailyinvest.kr/news/articleView.html?idxno=71970)
- [B] 생산능력(Capa)·가동률 비공개 및 1분기 미만 수주잔고 가시성: GST는 사업보고서상 생산능력과 가동률 산출을 생략하고 있으며, 2026년 6월 말 수주잔고(968억원)가 3분기 매출(1,379억원)의 0.70배에 불과해 장기 볼륨 가시성과 수주 공백 방어력이 취약함 (GST 사업보고서 2026-03-18 https://www.gst-in.com/board/download.php?board=Y&bbsid=ir&file_name=b_file_1773842804sojrokrhhc.pdf&o_file_name=%5BGST%5D%EC%82%AC%EC%97%85%EB%B3%B4%EA%B3%A0%EC%84%9C%282026.03.18%29.pdf / GST 기업보고서 2026-08-21 https://files-s
- [B] 글로벌·국내 경쟁사의 친환경·칠러 정면 추격 및 환율 노출: 에바라(EBARA)는 무화석연료 전기 플라즈마 스크러버 'Model ELF'의 2026년 양산 출시를 발표했고(구데이터), 국내 경쟁사 유니셈은 3Q26 영업이익 +632.4% 급반등과 칠러 누적 매출 1,630억원으로 GST 칠러(585억원)를 압도하며, 글로벌 1위 아틀라스 콥코조차 9M26 환율 효과 -1,510 MSEK 타격을 기록해 FX중립 및 기술 독점 가설(H2)을 약화시킴 (Ebara Newsroom 2025-12-17 https://www.ebara.com/global-en/newsroom/2025/20251217-01/ / Atlas Copco Q3 2026 Report 2026-10-22 https://www.atlascopco
- [B] 삼성전자 테일러 팹 2027년 10월 재지연 및 SK하이닉스 투자 탄력 조절 명시: 북미 핵심 팹인 삼성 테일러 양산이 장비 납품·현장 작업 지연으로 2027년 10월로 6개월 이상 추가 연기될 전망이며, SK하이닉스 역시 공식 IR에서 투자 규모·시기의 탄력 조절을 명시했고 SEMI 4Q26 전망상 글로벌 장비 성장률도 2026년 +41%에서 2027년 +23%로 감속해 H*의 2027년 하반기 수주 공백 위험을 뒷받침함 (케이벤치 2026-12-10 https://kbench.com/?q=node/284071 / SK하이닉스 공식 IR 2026-10-28 https://news.skhynix.co.kr/q3-2026-business-results/ / SEMI World Fab Forecast 2026-
- [B] 장비 호황기의 운전자본·CapEx 확대에 따른 잉여현금흐름(FCF) 적자 리스크: 글로벌 동종 장비사 에바라(Ebara)는 사상 최대 매출 성장기인 FY2025에 운전자본·설비투자 부담으로 잉여현금흐름(FCFE)이 -515억엔 적자로 전환되었으며, GST 역시 2025년 배당성향(25.68%)의 기준선(25%) 대비 여유폭이 0.68%p에 불과해 H3 자본 규율 지속성의 취약성을 시사함 (Smartkarma 2026-08-07 https://www.smartkarma.com/insights/primer-ebara-corp-6361-jp-aug-2026 / C-Journal 2026-06-26 https://c-journal.co.kr/huff_profileView.jsp?num=440572)
