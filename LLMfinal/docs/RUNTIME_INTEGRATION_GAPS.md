# Runtime Integration Gaps — Phase 6/7 연결 검토

기준: 2026-11-27 KST의 로컬 코드 읽기 스냅샷. 이 문서는 **구현 제안**이며 승인·활성화·임시 주문·동기화가 실행됐다는 기록이 아니다. Phase 5의 실제 gate 완료 여부는 해당 작업 담당의 원시 결과를 따른다. 이번 검토에서는 앱·모델·Docker·DB·테스트를 실행하지 않았고 이 문서만 작성했다. 기존 미커밋 소스와 발표자료는 보존했다.

공유 DTO·DDL·상태·승인 의미는 Architecture Lead가 먼저 확정한다. 아래 신규 함수·파일 이름은 제안이며 실제 존재하는 API와 구분한다. Phase 5 실패를 `diagnostic_only`, 수작업 후보, bool 선언으로 우회해 Phase 6으로 진행하지 않는다.

## 1. 현재 코드의 실제 경계

|영역|이미 있는 코드|현재 연결되지 않은 것|
|---|---|---|
|정상 주문|`apps/gateway/app.py:submit` → `GatewayStore.begin_request/finish_request` → primary transport → `PrimaryRepository.submit` → `submit_primary_order`|fallback 분기·생성 validator·SQLite fallback order/outbox commit|
|쓰기 권한|`GatewayStore._set_admission`은 PRIMARY/NONE만 지원. PG fence observer·revision CAS·drain·미확정 intent guard|FALLBACK 활성화. 공개 `AdmissionRequest.mode`도 PRIMARY/NONE literal|
|워크플로|`apply_command`의 create_run/transition/append_event, command ID/digest 재전송 저장|record_approval/consume_approval/freeze_for_sync/mark_synced는501|
|상태 전이|`_transition_run`은 INCIDENT_CONFIRMED→CONTEXT_READY와 RECOVERY_REQUIRED 목표만 구현|SPEC_READY 이후 gate 결과·승인·임시 운영·Sync·복귀 전이|
|장애 대응|`RecoveryCoordinator.handle_incident`: admission NONE/drain → run 생성 → PG NONE 다음 epoch → evidence collect → CONTEXT_READY|같은 run을 generation→verification→approval로 넘기는 운영 orchestration|
|모델 생성|`GenerationPipeline.run`, `ArtifactStore.freeze_test_plan/freeze_candidate/verify_candidate`, JobReport|JobReport는 NOT_VERIFIED. gateway run state/approval 권한을 바꾸지 않음|
|격리 검증|`CandidateRegistry.register/lookup`, `VerifyRequest`, `DockerBroker`, `run_cases`와 CaseResult 코드 존재|실제 종합 report/gate의 완료는 Phase5 작업 증거 필요. SERVE 권한은 없음|
|운영자 API|control `/admin/status`, run/events 조회, 고정 development fault/clear|generate/approve-activation/prepare-failback/sync-retry/approve-failback handler|
|고객 화면|gateway의 JSON catalog/orders API|`GET /fallback/{page_id}`, 생성 form의 `POST /checkout`, CSS 제공·정화·browser form adapter|
|PG 동기화|orders/sync_receipts/fence DDL, 정상 writer 함수|sync 전용 role·고정 import 함수·internal reconcile/resolve-intents API|
|복귀|`FenceController.close`만 있음; detector stable 관측은 쓰기를 열지 않음|PG NONE→PRIMARY CAS, frozen source reconcile, 최종 승인과 gateway 재개|

### 데이터 구조는 이미 있으나 동작은 아직 없다

- SQLite `recovery_runs`, `admission.active_run_id`, `fallback_orders`, `outbox`, `approvals`, `workflow_commands`, `audit_events`: `packages/contracts/sql/sqlite.sql`.
- PostgreSQL `service_write_fence`, `orders`, `sync_receipts`: `packages/contracts/sql/postgres.sql`.
- DTO: `ArtifactBinding`, `VerificationReport`, `ApprovalRequest`, `SyncEvent/Batch/Receipt`, `IntentResolution`, `ReconciliationReport`, typed workflow payloads: `packages/contracts/models.py`.
- 전체 상태와 guard: `packages/contracts/state.py`. 순수 `validate_transition`은 caller가 넘긴 관찰값만 검사하며 파일·Docker·DB·승인을 관측하지 않는다.
- `GatewayStore.start`는 WAL/FULL/FK/busy timeout을 확인하고 sole-writer file lock을 가진다. 재시작은 admission NONE, PENDING→UNKNOWN_COMMIT, unfinished run→RECOVERY_REQUIRED로 바꾼다. 이후 기능도 이 동작을 약화하지 않는다.

## 2. root가 먼저 확정할 연결 계약

### 2.1 일반 admission API로 FALLBACK을 열지 않는다

`AdmissionRequest`에 FALLBACK을 추가하는 것만으로 활성화를 구현하지 않는다. 기존 PRIMARY/NONE 관리 API는 유지하고, **승인 소비 전용 writer 경로**가 유효한 verification/report/probe/PG fence/epoch/binding을 관측한 경우에만 admission을 FALLBACK으로 바꾼다. control은 gateway SQLite에 직접 접속하지 않는다.

### 2.2 승인 발급·기록·소비의 revision 의미

현재 계약에는 다음이 함께 있다.

- `ApprovalRequest.expected_revision`과 `WorkflowCommand.expected_revision` 일치 validator.
- `approvals UNIQUE(run_id, action, expected_revision)`.
- 승인 유효기간5분,1회 소비, binding/state 변경 시 무효.

따라서 `record_approval`이 run revision을 올리는지 먼저 정해야 한다. 무조건 올리면 자기 승인도 stale이 될 수 있고, 전혀 올리지 않으면 만료 후 같은 revision의 새 승인 insert가 unique 제약에 막힌다.

**root가 확정한 Phase6 설계(아직 미구현):** 승인 target 발급과 record는 run revision을 올리지 않는다. 실제 consume/승격만 run revision을 올리고 admission 변경과 함께 commit한다. `approvals`의 `UNIQUE(run_id, action, expected_revision)`를 정식 DDL에서 제거하고 approval_id PK를 유지해 새 UUID의 재발급을 append-only로 기록한다. 기존 승인 row를 삭제·덮어쓰지 않는다.

동일 revision에 여러 승인 row가 있더라도 consume은 현재 run state/revision/epoch/binding, 유효한 expires_at, consumed_at=NULL을 검사한 뒤 run CAS·승인 소비·admission·audit·command result를 같은 SQLite transaction에 기록한다. 정확히1개만 성공하고 나머지는 새 run revision 때문에 stale이 된다. 발급/갱신 횟수는 제한하고 만료 승인도 이력으로 남긴다. `UPDATE approvals ... WHERE consumed_at IS NULL`의 변경 row 수가1이 아니면 전체 rollback한다.

이 변경은 DDL/schema manifest·영향 테스트와 `GatewayStore.start`의 user_version 검증에 반영해야 한다. 현재 user_version은1이고 SQLite 자동 unique index를 임의 DROP하는 방식은 쓸 수 없다. 기존 DB는 source/orders/outbox/approvals/audit를 보존하는 명시적 migration이 필요하며, 자동 reset·기존 승인의 조용한 교체는 금지한다. 공유 승인 계약 ADR은 구현 시 별도 번호로 기록한다. ADR065는 P17 프레임 분리 결정에 사용됐다.

`run.state_revision`과 `admission.revision`은 서로 다른 카운터다. ApprovalRequest/WorkflowCommand.expected_revision은 run revision에 결합한다. consume transaction은 admission row의 mode/epoch/active_run/revision을 별도로 읽어 검증하며 두 revision을 같은 숫자로 가정하지 않는다.

서버가 registry에서 대상 ApprovalRequest를 발급·보관한다. 클라이언트가 보낸 hash/eligible/operator_id는 권위가 아니다. control의 인증된 operator capability/session이 actor를 결정한다. 공개 approve API가 임의 대상·미래 HWM에 서명하지 않게 한다.

### 2.3 generation deadline과 serving 권한은 다르다

`apps/runner/contracts.py:VerifyRequest.purpose`는 VERIFY뿐이다. `CandidateRegistry.lookup`은 source job의 generation deadline(최대600초)이 지난 비진단 후보를 거절한다. **기존 VerifyRequest를 SERVE 권한처럼 사용하거나 diagnostic_only=True로 만료를 우회하지 않는다.**

Phase6에서 private `ServingSelection/ActivationLease`를 추가할 수 있다. 고정 필드는 run/candidate ID·candidate SHA·ArtifactBinding·verification report SHA·epoch·approval ID·server-issued lease expiry다. 서버의 durable 승인·상태에서만 발급한다. serving lookup은 원본 generation 결과의 유효한 생성·검증 시점과 현재 동일 bytes를 재확인하되, 운영 유효기간을 별도 정책으로 검사한다. WorkerRequest의 render_page/validate_order 두 operation과 격리 정책은 그대로 쓴다.

P0에서는 generated HTTP 서버를 호스트에 띄우지 않아도 된다. 고정 gateway가 HTTP를 받고, 승인된 동일 후보를 요청별 network-none JSON worker에서 실행한다. 브라우저가 접하는 것은 고정 gateway이고 생성 라우팅·템플릿·검증 로직은 실제 worker 실행 결과다. 이것을 미리 만든 완성 fallback 선택기로 대체하지 않는다.

### 2.4 report schema 통과는 verification 권한이 아니다

`VerificationReport.eligible` validator는 test counts/timeout 모순을 일부 거절한다. 실제 security report, required suite 집합, CaseResult·실행 증거·image/catalog/policy/oracle identity의 출처까지 인증하지 않는다. gateway guard는 server-owned registry에서 원본 report bytes/hash와 실제 필수 결과를 다시 확인해야 한다. 요청 body의 `eligible=true`, counts, hash 문자열만으로 `verification_passed=True`를 만들지 않는다. 진단 후보·FAKE fixture·과거 P14 report를 새 LIVE 후보의 운영 승격 근거로 사용하지 않는다.

## 3. Phase 6의 최소 구현 인터페이스

아래 이름은 새 private 구현 제안이다. 기존 공통 wire DTO를 우선 재사용한다.

|제안 인터페이스|입력/출력|필수 부작용·관측|
|---|---|---|
|`RuntimeArtifactObserver.load_verified(run_id, report_sha256)`|서버 registry 선택 → 검증된 binding/report/candidate/catalog|실제 bytes 재해시, required security/test suites, diagnostic 여부, run identity 검증|
|`RuntimeCoordinator.attach_generation(run_id, job_id, expected_revision)`|현재 CONTEXT_READY와 실제 JobReport/ArtifactStore|동일 evidence/run/spec/test/candidate로 SPEC_READY→TESTS_READY→GENERATED 진행. 모델이 상태를 결정하지 않음|
|`RuntimeCoordinator.verify_candidate(...)`|등록 후보 → 실제 VerificationReport|검증 시작·결과 audit. 통과 시 VERIFIED→AWAITING_APPROVAL, 실패 시 REJECTED|
|`ApprovalService.issue_activation_target(run_id)`|현재 await state → 서버 보관 ApprovalRequest|5분 이내, 현재 epoch/revision/binding/report에만 결합|
|`GatewayStore.record_approval/consume_activation(...)`|기존 typed payload와 server observations|승인·run CAS·FALLBACK admission·active_run_id·audit·command result를 같은 SQLite transaction에 기록|
|`RunnerService.execute_serving(selection, WorkerRequest)`|승인 lease + 두 고정 operation → WorkerResponse/실행 증거|registry의 동일 frozen bytes·image·resource 정책. 임의 image/path/command 인자 없음|
|`GatewayStore.commit_fallback(request,key,observed_epoch,binding)`|trusted canonical request/worker 결과 → StoredOrder+replayed|아래 원자 기록과 epoch 재검사|

독립 개발용 Phase5 후보와 실제 Phase3 incident run이 다르면 UUID/manifest/report를 고쳐 붙이지 않는다. 동일 run의 검증된 FrozenContext에서 새 LIVE job을 수행하거나, 엄격한 재생 계약을 지키는 RECORDED 새 job임을 명시해야 한다. 과거 P14 소스와 실제 감지 사건을 한 번의 실제 E2E로 합치는 것은 허용하지 않는다.

### 실제 고객 요청 연결

1. `/api/orders`는 mode를 읽고 PRIMARY/NONE/FALLBACK 분기를 고정 신뢰 코드에서 선택한다. FALLBACK에서는 서버가 active run/candidate/catalog/lease를 선택하며 사용자가 candidate ID를 고르지 못한다.
2. WorkerRequest(validate_order)에 canonical request와 frozen catalog를 넣는다. `WorkerResponse` request ID·operation/outcome을 검사한다. timeout/error/unknown schema/accepted 불명확이면 성공하지 않는다.
3. 공통 신뢰 검사와 `price_order`로 상품·수량·금액·catalog version을 확인한다. **`validate_primary_rules(profile=dev_a/dev_b)`를 fallback에 재사용하지 않는다.** 그 함수는 원본 앱의 수작업 규칙이며 생성 validator를 대신하면 연구 목표를 바꾼다.
4. `BEGIN IMMEDIATE` 안에서 admission=FALLBACK, run/epoch/lease/binding을 다시 확인한다. worker 호출 전에 admission을 읽었다는 이유로 freeze 이후 commit을 허용하지 않는다.
5. 같은 key의 기존 fallback row가 있으면 실제 저장 payload에서 digest를 재계산한다. 같은 digest는 기존 결과, 다른 digest는409. primary journal에서 같은 key의 상이 digest도 차단한다. 기존 primary UNKNOWN은 sync/resolve 대상에서 지우지 않는다.
6. local_seq를 확보하고 `StoredOrder(source='fallback', incident_id, source_local_seq)`를 완성·검증한다. `fallback_orders`+그 row와 정확히 결합한 `outbox`+audit를 한 transaction에서 commit한 뒤에만2xx를 반환한다. local_seq를 얻기 위한 내부 placeholder를 쓴다면 모델·hash 검증 전 commit하는 경로가 없어야 한다.
7. `GET /api/orders/{ref}`는 보존된 fallback ref를 key 보유 증명으로 조회한다. 원본 ref와의 receipt 연결이 생겨도 source ref를 덮어쓰지 않는다. freeze 후 기존 주문 읽기와 신규 주문 쓰기를 구분한다.

### 브라우저 연결에서 현재 막히는 지점

- 생성 prompt의 `PUBLIC_RUNTIME.form_contract.action`은 `/checkout`인데 gateway에는 handler가 없다. 고정 `POST /checkout`에서 bounded form 값을 canonical DTO로 변환하고, gateway가 발급한 동일 Idempotency-Key를 재시도에도 유지한다. 고객 form에 운영자/runner/DB 토큰을 넣지 않는다.
- gateway middleware는 Origin이 있는 모든 non-GET을403으로 거절하므로 same-origin form도 현재 실패한다. customer form 경로에 한해 **정확한 scheme/host/port의 same-origin + CSRF**를 검사하는 좁은 예외가 필요하다. 전역 Origin 검사 제거·와일드카드 CORS는 금지한다.
- control의 admin write도 Origin을 거절한다. 초기 P0는 인증된 로컬 CLI의 JSON 승인부터 구현할 수 있다. 브라우저 승인 UI를 추가하면 별도 session/CSRF가 필요하며 token을 URL에 넣는 우회는 금지한다.
- `/api/catalog`는 지금 primary로만 전달한다. FALLBACK이면 승인 binding의 frozen catalog를 제공해야 한다. `/health/ready`도 PRIMARY만 인정하므로 승인된 FALLBACK의 상태·lease·runner probe를 구분해야 한다.
- 생성 HTML은 worker에서만 렌더하고 host는 allowlist 정화를 거친 결과를 제공한다. CSS는 고정 same-origin 경로에서 정화된 동일 후보만 제공한다. CSP는 scripts/frames/external resource를 차단하고 필요한 form-action/style-src만 명시한다.

## 4. Phase 7의 최소 구현 인터페이스

|제안 인터페이스|기존 계약 재사용|핵심 책임|
|---|---|---|
|`GatewayStore.freeze_for_sync(run_id,expected_revision,epoch)`|FreezeForSyncPayload|admission NONE commit→진행 요청 drain→HWM/source digest freeze. 이미 동결한 snapshot은 변경 금지|
|`SyncCoordinator.resolve_primary_intents(...)`|IntentResolution|NONE fence+drain 후 원본을 read-only 조회. COMMITTED/ABSENT/CONFLICT를 journal에 감사 기록. ABSENT 자동 주문 생성 금지|
|`PrimarySyncRepository.import_event(...)`|SyncEvent/SyncReceipt|NONE+epoch row lock, create-or-return order와 durable receipt를 동일 PG transaction에 기록|
|`GatewayStore.mark_synced(...)`|MarkSyncedPayload|receipt의 event/key/request/order digests를 실제 outbox와 비교한 뒤 synced_at/receipt_id/primary_order_ref 원자 기록|
|`Reconciler.reconcile_frozen(...)`|ReconciliationReport|HWM 이하 source와 receipt 연결 target의 실제 payload 전수 재해시·차집합 검사|
|`ApprovalService.issue_return_target(...)`|ApprovalRequest(FALLBACK_RETURN)|실제 exact report SHA+known HWM+binding+epoch+revision에 결합|
|`FenceController.open_for_return(expected_epoch,next_epoch)`|새 private 함수|승인된 effect만 NONE(e)→PRIMARY(e+1) row-lock CAS. 이미 같은 target이면 idempotent 확인|
|`GatewayStore.complete_failback(...)`|ConsumeApprovalPayload와 server effect 관측|승인 소비+run CLOSED+admission PRIMARY(새 epoch)+audit+command result를 동일 SQLite transaction|

### PG 쓰기는 기존 normal writer를 재사용할 수 없다

- `PrimaryRepository.submit`은 정상 규칙을 실행하고 `submit_primary_order`를 부른다. 해당 함수는 fence PRIMARY를 요구한다. sync 동안 fence는 NONE이어야 하므로 이 경로는 맞지 않는다.
- `scripts/init_phase2_db.py`는 primary_regular/controller_fence/gateway_fence_read 세 역할만 만든다. sync 전용 capability/role과 고정 SECURITY DEFINER import 함수가 필요하다. PUBLIC EXECUTE를 revoke하고 sync role에는 필요한 SELECT·함수 EXECUTE만 준다. primary_regular·generated worker에 임의 DML을 추가하지 않는다.
- `/internal/reconcile/orders`(SyncBatch→event별 receipts/errors), `/internal/orders/resolve-intents`는 CONTRACTS에 있지만 primary app에는 없다. 현재 middleware는 `/api/`만 gateway auth를 검사하므로 새 `/internal/` handler는 **별도 전용 인증을 반드시 구현**해야 한다. prefix만 추가하고 무인증으로 두지 않는다.
- import 함수는 같은 fence 행을 `FOR UPDATE`로 잡아 NONE+expected epoch를 확인한 뒤 orders/receipt commit까지 유지한다. 각 event transaction은 독립이다. 일부 성공 후 나머지 실패를 batch 전체 rollback 또는 전체 성공으로 오표시하지 않는다.
- 같은 event/key/digests의 재전송은 같은 receipt를 반환한다. event가 다른 key를 가리키거나 같은 key의 실제 canonical payload/request/order digest가 다르면409이며 덮어쓰지 않는다.
- 원본 ACK 유실 뒤 기존 primary 주문이 이미 있을 수 있다. fallback ref를 원본 ref에 강제로 맞추지 않고 receipt.primary_order_ref로 연결한다. stored order hash는 ref/source/시간을 제외한 기존 `order_digest` 규약을 유지한다.
- current catalog로 과거 주문을 재가격 계산하지 않는다. 보존 snapshot의 version/내용을 확인하고, 불일치·누락은 conflict다.
- run/incident/epoch/HWM/source digest를 서버가 보관한 frozen sync session과 대조해야 한다. primary DDL에 sync-session 표가 없으므로 durable private session 표 또는 동등한 신뢰 registry 도입을 root가 정해야 한다. 요청 body의 run ID/hash 자체가 권한은 아니다.

### freeze·재시도·정합성

- freeze는 먼저 admission을 닫고 이미 시작한 worker 요청의 신규 commit을 epoch 검사로 거절한다. drain 후 writer transaction에서 MAX(local_seq), HWM 이하 실제 immutable payload/outbox 집합의 canonical digest를 고정한다.
- retry는 같은 frozen HWM/source digest/event/key를 사용한다.60초 failback job deadline은 checkpoint와 pending outbox를 남기고 종료하며 generation budget과 구분한다.
- source count=target count만으로 exact를 만들지 않는다. 실제 request/order payload에서 digest를 재계산하고 missing/duplicate/unexpected receipt keys, orphan/missing outbox, unresolved UNKNOWN을 확인한다.
- `client_ack_missing_keys`는 client ACK 증거를 수집하지 않았으면 null이다. 서버 commit이나 HTTP 응답 생성만으로 고객이 실제 ACK를 받았다고 기록하지 않는다. `unacknowledged_committed_count`의 측정 의미와 테스트 client ledger 연결을 명시한다.

### failback은 기존 set_admission 호출 조합만으로 끝나지 않는다

`_set_admission(PRIMARY)`는 unfinished recovery run이 있으면 거절한다. CLOSED를 먼저 기록한 뒤 별도 admission API를 부르거나 직접 SQLite를 고치는 우회 대신, 전용 complete_failback transaction으로 최종 상태와 admission을 함께 확정한다.

외부 PG CAS는 SQLite와 분산 원자 transaction이 아니다. 승인된 return effect의 **intent→PG CAS→실제 관측→SQLite 완료**를 durable 기록한다. PG PRIMARY만 열린 뒤 crash하면 gateway는 NONE으로 시작해야 한다. 자동 주문 개방은 금지하며, 부분 효과를 inspect한 뒤 명시적 복구 경로로 처리한다. 현재 RECOVERY_REQUIRED 전이는 PG 재개방 직후 실패를 자동 복구하지 않으므로 이 crash window를 별도 테스트·runbook 대상으로 구현해야 한다. 불확실한 경우 닫힘을 유지하는 것이 허용되는 실패다.

## 5. 공유 파일 충돌을 줄이는 최소 순서

|순서|작업|완료 증거/다음 조건|
|---:|---|---|
|0|Phase5 정상 실제 후보·공격 fixture·독립/고정/oracle·실제 Docker gate 완료|원시 CaseResult·SecurityReport·VerificationReport·hash binding. FAKE smoke만으로 통과 금지|
|1|root가 승인 revision/serving lease/sync session/effect intent 계약 확정|ADR/CONTRACTS/영향 DTO·DDL export·계약 테스트 동시 갱신|
|2|generation→verification→AWAITING_APPROVAL 운영 run 연결|기존 CONTEXT_READY 이후 실제 artifact의 동일 run/binding을 관측해 전이|
|3|승인 server target·record·consume·startup probe·FALLBACK admission|무승인/변조/만료/중복 승인 모두 차단, fail closed restart|
|4|generated page/checkout/validator→trusted fallback writer/outbox|실제5개 HTTP 주문, 중복 key 경쟁·crash durability, order/outbox 일대일|
|5|freeze/read-only resolve/PG import+receipt/mark_synced|부분 성공·ACK 유실·동일 batch2회에서 중복 저장 없음|
|6|전수 reconcile+별도 최종 승인+PG/gateway 순서 반환|의도적 mismatch 차단, exact+HWM 결합, 부분 failback crash에서 closed 유지|
|7|최소 UI·영상·E2E 통합|신규 incident의 실제 흐름을 기록. LIVE/RECORDED/FAKE와 미검증 범위 표기|

### 제안 파일 소유권

- **root/Architecture Lead**: `packages/contracts/{models,state,sql}.*`, `schemas/`, ADR/CONTRACTS/권한·migration 결정. 해당 파일은 병렬 수정하지 않는다.
- **Phase5 담당**: 현재 `apps/runner/**`, `apps/generated_runtime/**`, `packages/security/**`의 gate 완결. Phase6 serving 변경은 gate 종료 후 명시적으로 넘긴다.
- **Phase6 Backend 담당**: `apps/gateway/{store,app,settings}.py`, 새 fallback adapter 및 phase6 tests. SQLite sole writer와 atomic commit 소유.
- **Control/Approval 담당**: `apps/control_plane/{app,client,coordinator,settings}.py`와 새 runtime/approval 모듈. gateway 명령만 호출하며 DB 직접 mutation 금지.
- **Phase7 Primary/Sync 담당**: `apps/primary/{app,service,settings}.py`, 새 `packages/sync/**`, 신뢰 bootstrap의 sync role 설치, phase7 tests. SQL/DTO는 root와 먼저 합의.
- **QA 담당**: 아래 독립 실패주입·실제 PG/HTTP/Docker 검증. 구현 담당의 코드 경로와 의미만 복제하는 테스트를 만들지 않는다.

## 6. 구체 테스트 목록

아래는 **실행 계획**이며 통과 수치가 아니다. 각 결과는 target run/candidate/image/policy hash와 실제 expected/actual을 보존한다.

|ID|주입·행동|필수 관찰|
|---|---|---|
|P6-01|verification/report 없는 activation|FALLBACK 불가·admission NONE|
|P6-02|eligible=true나passed counts만 보낸 위조 body|실제 report registry 관측 없이 승격 불가|
|P6-03|다른 candidate/spec/test/catalog/image/policy/report hash|승인/활성화 거절|
|P6-04|만료5분·다른 epoch·stale revision·다른 run 승인|거절·부작용 없음|
|P6-05|같은 approval/command 동시 재전송 및 다른 payload 재사용|정확히1회 소비·동일 command 결과 재응답·다른 digest409|
|P6-06|승인 기록 후 만료, 같은 상태에서 새 승인 발급|정의한 revision 규칙으로 재발급 가능·기존 승인 stale|
|P6-07|fence NONE 미확인·drain timeout·probe fail|양쪽 임시 쓰기 닫힘, 자동 primary 재개 없음|
|P6-08|register/verify 뒤 후보 bytes·image·policy 변경|재검증/재승인 요구, old lease 거절|
|P6-09|generation deadline 만료와 serving lease 만료를 각각 주입|VERIFY/SERVE 정책 구분, diagnostic 우회 불가|
|P6-10|생성 page GET와 `/checkout` 실제 browser form POST|허용 필드·라우트·업무 validator를 실제 worker에서 사용|
|P6-11|다른 Origin/CSRF 누락·token URL·임의 candidate 선택|403/422, 운영자 비밀이 생성 HTML에 없음|
|P6-12|같은 key/동일 body20개 경쟁, 다른 body 동시 요청|fallback order1+outbox1, 같은 결과 또는409|
|P6-13|worker 검증 중 freeze가 admission을 닫음|늦은 신규 commit 불가|
|P6-14|order insert 후/outbox 전·commit 전 crash|둘 다 rollback,2xx 없음|
|P6-15|commit 후 ACK 전 crash·재시작|order/outbox 보존, 같은 key로 중복 생성 없음, 부팅 NONE|
|P6-16|disk full/SQLite busy/worker timeout|bounded 실패, 성공 응답·부분 outbox 없음|
|P6-17|fallback 운영 중 primary fault/불가|frozen catalog로 읽기·조회, 정상 primary로 우회 쓰기 없음|
|P7-01|frozen snapshot 중 신규/in-flight 주문 경쟁|HWM 이하 committed source 고정·늦은 신규 write 거절|
|P7-02|primary ACK 유실 UNKNOWN journal|NONE fence/drain 후 COMMITTED/ABSENT/CONFLICT 해소, ABSENT 자동 생성 없음|
|P7-03|동일 event batch2회·PG commit 후 ACK 유실 재전송|동일 durable receipt·신규 주문 증가 없음|
|P7-04|batch 일부 성공 후 timeout|성공 event만 ACK, pending 보존·같은 event retry|
|P7-05|same key/different request/order payload·event를 다른 key에 결합|409·동결 유지, overwrite/delete 없음|
|P7-06|receipt 또는 source/target payload·저장 digest 변조|실제 재해시로 탐지, exact=false, failback 거절|
|P7-07|count는 같고 key가 다른 target·orphan/missing outbox|차집합/참조 검사로 실패|
|P7-08|다른 run/incident/epoch/HWM/source digest의 SyncBatch|sync session binding 거절, normal role로 sync 불가|
|P7-09|sync role로 normal writer 호출·primary_regular로 import 호출|DB 권한/고정 fence 조건으로 거절|
|P7-10|fresh current catalog 가격이 바뀐 상태|보존 snapshot 검증, 과거 주문 재가격 금지|
|P7-11|60초 job deadline·sync 중 gateway/control 재시작|pending/source/receipts 보존·NONE 시작·자동 재개방 없음|
|P7-12|exact=false 또는 미해결 UNKNOWN으로 return 승인|승인 target/소비 거절|
|P7-13|return 승인 뒤 HWM/report/binding/epoch 변경|old approval 무효|
|P7-14|PG open 전 crash·PG open 후 SQLite 완료 전 crash|gateway NONE, 관측/수동 복구 필요, 새 주문 자동 허용 없음|
|P7-15|최종 승인을 정상 소비한 뒤 같은 명령 재전송|동일 완료 결과, run CLOSED/admission PRIMARY 같은 transaction|
|E2E-01|새 사건에서 실제 생성·모든 gate·두 승인·임시5건·sync2회·원본 복귀|원본/임시 단일 writer, key/digest/receipt 전수 일치, 실제모드·시간·비용만 보고|

## 7. 이 문서의 검증 범위

실행한 것은 `git status --short --branch`, 관련 파일의 `Get-Content`, `rg` 구조·참조 검색과 문서 텍스트 검사다. 새 문서의 trailing whitespace0·마지막 newline·계획 테스트33개를 확인했다. `git diff --check -- docs/RUNTIME_INTEGRATION_GAPS.md`는0을 반환했지만 untracked 새 파일의 전체 내용 검증으로 간주하지 않았다. 런타임·보안·DB/HTTP 결과를 측정하지 않았다. 앱 source/DTO/DDL/원본 실험/발표 파일은 이 검토에서 변경하지 않았다. Phase6/7의 완료 판정은 위 인터페이스를 실제 구현하고 독립 실패주입과 end-to-end 원시 증거를 확보한 다음에만 가능하다.
