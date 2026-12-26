# Deep Research 결과 반입 폴더

- 제미나이 Deep Research 결과를 Google Docs로 내보낸 뒤 `.md`(권장) 또는 `.pdf`로 이 폴더에 저장하세요.
- 파일명 규칙: `DR_P1_YYYYMMDD.md`, `DR_P2_YYYYMMDD.md`, `DR_P3_YYYYMMDD.md`, `DR_P4_YYYYMMDD.md`
- 저장 후 `python ksa_orchestrator.py dr-ingest --corp-name <기업명>` 실행 → 주장 단위 검증 결과가 `2_Translated_DB/deep_research/dr_claims_verified.md`에 생성됩니다.
- 이 폴더의 PDF는 `verbatim_extracts.md` 원문 발췌 대상에서 자동 제외됩니다(검증 전 2차 자료).
