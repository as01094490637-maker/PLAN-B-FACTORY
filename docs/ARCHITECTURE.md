# Final Architecture v0.1

Phase 0 권장 설계. 실행 성능·격리 설정·데이터 보존은 구현 후 검증 대상이다. 필드/API/상태의 기준은 [CONTRACTS](CONTRACTS.md), 선택 이유는 [DECISIONS](DECISIONS.md).

## 1. 하나의 권장 구성

```mermaid
flowchart TD
  U[로컬 시험 사용자] --> G[Trusted Gateway :8000]
  O[운영자] --> C[Control Plane + Jinja Admin :8002]
  C --> E[Evidence Collector / Hash Validator]
  E --> P[LLM Recovery Planner]
  P --> S[Validated RecoverySpec]
  S --> T[LLM Independent Test Author]
  S --> A[LLM Code Generator]
  T --> J[TestPlan JSON / Frozen]
  A --> X[Generated Python + Templates / Frozen]
  J --> V[Deterministic Security + Contract Harness]
  X --> V
  V --> R[Trusted Host Runner :8003]
  G --> R
  R --> W[Docker Worker network none / JSON stdin stdout]
  C --> G
  G --> Q[SQLite: admission + orders + outbox + audit]
  G --> B[Trusted Primary App in Compose]
  B --> D[PostgreSQL: orders + receipts + write fence]
  C --> D
  C --> Y[Sync / Reconciliation]
  Y --> Q
  Y --> B
```

LLM에는 네트워크 도구·로컬 파일 도구가 없다. control plane이 정화·제한한 입력을 모델 API에 보내고 응답을 받는다. 다이어그램의 화살표는 데이터 흐름이며 권한 상속이 아니다.

## 2. 배치와 책임

| 컴포넌트 | P0 실행 위치 | 책임·권한 |
|---|---|---|
| control_plane | 호스트 Python 3.12 venv, loopback 8002 | 상태/LLM adapter/관리자 UI/audit. API 키는 이 프로세스만. primary fence 전용 DB role 사용 |
| gateway | 호스트 venv, loopback 8000, worker 1개 | 모든 사용자 요청 입구, admission, canonicalization, 임시 DB writer. 생성 Python을 import하지 않음 |
| runner | 호스트 venv, loopback 8003 | 고정 이미지 실행·중지·inspect·bounded JSON 통신만. OS Docker 접근 권한이 있는 신뢰 서비스 |
| primary | Docker Compose, host loopback 내부용 8001 | 정상 주문/조회·health·별도 internal sync. 일반 사용자 직접 접근 비허용, ingress 토큰+epoch 검증 |
| postgres | Compose named volume, `127.0.0.1:5433:5432`만 publish | primary orders/receipts/fence. 호스트 control은 loopback5433 fence role, container primary는 postgres:5432 DML role. LAN bind 없음 |
| generated_runtime worker | 요청별 짧게 실행하는 Linux container | 생성 route/validation/template 실행. 네트워크 없음, frozen candidate 한 곳만 `/candidate:ro` bind, DB·키·socket·기타 host mount 없음. 완료 후 폐기 |
| contract harness | 신뢰 코드가 runner/격리 fixture를 구동 | JSON TestPlan을 해석하고 응답을 직접 검증. 후보가 test result를 반환하게 하지 않음 |

호스트의 **신뢰 코드** 실행은 허용된다. 생성 코드만 호스트 실행 금지다. 전체를 Compose에 넣고 Docker socket을 orchestrator에 mount하는 안은 채택하지 않는다. runner HTTP는 token 인증·고정 Origin/Host·body 제한을 적용하고 임의 command/image/path 인자를 받지 않는다. 같은 OS 사용자/관리자는 신뢰 주체이며 이 경계를 넘어선 격리는 P2다.

## 3. 생성 프로그램의 형태

- 고정 FastAPI gateway가 HTTP·보안 헤더·저장·기본 API를 제공한다.
- worker의 고정 entrypoint가 `routes.handle(request)`와 `validation.validate_order(request, catalog)`를 호출한다. 실제 함수 본문과 허용 화면 경로·필드·rule은 LLM이 작성한다.
- `GET /fallback/{page}`의 allowlist 경로 dispatch와 HTML 구성은 생성 `routes.py`/mapping에 따른다. 예: pickup 화면과 table 화면의 URL·필드·필수 여부가 달라진다.
- `POST /api/orders`의 고정 writer 앞에서 생성 validator를 실행한다. trusted writer는 product/quantity/금액/크기/스키마 등의 공통 invariant를 재검증하며 pack별 업무 규칙을 몰래 대신 구현하지 않는다.
- generated Jinja는 worker 안에서만 렌더링한다. gateway는 결과 HTML을 allowlist sanitizer로 정화하고 scripts 없는 CSP를 추가한다. 모든 form action은 고정 same-origin 주문 endpoint만 허용한다.
- 상품 가격·총액·idempotency·승인·sync는 생성 결과를 권한 근거로 쓰지 않는다. 생성 validator의 `total_amount`나 임의 주문 ID는 무시하고 trusted writer가 계산한다.
- 후보마다 새 이미지 build는 하지 않는다. 사전 검증된 고정 이미지의 read-only root와 registry가 확인한 frozen candidate 디렉터리 한 곳의 read-only bind를 사용한다. rootfs에 소스를 사후 복사하지 않는다. Dockerfile/requirements는 LLM 출력 대상이 아니며 fixture는 신뢰 image에 사전 포함한다.
- worker 요청마다 container create/start/attach(stdin JSON)/bounded stdout/inspect/remove를 실행한다. 성능 최적화 전이며 소규모 데모만 목표. Docker CLI shell 문자열이 아니라 SDK의 고정 인자 API를 사용한다.

## 4. 독립성·검증 순서

1. evidence 해시/manifest → Planner 모델 응답 → schema+근거 참조+필수 unknown 검사.
2. approved spec의 동일 hash를 별도 Test Author/Generator 호출에 사용한다. Test Author는 source를 보지 못하고 Generator는 TestPlan을 보지 못한다.
3. Test Author 결과는 `TestPlan` JSON DSL로 동결. 임의 Python pytest 생성/실행은 제외한다.
4. Generator는 spec+고정 worker interface+catalog만 받아 소스 파일 JSON을 반환한다. 신뢰 materializer가 exact path·파일 수·byte·hash를 검사한다.
5. syntax/AST/import/path/dependency/HTML hard gate → runner VERIFY job으로 frozen/static-pass 후보를 network-none worker에서 시험한다. trusted 고정 tests + 독립 JSON cases + human oracle 실행. SERVE job은 검증+활성 승인된 후보만 허용하므로 최초 검증과 서비스 권한이 구분된다.
6. 결과·후보·이미지·catalog·spec·정책·testplan hash를 묶은 VerificationReport를 만든다. 필수 테스트 누락/skip/실행 불가도 실패다.
7. 승인 뒤에도 같은 frozen digest의 candidate만 사용한다. 검증 후 파일 수정은 승인 무효/재검증.

테스트 독립성은 별도 호출과 입력 접근 제한의 의미다. 같은 모델의 상관 오류나 Planner의 잘못된 추론까지 제거하지 못한다. frozen human oracle과 근거 정확도 평가는 이 한계를 별도로 검증한다.

## 5. split-brain을 막는 전환 프로토콜

### 정상 → 임시

1. 정상 admission PRIMARY(epoch e), PostgreSQL fence PRIMARY(e). primary 주문 transaction은 fence 행을 `FOR UPDATE`로 잠그고 epoch를 검증한 뒤 commit까지 유지한다.
2. 장애 확정 시 gateway admission을 NONE으로 닫는다. 새 요청 503, 이미 진행한 primary 요청은 journal로 추적한다.
3. controller가 PG fence를 NONE(e+1)으로 바꾸는 transaction을 수행한다. 기존 primary transaction이 가진 같은 행 lock이 풀릴 때까지 기다리므로 성공 응답 후 늦은 regular commit이 없다. 구 epoch 요청은 거절된다.
4. gateway in-flight를 drain하고 미응답 주문은 UNKNOWN_COMMIT로 기록한다. 같은 전역 key를 재사용해 이후 sync 시 원본의 이미 저장된 주문과 결합한다. 재시도되지 않은 intent도 원본 복구 후 read-only resolve-intents로 COMMITTED/ABSENT/CONFLICT를 조사한다. fence NONE+drain 이후 ABSENT가 확정돼도 새 주문을 자동 생성하지 않는다.
5. PG fence NONE 확인과 drain 증거가 없으면 **fallback을 열지 않는다**. P0는 원본 앱만 고장나 PG/control은 살아 있는 장애로 한정한다.
6. 검증 + 운영자 활성화 승인 후 gateway admission FALLBACK(e+1)을 SQLite transaction으로 열고 audit한다. 원본 readiness가 회복돼도 fence는 NONE 유지.

두 DB 사이의 분산 transaction을 가정하지 않는다. 전환 순서를 `닫기 → 외부 fence 확인 → 열기`로 만들고 중간 실패는 양쪽 닫힘으로 남긴다. availability보다 integrity를 우선하는 의도적 중단 구간이다. primary fence 접근 권한이나 기존 앱의 협조 없이는 이 보장을 제공하지 못한다.

### 임시 → 원본

1. primary deep readiness 3회 연속 성공. 여전히 normal writes는 NONE.
2. 운영자가 **복귀 준비**를 요청한다. 주문 중단 경고 후 gateway SQLite `BEGIN IMMEDIATE`로 admission NONE(e+1)을 기록한다. fallback order commit도 같은 DB lock과 epoch 확인을 사용하므로 freeze와 직렬화된다.
3. in-flight worker 응답은 DB commit 시 mode/epoch를 재검사해 거절. 이전에 commit된 주문까지 포함한 `high_water_seq`와 frozen source digest를 캡처한다.
4. HWM 이하 모든 outbox를 sync. 원본 sync endpoint는 별도 scoped capability, frozen run/epoch를 확인하고 PG fence 행을 FOR UPDATE로 잠근 채 NONE+epoch를 검사한 뒤 order/receipt commit까지 유지한다. 미해결 primary intent도 resolve한다. 일반 주문과 혼동하지 않는 제어 작업이다.
5. exact reconciliation 전수 검사 후 RECONCILED, admission NONE 유지.
6. 운영자가 **원본 복귀 승인**을 누른다. 승인은 known HWM·reconcile hash·source hash·epoch에 결합. 시간이 지나거나 상태/대상이 바뀌면 무효다.
7. controller가 PG fence를 expected NONE/epoch CAS로 PRIMARY(e+2)로 열고, 그 확인 뒤 gateway PRIMARY(e+2). 같은 fence lock으로 진행 중 sync commit과 직렬화한다. 중간 crash 시 gateway NONE으로 시작하며 자동 개방하지 않는다.
8. 임시 DB/후보/로그를 archive. 삭제는 자동 수행하지 않는다.

초기 승인 시 아직 모르는 HWM에 서명했다고 주장하지 않기 위해, 보고서의 failback 승인 시점을 최종 대조 뒤로 조정했다. 복귀 준비 요청은 인증된 명시적 운영 작업이다.

## 6. 주문·Outbox·동기화

- 브라우저의 최초 주문 시도 key를 primary timeout→fallback 재시도에도 유지한다. no-JS form은 trusted gateway가 hidden key를 발급한다. 동일 구매를 다시 하려면 새 key가 필요하다.
- ingress canonical JSON을 정규화하여 request_digest를 만든다. trusted writer가 catalog snapshot으로 계산한 불변 order payload의 order_digest도 보관한다. source/incident/order_ref 같은 전달 메타데이터는 request digest에 넣지 않는다.
- SQLite `BEGIN IMMEDIATE`: admission/epoch 검사 → 기존 key 확인 → orders insert → outbox insert → audit insert → COMMIT → 201. 동일 key/digest 재요청은 기존 결과 200, 상이 digest는 409.
- SQLite WAL + synchronous FULL + foreign_keys ON + busy_timeout 설정을 각 연결에서 검증. data는 프로젝트 로컬 `data/`에 보존, worker에 mount하지 않는다. journal/WAL 파일을 복사만 해서 backup했다고 주장하지 않고 SQLite backup API 사용.
- primary import transaction: fence 행 FOR UPDATE 및 NONE+expected epoch 확인 → key/receipt 조회 → 기존 key/digest 일치면 같은 주문 반환 및 receipt 생성 → 신규면 order+receipt 함께 생성. event_id가 다른 key를 가리키면 conflict.
- receipt 성공 응답을 확인한 뒤에만 outbox.synced_at 갱신. 응답 유실 시 같은 event_id/key/digest로 재시도한다. 중복 전달은 허용하고 중복 저장 효과를 막는다.
- outbox와 receipt는 import 결과를 증명한다. client ACK 로그는 실제 수신 증거이며 server의 response 준비 로그와 구분한다. 모든 committed source 주문을 대조하므로 ACK 불명 주문도 보존한다.
- reconcile은 incident/frozen HWM의 source key집합과 receipt 연결 target subset을 비교한다. 실제 source/target payload에서 request/order digest를 재계산해 저장 digest 및 서로와 비교한다. 원본의 기존 주문 전체 count와 비교하지 않는다. primary에서 이미 처리된 timeout 주문은 source=primary여도 receipt로 연결 가능하다. 모든 primary UNKNOWN_COMMIT intent도 해소되어야 exact/복귀 가능하다.
- gateway가 SQLite의 권위 저장 주체다. control/sync는 typed WorkflowCommand API로 run/approval/state/event CAS·freeze·receipt mark를 요청하고 bounded frozen-order API로 읽는다. direct SQLite 쓰기를 하지 않는다. 세부 명령과 idempotency는 CONTRACTS에 정의한다.

## 7. 재시작·실패

- gateway/control restart: mode NONE, 이전 intent·fence·미완료 run을 복구 조사. 이미 임시 주문이 있으면 ABORTED로 지우지 않고 동결/재동기화 경로로 이동한다.
- worker crash/timeout/잘못된 JSON: 해당 주문 미접수 503, orders/outbox 없음. 같은 key 재시도 가능. 후보 연속 오류는 admission NONE + 운영자 알림.
- SQLite commit 후 HTTP ACK 유실: 기존 key로 결과 재조회/재요청. sync가 보존한다.
- sync conflict/timeout: SYNC_FAILED, 양쪽 regular writes NONE, DB 보존. 동일 batch 재시도는 운영 명령으로 한정.
- primary가 생성 중 복구: 자동 전환 금지. candidate를 폐기/보존하고 운영자가 검증 후 primary 복귀 절차를 선택한다.
- operator token 유출·Docker daemon 문제·디스크 부족: 신규 주문/전환 차단, 보존 자료 확인. 자동 초기화/DB 삭제 금지.

## 8. 기술 스택과 부담

| 선택 | 이유 | 대안·부담·보안 |
|---|---|---|
| Python 3.12 + FastAPI | 하나의 언어, typed HTTP/worker 계약 | 3.13 전환 이득보다 dependency 재검증 부담. 호스트 기본 3.13과 별도 3.12 venv 필요 |
| Jinja2 + 고정 CSS / 일부 생성 HTML | npm/프론트 build 제거, 단순 시연 | React+Vite P1; generated Jinja는 호스트 렌더 금지 |
| PostgreSQL 17 계열 고정 digest | 원본 transaction/row fence/unique receipt | 최신 자동 추종 금지. Phase1에서 지원 patch와 Linux image digest 확인·pin. 호스트 fence용 loopback5433만 bind |
| SQLite stdlib | 로컬 durable outbox, 작은 동시성 범위 | 임시까지 Postgres는 운영 부담 증가. 단일 writer/로컬 디스크 한계 명시 |
| Pydantic v2 + OpenAI Responses adapter | strict 출력 계약·타입 검증 | SDK lock, refusal/incomplete/semantic 오류 별도 처리; model ID는 live preflight로 확인 |
| pytest/httpx + 소수 Playwright | 빠른 오프라인 계약·실제 브라우저 제출 | 모든 화면 대규모 E2E는 일정 부담. generated JSON tests는 trusted harness만 해석 |
| Docker Desktop Linux containers + Compose | PG/primary/worker 로컬 재현 | kernel/daemon 공유 위험. VM/microVM P2. WSL2/Linux mode 실측 필수 |
| GitHub Actions (Phase1) | lint/type/offline test, read-only repo permission | live API 호출/secret/untrusted code host 실행 CI 금지. action commit SHA pin |
| SQL audit + JSON export | 별도 모니터링 스택 제거 | Prometheus/Temporal/Redis/Celery는 P2. 단일 run 연구에 불필요 |

구조화 출력은 지원 schema의 형식을 제한하지만 refusal/incomplete를 별도 처리해야 한다. 의미·출처·권한의 증명은 아니다. [OpenAI 공식 가이드](https://developers.openai.com/api/docs/guides/structured-outputs).

fence transaction 설계는 PostgreSQL의 행 lock 충돌과 transaction 종료 시 해제 성질에 의존한다. 실제 concurrency test로 검증해야 한다. [PostgreSQL row locking](https://www.postgresql.org/docs/17/explicit-locking.html#LOCKING-ROWS).

SQLite 내구성 설정은 storage/OS가 flush를 지킨다는 가정이 있다. [SQLite synchronous](https://www.sqlite.org/pragma.html#pragma_synchronous). Windows의 WSL2·가상화·Linux container 요구는 [Docker Desktop 공식 요구사항](https://docs.docker.com/desktop/setup/install/windows-install/)으로 Phase1에서 확인한다.
