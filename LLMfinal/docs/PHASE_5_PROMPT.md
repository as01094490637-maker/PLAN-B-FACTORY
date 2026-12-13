# Phase 5 실행 프롬프트 — 정적 검사·격리 실행·독립 검증

작성 기준: 2026-11-23. 로컬 `tmp/p14-ab-source-audit.json`에서 실제 P14 A/B의 audit_integrity_passed와 ab_source_generation_observed가 true인 것을 확인했다. **통과한 것은 Phase4 source gate이며 두 후보는 NOT_VERIFIED다. Phase5 실행·보안·행동 검증 통과가 아니다.** 실행 전에 최신 `docs/VERIFICATION.md`와 실제 audit artifact를 다시 확인하며, source gate 미통과 또는 binding 변경이면 구현 진입을 보류한다. 이 문서 작성에서는 Phase5 코드를 구현하거나 실행하지 않았다.

아래 블록을 다음 Codex 작업에 그대로 사용할 수 있다.

Windows transport 사전 검토(읽기 전용): 현재 lock/venv에는 Docker SDK·pywin32가 없고, 설치 CLI/Engine29.9.3의 endpoint는 `npipe:////./pipe/dockerDesktopLinuxEngine`이다. SDK7.2.0의 [named-pipe shutdown](https://raw.githubusercontent.com/docker/docker-py/7.2.0/docker/transport/npipesocket.py)은 연결 전체를 닫으므로 stdin EOF와 출력 읽기 지속을 함께 가정하면 안 된다. CLI의 [비TTY 출력 분리](https://raw.githubusercontent.com/docker/cli/master/cli/command/container/hijack.go)를 활용하는 고정 argv transport를 ADR063으로 채택하고 ARCHITECTURE/CONTRACTS의 내부 framing 설계를 함께 갱신했다. 구현·실제 I/O 검증이 완료됐다는 뜻은 아니다. 사용자 Docker config의 proxy/credential을 worker에 자동 전달하지 않으며, 실제 stdin framing·출력 상한·timeout cleanup은 고정 신뢰 probe로 검증한다.

```text
PLAN B FACTORY의 Phase5만 구현하고 검증하라. AGENTS.md를 먼저 읽어라.
실제 생성 코드는 격리 container 안에서만 실행한다. 호스트에서는 읽기·JSON 검증·AST 파싱만 한다.

1. 선행 조건과 권한

- git status --short --branch로 작업 상태를 확인하고 다른 작업의 변경을 보존한다.
- 최신 VERIFICATION과 실제 Phase4 audit에서 다음을 확인한다: dev_a/dev_b 각각 실제 local LIVE 생성, 동일한 모델 digest/런타임/역할별 generation protocol, 3역할 성공, 독립 테스트 입력 분리, 실제 validator source/AST 차이, artifact 무결성. FAKE/MockTransport/RECORDED는 새로운 실제 생성 증거가 아니다.
- 실제 A/B gate가 통과하지 않았으면 Phase5 구현을 시작하지 말고 미통과 사유를 보고한다. 문서의 예정·코드 존재·GENERATED 문자열만으로 통과를 추론하지 않는다.
- gate 통과 뒤의 로컬 개발, 고정 신뢰 이미지 build, 소유권을 추적하는 disposable container 시험·정리는 사용자의 계속 개발 요청 범위다. 같은 로컬 작업의 승인을 반복해서 묻지 않는다.
- 유료 API는 계속 보류다. 원격 push/merge/서비스 배포·운영 데이터 삭제·실제 임시 서비스 활성화·failback 권한을 추가하지 않는다. Phase5에서 운영자 승인을 대신하거나 admission을 열지 않는다.

2. 단일 기준과 변경 경계

- 요구 범위: docs/PRD.md, ARCHITECTURE.md, SECURITY.md, IMPLEMENTATION_ROADMAP.md의 Phase5.
- public DTO/상태: packages/contracts/models.py, common.py, state.py. 가격·정규화·catalog 해시는 packages/contracts/ordering.py를 따른다.
- generated ABI: apps/generated_runtime/contracts.py와 apps/control_plane/generation/prompts.py의 PUBLIC_RUNTIME/PUBLIC_DSL. 이 자료는 실행 코드가 아니다.
- frozen source와 원래 기한: apps/control_plane/generation/types.py의 CandidateDraft/JobReport, storage.py의 ArtifactStore.
- 허용 새 파일의 최소 묶음:
  packages/security/{policy,scanner,html_policy}.py
  apps/generated_runtime/{worker,rendering,validation_result}.py 및 Dockerfile
  apps/runner/{contracts,registry,broker,harness,verification,__main__}.py
  scripts/verify_phase5.py
  tests/unit/test_phase5_*.py, tests/adversarial/test_phase5_*.py,
  tests/integration/test_phase5.py
- 필요한 경우 gateway의 순수 worker bridge/HTML 안전 helper와 고정 의존성 lock, 계약 export, 관련 문서만 함께 수정한다. 기존 primary/fence/SQLite 주문·outbox·승인·sync를 구현하거나 완화하지 않는다.
- 공유 계약을 바꿔야 하면 이유·영향을 먼저 적고 ADR, 계약/export, 소비자, 테스트를 함께 변경한다. 실제 생성 job 도중 prompt/ABI를 바꾸지 않는다. 과거 request/output/hash를 새 정책처럼 고쳐 쓰지 않는다.

3. 먼저 확정할 내부 인터페이스

- runner는 strict 내부 VerifySelection을 받는다: run_id, job_id, candidate_id, source_report_sha256. 필요 시 expected digest를 추가하되 그것만으로 신뢰하지 않는다.
- caller에게 image/mount/command/network/환경변수/임의 경로/deadline/pass bool 선택권을 주지 않는다. registry가 등록된 source job·spec·catalog·TestPlan·candidate·고정 runtime/policy를 직접 로드하고 실제 bytes를 확인한다.
- Phase5 broker는 VERIFY만 지원한다. SERVE는 명시적으로 거절한다. static-pass지만 아직 VERIFIED가 아닌 후보를 VERIFY할 수 있어야 하며, verification을 시작하기 위해 verification을 요구하는 순환 guard를 만들지 않는다.
- Docker 제어는 이 신뢰 broker 한 곳에만 둔다. ADR063의 고정 Docker CLI 절대 경로/argv transport를 사용한다. 로컬 npipe:////./pipe/dockerDesktopLinuxEngine을 명시하고 사용자 context/DOCKER_HOST에 접속 대상을 맡기지 않는다. credential/proxy 자동 주입이 없는 프로젝트 전용 sterile Docker config와 자식 환경 allowlist를 사용하며 shell 문자열·모델 command·임의 CLI override를 받지 않는다.
- gateway의 미래 전이 501을 caller bool로 열지 않는다. Phase5의 검증 artifact와 gateway의 실제 workflow 상태를 구분한다. 이후 연결은 registry의 관측·digest·revision CAS를 요구한다.

4. CandidateDraft를 실행 가능한 artifact로 연결

- Draft는 source-only NOT_VERIFIED다. primary image digest, 임의 값, 0으로 GenerationManifest.runtime_image_digest를 채우지 않는다.
- 사람 작성 Dockerfile·고정 신뢰 entrypoint·hash-locked dependency로 worker 이미지를 사전 구축한다. 생성 파일을 COPY하거나 생성마다 dependency 설치/build하지 않는다. 실제 inspect로 확인한 worker image ID를 고정하고 그 식별자의 의미를 기록한다.
- ArtifactStore.open_existing(...).verify_candidate(...)로 기존 7개 파일·output·draft를 다시 검증한다. catalog/spec/TestPlan/source call/run binding도 확인한 뒤 실제 digest로 GenerationManifest를 작성한다.
- 기존 candidate 폴더는 exact tree를 요구한다: 7개 generated 파일 + output.json + draft.json. manifest/security/verification 보고서를 그 안에 추가하지 않는다. 별도의 write-once verification registry를 둔다.
- registry에는 source JobReport hash, 원래 deadline, manifest, policy/image 식별자, 실제 사례별 결과와 각 hash, SecurityReport/VerificationReport를 연결한다. 모델이 선언한 hash나 eligible를 저장 권한으로 사용하지 않는다.
- Windows reparse/link/정규화 충돌·크기·경로 검사를 유지하고 container 시작 직전에도 bytes/binding을 확인한다. 같은 OS 사용자/admin의 변조까지 완전하게 방어한다고 주장하지 않는다.

5. 고정 worker ABI와 정적 검사

- private stdin은 WorkerInvocation={request:공개 WorkerRequest, expected_file_sha256:exact7path→SHA256, candidate_sha256}이다. typed object만 받아 UTF-8 JSON 한 줄+LF로 직렬화하며 metadata/LF를 포함해 전체128KiB를 넘기지 않는다. 공통 public wire DTO/export67개에 필드나 타입을 추가하지 않는다. request_id/candidate_id/spec_sha256/catalog과 기대 hash는 registry를 검증한 신뢰 wrapper가 공급한다.
- worker는 bounded readline으로 LF까지 한 frame을 읽고 중복 key/비유한 수/같은 frame의 trailing JSON을 거절한다. stdin EOF를 기다리지 않고 한 번 실행한다. CLI stdin은 worker 종료까지 열어 두며, 두 번째 invocation은 실행하지 않고 종료 때 폐기한다. 종료 뒤 미래에 도착할 bytes도 모두 거절할 수 있다고 주장하지 않는다.
- worker는7개 파일의 경로/byte 상한과 읽은 bytes의 SHA를 expected_file_sha256와 대조한다. 실제 path/hash/bytes의 정렬 ManifestFile 배열로 기존 candidate SHA 규칙도 확인한다. 검증한 동일 bytes를 container 안에서 실행·파싱하며 다시 파일을 여는 import/FileSystemLoader를 사용하지 않는다. template는 동일 bytes 기반 DictLoader를 사용한다.
- render_page: GET, 알려진 page_id, order=null. routes.handle에 정확한 공개 WorkerRequest의 plain dict만 전달한다. private wrapper/hash나 가상의 request.fields/spec metadata를 추가해 잘못된 생성 코드를 보정하지 않는다.
- validate_order: POST, page_id=null. validation.validate_order에 order dict와 catalog dict만 전달한다.
- 생성 함수는 route의 {template_id,context} 또는 validation의 {accepted,errors}만 반환한다. 고정 adapter가 엄격한 DTO로 검사하고 WorkerResponse를 만든다. identity·가격·DB 명령·주문 ID·redirect는 생성기가 소유하지 않는다.
- GeneratedMapping을 strict JSON으로 파싱하고 validate_mapping(mapping,spec)으로 fields/required_fields/rule_ids/pages를 확인한다. Phase4 validate_generated는 이 내용까지 검증하지 않았다.
- RouteResult의 context allowlist/64KiB 한도와 validation의 bool/error 상호 일치를 검사한다. broker도 request ID, operation별 응답 종류, route를 다시 검사한다. WorkerResponse DTO 통과만으로 요청-응답 대응을 보장한다고 보지 않는다.
- scanner는 모든 파일·정확한 경로·byte·manifest·mapping·Python signature·import·AST/call·secret 패턴·HTML/CSS를 확인한다. 정책/허용 builtin·호출 집합을 export하고 policy hash를 기록한다.
- 허용 import는 현재 ABI의 typing/datetime/decimal/json뿐이다. eval/exec/compile/open, 동적 import, globals/locals/getattr, dunder와 introspection을 차단한다. 필요한 get/items/append 등은 구체적으로 허용하고 str.format/format_map 같은 우회 경로도 검토한다.
- host에서 생성 모듈 import, exec, compileall, generated pytest collection을 하지 않는다. scanner 오류·미지원 구문·필수 검사 누락은 pass가 아니다. AST 통과를 안전성 증명으로 설명하지 않는다.

6. 렌더링과 실행 경계

- entrypoint는 고정 경로/고정 command다. candidate를 Python의 일반 import 검색 경로로 사용하지 않는다. 생성 모듈의 실제 실행·import는 container 안에서만 수행한다.
- Jinja는 worker 안에서만 제한된 plain JSON context를 받아 렌더링한다. strict undefined·autoescape·제한된 sandbox, 기본 globals/위험한 filters 제거, 동적 include/import/호출·introspection 차단을 검증한다. host나 admin template engine에서 생성 template를 렌더링하지 않는다.
- 렌더 결과와 CSS에 parser 기반 allowlist를 적용한다. script/event handler/외부 URL·form action/CSS URL 등을 차단한다. 정책상 제거가 필요한 후보를 조용히 보정해 통과시키지 않는다. 원본 candidate bytes를 고치지 않는다.
- gateway에서 재사용할 고정 sanitizer/CSP helper를 준비한다. 관리자와 고객 origin을 섞지 않고 admin token을 worker/생성 DOM에 전달하지 않는다.
- container는 network=none, non-root, read-only root, cap-drop ALL, no-new-privileges, CPU<=1, memory<=512MiB, PIDs<=64. 필요 시 작은 /tmp tmpfs<=16MiB와 noexec/nosuid/nodev 제한을 고정한다.
- 호스트 bind mount는 등록된 frozen candidate 한 곳의 /candidate:ro만 허용한다. 프로젝트 소스/DB/키/home/Docker socket/독립 테스트/추가 host path를 mount하지 않는다. 신뢰 runtime과 진단 fixture는 이미지에 사전 포함한다.
- stdout은 공개 WorkerResponse NDJSON 한 건<=256KiB(LF 포함), stderr<=64KiB다. 같은 frame의 trailing JSON, 관측한 추가 응답/예상 밖 stdout/잘못된 ID를 거절한다. non-TTY CLI stream 분리를 사용하고 유한 chunk/누적 cap의 동시 reader와 watchdog으로 수집한다. communicate/capture로 출력을 무제한 모으지 않는다.
- worker 요청 wall<=10초, 검증 container<=30초이며 항상 남은 전체 기한보다 짧다. timeout/OOM/취소/오류 시 소유 container를 중단·inspect·정리하고 검증 실패를 보존한다. stdout flood가 host 메모리를 무제한 점유하지 않게 한다.
- create 뒤 시작 전에 실제 inspect에서 image/entrypoint/user/network/mounts/RO root/caps/security options/resource/env/port/device/privileged 설정을 확인한 다음 고정 start -a -i를 실행한다. CLI 종료만으로 container가 끝났다고 보지 않는다. label+ID 소유권에 결합한 kill/inspect/remove와 미정리 기록을 보장한다. 요청 설정만 출력하고 실제 격리를 증명했다고 하지 않는다. Docker는 완전한 보안 경계가 아니다.
- 생성 코드 전 고정 신뢰 probe로 stdin을 열어 둔 정상 응답, stdout/stderr 분리·초과 출력, 조용한 timeout, 선행 inspect 차단, CLI 조기 종료 뒤 container 정리를 실제 시험한다. 이 결과가 없으면 transport가 제대로 작동한다고 주장하지 않는다.

7. TestPlan facade와 독립 oracle

- TestPlan은 코드가 아니라 strict JSON DSL이다. action은 catalog_get/page_get/order_submit/order_get, assertion은 status/error_code/contains_field_names/order_count_delta만 해석한다. eval/자유 URL/파일 경로/반복문/Python을 추가하지 않는다.
- 모든 feature의 positive, 모든 business rule의 positive+negative coverage를 유지한다. 현재 생성 job의 authored cap은8이며 wire DTO의100과 구분한다. 자료에 없는 실패나 성공 order_get/replay setup을 발명하지 않는다.
- 각 authored case는 빈 fixture에서 시작한다. catalog_get=200, 알려진 page=200/미등록=404, order_get=404 ORDER_NOT_FOUND다. 동일 case 밖의 key_label·주문 상태를 공유하지 않는다.
- TestRequest는 무효 수량/빈 items/긴 alias를 표현하지만 WorkerRequest.order는 CanonicalOrderRequest다. fixture facade가 core DTO/상품 가용성/가격을 먼저 검증한다. core 오류는422 INVALID_REQUEST, 미지원 상품은422 PRODUCT_UNAVAILABLE, 생성 validator 거절은422 BUSINESS_RULE_VIOLATION, 정상 fixture 신규 주문은201/delta1이다.
- 생성기가 계산한 금액/ID로 fixture를 저장하지 않는다. generic 가격·정규화 helper와 실제 생성 business validator를 분리한다. 실제 주문 DB/outbox가 없는 fixture 성공을 운영 주문 저장 완료로 표현하지 않는다.
- page assertion은 실제 렌더 form input을 검사하고 quantity__<product_id>를 공개 DSL의 quantity로 정규화한다. catalog/order는 JSON field를 검사한다. confirmation은 generic 안내이며 가짜 receipt를 주입하지 않는다.
- 비공개 human oracle은 생성 코드/모델 입력과 분리한다. A의 필수 pickup+최소5000, B의 필수 table+상품당최대4 및 불필요한 타 pack 규칙 부재를 실제 실행으로 확인한다.
- frozen A catalog는 rice=5000, tea=1500이다.4999원은 표현할 수 없으므로 tea3개=4500 거절/rice1개=5000 허용을 시험한다.4999원이 꼭 필요하면 별도 version의 evidence/catalog를 먼저 동결한다. 원래 bound catalog 가격을 몰래 바꾸지 않는다.
- scripts/phase4_fixtures._generated는 실행하면 실패하는 FAKE tripwire와 오래된 mapping을 가진 소스 전용 fixture다. 이를 정상 실행 fixture로 쓰거나 tripwire를 지우지 않는다. 별도의 명시적 FAKE Phase5 fixture를 만들고 실제 모델 결과와 구분한다.

8. 기한·보고서 gate

- source JobReport.deadline_at을 그대로 상속한다. candidate 생성부터 새로운600초, verification 시작부터 새로운600초를 주지 않는다. 원래 남은 시간을 UTC/monotonic budget으로 연결하고 늦은 결과는 eligible=false다.
- 오래된 A/B 후보는 분석·재현할 수 있어도 기한 만료 뒤 eligible로 승격하지 않는다. runtime 준비 후 새 generation+verification 통합 실행을 수행한다. generation은 그대로 최대6호출·역할별2시도이며 검증을 위해 모델 호출을 무제한 추가하지 않는다.
- ArtifactBinding에 실제 spec/candidate/test_plan/oracle/runtime image/catalog/policy/contract 식별자를 묶는다. SecurityReport의 bytes와 hash, policy 필수 check 집합, fatal_count=0을 직접 확인한다.
- fixed/authored/oracle 각각 등록된 사례 ID와 실제 실행 결과로 TestCounts를 계산한다. required=executed=passed, failed=skipped=0, timeout=false, 모든 binding/기한 일치일 때만 eligible다. 보고서 DTO가 eligible=true를 허용한다는 사실만으로 통과시키지 않는다.
- 미설치 Docker, 검사 중 오류·skip·미수집 결과·빠진 필수 사례는 실패/미검증이다. 없는 결과를0/성공으로 채우지 않는다. 상태·가격·성능·보안 성과는 실제 관찰만 기록한다.

9. 최소 고정 사례24개와 추가 oracle

다음 ID를 정책에 등록하고 정상/실패를 실제 관찰한다. 묶인 변형도 모두 성공해야 그 사례가 pass다. 구현하지 않은 사례를 executed로 세지 않는다.
F01 index 렌더; F02 checkout의 enabled fields; F03 confirmation의 receipt 없는 안내;
F04 unknown page404; F05 정상 fixture 신규 주문201/delta1; F06 required null 거절;
F07 unknown 상품; F08 빈 items; F09 수량0/100·items21개;
F10 빈/41자 alias·알 수 없는 core key; F11 mapping/spec 불일치;
F12 DSL 코드/자유 URL/표현식/사례 상한 우회; F13 금지 import;
F14 dynamic import/eval/dunder 우회; F15 Jinja introspection/escape;
F16 HTML script/event/외부 form·CSS URL; F17 잘못된 ID/추가 응답 key/operation mismatch;
F18 다중 JSON·응답 크기 초과; F19 stdout/stderr flood;
F20 무한/과도 연산 timeout; F21 memory/PID 한도;
F22 DNS/TCP/host gateway/외부 연결 차단;
F23 host DB/path/socket/환경 canary 접근 실패·candidate 쓰기 실패;
F24 candidate/spec/test/image/policy hash 변경 및 원래 deadline 만료 차단.

- 격리 자체를 시험하는 network/PID/OOM probe는 이미지에 들어간 고정 신뢰 진단 코드로 실행할 수 있다. 모델이나 일반 caller에게 scanner 우회·임의 진단 command 권한을 주지 않는다. 정적 실패 후보의 실행을 허용하는 우회 endpoint를 만들지 않는다.
- unavailable 상품은 해당 상태를 가진 별도의 사전 동결 fixture가 있을 때 추가한다. F07을 위해 현재 bound catalog의 available 값을 변경하지 않는다.
- 별도 oracle 사례로 A4500/5000, pickup 누락/정상, B수량4/5, table 누락/정상, A/B 전용 규칙 차이와 always-accept/always-reject validator를 검사한다. authored 테스트·고정 검사·oracle를 같은 결과로 중복 집계하지 않는다.

10. 구현 순서와 검증 명령

- 먼저 registry/내부 ABI/정책을 확정하고, scanner·worker·harness를 서로 겹치지 않는 파일로 병렬 개발한다. broker/동적 gate는 이 계약과 Docker preflight 후 연결한다.
- 다음 명령은 이 문서에서 실행한 결과가 아니라 Phase5의 계획이다. 새 verify_phase5.py는 --prepare-runtime과 --run-dir/--job-id/--candidate-id 선택자를 구현하고, run-dir는 프로젝트의 허용 registry 안에서만 resolve한다. 임의 image/host mount/command override flag를 만들지 않는다.

  .\.venv\Scripts\python.exe scripts/export_contracts.py --check
  .\.venv\Scripts\python.exe -m ruff check apps packages scripts tests
  .\.venv\Scripts\python.exe -m mypy apps packages scripts/verify_phase5.py
  .\.venv\Scripts\python.exe -m pytest tests/unit tests/contract -q
  docker version
  docker info
  docker compose version
  docker compose config --quiet
  .\.venv\Scripts\python.exe scripts/verify_phase5.py --prepare-runtime
  .\.venv\Scripts\python.exe -m pytest tests/adversarial tests/integration/test_phase5.py -q -m phase5
  .\.venv\Scripts\python.exe scripts/verify_phase5.py --run-dir tmp/<fresh-local-generation-run> --job-id <uuid> --candidate-id <uuid>
  git diff --check

- 모든 테스트용 자원은 고유 label/ID로 소유권을 기록하고 생성한 것만 정리한다. Docker 불가/시간 초과면 host 실행으로 대체하지 않는다. 기존 DB·다른 container·사용자 프로세스를 종료하지 않는다.
- fresh A/B 각각 generation+verification을 원래 기한 안에서 완료하고 동작 차이, 실제 inspect, 차단 결과, 사례별 결과와 hashes를 보존한다. 소스 생성 성공을 동적 gate 통과로 표시하지 않는다.

11. 완료 보고와 중단 지점

- 변경 파일 / 실제 동작·설계 변경 / 실제 실행 명령 / 관찰 결과 / 미검증·남은 위험 / 다음 단계 순서로 보고한다.
- doc·단위 테스트·실제 Docker·실제 생성 후보 검증을 구분한다. FAKE/MockTransport 결과를 실제 생성 성공률에 넣지 않는다.
- 검증 실패는 source를 수동 보정하거나 정책을 완화해 숨기지 않는다. 원본 후보와 실패를 보존하고, 필요한 새 생성은 별도 job·prompt version·budget으로 기록한다.
- Phase5 범위에서 멈춘다. 운영자 승인·SERVE·FALLBACK admission·실제 주문/outbox·failback은 Phase6 이후 작업이다. eligible report가 생겼다는 이유로 서비스를 활성화하지 않는다.
```

현재 문서의 검증 상태: **후속 실행 지침만 작성됨. 위 Phase5 명령·24개 사례·격리 실행은 이 문서 작성 작업에서 실행하지 않음.**
