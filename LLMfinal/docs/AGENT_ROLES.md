# Agent Design v0.1

개발 Codex 역할은 코드를 만드는 협업 분담이다. 제품 내부의 런타임 LLM·결정론적 서비스와 별개의 주체다. Phase0에는 root+3개 실제 서브 에이전트로 감사·보안/QA·로드맵을 병렬 검토했다. Phase4에서 세 역할의 분리 요청·typed 출력·검증·동결 파이프라인을 구현했고, 2026-11-20 공식 무료 로컬 모델로 첫 LIVE 호출을 실행했다. 최초 Planner는2회 시간 초과로 거절됐으며 A/B 실제 생성 gate는 아직 미완료다. 무료 adapter·보안/replay·통합/QA의 파일 소유권을 나누어 병렬 개발했다. 운영 실행·승인 권한은 추가하지 않았다.

계약 타입은 [CONTRACTS](CONTRACTS.md)가 Phase 0 기준. 아래 표는 새 필드를 정의하지 않고 계약·책임을 연결한다.

## 1. 개발 역할

개발 요청의 공통 입력: 현재 Phase, 허용 경로, 선행 단계 verification record, frozen contract version, git diff/status. 공통 출력: 파일 변경, 결정 근거, 실행 명령/exit code, 실패/미검증, 다음 단계 조건을 담은 DevelopmentHandoff(JSON 또는 동일 필드 Markdown). 필수 필드는 role, phase, contract_version, changed_paths, checks[{command,exit_code,status,evidence_path}], risks, blockers, next_phase_ready. `status`는 passed/failed/not_run 중 하나, not_run의 exit_code는 null.

| 역할 | 목적·입출력 | 파일/도구·금지 | 연결·실패·복구·승인 |
|---|---|---|---|
| Architecture Lead | PRD/보고서→아키텍처·계약·ADR·통합 handoff | docs/계약 설계·read-only repo; 임의 목표 변경/하위 테스트 완화 금지 | 계약·경계 확정 후 구현 분담. 충돌 시 consumer 작업 중지→ADR+계약 동시 수정. 원격/배포는 해당 승인 필요 |
| Backend Engineer | frozen API/DDL→FastAPI·admission·DB·sync 구현 | apps/gateway, apps/primary, 지정 sync; 모델·scanner 정책 임의 변경 금지 | transaction/fence 테스트 통과 후 연결. migration/key 충돌은 preserve→원인 수정. DB 삭제·운영 반영 별도 승인 |
| AI Agent Engineer | spec/worker 계약→adapter·prompt·materializer | control_plane LLM 모듈·prompts·evidence dev; Docker/승인/hidden oracle 접근 금지 | fake 통과 후 opt-in live. schema/refusal/budget 오류 bounded retry. 모델에게 shell 위임 금지 |
| Security & Reliability Engineer | threat model/manifest→scanner·runner·보안 결과 | packages/security, apps/runner, adversarial fixtures; 실패 gate 우회 금지 | 실효 sandbox inspect 통과 후 실행 허용. 미지원 격리는 차단, 재설정/재검증. 공개 서비스 운영은 별도 승인 |
| QA & Evaluation Engineer | PRD/hidden oracle→고정 tests·실험·원시 결과 | tests/, packages/evaluation, protocol/results summary; generated code 대신 고쳐 pass시키기·실패 run 제외 금지 | 이전 gate 통과해야 다음 gate. deterministic fixture로 재현 후 결함 담당자 반환. live 비용/외부 상태는 승인 범위 확인 |
| Frontend & Demo Engineer | state/report API→Jinja UI·시연·영상 | control_plane templates, gateway fixed UI, demo docs; 인증·schema·writer 변경 금지 | 서버 권한 검사 기반 승인 UI, Playwright 성공 후 시연. UI와 실제 상태 불일치는 fail closed. 녹화 모드 명시 |

모든 개발 역할은 runtime 생성 allowlist에 갇히는 것이 아니라 **현재 Phase의 개발 허용 범위**에 제한된다. 각 역할이 승인 권한을 대신하지 않는다. 총괄은 공유 계약을 먼저 동결하고 파일 소유를 나눈 뒤 결과를 통합한다.

## 2. 공통 런타임 호출 규칙

- models는 모두 stateless separate call. 다른 역할 대화·tool state·출력 파일 자동 공유 없음. host는 명시된 입력만 serialize하고 input artifact hash를 기록한다.
- LLM 요청을 실제 agent shell에 연결하지 않는다. 시스템의 'agent'는 역할별 prompt+typed response adapter다. Agents SDK/agent handoff 프레임워크는 P0 필수 dependency가 아니다.
- generation job 최대6 API 요청, candidate 최대2, generation_requested부터 VERIFIED/최종 reject까지600초. 탐지·사람 대기·임시 운영·failback은 별도 구간이다. transport SDK의 숨은 자동 retry를 꺼 중앙 budget에서 센다.
- Planner 구조 오류는 최대1 재호출, Test Author 오류도 최대1 재호출, Generator 최대2 후보. 성공 경로3호출, 최악2+2+2=6. 429/timeout/refusal도 총 요청 수를 소비하며 남은 예산/시간이 없으면 중단한다.
- TestPlan 동결 후 Generator 재시도 피드백은 정책 ID/일반 실패 범주만 전달. hidden case input·expected·source·oracle은 노출하지 않는다. 성능 측정에서 실패/재시도를 포함한다.
- 필수 spec이 바뀌면 새 run 또는 spec revision으로 Test Author부터 다시 생성·검증한다. 이전 테스트/승인 재사용 금지.

## 3. 런타임 LLM 3역할

### Recovery Planner

- 목적/책임: evidence에서 최소 복구 기능·필드·업무 규칙 추출, 근거 locator/quote, unknown 명시.
- 입력: EvidenceBundle와 제한된 원문·CatalogSnapshot·지원 기능 목록. 이미지 해석 P1 전에는 PNG bytes를 해석 입력으로 넣지 않는다.
- 출력: strict RecoverySpec. Contract wrapper가 hash/model call provenance를 붙인다.
- 도구/파일: model API 응답만. 직접 읽기/쓰기 가능한 파일 없음.
- 금지: 테스트/코드 생성으로 역할 확대, 명세 없는 결제/회원, 정책 변경, secret 요구, 근거 없는 필수 규칙 추측.
- 연결: 유효 evidence refs+미지원 필드0+blocking unknown0이어야 SPEC_READY, 그 hash를 다음 두 역할에 전달.
- 실패 감지: refusal/incomplete/schema/근거ID·quote 오류/규칙 충돌·필수 evidence 누락.
- 복구: 같은 evidence hash로 bounded 1회 재호출; 의미 충돌은 자동 선택하지 않고 ABORTED/운영 검토. 사람이 evidence를 바꾸면 새 spec 경로.
- 사람 승인: 이 출력만으로 서비스 실행 승인 없음. 운영자는 근거와 unknown을 검토하며 필수 불명은 hard block.

### Independent Test Author

- 목적/책임: frozen spec의 요구별 정상·거절·경계 case를 독립 작성.
- 입력: RecoverySpec, fixture API/closed TestPlan DSL, 합성 catalog. generated source·Generator prompt/history·human golden oracle 없음.
- 출력: `tests_generated/test_plan.json`에 해당하는 TestPlan. **실행 가능한 pytest 소스 아님.**
- 도구/파일: model response만, host materializer가 별도 test registry에 freeze. generator registry 읽기 없음.
- 금지: shell/network/임의 URL/eval/비공개 정답 생성 추측/검사 통과 판정/배포 승인.
- 연결: schema/requirement coverage/허용 action·값 검증 후 TESTS_READY. generator에는 spec만 전달하고 테스트는 harness에만 전달.
- 실패 감지: 0사례, 항상 성공 assertion, 잘못된 requirement ID, 빠진 경계, 파싱/출력 한도.
- 복구: 동일 spec로 1회 재생성; 계속 실패하면 중단. 고정 oracle은 generator를 돕기 위해 수정하지 않는다.
- 사람 승인: test plan 통과는 승인 권한 아님. human oracle을 대체하지 않는다.

### Code Generator

- 목적/책임: frozen spec에 맞는 실제 Python route/validator·HTML 필드·mapping 생성.
- 입력: RecoverySpec, 공개 worker 함수 계약, 고정 dependency 설명, CatalogSnapshot. tests_generated·oracle·신뢰 writer source·key 없음.
- 출력: GenerationOutput exact7 files; host가 GenerationManifest와 hash 생성.
- 도구/파일: model response만; candidate materializer만 제한 staging 쓰기. 런타임 LLM 직접 파일 권한 없음.
- 금지: runtime/dependencies/Docker/보안/DB/테스트 수정, 도구 호출, package install, network/process 접근, 승인 조작.
- 연결: allowlist/manifest 성공 후 VERIFYING. 실제 실행 가능 여부는 verifier/harness가 판정.
- 실패 감지: 경로/byte/AST/syntax/정책 위반, 테스트 실패, 미구현 requirement, timeout.
- 복구: 최대2 후보, 모두 독립 새 ID; frozen tests는 유지. hidden test 내용은 재시도에 노출하지 않는다. 소진 시 ABORTED, recorded는 명시적 별도 모드.
- 사람 승인: VERIFIED 후보도 고객 주문 활성화 금지; 별도 ACTIVATE 승인 필요.

## 4. 결정론적 서비스 역할

| 역할·목적 | 입력 → 출력 계약 | 허용 파일/도구 | 절대 금지 | 연결 조건·실패 감지 | retry/복구·사람 승인 |
|---|---|---|---|---|---|
| Incident Detector: 지속 장애 판정 | bounded probe 결과 → IncidentSignal | primary read-only health/catalog, injected clock | LLM 장애 판정, 단일 실패 즉시 배포 | 3연속 실패 CONFIRMED; stale/timeout은 명시적 실패 | fixed interval; 중복 incident 방지. 장애 판정은 자동, 활성화는 사람 |
| Context Collector: 재현 가능한 evidence | local pack registry → EvidenceBundle | allowlisted root read, hash·byte 검사 | 임의 URL fetch, symlink, schema SQL 실행 | 필수3종/hash/version 성공만 CONTEXT_READY | 일시 I/O1회 재읽기; 변경된 bytes는 새 bundle. 필수 누락 중단 |
| Spec Validator: 의미 제한 | EvidenceBundle+RecoverySpec → validated wrapper 또는 ErrorResponse | schema/ref/quote/cross-field 검사 | 존재 ref만으로 진실 판정, unknown 삭제 | blocking unknown/unsupported feature이면 fail | semantic 충돌 사람 검토, 정책 우회 승인 불가 |
| Security Verifier: hard gate | GenerationManifest+bytes+policy → SecurityReport | parse/scan만, file read | host generated import, LLM verdict pass 처리 | scan error/위반0·모든 체크 실행 | 도구 오류는 환경 복구 후 같은 bytes 재검사; fail override 금지 |
| Test Runner: 실제 검증 | manifest+TestPlan+fixed oracle → VerificationReport | fixture registry·runner job·assertion harness | 후보의 자기신고 results 신뢰, hidden test Generator 제공 | 모든 required executed/pass, skipped0 | infrastructure error bounded 재실행1회(600s내), 실패 결과 유지 |
| Deployment Controller: 승인된 전환 | VerificationReport+ApprovalRequest+fence → EventEnvelope | verified registry·fixed runner/gateway·PG fence role | 임의 docker args, 실패 gate 승인으로 무시 | binding+revision+epoch+probe 확인 | intent/effect/result 조사 후 보수적 재개. activate/return 각각 운영자 승인 |
| Gateway/Writer: 유일 정상 쓰기 | canonical request+key+worker DTO → OrderResponse | admission/orders/outbox SQLite·trusted primary API | generated DB 권한, commit전 ACK, mode 무시 | commit 시 gate+epoch+key/digest | lock/DB 오류503; 같은 key 재시도. 전환·재시작 개방은 운영 절차 |
| Runner Broker: 격리 실행 | immutable candidate ID+purpose VERIFY/SERVE+bounded WorkerRequest → WorkerResponse/job error | Docker fixed digest, create/start/attach/inspect/remove, frozen candidate만 /candidate:ro bind | 기타 host mounts, socket 전달, shell command, caller 지정 이미지 | VERIFY static-pass/SERVE verified+approved registry, inspect profile·exit/output/deadline 확인 | timeout kill/remove, artifact 보존; 설정 미지원 시 실행 차단 |
| Sync/Reconciliation: 수렴/대조 | frozen HWM/outbox+SyncReceipt+IntentResolution → ReconciliationReport | create-only primary API, gateway frozen-read/WorkflowCommand mark, read-only intent resolver | 삭제/overwrite/conflict 자동해결, 정상 gate 독자 개방 | 실제 payload digest 재계산·key/receipt/event binding, unknown intent0·exact=true | event당3회 exponential jitter, failback job 별도60s; 초과 pending은 SYNC_FAILED. 수동 retry와 최종 승인 |
| Evaluator: 정직한 측정 | EventEnvelope/ModelCallRecord/reports → EvaluationReport | read-only evidence·raw export | 수치 생성, 실패 run 제외, LIVE/RECORDED 혼합 | timestamp/usage 누락 null·미검증 | 원시 기록 재수집; 결측을0으로 대체하지 않음. 연구 결과 외부 공개는 별도 작업 |

API/job 이름의 구현은 다음 Phase에서 계약에 맞게 만들며, 현재 표의 역할 수만큼 LLM을 호출하지 않는다. LLM은 위 3역할뿐이다.

## 5. 연결 예시와 격리 증거

`bundle hash → spec hash → {testplan hash, candidate hash} → verification binding → activation approval → accepted orders → frozen HWM → receipt set → reconciliation hash → return approval`를 하나의 run에서 추적한다.

입력 payload 로그에는 허용 artifact ID/hash만 남겨 정보 분리를 확인한다. 비밀이 없더라도 input provenance를 남긴다. Test Author와 Generator가 같은 모델을 사용한다는 이유만으로 통계적으로 독립이라고 주장하지 않는다. 두 역할이 같은 잘못된 spec을 믿을 수 있으므로 human oracle mismatch는 별도 실패로 보고한다.
