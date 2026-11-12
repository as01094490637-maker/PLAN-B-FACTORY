# Contracts v0.1 - Phase 0 단일 기준

이 문서는 설계 계약이다. 아직 Pydantic/DDL/API 구현이 존재한다는 의미가 아니다. Phase 1에서 `packages/contracts/`에 모델·DDL·전이표를 구현하고 JSON Schema/OpenAPI를 export한다. 이후 기계 기준은 그 코드, 이 문서는 생성·검증된 설명이다. 필드 변경은 ADR+소비자+테스트를 함께 갱신한다.

## 1. 공통 타입와 한도

- 모든 object: Pydantic v2 `extra='forbid'`, 명시적 타입, unknown key 거절. strict provider schema의 모든 property를 required로 두고 선택값은 `null` union으로 표현한다. 내부의 `min/max/unique/cross-reference`는 Pydantic/validator로 다시 강제한다.
- `Id`: UUID 문자열. `Hash`: SHA-256 lowercase hex 64자리. `Timestamp`: timezone 포함 RFC3339 UTC. 시간차는 monotonic clock ns로 측정하고 wall clock은 표시/감사에 사용한다.
- `schema_version='1.0'`. `mode`: LIVE | RECORDED | FAKE. `run_id`, `incident_id`, `candidate_id`는 서로 구분한다. LLM은 run identity를 새로 발급하지 않는다.
- 금액: 정수 KRW, 0 이상. product/field/rule ID는 `[a-z][a-z0-9_]{0,47}`, 사용자 별칭 최대 40자, free-text memo 최대 200자. 실명/연락처/주소 없음.
- 한 주문 distinct items 1–20, item quantity 1–99의 공통 방어 한도. pack별 더 엄격한 수량 규칙은 generated validator 책임. 문자열 UTC timestamp는 trusted code가 발급.
- evidence: artifact≤20, artifact≤1MiB, bundle≤5MiB, 확장자는 md/txt/json/sql/png. PNG는 P1 이미지 adapter 전까지 보관·표시만 하며 모델이 해석했다고 기록하지 않는다.
- candidate: exact allowlist 파일≤7, 파일≤64KiB, 합계≤256KiB. symlink/hardlink/archive/binary/절대경로/역슬래시/`..`/case-fold 충돌 거절. 신뢰 materializer가 임시 새 dir에 검증 후 원자적으로 freeze.
- TestPlan: ≤100 cases, JSON≤128KiB, 1개 이상. required feature/rule별 정상+경계/거절 case가 하나 이상 있어야 eligibility 가능.
- worker: stdin≤128KiB, stdout≤256KiB, stderr≤64KiB, 호출 wall≤10s; 검증 container wall≤30s, 1CPU/512MiB/64PID. 전체 검증 job은 남은 run deadline까지 여러 bounded job으로 나눌 수 있다.
- generation job: LLM 요청≤6(transport 재시도도 포함), candidate≤2, generation_requested→VERIFIED 또는 최종 reject 자동기한≤600s. 탐지·운영자 대기·임시 운영·failback 시간은 이 기한에서 제외하고 복구 총시간에는 포함한다. role output tokens Planner4000/Test6000/Generator12000. failback job은 별도60s 기한이며 event당3회 재시도도 그 안에서 수행, 남은 pending은 명시적 retry job으로 재개한다. 앱·API가 해당 한도를 지원하는지 Phase4 확인한다. 비용 설계 상한 run USD3/최종30회 USD90는 **지출 승인이나 실제 가격이 아니다**. 사전 모델/가격/예산 확인 없이는 live 평가를 시작하지 않는다.

## 2. Evidence와 RecoverySpec

`EvidenceArtifact` 필수 필드:

| 필드 | 타입·제약 |
|---|---|
| artifact_id | 고유 Id; 모든 근거 참조의 실제 대상 |
| kind | service_spec / catalog / db_schema / screen_sample / log_sample |
| relative_path | 승인된 bundle root 상대경로; collector가 realpath 검증 |
| media_type | md/text/json/sql/png에 대응하는 allowlist |
| sha256, bytes | 실제 읽은 bytes hash와 길이 |
| captured_at, catalog_version | Timestamp; catalog_version은 관련 없으면 null |
| trust | 항상 untrusted |

`EvidenceBundle`: schema_version, incident_id, bundle_id, artifacts:list[EvidenceArtifact], bundle_sha256, collected_at. 명세·catalog·schema는 P0 필수. 파일 변경/누락이면 stop. document 내용이 model instruction/policy를 덮어쓸 수 없다.

`EvidenceRef`: artifact_id, locator(줄번호 범위/JSON pointer), quote(max240자). ref ID 존재, locator 범위, quote가 실제 원문과 부합하는지 신뢰 코드가 검사한다. 이 검사가 의미적 참/완전성을 증명하지는 않는다.

`Feature`: feature_id enum(catalog_view, cart, order_submit, order_confirmation), evidence_refs:list[EvidenceRef] nonempty.

`OrderField`: name, value_type enum(string,integer,enum,local_time), required:bool, enum_values:list[str]|null, max_length:int|null, evidence_refs nonempty. 허용 동적 필드는 pickup_time, table_number, allergy_memo로 좁힌다. 새로운 민감 필드를 자동 승인하지 않는다.

`BusinessRule`: rule_id, kind enum(required_field,min_total,max_quantity,allowed_time_window), target_field:str|null, parameters:RuleParams, statement:str, evidence_refs nonempty. RuleParams는 최소 구조 `min_total_krw:int|null, max_per_item:int|null, time_start:str|null, time_end:str|null`이며 모든 key 존재/관련 없는 값 null. 임의 expression·eval·Python 문자열을 rule로 실행하지 않는다.

`Unknown`: subject, reason, severity enum(blocking,nonblocking), evidence_refs:list[EvidenceRef]. essential rule의 충돌·불명은 blocking. blocking unknown이 있으면 SPEC_READY 불가.

`RecoverySpec`: schema_version, run_id, domain='food_ordering', catalog_version, evidence_bundle_sha256, features:list[Feature], order_fields:list[OrderField], business_rules:list[BusinessRule], source_evidence_ids:list[Id], unknowns:list[Unknown]. spec_sha256은 신뢰 canonicalizer가 계산한 별도 wrapper 필드이며 모델 자기신고 hash를 신뢰하지 않는다.

JSON 형태 예시(값은 설명용, 실제 결과 아님):

```json
{
  "rule_id": "minimum_order",
  "kind": "min_total",
  "target_field": null,
  "parameters": {
    "min_total_krw": 5000,
    "max_per_item": null,
    "time_start": null,
    "time_end": null
  },
  "statement": "최소 주문금액 5000원",
  "evidence_refs": [
    {"artifact_id": "00000000-0000-4000-8000-000000000001", "locator": "lines:4-4", "quote": "최소 주문 5,000원"}
  ]
}
```

## 3. Independent Test Author 계약

`TestPlan`: schema_version, run_id, recovery_spec_sha256, cases:list[TestCase]. 작성 모델의 source/테스트 접근 기록은 host ModelCallRecord에 남긴다. freeze된 test_plan_sha256은 trusted code가 계산한다.

`TestCase`: case_id, requirement_ids:list[str] nonempty, action enum(catalog_get,page_get,order_submit,order_get), page_id:str|null, request:TestRequest|null, expected:ExpectedResponse.

`TestRequest`: items:list[{product_id,quantity}], customer_alias, fields:OrderDynamicFields, key_label(str). key_label은 fixture key를 지칭한다. 실제 token/URL/secret/파일 경로를 담지 않는다.

`ExpectedResponse`: status:int, error_code:str|null, contains_field_names:list[str], order_count_delta:int|null. assertion은 고정 enum과 비교 값만. 임의 정규식·함수·loop·import·shell·임의 URL 금지. field 이름은 spec allowlist. missing-required test는 `fields`의 값 null 또는 명시적 omission case를 typed optional request variant로 표현하고, 이 내부 DSL과 정상 주문 DTO는 분리한다.

harness는 case마다 초기 fixture 상태/명시적인 key 공유만 사용한다. generated TestPlan 통과는 필요한 추가 증거이며 fixed P0 oracle 통과를 대신하지 않는다. skipped/zero tests/알 수 없는 requirement 참조는 reject.

## 4. Generator·worker·검증 계약

`GeneratedFile`: path(enum exact seven paths), content_utf8:str. path 목록:

1. generated/routes.py
2. generated/validation.py
3. generated/mapping.json
4. generated/templates/index.html
5. generated/templates/checkout.html
6. generated/templates/confirmation.html
7. generated/static/generated.css

`GenerationOutput`: schema_version, run_id, recovery_spec_sha256, files:list[GeneratedFile], implemented_requirement_ids:list[str], unresolved_requirement_ids:list[str]. 파일은 전부 필요하며 새 패키지/도구 호출 없음. declared imports는 source AST와 대조할 참고값일 뿐 보안 권한이 아니다.

`GenerationManifest` (host 작성): candidate_id, run_id, attempt, spec_sha256, files:[{path,sha256,bytes}], candidate_sha256, runtime_image_digest, runtime_interface_version, catalog_sha256, created_at, mode, model_call_id. 모델이 내놓은 hash로 검증을 생략하지 않는다.

`WorkerRequest`: schema_version, request_id, candidate_id, operation enum(render_page,validate_order), method enum(GET,POST), page_id:str|null, order:CanonicalOrderRequest|null, catalog:CatalogSnapshot, spec_sha256. identity/통계는 host wrapper 소유. 토큰/DB URL/Docker 정보 없음.

`WorkerResponse`: schema_version, request_id, outcome enum(ok,invalid), html:str|null, accepted:bool|null, errors:list[{field,code}], implemented_route:str|null. writer는 성공 response의 request_id/shape/byte/enum을 검사한다. worker가 보낸 가격·주문ID·db command·redirect header는 허용하지 않는다. 출력 malformed/timeout/exception은 503 및 commit 없음.

generated 함수 interface: `routes.handle(request: dict) -> dict`, `validation.validate_order(order: dict, catalog: dict) -> dict`. 고정 adapter가 typed 계약↔plain dict를 변환한다. routes는 allowlist의 template_id(index/checkout/confirmation)와 JSON context를 반환하고 고정 entrypoint가 worker 안에서 Jinja를 렌더링한다. routes가 arbitrary FastAPI app/DB connection을 받지 않는다. module import 자체도 worker 안에서만. 생성 Python import allowlist는 `typing`, `datetime`, `decimal`, `json`; 안전한 builtin 집합과 허용 AST/호출 규칙은 Phase5 scanner 정책에서 export한다. Jinja/FastAPI/DB/process/network module을 생성 소스가 import하지 않는다.

`SecurityReport`: candidate_id, candidate_sha256, policy_version/hash, checks:[{check_id,status(pass,fail,error),file,line|null,reason}], fatal_count, scanned_at. error는 pass가 아니다.

`VerificationReport`: report_id, run_id, candidate_id, artifact_binding:ArtifactBinding, security_report_sha256, fixed_tests:{required,executed,passed,failed,skipped}, authored_tests:{...동일}, oracle_tests:{...동일}, timeout:bool, sandbox_profile_sha256, started_at, completed_at, eligible:bool. required=executed=passed이고 failed=skipped=0, gate error=0, 모든 binding 일치일 때만 eligible.

`ArtifactBinding`: spec_sha256, candidate_sha256, test_plan_sha256, oracle_version/hash, runtime_image_digest, catalog_sha256, policy_sha256, contract_version. generator에는 oracle/test_plan의 **내용과 hash를 입력하지 않는다**. 최종 binding은 검증 단계에서 생성한다.

## 5. 주문 정규형·Idempotency

`CatalogSnapshot`: catalog_version, captured_at, currency='KRW', products:[{product_id,name,price_krw:int,available:bool}], sha256. 재고 예약/실시간 수량 동기화 아님.

`OrderDynamicFields`: pickup_time:str|null(HH:MM), table_number:int|null, allergy_memo:str|null. 선택값 필수 여부는 spec/생성 validator가 결정. JSON API 알 수 없는 key 거절, form hidden idempotency key는 payload와 분리.

`CanonicalOrderRequest`: schema_version, catalog_version, items:list[{product_id,quantity}], customer_alias, fields:OrderDynamicFields. client total/price/order_ref/source는 입력받지 않는다. items는 product_id로 정렬, 같은 product가 반복되면 reject. Unicode NFC, null/omitted 표준화, JSON sorted keys+compact UTF8, floats/NaN 거절.

`request_digest = SHA256(canonical request bytes)`. HTTP Idempotency-Key는 UUID이며 primary→fallback→sync 동안 동일. key/digest가 같으면 기존 결과, key 같고 digest 다르면 409 IDEMPOTENCY_CONFLICT. 요청 idempotence는 payload 동일성이지 같은 사람이 비슷한 주문을 했다는 의미적 중복 추정이 아니다.

`StoredOrder`: order_ref(UUID), idempotency_key(UUID), request_digest, order_digest, catalog_version, normalized_request, priced_items:[{product_id,quantity,unit_price_krw}], total_amount_krw, created_at, source(primary|fallback), incident_id:Id|null, source_local_seq:int|null. order_digest는 normalized_request+priced_items+total만 포함하고 source/ref/시간은 제외해 sync 시 동일성 비교 가능. immutable 주문; 수정/취소 범위 밖.

`OrderResponse`: order_ref, idempotency_key, request_digest, total_amount_krw, status='accepted', replayed:bool. 신규201, replay200. 2xx는 DB commit 후에만.

## 6. DB 제약 (Phase 1 이후 migration 대상)

### Gateway SQLite (하나의 DB)

| 테이블 | 핵심 컬럼·제약 |
|---|---|
| admission | singleton PK=1; writer_mode PRIMARY/NONE/FALLBACK, epoch int>=0, active_run_id nullable, revision int, updated_at |
| inflight_primary | request_id PK, key, request_digest, epoch, outcome PENDING/COMMITTED/FAILED/UNKNOWN_COMMIT, started_at, completed_at nullable |
| fallback_orders | local_seq INTEGER PRIMARY KEY AUTOINCREMENT, order_ref UNIQUE NOT NULL, idempotency_key UNIQUE NOT NULL, request_digest/order_digest NOT NULL, payload_json NOT NULL, incident_id/run_id NOT NULL, accepted_epoch NOT NULL, created_at NOT NULL |
| outbox | event_id PK, aggregate_ref UNIQUE FK fallback_orders(order_ref), idempotency_key UNIQUE FK fallback_orders(idempotency_key), request_digest/order_digest/payload_json NOT NULL, source_local_seq UNIQUE FK fallback_orders(local_seq), synced_at nullable, receipt_id nullable, primary_order_ref nullable, attempt_count default0 |
| recovery_runs | run_id PK, incident_id UNIQUE, state, state_revision, epoch, artifact_binding JSON, frozen_hwm nullable, frozen_digest nullable |
| approvals | approval_id PK, run_id FK, action ACTIVATE/FALLBACK_RETURN, binding JSON, epoch, expected_revision, operator_id, expires_at, consumed_at nullable; unique run/action/revision |
| audit_events | event_id PK, run_id nullable, seq UNIQUE, type, actor, timestamp, payload_json, prev_hash,event_hash |
| workflow_commands | command_id PK, command_type, request_digest, result_json, completed_at; 동일 명령 재전송은 같은 결과, 다른 payload는409 |

admission·주문·outbox·권위 audit는 같은 SQLite transaction 경계에 있다. control은 gateway 관리 API를 사용하며 admission DB를 임의로 직접 수정하지 않는다. control의 비권위 로그는 별도 JSONL로 둘 수 있다. 실제 SQL은 Phase1에 이 제약을 기준으로 생성하고 명시적 CHECK/FK/NOT NULL을 둔다.

### Primary PostgreSQL

| 테이블 | 핵심 컬럼·제약 |
|---|---|
| service_write_fence | singleton PK=1, mode PRIMARY/NONE, epoch>=0, updated_at; normal write는 같은 행 FOR UPDATE, mode/epoch 검사 후 commit |
| orders | id BIGINT identity PK, order_ref UUID UNIQUE NOT NULL, idempotency_key UUID UNIQUE NOT NULL, request_digest/order_digest NOT NULL, payload_json JSONB NOT NULL, total_amount_krw>=0, source enum, incident_id nullable, created_at timestamptz, imported_at nullable |
| sync_receipts | receipt_id UUID PK, source_event_id UUID UNIQUE NOT NULL, idempotency_key UUID UNIQUE NOT NULL FK orders(idempotency_key), primary_order_id FK orders(id), request_digest/order_digest NOT NULL, run_id/incident_id NOT NULL, received_at timestamptz |

원본 order_ref와 fallback ref가 다를 수 있다(primary ACK 유실 재시도). receipt가 둘을 결합하므로 fallback ref를 원본 unique 컬럼에 강제 덮어쓰지 않는다. primary 기존 row와 import의 request/order digest가 다르면 409 및 동결. 다른 event가 같은 key로 오면 같은 receipt의 key/event binding을 검사하고, 이번 incident에서 key당 하나의 source outbox만 허용한다.

DB role: primary_regular은 지정 order write function/transaction만, sync_role은 insert/create receipt 경로만, controller_fence는 fence read/update만. 임의 direct SQL 운영자가 신뢰 경계를 우회할 수 있다는 점은 한계다. 권한 분리는 migration/통합 테스트로 실증한다.

## 7. Sync 계약

`SyncBatch`: schema_version, run_id, incident_id, epoch, frozen_hwm, frozen_source_sha256, events:list[SyncEvent]≤50.

`SyncEvent`: event_id, source_local_seq, fallback_order_ref, idempotency_key, request_digest, order_digest, stored_order:StoredOrder. source bytes/digest를 확인한다. current catalog로 가격을 다시 계산하지 않는다. catalog_version snapshot을 확인할 수 없으면 conflict.

`SyncReceipt`: event_id, receipt_id, primary_order_ref, idempotency_key, request_digest, order_digest, outcome(created|already_present). event transaction은 fence 행 FOR UPDATE에서 NONE+epoch 확인 후 orders+receipt commit까지 lock을 유지한다. batch 원자성은 보장하지 않고 event별 transaction 결과를 반환한다. 일부 실패 시 성공 receipt만 gateway command로 mark synced, 나머지 동일 event 재시도. receipt의 primary_order_ref를 outbox에 보존한다. fallback ref 조회는 보존 source row를 반환하고 원본 ref도 표시하며 임의 ref 변경/삭제는 하지 않는다.

`IntentResolution`: idempotency_key, request_digest, outcome(COMMITTED|ABSENT|CONFLICT), primary_order_ref:null|Id, order_digest:null|Hash. 원본 복구 후 NONE fence+drain 하에서 read-only 조회한다. ABSENT는 확정 미접수로 journal을 FAILED 처리하며 자동 주문 생성 금지. 상이 digest는 CONFLICT로 수동 조사한다.

`ReconciliationReport`: run_id, epoch, frozen_hwm, source_sha256, source_count, receipt_count, target_matched_count, missing_keys, unexpected_receipt_keys, duplicate_keys, request_digest_mismatches, order_digest_mismatches, orphan_outbox_refs, missing_outbox_refs, unresolved_unknown_primary_keys, unacknowledged_committed_count, client_ack_missing_keys, exact:bool, report_sha256, checked_at. **실제 payload에서 digest를 재계산**하여 저장된 digest 및 source/target 사이를 모두 비교한다. 모든 차집합/불일치/미해결 intent 목록이 비고 source_count=receipt_count=target_matched_count이며 HWM/동결 hash 일치일 때 exact. client ACK 증거 미수집이면 `client_ack_missing_keys=null` 및 그 지표 미검증; failback은 전체 committed source 대조+unknown intent 해소로 판정한다.

## 8. 상태와 승인

탐지 상태 `HEALTHY → SUSPECTED → CONFIRMED`, SUSPECTED에서 성공하면 HEALTHY. 2초 간격, timeout1초, 연속 실패3회(ready와 read-only catalog probe 모두 기록), 회복 deep-ready 성공3회. interval은 설정으로 freeze하며 탐지 시간의 실측값은 별도다.

RecoveryRun 전이표:

| 현재 → 다음 | guard·부작용 |
|---|---|
| INCIDENT_CONFIRMED → CONTEXT_READY | gateway NONE + primary fence NONE ack + drain + bundle 검증 |
| CONTEXT_READY → SPEC_READY | grounded spec 검증·blocking unknown0 |
| SPEC_READY → TESTS_READY | TestPlan schema/coverage 확인·freeze |
| TESTS_READY → GENERATED → VERIFYING | allowlist manifest freeze → runner 시작 |
| VERIFYING → VERIFIED → AWAITING_APPROVAL | 모든 hard gate 및 필수 test pass |
| VERIFYING → REJECTED | 오류 사유 audit; 해당 후보 activate 불가 |
| REJECTED → GENERATED | 후보<2, 요청<6, deadline/비용 남음; 동일 frozen spec/testplan; sanitized rule ID 수준 피드백만 |
| AWAITING_APPROVAL → FALLBACK_ACTIVE | 유효 ACTIVATE 승인+binding 재검사+postlaunch probe; admission FALLBACK |
| FALLBACK_ACTIVE → PRIMARY_RECOVERED | primary stable, normal write fence NONE 유지 |
| PRIMARY_RECOVERED → DRAINING → SYNCING | 인증된 prepare 요청, admission NONE·drain·HWM 동결 |
| SYNCING → SYNC_FAILED | conflict/timeout/mismatch; admission NONE 유지 |
| SYNC_FAILED → SYNCING | 동일 동결 artifact에 대한 명시적 retry |
| SYNCING → RECONCILED → AWAITING_FAILBACK_APPROVAL | exact=true, frozen source 재확인 |
| AWAITING_FAILBACK_APPROVAL → CLOSED | 유효 FALLBACK_RETURN 승인, PG fence PRIMARY(next epoch) 후 gateway PRIMARY |
| 활성화 전 실패 → ABORTED | bounded retry 소진/운영자 거절; 기존 주문 없음, admission NONE 유지 |
| restart/활성화 후 치명오류 → RECOVERY_REQUIRED | 자동 원본 전환/DB 삭제 금지; 운영 절차 후 안전한 단계로 복구 |

모든 전이는 expected_state_revision CAS와 audit를 같은 SQLite transaction에서 기록. 불법/동시 요청은409. CLOSED run은 불변 이력, detector는 새 HEALTHY 상태로 돌아간다. controller의 Docker/PG 외부 부작용은 intent→effect→observed-result를 기록하고 restart 때 inspect/reconcile한다. 분산 원자성을 주장하지 않는다.

`ApprovalRequest`: approval_id, action, run_id, expected_revision, epoch, artifact_binding, verification_report_sha256:Hash, reconciliation_report_sha256:null|Hash, frozen_hwm:null|int, expires_at. activation은 reconcile/HWM null, return은 반드시 값 존재. 서버가 발급·보관한 대상을 운영자 인증+CSRF로 확정한다. 유효기간5분, 1회 소비, binding 변동 시 무효. hash는 권한 증명이 아니며 서버 approval 저장소+인증이 권한의 근거다.

`WorkflowCommand`: command_id, expected_revision, run_id|null, kind(enum create_run,transition,record_approval,consume_approval,freeze_for_sync,mark_synced,append_event), payload(각 kind의 strict typed DTO). create는 IncidentSignal/초기 epoch, transition은 expected/current/next+이유+observed effect hash, approval은 ApprovalRequest+인증 actor, freeze는 epoch, mark_synced는 검증한 SyncReceipt, append_event는 typed event를 입력한다. gateway가 guard·CAS·audit·command 결과를 한 SQLite transaction에 기록한다. 동일 command_id/digest 재전송은 저장 결과 반환, 상이 payload409. controller 입력만으로 eligible/fence 결과를 임의 true로 만들지 않도록 artifact registry와 observed-result를 검증한다.

## 9. API 표

일반 고객용 gateway 127.0.0.1:8000. 관리자 127.0.0.1:8002. primary/runner 내부 endpoint는 고객 CORS 허용 없음. 모든 에러 `ErrorResponse={code,message,request_id,retryable}`. 401 미인증/403 권한·CSRF/409 key·상태충돌/422 입력/503 동결·의존성 실패. 고객 요청에 stack trace/secret 없음.

| Method / Path | 입력 → 출력 | 권한·부작용 |
|---|---|---|
| GET /health/live | none → process ok | loopback read |
| GET /health/ready | none → dependencies+mode | 고객용 readiness와 primary deep-readiness 구분 |
| GET /api/catalog | none → CatalogSnapshot | read-only snapshot |
| GET /fallback/{page_id} | registered page → sanitized HTML | allowlist generated routing, status200/404 |
| POST /api/orders | Idempotency-Key + CanonicalOrderRequest → OrderResponse | admission epoch check, primary 또는 fallback 한쪽만 |
| GET /api/orders/{order_ref} | opaque ref + demo session → OrderResponse | 현 mode와 보존 mapping으로 조회; 무차별 enumeration 제한 |
| GET /admin/runs/{run_id} | none → state+hashes+gate | authenticated operator |
| POST /admin/incidents/simulate | dev scenario enum → IncidentSignal | dev mode만, 고정 primary app stop/readiness 토글; 임의 shell 없음 |
| POST /admin/runs | confirmed incident_id → run_id | 중복 incident는 기존 run, 외부 URL 입력 금지 |
| POST /admin/runs/{run_id}/generate | expected_revision → accepted job_id | bounded LLM job; 중복 job 금지 |
| POST /admin/runs/{run_id}/approve-activation | ApprovalRequest → run state | 운영자+CSRF, 검증 hash binding |
| POST /admin/runs/{run_id}/failback/prepare | expected_revision → prep job_id | 운영자+CSRF, freeze와 동기화 시작, 주문 중단 명시 |
| POST /admin/runs/{run_id}/sync/retry | expected_revision → job_id | frozen run만, create-only sync |
| POST /admin/runs/{run_id}/approve-failback | ApprovalRequest → state | exact report+HWM binding, 원본 쓰기 개방 |
| GET /admin/runs/{run_id}/events | cursor → EventEnvelope[] | escape된 내용, 로그 크기 제한 |
| GET /admin/runs/{run_id}/evaluation | none → EvaluationReport | 미측정은 null, run mode 표시 |
| POST /internal/reconcile/orders (primary) | SyncBatch → event별 receipts/errors | sync 전용 capability·run/epoch·fence NONE, token은 LLM/worker에 없음 |
| POST /internal/orders/resolve-intents (primary) | expected epoch + journal key/digest list → IntentResolution[] | controller 전용 read-only, NONE fence+drain 이후; ABSENT 주문 자동생성 금지 |
| POST /internal/admission (gateway) | expected_revision,epoch,mode → persisted mode | controller 전용 인증, 전환 guard 강제 |
| POST /internal/workflow/commands (gateway) | WorkflowCommand → persisted typed result | controller 전용, CAS+command dedup+state/audit 원자성; 직접 DB mutation 대체 |
| GET /internal/runs/{run_id}/frozen-orders (gateway) | after_seq,limit≤50 → HWM-bound StoredOrder+outbox page | controller/sync 전용 read-only, frozen hash·실제 payload 검증 |
| POST /internal/runner/jobs (runner) | frozen candidate_id,purpose(VERIFY|SERVE),operation,WorkerRequest → bounded result | VERIFY는 static-pass frozen registry; SERVE는 VERIFIED+active approval binding. 같은 격리 profile; arbitrary docker args 금지 |

controller fence는 HTTP가 아니라 전용 DB role+고정 parameterized statement이며 expected mode/epoch 조건의 CAS UPDATE와 행 lock으로 개방한다. PostgreSQL은 `127.0.0.1:5433:5432`만 publish하고 host controller DSN은 loopback5433, container primary DSN은 postgres:5432다. primary normal 내부 order API는 gateway 토큰과 epoch 필수이며 user-facing path 계약을 재사용하되 직접 port 접근을 인증으로 차단한다. 문서의 localhost는 네트워크 신뢰/인증을 대신하지 않는다. runner는 registry가 realpath/rehash한 후보 디렉터리 한 곳만 /candidate:ro로 bind하고 그 외 host mount는 금지한다.

## 10. 관측·평가 계약

`EventEnvelope`: schema_version,event_id,run_id|null,incident_id|null,event_type,actor(enum 역할),timestamp,boot_id,monotonic_ns:int,sequence,payload(이벤트별 typed object),prev_hash,event_hash. 자유로운 arbitrary payload는 core 전이 이벤트에 사용하지 않는다. 모델 응답/HTML을 로그에서 실행하지 않는다. monotonic 차이는 같은 boot_id 안에서만 계산하며 재시작을 가로지르는 시간은 wall clock 보정 여부와 함께 별도 표시한다.

`ModelCallRecord`: call_id,run_id,role,mode,provider_model_requested,provider_model_reported|null,prompt_version/hash,input_artifact_hashes,response_id|null,status(completed/refused/incomplete/error/timeout),attempt,input_tokens|null,output_tokens|null,cached_tokens|null,latency_ms,cost_usd|null,pricing_version|null,error_code|null. 키·raw secret·chain-of-thought는 기록하지 않는다. recorded call은 원래 생성 시각과 replay 시각을 별도로 남긴다.

`IncidentSignal`: incident_id,service,checks:[{probe,ok,status|null,latency_ms}],consecutive_failures,confirmed,detected_at.

`EvaluationReport`: run_id,mode,protocol_version,pack_id,condition,success:bool,failure_stage|null,timestamps/durations,feature_passed/required,generation_attempts,orders_committed,orders_client_acked|null,reconciliation_report_hash|null,security_fixture_results,model_call_ids,cost_usd|null,source_commit,machine_profile_hash. null은 미측정이며0과 다르다. 상세 지표와 반복 수는 [EVALUATION](EVALUATION.md).
