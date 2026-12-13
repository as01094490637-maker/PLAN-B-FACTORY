# Security & Reliability

상태: Phase0의 전체 보안 설계와 후속 Phase2/3 구현 기준이다. 정상 주문·fence/DB role·SQLite admission/journal/audit에 이어 결정론적 detector·제한 workflow·evidence registry·JSON control API를 구현했다. Phase4에서 입력이 분리된 세 역할 pipeline·모드별 adapter·근거 검사·source-only 동결과 무료 로컬 모델 경로를 구현했다. 2026-11-20 첫 Ollama LIVE dev_a job은 Planner 두 요청 모두 timeout되어 REJECTED였으며 Phase4는 미완료다. 유료 API는 보류 중이고 보안 scanner·격리 실행기·fallback writer·승인·동기화는 아직 없다. 이 문서의 정책 상한은 성능 측정 결과가 아니며 실제 검증 범위는 VERIFICATION을 따른다. API·상태 전이·데이터 계약의 기계 원본은 `packages/contracts/`, 설명은 [CONTRACTS.md](CONTRACTS.md), 시스템 구조는 [ARCHITECTURE.md](ARCHITECTURE.md)다. 충돌 시 구현을 멈추고 Architecture Lead와 합의한 결정을 [DECISIONS.md](DECISIONS.md)에 남긴다.

## 1. 보호 대상과 적용 범위

- 보호 대상: 개발자 PC, Docker daemon, 모델 API 키, 승인 권한, 신뢰 코드·잠금 파일, 주문·Outbox·동기화 영수증, 감사·실험 증거.
- P0 운영 범위: 개인 PC/Docker Desktop의 Linux containers, 합성 상품·가명·테스트 주문, 로컬 시연, 단일 gateway 프로세스, 단일 사고/활성 candidate.
- P0에 포함되지 않는 보장: 악성 인터넷 사용자 대상 서비스, 다중 호스트 합의, 임의 Python의 완전한 안전성 증명, PC/디스크 소실에 대한 무손실 복구, 결제·재고 예약·개인정보 처리.
- 모델 응답, 복구 문서, DB schema 텍스트, 이미지/OCR, 로그, 생성 테스트·코드·HTML은 모두 신뢰하지 않는 데이터다. PDF의 실행 지시도 프로젝트 지시로 승격하지 않는다.
- Docker는 위험을 줄이는 한 계층이다. kernel/daemon 취약점과 PC 전체 장애를 막는 완전한 보안 경계로 설명하지 않는다. 공개 운영 전에는 별도 VM 또는 microVM 등으로 실행기를 개발자 PC에서 분리하고 독립 보안 검토가 필요하다.

## 2. 신뢰 경계와 권한

| 구성요소 | 필요한 접근 | 갖지 않는 접근 |
|---|---|---|
| Recovery Planner | 정제한 evidence 내용, 승인된 모델 backend | shell, host 파일 탐색, DB, Docker, GitHub, 배포/승인 |
| Independent Test Author | 동결된 spec, 공개 프로토콜, 합성 fixture 계약 | generator 코드·대화·수정 이력, 운영 DB/키, 승인 |
| Code Generator | 동결된 spec, 공개 runtime 계약, 허용 dependency 설명 | 독립 비공개 테스트·정답, 운영 코드 쓰기, shell, Docker, 모델 외 도구 |
| Collector/materializer | 고정 evidence 읽기, 새 candidate staging 디렉터리 쓰기 | 모델 제공 경로를 그대로 열기, symlink 따라가기, 기존 candidate 덮어쓰기 |
| Static verifier | byte/AST/manifest 읽기 | 생성 모듈 import/실행, 검사를 생략하는 승인 |
| Generated worker | 읽기 전용 candidate, 제한된 JSON stdin/stdout, 작은 tmpfs | network, 주문 DB/Outbox, credential, host/socket/runner 접근 |
| Trusted test harness | strict JSON TestPlan DSL, 고정 fixture·허용 action | 생성 Python 테스트 실행, 운영 gateway/DB, deployment control |
| Trusted gateway/writer | 고정 worker protocol, admission gate, SQLite, trusted primary API | 생성 코드를 host import/exec, 생성 명령 실행, 모델에 승인 위임 |
| Host runner broker | 미리 정의한 Docker create/start/attach/stop/remove | 모델이 정한 image·mount·명령·capability·network 적용 |
| Sync/reconciliation | frozen Outbox 읽기, create-or-return-existing 내부 API, receipt 검증 | 주문 삭제/덮어쓰기, 자동 충돌 override, 일반 주문 gate 개방 |
| Operator | candidate·검사·승인 evidence 열람, 명시적 활성화/복귀 | failed security gate 우회, checksum 불일치 자동 강행 |

Docker 제어 권한은 신뢰된 host broker 한 곳에만 둔다. worker·생성 테스트·주문 앱에 Docker socket을 mount하지 않는다. broker 자체는 높은 권한을 가진 신뢰 컴포넌트이므로 loopback binding, capability별 endpoint, 요청 크기·작업 종류 제한, 정해진 인자 배열, 실행 ID 추적을 적용한다. shell 문자열 조합을 허용하지 않는다. 모델 API 키는 모델 adapter가 가진다. worker·테스트·runner 자식 환경에는 전달하지 않는다.

PostgreSQL의 host 접속은 `127.0.0.1:5433:5432` loopback publish만 허용한다. host controller는 `127.0.0.1:5433`, Compose primary는 `postgres:5432`를 사용한다. 이를 “port를 publish하지 않는다”고 설명하지 않는다. loopback이어도 DB role·인증은 필요하며 외부 interface bind를 허용하지 않는다.

Phase1 실측에 따라 **고정 신뢰 primary/PG 전용** project bridge는 `internal: false`로 둔다(ADR032). internal-only 구성은 이 Docker Engine에서 컨테이너가 healthy여도 실제 host port를 게시하지 않아 host gateway/controller가 접속할 수 없었다. 일반 bridge의 신뢰 서비스는 outbound 연결이 가능하며 egress 차단을 보장하지 않는다. 합성 데이터·고정 신뢰 소스만 사용하고 모델키·생성 코드·Docker socket은 전달하지 않는다. 생성 worker를 이 bridge에 연결하는 것은 금지하며 기존 `network=none` 정책을 그대로 강제한다. 향후 신뢰 서비스에도 egress 차단이 필요하면 별도 proxy/firewall을 검증한 뒤 적용한다. requested `HostConfig.PortBindings`와 실제 `NetworkSettings.Ports`, host HTTP/TCP 접근을 함께 검사한다.

### Phase2에 구현한 권한과 한계

| 경계 | 실제 강제 | 이후 남은 범위 |
|---|---|---|
| gateway→primary HTTP | 32자 이상 gateway bearer capability, 쓰기 expected epoch, strict UUID key; direct unauthenticated 요청 거절 | 실제 사용자/조직 인증·원격 운영 |
| controller→gateway admission | gateway capability와 서로 다른 controller token, local Host 및 쓰기 Origin 제한, typed PRIMARY/NONE·revision CAS | 복구 상태 controller·두 operator 승인·FALLBACK 활성화 |
| 주문 조회 | opaque order_ref와 일치하는 Idempotency-Key; primary는 gateway token도 요구, 잘못된 key는404 | 실제 고객 세션·장기 rate limit·계정 권한 모델 |
| primary_regular DB role | orders/fence SELECT 및 고정 submit 함수 EXECUTE; 임의 table INSERT/UPDATE/DELETE 금지 | sync 전용 role/receipt writer |
| controller_fence DB role | fence SELECT, mode/epoch/updated_at 컬럼 UPDATE만 | 자동 복구 controller의 CAS·intent/effect 운영 |
| gateway_fence_read DB role | fence SELECT만; read-only transaction으로 관찰 | 원격/다중 host fencing |
| gateway SQLite | OS file lock의 단일 writer, WAL·FULL sync, admission/journal/audit transaction, 재시작 NONE | fallback orders+outbox writer·frozen reconciliation |

Idempotency-Key 보유 증명은 합성 로컬 API 실험용이다. 키가 같은 사람이라는 신원 증명, 실제 고객 계정 인증, 임의 인터넷 사용자의 주문 권한 검증으로 해석하지 않는다. capability·DB password는 서로 다른 목적으로 주입하며 모델키는 primary/gateway에 전달하지 않는다.

`submit_primary_order`는 신뢰 schema owner가 설치하는 SECURITY DEFINER 함수다. `search_path=pg_catalog`, fully-qualified public 테이블, 고정 parameterized 호출과 PUBLIC EXECUTE revoke로 사용자 정의 객체/임의 SQL 경로를 제한한다. primary_regular에 table DML을 주지 않으므로 일반 주문이 fence 검사 없이 INSERT하는 경로를 만들지 않는다. 함수 소유자·bootstrap 관리자와 같은 OS 사용자는 신뢰 주체이며 이들에게서 DB를 완전히 보호한다고 주장하지 않는다.

schema/role 설치는 `scripts/init_phase2_db.py`의 명시적 fresh local disposable bootstrap만 허용한다. 지정 loopback endpoint·테스트 marker·빈 public schema·기존 역할 없음·서로 다른 합성 역할 password를 확인하며 기존 schema나 함수를 교체하지 않는다. production migration·기존 DB reset·운영자 대신하는 자동 활성화가 아니다. 설정 없는 primary는 Phase1 health profile(live200/ready503)을 유지한다. runtime profile의 primary deep-readiness는 fence NONE에도200일 수 있으나 gateway customer-readiness는 admission/fence PRIMARY의 같은 epoch가 아니면503이다.

JSON ingress는 중복 property·NaN/Infinity·unknown property·가격 위조를 거절하고 body128KiB/5초 deadline을 적용한다. gateway의 primary transport는 고정 loopback destination, redirect 금지, 환경 proxy 무시, response 크기/시간 제한을 사용한다. 예외/SQL/DSN/token 원문을 고객 오류에 넣지 않는다.

gateway가 UNKNOWN_COMMIT를 기록한 뒤 실패한 요청이 재시도되어도 이전 unknown을 FAILED로 해소하지 않는다. 동일 key/digest의 검증된 성공만 기존 unknown을 COMMITTED로 바꿀 수 있다. 재시도 없이 남는 unknown의 read-only resolver는 아직 없으므로 재시작 후 이런 intent가 남으면 PRIMARY 재개를 차단한다. operator가 DB row를 삭제해 통과시키는 우회는 허용하지 않는다.

### Phase3에 추가한 강제 경계

- control은 loopback18002에서 인증된 JSON 관리 API만 제공한다. ControlSettings는 gateway/controller/fault/operator의 네 capability가 서로 다른32자 이상 ASCII인지 확인한다. primary에는 이 중 gateway/fault 목적만 전달하고 controller/operator 권한을 넘기지 않는다. dev flag 기본false에서 fault route는 없으며 켜진 경우에도 고정 readiness_failure/clear만 받는다.
- 단일 probe 실패로 recovery를 시작하지 않는다. 기본2초 monotonic 간격의3회 실패와 두 probe의 관찰을 요구한다. 복구도3회 성공을 관찰하지만 primary_stable에 admission/fence 개방 권한을 부여하지 않는다. 실제 데이터베이스 장애를 primary 앱 장애와 같은 성공 경로로 처리하지 않는다.
- workflow storage는 기존 gateway SQLite가 유일한 writer다. create/transition/append만 Phase3에 제공하고 명령 ID/digest·revision CAS·state·audit를 같은 transaction에 기록한다. call payload의 임의 guards·검증 bool은 거절하며 CONTEXT_READY는 gateway가 직접 closed/drained 상태, PG NONE+epoch, registry run/incident/hash/실제 bytes를 확인해야 한다. approval/activation/sync/future state 명령은501이다.
- gateway 재시작은 admission NONE, PENDING→UNKNOWN, unfinished run→RECOVERY_REQUIRED로 fail closed한다. 이미 RECOVERY_REQUIRED인 run은 재시작만으로 revision/history를 바꾸지 않는다. control도 시작 시 close/drain과 unfinished run의 수동 확인 표시를 먼저 끝내며 실패한 의존성 준비를 성공 startup으로 표시하지 않는다. 정상 probe가 돌아와도 자동 쓰기 재개는 없다.
- monitor가 보관한 pending incident는 최대3회 retry하며 exhausted/수동 확인 오류를 보존한다. 이후 healthy probe만으로 오류를 지우지 않는다. gateway의 command replay는 원래 결과를 돌려주므로 caller는 현재 run/revision도 재조회해야 한다. 오래된 성공 응답으로 restart guard를 우회하지 않는다.
- run event 읽기는 현재 첫100개 한도이며 pagination이 없다. DB 원본의 전체 audit가 이 응답 하나로 모두 제공된다고 주장하지 않는다. global boot/admission 이벤트까지 포함한 전체 chain 검증과 pagination/export는 이후 작업이다. 이 제한으로 state mutation guard를 생략하지 않는다.

현재 collector는 service.md/catalog.json/schema.sql과 manifest.json의 고정 text-only pack만 읽는다. source의 빈 일반 .gitkeep 한 개만 scaffold 예외이며 내용이 있거나 link이면 거절하고 frozen registry에 복사하지 않는다. 파일당1MiB·bundle5MiB·manifest128KiB 상한, UTF8·path·regular-file·reparse/symlink/hardlink·실제 raw bytes hash·catalog 일관성·기본24시간 freshness를 검증한다. 미래 시각 허용 오차는30초이며 timestamp는 비신뢰 metadata라 내용의 진위나 원작성 시각을 인증하지 않는다. SQL은 텍스트 evidence로 보관하며 실행하지 않는다.

registry는 새 run UUID 디렉터리에만 O_EXCL로 쓰고 artifact를 검증한 뒤 manifest를 마지막에 게시한다. 재사용/덮어쓰기를 거부하고 context 전이 때 run/incident/hash와 원문을 다시 확인한다. POSIX의 directory-relative open과 Windows의 metadata 재검사는 위험을 줄이지만 같은 OS 사용자/admin의 모든 filesystem race·변조를 막는 완전한 경계가 아니다. 부분 수집 실패는 보존·차단하며 기존 registry를 지워 정상 결과만 남기지 않는다.

runtime 검증용 fresh pack은 실제 GET catalog에서 읽은 상품/버전에 현재 관측 시각을 붙인 별도 합성 snapshot과 로컬 합성 문서 원문으로 만든다. 원본 evidence fixture를 수정하거나 과거 데이터 자체가 최신 업무 사실임을 인증한 것으로 표시하지 않는다. collector가 새 bundle/manifest를 만드는 과정도 AI 코드 생성으로 집계하지 않는다.

### Phase4 소스 생성과 로컬 모델의 경계

- 세 LLM 역할은 별도 stateless 요청이다. Test Author의 TestPlan·hash·응답·대화를 Generator 입력에 전달하지 않는다. 모델에는 shell·파일 쓰기·Docker·DB·GitHub·승인 도구를 주지 않는다. 모델 출력의 JSON과 Python AST를 읽는 작업은 실행 또는 보안 gate 통과가 아니다.
- 무료 로컬 경로는 `LIVE --backend ollama --allow-local`로 명시한다. backend가 고정 `127.0.0.1:11434`의 version/tags/chat만 사용하고 HTTP proxy·redirect·credential·cloud/remote model·도구 호출을 거부한다. 완료 응답에는 검증된 runtime/model/settings provenance가 필요하며 call 직전 tag digest가 달라지면 차단한다. provenance는 호스트의 관측 기록이며 같은 권한의 악성 host 프로세스를 인증하는 서명이 아니다.
- 명시적 Instruct tag `qwen3:4b-instruct-2507-q4_K_M`를 다음 실제 생성에 사용한다. 첫 시도의 `qwen3:4b`가 Thinking 전용 가중치를 가리켜 tag를 구체화했다. `think:false` 설정만으로 다른 가중치가 실행된다고 주장하지 않으며 속도·GPU offload 효과는 실제 측정 전까지 미검증이다. 설정·모델 변경은 새 job과 새 provenance로 남긴다.
- 유료 OpenAI 사용은 보류한다. 해당 backend의 `--allow-live`·명시 가격/지출·프로세스 전용 API 키 요건을 유지하며 로컬·FAKE·RECORDED 경로는 키를 읽지 않는다. 신뢰된 Ollama adapter 타입만 외부 provider fee0 정책을 선택한다. 모델이 보낸 provenance 문자열이나 누락 usage를 근거로 원격 요금을0으로 바꾸지 않는다. 로컬의 미보고 token/cache/response ID는 null이고 전력·기기 비용은 측정하지 않았다.
- 응답은 최대1MiB이며 중복 JSON key·비유한 숫자·tool call·부분 출력·다른 모델·비정상 usage를 거부한다. 독립 검증·경로 allowlist·후보 source 동결 정책은 backend와 무관하게 유지한다. timeout·오류 결과를 합성 응답이나 다른 backend로 자동 대체해 성공 처리하지 않는다.
- FAKE는 합성 테스트, RECORDED는 원 LIVE 교환의 exact request 재생이다. 원 run/model/prompt/spec/evidence/hash와 record/reply binding을 검증하며 local source에만 제한된 nullable usage 정책을 적용한다. 원 token 기록은 보존하고 새 재생의 provider token0은 별도로 표시한다. 재생을 fresh inference·생성 성공률·fresh latency에 합산하지 않는다.

신뢰된 개발용 설치기 `scripts/install_local_llm.py`는 공식 v0.40.16 Windows amd64 ZIP의 고정 URL·size·전체 SHA256을 검증한 후 `.local/ollama/` 안에만 압축을 푼다. HTTPS 검증과 공식 CDN allowlist를 사용하고 proxy를 상속하지 않는다. range 다운로드는 worker·chunk·시도·기한이 제한된 자체 manifest cache에서만 재개한다. ZIP path traversal·ADS·역슬래시·대소문자 충돌·특수파일·link/reparse를 거부하고 기존 파일의 size/CRC가 다르면 덮어쓰지 않는다. 설치기는 시스템 설치·관리자 권한·모델 pull·서버 실행을 수행하지 않는다. 버전/URL/hash 증거는 runtime.json에 남긴다.

별도 `scripts/local_llm.py` 런처는 기록한 PID·프로세스 생성 시각·실행 경로·명령과 listener 소유권을 확인한다. 관리 대상이 아닌 기존 서버를 종료하거나 교체하지 않으며 stop은 기록한 소유 프로세스에 한정한다. runtime 자식 환경은 프로젝트 전용 home/models/temp와 OS 실행에 필요한 allowlist이고 `OLLAMA_HOST=127.0.0.1:11434`, `OLLAMA_NO_CLOUD=1`을 지정한다. 최초 설치·모델 pull은 인터넷이 필요하다. runtime은 별도로 신뢰하는 호스트 프로그램이며 이 설치·loopback 정책을 생성 코드의 sandbox로 설명하지 않는다. Windows 파일 검사는 같은 OS 사용자/admin의 모든 변조·race를 막는 경계가 아니다.

첫 실제 실패의 report·provenance와 새 합성 snapshot의 출처는 [FREE_LOCAL_BUILD.md](FREE_LOCAL_BUILD.md)에 기록한다. 원 fixture와 실패 job을 보존하며 freshness를 약화하거나 날짜를 고쳐 현재 운영 증거로 위장하지 않는다. 성공한 실제 candidate·격리 검증·활성화 결과는 아직 없다.

## 3. 생성 산출물 수용 정책

### 3.1 경로와 내용

- 모델은 파일을 직접 쓰지 않는다. 구조화된 `path/content` 응답을 신뢰 materializer가 검사 후 새 staging 영역에 저장한다.
- 생성 가능 경로는 manifest의 명시적 allowlist와 일치해야 한다. `routes.py`, `validation.py`, mapping/route metadata, 정해진 HTML/CSS만 허용하며 정확한 목록은 canonical 계약에서 관리한다.
- 절대 경로, drive prefix, UNC, `..`, 역슬래시 우회, NUL, 중복 정규화 경로, symlink/hardlink/reparse point, alternate data stream, archive 내 탈출 경로, 대소문자 충돌을 거부한다.
- repo root·`runtime`·contracts·보안·sync·Docker/Compose·CI·dependency/lockfile·`.env`·승인/감사 파일은 생성 허용 영역이 아니다. 독립 Test Author는 별도 영역의 `tests_generated/test_plan.json`만 생성하며 실행 가능한 Python 테스트를 생성하지 않는다.
- UTF-8 텍스트만 허용하고 binary/불필요한 파일/과도한 중첩/크기 초과는 전체 candidate를 reject한다. candidate 파일당 64 KiB·전체 256 KiB, TestPlan JSON 128 KiB·최대 100사례를 상한으로 한다. 빈 테스트 계획은 거부한다. 모든 파일의 실제 bytes를 hash한다. 모델이 선언한 hash를 신뢰하지 않는다.
- staging 검증 후 content-addressed immutable artifact로 동결한다. 검사·시연·활성화에 같은 bytes를 사용한다. 수정하면 새 candidate ID와 새 검사/승인을 발급한다.

### 3.2 정적 검사

- 생성 Python은 AST를 파싱하되 host에서 import하지 않는다. import allowlist와 허용 AST/호출 집합을 별도로 검사한다.
- `eval`, `exec`, `compile`, `__import__`, 동적 import, `open`, `getattr`/`setattr` 등의 우회 수단, dunder introspection, process/network/DB/library loading을 거부하는 제한된 Python 부분집합을 사용한다. 단순 `import os` 차단만으로 안전하다고 주장하지 않는다.
- dependency는 사람이 사전에 고정한 image 안에만 존재한다. candidate 설치 단계에서 `pip`/`npm`을 실행하지 않는다.
- secret/canary, 외부 URL, HTML event handler, script, iframe, 외부 CSS URL/`@import`, 비허용 form action, 허용되지 않은 route/method를 검사한다.
- AST/secret scan은 완전한 증명이 아니다. 정적 통과 후에도 동일 격리 정책이 필수다. scanner 오류/미지원 구문/도구 미설치/스캔 누락은 pass가 아니라 reject 또는 inconclusive다.

### 3.3 증거·명세의 의미 검증

- evidence manifest의 실제 hash·type·길이를 확인하고 이미지/압축 폭탄은 크기 제한한다. SQL schema는 텍스트로 읽고 임의 SQL로 실행하지 않는다.
- 모델의 `untrusted_content` 표시는 보조 정보다. 경계는 실제 도구 권한과 deterministic validator로 강제한다.
- spec의 field/rule은 유효한 evidence ID를 참조해야 한다. 존재하는 ID만 확인하는 것으로 의미의 정당성이 증명되지는 않는다.
- 상품 가격·수량·합계·필수 field·규칙 충돌은 독립 fixture oracle과 사람이 검토한다. 복구에 필수인 규칙이 불명확하면 `unknown`/blocked 처리한다. 결제·쿠폰·배송 등 미지원 요구를 추측하지 않는다.

## 4. 격리 실행과 실제 서비스 경로

신뢰 gateway가 HTTP·정적 보안·주문 저장을 담당하고, 새로 생성된 route/validator/template는 network가 없는 worker 안에서만 실행한다. worker 호출은 JSON stdin/stdout의 고정 프로토콜이다. generated app을 host에서 FastAPI `include_router`로 import하는 방식은 금지한다.

| 항목 | P0 기준 |
|---|---|
| image | 사람이 만든 dependency 포함 image, digest 고정; 이미지 준비와 candidate 실행 분리 |
| user/filesystem | non-root, read-only root, candidate read-only, 작은 `/tmp` tmpfs |
| network | `--network none`; port publish, host network, 추가 network 연결 없음 |
| privilege | `--cap-drop ALL`, `no-new-privileges`, 기본 또는 더 엄격한 seccomp; privileged/host PID/IPC/device 없음 |
| resource | CPU 1 이하, memory 512 MiB 이하, PIDs 64 이하, worker 1회 wall timeout 10초 이하·검증 container별 30초 이하; 전체 검증은 generation job deadline 이내 |
| mounts/env | frozen candidate의 read-only bind `/candidate` 1개만 허용; fixture는 image에 포함. 다른 host data·DB·Docker socket·SSH agent·API key·승인 token mount/env 없음 |
| I/O | stdin 128 KiB·stdout 256 KiB 상한, stderr 제한, JSON schema 검증, 한 호출/요청 ID, framing 오류·다중 응답·임의 stdout fail closed |
| 종료 | timeout/OOM/오류 시 worker를 종료하고 해당 요청 reject; commit 전 오류이면 주문 없음 |
| 관측 | Docker inspect의 실효 network/user/mount/capability/limit와 image digest를 VerificationReport에 기록 |

worker output은 명령·SQL·파일 경로가 아니라 제한된 UI/검증 DTO다. gateway가 가격을 고정 catalog에서 계산하고 product ID·정수 수량·합계 범위·허용 field·catalog/spec version을 검증한다. 생성기가 임의로 계산한 총액이나 주문 ID를 저장하지 않는다. 이 generic invariant는 pack별 business rule 구현과 분리한다. business rule은 실제 생성 validator가 수행하며 독립 테스트로 검증한다.

broker의 `VERIFY` job은 frozen+static-pass candidate에만 허용하며, 아직 VERIFIED가 아니라는 이유로 검증 실행 자체를 막는 순환 조건을 만들지 않는다. 고객 요청을 처리하는 `SERVE` job은 VERIFIED 보고서·활성 승인·현재 candidate/epoch binding까지 요구한다. caller가 job 목적을 바꿔 activation guard를 우회할 수 없다.

생성 HTML/Jinja는 worker 안에서 렌더링한다. 신뢰 gateway에서 임의 template를 렌더링하지 않는다. 결과 HTML은 서버 allowlist sanitizer를 통과시키고 script/event handler/외부 요청/관리자 action을 금지한다. CSP(`default-src 'none'`, script 금지, form/action·style·frame 정책 제한)를 적용한다. 관리자와 고객 화면의 origin/port를 분리하고 관리자 token은 고객 DOM/worker 입력에 넣지 않는다. sanitizer 제거 후 의미가 깨지는 candidate는 조용히 보정하여 pass시키지 말고 reject한다.

독립 Test Author는 strict JSON TestPlan DSL을 생성한다. trusted harness는 고정 enum action(worker 요청/fixture HTTP 요청)과 status/error/field equality/range assertion만 해석한다. 임의 expression/eval/반복문/Python/자유 URL·파일 경로는 없다. JSON schema·사례 수·크기·필수 coverage를 먼저 검증하고 운영 환경과 분리된 fixture로 실행한다. worker는 stdin protocol을 사용하므로 network none과 양립한다. 보고서의 생성 `pytest` 파일 실행 방식은 P0에서 채택하지 않는다. host의 `pytest`는 사람이 작성한 고정 harness/회귀 테스트만 collection한다.

## 5. 승인과 감사

- 활성화와 원본 복귀는 각각 최종 운영자 승인을 요구한다. fallback 승인으로 failback을 승인한 것으로 해석하지 않는다. failback 준비는 인증된 `POST /admin/runs/{run_id}/failback/prepare` 요청으로 freeze/drain/HWM/sync/reconcile을 수행하며 UI에 주문 일시 중단을 알린다. 이는 원본 복귀 승인 자체가 아니다. exact 대조 완료 뒤 `approve-failback`이 HWM·reconciliation hash·epoch를 확인하고 최종 복귀를 승인한다.
- 승인에는 candidate/spec/evidence/catalog/runtime image/test/security policy/report hashes, run ID, gate epoch, actor, 발급/만료 시간, action을 묶는다. 활성화 승인에는 운영자가 검토한 실제 `verification_report_sha256`을 포함한다. UI에서 실제 값을 검토할 수 있어야 한다.
- stale state·변경된 hash·사용된 승인·다른 action·만료·잘못된 actor/token은 거부한다. 버튼 비활성화만으로 보호하지 않고 API에서 재검증한다.
- 관리자 API는 loopback, 고정 operator auth, CSRF/Origin·Host 검증, CORS 기본 거부를 적용한다. localhost와 Compose 내부 주소만으로 인증을 대신하지 않는다.
- 배포 직전 hash를 재확인하고 smoke/probe 통과 후 gate를 연다. startup 실패는 `FALLBACK_ACTIVE`로 기록하지 않는다. 승인 재사용 없이 새 검사/후속 명시 승인을 요구한다.
- append-only audit event에 sequence, event ID, run/incident/candidate, 이전/다음 state, actor, reason, UTC timestamp, correlation ID와 artifact hashes를 기록한다. 상태 변경과 audit 기록은 같은 trusted DB transaction에 둔다.
- 로컬 append-only DB/hash chain은 host 관리자의 삭제·재작성을 방지하는 외부 공증이 아니다. 무결성 확인에 도움이 되는 감사 증거로만 표현한다. raw prompt/응답은 key·token을 제거한 제한 자료로 저장한다.

## 6. 단일 쓰기·트랜잭션·동기화

### 6.1 Admission과 drain

- 고객의 모든 쓰기는 한 trusted gateway를 거친다. primary와 fallback을 직접 노출하지 않는다. `PRIMARY/NONE/FALLBACK` 중 하나의 admission만 유효하다.
- gate 변경은 persistent epoch와 단일 프로세스 mutex로 직렬화한다. 각 요청에 admission epoch/target/상태를 기록한다. 여러 Uvicorn worker/복수 gateway는 P0에서 금지한다.
- controller는 gateway의 typed `WorkflowCommand` API로만 recovery state·승인·audit·freeze/sync 상태를 변경한다. gateway가 expected revision CAS·허용 전이·동일 SQLite transaction audit를 집행한다. controller의 직접 SQLite 쓰기는 허용하지 않는다.
- primary PostgreSQL의 `service_write_fence` singleton row가 `epoch/mode`를 가진다. **모든 정상 주문 transaction**은 이 row를 `FOR UPDATE`로 잠그고 `PRIMARY`+해당 epoch를 확인한 뒤 주문을 commit한다. 일반 쓰기 경로를 우회하는 endpoint/DB role을 허용하지 않는다.
- mode 변경 전 신규 입장을 막고 진행 중 요청을 drain한다. worker 검증 후 SQLite commit 직전에도 epoch와 active candidate를 확인한다. 검증 시점의 stale ticket으로 commit하지 않는다.
- fallback 전환은 gateway admission close→primary fence를 `NONE`으로 바꾸는 PostgreSQL transaction 완료→gateway mode `NONE` 저장과 drain 확인→임시 활성화 승인/검사 확인→FALLBACK open 순서다. fence 변경은 기존 writer row lock을 기다리므로 이전 정상 transaction이 끝나기 전에 완료됐다고 처리하지 않는다.
- primary readiness 회복만으로 일반 주문 쓰기를 열지 않는다. 인증된 failback 준비 요청→fallback admission 닫기→진행 중 주문 종료→frozen high-water mark 확정→동기화·대조→최종 원본 복귀 승인→primary admission 개방 순서다. 최종 승인 전에 미정인 HWM을 초기 준비 요청에 서명했다고 주장하지 않는다.
- SQLite gate와 PostgreSQL commit 사이에 전역 원자성은 없다. primary 요청 응답 timeout은 실패 확정이 아니라 `UNKNOWN_COMMIT`이다. durable in-flight 기록과 같은 idempotency key를 유지한다. 늦은 primary commit을 fence/drain할 수 없으면 fallback 쓰기를 열지 않는 fail-closed 정책을 적용한다. 따라서 P0의 장애 범위는 primary 앱/process/readiness 장애이며 PostgreSQL과 control path는 살아 있어야 한다. DB 전체 또는 네트워크 분단 장애는 차단 상태로 남기며 P1 연구 범위다.
- primary fence NONE 확인 후 read-only internal intent resolver로 unknown key/digest를 조회한다. 결과는 COMMITTED/ABSENT/CONFLICT이며 ABSENT는 원본에 자동 주문을 생성하지 않는다. 해결하지 못한 `unresolved_unknown_primary_keys`가 남으면 exact reconciliation/최종 복귀를 허용하지 않는다.
- 재시작 시 gate는 `NONE`에서 시작하고 미완료 요청·DB 상태·현재 candidate·동기화 상태를 복원/검증한 뒤 운영자 확인으로 재개한다. 단순히 저장된 `FALLBACK` 값을 읽어 즉시 주문을 받지 않는다.

### 6.2 주문 수락과 idempotency

- 응답 성공은 DB commit 완료 뒤에만 보낸다. fallback order와 Outbox event는 같은 SQLite DB의 한 transaction으로 insert한다. `orders`만 남거나 `outbox`만 남는 상태를 허용하지 않는다.
- SQLite 연결마다 foreign key/busy timeout 등 설정을 적용하고 실제 값을 조회한다. WAL을 쓰면 로컬 파일시스템만 사용하고 `synchronous=FULL`을 기본으로 한다. DB가 locked/full/read-only/corrupt이면 수락 성공을 응답하지 않는다.
- key는 주문 의도 1건에 대해 client/gateway가 발급하고 primary→fallback 재시도에서도 유지한다. 사고별 새 key를 만들어 동일 주문 의도를 복제하지 않는다.
- canonical request digest와 가격/catalog/spec version을 기록한다. 같은 key+같은 digest는 기존 결과 반환, 같은 key+다른 digest는 409 conflict 및 감사 기록이다. `ON CONFLICT DO UPDATE`로 기존 주문을 새 payload로 덮어쓰지 않는다.
- 타임아웃 후 client가 새 key를 임의 생성하면 사용자 의도 중복을 완전히 막을 수 없다. P0 UI는 제출 key를 확인될 때까지 보관하고 재시도에 재사용한다. 의미적으로 같은 주문의 자동 dedup을 과장하지 않는다.

### 6.3 재동기화와 대조

- sync는 at-least-once 전달, DB unique+digest+receipt transaction으로 한 key의 저장 효과를 유지한다. 네트워크의 exactly-once 전달로 설명하지 않는다.
- primary는 sync transaction에서도 fence row를 `FOR UPDATE`로 잠그고 `NONE`+expected epoch를 확인한 뒤 주문 insert 또는 동일 digest의 기존 주문 선택과 `source_event_id` receipt insert까지 commit한다. fence 잠금을 commit까지 유지하므로 원본 재개가 진행 중 import와 경합해 먼저 열리지 않는다. commit 후 ACK 유실이면 같은 event/key로 재전송한다.
- primary에 원래 저장된 동일 key/digest 주문이 있으면 그 주문에 receipt를 연결한다. source가 `primary`였다는 이유로 별도 fallback 주문을 추가하지 않는다. key/event 재사용의 digest 충돌은 quarantine하고 자동 override하지 않는다.
- fallback의 `synced_at`은 유효한 durable receipt를 확인한 뒤에만 기록한다. 임의 200/202나 잘못된 event ID/order digest를 완료로 처리하지 않는다.
- receipt의 `primary_order_ref`를 gateway에 보존해 fallback reference→원본 reference를 연결한다. CLOSED 이후에도 기존 fallback reference 주문 조회가 사라지지 않도록 한다.
- 동결 시점의 high-water mark 이하 전체 source key·request/order digest·가격/catalog version·Outbox/receipt와 target을 대조한다. **실제 source/target payload에서 digest를 각각 재계산**해 저장 digest와도 비교한다. 저장 digest 컬럼끼리의 동일성이나 count/key set만으로 통과시키지 않는다.
- mismatch·해결되지 않은 unknown commit·미수신 receipt가 1건이라도 있으면 primary 일반 admission을 열지 않는다. 증거를 보존하고 `SYNC_FAILED` 또는 동등한 blocked state로 유지한다. 성공 시 frozen fallback을 유지한 채 primary fence를 `PRIMARY`+새 epoch로 변경한 다음 gateway PRIMARY를 연다. fence 개방은 expected mode/epoch를 조건으로 한 CAS이며 stale controller 요청은 거부한다. 고객 쓰기는 이 순서 전에는 재개되지 않는다.
- 원본 삭제/수정, 자동 충돌 덮어쓰기, 실패 주문 폐기, 실패를 숨기기 위한 reset은 금지한다. 수동 해결도 별도 승인과 변경 이유·전후 hash를 남긴다.
- local SQLite backup은 SQLite backup API 또는 정지 후 일관 snapshot을 사용한다. 열린 WAL DB의 `.db`만 복사하는 방식을 백업으로 간주하지 않는다. reset은 fixture DB만 대상으로 하며 프로젝트 path/volume label을 검증한다.

## 7. 실패 복구 정책

| 실패 | 자동 처리 | 재개 조건 |
|---|---|---|
| 모델 timeout/rate limit/refusal/불완전 구조화 출력 | transport 재시도 없음; 역할별 최대2회·job 최대6요청/2candidate·600초 내 재요청, invalid spec 미승격 | 유효 출력 또는 운영자가 명시 선택한 recorded mode; 자동 backend/모드 전환 없음 |
| 로컬 모델 digest 변경/remote model/usage 위반 | 새로운 가중치로 추론하거나 오류를 정상 후보로 승격하지 않음; 실패 기록 보존 | 모델·설정·출처 확인 후 별도 새 job |
| static/test gate 실패 | candidate reject; 정상처럼 표시하지 않음 | 새 candidate·새 검사·새 승인 |
| worker timeout/OOM/프로토콜 오류 | 요청 실패, commit 안 함; 반복 시 admission 닫기 | 원인 해소와 재검증 |
| 주문 commit 후 응답 유실 | 같은 key 조회/재시도 | 같은 digest 기존 주문 반환 |
| sync/ACK 유실 | bounded retry, pending 유지 | durable receipt+전수 대조 |
| controller/gateway 재시작 | fail closed, 기존 DB/artifact 보존 | 미완료 요청 해소, gate/epoch 재확인, 사람 확인 |
| hash·payload·receipt mismatch | quarantine, 자동 수정 안 함 | 원인 분석 및 별도 수동 해결 승인 |
| Docker unavailable/정책 미지원 | 생성 코드 실행 금지 | preflight가 실효 격리를 확인한 뒤 재시도 |

recorded generation은 검증 가능한 과거 모델 응답과 candidate를 다시 materialize하여 현재 검사/승인을 거친다. live 모델 생성 성공으로 집계하지 않는다. 합성 fake adapter 결과도 실제 모델 호출 결과와 명확히 구분한다.

상위 설계의600초 목표는 `generation_requested`부터 VERIFIED/reject까지 generation 자동 job에 적용한다. 현재 Phase4 구현은 source job 시작부터 GENERATED draft/reject까지 최대600초이고 미구현 Phase5 검증에 deadline을 연결하는 작업은 남아 있다. 장애 감지·사람 승인 대기·임시 서비스 운영 기간·failback은 포함하지 않는다. 동기 HTTP는 남은 시간의 I/O timeout과 monotonic 검사를 사용하지만 blocking I/O·서버 추론을 정확한 총 wall 시각에 강제 취소한다고 보장하지 않는다. 늦은 응답은 승격하지 않으며 timeout을 서버 작업 종료 증거로 사용하지 않는다.

향후 검증은 container별 최대30초이며 여러 bounded job을 generation deadline 안에서 수행한다. failback job은 별도60초 budget을 갖고, 미완료 pending은 보존하여 명시적 retry로 재개한다. 오래전에 생성한 서비스의 failback에 이미 만료된 generation deadline을 적용하지 않는다.

## 8. 구현 승인 전 필수 증거

1. `TEST_PLAN.md`의 P0 보안·트랜잭션·split-brain·ACK 유실 테스트 전부의 실제 결과.
2. worker/test sandbox inspect 및 egress/host DB·키·socket 접근 실패 증거.
3. immutable candidate가 검사부터 활성화까지 동일함을 확인한 hash chain.
4. 같은 key 10회 순차·병렬 재요청, primary 응답유실 후 fallback, sync ACK 유실의 주문/receipt 수와 digest.
5. freeze 중 기존 진행 요청과 신규 요청을 교차한 drain 시험, 재시작 후 admission `NONE` 증거.
6. 승인 없는 활성화/failback, stale 승인, tampered candidate의 거부 증거.

## 9. 공식 근거와 해석

검토일: 2026-11-12. 아래 사실에 기반해 본 프로젝트 정책을 설계했다. 정책의 안전성과 PC 성능은 별도의 실제 시험이 필요하다.

- [Docker Engine security](https://docs.docker.com/engine/security/): daemon 제어와 kernel/capability 공격 면 때문에 Docker 격리만으로 절대 안전을 주장하지 않는다.
- [Docker none network driver](https://docs.docker.com/engine/network/drivers/none/): network none은 loopback만 남기는 격리이며 HTTP로 외부 test runner가 접속하는 설계와 그대로 결합할 수 없다. 따라서 stdin harness를 선택했다.
- [docker container run](https://docs.docker.com/reference/cli/docker/container/run/): non-root/read-only/capability/resource/mount 정책은 고정 runner 인자로 구현하고 실제 설정을 inspect한다.
- [SQLite atomic commit](https://www.sqlite.org/atomiccommit.html): transaction 내부 변경의 원자성과 하드웨어/파일시스템 가정을 구분한다.
- [SQLite WAL](https://www.sqlite.org/wal.html), [SQLite PRAGMA](https://www.sqlite.org/pragma.html): WAL의 같은 host 제약, sidecar 파일과 sync 설정을 운영 정책에 반영한다.
- [PostgreSQL INSERT](https://www.postgresql.org/docs/17/sql-insert.html): unique constraint와 conflict 처리는 idempotency의 기반이며 payload 동등성·업무 의미까지 대신 판단하지 않는다.
