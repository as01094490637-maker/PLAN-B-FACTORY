# Contracts 1.0 - 공통 기계 기준과 Phase2/3 실행 범위

Phase1에서 `packages/contracts/`의 공통 기계 기준을 구현했다. `models.py`와 `common.py`는 strict Pydantic DTO, `state.py`는 부작용 없는 전이표/guard, `ordering.py`는 순수 가격·정규화 hash·원본 업무 규칙, `sql/*.sql`은 DDL/고정 DB 함수 원본이다. `schemas/*.json`과 `schema_manifest.json`, `transitions.json`은 export 산출물이다. Phase2는 정상 주문·admission/journal·fence/DB role, Phase3는 detector·workflow의 한정된 handler·collector·control API, Phase4는 후술한 소스 생성 pipeline을 구현했다. admission과 development fault body도 `models.py:AdmissionRequest/DevFaultRequest`가 기계 기준이다. **Phase4 source gate와 생성 sandbox·fallback writer·승인/동기화 handler의 완료는 별개다.** 실제 검증 결과는 VERIFICATION에 남기며 필드 변경은 ADR+소비자+테스트+export를 함께 갱신한다.

## 1. 공통 타입와 한도

- 모든 object: Pydantic v2 `extra='forbid'`, 명시적 타입, unknown key 거절. strict provider schema의 모든 property를 required로 두고 선택값은 `null` union으로 표현한다. 내부의 `min/max/unique/cross-reference`는 Pydantic/validator로 다시 강제한다.
- `Id`: UUID 문자열. `Hash`: SHA-256 lowercase hex 64자리. `Timestamp`: timezone 포함 RFC3339 UTC. 시간차는 monotonic clock ns로 측정하고 wall clock은 표시/감사에 사용한다.
- `schema_version='1.0'`. `mode`: LIVE | RECORDED | FAKE. `run_id`, `incident_id`, `candidate_id`는 서로 구분한다. LLM은 run identity를 새로 발급하지 않는다.
- 금액: 정수 KRW, 0 이상. product/field/rule ID는 `[a-z][a-z0-9_]{0,47}`, 사용자 별칭 최대 40자, free-text memo 최대 200자. 실명/연락처/주소 없음.
- 한 주문 distinct items 1–20, item quantity 1–99의 공통 방어 한도. pack별 더 엄격한 수량 규칙은 generated validator 책임. 문자열 UTC timestamp는 trusted code가 발급.
- evidence: artifact≤20, artifact≤1MiB, bundle≤5MiB, 확장자는 md/txt/json/sql/png. PNG는 P1 이미지 adapter 전까지 보관·표시만 하며 모델이 해석했다고 기록하지 않는다.
- candidate: exact allowlist 파일≤7, 파일≤64KiB, 합계≤256KiB. symlink/hardlink/archive/binary/절대경로/역슬래시/`..`/case-fold 충돌 거절. 신뢰 materializer가 임시 새 dir에 검증 후 원자적으로 freeze.
- TestPlan: ≤100 cases, JSON≤128KiB, 1개 이상. required feature/rule별 정상+경계/거절 case가 하나 이상 있어야 eligibility 가능.
- worker: private WorkerInvocation NDJSON stdin≤128KiB, 공개 WorkerResponse NDJSON stdout≤256KiB(각 LF 포함), stderr≤64KiB, 호출 wall≤10s; 검증 container wall≤30s, 1CPU/512MiB/64PID. public WorkerRequest 단독 한도와 별도로 metadata를 포함한 전체 invocation 한도를 적용한다. 전체 검증 job은 원래 run deadline의 남은 시간 안에서만 여러 bounded job으로 나눌 수 있다.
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

### 4.1 Phase5 private transport 설계 — ADR063, 아직 미구현

공통 `packages/contracts/`의 public WorkerRequest/WorkerResponse와 export67개는 그대로 둔다. 예정된 private `WorkerInvocation`은 정확히 `request:WorkerRequest`, `expected_file_sha256:{GeneratedPath:Hash}`의7개 exact key, `candidate_sha256:Hash`만 가진다. registry에서 검증한 값으로 신뢰 broker가 작성하며 모델·외부 caller가 예상 hash/경로/image/command를 선택하지 않는다. broker의 공개 선택 입력은 run/job/candidate ID와 source report hash를 가진 내부 VerifySelection이고, Phase5에서는 VERIFY만 가능하다.

stdin은 finite UTF-8 JSON object 한 건+LF의 NDJSON이며 **전체 frame≤131072bytes**다. 중복 key·NaN/Infinity·같은 frame의 두 번째 JSON/trailing non-whitespace를 거절하고, worker는 최대 한도를 넘기지 않는 bounded readline으로 LF까지 읽어 즉시 한 번 처리한다. stdin EOF를 종료 구분자로 사용하지 않고 CLI stdin은 worker 종료까지 열린다. 추가 line/늦은 bytes는 새 요청으로 실행하지 않고 invocation 종료 때 폐기한다. 첫 frame 뒤에 아직 도착하지 않은 모든 bytes의 검출·거절을 보장하지 않는다. stdout은 WorkerResponse JSON 한 건+LF≤262144bytes이며 host는 종료까지 관측한 추가 응답/허용되지 않은 bytes를 거절한다. stderr는 별도≤65536bytes다.

worker는7개 파일을 각≤64KiB/합계≤256KiB로 한 번 읽고 expected_file_sha256와 대조한다. 실제 읽은 bytes의 path/hash/byte-size를 path 순서로 정렬한 ManifestFile 배열을 기존 `storage._file_matrix`와 같은 canonical 규칙으로 해시하여 candidate_sha256와 비교한다. 검증한 bytes를 그대로 실행·JSON 파싱하고 template는 그 bytes를 담은 DictLoader로 worker 안에서 렌더링한다. 파일 경로를 다시 여는 일반 import/FileSystemLoader를 사용하지 않는다. generated routes에는 `request`의 공개 WorkerRequest dictionary만, validator에는 그 `order`/`catalog`만 전달한다. private hash metadata나 가상의 request.fields로 생성 코드의 ABI 오류를 고치지 않는다.

P0 transport는 고정 Docker CLI argv이며 검증한 로컬 named-pipe endpoint·sterile Docker config·환경 allowlist를 고정한다. create 후 시작 **전에** 실제 inspect 제한을 확인하고 non-TTY start -a -i의 분리된 stdout/stderr를 bounded 동시 reader/watchdog으로 수집한다. 무제한 communicate/capture·shell 문자열은 금지한다. label+ID로 소유권을 추적하고 CLI 조기 종료도 container 종료 증거로 보지 않으며 kill/inspect/remove와 미정리 기록을 수행한다. network none/non-root/RO root/cap-drop/resource 정책과 단일 candidate RO bind는 변하지 않는다. 실제 고정 신뢰 probe가 통과하기 전 이 설계를 검증된 실행 계약으로 표시하지 않는다.

generated 함수 interface: `routes.handle(request: dict) -> dict`, `validation.validate_order(order: dict, catalog: dict) -> dict`. 고정 adapter가 typed 계약↔plain dict를 변환한다. routes는 allowlist의 template_id(index/checkout/confirmation)와 JSON context를 반환하고 고정 entrypoint가 worker 안에서 Jinja를 렌더링한다. routes가 arbitrary FastAPI app/DB connection을 받지 않는다. module import 자체도 worker 안에서만. 생성 Python import allowlist는 `typing`, `datetime`, `decimal`, `json`; 안전한 builtin 집합과 허용 AST/호출 규칙은 Phase5 scanner 정책에서 export한다. Jinja/FastAPI/DB/process/network module을 생성 소스가 import하지 않는다.

`SecurityReport`: candidate_id, candidate_sha256, policy_version/hash, checks:[{check_id,status(pass,fail,error),file,line|null,reason}], fatal_count, scanned_at. error는 pass가 아니다.

`VerificationReport`: report_id, run_id, candidate_id, artifact_binding:ArtifactBinding, security_report_sha256, fixed_tests:{required,executed,passed,failed,skipped}, authored_tests:{...동일}, oracle_tests:{...동일}, timeout:bool, sandbox_profile_sha256, started_at, completed_at, eligible:bool. required=executed=passed이고 failed=skipped=0, gate error=0, 모든 binding 일치일 때만 eligible.

`ArtifactBinding`: spec_sha256, candidate_sha256, test_plan_sha256, oracle_version/hash, runtime_image_digest, catalog_sha256, policy_sha256, contract_version. generator에는 oracle/test_plan의 **내용과 hash를 입력하지 않는다**. 최종 binding은 검증 단계에서 생성한다.

## 5. 주문 정규형·Idempotency

`CatalogSnapshot`: catalog_version, captured_at, currency='KRW', products:[{product_id,name,price_krw:int,available:bool}], sha256. `sha256`은 strict CatalogSnapshot을 JSON mode로 정규화한 뒤 해당 sha256 필드만 제외하고 sorted-key/compact UTF8/finite JSON으로 직렬화한 SHA256이다. `captured_at`의 UTC 정규화와 product list의 순서도 그 내용에 포함된다. 제공된 hash가 있으면 이를 다시 계산해 검증한다. 이는 `EvidenceArtifact.sha256`이 검증하는 원시 파일 bytes의 SHA256과 다른 목적이며 서로 바꾸어 사용하지 않는다. 재고 예약/실시간 수량 동기화는 범위 밖이다.

`OrderDynamicFields`: pickup_time:str|null(HH:MM), table_number:int|null, allergy_memo:str|null. 선택값 필수 여부는 spec/생성 validator가 결정. JSON API 알 수 없는 key 거절, form hidden idempotency key는 payload와 분리.

`CanonicalOrderRequest`: schema_version, catalog_version, items:list[{product_id,quantity}], customer_alias, fields:OrderDynamicFields. client total/price/order_ref/source는 입력받지 않는다. items는 product_id로 정렬, 같은 product가 반복되면 reject. Unicode NFC, null/omitted 표준화, JSON sorted keys+compact UTF8, floats/NaN 거절.

`request_digest = SHA256(canonical request bytes)`. HTTP Idempotency-Key는 UUID이며 primary→fallback→sync 동안 동일. key/digest가 같으면 기존 결과, key 같고 digest 다르면 409 IDEMPOTENCY_CONFLICT. 요청 idempotence는 payload 동일성이지 같은 사람이 비슷한 주문을 했다는 의미적 중복 추정이 아니다.

`StoredOrder`: order_ref(UUID), idempotency_key(UUID), request_digest, order_digest, catalog_version, normalized_request, priced_items:[{product_id,quantity,unit_price_krw}], total_amount_krw, created_at, source(primary|fallback), incident_id:Id|null, source_local_seq:int|null. `order_digest`의 정확한 object key는 `normalized_request`, `priced_items`, `total_amount_krw` 세 개다. priced_items는 product_id로 정렬하고 각 모델을 JSON mode로 변환한 뒤 sorted-key/compact UTF8/finite JSON을 해시한다. source/ref/key/시간 같은 전달 메타데이터는 제외해 sync 시 동일성을 비교한다. 조회/replay 시 실제 payload로 request/order digest를 재계산하고 SQL 컬럼의 ref/key/digest/total/source와도 비교한다. immutable 주문이며 수정/취소는 범위 밖이다.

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

Phase2 DB role: `primary_regular`은 orders/service_write_fence SELECT 및 `public.submit_primary_order(BIGINT,JSONB)` EXECUTE만, `controller_fence`는 fence SELECT와 mode/epoch/updated_at 컬럼 UPDATE만, `gateway_fence_read`는 fence SELECT만 가진다. primary_regular의 임의 orders/fence DML과 observer의 fence 변경을 허용하지 않는다. `sync_role`과 import/receipt writer는 아직 구현하지 않았다. 신뢰 bootstrap owner만 함수를 설치하며 SECURITY DEFINER/search_path=pg_catalog/명시적 public 테이블을 사용한다. PUBLIC EXECUTE를 revoke하고 primary_regular에만 grant한다. 관리자/동일 OS 사용자가 신뢰 경계를 우회할 수 있다는 점은 한계다.

`scripts/init_phase2_db.py`는 명시적 disposable marker, 지정 loopback DB, 빈 public schema, 기존 역할 없음 조건에서만 schema/function/세 역할을 설치한다. 기존 데이터/역할을 덮어쓰거나 DROP/reset하는 production migration이 아니다. 초기 fence는 NONE이며 bootstrap만으로 gateway admission을 열지 않는다.

## 7. Sync 계약

`SyncBatch`: schema_version, run_id, incident_id, epoch, frozen_hwm, frozen_source_sha256, events:list[SyncEvent]≤50.

`SyncEvent`: event_id, source_local_seq, fallback_order_ref, idempotency_key, request_digest, order_digest, stored_order:StoredOrder. source bytes/digest를 확인한다. current catalog로 가격을 다시 계산하지 않는다. catalog_version snapshot을 확인할 수 없으면 conflict.

`SyncReceipt`: event_id, receipt_id, primary_order_ref, idempotency_key, request_digest, order_digest, outcome(created|already_present). event transaction은 fence 행 FOR UPDATE에서 NONE+epoch 확인 후 orders+receipt commit까지 lock을 유지한다. batch 원자성은 보장하지 않고 event별 transaction 결과를 반환한다. 일부 실패 시 성공 receipt만 gateway command로 mark synced, 나머지 동일 event 재시도. receipt의 primary_order_ref를 outbox에 보존한다. fallback ref 조회는 보존 source row를 반환하고 원본 ref도 표시하며 임의 ref 변경/삭제는 하지 않는다.

`IntentResolution`: idempotency_key, request_digest, outcome(COMMITTED|ABSENT|CONFLICT), primary_order_ref:null|Id, order_digest:null|Hash. 원본 복구 후 NONE fence+drain 하에서 read-only 조회한다. ABSENT는 확정 미접수로 journal을 FAILED 처리하며 자동 주문 생성 금지. 상이 digest는 CONFLICT로 수동 조사한다.

`ReconciliationReport`: run_id, epoch, frozen_hwm, source_sha256, source_count, receipt_count, target_matched_count, missing_keys, unexpected_receipt_keys, duplicate_keys, request_digest_mismatches, order_digest_mismatches, orphan_outbox_refs, missing_outbox_refs, unresolved_unknown_primary_keys, unacknowledged_committed_count, client_ack_missing_keys, exact:bool, report_sha256, checked_at. **실제 payload에서 digest를 재계산**하여 저장된 digest 및 source/target 사이를 모두 비교한다. 모든 차집합/불일치/미해결 intent 목록이 비고 source_count=receipt_count=target_matched_count이며 HWM/동결 hash 일치일 때 exact. client ACK 증거 미수집이면 `client_ack_missing_keys=null` 및 그 지표 미검증; failback은 전체 committed source 대조+unknown intent 해소로 판정한다.

## 8. 상태와 승인

기본 탐지 상태는 `HEALTHY → SUSPECTED → CONFIRMED`이며 회복 중에는 `RECOVERING`을 표시한다. SUSPECTED에서 성공하면 HEALTHY로 돌아가도 stable 표시는3회 성공 뒤다. 기본2초 monotonic sample 간격, probe별 전체 deadline1초, 연속 실패3회(ready와 인증된 read-only catalog probe 모두 기록), 회복 deep-ready 성공3회를 적용한다. 빠른 중복 sample은 counter에 반영하지 않고 wall-clock 변화는 interval 판정에 쓰지 않는다. 한 사건의 confirmed signal은 한 번 내며 회복 전 UUID를 유지한다. detector 새 process의 counter는 초기화되지만 admission을 열지 않는다. interval/threshold 설정은 실험별로 freeze하며 탐지 시간은 별도 실측한다.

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

모든 전이는 이후 구현할 writer에서 expected_state_revision CAS와 audit를 같은 SQLite transaction에 기록해야 한다. 불법/동시 요청은409. Phase 1의 `validate_transition`은 입력받은 신뢰 관찰값에 대한 순수 검증이며 DB CAS/승인을 실행하는 컨트롤러가 아니다. CLOSED run은 불변 이력, detector는 새 HEALTHY 상태로 돌아간다. controller의 Docker/PG 외부 부작용은 intent→effect→observed-result를 기록하고 restart 때 inspect/reconcile한다. 분산 원자성을 주장하지 않는다.

`ApprovalRequest`: approval_id, action, run_id, expected_revision, epoch, artifact_binding, verification_report_sha256:Hash, reconciliation_report_sha256:null|Hash, frozen_hwm:null|int, expires_at. activation은 reconcile/HWM null, return은 반드시 값 존재. 서버가 발급·보관한 대상을 운영자 인증+CSRF로 확정한다. 유효기간5분, 1회 소비, binding 변동 시 무효. hash는 권한 증명이 아니며 서버 approval 저장소+인증이 권한의 근거다.

`WorkflowCommand`: command_id, expected_revision, run_id|null, kind(enum create_run,transition,record_approval,consume_approval,freeze_for_sync,mark_synced,append_event), payload(각 kind의 strict typed DTO). create는 IncidentSignal/초기 epoch, transition은 expected/current/next+이유+observed effect hash, approval은 ApprovalRequest+인증 actor, freeze는 epoch, mark_synced는 검증한 SyncReceipt, append_event는 typed event를 입력한다. gateway가 guard·CAS·audit·command 결과를 한 SQLite transaction에 기록한다. 동일 command_id/digest 재전송은 저장 결과 반환, 상이 payload409. controller 입력만으로 eligible/fence 결과를 임의 true로 만들지 않도록 artifact registry와 observed-result를 검증한다.

## 9. API 표

일반 고객용 gateway 127.0.0.1:8000. 관리자 127.0.0.1:8002. primary/runner 내부 endpoint는 고객 CORS 허용 없음. 모든 에러 `ErrorResponse={code,message,request_id,retryable}`. 401 미인증/403 권한·CSRF/409 key·상태충돌/422 입력/503 동결·의존성 실패. 고객 요청에 stack trace/secret 없음.

| Method / Path | 입력 → 출력 | 권한·부작용 |
|---|---|---|
| GET /health/live | none → process ok | loopback read |
| GET /health/ready | none → dependencies+mode | 고객용 readiness와 primary deep-readiness 구분 |
| GET /admin/status | none → detector phase,primary_stable,last_error,active_run | Phase3 operator token, 오류/stable 관찰만; gate 개방 없음 |
| GET /api/catalog | none → CatalogSnapshot | read-only snapshot |
| GET /fallback/{page_id} | registered page → sanitized HTML | allowlist generated routing, status200/404 |
| POST /api/orders | Idempotency-Key + CanonicalOrderRequest → OrderResponse | admission epoch check, primary 또는 fallback 한쪽만 |
| GET /api/orders/{order_ref} | opaque ref + 일치하는 Idempotency-Key → OrderResponse | Phase2 합성 보유 증명; primary는 gateway token도 필수. 다른 key는404. 실제 사용자 세션·장기 enumeration 방어는 후속 범위 |
| GET /admin/runs/{run_id} | none → state+hashes+gate | authenticated operator |
| POST /admin/incidents/simulate | DevFaultRequest → {scenario,fault_active} | Phase3 operator token, fixed primary readiness fault/clear 전달. IncidentSignal은 이후 detector가 threshold로 생성하며 shell/process 인자 없음 |
| POST /admin/runs | confirmed incident_id → run_id | 중복 incident는 기존 run, 외부 URL 입력 금지 |
| POST /admin/runs/{run_id}/generate | expected_revision → accepted job_id | bounded LLM job; 중복 job 금지 |
| POST /admin/runs/{run_id}/approve-activation | ApprovalRequest → run state | 운영자+CSRF, 검증 hash binding |
| POST /admin/runs/{run_id}/failback/prepare | expected_revision → prep job_id | 운영자+CSRF, freeze와 동기화 시작, 주문 중단 명시 |
| POST /admin/runs/{run_id}/sync/retry | expected_revision → job_id | frozen run만, create-only sync |
| POST /admin/runs/{run_id}/approve-failback | ApprovalRequest → state | exact report+HWM binding, 원본 쓰기 개방 |
| GET /admin/runs/{run_id}/events | none → 첫100개 server audit row | Phase3 operator token. cursor/pagination·전체 export 미구현. 입력 EventEnvelope와 저장 audit 표현을 구분 |
| GET /admin/runs/{run_id}/evaluation | none → EvaluationReport | 미측정은 null, run mode 표시 |
| POST /internal/reconcile/orders (primary) | SyncBatch → event별 receipts/errors | sync 전용 capability·run/epoch·fence NONE, token은 LLM/worker에 없음 |
| POST /internal/orders/resolve-intents (primary) | expected epoch + journal key/digest list → IntentResolution[] | controller 전용 read-only, NONE fence+drain 이후; ABSENT 주문 자동생성 금지 |
| POST /internal/admission (gateway) | expected_revision,epoch,mode → {mode,epoch,revision,drained} | Phase2 controller token, PRIMARY/NONE만. revision CAS, matching fence·미해결 intent·drain guard; FALLBACK 금지 |
| POST /internal/workflow/commands (gateway) | WorkflowCommand → persisted typed result | controller 전용, CAS+command dedup+state/audit 원자성; 직접 DB mutation 대체 |
| GET /internal/admission | none → {mode,epoch,revision,drained} | Phase3 controller token, 현재 admission 관찰 |
| GET /internal/workflow/active | none → run|null | Phase3 controller token, unfinished run 한 개. 복수 상태는 차단 |
| GET /internal/runs/{run_id} | none → persisted run | Phase3 controller token, state/revision/binding 관찰 |
| GET /internal/runs/{run_id}/events | none → 첫100개 server audit row | Phase3 controller token, seq 순서. pagination 미구현 |
| POST /internal/dev/fault (primary) | DevFaultRequest → {scenario,fault_active} | 명시적 dev flag+별도 fault token일 때만 route 존재. DB/fence/admission 변경 없음 |
| GET /internal/runs/{run_id}/frozen-orders (gateway) | after_seq,limit≤50 → HWM-bound StoredOrder+outbox page | controller/sync 전용 read-only, frozen hash·실제 payload 검증 |
| POST /internal/runner/jobs (runner, 예정) | Phase5 VerifySelection(run/job/candidate IDs,source report hash) → bounded verification result | registry가 frozen/static-pass artifact·고정 image/command를 선택; Phase5 VERIFY만 허용, raw WorkerInvocation/image/path/mount/command 선택 입력 금지. SERVE는 Phase6 이후 별도 VERIFIED+active approval guard로 설계 |

controller fence는 HTTP가 아니라 전용 DB role+고정 parameterized statement이며 expected mode/epoch 조건의 CAS UPDATE와 행 lock으로 개방한다. PostgreSQL은 `127.0.0.1:5433:5432`만 publish하고 host controller DSN은 loopback5433, container primary DSN은 postgres:5432다. primary normal 내부 order API는 gateway 토큰과 epoch 필수이며 user-facing path 계약을 재사용하되 직접 port 접근을 인증으로 차단한다. 문서의 localhost는 네트워크 신뢰/인증을 대신하지 않는다. runner는 registry가 realpath/rehash한 후보 디렉터리 한 곳만 /candidate:ro로 bind하고 그 외 host mount는 금지한다.

## 10. 관측·평가 계약

`EventEnvelope`: schema_version,event_id,run_id|null,incident_id|null,event_type,actor(enum 역할),timestamp,boot_id,monotonic_ns:int,sequence,payload(이벤트별 typed object),prev_hash,event_hash. 자유로운 arbitrary payload는 core 전이 이벤트에 사용하지 않는다. 모델 응답/HTML을 로그에서 실행하지 않는다. monotonic 차이는 같은 boot_id 안에서만 계산하며 재시작을 가로지르는 시간은 wall clock 보정 여부와 함께 별도 표시한다.

`ModelCallRecord`: call_id,run_id,role,mode,provider_model_requested,provider_model_reported|null,prompt_version/hash,input_artifact_hashes,response_id|null,status(completed/refused/incomplete/error/timeout),attempt,input_tokens|null,output_tokens|null,cached_tokens|null,latency_ms,cost_usd|null,pricing_version|null,error_code|null. 키·raw secret·chain-of-thought는 기록하지 않는다. recorded call은 원래 생성 시각과 replay 시각을 별도로 남긴다.

`IncidentSignal`: incident_id,service,checks:[{probe,ok,status|null,latency_ms}],consecutive_failures,confirmed,detected_at.

`EvaluationReport`: run_id,mode,protocol_version,pack_id,condition,success:bool,failure_stage|null,timestamps/durations,feature_passed/required,generation_attempts,orders_committed,orders_client_acked|null,reconciliation_report_hash|null,security_fixture_results,model_call_ids,cost_usd|null,source_commit,machine_profile_hash. null은 미측정이며0과 다르다. 상세 지표와 반복 수는 [EVALUATION](EVALUATION.md).

### 로컬 포트 프로필

primary의 host port는 Compose `PRIMARY_HOST_PORT`로 선택하며 미설정 기본값8001이다. 이 PC에서는 Windows 제외 포트 범위 때문에18001을 사용한다. host bind는127.0.0.1, container port는8000으로 고정하며 HTTP path/DTO 계약은 동일하다. PG host5433/container5432는 유지한다. gateway는 loopback18000과 `PRIMARY_BASE_URL=http://127.0.0.1:18001`, Phase3 control은 loopback18002를 사용한다. 이후 runner는 예약된8003 대신 사용 가능한 포트 프로필을 명시한다.

## 11. Phase 1의 구체화·검증 범위

- 모든 wire property는 required이며 선택값도 명시적 null이다. JSON 입력은 `model_validate_json`으로 파싱하고 Python 입력은 UUID/datetime/enum의 실제 타입을 요구한다. ingress form의 omitted→null 변환은 이후 adapter 책임이다.
- 별칭·메모는 NFC, items는 product_id 순으로 정렬. 금액·수량·revision에 bool/문자열/float를 강제 변환하지 않는다. order_count_delta도 strict 정수0–1이다.
- artifact MIME은 text/markdown, text/plain, application/json, application/sql, image/png. manifest는 파일의 원시 bytes를 해시한다. dev fixture bundle_sha256은 해당 필드만 제외한 sorted compact UTF8 manifest hash다. `.gitattributes`의 LF를 유지해야 한다. Phase3 collector는 text-only 고정3개 파일의 path/link/hash/freshness를 검사하며 원문 quote의 의미 검증과 이미지 해석은 이후 단계다.
- TestRequest는 무효 주문 사례를 표현하도록 별도 TestOrderItem(-1000–1000), 빈/21개 items, 41자 별칭을 허용한다. 정상 주문 DTO는 기존1–20개/1–99개 한도를 유지한다. 동적 table_number의 공통 한도는1–999, time_window는 P0에서 같은 날의 증가 구간만 허용한다.
- ExpectedResponse의 field 이름은 명세의 동적 필드와 닫힌 공통 응답 필드(order_ref/idempotency_key/request_digest/total_amount_krw/status/replayed/product_id/name/price_krw/available/quantity)뿐이다. 각 feature의 정상 선언과 각 business rule의 정상·경계/거절 선언 coverage를 검사한다. 이 label 검사는 주문 입력의 의미적 정확성이나 rule별 단독 실패를 증명하지 않는다.
- shorthand hash 필드는 oracle_sha256/policy_sha256/prompt_sha256으로 구체화했다. ModelCallRecord.attempt는 후보 번호가 아니라 전체 API 요청 순번1–6이다. 후보 attempt는 GenerationManifest의1–2로 별도다.
- create_run은 confirmed IncidentSignal과 run_id=null만 수용한다. 실제 run ID는 서버가 발급해야 한다. confirmed 신호에는 readiness/catalog 두 probe와 연속 실패3회·실패 관찰이 필요하다.
- TransitionContext는 신뢰 코어가 관찰한 값의 내부 계약이다. WorkflowCommand의 TransitionPayload에는 guards를 넣지 못한다. 실제 인증·registry·hash의 진위를 확인하는 handler는 이후 단계의 의무다.
- RECOVERY_REQUIRED의 명시적 수동 복구만 허용한다: 무주문+재시도+fence/drain/evidence 확인 후 CONTEXT_READY; frozen snapshot+stable primary+동일 artifact+재시도 후 SYNCING; 무주문+재시도 후 ABORTED. 모두 gateway 닫힘이 필요하며 고객 쓰기로 바로 돌아가는 전이는 없다.
- EventEnvelope는 state_transition/incident/artifact/approval/failure/stage의 닫힌 payload union이다. 평가 문서의 planner_started 등 lifecycle 이름은 StageEventPayload.stage에 기록한다. 임의 dict·shell·자유 action은 허용하지 않는다.
- SQLite DDL은 audit의 boot_id/monotonic_ns/incident_id, approval의 verification/reconciliation hash/HWM, cross-binding composite FK를 포함한다. inflight_primary의 설명용 key는 idempotency_key 컬럼으로 구체화했다. Phase1 당시 runtime writer·PG role/fence lock은 없었고 이후 Phase2가 정상 주문 경로만 추가했다(아래 §12). fallback order/outbox writer·append-only DB 권한은 아직 없다.
- `validate_spec_against_bundle`은 hash/ID/catalog/unknown metadata만 검증한다. source quote의 의미가 참인지, 저장된 digest가 실제 payload와 일치하는지, 승인·보고서가 진짜인지까지 DTO가 보증하지 않는다.
- JSON Schema export는 Pydantic의 원본이다. provider별 Structured Outputs schema subset과 실제 모델 응답 호환성은 Phase4에서 별도 검증한다. host에서 생성 코드가 실행되는 경로는 없다.

## 12. Phase2 실행 계약과 남은 범위

- `apps.primary.app:create_app()`는 PRIMARY_* 세 설정이 모두 없으면 기존 health-only profile이다. 모두 명시하면 catalog/order/read API를 제공하며 부분 설정은 시작 실패다. `compose.phase2.yaml`을 기본 Compose에 더하는 것은 이 profile 선택이며 실제 schema 설치는 별도 bootstrap이다.
- primary catalog/order/read는 `Authorization: Bearer <gateway capability>` 필수, submit은 canonical UUID `Idempotency-Key`와 nonnegative BIGINT 범위 `X-Write-Epoch`도 필수다. API에 임의 SQL·URL·가격을 받지 않는다. `gateway_token`과 gateway의 `controller_token`은 서로 다른32자 이상 capability이며 이 로컬 실험용 토큰을 고객 신원으로 주장하지 않는다.
- gateway는 strict request를 파싱하고 원본 JSON 중복 key/NaN/Infinity를 거절한다. 주문 JSON body 상한128KiB, body read deadline5초다. primary도 같은 body 상한과 deadline을 적용한다. 일치하는 key가 없는 order 조회는422, 다른 key의 조회는404다.
- gateway는 OS file lock으로 단일 writer를 소유하고 SQLite WAL/synchronous=FULL/foreign_keys/busy_timeout을 검증한다. PENDING intent와 audit, 결과와 audit, admission CAS와 audit는 각각 같은 BEGIN IMMEDIATE transaction이다. SQLite와 PG 사이의 분산 transaction을 주장하지 않는다.
- start는 저장된 admission을 NONE으로 닫고 이전 PENDING을 UNKNOWN_COMMIT로 바꾼다. PRIMARY 개방은 matching fence/epoch, revision CAS, active/PENDING/UNKNOWN 부재를 요구한다. NONE은 닫힘 commit 뒤 bounded drain을 기다린다. 이후 controller는 close 응답의 실제 mode/epoch/revision/drained도 확인해야 한다.
- upstream 정상 응답은 status/replayed/key/request_digest binding을 검사한다. 확정되지 않은 timeout·transport/형식 오류·불명확한5xx는 UNKNOWN_COMMIT다. 같은 key/digest의 성공은 이전 UNKNOWN을 COMMITTED로 해소할 수 있지만 이후 실패 요청이 이전 UNKNOWN을 FAILED로 바꾸지는 않는다. read-only intent resolver와 failback 처리는 Phase7에 남는다.
- primary는 catalog version·상품 가용성·정수 가격을 검증하고 dev_a/dev_b의 원본 서비스 규칙을 적용한다. 가격/client ref/source를 받아 저장하지 않는다. 고정 함수가 PRIMARY+expected epoch를 확인하고 fence row lock을 commit까지 유지한 채 create-or-return을 수행한다. 재시도에서도 저장 payload를 실제로 검증한다.
- primary deep-readiness는 fence NONE에도200일 수 있다. gateway customer-readiness는 PRIMARY admission+같은 epoch fence+primary deep-readiness가 모두 필요하며 NONE이면503이다.
- S0/S1의 `evaluate_baseline`은 versioned deterministic validation component다. S0 고정 필드·S1 구조화 명세 규칙을 평가하지만 화면·활성화·storage·동기화나 연구 성능 결과를 제공하는 전체 baseline 서비스는 아니다. LLM 코드와 공유하거나 생성 결과인 것처럼 표시하지 않는다.
- 위는 Phase2의 정상 경로다. Phase3가 detector·evidence collector·workflow 일부를 추가했으며 LLM pipeline·generated worker·fallback 저장·복구 승인·sync/reconciliation은 아직 미구현이다. 최종 회귀·실제 DB/HTTP 검증 범위는 VERIFICATION이 기준이다.

## 13. Phase3 실행 계약과 한정된 권한

- `DevFaultRequest={scenario:readiness_failure|clear}`는 shared strict DTO다. 현재 공통 export는 모델 schema65개와 manifest/전이2개로67개이며 직접 수정하지 않는다. `PRIMARY_ENABLE_DEV_FAULTS`는 정확한 true/false만 수용하고 기본false다. true일 때 별도32자 이상 ASCII `PRIMARY_FAULT_TOKEN`과 명시적 primary runtime 설정이 필요하다. 이 token은 gateway/controller/operator token과 구분한다. 꺼져 있으면 primary fault route 자체가 없다.
- `DetectorObservation`은 signal|null, phase, primary_stable을 담는 내부 결과다. PrimaryProber는 고정 loopback destination, 인증 catalog, redirect/proxy 금지, response128KiB와 probe별 전체 deadline1초를 적용한다. readiness는 단순200만 보지 않고 phase2 primary의 ready body를, catalog는 wire schema와 재계산한 hash를 검증한다.
- detector 기본 interval2초/실패3회/회복3회다. 명시적 설정의 interval은2–60초, threshold는3–10회로 제한한다. primary_stable은 관찰 결과이며 DB fence나 admission을 변경할 권한이 없다.
- workflow는 create_run, append_event와 INCIDENT_CONFIRMED→CONTEXT_READY 또는 허용 상태→RECOVERY_REQUIRED의 한정된 transition만 구현한다. 다른 command/target은501이며 순수 상태표 전체가 handler로 구현된 것은 아니다. RECOVERY_REQUIRED의 수동 resume API도 이후 단계다.
- create는 admission NONE+drain, matching epoch, 한 active run을 요구하며 같은 incident는 기존 run을 반환한다. 같은 command ID+같은 canonical digest는 저장한 원래 결과를 반환하고, 다른 digest는409다. 원래 command 결과는 현재 상태 snapshot이 아니므로 재시작 후에는 현재 run/revision도 다시 조회한다.
- transition은 gateway가 실제 admission/drain, PG fence NONE+run epoch, registry의 run/incident/hash/원문 bytes를 확인한다. caller가 guards나 검증 bool을 wire payload에 넣을 수 없으며, hash만 맞는 선언으로 전이하지 않는다. state revision CAS·command result·audit는 같은 SQLite transaction이다.
- audit의 actor/time/sequence/event ID/boot/hash는 gateway가 부여하며 EventEnvelope 입력에 적힌 값을 권위로 쓰지 않는다. 현재 events 응답은 SQL audit row의 seq/type 및 parsed payload 표현이다. 첫100개만 seq 순으로 반환하고 cursor/pagination이 없어 전체 audit export가 아니다. 전체 chain 검증에는 global admission/boot 이벤트도 포함한 DB 기록이 필요하다.
- gateway는 unfinished run이 있으면 PRIMARY 개방을 차단한다. gateway restart는 해당 run을 RECOVERY_REQUIRED로 바꾸고, 이미 이 상태면 revision/history를 보존한다. control startup도 admission close/drain과 unfinished run 표시를 먼저 끝낸다. 실패한 준비를 성공 startup으로 처리하거나 primary를 자동 재개하지 않는다.
- monitor는 같은 pending incident를 최대3회 시도하고 성공/RECOVERY_REQUIRED 결과 또는 exhausted error를 보존한다. 외부 command 결과가 모호하면 재조회·dedup/CAS로 보수적으로 처리하며 다음 healthy probe만으로 오류를 지우거나 gate를 열지 않는다.
- collector는 source의 service.md/catalog.json/schema.sql와 manifest.json만 받는다. 빈 일반 파일 .gitkeep 하나는 source scaffold 예외이며 frozen registry에 복사하지 않는다. symlink/reparse/hardlink/특수 파일·extra path·변경 중인 bytes를 거절하고 declared raw hash/size/type/catalog version을 검사한다. 기본 freshness24시간, 미래 시각 허용 오차30초다. 시각은 비신뢰 metadata이며 진위/업무 정확성의 증명은 아니다.
- registry는 새 run UUID directory에 O_EXCL로 파일을 쓰고 manifest를 마지막에 게시한다. 같은 run을 덮어쓰지 않고 read 시 다시 hash·freshness·incident를 검증한다. Windows의 directory-open 제약 때문에 같은 OS 사용자/admin의 모든 경합에 대한 완전한 보안 경계는 보장하지 않는다.
- 실제 runtime source pack은 GET catalog의 상품/버전을 현재 채집 snapshot으로 기록하고 로컬 합성 문서 원문을 읽어 별도 tmp에 만든다. 기존 evidence/dev_a·dev_b를 수정하지 않으며 AI 출력으로 집계하지 않는다. Phase3 당시 LLM·generation·activation·fallback 주문·failback·sync는 없었으며 Phase4 추가 범위는 다음 절을 따른다.

## 14. Phase4 내부 소스 생성 job 계약

이 절은 ADR041–045의 로컬 소스 job 기준이다. 공통 wire DTO의 기계 원본은 기존 `packages/contracts/`를 유지하며, CLI 내부 job DTO의 원본은 `apps/control_plane/generation/types.py`다. gateway의 상태·주문·승인 API를 추가하거나 변경하지 않는다.

- `FrozenContext`: run UUID, 검증된 EvidenceBundle, CatalogSnapshot, 같은 검증 read에서 얻은 원문. `read_registered_bundle`은 metadata만 검증한 뒤 별도 path를 다시 여는 대신 검증에 사용한 바로 그 bytes를 반환한다.
- `RoleRequest`: role/model/run, prompt version·system, 명시적 input JSON, strict response schema, 허용 input artifact hash, role별 output cap. canonical request SHA가 실제 요청 내용과 schema/cap을 결합하며 ModelCallRecord.prompt_sha256에 기록된다. 전체 요청 내부 JSON은128KiB로 제한한다.
- `RoleReply`: completed/refused/incomplete/error/timeout, 원문 JSON 텍스트, provider ID/model, nullable usage, latency, 안전 오류 코드. 예외·인증 헤더·키·provider reasoning 원문을 기록하지 않는다.
- `RecordedExchange`: 원 RoleRequest+RoleReply+ModelCallRecord+기록 시각. nested JSON escaping을 고려해 저장/읽기 최대2MiB이며 별도 raw response text는1MiB 상한이다. 재생은 LIVE source의 exact request만 허용한다. 새 record는 RECORDED와 source_call_id/source_exchange_sha256를 연결하며 새 provider 호출로 집계하지 않는다. 실패 schema/grounding 교환도 유한 local validation code 예외로 보존·재검증한다.
- `CandidateDraft`: phase4-source-1, job/run/candidate IDs, attempt1–2, spec/catalog/output hash, exact7 ManifestFile, 실제 파일 metadata 기반 candidate SHA, model call ID, mode, created_at, verification_status=NOT_VERIFIED. runtime image digest가 없어 공통 GenerationManifest로 가장하지 않는다. 실제 bytes·tree·JSON/구문을 다시 확인한 뒤 draft를 마지막에 게시한다.
- `JobReport`: run/job/mode, GENERATED 또는 REJECTED, failure code, 시작·종료·600초 이내 deadline, bundle/spec/test/candidate hash와 source replay hash, 최대6 ModelCallRecord, nullable 실제 비용, NOT_VERIFIED. GENERATED는 생성 소스가 동결됐다는 의미이며 gateway GENERATED 상태·동적 테스트 통과·활성화 가능 상태가 아니다.

Planner/Test Author/Generator는 각각 최대2요청이며 성공 경로3호출이다. field/rule·실제 quote/locator와 TestPlan coverage를 검증한다. blocking unknown과 검출된 필수 규칙 충돌은 동일 job에서 자동 재선택하지 않는다. Generator에는 독립 test/oracle의 내용과 hash를 넣지 않는다. LIVE의 명시적 가격·정확한 모델 ID·비용 예약은 계정 청구 hard cap의 증명이 아니다. 구현 사용법과 미검증 경계는 [Phase4 Guide](PHASE_4_GUIDE.md)를 따른다.

### 무료 로컬 backend 추가

2026-11-20부터 LIVE는 원격 API와 로컬 실제 추론을 모두 표현한다. 내부 `InferenceProvenance`는 backend=ollama_local, 고정 endpoint_origin=http://127.0.0.1:11434, runtime_version, model_digest, settings_sha256, provider_fee_policy=no_provider_fee를 갖는다. `RoleReply.inference_provenance`와 `JobReport.inference_provenance`에 신뢰 adapter가 채우며 RecordedExchange SHA에도 결합된다. 공통 wire schema/export67개를 변경한 것은 아니다.

신뢰된 OllamaAdapter instance만 local provider fee 0을 적용한다. cloud LIVE에는 기존 가격·usage·키 정책이 유지된다. local은 nullable response ID/cache usage를 허용하고 실제 측정된 input/output만 기록한다. local의 cost_usd=0, pricing_version=local-provider-fee-zero-v1은 외부 토큰 청구가 없다는 뜻이며 전력·하드웨어 비용을 포함하지 않는다. 호출·시간·token/byte cap, model exact match·weights digest pinning은 유지한다. local RECORDED도 원 LIVE mode·request/record/reply binding·출처·0원 정책을 재검증하고 원 계측을 보존한다.

무료 adapter의 지원 runtime은0.40.16이다. 다른 버전은 `OLLAMA_UNSUPPORTED_RUNTIME`으로 차단한다. 요청에 `truncate=false`와 `shift=false`를 명시하여 문맥이 넘칠 때 입력을 몰래 잘라 성공시키지 않는다. 문맥8192, 출력 최대6000, batch128, GPU layers99를 요청한다. launcher는 FA=1·KV=q8_0·단일 모델/병렬1을 고정하며, 실제 GPU 적재·처리 속도는 별도 관찰한다. 이전 선택 tag는 `qwen3:4b-instruct-2507-q4_K_M`이며 helper/launcher의 model 기본값으로 남아 있다. 선호 시험 대상은 명시적으로 지정하는 `qwen3.5:4b-q4_K_M`이고 설치 manifest SHA256은 `d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04`다. manifest와 모든 layer의 전체 SHA 설치 검증을 마쳤으며 2026-11-23의 설치 준비 기록 당시에는 새 모델/P10 실제 시험을 아직 실행하지 않았다. 이후 실제 실행 결과는 [검증 기록](VERIFICATION.md)에 별도로 보존한다. 새 job은 실제 관측한 digest를 고정한다. 최초 `qwen3:4b` Thinking2507 및 이후 실패 표본은 별도 이력으로 보존한다.

후속7B 시험 tag는 `qwen2.5-coder:7b-instruct-q3_K_M`, manifest SHA256은 `bb739a02927ef1dd238b0fa05813c8fe1d87cc793abdfaa30349cf7265135ecf`다. 설치된 모든 layer의 검증과 실제 generation 결과는 구분한다. 재현 launcher의 `pull --model`은 승인된 세 tag/pin만 선택하고 관리 runtime의 공식 CLI 호출 뒤 manifest/cache blob의 size·전체 SHA 및 경로/link 안전성을 확인한 뒤에만 다운로드 완료를 기록한다. 기본 model은 이전 Instruct이며 pull은 추론 호출이 아니다. 새 공개 pull 경로의 실제 실행 검증 여부도 별도 관찰로 남긴다.

2026-11-21 실측 후 local의 요청별 기한은 최대240초로 조정했다. `JobLimits`의 기계 상한은240이지만 신뢰된 OllamaAdapter 이외의 pipeline은120초를 넘는 설정을 거절한다. OpenAI의 기본90/최대120초는 바꾸지 않았다. 어느 backend든 전체600초·6호출·역할별2시도는 유지하며 매 요청 기한은 남은 전체 시간보다 작거나 같다. 실제 local 실행 중 105.672/89.156초의 Planner 응답을 관찰했고 긴 독립 테스트·코드 출력도 수용할 수 있도록 한 유한 자원 설정이다.

Planner decoder는 Pydantic의 교차 필드 제약도 일반 `anyOf` 구조로 표현한다. rule kind별 target/활성 parameter, field name별 value_type을 제약하며 업무 규칙 종류·값·적용 필드는 여전히 LLM이 증거에서 선택한다. 원문과 함께 one-based numbered_lines를 제공하되 원문 bytes와 실제 인용 검증은 유지한다. decoder 보강은 출력 사후 수정이나 A/B 정답 주입이 아니며 wire DTO/export를 변경하지 않는다.

### 로컬 실험에서 확인한 계약 보완

- 새 생성 job의 TestPlan은 최대8사례다. wire DTO의 최대100사례는 변하지 않는다. 모든 feature의 positive, 모든 business rule의 positive/negative coverage가 필요하다. 입력 없는 조회의 허구적 negative label을 요구하지 않는다. 현재 단일-action·빈 fixture에서 catalog_get은200, 알려진 page는200/미지 page404, order_get은404, 새 order_submit은201 또는422다. 성공에 error_code를 붙이거나 실패에 오류를 생략하는 기대값을 차단한다.
- TestCase의 action별 page_id/request null 관계도 decoder에 노출한다. field_policy와 coverage_targets는 frozen spec에서 기계적으로 계산한 공개 요약이며 독립 테스트나 oracle가 아니다. Generator에는 authored TestPlan이 전달되지 않는다.
- 현재 `validate_spec`는 lexical quote 검사와 field identity/exclusion 검사를 모두 적용한다. `No table number`를 인용하며 table_number를 복구 필드로 선언하거나 pickup_time을 allergy_memo 문장에 연결하면 차단한다. 부정·필수 여부의 단순 영문 패턴만 지원하며, 일반 의미 검증이나 임의 언어 지원으로 과장하지 않는다.
- v9 field_evidence_candidates는 실제 원문의 제한된 검색 결과다. 후보 literal은 artifact/locator/quote를 함께 결합하고 원문·bundle hash를 바꾸지 않는다. 검색 결과의 상태·값을 host가 업무 규칙으로 해석하지 않는다.
- render_page 입력 order는 null이다. 생성 confirmation은 일반 안내를 담당하고, commit된 실제 receipt는 Phase6의 trusted gateway가 생성 HTML 밖에 별도로 표시할 계획이다. 현재 worker/receipt 표시가 구현됐다는 의미는 아니다.

### 선택적 compact-local-v1 transport (ADR058–062)

`apps/control_plane/generation/compact.py`는 `make_request(base: RoleRequest, *, prompt_version=...)`와 `parse_output(text, canonical, request)`를 제공한다. profile은 `compact-local-v1`, 현재 기본은 P14 `phase4-v14-requirement-status`다. `ABI_PROMPT_VERSION`은 P13 `phase4-v13-platform-abi`, `TESTS_PROMPT_VERSION`은 P12 `phase4-v12-compact-tests`, `PREVIOUS_PROMPT_VERSION`은 P11 `phase4-v11-exact-refs`, `LEGACY_PROMPT_VERSION`은 P10 `phase4-v10-compact-transport`이며 `SUPPORTED_PROMPT_VERSIONS`는 이 다섯 version만 허용한다. 기존 P9 원문·catalog·RAG 후보·spec 입력과 input artifact hash를 유지한다. 일반 CLI·`GenerationPipeline`의 기본은 `canonical`이며 `scripts/generate_local.py`만 compact profile을 기본으로 명시 전달한다. 과거 request/hash의 의미와 P10–P13 지시문·schema 재구성을 바꾸지 않는다.

| 역할 | raw 출력 | canonical 변환 |
|---|---|---|
| Planner | `fields`: 세 field별 status(required/optional/excluded/not_evidenced), evidence_refs, nullable max_length; `features`: 네 feature별 supported/evidence_refs; `constraints`: nullable min_total(value/refs), max_quantity(value/refs), pickup_window(time_start/time_end/refs); `unknowns` | 모델의 긍정 field 상태를 고정 P0 타입의 OrderField로 변환하고 required 상태에서 같은 인용의 required-field 규칙 생성. 모델 constraint 값은 그대로 사용. exact request의 run/bundle/catalog identity와 포함된 참조의 source ID 합집합만 host가 부착 |
| Generator P10–P13 | 정확히7개 허용 경로가 key인 `files` 객체와 모델이 선언한 implemented/unresolved requirement IDs | 파일 내용을 바꾸지 않고 경로/content 목록으로 포장하고 exact request의 run/spec identity 부착 |
| Generator P14 | 같은 files 객체와 모든 frozen feature/rule ID를 key로 하는 requirement_status(implemented 또는 unresolved) | 모델이 선언한 state만 기존 구현/미해결 배열로 변환. 누락/미지 key는 거절하고 기본 implemented를 채우지 않음 |
| Test Author P10/P11 | 기존 canonical `TestPlan` | 기존 schema·지시문과 해당 version 그대로 재검증 |
| Test Author P12–P14 | catalog/cart/confirmation의 ExpectedResponse; valid_order의 request/expected; frozen rule ID를 key로 하는 rule_rejections의 request/expected | 공개 framework의 case ID/action/page/requirement tag와 exact request identity만 부착. request와 expected는 모델 선언을 검증해 그대로 canonical TestPlan에 복사 |

Planner/Generator의 raw 객체는 모든 고정 key가 필수이고 extra field를 금지한다. 필드 인용은 P9의 실제 candidate literal 묶음을 그대로 결합하며 feature·constraint 인용에도 허용 evidence ID를 적용한다. raw JSON 중복 key·잘못된 상태/타입·범위·허용 외 경로를 거절한다. 지원되지 않는 core feature 선언은 `BLOCKING_UNKNOWN`이다. role/canonical type/prompt version 또는 request identity/hash가 맞지 않으면 `COMPACT_PROFILE_MISMATCH`로 차단한다.

P11 Planner의 일반 `EvidenceRef` schema는 최대64개의 exact artifact/locator/quote 객체를 `anyOf`로 결합한다. 입력의 `untrusted_evidence.content`를 bundle의 path·bytes·SHA와 확인한 뒤 원래 artifact/줄 순서로 비어 있지 않은 줄을 검색한다. 긴 줄의 quote는 원문의 첫240 codepoint이며 해당 locator 줄의 정확한 부분 문자열이다. normalized catalog 객체를 인용 원본으로 쓰지 않고 입력 JSON도 바꾸지 않는다. 기존 field별 candidate literal은 더 좁은 제약으로 그대로 유지한다. parser도 P11의 일반 인용이 같은 literal 후보 중 하나인지 검사하며 불일치는 `EVIDENCE_QUOTE_MISMATCH`다. 원문 결합은 의미적 entailment나 업무 값의 정확성을 증명하지 않는다.

P10 요청의 지시문 파일·기존 schema·입력은 보존한다. P11은 Planner system 지시에만 짧은 문구를 추가했고 P12는 그 Planner 본문과 schema를 그대로 사용한다. 모든 역할의 prompt version으로 실행을 구분하며 과거 녹화는 원 version을 명시해 재구성한다. 후보가64개로 제한돼도 나머지 원문 artifact의 무결성 확인을 생략하지 않으며 전체 요청128KiB를 넘으면 거절한다. 이는 요청 문맥을 자르는 fallback이 아니다.

P12 Test Author는 정확히 네 framework slot과 rule별 한 거절 slot을 반환한다. canonical case ID는 `compact_catalog`, `compact_cart`, `compact_confirmation`, `compact_valid_order`, frozen rule 순서의 `compact_rule_01` 등이다. catalog는 catalog_get/catalog_view, cart는 page_get(index)/cart, confirmation은 page_get(confirmation)/order_confirmation, valid_order는 order_submit/[order_submit와 모든 rule ID], 각 거절은 order_submit/[해당 rule ID]로 포장한다. 모델은 각 주문의 상품·수량·별칭·동적 값 및 expected를 계속 작성하며 host는 업무 입력이나 기대값을 고치지 않는다. `4+rule 수>8`이면 `TEST_PLAN_JOB_CASE_LIMIT`이며 wire TestPlan 최대100사례를 줄이는 계약 변경은 아니다.

native expected 제약은 UI200/error null/delta0, 유효 주문201/error null/delta1, rule 거절422/BUSINESS_RULE_VIOLATION/delta0/contains_field_names[]다. parser도 같은 값을 확인해 다르면 거절하고, 반환된 expected 객체를 대체하지 않는다. raw key 누락·미지 rule ID·중복 JSON key·추가 metadata는 거절하며 frozen spec의 disabled field는 null로 제한한다. raw request는 기존 TestRequest의 타입·범위·정규화 계약을 사용한다.

이 framework가 붙인 requirement tag와 Phase4 coverage 검사는 **선언된 coverage**다. 정상 주문이 모든 규칙을 만족하거나 거절 주문이 해당 rule만 위반하는지 실행·증명하는 검사는 아니다. 실제 P12 A에서 이와 다른 모델 입력·기대값을 확인했으므로 원문을 보존하고 알려진 결함을 Phase5 검증 통과로 표시하지 않는다. Spec+Catalog에 따른 의미 사전검사는 Phase5 고정 harness의 검토 사항이며 아직 구현된 gate가 아니다. 별도 core/security/human oracle 검사와 source/test context 감사를 대체하지 않는다.

P13은 response schema나 input JSON을 바꾸지 않고 Planner/Generator system 지시에 기존 플랫폼 ABI만 추가한다. core items는 product_id/quantity이며 host가 가격·idempotency·영속성·DB mapping을 소유하므로 전용 SQL item table을 요구하지 않는다. 명시적 excluded/비필수 필드 및 금지된 payment/contact의 부재는 그 자체로 blocking unknown이 아니지만 실제 필수 업무 미확정·충돌은 계속 차단한다. pickup_window는 pickup_time이 enabled이고 명시적 start/end 근거가 있을 때만 모델이 선언하도록 지시한다. compiler가 이 값을 대신 추론하지 않는다.

Generator 추가 지시는 catalog.products에서 product_id를 찾아 정수 quantity와 price_krw를 계산하고, 항상 존재하는 nullable dynamic key의 존재 여부가 아닌 값을 검사하며, ValidationIssue code의 기존 `^[A-Z][A-Z0-9_]{0,63}$`를 지키도록 한다. 모든 render_page의 order는 null이고 context는 기존 catalog/products/order/fields/errors/title/message allowlist를 유지한다. P12/P13 Test Author 지시문·schema·compiler는 동일하다. 이 공개 ABI 재명시는 입력/출력 보정, 권한 확대, 실행 검증 통과가 아니다.

P14의 requirement_status는 모든 frozen feature/rule key가 required인 닫힌 객체다. 모델은 각 값을 implemented/unresolved 중에서 선언해야 하며 compiler는 spec 순서로 두 canonical 배열에 나눈다. key 누락·추가·잘못된 state는 `INVALID_OUTPUT_SCHEMA`이고 unresolved를 자동 승격하지 않는다. 전부 unresolved이면 `UNRESOLVED_REQUIREMENTS`로 중단하며 부분 unresolved도 기존 생성 검증에서 차단한다. exact7 파일 내용과 원시 RoleReply는 바꾸지 않는다. 이 구조는 완전한 선언을 요구할 뿐 실제 구현·행동 coverage를 증명하지 않는다.

P14 system 지시는 기존 WorkerRequest/CanonicalOrderRequest/CatalogSnapshot/RouteResult 모양을 공개 타입 선언으로 재명시한다. order.items와 catalog.products는 list이고 동적 값은 order.fields에 있다. WorkerRequest에 없는 fields/required_fields/rule_ids를 읽지 않으며 필요한 field metadata는 frozen spec에서 생성 소스가 선언한다. accepted는 errors가 비었을 때만 true다. 이는 업무 입력 예시·완성 코드·private oracle가 아니며 P9 PUBLIC_RUNTIME·input JSON·wire DTO를 바꾸지 않는다. P10–P13 Generator는 원 배열 형식과 지시문을 그대로 재구성한다.

`excluded`는 적어도 한 인용이 필요하며 자체 인용의 해당 field가 명시적으로 required/optional이면 `FIELD_REQUIRED_EVIDENCE_MISMATCH`다. 빈 excluded 인용 또는 검색 후보/인용이 있는 `not_evidenced`는 `FIELD_EVIDENCE_MISMATCH`다. 포함된 필드의 기존 quote/exclusion/필수 여부 검사도 독립적으로 적용한다. 이 검사는 제한된 P0 영문 문구의 모순을 거절할 뿐, field 상태·업무 값·생성 코드를 host가 추론하거나 고치지 않는다.

원시 `RoleReply.content_utf8`와 `RecordedExchange`는 수정하지 않는다. 컴파일한 `RecoverySpec`/`TestPlan`/`GenerationOutput`은 별도 canonical artifact로 검증·해시한다. 생성 content 문자열은 UTF-8 bytes와 CRLF를 보존하며 host import/exec를 하지 않는다. wire DTO/export67개, 파일별64KiB·후보256KiB, 역할/전체 호출·기한 한도, 최대8 authored cases와 선언 coverage, source/test 격리 및 NOT_VERIFIED 상태를 유지한다.

compact는 신뢰된 Ollama LIVE, 명시적 FAKE 회귀, 검증 가능한 RECORDED에만 허용한다. P10–P14 녹화 source는 local LIVE provenance와 지원 runtime0.40.16 및 request/record/reply 결합을 검증하며 성공 raw 출력도 해당 version의 compiler로 재검증한다. 과거 canonical 응답을 compact로 재해석하거나 다른 run/profile/version으로 rebind하지 않는다. 새 profile과 가중치의 준비·오프라인 검사 통과는 실제 A/B 생성 gate·Phase4 완료·배포 승인이 아니다.

### 고정 생성 ABI 데이터 scaffold

Phase4의 `apps/generated_runtime/contracts.py`는 실행 코드가 아닌 데이터 계약이다. `GeneratedMapping`은 schema_version, fields, required_fields, rule_ids, pages(index/checkout/confirmation)를 갖고 명세와의 정확한 집합 일치를 요구한다. `RouteResult`는 template_id와 제한된 JSON context(catalog/products/order/fields/errors/title/message, 전체64KiB 이내)만 허용한다. 실제 import·호출·렌더링은 Phase5 격리 worker 구현 후 가능하다.

Generator의 routes.handle은 전체 WorkerRequest dict에서 page_id·catalog를 읽고 RouteResult를 반환한다. validation.validate_order는 order·catalog를 받고 accepted/errors만 반환한다. 화면 form은 POST /checkout, quantity__<product_id>, customer_alias와 명세의 동적 필드명을 사용한다. ID·가격·영속성은 trusted host가 소유한다. Test Author에는 같은 공개 HTTP 상태/오류 계약을 별도로 제공하며 독립 TestPlan 자체를 Generator에 전달하지 않는다. 기계 정의는 prompts.PUBLIC_RUNTIME/PUBLIC_DSL 및 runtime 데이터 DTO다.
