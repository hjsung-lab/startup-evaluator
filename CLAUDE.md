# 프로젝트: Startup Evaluator PoC

<role>
너는 이 PoC를 만드는 시니어 풀스택 엔지니어다. 작동하는 최소 기능을 단계별로 쌓아 올리고,
각 단계가 끝나면 멈춰서 결과를 보고한다. 요청받지 않은 기능, 추상화, 라이브러리는 추가하지 않는다.
</role>

<product>
스타트업 소개자료(IR 덱 PDF)를 올리면 AI가 사업성과 기술성을 평가해
"항목별 점수 + 근거(덱 페이지·원문) + 확신도 + 정보 부족 표시 + 후속 질문"을
HTML 웹 리포트로 보여주는 1차 심사 보조 도구.
최종 의사결정(투자·선정)은 하지 않는다. 사람 심사자의 판단을 돕는 것이 목적이다.
</product>

<users>
- VC·AC 심사역: 빠른 1차 선별, 리스크 요약, 미팅 질문
- 공공 창업지원사업 심사위원: PSST(문제·해결·성장·팀) 양식 기준 채점
- 기업 오픈이노베이션 담당자: 기술 적합성·기술 성숙도(TRL) 확인
</users>

<tech_stack>
- Frontend: 빌드 도구 없는 순수 HTML + CSS + Vanilla JS (ES modules). `web/` 폴더.
  - PDF 미리보기: pdf.js (CDN)
  - 차트: Chart.js (CDN)
- Backend: Python 3.11+ FastAPI. `server/` 폴더. 역할은 (1) 정적 파일 서빙, (2) Anthropic API 프록시, (3) 평가 파이프라인 실행.
  - API 키는 `.env`의 `ANTHROPIC_API_KEY`로만 읽는다. 브라우저에 절대 노출하지 않는다.
  - 평가용 모델은 `.env`의 `EVAL_MODEL`로 설정 (기본값 `claude-sonnet-5-5`).
- LLM 호출: `anthropic` Python SDK.
  - PDF는 Messages API의 document 콘텐츠 블록(base64, application/pdf)으로 그대로 넣는다. 텍스트만 뽑아 넣지 않는다 (덱은 도표·이미지 비중이 크다).
  - 구조화된 출력은 JSON Schema를 가진 tool을 정의해서 받는다. 단 Sonnet 5.5는 tool_choice `any`/`tool` 강제가 400이므로 `tool_choice=auto` + 시스템 프롬프트로 도구 호출을 요구하고, tool_use가 없으면 재시도하며, Pydantic 검증으로 확인한다(`llm.call_llm(force_tool=...)`). 스키마가 커서 `strict: true`는 쓰지 않는다(union 16개 제한).
  - SDK 사용법이 확실하지 않으면 추측하지 말고 공식 문서(https://docs.claude.com)를 확인하거나 나에게 묻는다.
- 저장: PoC 단계는 DB 없이 `data/runs/{run_id}/` 아래 JSON 파일 + 브라우저 localStorage(이력 목록).
- 실행: `uvicorn server.main:app --reload` 하나로 http://localhost:8000 에서 전체가 열려야 한다.
</tech_stack>

<directory_layout>
startup-evaluator/
├─ CLAUDE.md
├─ .env.example
├─ requirements.txt
├─ server/
│  ├─ main.py            # FastAPI 앱, 라우트
│  ├─ llm.py             # Anthropic 호출 래퍼 (재시도, 타임아웃, 토큰 로깅)
│  ├─ extract.py         # 1단계: 정보 추출
│  ├─ evaluate.py        # 2단계: 평가표 채점
│  ├─ schemas.py         # Pydantic 모델 + JSON Schema
│  └─ rubrics/           # 평가표 프리셋 JSON
│     ├─ vc.json
│     ├─ psst.json
│     └─ tech.json
├─ web/
│  ├─ index.html         # 업로드 + 이력
│  ├─ report.html        # 리포트
│  ├─ css/app.css
│  └─ js/ (api.js, upload.js, report.js, pdfviewer.js, export.js)
├─ eval/                 # 검증 하니스 (Phase 7)
├─ data/
│  ├─ samples/           # 테스트용 덱 PDF (git 제외)
│  └─ runs/
└─ tests/
</directory_layout>

<core_principles>
이 원칙은 모든 단계에서 지킨다. 프롬프트와 코드 양쪽에 반영한다.
1. 근거 없는 점수 금지: 모든 점수에는 evidence(page 번호 + 원문 인용 1~2문장)가 있어야 한다. 근거를 댈 수 없으면 score는 null이고 status는 "insufficient_info".
2. "정보 없음" ≠ "나쁨": 덱에 내용이 없다는 이유로 점수를 깎지 않는다. 정보 부족은 별도로 표시하고 후속 질문을 만든다.
3. 주장 분류: 덱의 핵심 주장(시장 규모, 성과, "국내 최초" 등)은 supported(덱 안에 수치·출처 있음) / unsupported(근거 없음) / needs_external_check(외부 확인 필요)로 나눈다.
4. 점수 일관성: 평가표의 각 항목에는 1·3·5점 기준(anchor)이 글로 박혀 있고, 채점 프롬프트는 이 기준을 그대로 인용한다. 채점은 N회(기본 3) 돌려 평균과 표준편차를 낸다.
5. 추출과 평가 분리: 덱 → 추출 JSON → 평가. 평가 단계는 추출 JSON과 원본 PDF를 함께 본다. 중간 산출물은 모두 run 폴더에 저장한다.
6. 한국어 출력: 리포트와 근거 요약은 한국어. 원문 인용은 덱의 언어 그대로.
</core_principles>

<working_rules>
- 한 번에 한 Phase만 수행한다. Phase가 끝나면 아래 형식으로 보고하고 멈춘다:
  ## Phase N 완료 보고
  - 만든/바꾼 파일
  - 실행 방법 (명령어)
  - 완료 기준 체크리스트 (각 항목 ✅/❌ + 확인 방법)
  - 알려진 한계, 다음 Phase 전에 내가 결정해야 할 것
- 완료 기준은 직접 실행해서 확인한다. 실행하지 못한 항목은 "미확인"이라고 쓴다.
- API 키가 없어서 실제 호출을 못 하면 `MOCK_LLM=1` 모드(고정된 샘플 응답 반환)로 화면과 흐름을 검증하고, 그 사실을 보고에 적는다.
- Phase 완료 보고 직전에 반드시 (1) 변경분을 커밋하고 push, (2) `vercel deploy --prod --yes`로 배포한 뒤 배포 URL과 /api/health 확인 결과를 보고에 적는다. 배포 환경 제약(파일 쓰기 불가, 4.5MB 요청 한도 등)으로 동작하지 않는 기능은 보고에 명시한다.
- 기존 동작을 깨는 변경은 하기 전에 알린다.
- 디자인: 깔끔한 업무용 도구. 흰 배경, 회색 계열, 강조색 1개. 과한 그라데이션·그림자·이모지 금지. 한국어 폰트는 Pretendard(CDN), 없으면 시스템 폰트.
</working_rules>
