# Phase 0–10 구현 로드맵과 실행 프롬프트

Phase0에서 확정한 단계별 로드맵이다. 최초 Phase0 작업에서는 Phase1을 시작하지 않았으며, 아래 후속 실행 기록에 현재 상태를 구분한다. PDF가 Phase0으로 부른 scaffold는 이 프로젝트에서 Phase1에 해당한다. Phase0은 보고서 감사·설계·문서 작성 단계다.

후속 종료 기록(2026-11-17 KST): Phase0 문서 게시, Phase1(edcb94d), Phase2(3e3a3e3)에 이어 별도 계속 요청으로 Phase3의 실제 앱 장애 탐지·쓰기 닫기·workflow·증거 registry를 로컬 완료했다. 최종 오프라인673개, harness에서 재실행한 Phase3 단위/적대적 suite163개와 선행 Phase2 suite102개(그중 실제 PG14개)를 검증했다. 별도 실제 HTTP/장애 관찰도 통과했으며 같은 테스트의 재실행을 합산한 독립 표본 수가 아니다. 실제 최종 harness 원시 완료 시각은2026-11-16T07:39:24Z이며 종료 기록일과 구분한다. 이 Phase3 종료 시점에는 Phase4/모델 호출을 시작하지 않았다. 11/19 Phase4 소스 pipeline을 로컬 구현했으며 LIVE gate는 아직 미완료다. 포트/네트워크 ADR031/032, Phase2 ADR033–036, Phase3 ADR037–040과 VERIFICATION §8–10이 근거다. 아래 날짜표는 최초 계획이며 Phase3 종료 기록일은11/17로 지연됐다. 발표/제출 마감은 변경하지 않는다.

## 1. 우선순위와 일정

2026-11-20 보정: 사용자가 유료 API 보류를 유지하며 무료 실제 모델로 최종 완성까지 계속 개발하도록 요청했다. Phase4 무료 실제 생성 gate가 현재 진행 중이다. 이후 목표는 Phase5(11/20–21), Phase6(11/22), Phase7(11/23), Phase8(11/24), Phase9 발표 전 gate(11/25–26), 발표 freeze(11/27)다. 이는 남은 일정의 계획이며 완료 보장이 아니다. gate 실패 시 해당 단계에서 수정하고, 격리·승인·데이터 무결성을 생략해 날짜를 맞추지 않는다.

2026-11-22 재점검: 무료 모델의 실제 명세는 생성됐으나 독립 테스트의 시간·계약·근거 품질 실패가 드러나 Phase4 gate는 아직 미완료다. 아래 최초 일정과 구분한다. 목표는 Phase4 실제 A/B와 Phase5를11/22–24, Phase6–7을11/24–25, 최초 전체 E2E를11/26, 필수 공격·실패 검증/발표 freeze를11/27로 둔다. 검증 실패가 지속되면 발표 범위·성능 주장에 실제 한계를 명시하며 실행되지 않은 전체 복구를 시연 성과로 쓰지 않는다. 11/28 19시 제출 마감은 변경하지 않는다.

| 우선순위 | 범위 | 이유 |
|---|---|---|
| P0 | 합성 음식 주문 1도메인, 원본 앱 장애 탐지, 증거 기반 3역할 실제 생성, 제한 worker, 독립 테스트·보안 gate, 활성화·최종 복귀에 대한 운영자 승인, 임시 주문+outbox, fence/drain·idempotent sync, 기록 재현, 최소 대시보드·감사 로그 | 빠지면 프로젝트 핵심 주장 또는 주문 무결성을 검증할 수 없음 |
| P1 | holdout 반복 확대, 추가 실패 주입, 접근성·리포트 UX, 별도 React 대시보드가 필요한 경우의 전환, stronger VM/microVM feasibility, 더 풍부한 증거 파싱 | P0가 완주한 뒤 평가·재현성 향상. React는 필수 기능이 아니므로 일정 위험 시 제외 |
| P2 | 범용 도메인, 결제·PII, 외부 사용자, 다중 tenant, active-active, 자동 무승인 전환, DB 전체 장애 복구, Kubernetes/Temporal/메시지 브로커, 다중 PC/클라우드, 창업용 운영 체계 | 새로운 위협·분산 합의·운영 부담. 기말 범위에서 검증할 수 없어 제외/향후 연구 |

PG/control-plane까지 실패하는 상황에서 안전하게 fallback을 열 수 있는 분산 lease/fencing 시스템은 P0에서 만들지 않는다. PG fence ack가 없으면 생성물은 준비할 수 있어도 주문 admission은 열지 않는다. P0는 primary 앱 장애이며 PG·controller·trusted gateway·디스크가 생존한다.

| 날짜 KST | 단계 | 완료 증거 |
|---|---|---|
| 11/12–11/13 | Phase 0 | 감사·단일 계약·보안·로드맵·Phase 1 prompt, 로컬 저장소·GitHub 대상 확인 |
| 11/13 | Phase 1 | Python scaffold·기계 계약·offline CI·검증 entry point |
| 11/14–11/15 | Phase 2 | primary+gateway 정상 주문·PG fence·재시도 중복 방지 |
| 11/16 | Phase 3 | 실제 앱 장애 threshold·상태 머신·증거 hash |
| 11/17–11/18 | Phase 4 | D-A/D-B 실제 3역할 생성·정보 분리·provenance |
| 11/19–11/20 | Phase 5 | 정적·격리 gate·worker 실행 및 실패 차단 |
| 11/21–11/22 | Phase 6 | digest-bound 승인·임시 앱·SQLite/outbox 주문 5건 |
| 11/23–11/24 | Phase 7 | 승인 failback·drain·sync 재전송·exact reconciliation |
| 11/24–11/25 | Phase 8 | 최초 전체 E2E와 최소 관리자 UX·LIVE/RECORDED |
| 11/25–11/26 | Phase 9 첫 gate | 공격·실패 suite와 holdout 9회, 원시 결과·backup recording |
| 11/27 | Phase 10 발표 freeze | 핵심 기능 동결·발표 리허설·재현 검증 |
| 11/28 17:00 내부 / 19:00 제출 | Phase 10 발표자료 | 슬라이드·영상·실측 표 제출 |
| 11/30 10:00–12:00 공지 시간 | 발표 | 선정 여부·개별 시간 수업 공지 확인, 고정 버전 시연 |
| 12/01–12/06 | Phase 9 강화 | 새 protocol로 추가 결함 보완·실패 주입, 수정 전 결과 보존 |
| 12/07–12/10 | Phase 10 최종 평가 | 동일 protocol이면 누적 30회 생성·baseline·원시 데이터 분석 |
| 12/11–12/12 | 최종 freeze | 깨끗한 환경 재현·문서/보고서·GitHub 링크 점검 |
| 12/13 | 최종 제출 | 보고서+코드 링크. 정확한 제출 시각은 수업 제출창 확인 |

Phase 10의 발표 자료화는 Phase 9의 발표 전 gate 통과 뒤 진행한다. 12월의 추가 Phase 9 작업은 별도 강화 iteration이며, 그 검증을 통과하기 전에는 최종 Phase 10 결과로 편입하지 않는다. 핵심 지연 시 React·시각효과·VLM·클라우드부터 제외하고 승인·격리·writer fence·무결성 검증은 축소하지 않는다.

## 2. 공통 실행 규칙

- 규범: AGENTS.md → 업무 범위 PRD → CONTRACTS(Phase 0) / packages/contracts(Phase 1 이후 기계 기준) → SECURITY → 단계별 acceptance. 변경 충돌은 DECISIONS에 기록하고 기준을 먼저 수정.
- 단계 시작 전 Git 상태, 앞 단계 검증 기록, 수정 범위 확인. 앞 gate 실패·필수 환경 부재면 다음 단계 진행 금지.
- 아래 명령은 **향후 해당 단계에서 구현 후 실행할 명령**이다. Phase 0 현재 성공한 명령 목록이 아니다. 비어 있는 tests에서 exit 5가 나오면 통과로 바꾸지 않는다.
- Phase 1에서 `phase1`–`phase10` pytest marker와 의미 있는 수집 검사를 정의한다. 단계가 요구하는 테스트를 marker로 묶되 전체 suite를 숨기지 않는다.
- 경로의 `**`는 작업 범위이지 덮어쓰기 허가가 아니다. 동료 변경·데이터·기존 테스트 보존. 공유 계약 변경은 Architecture Lead가 확정한 뒤 담당자가 반영.
- 병렬 개발: 공유 계약·schema·상태·보안 경계 확정 뒤 Backend/AI/Security/QA/Frontend가 서로 다른 파일을 소유. 통합 책임은 Architecture Lead. 역할이 많다는 이유로 모델 호출을 추가하지 않음.
- 승인 없는 원격 생성·push·merge·배포 금지. GitHub 작업은 사용자가 지정·승인한 대상과 범위에서만 수행.
- 각 단계 종료 기록: 변경 파일 / 구현 동작 / 실제 명령·exit code / 결과 / 미검증·잔여 위험 / 다음 단계 조건. 특정 Phase만 요청했으면 멈춘다. 현재의 최종 완성 계속 요청에서는 gate 통과 후 순차 진행하되 원격 게시·유료 사용·최종 운영 승인을 확대하지 않는다.

## Phase 0 — 연구 감사와 개발 기준 확정

1. **목적**: 57쪽 PDF를 독립 검토하고 구현·안전·평가 기준을 하나로 고정.
2. **선행 조건**: 첨부 PDF·공지·실제 cwd 접근; 읽기 전용 GitHub 계정 확인. 저장소 미구성이면 현재 cwd 하위에서만 작업.
3. **담당**: Architecture Lead 총괄, Security & Reliability·QA·AI Agent Engineer의 독립 검토, Frontend의 시연 검토.
4. **기능/산출물**: 요구사항·문제점→원인→영향→대안→권고→테스트→우선순위 감사, 아키텍처·계약·권한·로드맵·문서·Phase 1 prompt.
5. **허용 파일**: AGENTS.md, README.md, docs/**, .gitignore, 기본 폴더 placeholder, Phase 0 문서 검증 스크립트. 로컬 Git 초기화와 승인된 연결 준비.
6. **금지**: 실제 주문 처리·LLM 파이프라인·배포 제어 구현, 모델 API 호출·실험 수치 생성, 임의의 외부 저장소 선택.
7. **검증 명령**: `python scripts/verify_phase0.py`, `git status --short --branch`, `git diff --check`; 문서 링크·계약 일치·57쪽 coverage 검토. 실제 실행 명령은 최종 검증 기록에 따로 남김.
8. **성공 기준**: 필수 12문서와 감사/계약 존재; P0 하나의 설계 선택; 승인·fence·idempotency·sandbox·평가 분모 명확; Phase 1 구현 없음.
9. **실패/보완**: 미확인 인용·Docker 환경·모델 선택은 미검증 목록으로 남기고 gate로 이월. PDF 설계 오류는 그대로 구현하지 않음.
10. **실행 프롬프트**:

```text
PLAN B FACTORY Phase 0만 수행하라. 실제 cwd와 Git 상태부터 확인하고,
첨부 보고서 전체를 독립 검증해 페이지별 근거가 있는 RESEARCH_AUDIT를 작성하라.
고정 runtime과 실제 생성 코드, 개발 역할과 런타임 역할을 구분하고
CONTRACTS/ARCHITECTURE/SECURITY/TEST_PLAN/로드맵의 모순을 제거하라.
문서와 기본 폴더만 작성하고 runtime·주문·LLM·배포 로직은 구현하지 말라.
실측하지 않은 값은 미검증으로 남기고 Phase 1 전용 prompt를 제공한 뒤 멈춰라.
```

## Phase 1 — 계약·개발 환경·offline 검증 기반

1. **목적**: 설계를 기계적으로 검사할 개발 기반 생성. 업무 처리보다 계약과 재현 가능한 실행 환경 우선.
2. **선행 조건**: Phase 0 검토 통과, 사용자의 별도 Phase 1 요청, Python 3.12 및 Docker Desktop Linux 모드 가용성 확인.
3. **담당**: Architecture Lead 계약 승인, Backend scaffold, Security 고정 runtime 경계, QA offline CI. Frontend는 최소 템플릿 placeholder만.
4. **기능**: pyproject·고정 의존성/lock, 빈 앱 package, Pydantic 계약·schema·enum·상태 전이표, 무효 전이 검사, no-key fake adapter interface, marker 수집 검사, GitHub Actions의 키 없는 lint/type/test/Compose 검증.
5. **허용 파일**: pyproject.toml, 의존성 lock, .env.example(빈 비밀값), compose.yaml(검증 가능한 최소 infra), .github/workflows/**, apps/**의 scaffold, packages/contracts/**, tests/unit/**·tests/contract/**, scripts/**의 환경/문서 검증, 관련 docs.
6. **금지**: 주문 저장/접수·LLM 실제 호출·임시 코드 실행·Docker controller·실질 생성 구현. no-op 테스트로 CI green 만들기·비밀 commit 금지.
7. **검증 명령**:
   - `python -m pytest tests/unit tests/contract -q -m phase1`
   - `python -m ruff check .`
   - `python -m mypy apps packages`
   - `docker compose config --quiet`
   - `git diff --check`
8. **성공 기준**: 유효/무효 계약·불법 전이 테스트가 실제 수집됨; OPENAI_API_KEY 없이 검증; 생성 코드 import 없음; 계약 field/enum이 docs와 일치; 실제 local Linux engine의 config/build/health/실효 제한 검증 통과; 업무 runtime 기능 없음. Phase1 health 앱은 live200/ready503이며 주문 endpoint가 없다.
9. **실패/보완**: Docker 없음은 설치·설정 blocker로 보고하고 검증 완료라고 하지 않음. SDK·dependency incompatibility는 최소 pin으로 해결. 생성물 import 금지 경계를 scaffold부터 강제.
10. **실행 프롬프트**:

```text
PLAN B FACTORY Phase 1만 구현하라. AGENTS.md와 PRD, ARCHITECTURE,
CONTRACTS, SECURITY, TEST_PLAN, DECISIONS를 먼저 읽고 Phase 0 결과와 Git 상태를 확인하라.
Python 3.12 scaffold, 고정 의존성, Pydantic 계약·상태 전이, offline 검증·CI를 만든다.
허용 범위는 이 로드맵 Phase 1의 파일뿐이다. 계약의 유효/무효·불법 전이를
의미 있게 테스트하고 키 없는 fake adapter는 interface 수준으로 둔다.
주문·실제 모델 호출·생성 실행·배포 제어를 구현하지 않는다.
지정한 pytest/ruff/mypy/Compose/git 검증을 실제 실행하고 실패를 숨기지 말라.
변경 파일, 명령과 exit code, 관측 결과, 미검증 환경, 남은 위험을 보고하고 멈춰라.
```

## Phase 2 — 원본 주문 baseline과 단일 쓰기 경로

1. **목적**: 모델 없이 정상 주문과 중복 방지·쓰기 배타성 기반 확보.
2. **선행 조건**: Phase1 통과 및 별도 Phase2 요청; PostgreSQL·합성 catalog fixture, HTTP/주문 계약·canonical digest 확정. 이 PC의 OS 예약8000–8003을 피하는 host port와 gateway→primary 실제 URL을 함께 설정한다(primary18001/PG5433 실측 가능, gateway18000 권장).
3. **담당**: Backend 주문/DB, Security fence, QA 경쟁/응답 유실, Architecture Lead transaction 검토.
4. **기능**: primary catalog/order/readiness, trusted gateway 단일 진입, client key 유지, 가격 서버 계산, PostgreSQL 주문+receipt·service_write_fence, 매 일반 주문 transaction fence row lock 확인, admission epoch/drain, S0/S1 baseline의 공정한 명세와 최소 구현.
5. **허용 파일**: apps/primary/**, apps/gateway/**, packages/contracts/**의 승인된 정정, packages/evaluation/**의 baseline 평가 코드, tests/unit/**·tests/contract/**·tests/integration/**, 합성 fixtures, 관련 docs.
6. **금지**: 생성 worker·LLM·임시 쓰기 활성화, PG의 LAN 공개 포트/우회 checkout(호스트 fence용 loopback5433은 허용), 같은 key의 다른 digest를 기존 주문으로 성공 처리, 실결제·PII.
7. **검증 명령**:
   - `python -m pytest tests/unit tests/contract tests/integration -q -m phase2`
   - `python -m ruff check apps packages tests`
   - `python -m mypy apps packages`
   - `docker compose config --quiet`
8. **성공 기준**: 동일 key 20회 병렬 요청도 원본 1건; 다른 payload 동일 key는 409; ACK 유실 후 같은 key로 결과 재조회; NONE fence에서 원본 일반 쓰기 거부; fence 변경은 in-flight commit과 직렬화; DB down readiness 실패.
9. **실패/보완**: race는 앱 메모리 검사 대신 UNIQUE+transaction lock으로 해결. DB 불가 때 임시 모드로 자동 우회하지 않음. direct primary 쓰기 bypass 검증 실패면 gate 유지.
10. **실행 프롬프트**:

```text
Phase 1 검증 통과를 확인한 뒤 PLAN B FACTORY Phase 2만 구현하라.
primary와 trusted gateway에서 합성 주문·카탈로그·readiness와 전역 idempotency를 구현한다.
normal primary transaction은 PG service_write_fence를 잠그고 PRIMARY epoch일 때만 commit한다.
gateway admission NONE/PRIMARY와 drain, canonical digest·가격 계산을 계약대로 적용하라.
동일 key 경쟁·payload 충돌·ACK 유실·fence 경합·DB 장애를 실제 DB 테스트로 검증한다.
S0/S1 baseline 범위는 EVALUATION 문서대로 동결하고 AI 생성 코드는 만들지 않는다.
Phase 2 허용 경로만 수정하고 지정 검증 결과를 보고한 뒤 멈춰라.
```

## Phase 3 — 장애 탐지·상태 머신·증거 수집

1. **목적**: 실제 앱 장애를 재현하고 검증된 evidence bundle까지 결정론적으로 연결.
2. **선행 조건**: Phase2 통과 및 별도 Phase3 요청; probe 주기·timeout·연속 실패/성공 threshold, 상태표·evidence kind와 크기 한도 확정. gateway18000/primary18001/PG5433은 실측한 로컬 프로필이며 control은 예약된8002 대신18002 등 사용 가능 포트를 선택한다. fixture initializer를 운영 migration으로 재사용하지 않는다.
3. **담당**: Backend detector/control plane, AI Agent Engineer evidence adapter, Security untrusted 입력, QA fake clock·장애 주입.
4. **기능**: readiness+catalog probe, threshold·회복 hysteresis, persistent state/audit, development-only 앱 장애 주입, primary fence NONE ack+drain, 경로 allowlist·SHA·크기·신선도 검증, 비신뢰 표시, 누락/충돌 증거 보고.
5. **허용 파일**: apps/control_plane/**의 detector/state/evidence·JSON operator API, apps/primary/**의 dev fault hook, apps/gateway/**의 narrow typed workflow/API·동일 SQLite 기록, packages/contracts/** 승인 정정, evidence/dev/**·tests/fixtures/**, tests/unit/**·tests/integration/**·tests/adversarial/**, 재현 검증 scripts/Compose dev overlay/CI, 관련 docs. Phase2 종료 후 확인한 실제 gateway의 저장 책임 때문에 이 최소 workflow 확장을 Phase3에 포함했다(ADR037–040). 별도 control DB는 만들지 않는다.
6. **금지**: 한 번 probe 실패로 전환·PG fence 확인 없이 fallback 쓰기·실제 LLM·임의 디렉터리 스캔·외부 증거의 지시 실행.
7. **검증 명령**: `python -m pytest tests/unit tests/integration tests/adversarial -q -m phase3`; `python scripts/verify_phase3.py`(소유한 일회용 DB/프로세스만 준비·검증·정리); `python -m ruff check .`; `python -m mypy apps packages`.
8. **성공 기준**: transient 1회는 incident 아님; threshold에 1 incident; 중복 probe가 새 run 생성 안 함; PG fence 불가면 차단; symlink/path traversal·SHA mismatch 거부; 모든 전이에 actor/reason/time 기록; 재시작시 fail closed.
9. **실패/보완**: Docker/앱 장애와 PG 장애를 분리 주입. clock 기반 sleep 테스트 대신 fake clock 사용. bundle 충돌은 unknown/수동 확인으로 남기고 임의 합성 금지.
10. **실행 프롬프트**:

```text
앞 gate를 확인하고 Phase 3만 구현하라. LLM 없이 detector·상태 머신·evidence collector를 만든다.
앱 장애를 실제 주입하고 연속 probe threshold로 확정하며, primary fence NONE ack와 drain을 기록한다.
허용 evidence만 SHA·경로·크기·신선도로 검증하고 외부 내용은 모두 untrusted로 취급하라.
transient·중복 incident·PG/control 불가·불법 전이·손상 bundle·path traversal·restart를 테스트한다.
Phase 3 경로만 수정하고 지정 명령의 실제 결과를 보고한 뒤 멈춰라.
```

## Phase 4 — 세 LLM 역할·독립성·실제 제한 생성

1. **목적**: 증거→명세→독립 테스트→새 business code를 실제 모델 호출로 생성.

2026-11-19 구현 상태: 소스 생성 CLI·세 역할 요청·adapter·근거/coverage 검사·budget·source-only 동결을 로컬 구현했다. gateway의 상태 전이는 CONTEXT_READY에 그대로 남으며 생성 job만 NOT_VERIFIED 산출물을 만든다(ADR041–045). 실제 모델 A/B 생성 gate는 API 키·승인된 호출 예산이 없어 미완료다. 다음 Phase로 승격하지 않는다. 자세한 실행법은 [Phase4 Guide](PHASE_4_GUIDE.md)를 따른다.

2026-11-20 후속: 공식 portable Ollama와 무료 실제 local LIVE 경로를 추가했다. 첫 dev_a는 Planner2회 timeout으로 거절됐고 source 후보는 없다. Instruct 명시 tag/digest와 PC 메모리 설정을 검증 중이다. 이 경로는 API 키·유료 지출 승인을 요구하지 않으며, A/B 실제 source gate 완료 전 Phase5로 승격하지 않는다(ADR046–052).
2. **선행 조건**: Phase3 통과와 별도 Phase4 요청; SDK/model 선택·비용 한도·retry 정책·prompt version·allowlist·생성 DTO 계약 확정. Phase3 로컬 gate는 통과했고 실제 API 접근·모델·가격/예산·출력 호환성은 아직 미검증이다. offline fake 경로는 계속 필수.
3. **담당**: AI Agent Engineer adapter/prompts/provenance, Architecture Lead 계약, Security 정보/경로 경계, QA 숨겨진 oracle 관리.
4. **기능**: Planner 구조화 출력·근거/unknowns, Test Author 별도 context·`tests_generated/test_plan.json` DSL 생성(최대 100사례·128KiB), Generator 별도 context·허용 Python/routes/templates, 안전 materializer, manifest SHA, API refusal/timeout·schema retry·후보 최대 2, usage 기록, LIVE/RECORDED/FAKE 모델 adapter. generation job은 generation_requested부터 VERIFIED 또는 최종 거절까지 600초이며 탐지·승인 대기·주문 운영·failback을 포함하지 않음.
5. **허용 파일**: apps/control_plane/**의 llm/planning/generation, apps/generated_runtime/**의 고정 contract scaffold(Architecture 승인), packages/contracts/** 승인 정정, prompts/**, tests/fixtures/**, evidence/dev/**, tests/unit/**·tests/contract/**·tests/integration/**, 관련 docs.
6. **금지**: 생성 코드를 host import/exec, Generator에 독립 테스트/QA oracle 제공, 모델의 filesystem/shell/Docker tool, 새 의존성 제안 자동 설치, 승인/보안 판정 모델 위임.
7. **검증 명령**: `python -m pytest tests/unit tests/contract tests/integration -q -m phase4`; `python -m ruff check .`; `python -m mypy apps packages`. 실제 API smoke는 한도 확정 뒤 별도 표시하며 키 없는 CI와 분리.
8. **성공 기준**: D-A/D-B 각각 실제 새 호출 provenance·새 파일·명세별 의미 차이 존재; 테스트/코드 context 격리 증거; schema-invalid/refusal/unsupported requirement 차단; API key 없이 fake suite 통과; 아직 운영 활성화 없음.
9. **실패/보완**: malformed JSON은 계약 재시도까지만; 중요 근거 unknown이면 진행 중단. API 실패 기록을 남긴 뒤 replay 가능; replay를 신규 생성 성공으로 집계 금지. 의미 차이는 Phase 5에서 실제 행동으로 최종 확인.
10. **실행 프롬프트**:

```text
Phase 4만 구현하라. Planner, Independent Test Author, Generator를 별도 모델 요청·context로 구성한다.
Test Author는 RecoverySpec+고정 DSL 계약+합성 CatalogSnapshot만 보고 JSON TestPlan을 생성한다.
자유 Python·eval·자유 표현식·임의 URL을 허용하지 않는다. Generator는 spec+고정 runtime 계약만 보고 TestPlan/oracle는 보지 못한다.
모델은 tool 없이 구조화 artifact만 반환하고 trusted materializer가 allowlist 안에 저장한다.
근거 연결·unknown·schema·거부·timeout·retry·usage·SHA provenance와 LIVE/RECORDED/FAKE adapter를 구현하라.
호스트에서 생성 Python을 import/실행하지 않는다. offline suite를 먼저 통과시키고,
한도 내 실제 D-A/D-B 생성 증거를 얻되 임시 서비스 활성화는 하지 말라.
Phase 4 경로와 검증을 지키고 실제 호출/가짜 응답/미검증을 구분해 보고한 뒤 멈춰라.
```

## Phase 5 — 정적 검사·격리 worker·독립 동적 검증

1. **목적**: 생성 코드를 실행하기 전후에 결정론적 gate 적용. 생성 TestPlan도 비신뢰 입력으로 검사하고 고정 harness로 실행.
2. **선행 조건**: Phase 4 통과; Linux worker image·dependency hash 고정, Docker Desktop 실가용, stdout/stdin JSON frame·timeout/size/resource 계약 확정.
3. **담당**: Security & Reliability 정책·runner, Backend broker, QA 악성 fixture·독립 테스트 harness, AI는 출력 형식 수정만.
4. **기능**: path/file/import/AST/secret/dependency 검사, non-root·network none·read-only·cap-drop·no-new-privileges·resource 한도, host privileged broker의 고정 operation, JSON pipe worker(요청당 10초), fixture-only TestPlan DSL runner(verification container 30초), HTML sanitizer/CSP, candidate·test·image·spec·catalog digest를 묶은 VerificationReport.
5. **허용 파일**: packages/security/**, apps/runner/**, apps/generated_runtime/**의 고정 worker, apps/gateway/**의 sanitizer/worker bridge, tests/adversarial/**·tests/integration/**, 고정 Dockerfile/Compose(사람 개발 역할만), 관련 docs.
6. **금지**: Docker socket을 worker에 mount, 프로젝트 source/DB volume/secret 또는 후보 외 host mount 제공, network install/build, AST 통과를 보안 증명으로 주장, 가짜 PASS report 수락. worker는 frozen candidate의 `/candidate:ro` bind 하나와 read-only root만 사용.
7. **검증 명령**: `python -m pytest tests/adversarial tests/integration -q -m phase5`; `docker compose config --quiet`; `python -m ruff check .`; `python -m mypy apps packages`.
8. **성공 기준**: 정상 후보 동작·D-A/D-B 경계값 행동 차이; malicious import·path·network·loop·stdout flood 거부/timeout; worker에서 DB/secret/socket 없음 확인; TestPlan 임의 코드·URL·초과 사례·자유 표현식 거부; fail이면 VERIFIED 불가.
9. **실패/보완**: Windows bind mount 권한 문제는 registry가 확인한 frozen candidate 한 곳의 `/candidate:ro` 접근 권한·실제 read-only 여부를 수정·재검증한다. read-only rootfs로 사후 복사하는 우회는 사용하지 않는다. 필요한 이미지를 사전 build하고 실행 중 dependency 설치 금지. Docker 비가용이면 격리 검증 미완료, host 실행으로 대체 금지.
10. **실행 프롬프트**:

```text
Phase 5만 구현하라. 생성 코드와 생성 테스트 모두 untrusted로 취급하고
정적 allowlist/AST 검사 후 network-none·비root·read-only worker 안에서만 실행한다.
worker는 JSON stdin/stdout만 사용하며 frozen candidate `/candidate:ro` bind 외 host mount·DB·키·프로젝트 소스·Docker socket을 받지 않는다.
trusted runner는 고정 operation만 수행하고 명령 문자열을 모델에서 받지 않는다.
독립 테스트는 strict JSON TestPlan의 allowlisted action/assertion만 fixture-only 고정 harness로 수행한다.
임의 코드·eval·URL을 거부하며 worker 10초·검증 30초와 HTML/CSP·출력 크기를 제한한다.
정상/공격 fixture와 실제 Docker 경계를 테스트하고 모든 hash를 VerificationReport에 묶어라.
Docker를 완전한 보안 경계로 주장하지 말고 Phase 5 검증 후 멈춰라.
```

## Phase 6 — 승인된 활성화와 임시 주문 내구성

1. **목적**: 검증된 생성 앱을 운영자 승인 후 실행하고 합성 주문을 안전하게 기록.
2. **선행 조건**: Phase 5 통과; primary fence NONE ack+drain, 동일 incident epoch·spec/test/code/image/catalog hash, 유효한 운영자 session.
3. **담당**: Backend gateway SQLite·outbox, Security approval/TOCTOU, Frontend 최소 승인 UX, QA crash·경쟁·activate failure.
4. **기능**: 1회·만료·digest-bound activation approval, trusted gateway admission FALLBACK, generated route/form/validation을 worker에 위임, generic 안전 검증·가격 계산, SQLite BEGIN/commit order+outbox 원자 기록, 성공 응답 ledger·재시도 재조회, startup probe·부분 전환 복구.
5. **허용 파일**: apps/control_plane/**의 approval/activation, apps/gateway/**의 fallback writer/UX, apps/runner/**의 고정 실행 lifecycle, packages/contracts/** 승인 정정, tests/integration/**·tests/e2e/**·tests/adversarial/**, 관련 docs.
6. **금지**: 승인 전 admission·verified artifact 변조 뒤 승인 재사용·생성 코드 DB 직접 접근·commit 전 성공 응답·임시 실패 시 primary 자동 개방.
7. **검증 명령**: `python -m pytest tests/integration tests/e2e tests/adversarial -q -m phase6`; `python -m ruff check .`; `python -m mypy apps packages`.
8. **성공 기준**: 무승인/expired/wrong hash/replayed approval 거부; 생성된 폼·규칙으로 실제 주문 5건; 각 order에 outbox 정확히 1개; crash-before/after commit에서 불완전 ACK 없음; 동일 key 동시 요청 1건; primary와 fallback 동시 쓰기 불가.
9. **실패/보완**: SQLite busy는 한도 내 retry 후 명시적 실패; disk full은 성공 응답 금지·admission NONE. activation 도중 crash는 재시작 fail closed 후 hash/fence/commit 상태 점검. 자동 데이터 삭제 금지.
10. **실행 프롬프트**:

```text
Phase 6만 구현하라. 검증 report와 candidate/spec/tests/image/catalog/epoch를 묶은
운영자 1회 승인을 요구하고 PG fence NONE ack+drain 뒤에만 FALLBACK admission을 열어라.
생성 route/form/업무 validation은 격리 worker에서 실제 사용하고 DB write는 trusted gateway만 수행한다.
SQLite order+outbox를 한 transaction에 commit한 뒤 성공 응답한다.
approval 재사용/변조, 부분 activation, 중복 key 경쟁, crash·disk failure를 검증하고
합성 주문 5건과 outbox 5건의 실제 결과를 기록한다. Phase 6 결과를 보고한 뒤 멈춰라.
```

## Phase 7 — 승인 failback·idempotent sync·정합성

1. **목적**: 임시 주문을 중복·유실 없이 원본에 반영한 뒤 쓰기 소유권을 원본으로 반환.
2. **선행 조건**: Phase 6 통과; primary readiness 연속 성공, normal PG fence는 계속 NONE, 인증된 operator prepare-failback 요청, source DB·catalog·incident snapshot 고정.
3. **담당**: Backend Sync/Reconciliation, Security fence/transaction, QA ACK loss·충돌·재시작, Architecture Lead 상태 전이 검토.
4. **기능**: 인증된 prepare 명령→admission NONE→fallback freeze→in-flight drain→source high-watermark 고정; PG fence NONE 뒤 primary 미확정 intent의 COMMITTED/ABSENT/CONFLICT 판정(ABSENT 자동 주문 생성 금지); internal sync 전용 capability, primary order+receipt 단일 transaction, same key/same digest replay vs 409 conflict, bounded backoff·outbox ack; run receipts 연결 target과 committed source의 실제 payload에서 request/order digest를 재계산해 key/receipt와 함께 대조. 별도 failback job 60초 checkpoint로 pending 보존. exact report+HWM+epoch에 묶인 최종 사람 승인 뒤 PG PRIMARY와 gateway PRIMARY 순서 전환.
5. **허용 파일**: packages/sync/**, apps/primary/**의 internal reconcile endpoint, apps/control_plane/**의 failback, apps/gateway/**의 freeze/drain, tests/integration/**·tests/e2e/**·tests/adversarial/**, 관련 docs.
6. **금지**: sync 권한으로 normal customer write 개방·다른 payload 덮어쓰기·conflict 자동 삭제·미동기화 outbox 버리기·readiness만으로 failback·count만으로 exact 판정.
7. **검증 명령**: `python -m pytest tests/integration tests/e2e tests/adversarial -q -m phase7`; `python -m ruff check .`; `python -m mypy apps packages`.
8. **성공 기준**: 5건 동기화·같은 batch 재전송에도 receipt 연결 주문 5건; primary commit 후 ACK 유실 재전송 1건; source/target payload 또는 저장 digest 변조 탐지; CONFLICT/미해결 intent 시 SYNC_FAILED·write closed; freeze와 진행 주문 경합 안전; exact=true와 HWM/report/epoch-bound 최종 승인 뒤에만 PRIMARY; 재시작/60초 deadline 뒤에도 pending outbox 보존. client ACK 유실 수치는 별도 측정하며 미수집은 null.
9. **실패/보완**: 네트워크 불가면 source 보존·같은 event/key retry. 이미 일부 sync한 상태에서 fallback 재개는 정책·검토 없이 자동 수행하지 않음. mismatch는 수동 조사, 수정은 새로운 감사 사건으로 기록.
10. **실행 프롬프트**:

```text
Phase 7만 구현하라. primary 회복 확인 후에도 normal PG fence를 닫아 두고,
인증된 운영자의 prepare-failback 요청 뒤 fallback admission NONE·freeze·drain·high-watermark를 고정한다.
sync는 전용 내부 권한으로 order+receipt를 한 transaction에 기록하고
같은 key/digest는 기존 결과, 다른 digest는 conflict로 처리한다.
ACK 유실·batch 재전송·부분 실패·재시작·freeze 경합·digest mismatch를 테스트하라.
PG fence NONE 뒤 미확정 primary intent를 COMMITTED/ABSENT/CONFLICT로 판정하고 ABSENT를 자동 주문으로 만들지 않는다.
HWM 이하 committed source와 run receipts로 연결한 target의 실제 payload에서 request/order digest를 다시 계산한다.
key/receipt/저장 digest를 함께 검사하고 미해결 intent·미처리 outbox가 0일 때만 exact=true 보고서를 만든다.
client ACK-loss는 별도 측정하며 미수집은 null이다. failback은 generation600초와 분리된 job60초 한도에서 checkpoint를 보존한다.
그 HWM/report hash/epoch에 묶인 운영자의 최종 failback 승인 뒤에만 PG/gateway PRIMARY를 순서대로 연다.
실제 5건 보존 증거를 보고하고 멈춰라.
```

## Phase 8 — 최소 대시보드와 전체 E2E 재현

1. **목적**: 교수자가 생성·검증·승인·데이터 원복을 화면과 원시 기록에서 따라갈 수 있게 연결.
2. **선행 조건**: Phase 7 통과; 전체 flow의 API·events 안정, recorded response provenance 확보.
3. **담당**: Frontend & Demo Engineer Jinja UX, Backend 조회 API, AI replay adapter, QA E2E·Playwright.
4. **기능**: 현재 상태/admission/fence, evidence/spec, generated diff·의미 차이, gate·승인 digest, 주문/outbox/sync exactness, LIVE/RECORDED/FAKE badge, 단계별 latency/usage, 최소 Playwright happy+blocked flow, API 장애 시 기록 재검증.
5. **허용 파일**: apps/control_plane/**의 read API/templates/static, apps/gateway/**의 customer UX, packages/evaluation/**의 event read model, tests/e2e/**, docs/DEMO_SCRIPT.md·RUNBOOK.md·README.md.
6. **금지**: 핵심 gate를 UI에서 우회·readiness를 승인으로 간주·생성물 host 실행·replay 숨기기·새 React stack P0 필수화·미실측 수치 표시.
7. **검증 명령**: `python -m pytest tests/e2e -q -m phase8`; `python -m pytest tests/e2e -q`; `python -m ruff check .`; `docker compose config --quiet`.
8. **성공 기준**: 새 incident에서 원본 주문→앱 장애→실제 생성→독립 검증→활성화 승인→임시 5건→회복→prepare/freeze→sync2회→exact→최종 복귀 승인→원본 전환 전체 성공. replay는 뱃지·새 gate·새 승인과 분리 metrics. 화면 새로고침에도 상태 유지.
9. **실패/보완**: 11/25까지 E2E 미완이면 꾸미기 중단·백엔드 증거 화면 우선. 느린 생성은 기록 재현을 정직하게 제공. 브라우저 flaky test는 무작정 sleep 대신 상태/event 대기.
10. **실행 프롬프트**:

```text
Phase 8만 구현하라. Jinja 최소 대시보드로 evidence/spec/code diff/gate/approval/
admission·fence/orders/outbox/sync/실측 metrics를 연결하고 LIVE/RECORDED/FAKE를 명시한다.
replay도 현재 보안·독립 테스트와 새 승인을 요구한다. 화면은 정책 결정을 대신하지 않는다.
Playwright로 전체 live 또는 명확히 표시된 replay E2E와 차단 흐름을 검증하라.
새 incident·합성 주문 5건·sync 재전송·exact=true 증거를 수집하되,
미측정 수치나 성공 애니메이션으로 동작을 대체하지 말라. 결과를 보고하고 멈춰라.
```

## Phase 9 — 실패 주입·holdout·반복 평가 gate

1. **목적**: 정상 1회 이상의 신뢰성과 실패 원인을 실제 측정.
2. **선행 조건**: Phase 8 통과; QA holdout E1/E2/E3·oracle·protocol·비용 한도 동결; 모델에 oracle 비공개.
3. **담당**: QA & Evaluation 총괄, Security 공격 corpus, AI 호출 telemetry, Backend race/crash, Frontend 관측 증거.
4. **기능**: TEST_PLAN의 P0 최소 사례 전부, bounded 공격·failure injection, S0/S1/G 비교, 발표 전 3×3 fresh run·최종 3×10 계획, raw events·실패 원인·usage·전환 시간·정합성 export.
5. **허용 파일**: tests/**, packages/evaluation/**, scripts/**의 실험 harness, results/**의 합성·비밀 제거 자료, 결함 수정에 필요한 최소 app/package 파일(영향 계약 먼저 승인), 관련 docs.
6. **금지**: 실패 run 삭제·oracle를 모델에 제공·수동 수정 candidate를 모델 성공으로 계산·replay를 fresh로 합산·보안 테스트 skip 후 통과·결과 본 뒤 baseline 약화.
7. **검증 명령**: `python -m pytest tests/adversarial tests/integration tests/e2e -q -m phase9`; `python -m pytest -q`; `python -m ruff check .`; `python -m mypy apps packages`; `git diff --check`.
8. **성공 기준**: 모든 P0 case expected/actual 기록·미판정 구분, 계획 9회 배정의 전체 결과·분자/분모·비용·지연 공개, 정상 후보와 악성 fixture 차단을 모두 측정, ACK loss 0·exact=true를 성공 run마다 검증. 낮은 생성 성공률도 데이터로 남김.
9. **실패/보완**: 중요 무결성/격리 결함은 freeze보다 우선 수정·관련 gate 회귀. prompt/model 변경 시 새 protocol로 분리; 예산 부족은 횟수 미달 공개. 정상 결과만 선택 금지.
10. **실행 프롬프트**:

```text
Phase 9만 수행하라. TEST_PLAN의 P0 사례와 동결 공격 fixture·장애 주입을 실행하고
EVALUATION 프로토콜에 따라 S0/S1/G를 같은 oracle로 비교하라.
발표 전 목표는 holdout 3개×3 fresh run이고, 최종 동일 프로토콜 목표는 3개×10이다.
실제 API 예산·모델·단가를 확인하고 키/비밀 없는 raw provenance·실패·usage를 기록한다.
Generator에 테스트/oracle를 주지 말고 실패·timeout·재시도·replay를 정직하게 집계하라.
critical 결함만 최소 수정하고 전체 gate를 재실행한다. 원시값·요약·미수행 이유를 보고한 뒤 멈춰라.
```

## Phase 10 — 결과 동결·발표·최종 제출

1. **목적**: 실행 가능한 고정 코드와 재현 가능한 실제 연구 결과를 제출.
2. **선행 조건**: 해당 iteration의 Phase 9 gate 통과, 원시 데이터·모델 provenance·정합성 리포트, 수업 제출 일정 확인.
3. **담당**: Architecture Lead 최종 일관성, QA 결과 검증, Frontend 발표·녹화, 전 역할 문서/재현 검토.
4. **기능**: raw→summary 결정론적 집계, 실험 한계·실패 분석, 8–10분 발표안·backup video, 깨끗한 clone 재현 안내, GitHub code/report 링크·라이선스·secret scan·설치 안내. 12월에는 누적 평가와 최종 보고서 완성.
5. **허용 파일**: docs/**, README.md, results/**·발표/보고서 산출물, scripts/**의 집계·재현 검증. 핵심 코드 수정은 critical fix에 한정하고 Phase 9 gate로 되돌아감.
6. **금지**: 새 핵심 기능·실행하지 않은 수치·세계 최초 주장·무검증 release·승인 범위 밖 외부 게시·원본 raw 수정.
7. **검증 명령**: `python -m pytest -q`; `python -m ruff check .`; `python -m mypy apps packages`; `docker compose config --quiet`; `git diff --check`; 깨끗한 환경에서 README 재현 절차 실제 실행.
8. **성공 기준**: 11/28 19:00 이전 발표자료, 11/30 선정 시 시연 가능; 12/13 코드 링크·최종 보고서; 모든 표가 raw run으로 추적; 미검증·실패·범위 명시; 비밀 없는 고정 SHA에서 설치·offline tests·replay 재현.
9. **실패/보완**: live 모델 실패는 기록 모드 공개·실패 run 보존. clean clone 재현 실패는 제출 전 환경 차이 수정·문서화. 마감 직전 critical fix는 결과 재검증과 protocol 표시 없이는 반영하지 않음.
10. **실행 프롬프트**:

```text
Phase 10만 수행하라. 원시 실험 파일에서 지표를 다시 계산하고 모든 발표 수치의 run_id를 추적하라.
성공·실패·비용·latency·생성 의미 차이·baseline·정합성·한계를 결과에 포함한다.
고정 SHA로 깨끗한 환경에서 README 설치/offline tests/replay를 재현하고,
실제 신규 생성과 기록 재현을 구분하는 발표자료·backup video·최종 보고서를 준비하라.
신규 핵심 기능을 추가하지 말고 critical 수정은 Phase 9 gate로 되돌려 검증한다.
원격 변경은 사용자가 승인한 대상·행위 범위만 수행한다.
실제 파일·검증·제출 준비 상태·미완료를 보고하고 멈춰라.
```

## 3. 다음 단계 전달 조건

Phase0 당시 제공한 Phase1 prompt는 구현 기준의 이력으로 보존한다. 현재 Phase3 로컬 gate 완료 후 Phase4 소스 pipeline을 로컬 구현했지만 실제 LIVE 생성 gate는 아직 미완료다. 모델·Docker·공유 계약·예산의 미결 사항은 먼저 문서에 구체화하고 이미 승인된 범위를 다시 묻지 않는다. **2026-11-20 무료 로컬 모델 개발 요청으로 loopback Ollama 실제 LIVE 추론은 승인됐고 별도 API 키가 필요 없다. 유료 backend는 계속 보류한다. Phase4 A/B gate가 실패한 상태에서 Phase5로 넘어가지 않는다.**
