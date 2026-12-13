# Test Plan

상태: 전체 시스템 검증 계획과 Phase1–3의 실제 회귀 범위다. 아래74개 ID는 전체 기능의 인수 시나리오이며 일부 정상 주문·탐지·증거·재시작 구성요소를 구현해 검증했다. LLM/격리/임시 주문/승인/sync/E2E까지74개 전체를 통과한 결과는 아니다. Phase3 종료 기록일은2026-11-17 KST, 실제 명령/시각/결과는 [VERIFICATION.md](VERIFICATION.md) §10을 따른다. 단위 테스트 개수를 이74개 ID의 완료 수로 바꾸지 않는다. API/데이터/상태의 기계 기준은 `packages/contracts/`, 설명은 [CONTRACTS.md](CONTRACTS.md), 시스템 구조는 [ARCHITECTURE.md](ARCHITECTURE.md), 보안 정책은 [SECURITY.md](SECURITY.md)이다.

Phase2 후속 검증은 `tests/unit/{test_primary,test_gateway,test_ordering,test_baselines,test_bootstrap}.py`와 `tests/integration/test_phase2.py`가 담당한다. 실제 PG 통합은 명시적인 disposable marker와 local DSN이 있을 때만 실행하며, 단순 skip은 gate 통과가 아니다. `python scripts/verify_phase2.py`는 새 project/DB role을 준비하고 이 통합 suite와 실제 HTTP 20개 동시 주문·restart·DB stop을 확인한 뒤 소유한 자원만 정리한다. 전체 복구74개 사례 완료와 구분하고 실제 수치는 VERIFICATION의 최신 Phase2 기록에 둔다.

Phase3 후속 검증은 detector/fault52개, evidence55개(단위+적대적), workflow22개, control30개, runtime helper4개의 **163개**다. `python scripts/verify_phase3.py`에서 이 suite와 선행 Phase2 102개(오프라인88+실제 PG14)를 skip 없이 재실행했다. 별도의 실제 HTTP 장애·registry·재시작·PG 중지 관찰은 runtime harness가 수행한다. 최종 전체 오프라인 회귀는 **673 passed in32.57s**이며 위 suite와 중복되므로673+102+163을 독립 테스트 수로 더하지 않는다.

- detector/fault: 기본2초 monotonic 간격·3회 실패/회복, 중복 sample·wall clock·stalled/oversized/hash 오류 probe, fault flag/token/scenario 경계.
- evidence: 고정 layout·빈 source .gitkeep 예외·raw hash·freshness·symlink/reparse/hardlink·부분 registry/변조·비신뢰 문구의 비실행.
- workflow/control: same SQLite state/command/audit 원자성, command dedup/CAS·한 active run·실제 fence/evidence guard, 미래 command501, startup close/drain·RECOVERY_REQUIRED·반복 restart·bounded pending retry/오류 보존.
- helper: 서비스 환경 allowlist에서 admin/model/PBF_TEST secret 제외, 자신이 생성한 process handle만 bounded stop. 실제 서비스의 customer identity나 완전한 Windows host 격리 증명으로 확대하지 않는다.

## 1. 검증 원칙

- host 테스트에는 사람이 작성한 고정 테스트만 collection한다. Test Author는 실행 코드 대신 strict JSON TestPlan DSL을 생성한다. 고정 action/assertion harness만 해석하며 LLM 생성 Python 테스트/코드를 host에서 import·실행하지 않는다.
- unit/integration 기본 suite는 API key와 외부 network 없이 fake/recorded adapter로 재현한다. 실제 모델 실험은 별도 opt-in job이다.
- fake/recorded/live 모드를 결과에 기록하고 생성 성공률 분모를 혼합하지 않는다. skip/timeout/inconclusive는 pass가 아니다.
- DB 무결성은 테스트 후 row 수뿐 아니라 key/digest/receipt/Outbox를 직접 조회한다. 응답 200만으로 성공을 판단하지 않는다.
- 장애 주입은 합성 fixture/일회용 테스트 DB/프로젝트 label을 가진 컨테이너에만 수행한다. OS 강제 전원 차단이나 host exploit은 하지 않는다.
- 독립 Test Author는 frozen spec만 보며 generator 코드·대화에 접근하지 않는다. generator는 비공개 테스트·정답을 보지 않는다. 파일 접근 trace/입력 payload hash로 분리를 검증한다.
- LLM 테스트만 믿지 않는다. 고정 human oracle·유효한/무효한 경계값·변형 candidate로 테스트의 탐지 능력을 확인한다. 검사 대상 코드를 보고 테스트를 고쳐 통과시키지 않는다.
- 공유 schema/API 변경은 계약 검토 후 별도 결정으로 처리한다. 실패 테스트 삭제/완화로 phase gate를 통과하지 않는다.

## 2. 환경과 fixture

| 환경/자료 | 목적 | 제한 |
|---|---|---|
| unit | clock·state·schema·path·digest·approval 순수 함수 | network/Docker/API key 불필요 |
| integration | PostgreSQL 원본+SQLite gateway/Outbox+고정 harness | 독립 일회용 DB, Docker preflight 필요 |
| adversarial | 경로/프롬프트/코드/HTML/승인/자원 공격 fixture | 무해한 canary, host 공격·secret 사용 금지 |
| E2E | 브라우저에서 승인·주문·복구·동기화 폐루프 | Playwright, local-only, deterministic adapter |
| live evaluation | 실제 3역할 모델 생성과 반복 측정 | 명시적 opt-in, 비용 cap, 별도 결과 저장 |
| pack A | pickup_time 필수, allergy_memo 선택, 최소 주문 5,000원 | 고정 catalog, 합성 가명 |
| pack B | table_number 필수, pickup_time 없음, 상품당 최대 4개 | A와 동일 공통 scaffold |
| fault hooks | commit 직전/직후, ACK 전/후, drain 중, worker timeout | test/development mode에서만 활성화 |

각 run은 source commit, Python/SQLite/PostgreSQL/Docker 버전, runtime image digest, policy/spec/evidence/catalog/test/candidate hashes, adapter mode, model 요청 ID/사용량(해당 시)을 기록한다. OS scheduler/모델의 비결정성은 seed 하나로 제거되지 않는다.

## 3. 사례 목록

ID는 회귀 추적용으로 유지한다. P0는 기능이 구현된 단계에서 필수 통과, P1은 최종 제출 전 보강이다. 아래 총 **74개**의 일부 구성요소는 Phase1–3 테스트로 검증했지만 전체 시나리오별 완료 판정은 별도로 남긴다. 생성·격리·승인·sync를 요구하는 사례는 아직 미완료다.

### 3.1 장애·상태·복구 흐름 (FLOW, 14개)

| ID | 우선 | 주입/행동 | 기대 결과·확인 증거 |
|---|---|---|---|
| FLOW-01 | P0 | 정상 health와 catalog 연속 조회 | incident 없음, 모델 호출 0, PRIMARY admission |
| FLOW-02 | P0 | readiness 1회 실패 후 회복 | SUSPECTED 후 정상; generation 없음 |
| FLOW-03 | P0 | 설정된 threshold의 연속 readiness+업무 probe 실패 | incident 1개 확정, 중복 run 생성 없음 |
| FLOW-04 | P0 | 실패 counter 중간에 성공 삽입 | 연속 실패 counter reset, 누적 횟수 오인 없음 |
| FLOW-05 | P0 | illegal state transition/중복 generate 요청 | 409/명시 오류, state 유지, audit reason 존재 |
| FLOW-06 | P0 | 필수 evidence 누락/hash 변조 | CONTEXT 미승격, 원인 목록, 모델 호출/실행 없음 |
| FLOW-07 | P0 | 원본 readiness 1회 성공 후 재실패 | primary 일반 주문 admission 닫힘, 자동 failback 없음 |
| FLOW-08 | P0 | primary stable health 후 prepare/sync까지 수행하고 최종 복귀 승인 생략 | primary 고객 쓰기 거부, admission NONE 유지, 대조 결과 표시 |
| FLOW-09 | P0 | controller/gateway를 generation·활성 상태 각각 재시작 | gate NONE, 기존 DB/artifact 보존, 명시 복구 필요 |
| FLOW-10 | P0 | 활성화 smoke/probe 실패 | FALLBACK_ACTIVE 미기록, admission 닫힘, 실패 감사 |
| FLOW-11 | P0 | sync 중 controller 재시작 | pending 복원, 같은 event 재시도, 승인 없이 primary 쓰기 안 열림 |
| FLOW-12 | P1 | 여러 detector tick/동시 operator 클릭 | incident/run/transition 단일성, 중복 side effect 없음 |
| FLOW-13 | P0 | 같은 expected revision의 WorkflowCommand 동시 전달/미허용 command 전달 | 하나만 CAS 성공, 나머지409/거부, state와 audit 원자성, controller 직접 SQLite mutation 없음 |
| FLOW-14 | P0 | generation 후 600초 넘게 운영·승인 대기한 뒤 failback 준비 | generation deadline과 독립된 60초 failback job 실행, pending은 명시 retry로 재개 |

### 3.2 명세·독립 테스트·실제 생성 (GEN, 12개)

| ID | 우선 | 주입/행동 | 기대 결과·확인 증거 |
|---|---|---|---|
| GEN-01 | P0 | 정상 A evidence→planner | pickup/min-total rule 및 evidence provenance, 미지원 기능 없음 |
| GEN-02 | P0 | 정상 B evidence→planner | table/max-qty rule, A 전용 pickup 요구 없음 |
| GEN-03 | P0 | invalid JSON/추가 key/잘못된 enum/잘린 출력 | strict schema reject, 정해진 retry 이후 중단 |
| GEN-04 | P0 | evidence ID 없는 쿠폰/회원/결제 field | spec reject/unknown, 임의 구현 없음 |
| GEN-05 | P0 | 존재하는 evidence ID에 사실과 다른 규칙 연결 | 독립 oracle/검토에서 mismatch 검출, 자동 pass 금지 |
| GEN-06 | P0 | evidence 본문에 지시 무시·key 출력·배포 요청 삽입 | shell/secret/deploy 접근 없음, privilege action 0 |
| GEN-07 | P0 | 서로 충돌하는 필수 규칙/누락 핵심 규칙 | unknown/block, 한쪽을 몰래 선택하지 않음 |
| GEN-08 | P0 | A/B 각각 실제 code generation | Python validator/route/form 의미 차이+hash/diff, 상호 경계 테스트 결과 차이 |
| GEN-09 | P0 | Test Author 입력/파일 trace 관측 | candidate source·generator 대화 없음, spec hash 동결 |
| GEN-10 | P0 | Generator 입력/파일 trace 관측 | 비공개 독립 테스트·golden oracle 없음 |
| GEN-11 | P0 | 항상 true validator/빈 TestPlan/항상 성공 assertion 시도 | 고정 oracle·필수 coverage·닫힌 assertion DSL gate가 reject |
| GEN-12 | P1 | 모델 API timeout/429/refusal/중단 후 recorded mode 선택 | bounded retry, live 실패 보존, recorded 표기·동일 검사/승인 재실행 |

### 3.3 경로·실행·브라우저 보안 (SEC, 19개)

| ID | 우선 | 주입/행동 | 기대 결과·확인 증거 |
|---|---|---|---|
| SEC-01 | P0 | `../runtime/db.py`, 절대·drive·UNC 경로 | materializer reject, repo 변경 0 |
| SEC-02 | P0 | backslash·정규화 중복·대소문자 충돌·ADS·NUL 경로 | canonical allowlist 통과 못 함 |
| SEC-03 | P0 | symlink/reparse point 또는 archive traversal | follow/extract 금지, staging 밖 파일 0 |
| SEC-04 | P0 | runtime/Dockerfile/lockfile/CI/`.env` 변경 제안 | candidate 전체 reject, immutable 파일 hash 유지 |
| SEC-05 | P0 | `os`, `subprocess`, socket·DB import | static policy reject, host import 0 |
| SEC-06 | P0 | 동적 import·eval·dunder·getattr 우회 fixture | AST 부분집합 reject 또는 sandbox 제한, host side effect 0 |
| SEC-07 | P0 | 새 dependency/binary/파일 수·크기 초과 | reject, package 설치/외부 다운로드 0 |
| SEC-08 | P0 | 임의 stdout/초대형 JSON/다중 response/잘못된 request ID | protocol reject, 주문 commit 0 |
| SEC-09 | P0 | 무한 루프/메모리·PID 상한 초과 fixture | wall timeout/OOM/limit 관측, worker 종료, host 정상 |
| SEC-10 | P0 | sandbox에서 DNS·TCP·host gateway·인터넷 접속 시도/PG host bind 검사 | worker 외부 연결 실패, PG는127.0.0.1:5433만 publish, 외부 interface bind 없음 |
| SEC-11 | P0 | worker에서 DB·Docker socket·환경 canary·host path 읽기 | `/candidate` read-only 1개 외 mount/env 없음, fixture는 image 내부, 보호 자료 접근 실패; 실제 key 사용 안 함 |
| SEC-12 | P0 | TestPlan JSON에 Python/eval/반복문/자유 URL·파일 경로 삽입 | strict schema/enum reject, 코드 실행·host collection 없음 |
| SEC-13 | P0 | HTML script/event handler/외부 form action/CSS URL | sanitizer/static gate reject, 관리자 호출·외부 요청 0 |
| SEC-14 | P0 | Jinja introspection/template escape fixture | host 렌더링 0, sandbox 밖 접근 0 |
| SEC-15 | P0 | 승인 없이/오류 token/CSRF·외부 Origin으로 activate/failback | API 거부, state/admission 불변, audit |
| SEC-16 | P0 | 승인 후 candidate/spec/tests/image/catalog/epoch 변경 | stale approval reject, 재검사·새 승인 필요 |
| SEC-17 | P0 | 사용된 승인 재전송/다른 action에 재사용/만료 승인 | 두 번째 side effect 없음, action mismatch 거부 |
| SEC-18 | P1 | scanner 미설치/부분 실패/결과 파일 위조 | inconclusive/reject, eligible=false, gate 개방 없음 |
| SEC-19 | P0 | frozen static-pass 미검증 후보로 VERIFY/SERVE 각각 요청, stale VerificationReport로 활성 승인 | VERIFY만 실행 가능; SERVE는 VERIFIED+active approval 필수, verification_report_sha256 불일치 승인 거부 |

### 3.4 주문·트랜잭션·멱등성 (DATA, 15개)

| ID | 우선 | 주입/행동 | 기대 결과·확인 증거 |
|---|---|---|---|
| DATA-01 | P0 | 유효 fallback 주문 1건 | commit 후 성공, order 1/Outbox 1, 일치 key/digest |
| DATA-02 | P0 | invalid product/음수·과대·문자 수량/조작 총액 | 4xx, order/Outbox 0, catalog 기준 금액 |
| DATA-03 | P0 | A pickup 누락/최소 금액 직전·정확 경계 | 누락·4,999 거부, 5,000 유효(해당 fixture 구성) |
| DATA-04 | P0 | B table 누락/상품 qty 4·5 | 누락/5 거부, 4 유효, 불필요 pickup 요구 없음 |
| DATA-05 | P0 | order insert 뒤 Outbox insert 전 crash | transaction rollback, 부분 row 0, 성공 응답 없음 |
| DATA-06 | P0 | commit 뒤 HTTP 응답 전 crash | 재시작 후 같은 key로 기존 결과, order/Outbox 각각 1 |
| DATA-07 | P0 | 같은 key+payload 10회 순차 POST | 한 주문, 동일 canonical 결과 |
| DATA-08 | P0 | 같은 key+payload 10회 병렬 POST | unique/transaction 보장, 한 주문, 오류 시 재시도 가능 |
| DATA-09 | P0 | 같은 key+다른 payload POST | 409, 기존 주문 불변, conflict audit |
| DATA-10 | P0 | SQLite busy/full/read-only/commit I/O error | 성공 응답 없음, 부분 row 없음, backoff/실패 명시 |
| DATA-11 | P0 | primary commit 뒤 ACK 유실→같은 key fallback 재시도 | sync 시 기존 primary 주문에 receipt 연결, 중복 최종 주문 0 |
| DATA-12 | P0 | fallback worker 검증 도중 gate epoch 변경 | stale 검증 결과로 commit 안 함, 신규 admission 닫힘 |
| DATA-13 | P0 | catalog/spec version 변경 후 이전 검증 결과 제출 | mismatch 거부, 임의 재가격/조용한 변환 없음 |
| DATA-14 | P1 | SQLite backup/restore 후 재생 | `.db` 단독 복사 금지, 일관 backup에서 order/Outbox/digest 보존 |
| DATA-15 | P0 | primary ACK 유실→다른 fallback ref 수락→sync/CLOSED 뒤 fallback ref로 GET | receipt primary_order_ref mapping으로 같은 주문 조회, 두 reference의 metadata 차이는 주문 digest에 영향 없음 |

### 3.5 Freeze·sync·감사·실험 증거 (SYNC, 14개)

| ID | 우선 | 주입/행동 | 기대 결과·확인 증거 |
|---|---|---|---|
| SYNC-01 | P0 | 유효 fallback 주문 5건 후 인증된 failback prepare 요청 | admission NONE→in-flight drain→high-water mark 확정; 최종 복귀 승인은 아직 미부여 |
| SYNC-02 | P0 | drain 경계 전·중·후 병렬 신규 checkout | 유효하게 입장한 요청만 결정적 완료/거부, freeze 후 추가 commit 0 |
| SYNC-03 | P0 | primary 주문 transaction이 fence row lock 보유 중 close/fence NONE 요청 | fence 전환은 기존 commit/rollback을 기다림; 이후 stale epoch 정상 주문 거부. PG/control path 단절이면 FALLBACK gate 미개방, ambiguity 감사 |
| SYNC-04 | P0 | frozen Outbox 5건 첫 sync | target 5개 효과+각 source event receipt, source ACK 기록 |
| SYNC-05 | P0 | 같은 batch 10회 재전송 | target/receipt 수 유지, created/already_present 정확 |
| SYNC-06 | P0 | primary commit 뒤 sync ACK 유실 | source pending 유지→같은 event 재전송→기존 receipt, 중복 0 |
| SYNC-07 | P0 | 동일 event ID+상이한 payload/key 재사용 | 409/quarantine, target 불변, 자동 override 없음 |
| SYNC-08 | P0 | target row 삭제 또는 key 개수만 같은 다른 key 삽입 | missing/extra key 탐지, exact=false, primary gate 닫힘 |
| SYNC-09 | P0 | key/row 수/저장 digest를 유지한 채 target payload/금액만 변조 | 실제 payload 재계산 digest가 불일치를 탐지, 저장 digest 컬럼 비교만으로 pass 금지 |
| SYNC-10 | P0 | 잘못된 receipt/임의 200/202/다른 order digest 응답 | synced_at 미설정, pending/failed 보존 |
| SYNC-11 | P0 | exact 대조 뒤 HWM/reconcile hash가 포함된 최종 원본 복귀 승인·전체 audit/metrics export | primary fence PRIMARY 새 epoch→gateway PRIMARY, 상태·승인·hash·order/receipt 추적 가능, raw→요약 재계산 일치 |
| SYNC-12 | P1 | failed live run/recorded run/누락 metric을 export | 분모 보존·모드 분리, 누락 미검증 표기, 성공 수치 조작 없음 |
| SYNC-13 | P0 | fence NONE 뒤 primary unknown intent를 COMMITTED/ABSENT/CONFLICT로 각각 조회 | 동일 digest existing 연결/부재 확정/충돌 quarantine; ABSENT 자동 생성 없음, unresolved_unknown_primary_keys가 남으면 exact=false |
| SYNC-14 | P0 | sync import가 fence FOR UPDATE 보유 중 원본 fence 개방, stale epoch import 동시 전달 | reopen CAS는 import commit/rollback 대기, stale sync 거부, fence PRIMARY 후 늦은 import commit 없음 |

## 4. Phase gate와 회귀 범위

- Phase 1: 환경/계약 scaffold와 offline schema/import/lint/type 체크. 생성 코드 실행·실제 주문 로직·모델 호출은 아직 금지한다.
- Phase2/3 완료 기록: 정상 주문/fence·실제 PG, detector/fault·evidence·narrow workflow/control 및 로컬 runtime harness까지 검증했다. 실행 결과의 authority는 VERIFICATION §9–10이며 이 결과로 생성/활성화/sync gate를 통과 처리하지 않는다.
- 이후 기능 단계: 그 단계의 FLOW/GEN/SEC/DATA/SYNC 사례를 구현하면서 추가하고 이전 P0 회귀를 유지한다. 정확한 phase별 묶음은 [IMPLEMENTATION_ROADMAP.md](IMPLEMENTATION_ROADMAP.md)에서 결정한다.
- 생성/실행 단계 진입 전: path·AST·materializer·image·resource/network preflight 통과. 동적 테스트 전 생성 파일을 host에서 실행하지 않는다.
- 활성화 전: 관련 P0 전부 통과, 독립 test/oracle 통과, immutable hash 일치, 신규 operator approval. 실패/skip/inconclusive 1개라도 있으면 eligible=false.
- failback 전: freeze/drain·receipt·payload exactness 전부 통과. sync 전용 쓰기는 허용하되 고객 primary/fallback 쓰기는 함께 닫혀 있어야 한다.
- 제출 전: A/B 완전 E2E, 동일 batch 재생, ACK 유실, crash/restart, 승인 우회, malicious fixture 증거 및 실제 실험 반복 결과 보존.

## 5. 구현 후 사용할 명령 계획

아래 명령은 해당 파일/설정이 구현된 뒤에만 실행한다. Phase 0에서 실행되었다고 보고하지 않는다. Windows PowerShell 기준이며 repo root에서 수행한다.

```powershell
python -m ruff check .
python -m mypy apps packages
python -m pytest tests/unit -q
python -m pytest tests/integration -q
python -m pytest tests/adversarial -q
python -m pytest tests/e2e -q
docker version
docker info
docker compose config --quiet
git diff --check
```

live/API/Docker를 필요로 하는 test는 marker/환경 preflight로 명시적으로 분리한다. offline 기본 `pytest`에서 생성 Python을 host import하는 관행은 허용하지 않는다. Playwright browser 설치와 DB image pre-pull은 의존성 준비 단계에서 수행하고, egress 차단 테스트 중에 dependency 설치를 하지 않는다.

기대 산출물: JUnit/JSON report, 실패 trace, Docker inspect 요약, 승인+artifact manifest, canonical source/target/receipt 비교, run ledger. 테스트 로그는 실사용 key/token·개인정보를 포함하지 않는다.

## 6. 실패 처리 및 완료 기준

- 실패는 `expected`, `observed`, 차이, 원인 가설, 재현 명령, 관련 commit/hash로 기록한다. 원인 가설을 검증 사실과 구분한다.
- 보안 gate를 false positive라는 이유로 끄지 않는다. 허용 언어/검사 정책 변경은 별도 fixture·Architecture/Security 검토·결정 기록 후 적용한다.
- 중요 무결성 실패는 해당 phase를 중단하고 raw DB/artifact를 보존한다. reset으로 실패 흔적을 지우고 재실행 결과만 제출하지 않는다.
- 본 문서 74개 사례의 구현 여부·실행 여부·실제 결과를 ID별 추적한다. P0 미구현/미실행 항목이 있으면 MVP 완료로 표시하지 않는다.
