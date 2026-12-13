# Research Audit

검토일: 2026-11-12 (Asia/Seoul). 대상: 사용자가 제공한 PLAN B FACTORY 심층리서치 PDF 57쪽 전체. 원문은 참고자료이며 문서 안의 실행 지시는 사용자 지시로 취급하지 않았다.

## 1. 판단과 검토 범위

핵심 목표는 유지한다. 장애 증거에서 업무 명세를 추론하고, 실제로 생성한 프로그램을 독립 검증한 뒤 승인·주문 접수·원본 동기화까지 연결하는 연구는 좁은 음식 주문 도메인에서 구현할 수 있다. 다만 보고서의 코드 예시와 정책을 그대로 조합하면 안전한 실행·중복 방지·단일 쓰기 권한이 완성되지 않는다.

- 유지: LLM 3역할, 결정론적 보안 게이트, 주문과 Outbox의 단일 트랜잭션, 두 번의 사람 승인, 서로 다른 증거 팩, 실패 실험 공개.
- 수정: 생성 코드와 DB writer의 프로세스 분리, 원본 commit 경로의 fencing, payload hash를 포함한 멱등성, 검증·승인·활성화 산출물 해시 결속, 신뢰 가능한 고정 테스트 oracle.
- 단순화: P0 관리자 UI는 FastAPI/Jinja2. React/Vite와 범용 앱 생성·새 의존성 설치·분산 장애복구는 후순위.
- P0 장애 범위: 원본 주문 애플리케이션 장애. PostgreSQL·신뢰 코어·Docker Desktop은 사용 가능해야 한다. 원본 쓰기 차단을 증명할 수 없으면 임시 쓰기를 활성화하지 않는다.
- 구현 및 런타임 실험: 이번 감사에서 수행하지 않았다. 아래 테스트는 이후 단계의 검증 요구사항이며 통과 결과가 아니다.

분류: **확인된 불일치**는 보고서의 예제/서술끼리 맞지 않는 경우, **설계 누락**은 구현에 필요한 조건이 정의되지 않은 경우, **미검증 가정**은 현재 자료만으로 성능·효과를 입증하지 못한 경우다. 각 발견은 보안 취약점이 실제로 악용되었다는 주장이 아니다.

최종 구현의 단일 기준은 [CONTRACTS.md](CONTRACTS.md), [ARCHITECTURE.md](ARCHITECTURE.md), [SECURITY.md](SECURITY.md), [DECISIONS.md](DECISIONS.md)다. 이 파일은 원문에 대한 감사 기록이며 별도 API/상태 정의를 복제하지 않는다.

## 2. 발견 사항

### A01. 생성 route와 신뢰 runtime을 같은 프로세스에 두는 권한 문제

- 문제점: 고정 runtime이 DB를 소유한다는 설명만으로 생성 Python 코드의 DB 접근을 막을 수 없음 (p4-5, p29, p44). **설계 누락**.
- 발생 원인: 파일 수정 권한과 실행 중 메모리·모듈·객체 접근 권한을 동일하게 취급.
- 실제 영향: 검사를 통과한 악성/오작동 모듈이 writer·DB connection·환경변수에 접근할 가능성; 주문/Outbox/승인 경계 우회.
- 해결 대안: 제한 DSL 해석기 / 별도 무권한 프로세스 / microVM.
- 권장 해결책: 실제 생성 Python 업무·라우트 코드와 템플릿은 network-none worker에서 실행. 신뢰 gateway는 제한 JSON 결과만 받아 저장하며 worker에 DB·키·운영 객체를 전달하지 않음.
- 테스트 방법: 생성물의 DB 경로/환경변수/런타임 객체 접근 fixture, writer 직접 호출, 변조된 worker 응답을 모두 거부. 호스트에서 생성 모듈을 import하지 않는지 검사.
- 우선순위: **P0**.

### A02. network-none worker를 실제 웹 서비스에 연결하는 경로 미정의

- 문제점: 격리 테스트 정책은 있지만 검증 후 실제 요청을 어떻게 받을지 명확하지 않음 (p17, p31, p37, p46). **설계 누락**.
- 발생 원인: 테스트 컨테이너와 활성 서비스 컨테이너의 권한/통신 계약을 분리하지 않음.
- 실제 영향: 웹 서비스로 만들기 위해 임의로 네트워크/DB mount를 열면 검증 때의 보안 경계가 사라짐.
- 해결 대안: 별도 내부망 HTTP worker / stdin·stdout broker / 강한 격리 서비스.
- 권장 해결책: P0는 신뢰 broker가 Docker 표준 입출력으로 제한 JSON RPC를 전달. worker는 network none 유지; HTTP와 저장은 신뢰 gateway 소유. 이 선택은 소량 로컬 데모용이며 처리량은 실측해야 함. Docker none은 loopback만 제공하므로 일반적인 외부 HTTP 접근 경로로 사용할 수 없다. [Docker none 공식 문서](https://docs.docker.com/engine/network/drivers/none/).
- 테스트 방법: 실제 브라우저 주문 E2E와 동시에 worker 외부 접속·호스트 접속 차단 확인; 잘못된 RPC·초과 stdout·timeout은 fail closed.
- 우선순위: **P0**.

### A03. network-disabled build의 의존성 준비 누락

- 문제점: network-disabled build+test를 요구하지만 lockfile·사전 빌드 이미지·wheel 공급 경로가 없음 (p2, p17, p45). **설계 누락**.
- 발생 원인: Docker build의 다운로드와 생성 코드 실행을 하나의 작업으로 서술.
- 실제 영향: pip 설치가 필요한 이미지 빌드 실패 또는 보안을 위해 닫았던 네트워크 재개방.
- 해결 대안: 사전 고정 이미지 / 로컬 wheelhouse / 매번 온라인 설치.
- 권장 해결책: 신뢰 코드는 사전에 고정된 이미지를 준비하고 생성 시에는 의존성 설치·Dockerfile 실행을 허용하지 않음. build 네트워크 정책과 run 네트워크 정책은 각각 설정해야 한다. [Docker build 네트워크 옵션](https://docs.docker.com/reference/cli/docker/buildx/build/#network).
- 테스트 방법: 캐시 없는 PC 준비 절차 확인 후 네트워크를 끊고 recorded candidate 검증·실행; 미존재 이미지면 안전하게 중단.
- 우선순위: **P0**.

### A04. 원본 쓰기 fencing 없이 failback freeze만으로 split-brain 방지 불가

- 문제점: fallback freeze와 트래픽 복귀만 제시; 원본 재시작·직접 URL·이전 요청의 commit을 막지 않음 (p9, p29, p47). **설계 누락**.
- 발생 원인: 라우팅 상태를 저장소 쓰기 권한으로 간주.
- 실제 영향: 원본이 돌아온 순간 두 저장소가 동시에 주문을 승인할 수 있음.
- 해결 대안: 원본 완전 종료 증명 / DB fencing / 분산 lease와 fencing token.
- 권장 해결책: P0에서 PostgreSQL 가용성을 전제로 service_write_fence 행을 각 원본 주문 트랜잭션이 잠금·검사. controller가 NONE으로 전환하며 이전 트랜잭션 종료를 확인한 뒤 임시 쓰기 허용. 권한 차단 증명 실패 시 배포 중지.
- 테스트 방법: 원본 자동 재시작, 옛 URL 직접 POST, 장애 전 시작한 느린 트랜잭션, 원본 DB 차단을 각각 주입하여 동시 commit 0 확인.
- 우선순위: **P0**.

### A05. freeze 시점과 진행 중 주문 종료 기준 미정의

- 문제점: DRAINING 진입 이후 새 주문만 막아서는 이미 검증 중인 주문이 최종 snapshot 후 commit할 수 있음 (p9, p32, p47). **설계 누락**.
- 발생 원인: 상태 확인과 SQLite commit이 원자적이지 않음; 재시작 시 쓰기 모드 복원 규칙 없음.
- 실제 영향: reconciliation 뒤 새 주문 추가, 누락 또는 잘못된 exact=true.
- 해결 대안: 단일 writer lock / 트랜잭션 내 상태 gate / epoch 기반 writer.
- 권장 해결책: 단일 writer가 freeze와 주문 commit을 직렬화하고, freeze 완료 후 고정 snapshot을 생성. 상태·epoch를 영속화하며 재시작 시 불명확한 모드는 NONE.
- 테스트 방법: 승인과 주문을 동시에 실행, freeze 직전/직후 강제 종료, stale epoch 재전송, snapshot 이후 order count 불변 검증.
- 우선순위: **P0**.

### A06. 같은 idempotency key에 다른 주문이 들어오는 경우 미정의

- 문제점: UNIQUE key만 제시; 동일 key·다른 payload의 처리가 없음 (p8-9, p29, p47). **설계 누락**.
- 발생 원인: 멱등성을 단순 중복 INSERT 방지로 축소.
- 실제 영향: 사용자는 변경된 주문이 접수됐다고 오해하거나 기존 주문을 조용히 덮어씀.
- 해결 대안: key만 재사용 / canonical payload hash 비교 / 클라이언트 새 key 강제.
- 권장 해결책: 신뢰 core가 canonical payload SHA-256을 계산. 같은 key+같은 hash는 기존 결과 반환, 같은 key+다른 hash는 409. primary/임시/동기화에 같은 규칙 적용. PostgreSQL ON CONFLICT는 경합을 처리하는 수단이며 업무 충돌 정책을 대신 정하지 않는다. [PostgreSQL INSERT](https://www.postgresql.org/docs/current/sql-insert.html).
- 테스트 방법: 순차·동시 요청으로 같은 key/같은 payload와 같은 key/다른 payload를 각각 실행; 기존 row와 금액 불변 확인.
- 우선순위: **P0**.

### A07. 응답 유실과 전환 경계에서 주문 identity 보존 누락

- 문제점: 원본이 commit했지만 응답이 끊긴 주문을 임시 서비스에서 새 key로 다시 받는 경우 없음 (p8-9, p20, p47). **설계 누락**.
- 발생 원인: sync 재전송 중복만 보고 원본→임시 재시도까지 포함하지 않음.
- 실제 영향: 기술적으로 다른 key를 가진 동일 주문 2건; UNIQUE constraint로 탐지 불가.
- 해결 대안: 결제/주문 intent id 유지 / 전환 중 미확정 요청 차단 / 업무 의미 기반 중복 추정.
- 권장 해결책: 브라우저가 최초 제출 전에 만든 주문 intent/key를 재시도와 전환 후에도 보존. 기존 primary key와 같은 payload는 동일 주문으로 귀결; 불일치면 충돌로 중지. 새 key로 사용자가 새 주문을 내는 의미적 중복까지 완전 방지한다고 주장하지 않음.
- 테스트 방법: primary COMMIT 직후 응답 유실→fallback 재시도→sync; 최종 intent당 1건. key가 달라진 경우는 보장 범위 밖으로 기록.
- 우선순위: **P0**.

### A08. sync receipt와 order의 원자성·ACK 검사 부족

- 문제점: order와 receipt를 둘 다 만든다고 하지만 동일 primary 트랜잭션·응답 검증·충돌 처리가 구체적이지 않음 (p8, p16-17, p29). **설계 누락**.
- 발생 원인: 외부 API 성공과 영속 commit 완료를 구분하지 않음.
- 실제 영향: 응답 유실 후 중복 처리, receipt만 존재하거나 outbox를 너무 일찍 synced 처리.
- 해결 대안: 분산 트랜잭션 / 원자적 원본 트랜잭션+재시도 / 수동 CSV 반영.
- 권장 해결책: order와 receipt를 한 PostgreSQL 트랜잭션에서 commit; 송신자가 event/key/hash/원본 order identity를 검사한 뒤에만 outbox ACK 갱신. 전송은 at-least-once이고 최종 저장 효과의 멱등성을 목표로 함.
- 테스트 방법: 원본 commit 전/후 crash, 응답 drop, fallback ACK 전 crash, event id 재사용과 key 충돌. 반복 전송 후 row·receipt 대응 확인.
- 우선순위: **P0**.

### A09. 원본/임시 payload 매핑과 보존 의미 불명확

- 문제점: primary의 customer_alias·total_amount·external_ref와 fallback의 payload_json·order_ref 간 정규 매핑 없음 (p8-9, p15, p29). **설계 누락**.
- 발생 원인: 매핑 책임을 generated mapping.json과 신뢰 sync 중 어디에 두는지 확정하지 않음.
- 실제 영향: schema mismatch로 동기화 거부 또는 금액·원래 생성 시각의 변조.
- 해결 대안: 생성 mapping에 권한 위임 / canonical OrderEnvelope / DB dump 직접 복사.
- 권장 해결책: 공통 버전 OrderEnvelope와 고정 sync adapter 사용. 상품 snapshot/hash, 정수 KRW, server-calculated total, UTC 원래 created_at, imported_at 분리. 생성 mapping은 허용 필드 UI 매핑에만 사용.
- 테스트 방법: 필드 rename·추가·누락, 가격 snapshot 불일치, 시간대 변경, client 금액 조작을 주입해 거부 또는 명시적 충돌 확인.
- 우선순위: **P0**.

### A10. 증거 참조 계약 자체의 불일치

- 문제점: EvidenceBundle artifacts에 고유 id가 없는데 RecoverySpec은 evidence_ids를 참조; 모든 feature에 증거를 요구하지만 required_features는 문자열 배열 (p12-14). **확인된 불일치**.
- 발생 원인: 예제 JSON을 따로 작성하고 참조 무결성을 점검하지 않음.
- 실제 영향: 어떤 파일/구절이 어떤 규칙을 뒷받침하는지 검증 불가; 존재하지 않는 evidence id도 형식상 통과.
- 해결 대안: 파일 경로를 id로 사용 / artifact_id+locator / 별도 근거 DB.
- 권장 해결책: artifact_id, sha256, 타입, 크기, source locator를 manifest에 정의; feature/field/rule 모두 EvidenceRef 필수. unresolved·상충 근거는 명시하며 핵심 업무 규칙이 모호하면 중단.
- 테스트 방법: dangling id, 빈 참조, 잘못된 locator, 변조 hash, 없는 규칙을 추가한 명세를 거부.
- 우선순위: **P0**.

### A11. Structured Outputs용 JSON Schema와 로컬 검증의 차이

- 문제점: business_rules 항목에 additionalProperties:false가 없고, enum 필드의 허용값·문자열 길이·날짜 형식이 부족 (p13-14). API 성공을 의미적 정합성으로 볼 수 없음. **확인된 불일치/설계 누락**.
- 발생 원인: 일반 JSON Schema와 공급자의 strict schema subset, Python 도메인 validator를 한 계층으로 취급.
- 실제 영향: strict API schema 거부, 거절/출력 잘림 처리 누락, 참조만 그럴듯한 환각 규칙 채택.
- 해결 대안: JSON mode / 공급자 schema adapter+Pydantic validator / 수동 parse.
- 권장 해결책: strict object 정책을 모든 객체에 적용하고 optional은 nullable required 형태로 표현; refusal·incomplete·timeout을 별도 실패로 처리. 허용 keyword는 실제 선택 모델/API로 smoke 검증. uniqueItems 지원 여부는 이번 확인 문서만으로 단정하지 않고 로컬 validator에서 중복 검사. 공식 문서도 strict schema 제약과 refusal/incomplete 예외를 구분한다. [OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs).
- 테스트 방법: API schema smoke, refusal/incomplete recorded fixture, 추가 key·형식 위반·중복 rule id·근거 없는 명세 rejection.
- 우선순위: **P0**.

### A12. 독립 LLM 테스트가 충분한 oracle이라는 가정

- 문제점: Test Author와 Generator가 분리되어도 같은 잘못된 RecoverySpec을 받으면 함께 오류를 놓칠 수 있음 (p6, p10, p30, p44). **미검증 가정**.
- 발생 원인: 입력/호출 분리를 정답 독립성과 혼동.
- 실제 영향: 잘못된 규칙이 모든 생성 테스트를 통과; assert가 없는 테스트도 성공으로 기록.
- 해결 대안: 별도 모델 / human gold+고정 core tests / 생성 테스트만 사용.
- 권장 해결책: 코드 비공개·테스트 선행 봉인·분리된 context를 유지하되 고정 trusted harness와 evidence별 gold oracle을 함께 사용. Test Author 출력도 불신하며 테스트 개수·rule coverage·assert 존재·의도적 오답 mutant 탈락으로 평가.
- 테스트 방법: 항상 승인하는 validator, 최소금액 비교 반전, required 필드 제거 mutant를 모두 탈락시킴. Generator prompt·cache·retry 정보에 hidden test source가 없는지 검사.
- 우선순위: **P0**.

### A13. 생성 테스트 코드 자체가 실행 위험

- 문제점: tests_generated는 LLM 생성 Python인데 공격 표면·검사·실행 경계가 생성 앱만큼 구체적이지 않음 (p5, p10, p24, p44-45). **설계 누락**.
- 발생 원인: 테스트를 신뢰 코드로 취급.
- 실제 영향: test discovery/import 시 호스트 실행, 테스트가 보고서를 변조하거나 무조건 pass 반환.
- 해결 대안: 제한 TestSuite JSON / 격리된 Python tests / 임의 pytest 실행.
- 권장 해결책: P0는 구조화된 테스트 벡터를 Test Author가 생성하고 신뢰 harness가 실행. Python 테스트가 필요하면 별도 샌드박스에서 앱과 동일 보안 정책 적용. 최종 pass/fail은 신뢰 harness가 집계.
- 테스트 방법: 악성 test fixture, assertion 없는 suite, process 종료·output 위조 fixture를 거부. 개발자 pytest가 generation_workspace를 자동 수집하지 않음 확인.
- 우선순위: **P0**.

### A14. allowlist·검증·승인·실행 사이 TOCTOU 누락

- 문제점: 파일 경로 allowlist와 SHA 표시만 있으며 symlink·교체·승인 재사용의 결속 규칙이 없음 (p5-6, p15-16, p46). **설계 누락**.
- 발생 원인: 모델이 낸 manifest와 검증 시점 filesystem을 신뢰.
- 실제 영향: 검증한 candidate와 실행한 candidate가 달라짐; 오래된 승인으로 새 코드 실행.
- 해결 대안: content-addressed sealed artifact / live workspace mount / 수동 복사.
- 권장 해결책: 신뢰 writer가 경로·파일 수·확장자·크기를 검사하고 실제 bytes로 manifest/hash 계산. candidate, spec, test suite, image, policy, evidence hash를 묶어 봉인. 활성화 승인에는 이 digest·run·state_version·만료·nonce를 결속하고 재사용 금지. 복귀 승인은 인증된 준비 작업으로 freeze·drain·sync·대사를 마친 뒤 확정된 high-water mark와 reconciliation report hash에 결속.
- 테스트 방법: ../../, 절대경로, Windows drive/UNC, symlink, 중복 경로, 해시 검사 뒤 교체, stale approval·replay·동시 승인 거부.
- 우선순위: **P0**.

### A15. Compose의 공통 .env 주입과 바인딩 범위

- 문제점: primary와 orchestrator가 모두 같은 .env를 받으며 그 안에 OPENAI_API_KEY·ADMIN_TOKEN·DB URL이 있음. localhost 운영 서술과 8001:8000 등의 전체 인터페이스 바인딩이 맞지 않음 (p8, p36-37). **확인된 불일치**.
- 발생 원인: 편의상 전체 환경변수를 모든 서비스에 공유; host IP 생략.
- 실제 영향: primary 침해 시 불필요한 키 접근; 로컬 데모 관리 API가 LAN에 노출될 수 있음.
- 해결 대안: 서비스별 환경변수 allowlist / 공통 env_file / secrets manager.
- 권장 해결책: 생성·원본·관리·sync별 최소 env를 명시하고 모델 키는 LLM adapter에만 제공. 호스트 공개 포트는 127.0.0.1에 바인딩, 원본 직접 공개는 개발 전용 또는 제거. Compose 기본망은 서비스들이 상호 접근 가능하므로 '내부망'이라는 이름만으로 인증을 생략하지 않음. [Compose 네트워킹](https://docs.docker.com/compose/how-tos/networking/).
- 테스트 방법: 컨테이너 환경 inventory에서 dummy canary 분리 확인; docker inspect와 외부 인터페이스 접속 차단 확인.
- 우선순위: **P0**.

### A16. 컨테이너화된 orchestrator의 Docker 제어 경로 부재

- 문제점: orchestrator가 동적 candidate 컨테이너를 시작해야 하지만 Compose 예제에는 Docker CLI/socket/broker 경로가 없음 (p37, p46). **설계 누락**.
- 발생 원인: 고정 command template이라는 논리 정책만 정의하고 권한 전달 구조를 생략.
- 실제 영향: 실제 deploy 동작 불가; 급한 수정으로 Docker socket을 웹 프로세스에 마운트할 위험.
- 해결 대안: 제한 host broker / 무제한 Docker socket / 별도 runner VM.
- 권장 해결책: P0는 신뢰 host broker가 고정 이미지·고정 정책·관리 namespace의 컨테이너만 조작. LLM은 Docker 명령을 만들거나 도구로 실행하지 않음. Docker daemon 제어 권한과 임의 mount는 강한 권한이므로 매개변수와 호출자 경계를 검증해야 한다. [Docker 보안](https://docs.docker.com/engine/security/).
- 테스트 방법: 임의 image·privileged·host mount·host network·허용 외 container id를 요청해 차단 확인.
- 우선순위: **P0**.

### A17. 생성 템플릿의 브라우저 보안과 template execution 누락

- 문제점: Python import 검사만으로 생성 HTML/Jinja의 외부 요청·스크립트·관리 UI 공격을 막지 못함 (p5, p31, p45). **설계 누락**.
- 발생 원인: 서버 코드 보안과 브라우저/템플릿 보안을 혼동.
- 실제 영향: XSS, 외부 form action, 브라우저를 통한 데이터 전송, template resource exhaustion.
- 해결 대안: 제한 form DTO / 격리 render+sanitization / 무제한 HTML.
- 권장 해결책: 생성 템플릿은 worker에서만 render하고 신뢰 core가 허용 태그/속성/form action을 검사. 관리자와 다른 origin 사용; P0 스크립트·외부 URL·임의 CSS URL 금지, CSP와 출력 크기 제한. Jinja sandbox도 완전한 보안이나 출력 언어 검증을 보장하지 않는다. [Jinja 보안 고려사항](https://jinja.palletsprojects.com/en/stable/sandbox/).
- 테스트 방법: script/onerror/javascript URL/외부 action/template 폭증 fixture, CSRF 및 origin 검증; admin token이 생성 화면에 전달되지 않음 확인.
- 우선순위: **P0**.

### A18. SQLite 영속성과 재시작·백업 조건 부족

- 문제점: 트랜잭션과 Outbox 원칙은 있지만 volume·동기화 설정·BUSY·disk-full·WAL 백업을 명시하지 않음 (p9, p17, p34-35, p47). **설계 누락**.
- 발생 원인: SQLite 파일 하나가 있으면 모든 장애에서 durable하다고 가정.
- 실제 영향: 컨테이너 교체 시 유실, commit 실패 후 성공 ACK, DB 파일만 복사해 최신 WAL 누락.
- 해결 대안: local named volume+단일 writer / Windows 공유 mount / 별도 DB.
- 권장 해결책: 신뢰 writer만 Linux Docker named volume에 접근. 명시적 트랜잭션·foreign_keys·busy timeout·동기화 정책, commit 뒤 ACK. 백업은 backup API 또는 정지·checkpoint 후 일관 snapshot. WAL은 네트워크 파일시스템에 맞지 않고 WAL/SHM 파일도 상태의 일부다. [SQLite WAL](https://sqlite.org/wal.html).
- 테스트 방법: kill/restart, container recreate, disk-full, SQLITE_BUSY, 백업 복원 뒤 order/outbox/key/hash 대응 검증. host 전체 저장장치 상실의 RPO 0은 주장하지 않음.
- 우선순위: **P0**.

### A19. key 교집합만으로 Sync Exactness 입증 불가

- 문제점: p21 지표는 교집합/원본 key 수이며 p9는 count+key만 비교. 잘못된 payload나 target의 추가 주문은 놓칠 수 있음. **확인된 불일치/설계 누락**.
- 발생 원인: 커버리지를 완전 일치로 명명; 전체 원본 주문과 이번 incident 주문의 범위 혼동.
- 실제 영향: 주문 금액/필드 손상 또는 불필요한 주문이 있어도 exact=1.
- 해결 대안: key recall / set equality+payload hashes / 전체 DB byte 비교.
- 권장 해결책: incident snapshot 기준 expected key 집합과 실제 해당 sync 집합의 양방향 차집합, key별 canonical payload hash·receipt 관계·총액 검증. key recall 지표와 exact Boolean을 구분. 원본 정상 주문 1건+임시 5건이라면 전체 DB는 총 6건이라는 범위를 명시.
- 테스트 방법: 추가 key·누락 key·같은 key 다른 금액·잘못된 receipt·다른 incident 주문을 주입하여 exact=false.
- 우선순위: **P0**.

### A20. 상태 기록을 immutable audit이라고 부르는 범위

- 문제점: SQLite/Postgres/JSONL 기록이라는 설명만으로 불변·비변조성이 성립하지 않음 (p7, p24, p32, p42). **설계 누락**.
- 발생 원인: append-only API와 관리자/디스크 공격에 대한 불변성을 혼동.
- 실제 영향: 상태는 바뀌었지만 이벤트가 없거나, 로컬 관리자가 과거 기록을 수정해도 'immutable' 주장.
- 해결 대안: 상태+이벤트 원자 commit / 별도 append-only collector / WORM 외부 저장.
- 권장 해결책: P0 상태와 이벤트를 같은 신뢰 저장소 트랜잭션에 기록하고 monotonic sequence·hash chain으로 로컬 변조 탐지. 관리자도 수정 불가능한 저장소라고 주장하지 않음. 독립 로그 저장은 P1/P2. NIST는 agent와 분리된 증거 보존을 설계 원칙으로 제시하지만 이 원칙이 로컬 JSONL의 불변성을 인증하는 것은 아니다. [NIST 설계 원칙](https://www.nist.gov/blogs/cybersecurity-insights/design-tenets-agent-identity-management-systems).
- 테스트 방법: 상태 commit 전/후 crash, 누락·재정렬·수정 이벤트 탐지, 로그 비정상 시 incomplete 평가.
- 우선순위: **P0** (원자 기록), **P1** (더 강한 저장소).

### A21. 정적 generic form만 비교하면 생기는 편향

- 문제점: baseline에 의도적으로 domain rule을 모두 빼면 AI의 우위가 비교 대상 선택에서 결정됨 (p20-21, p33-34). **미검증 가정**.
- 발생 원인: '아무 기능 없는 fallback 대비 더 많은 필드'와 'AI가 필요한가' 질문을 구분하지 않음.
- 실제 영향: 교수 평가에서 허수 baseline·template filling으로 지적 가능.
- 해결 대안: generic static / evidence-configurable deterministic renderer / domain-matched static oracle.
- 권장 해결책: 최소 static generic과 AI를 같은 core·동일 gold tests로 평가; P1 deterministic configurable baseline 추가. domain-matched static oracle을 가능한 상한으로 표기하고, AI가 언제 불필요한지도 설명.
- 테스트 방법: 동일 evidence·catalog·테스트·하드웨어·time origin을 사용하고 준비 비용/사전 지식을 공개. baseline 미지원 기능을 AI 실패와 동일한 기준으로 집계.
- 우선순위: **P0** (공정한 명세), **P1** (추가 baseline).

### A22. unseen evidence와 SHA 차이의 증명력 제한

- 문제점: 미리 정한 A/B를 반복 개발에 쓰면서 unseen이라 부를 수 있음; 파일 SHA가 달라도 주석/시간만 다를 수 있음 (p5-6, p44, p53). **미검증 가정**.
- 발생 원인: 바이트 차이와 기능적 일반화를 혼동.
- 실제 영향: '실제 다른 프로그램 생성' 근거 부족.
- 해결 대안: 사전 등록 holdout / 현장 파라미터 변형 / SHA만 비교.
- 권장 해결책: A/B는 개발 팩으로 공개; 별도 holdout 팩은 prompt·코드 동결 후 평가. 출처가 있는 규칙·form field·route behavior의 semantic diff와 gold test 결과를 함께 표시. live response/request id·model id·prompt hash·candidate bytes의 provenance 저장.
- 테스트 방법: 규칙 하나만 변경한 팩과 필드 rename 팩에서 예상 behavior 변화, 주석만 바뀐 후보는 semantic 차이로 세지 않음.
- 우선순위: **P0**.

### A23. latency·RTO·success denominator 정의 부족

- 문제점: p21 RTO는 관측 지연을 뜻하지만 표준 RTO는 목표값; 5회만으로 처리량·비용 우월성 일반화 불가. 실패/재시도/승인 대기를 어떻게 합산할지 없음. **설계 누락/미검증 가정**.
- 발생 원인: 목표와 관측값, candidate와 recovery run, live와 replay를 혼합.
- 실제 영향: 빠른 성공 run만 평균에 포함하거나 녹화 재생을 새 생성 성공으로 집계.
- 해결 대안: stage별 monotonic clock / 단일 wall-clock / 수동 stop watch.
- 권장 해결책: observed recovery duration과 RTO target 분리; 장애 시작→실제 주문 성공까지 end-to-end, 모델·검증·승인 대기 각각 측정. attempt-level과 run-level 분모 및 실패 원인 공개. recorded mode는 회귀 테스트에 쓰고 live 생성 성공률에서 제외. AWS도 RTO/RPO를 조직이 정한 허용 목표로 정의한다. [AWS DR objectives](https://docs.aws.amazon.com/wellarchitected/latest/reliability-pillar/disaster-recovery-dr-objectives.html).
- 테스트 방법: fake clock unit test·실측 event log 재계산·실패 run 포함·usage 누락은 cost=unknown 처리.
- 우선순위: **P0**.

### A24. 보고서 참고문헌의 정확한 지지 범위

- 문제점: 2026 자료의 제목·URL·문서 종류가 불완전하고 Google 연구가 '독립 테스트가 우월'함을 입증한 자료로 오독될 위험 (p1, p6, p54-57). **설계 누락/미검증 가정**.
- 발생 원인: 배경 연구와 본 설계 선택의 실증 근거를 구분하지 않음.
- 실제 영향: 검증되지 않은 최초성·보안 표준·실험 수치가 발표 근거로 사용됨.
- 해결 대안: 모든 인용 삭제 / 주장-근거 매핑 / 검색 결과만 인용.
- 권장 해결책: 아래 검증표의 공식 원문으로 한정하고 자료의 성격을 표시. Google 2026 논문은 fix와 BRT의 **동시 생성** 전략 연구이며 별도 Test Author의 우월성을 입증하는 논문으로 인용하지 않음. [Google Research 원문 초록](https://research.google/pubs/dynamic-cogeneration-of-bug-reproduction-test-in-agentic-program-repair/).
- 테스트 방법: 최종 보고서 각 외부 사실에 열람 가능한 1차 출처와 인용 범위 연결; 원문 접근 불가 자료는 미검증으로 표시.
- 우선순위: **P1**; 최초성·정량 주장의 잘못된 인용은 **P0** 수정.

### A25. 일정에서 보안·평가가 뒤로 밀리는 위험

- 문제점: 실행·동기화 핵심이 11/23-24에 끝나고 11/26 실험 하루만 배정 (p50-51); 팀 인원·가용시간·Docker 설치·API 계정 예산 미확인. **미검증 가정**.
- 발생 원인: 정상 흐름 구현 시간만 계산하고 교차 컴포넌트 실패 수정 여유 부족.
- 실제 영향: 발표 직전 통합 실패 또는 보안 gate 완화 유혹.
- 해결 대안: UI 간소화 / 데이터베이스 단일화 / 기능 추가 유지.
- 권장 해결책: 권한·계약·writer/fence를 먼저 확정하고 11/24까지 첫 완주, 11/25-26 반복·녹화, 11/27 기능 동결. React·이미지 자동 추론·다중 도메인·Kubernetes는 낮춤. 보안/무결성 실패는 낮은 우선순위로 미루지 않음.
- 테스트 방법: 각 phase의 명령·gate 통과를 증거로 다음 단계 진입; 실패 시 일정/범위 조정 기록. 학기 일정은 사용자 및 첨부 공지 기준, 공개 자료로 임의 수정하지 않음.
- 우선순위: **P0**.

## 3. 외부 근거 검증표

2026년 자료라는 이유만으로 허위로 판단하지 않았다. 아래 18개 1차 페이지를 실제 열람해 제목·관련 내용을 확인했다. 이는 보고서의 모든 링크와 모든 구현 주장을 검증했다는 뜻이 아니다. 서술은 각 자료의 제한된 지지 범위에 한정한다.

| 번호 | 실제 열람한 1차 출처 | 확인 결과와 사용 한계 |
|---|---|---|
| S01 | [AWS DR objectives](https://docs.aws.amazon.com/wellarchitected/latest/reliability-pillar/disaster-recovery-dr-objectives.html) | RTO/RPO 목표 정의 확인. 생성형 복구의 경제성은 입증하지 않음. |
| S02 | [AWS Detection](https://docs.aws.amazon.com/whitepapers/latest/disaster-recovery-workloads-on-aws/detection.html) | 사용자 업무를 반영한 다중 신호·deep health 및 false failover 주의 확인. |
| S03 | [Kubernetes Self-Healing](https://kubernetes.io/docs/concepts/architecture/self-healing/) | 재시작/대체/복구 기능 비교용. 생성형 서비스가 우월하다는 근거 아님. |
| S04 | [RepairAgent](https://arxiv.org/abs/2403.17134) | 2024 원문 제목·FSM 활용·program repair 목적 확인. 본 프로젝트 수치에 전용 불가. |
| S05 | [SWE-agent](https://arxiv.org/abs/2405.15793) | 2024 ACI·SWE 작업 연구 확인. 장애 주문 서비스 동기화 연구로 과장 불가. |
| S06 | [Google Dynamic Cogeneration](https://research.google/pubs/dynamic-cogeneration-of-bug-reproduction-test-in-agentic-program-repair/) | 2026 FSE 연구·fix+BRT 동시 생성 확인. 독립 Test Author의 효과는 별도 검증 필요. |
| S07 | [Replit Agent 4](https://replit.com/blog/introducing-agent-4-built-for-creativity) | 2026-03-11 발표 페이지 존재 확인. 앱 생성 자체가 새롭지 않다는 배경; 마케팅 성능 수치 전용 금지. |
| S08 | [Vercel new v0](https://vercel.com/blog/introducing-the-new-v0) | 2026-02-03 페이지 존재·앱 코드 생성/배포 배경 확인. |
| S09 | [Docker security](https://docs.docker.com/engine/security/) | daemon·설정·mount·커널 공격면 확인. Docker의 절대 격리 보증 없음. |
| S10 | [Docker none](https://docs.docker.com/engine/network/drivers/none/) | none 모드에서 loopback만 구성됨 확인. |
| S11 | [Docker build options](https://docs.docker.com/reference/cli/docker/buildx/build/#network) | build RUN의 네트워크 설정이 별도임 확인. |
| S12 | [Compose networking](https://docs.docker.com/compose/how-tos/networking/) | 기본 bridge·서비스 간 접근·포트 구분 확인. |
| S13 | [SQLite WAL](https://sqlite.org/wal.html) | 단일 writer·WAL/SHM·네트워크 FS 제약 확인. 실제 PC 설정 검증을 대신하지 않음. |
| S14 | [PostgreSQL INSERT](https://www.postgresql.org/docs/current/sql-insert.html) | UNIQUE/ON CONFLICT 동작 수단 확인. payload 충돌 정책은 본 프로젝트 계약에서 정의. |
| S15 | [Jinja sandbox](https://jinja.palletsprojects.com/en/stable/sandbox/) | sandbox 한계·resource limit·출력 후처리 필요 확인. |
| S16 | [OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs) | strict schema 제약·refusal/incomplete 예외 확인. 선택 모델·계정·요금·실제 호출은 미검증. |
| S17 | [NIST Agent Identity Tenets](https://www.nist.gov/blogs/cybersecurity-insights/design-tenets-agent-identity-management-systems) | 2026-10-27 블로그·reasoning/정책 분리·결정론적 접근 결정·증거 원칙 확인. 규제·보안 인증 문서로 부르지 않음. |
| S18 | [NIST 800-5](https://www.nist.gov/publications/summary-analysis-responses-request-information-regarding-security-considerations-ai) | 2026-05-18 RFI 응답 요약 보고서 존재 확인. 정식 구현 적합성 표준으로 해석하지 않음. |

추가 검증 한계:

- 보고서 p55의 'AI-driven self-healing SLR'는 구체 서지정보가 부족하다. p56의 SEED-APR DOI는 출판사 리디렉션 접근 실패로 원문을 확인하지 못했다. 제목상 APR 연구를 SLR의 근거로 그대로 쓰지 않는다. **미검증**.
- AutoCodeRover 원문, Temporal 세부 기능, Codex Action 버전·Cookbook의 일부 날짜 및 배포 플랫폼 제품 성능을 이번 감사에서 전부 재검증하지 않았다. P0 구현의 필수 근거로 사용하지 않으며 버전은 Phase 1 의존성 고정 시 확인한다.
- 보고서의 'A+' 가능성·소상공인 비용 절감·창업 수요는 평가/시장 가설이다. 확인된 성과·보장으로 쓰지 않는다.

## 4. 전 페이지 검토 기록

57쪽 전체 텍스트를 페이지 단위로 읽었다. SQL 공백과 Compose 설정은 p8·p37 렌더 이미지로 추가 확인했다. 모든 쪽을 시각적으로 정밀 교정한 것은 아니다. p8의 TIMESTAMPTZ와 NOT 사이 공백은 원본 화면에 존재하므로 추출 텍스트의 붙어 보이는 표기를 SQL 결함으로 집계하지 않았다.

| PDF 쪽 | 검토한 내용 | 관련 판단 |
|---|---|---|
| 1 | 목표·DR/APR/app builder 비교 | 목표 유지, A24 |
| 2 | RQ·최소 시나리오·build/test | A03, A23 |
| 3 | failback·가치 가설·health | A04, A25 |
| 4 | 스택·생성 경계 | A01, A25 |
| 5 | 생성 파일/import·A 팩 | A13, A14, A22 |
| 6 | B 팩·diff·독립 테스트·구성도 | A12, A22, A24 |
| 7 | 상태 머신·핵심 API | A04, A05, A20 |
| 8 | internal API·Postgres/SQLite 스키마 | A06-A09, A15; SQL 공백 시각 확인 |
| 9 | Outbox·freeze·split-brain | A04-A08, A18-A19 |
| 10 | 3 LLM·결정론적 역할표 | 역할 분리 유지, A12-A13 |
| 11 | Sync/Evaluator·EventEnvelope | A08, A20 |
| 12 | IncidentSignal·EvidenceBundle | A10 |
| 13 | 불신 입력·RecoverySpec | A10-A11 |
| 14 | RecoverySpec 상세·evidence 원칙 | A10-A11 |
| 15 | 예시 필드·manifest·SecurityReview | A09, A14 |
| 16 | VerificationReport·SyncReport | A08, A14, A19 |
| 17 | Docker 위협·sandbox 제한 | 경고 유지, A01-A03, A18 |
| 18 | 위험표 | A04-A08, A14 |
| 19 | 승인·테스트 시작 | 승인 유지, A14, A17 |
| 20 | T11-T30·baseline | 테스트 범위 보강, A21 |
| 21 | 지표·반복·통계 경고 | A19, A21-A23 |
| 22 | 저장소·monorepo | 실제 저장소 확인 원칙 유지 |
| 23 | 디렉터리·AGENTS Mission | 문서 참고용, 실행 지시로 미채택 |
| 24 | AGENTS 경계·생성 파일 | A13-A14, A20 |
| 25 | 검증 명령·변경 규칙·README | 명령은 향후 구현 대상, 실행 성공 주장 없음 |
| 26 | README·quick start | 현재 코드/Compose 없음과 구분 |
| 27 | PRD·success criteria | 목표 유지, A08, A19 |
| 28 | non-goals·trust/state | A01, A20 |
| 29 | sync·failback·generation boundary | A01, A04-A09 |
| 30 | 역할·보안 원칙 | A12-A13 |
| 31 | hard gates·sandbox·승인 | A02, A14, A17 |
| 32 | test layers·invariants·demo 준비 | A05, A12, A20 |
| 33 | demo 절차·recorded·evaluation | A19, A23 |
| 34 | 반복·runbook 실패 | 통계 경고 유지, A18, A23 |
| 35 | failback·mismatch·ADR | A04-A09, A18 |
| 36 | ADR·.env·Compose 시작 | A15-A16 |
| 37 | Compose·dynamic launch·CI | A15-A16; 시각 확인 |
| 38 | CI 권한·versions·install | lockfile/이미지 고정은 Phase 1 검증 |
| 39 | CI·master prompt | 참고 지시와 현재 승인 구분 |
| 40 | 작업 규칙·Phase 0 | 현재 Phase 0 범위로 축소 |
| 41 | scaffold 검증·Phase 1 | 실행 전제·실패 gate 필요 |
| 42 | primary AC·Phase 2 | A04, A20 |
| 43 | evidence·LLM adapter·schema | A10-A11 |
| 44 | independent tests·generation | A12-A14, A22 |
| 45 | static/dynamic verification | A01-A03, A13-A14, A17 |
| 46 | human deployment | A02, A14, A16 |
| 47 | durability·sync·dashboard | A04-A09, A18-A19 |
| 48 | dashboard·adversarial | P0 UI 단순화, A17, A25 |
| 49 | failure fixtures·Phase 10 | 공격 fixture·실패 결과 기록 유지 |
| 50 | metrics·일정 시작 | A23, A25 |
| 51 | 제출·freeze·recorded mode | A23, A25 |
| 52 | 발표 흐름 | 사용자 공지 기반 일정, 주장 범위 제한 |
| 53 | 예상 Q&A | A04, A12, A19, A24 |
| 54 | 기여 문장·참고문헌 시작 | A24 |
| 55 | 2026 자료·보안/API 출처 | A11, A24; 검증 범위 표기 |
| 56 | 전략·링크 1-15 | A24; 일부 DOI 접근 미확인 |
| 57 | 링크 16-28 | 버전/날짜 전체 검증은 미수행 |

## 5. Phase 0 결론의 실무 적용

1. 이 보고서를 그대로 코드로 옮기지 않는다. P0 시작 전 canonical 계약과 trust boundary를 고정한다.
2. A01-A20 중 P0 보안·주문 무결성 조건을 각 phase acceptance criteria로 추적한다.
3. 최초 완주는 작은 음식 주문 서비스·3 LLM 역할·고정 runtime·실제 생성 규칙/폼/라우트·2회 승인·5건 주문·재전송 sync로 제한한다.
4. 핵심 전제(원본 DB fencing 가능, Docker broker 실행 가능, local volume 영속성)가 실패하면 생성 서비스를 억지로 활성화하지 않고 해당 phase를 실패로 보고한다.
5. 기능 차이와 실제 비용/시간/보안 차단 결과는 향후 실행 후에만 수치로 기재한다. 이번 문서는 완성·안전성·성능을 실증한 결과가 아니다.
