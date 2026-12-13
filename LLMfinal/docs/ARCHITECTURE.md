# Final Architecture v0.3

전체 목표 아키텍처다. Phase1은 commit `edcb94d`, Phase2는 `3e3a3e3`에서 로컬 작업을 확정했고, 이후 사용자의 계속 요청으로 Phase3의 결정론적 장애 탐지·gateway workflow·fence 닫기·증거 registry·JSON 관리 API를 구현했다. 실제 검증의 범위·최종 상태는 [VERIFICATION](VERIFICATION.md)을 따른다. Phase4 소스 pipeline과 실제 P14 A/B source gate를 검증했으며 로컬 근거는 `tmp/p14-ab-source-audit.json`이다. 두 후보는 여전히 NOT_VERIFIED이고 아래 worker·임시 주문·승인·동기화 흐름의 완료 증거가 아니다. Phase4 job은 gateway CONTEXT_READY 이후 상태를 진행하지 않는다(ADR041–045). 공통 필드/상태의 기계 기준은 `packages/contracts/`, HTTP 동작은 해당 앱 handler, 설명은 [CONTRACTS](CONTRACTS.md), 선택 이유는 [DECISIONS](DECISIONS.md)다.

## 1. 하나의 권장 구성

2026-11-20 실행 경로 추가: 같은 세 역할을 credential 없는 loopback Ollama로 호출한다. 공식 portable runtime과 모델을 gitignored `.local/`에 두며 `LIVE + ollama_local`로 실제 추론을 표시한다. 무료 모델도 비신뢰 출력·독립성·승인·격리 경계를 그대로 적용한다. 최초 실제 Planner는 시간 초과로 거절됐고 당시 A/B gate도 미완료였다. 이후 실제 P14 결과와 현재 단계는 최신 VERIFICATION을 따른다. API 키 부재가 무료 개발의 선행 조건은 아니다. 선택·재현 설정은 [FREE_LOCAL_BUILD](FREE_LOCAL_BUILD.md)와 ADR046 이후를 따른다.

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
| postgres | Compose named volume, `127.0.0.1:5433:5432`만 publish | primary orders/receipts/fence. 호스트 control은 loopback5433 fence role, container primary는 postgres:5432의 SELECT+고정 함수 EXECUTE 전용 role. 임의 table DML·LAN bind 없음 |
| generated_runtime worker | 요청별 짧게 실행하는 Linux container | 생성 route/validation/template 실행. 네트워크 없음, frozen candidate 한 곳만 `/candidate:ro` bind, DB·키·socket·기타 host mount 없음. 완료 후 폐기 |
| contract harness | 신뢰 코드가 runner/격리 fixture를 구동 | JSON TestPlan을 해석하고 응답을 직접 검증. 후보가 test result를 반환하게 하지 않음 |

표와 도식의8000–8003은 논리 서비스의 기본 포트다. 이 Windows PC에서는 재부팅 후 해당 범위가 OS 예약과 충돌했다. primary는 `PRIMARY_HOST_PORT=18001`로 host mapping을 조정하며 loopback 주소/container8000/Compose 내부 DNS는 유지한다. PG host5433은 변경 없다. gateway는 호스트 loopback18000에서 실행하고 `PRIMARY_BASE_URL=http://127.0.0.1:18001`로 고정한다. Phase3 control의 로컬 profile은18002이며 현재 JSON 관리 API만 제공한다. 이후 runner는18003 같은 사용 가능한 포트와 소비자 URL을 함께 설정해야 하며 아직 구현하지 않았다.

신뢰 primary/PG의 project 전용 `trusted` bridge는 `internal: false`다. internal-only bridge에서는 실제 published port가 비어 host 소비자가 접근할 수 없는 것을 Phase1에서 확인했다. 이 bridge는 egress 격리 경계가 아니며 고정 신뢰 서비스만 연결한다. 생성 worker는 별도의 `network=none`으로 실행하고 이 bridge에 연결하지 않는다. primary/PG outbound까지 차단하는 별도 proxy 구성은 P0에서 추가하지 않으며 이 한계를 SECURITY/ADR032에 명시한다.

호스트의 **신뢰 코드** 실행은 허용된다. 생성 코드만 호스트 실행 금지다. 전체를 Compose에 넣고 Docker socket을 orchestrator에 mount하는 안은 채택하지 않는다. runner HTTP는 token 인증·고정 Origin/Host·body 제한을 적용하고 임의 command/image/path 인자를 받지 않는다. 같은 OS 사용자/관리자는 신뢰 주체이며 이 경계를 넘어선 격리는 P2다.

### 현재 구현한 Phase2 경로

1. 기본 `compose.yaml`은 비밀값 없는 Phase1 primary health profile을 유지한다. `PRIMARY_DATABASE_URL`·gateway capability·trusted catalog path를 명시하는 `compose.phase2.yaml`을 함께 사용할 때만 정상 주문 profile이 켜진다. 일부 설정만 있으면 시작을 거부한다.
2. 고객 요청은 gateway만 통과한다. gateway는 strict canonical request의 key/digest/epoch와 PENDING intent를 SQLite `BEGIN IMMEDIATE`에서 audit와 함께 기록한 뒤 primary로 보낸다. primary HTTP는 gateway bearer token, 주문 쓰기는 `X-Write-Epoch`도 요구한다.
3. primary는 합성 catalog로 가격과 원본 서비스의 고정 업무 규칙을 검사한다. 이 원본 규칙 코드는 생성 fallback 구현이 아니다. `primary_regular`은 orders/fence SELECT와 `submit_primary_order` EXECUTE만 가지며 임의 INSERT/UPDATE/DELETE를 수행할 수 없다.
4. 신뢰 schema owner가 설치한 `SECURITY DEFINER` 함수가 fence 행을 `FOR UPDATE`로 잠그고 PRIMARY/expected epoch를 확인한 뒤 create-or-return을 수행한다. 함수의 `search_path=pg_catalog`, table/function 경로는 고정이다. connection transaction commit을 통과한 후 신규201/replay200을 응답한다.
5. gateway가 응답의 key/digest/status를 검증하고 journal 결과+audit를 commit한 다음 고객에게 성공을 보낸다. transport 실패·모호한 결과는 UNKNOWN_COMMIT이다. 같은 key/digest의 확인된 COMMITTED 재시도는 이전 UNKNOWN을 해소하지만, 실패한 재시도가 이전 UNKNOWN을 FAILED로 덮어쓰지는 않는다.
6. gateway는 OS file lock으로 DB writer 소유권을 하나로 제한한다. 재시작 시 admission을 NONE으로 닫고 남은 PENDING은 UNKNOWN_COMMIT로 보존한다. 현재 admission API는 PRIMARY/NONE만 지원하며 FALLBACK은 열 수 없다. 개방은 revision CAS, matching PG fence, active/pending/unknown intent 부재를 요구한다. 닫기는 먼저 NONE을 commit하고 bounded drain을 기다린다.

primary deep-readiness는 PG/schema/function/fence 행의 가용성을 검사한다. fence가 NONE이어도 복구된 primary 앱 자체는 ready일 수 있다. 고객 gateway readiness는 admission PRIMARY와 같은 epoch의 PG fence 및 primary readiness를 모두 요구하므로 NONE이면503이다. 주문 조회는 opaque order_ref와 일치하는 Idempotency-Key를 요구한다. 이는 합성 로컬 실험의 보유 증명이며 실제 고객 인증·세션 구현이 아니다.

DB 설치는 `scripts/init_phase2_db.py`의 명시적 fresh disposable local bootstrap으로 제한한다. 빈 public schema와 역할 미존재를 확인하고 시작 fence는 NONE이다. 운영 DB migration·reset은 구현하지 않았다. S0/S1은 `packages/evaluation/baselines.py`의 결정론적 validation component만 있으며 화면·활성화·writer·동기화·비교 실험 결과는 이후 단계다.

### 현재 구현한 Phase3 경로

1. `IncidentDetector`는 readiness와 인증된 catalog probe를 함께 기록한다. 기본2초 간격을 monotonic time으로 강제하며 빠른 중복 sample은 counter에 반영하지 않는다. 연속 실패3회에 하나의 incident signal을 내보내고, 회복도3회 성공해야 `primary_stable`로 표시한다. 이 표시는 gateway를 개방하지 않는다.
2. primary 장애 주입은 runtime profile의 명시적 dev flag와 별도 fault capability가 있을 때만 제공한다. 고정 scenario `readiness_failure`는 readiness와 인증된 `/api/` 요청을503으로 만들고 liveness는200으로 유지한다. `clear`는 이 메모리 상태만 해제한다. 임의 process/network/DB 중지나 shell 인자를 받지 않는다.
3. control coordinator는 gateway admission NONE commit·drain 확인 → incident run 생성 → PG fence row-lock CAS로 NONE(next epoch) 확인 → evidence 수집 → CONTEXT_READY 전이를 수행한다. SQLite의 sole writer 원칙을 지키기 위해 run/state/command/audit mutation은 gateway의 typed workflow API로만 요청한다.
4. gateway는 create/transition/append의 Phase3 부분만 구현한다. 한 개의 unfinished run, revision CAS, command ID/digest 중복 처리와 audit를 같은 transaction에서 강제한다. CONTEXT_READY는 실제 closed/drained admission·PG fence·run/incident에 연결된 registry bytes를 확인해야 하며 caller의 bool/hash 선언만으로 승격하지 않는다. 생성·승인·sync 등 미래 명령은501로 거절한다.
5. gateway 재시작은 admission NONE과 PENDING→UNKNOWN 보존에 더해 unfinished run을 RECOVERY_REQUIRED로 바꾼다. 이미 같은 상태면 revision을 올리거나 자기 자신으로의 전이를 기록하지 않는다. control도 시작 시 gateway를 먼저 닫고 drain하며, unfinished run은 RECOVERY_REQUIRED로 남긴 후 monitor를 시작한다. 이 안전 준비가 실패하면 startup도 성공 처리하지 않는다.
6. monitor는 처리 중인 incident signal을 보관하고 control/network 실패 시 같은 사건을 최대3회 시도한다. 예산이 끝나면 오류를 유지하며 다음 정상 probe가 실패 기록을 지우지 않는다. 안전 준비 실패나 재시작으로 막힌 run을 자동으로 재개·개방하지 않는다.

collector 입력은 고정 `service.md`, `catalog.json`, `schema.sql`과 manifest인 text-only pack이다. source의 빈 일반 `.gitkeep` 한 개만 scaffold 예외로 허용하고 evidence/registry에는 복사하지 않는다. path·regular file·reparse/symlink/hardlink·raw bytes/hash·catalog metadata·기본24시간 freshness를 검사한다. timestamp는 비신뢰 입력에 적힌 채집 시각이며 내용의 진위 증명이 아니다. 새 `registry/<run UUID>/`는 덮어쓰지 않고 artifact를 쓴 뒤 manifest를 마지막에 게시한다. 사용 시 다시 원문 bytes와 hash를 확인하고 저장된 incident ID에도 결합한다. Windows에서 같은 OS 사용자/관리자의 모든 filesystem 경합을 막는 완전한 경계라고 주장하지 않는다.

실제 runtime 검증은 현재 GET catalog로 읽은 상품/버전과 현재 채집 시각, 로컬 합성 문서 읽기로 별도 `tmp` source pack을 만든다. 이는 새 합성 snapshot 수집이며 원본 fixture는 수정하지 않고 AI 생성 결과로 집계하지 않는다. run event API는 현재 첫100개만 제공하고 pagination이 없어 그 이상 전체 이력 조회는 미완료다. 원시 DB에는 audit가 계속 보존되며 이 응답을 전체 audit export라고 부르지 않는다.

## 3. 생성 프로그램의 형태

- 고정 FastAPI gateway가 HTTP·보안 헤더·저장·기본 API를 제공한다.
- worker의 고정 entrypoint가 `routes.handle(public_worker_request_dict)`와 `validation.validate_order(public_worker_request_dict['order'], public_worker_request_dict['catalog'])`를 호출한다. 공개 WorkerRequest의 정확한 key/value만 전달하며 spec field metadata나 별도 request.fields를 삽입해 잘못 생성된 코드를 보정하지 않는다. 실제 함수 본문과 허용 화면 경로·필드·rule은 LLM이 작성한다.
- `GET /fallback/{page}`의 allowlist 경로 dispatch와 HTML 구성은 생성 `routes.py`/mapping에 따른다. 예: pickup 화면과 table 화면의 URL·필드·필수 여부가 달라진다.
- `POST /api/orders`의 고정 writer 앞에서 생성 validator를 실행한다. trusted writer는 product/quantity/금액/크기/스키마 등의 공통 invariant를 재검증하며 pack별 업무 규칙을 몰래 대신 구현하지 않는다.
- generated Jinja는 worker 안에서만 렌더링한다. gateway는 결과 HTML을 allowlist sanitizer로 정화하고 scripts 없는 CSP를 추가한다. 모든 form action은 고정 same-origin 주문 endpoint만 허용한다.
- 상품 가격·총액·idempotency·승인·sync는 생성 결과를 권한 근거로 쓰지 않는다. 생성 validator의 `total_amount`나 임의 주문 ID는 무시하고 trusted writer가 계산한다.
- 후보마다 새 이미지 build는 하지 않는다. 사전 검증된 고정 이미지의 read-only root와 registry가 확인한 frozen candidate 디렉터리 한 곳의 read-only bind를 사용한다. rootfs에 소스를 사후 복사하지 않는다. Dockerfile/requirements는 LLM 출력 대상이 아니며 fixture는 신뢰 image에 사전 포함한다.
- P0 broker는 ADR063에 따라 설치된 Docker CLI의 절대 경로와 고정 argv를 사용한다. shell 문자열·모델 command를 받지 않고, 검증된 로컬 named-pipe endpoint를 명시하며 credential/proxy 설정이 없는 프로젝트 전용 Docker config와 제한된 자식 환경을 사용한다. registry ID로만 VERIFY를 선택하고 image/path/mount/command/보안 옵션은 registry와 고정 정책이 결정한다. SERVE·활성화는 Phase5에서 제공하지 않는다.
- 실행 순서는 create → **시작 전 실제 inspect의 image/entrypoint/user/mount/network/resource/env 제한 확인** → non-TTY start -a -i → bounded 동시 stdout/stderr 수집 → 종료/상태 inspect → 소유 container 제거다. CLI가 먼저 종료하거나 timeout/출력 상한에 도달해도 container의 label+ID 소유권을 확인해 kill/inspect/remove하고 미정리 자원을 기록한다. SDK 대신 CLI를 채택해도 격리·검증·승인 경계는 유지한다.
- private stdin frame은 `WorkerInvocation={request:WorkerRequest,expected_file_sha256:exact7map,candidate_sha256}`의 UTF-8 JSON 한 줄과 LF이며 전체≤128KiB다. broker가 typed DTO만 받아 한 frame을 직렬화한다. worker는 bounded newline 한 건을 읽고 EOF를 기다리지 않고 한 번 실행하며, CLI stdin은 worker가 끝날 때까지 연다. 같은 frame의 중복 key/비유한 수/trailing JSON은 거절한다. 추가 invocation은 실행하지 않고 종료하면서 폐기하며, 닫힌 뒤 미래에 올 bytes까지 검출·거절한다고 주장하지 않는다.
- worker는 registry 유래 expected hash와 읽은7개 파일의 hash/실제 byte 크기로 candidate SHA를 검증한다. 검증에 쓴 바로 그 bytes를 container 안에서 실행·파싱하고, 세 Jinja template는 같은 bytes의 DictLoader로 렌더링한다. disk를 다시 읽는 import/loader를 사용해 검증과 실행 사이 경합을 만들지 않는다. host는 생성 코드를 실행하지 않는다.
- 응답은 공개 WorkerResponse의 NDJSON 한 건≤256KiB(LF 포함), stderr≤64KiB다. CLI의 non-TTY stream 분리를 사용하되 host도 유한 chunk/누적 byte 제한과 외부 watchdog을 적용하며 전체 출력을 무제한 capture하지 않는다. private framing은 기존 공통 wire DTO/export67개를 변경하지 않는다. 이 transport/worker는 아직 설계이며 실제 신뢰 probe·격리 시험 전 동작/보안을 주장하지 않는다.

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
