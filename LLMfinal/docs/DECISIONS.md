# Architecture Decisions v0.1

## ADR067 — P20–P22의 공개 일관성 피드백과 독립 테스트 범위 (2026-11-27)

P19는 실제 두 Planner 호출에서 출력 상한을 소진했다. P20은 같은 증거 지침에서 thinking을 끈 별도 버전이며 Qwen2.5-Coder Q4로 시험했다. 모델도 달라졌으므로 결과 차이를 thinking 하나의 효과로 해석하지 않는다. P20/P21의 Author는 최소 주문 금액5,000원 명세에서6,500원 주문을 거절 사례로 반복 작성했다. 실패 원문과 모든 호출을 보존하고 호스트가 상품·수량·기대 응답을 고치지 않는다.

P21은 public Spec/Catalog로 계산한 이전 사례의 합계·실제 위반 규칙·타입 오류만 다음 Author 호출에 제공한다. 최초 feedback은 빈 배열이며 Generator는 이 피드백과 독립 테스트를 받지 않는다. 원시 교환으로 피드백을 다시 유도해 request hash까지 검사하고, 실패를 새 테스트로 바꾸는 host repair는 금지한다. P21 실제 재시도도 같은 오류로 거절됐다.

P22는 명시적 opt-in `phase4-v22-single-item-tests`다. Author의 정상/업무 거절 주문 사례에만 정확히 한 품목·모든 가용 상품 ID의 enum·core 수량1~99를 적용한다. 모델이 상품과 수량을 선택한다. 실제 앱의 다품목 입력, 고정 보안/경계 사례와 독립 human oracle는 축소하지 않는다. 공개 산술 예시는 실제 상품·금액과 무관한7/60/최소50을 사용하며 복사를 금지한다. native schema와 파서 모두 동일한 범위를 강제하고 잘못된 원문은 거절한다. 단일 품목으로 독립 위반을 만들 수 없는 명세는 이 프로필의 제한이며 coverage를 줄여 통과시키지 않는다.

Planner는 P19의 증거 지침, Generator는 P18의 공개 list ABI, 공통 프레임4개와 업무 생성3파일 구분을 유지한다. 기본 P16과 과거 버전의 정확한 요청/설정을 변경하지 않는다. P22의 성공률 개선과 전체 복구는 실제 gate 전 미검증이다.

## ADR066 — P19의 명시적 로컬 추론 모드 (2026-11-27)

P18/Qwen3.5 4B는 필드·금액은 맞게 읽었지만 명시적 Features 근거를 일부 false로 선언해 BLOCKING_UNKNOWN으로 중단됐다. 상태·값을 호스트가 고치지 않는다. P19는 새 Planner 인용 지침과, 정확한 승인 tag `qwen3.5:4b-q4_K_M`에서만 `think:true`를 선택하는 별도 실제 시험이다. `tmp/qwen35-p19-thinking-capability-20261127.json`의 실제 `/api/show`는 해당 runtime에서 values=[false,true], default=true를 반환했다. 이전 P18의 think:false 표본과 섞지 않는다.

API 제어와 출력 필드는 [Ollama 공식 문서](https://docs.ollama.com/capabilities/thinking)에서 확인했다. 최종 구조화 JSON과 메타데이터만 보존하며 reasoning 텍스트는 전달·저장하지 않는다. 생성 token/시간 상한에는 해당 추론 비용을 포함하고 요청240초·전체600초·context8192·모든 검증 gate를 유지한다. 이 프로필은 해당4B의 전층GPU 배치를 사용하며 이전 모델·버전 설정은 변경하지 않는다. 더 나은 정확도나 복구 성공은 실제 시험 전 미검증이다.

## ADR065 — P17 공통 웹 프레임과 모델 생성 업무 모듈 분리 (2026-11-27)

P15/P16은 실제 새 소스를 만들었지만 금지 CSS selector와 수량·별칭 입력 누락으로 차단됐다. 원래 사용자가 허용한 고정 안전 실행 프레임워크 범위에서, 선택적 `phase4-v17-public-scaffold`는 범용 상품·별칭 폼과 스타일4파일을 공개 고정 프레임으로 제공한다. 이 파일은 신규 업무 코드라고 주장하지 않는다. 프레임에는 pickup/table/allergy 이름, 필수 여부, 업무 금액·수량 값, pack 선택자, 테스트가 없다.

LLM은 계속 `routes.py`의 페이지 dispatch·활성 필드/필수 여부/표시명 문맥, `validation.py`의 증거별 실제 Python 업무 규칙, `mapping.json`을 새로 작성한다. 고정 template는 모델이 작성한 필드 문맥을 렌더링한다. 생성 응답의 공통4파일은 schema enum과 사후 일치 검사로 동결하고 원문 그대로 기록한다. 호스트가 실패 소스나 기대값을 고치지 않는다. 통계·발표에는 파일7개와 새 업무 모듈3개/고정 프레임4개를 구분한다. UI 전체의 창작성이나 완성형 사이트7파일을 모두 AI가 발명했다는 표현은 사용하지 않는다.

P17은 명시적 `--compact-prompt-version`으로 선택하며 P16 기본값·이전 출력·프로토콜을 유지한다. 보안·독립·oracle·원래600초 gate는 그대로다. 고정 프레임이 있어도 필드나 업무 검증이 틀리면 활성화할 수 없다. 새 P17 A/B의 실제 실행 통과는 별도로 측정한다.

## ADR064 — 로컬 추론의 캐시·실행 해시 구분 및 P15 GPU 예산 (2026-11-27)

`generate_local`은 승인 모델의 캐시 manifest와 전체 blob을 검증한 뒤, API adapter에는 승인된 distribution manifest SHA를 전달한다. Ollama 0.40.16이 source-manifest layer를 추가한 로컬 tag 파일 SHA와 `/api/tags`가 제공하는 원래 distribution SHA가 다르게 나타난 실제 실패를 수정한다. 두 값을 실행 요약에 별도로 보존하며 adapter의 매 호출 exact pin 검사와 원격 모델 거부는 유지한다. 명시적 사용자 pin은 바꾸지 않는다.

새 prompt `phase4-v15-bounded-runtime`의 로컬 transport는 context8192·무절단·기존 토큰/시간 상한을 유지하고 `num_gpu=20`을 사용한다. 이 PC의 GTX1050Ti4GB에서 기존 `num_gpu=99`가 free VRAM보다 큰 전층 offload를 강제한 로그가 근거다. GPU 공유 메모리 사용량과 성능 개선은 별도 실제 관측 전 미검증이며, 더 빠르다는 결과를 가정하지 않는다. 과거 P14 이하의 설정과 원시 기록을 변경하지 않고 P15 설정 SHA를 별도 audit 정책으로 결합한다. 코드·독립 테스트·업무 값은 계속 모델이 작성하고 검증 실패 출력은 수정해 통과시키지 않는다.

ADR001–024는 Phase0 설계 채택 기록이며 이후 ADR은 실제 개발·환경 검증에서 추가했다. 최초 기준일2026-11-12, Phase2/3 후속 결정일2026-11-16 KST. 결정 자체가 전체 runtime 검증 완료를 뜻하지 않으며 실제 결과는 VERIFICATION을 따른다. 변경 시 새 ADR로 이전 결정을 supersede하고 계약/소비자/테스트/시연을 함께 수정한다.

| ADR | 결정·근거 | 포기/연기 대안과 비용 | 재검토 조건 |
|---|---|---|---|
| 001 | 음식 주문 1도메인, 합성 정보, 결제/재고 보장 없음 | 범용 복구·외부 API는 검증 공간/부작용 증가 | 도메인 1개 실제 완주 후 |
| 002 | 실제 Planner/Test Author/Generator 3 LLM 역할 | 9개 LLM agent는 비용/오류/handoff 증가; 결정 가능한 단계는 코드 | 측정된 추가 역할 효용 있을 때 |
| 003 | 고정 gateway+별도 network-none 생성 worker, DB 권한 분리 | 생성 FastAPI router를 trusted writer와 같은 프로세스에 import하면 scanner 우회 시 DB 장악 | 강한 remote sandbox 연구 |
| 004 | Test Author는 closed JSON TestPlan DSL 작성 | 임의 Python pytest는 추가 untrusted 실행/패치/결과 위조 면 증가. DSL 표현력 제한은 수용 | 필요한 assertion이 현재 DSL로 표현 안 될 때 검토 |
| 005 | primary PostgreSQL + gateway SQLite/outbox | 모두 SQLite는 이종 저장소 연구 증거 약화; 임시까지 Postgres는 로컬 운영 부담 증가 | 일정 위기면 정확성 유지 범위의 단순화 별도 ADR |
| 006 | 단일 gateway admission + primary PG row-lock fence | 화면 write-freeze만으로 direct/late primary writes 못 막음; 분산 합의/active-active는 과도 | multi-host 지원 시 프로토콜 재설계 |
| 007 | P0 원본 APP 장애, PG/control 생존 전제 | PG 접근 불가 시 fence 증명 불가. 가용성보다 무결성 우선, fallback 차단 | 별도 fencing infra 도입·검증 후 |
| 008 | global client key + canonical request/order digest + receipts | key UNIQUE만으로 상이 payload 충돌/ACK 불명 중복을 못 구분 | 취소/수정/재고 등 외부 효과 추가 시 |
| 009 | 임시 activate와 최종 primary return 승인 분리, artifact-bound | 모델 판단·단순 승인 bool·버튼만으로 권한 처리 금지 | 조직 인증/다중 승인 P2 |
| 010 | failback prepare→freeze/HWM/sync/exact→최종 복귀 승인 | 보고서처럼 초기에 승인받고 아직 모르는 HWM에 결합했다고 할 수 없음. prepare는 인증된 주문 중단 작업, return이 최종 승인 | 자동 복귀가 필요할 때 별도 위험 평가 |
| 011 | P0 Jinja 관리자·호스트 trusted Python, primary/PG Compose | React/Vite·모든 서비스 container화는 npm과 Docker socket 전달 복잡성 | P0 E2E 안정 후 React P1 |
| 012 | 고정 의존성 이미지·digest, 생성 때 install/build 없음 | network-none build에 dependency fetch 요구하는 모순 제거; 자유 package 생성 제한 | 지원 기능 추가가 lock 변경을 정당화할 때 |
| 013 | Docker는 로컬 연구 격리 계층, production 보안 증명 아님 | microVM/gVisor·remote runner는 PC 환경/일정 부담 | 공개 서비스/실제 데이터 전에 필수 재검토 |
| 014 | LIVE/RECORDED/FAKE 명시, 녹화 결과 재검증 후 사용 | replay를 새 생성으로 집계하면 평가 무효 | 없음, 영구 연구 정직성 기준 |
| 015 | generic static+spec-configurable deterministic 두 baseline | generic form만 비교하면 약한 비교군. 설정형 baseline은 과제에서 AI 필요성 반박 가능 | 최종 평가 protocol 동결 전 비교군 검토 |
| 016 | A/B 개발 예시와 E1/E2/E3 holdout 분리, 9→30 fresh runs | 공개 예시를 unseen이라고 부르거나 seed로 모델 결정성 주장 금지 | 예산 부족 시 실패/표본한계를 투명하게 축소 보고 |
| 017 | SQL audit+hash chain, 서명 공증 주장 없음 | Prometheus/Temporal/Redis는 P0 불필요; local admin 변조 방지는 별도 infra 필요 | 다중 사용자 운영 요구 시 |
| 018 | Phase0 문서/빈 폴더/문서검증만 작성 | 보고서 Phase0 scaffold의 runnable compose/API를 이번에 구현하지 않음 | 사용자가 Phase1 명시 요청할 때 |
| 019 (025로 대체) | 최초 대상은 기존 공개 `somi0712/project` | 인증 계정의 쓰기 권한이 없어 게시 실패. 최초 대상·승인 이력만 보존 | 현재 대상은 ADR025 참조 |
| 020 | 미래 모델 ID·가격은 설정/실측 capability probe 후 freeze | 최신 모델명/단가 추정으로 설계 고정 금지; API credentials 요구는 Phase4 opt-in 시 | account 모델 접근·budget 확인 시 |
| 021 | PG host loopback5433, frozen candidate 단일 ro bind, runner VERIFY/SERVE guard 구분 | port 없음+host접속/ro root에 사후copy/검증전 verified 요구의 실행 불가능성 교정 | Phase1/5 smoke로 실제 확인 |
| 022 | gateway typed WorkflowCommand가 state/approval/audit의 원자 저장 주체 | control 별도 SQLite나 무정의 내부수정은 단일 transaction 가정과 충돌 | 다중 control writer 요구 시 |
| 023 | read-only primary intent resolver, actual payload digest 재계산, receipt ref mapping | 재시도 없는 UNKNOWN_COMMIT/저장 digest 유지 변조/원본 ref 변경 사례를 놓치지 않음 | Phase7 failure tests로 검증 |
| 024 | 생성 job600초와 failback job60초 분리, 승인에 verification report hash 포함 | 운영자 대기 후 원본 run deadline 소진/검사보고 바꿔치기 방지 | 실제 처리량·비용 측정 후 versioned tuning |
| 025 | 공개 `as01094490637-maker/PLAN-B-FACTORY`를 새로 만들고 Phase0 문서만 게시 | 사용자가 인증 계정으로 대상 변경 후 새 공개 저장소 생성·게시를 명시 승인. 기존 sch-gradai/korea-lead의 내용은 변경하지 않음 | Phase1 구현·서비스 배포·다른 원격 변경은 승인 범위에 포함되지 않음 |
| 026 | 후속 계속 요청을 Phase1 로컬 구현으로 적용하고 `packages/contracts/`를 기계 기준으로 승격 | API/DDL/전이·JSON Schema를 같은 패키지에서 관리. DTO guard는 내부 관찰값이며 wire command로 호출자가 안전 판정을 공급하지 않음 | 승인/실행의 진위 집행은 이후 handler 단계에서 구현·검증 |
| 027 | Phase1 primary는 liveness200/readiness503의 health 전용 앱 | 주문을 구현하지 않았는데 ready=true라고 표시하지 않음. 고정 Docker image/CI smoke도 같은 기대값 사용 | 실제 DB/주문 기능이 구현되는 Phase2에서 readiness 조건 교체 |
| 028 | Python3.12.13·uv0.11.8·uv.lock/runtime hash lock·setuptools80.9.0 pin·LF 고정 | 깨끗한 환경에서 의존성·schema·fixture bytes 재현. .gitattributes는 hash를 깨는 Windows CRLF 변환 방지를 위한 Phase1 재현성 설정 | lock/계약 변경 시 export·반례·재설치·패키지 검사 |
| 029 | Docker가 없으면 오프라인 작업은 끝내되 Phase1 전체는 완료로 표시하지 않음 | 파일/YAML 검증으로 Docker Compose/실효 격리·PG 동작을 통과했다고 주장하지 않음. 기존 Phase1 지침의 환경 gate 유지 | Docker Desktop Linux engine 준비 후 실제 config/build/smoke가 통과해야 Phase2 가능 |
| 030 | 후속 다음 진행 요청으로 WSL/VirtualMachinePlatform과 서명된 WSL/Docker Desktop을 준비하되 재부팅·약관은 사용자 작업 | per-user WSL2 backend, distro 추가 없음, 자동 재시작/약관 수락 flag 없음. 설치 완료와 실제 engine 검증을 구분 | 사용자가 재부팅·Docker 최초 실행을 완료한 뒤 로컬 Linux engine의 실제 gate 확인 |
| 031 | primary host port를 `PRIMARY_HOST_PORT`로 설정하고 이 PC는18001 사용, loopback/container8000 유지 | 재부팅 후 OS 제외 범위7937–8436으로8001 bind가WinError10013. OS 예약 삭제 대신 host mapping만 조정; Linux CI 기본8001 유지 | Phase2 이후8000/8002/8003 예시도 예약 여부를 확인하고18000/18002/18003 등 실제 소비자 URL과 함께 설정 |
| 032 | 고정 신뢰 primary/PG의 project bridge는 `internal: false`, 생성 worker는 기존 `network=none` | internal-only bridge에서 healthy/요청 port는 있어도 실효 port가 비어 host 접근 실패. 별도 proxy 추가보다 P0 신뢰 경계에 맞는 일반 bridge 선택. 신뢰 서비스의 outbound는 차단하지 않음을 명시 | primary/PG egress 격리가 필요해지면 별도 검증된 proxy/firewall. worker를 trusted bridge에 연결하거나 LAN bind하는 대안은 금지 |
| 033 | Phase1 commit edcb94d 이후 사용자 계속 요청에 따라 Phase2 정상 primary/gateway만 추가, 무설정 primary health profile 유지 | 기본 scaffold를 주문 가능하다고 바꾸지 않고 명시적 runtime 설정/Compose overlay로 선택. LLM·detector·fallback·승인·sync는 구현하지 않음 | 실제 복구 기능은 별도 Phase3–7 요청과 gate를 거칠 때 |
| 034 | primary_regular은 SELECT+고정 SECURITY DEFINER submit 함수 EXECUTE, controller/observer 역할 분리 | app에 임의 table DML을 주는 구현을 제외. 함수는 pg_catalog search_path·fully-qualified 테이블·PUBLIC EXECUTE revoke, fence FOR UPDATE를 commit까지 보유 | sync_role·운영 migration은 별도 구현/권한 검증. bootstrap은 빈 disposable local fixture만 허용 |
| 035 | gateway sole writer+durable PENDING/UNKNOWN journal, NONE 부팅·revision CAS·bounded drain, token 목적 분리 | memory-only in-flight 또는 retry 실패로 과거 unknown 삭제 금지. 고객 조회는 합성 key 보유 증명만 제공하며 실제 계정 인증을 주장하지 않음 | read-only intent resolver/운영 승인 controller는 이후 단계; 실제 개인정보 도입 전 인증 재설계 |
| 036 | catalog 정규형 hash와 evidence raw byte hash 구분, 정확한 order digest object 고정, S0/S1은 validation component부터 구현 | raw evidence 변경과 semantic catalog 동일성을 같은 hash로 혼동하지 않음. baseline 화면/활성화/sync나 연구 수치는 아직 없음 | hash/규칙 확장 시 소비자·schema·테스트 갱신; 전체 baseline 평가는 공통 writer/sync 구현 후 |
| 037 | Phase2 commit3e3a3e3 이후 사용자 계속 요청으로 Phase3 detector·fence-close·evidence 준비만 구현 | 기본2초 간격3회 실패/3회 회복, stable 표시는 개방 권한 아님. 별도 dev flag/fault capability와 고정 scenario로 실제 앱503을 주입하며 shell/DB stop 인자 제외 | LLM/생성/실행은 별도 Phase4/5 gate 이후; detector interval/threshold 변경은 protocol에 기록 |
| 038 | Phase3 run/command/state/audit도 기존 gateway SQLite에 저장하고 workflow handler만 한정 확장 | controller 별도 DB는 원자성·sole writer 가정을 깨므로 제외. create/transition/append·CAS/dedup/one-active·실제 fence/registry guard, 서버 audit metadata 유지. 미래 activation/sync 명령501 | 이후 handler는 각 Phase의 실제 guard/테스트와 함께 확장. events 첫100개 한계와 미구현 pagination을 숨기지 않음 |
| 039 | gateway/control restart는 close/drain·unfinished RECOVERY_REQUIRED, monitor pending retry3회·오류 보존 | healthy probe만으로 자동 재개하거나 반복 restart로 동일 상태의 self-transition을 기록하지 않음. 오래된 command 결과는 현재 snapshot의 대체물이 아님 | 수동 recovery resolver/승인 구현 전 blocked run 자동 해제 금지 |
| 040 | fixed3 UTF8 evidence·raw hash·24h freshness, 새 UUID registry·manifest-last·read-time rehash | 빈 source .gitkeep만 예외. timestamp 진위·Windows host admin 격리·전체 atomic filesystem snapshot을 주장하지 않음. runtime fresh pack은 실제 GET/문서 읽기의 별도 합성 snapshot이며 원본 fixture/AI 생성 통계는 보존 | 이미지/추가 artifact/다른 freshness/강한 filesystem 경계는 별도 검증·정책 version 필요 |

ADR031의 `${VAR:-default}` 동작은 [Compose 공식 interpolation 문서](https://docs.docker.com/compose/how-tos/environment-variables/variable-interpolation/)를 확인했다. ADR032의 실패는 로컬 실측과 [Moby maintainer 설명](https://github.com/moby/moby/discussions/53256)에 부합한다. [Docker bridge 공식 문서](https://docs.docker.com/engine/network/drivers/bridge/)도 일반 bridge의 outbound와 port publishing을 설명한다. 이는 generated worker의 격리 완화 근거가 아니다.

## Phase4 추가 결정 2026년 11월 19일

| ID | 결정 | 근거와 보장 범위 | 다음 조건 |
|---|---|---|---|
| 041 | 기존 고정 httpx lock으로 Responses REST adapter를 구현하고 SDK 의존성을 추가하지 않음 | HTTPS endpoint 고정, tools 없음, store=false, 역할별 단일 요청, 숨은 retry 없음. 구조화 JSON 뒤에도 Pydantic·근거·업무 일관성 검사를 수행 | 모델 ID·가격표·계정 권한·실제 응답 호환성은 live 검증 필요 |
| 042 | Phase4는 명시적 소스 생성 CLI/job이며 gateway의 CONTEXT_READY 이후 전이를 확장하지 않음 | caller bool을 근거로 SPEC_READY/GENERATED를 승인하는 shortcut 금지. 기존 gateway/PG 쓰기 차단과 권한을 보존 | 후속 controller 연계 시 실제 artifact registry guard와 상태 CAS를 함께 구현 |
| 043 | Phase4 CandidateDraft는 source-only이며 NOT_VERIFIED로 동결 | Phase5 worker image가 없어 GenerationManifest.runtime_image_digest를 가짜/0/primary digest로 채우지 않음. 7파일 hash·catalog/spec·call binding은 실제 bytes에서 계산 | 실제 worker digest·static/dynamic gate 확보 후 GenerationManifest와 VERIFIED 승격 |
| 044 | RECORDED는 같은 frozen run의 exact request만 재생하고 다른 run으로 자동 rebind하지 않음 | RecordedExchange에 원 요청·원 call·원시 출력·기록 시각 보존. 새 재생 call은 RECORDED/source exchange SHA로 구분. 로컬 hash는 provider 발급의 암호학적 증명이 아님 | 다른 run 재생은 원 identity·재결합 규칙·모든 hash 재검증을 별도 설계 |
| 045 | LIVE의 예산·가격·모델은 명시적 설정이며 이 단계는 실제 지출 승인으로 간주하지 않음 | UTF8 bytes/schema+보수적 framing과 출력 상한으로 요청 비용 예약. usage 결측은 null/예약 유지. 모델 반환 ID와 가격 모델 불일치 차단 | 승인한 비용 한도·실행일 가격·API 키 없이는 모델 smoke를 실행하지 않음 |

구조화 응답의 요청 형식과 refusal/incomplete 처리는 [공식 Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs), REST 요청 계약은 [공식 Responses reference](https://developers.openai.com/api/reference/resources/responses/methods/create)를 확인했다. 기존 runtime/dependency lock을 수정하지 않는다. Phase4의 새 CLI·프롬프트·오프라인 테스트 및 기존 CI의 phase4 marker 포함을 이 단계의 변경 범위로 명시한다.

## 무료 로컬 모델 경로 2026년 11월 20일

| ID | 결정 | 이유와 경계 | 검증 조건 |
|---|---|---|---|
| 046 | 유료 API는 보류하고 Ollama/Qwen3 4B를 기본 실제 추론 경로로 사용 | 사용자 요청에 따라 키·카드·토큰 청구 없이 기존 PC에서 실행. 공식 공개 weights와 runtime만 사용하고 OLLAMA_NO_CLOUD=1, loopback origin 고정 | 다운로드 전체 SHA와 실제 모델 digest·버전 확인, 실제 A/B 생성 관측 전 성공 선언 금지 |
| 047 | LIVE/RECORDED/FAKE는 생성 모드, backend provenance는 별도 축 | 로컬 실제 추론을 FAKE로 잘못 집계하지 않음. 요청·응답·settings SHA·가중치 digest를 결합하고 로컬 replay에도 원 provenance 유지 | 원본 local usage 누락은 null 유지, OpenAI source 검증을 느슨하게 하지 않음 |
| 048 | 신뢰된 OllamaAdapter에만 외부 provider fee 0 정책 적용 | pricing 미설정이나 모델 응답의 자기선언으로 cloud 예산을 우회할 수 없음. 호출6/역할2/600초·byte/token cap·독립성은 동일 | metered cloud는 기존 가격·키·승인 필요. 전력·하드웨어 비용은 이0원 측정에 포함하지 않음 |
| 049 | decoder schema에 host identity·기존 requirement ID enum을 추가 | 작은 모델의 run/hash/ID 전사 오류를 줄이며 업무 규칙/코드 자체를 host가 대신 생성하지 않음. prompt version phase4-v2-local로 분리 | 모델 출력은 여전히 같은 Pydantic·근거·독립 test·coverage 검증 필요, hidden oracle 공유 금지 |
| 050 | 원본 개발 증거를 역사 시각의 고정24h 정책으로 무결성 확인한 뒤 새 합성 snapshot 생성 | 원본 bytes/hash/capture 시각 보존, 새 시각은 fixture 읽기/생성 시각이며 최신 운영 사실이 아님 | EvidenceCollector/load_context 실제 호출, 원본 불변·링크/경로/변조 거부 테스트 |
| 051 | 명시 Instruct tag/digest와 8192 context·q8 KV·FA·GPU 요청을 선택하고 runtime0.40.16으로 제한 | 최초 Thinking2507/16K 시험은 cold load41.2초·약6tokens/s·2회120초 timeout으로 거절. 모델·메모리 설정을 수정 | 새 Instruct blob 전체SHA·실제 로드·출력·A/B gate를 다시 검증. GPU 요청값을 실제 적재/속도로 주장하지 않음 |
| 052 | 공개 generated ABI와 TestPlan의 단일-action/빈 fixture 의미를 모델 호출 전에 명시 | routes/mapping/form 및 HTTP 오류가 불명확하면 독립 Test Author와 Generator가 서로 다른 계약을 추정. 현재 DSL에 없는 sequence/setup·잘못된 시간·catalog version 변경을 임의로 만들지 않음 | runtime 데이터 scaffold·공개 prompt의 계약 일치, 고정 harness가 별도 malformed/idempotency/sequence 테스트 담당. 테스트 expected값으로 자동 preseed 금지 |

v4 단계의 prompt는 `phase4-v4-public-errors`였다. v2는 identity decoder 보강, v3는 ABI scaffold, v4는 공개 HTTP/DSL 상태 의미를 보강했다. 최초 실제 timeout run의 v3 입력을 덮어쓰지 않는다. RECORDED는 exact request이므로 prompt가 달라진 재생은 거절되며 필요하면 해당 버전 checkout을 사용한다.

2026-11-21 후속 ADR053: 실제 Instruct/v4 Planner2회가 각각1689/1616 output tokens를 반환했으나 rule kind/parameter/target의 교차 제약을 위반해 거절됐다. v5(`phase4-v5-typed-planner`)는 일반 교차 제약을 decoder anyOf에 노출하고 원문의 one-based 줄 번호를 제공한다. 필수 여부·업무 규칙 값·코드 본문은 모델이 계속 생성한다. 테스트나 정답 파일을 모델에 제공하거나 출력을 수작업 보정하지 않는다. local 요청별240초/전체600초를 선택하고 비local의120초 상한은 유지한다. 새 설정과 prompt의 결과는 기존 v4 표본과 분리한다.

ADR054: v6의 wire JSON key order와 settings SHA를 결합했지만 실제 소형 진단에서 서버가 schema key를 다시 정렬하는 것을 관찰했다. 실제 출력 순서를 강제했다고 주장하지 않는다. v6 기록 재현용 transport는 보존하고 v7 이후는 canonical transport를 사용한다. 성공 명세의 원인을 key ordering 하나로 단정하지 않는다.

ADR055: 저사양 로컬 실험의 중복 TestPlan 생성을 제한하기 위해 새 job은 최대8사례로 좁힌다. decoder·공개 계약·post-validation에 같은 cap을 적용한다. 일반 wire TestPlan의100사례 상한과 과거 녹화 읽기는 유지한다. 고정 보안·무결성·oracle 사례를 이8개로 대체하지 않는다.

ADR056: 입력 없는 catalog_get의 고의적 실패를 같은 closed DSL에서 표현할 수 없는데도 모든 feature의 negative label을 요구하던 모순을 수정한다. 모든 feature는 정상 동작, 모든 business rule은 정상·거절 사례를 요구한다. 동시에 catalog200·known-page200/unknown404·empty-order-get404·새 submit201/거절422 및 status/error 대응을 강제해 허구의 기대값을 차단한다. 핵심 malformed-input/보안 실패는 별도 고정 harness에서 검사한다. 이는 테스트 생략을 통한 통과가 아니라 표현 가능한 API 계약으로의 수정이다.

ADR057: exact quote 존재만으로 field 의미가 뒷받침되지는 않는다. v8부터 필드 인용의 P0 영문 이름 일치, 명시적 No-field 제외, required/optional 충돌을 추가 검사한다. v9는 해당 field를 실제 언급한 원문 줄을 검색해 literal citation 후보로 제공하고 decoder에서도 그 묶음을 결합한다. 후보에는 부정·선택 문구도 그대로 남는다. host는 필드의 채택·필수 여부·업무 값이나 생성 코드를 대신 결정하거나 모델 출력을 보정하지 않는다. 이 제한된 어휘 검사는 일반 자연어 entailment 증명이 아니다.

ADR058 (2026-11-23): 선택적 `compact-local-v1` profile과 `phase4-v10-compact-transport`를 추가해 모델이 같은 identity·필드·required-rule 구조를 반복 전사하는 부담을 줄인다. Planner는 고정 field 상태·feature 지원 여부·nullable constraint 값·인용·unknowns를 직접 선택하고, host는 이 선언을 기존 `RecoverySpec`에 기계적으로 컴파일한다. required-field 규칙은 모델의 required 상태와 같은 인용에서만 만들며 금액·수량·시간을 영문에서 추론하거나 보정하지 않는다. Generator의 정확한7개 path-key/content 객체도 내용 문자열의 UTF-8 bytes·CRLF를 바꾸지 않고 기존 `GenerationOutput.files`로 옮긴다. 원시 RoleReply/RecordedExchange를 보존하고 canonical artifact는 별도 해시한다. 공통 wire DTO/export67개와 Test Author의 canonical DSL은 그대로 유지한다.

`excluded`에는 자체 인용이 필요하며 그 인용의 명시적 required/optional 문구와 충돌하면 거절한다. `not_evidenced`는 인용·검색 후보가 모두 없어야 한다. 포함된 필드·규칙의 기존 근거 검사, job 최대8 authored cases, 독립성, 정적·격리 gate와 두 승인도 유지한다. 일반 자연어 entailment나 오류 수정 기능을 host에 부여하지 않는다. compact LIVE는 신뢰된 로컬 Ollama에만 허용하며 P10 RECORDED는 원 local LIVE provenance/runtime/exact request를 검증한다. 과거 canonical 실패를 새 profile로 바꿔 성공으로 집계하지 않는다.

일반 CLI·GenerationPipeline의 기본 profile은 기존 P9 `canonical`이고 로컬 시험 helper만 `compact-local-v1`을 기본으로 전달한다. model 기본값은 아직 이전 Instruct tag이므로 선호 시험 대상 `qwen3.5:4b-q4_K_M`은 model/digest를 명시한다. manifest SHA256 `d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04`와 모든 layer SHA의 설치 검증을 마쳤으며, 이 결정의 승인·설치 준비 기록 당시에는 **새 모델/P10 실제 시험을 아직 실행하지 않았다.** 이후 실행한 P10의 인용 불일치 거절도 [검증 기록](VERIFICATION.md)에 별도로 보존한다. 실제 출력·자원·A/B gate 결과에 따라 재검토하며 Phase4 완료나 Phase5 진입을 선언하지 않는다.

ADR059 (2026-11-23): P10의 두 Planner 응답은 긴 catalog JSON 원문 인용을 정확히 전사하지 못해 `EVIDENCE_QUOTE_MISMATCH`로 거절됐다. 출력 원문을 고치는 대신 같은 `compact-local-v1`의 새 prompt version `phase4-v11-exact-refs`에서 일반 EvidenceRef도 실제 artifact/locator/quote literal 묶음으로 제한한다. 원문 content의 path·bytes·SHA를 검증하고 비어 있지 않은 줄을 원래 순서대로 최대64개 제공하며 긴 줄은 원문 첫240 codepoint만 그대로 인용한다. normalized catalog 객체를 쓰지 않으므로 시간 표기와 구두점도 원문 그대로다. 기존 field별 좁은 인용 후보, 모델의 상태·값 선택, 원시 응답 불변과 모든 후속 gate를 유지한다.

이는 제한된 원문 검색과 인용 결합이며 feature/constraint의 의미적 타당성이나 실제 생성 성공을 보장하지 않는다. 전체128KiB 요청 상한을 넘으면 거절하고 입력 본문·문맥을 몰래 자르지 않는다. P11은 Planner 요청에만 추가 지시를 붙이며 기존 P10 지시문 파일·schema·입력 재구성을 보존한다. `make_request(..., prompt_version=...)`와 parser는 P10/P11을 구분해 과거 녹화에 새 제약을 소급 적용하지 않는다. 이 결정 당시 새 compact job은 P11이고 일반 canonical 기본값은 P9로 유지했다. 후속 변경은 ADR060, 실제 결과·Phase4 gate 상태는 [검증 기록](VERIFICATION.md)에서 별도 판정한다.

ADR060 (2026-11-23): 실제 P11 Test Author는 공개 status/error 대응과 requirement tag를 반복 전사하면서 두 번 거절됐다. 현재 `phase4-v12-compact-tests`는 같은 compact profile의 Test Author에 catalog/cart/confirmation expected, valid_order request/expected, frozen rule별 rejection request/expected를 요구한다. host는 네 framework case와 rule별 한 case의 공개 action/page/ID/tag 및 identity만 기계적으로 붙인다. 모델은 모든 주문 입력과 expected를 작성하고 host는 잘못된 값이나 테스트를 고치지 않는다. native schema와 parser는 공개 UI200/null/0, 주문201/null/1, rule 거절422/BUSINESS_RULE_VIOLATION/0 프로토콜을 강제한다. `4+rule 수≤8`만 지원하며 초과는 기존 `TEST_PLAN_JOB_CASE_LIMIT`으로 중단한다.

이 coverage는 고정 metadata에 따른 선언이며 의미적 정확성·rule별 단독 위반·source/test context 격리의 증명이 아니다. P12 A의 소스·요청 검토에서 서로 다른 두 규칙을 동시에 위반한 사례와 경계값을 잘못 거절한 사례, 생성 코드의 가격·필수 필드 결함을 발견했다. 생성 코드 실행 검증은 아직 없으며 원문과 NOT_VERIFIED 상태를 보존한다. 이를 Phase5 검증을 통과한 것으로 표시하지 않는다. Spec+Catalog만으로 정상·단독 위반 여부를 확인하는 사전검사는 Phase5 고정 harness의 검토 사항이며 아직 구현하지 않았다. 고정 보안/core/human oracle 검사를 축소하거나 host가 테스트 입력을 대신 선택하는 대안은 채택하지 않는다.

P12는 P11 Planner 본문·exact-ref 규칙을 유지하고 P10/P11 Test Author의 원 schema·지시문을 보존한다. parser/replay는 P10/P11/P12의 정확한 source version으로 검증하며 과거 응답을 새 raw 형식으로 재해석하지 않는다. wire DTO/export67개와 canonical 기본 P9 경로도 유지한다. 실제 A/B 생성·의미 차이·문맥 분리 gate가 확인되기 전에는 Phase4 완료나 Phase5 구현 진입을 선언하지 않는다.

ADR061 (2026-11-23): P12 B의 모델이 명시적 제외 필드나 전용 item SQL table 부재를 blocking unknown으로 선언한 관찰에 따라 `phase4-v13-platform-abi`에서 기존 공개 host 책임을 system 지시에 재명시한다. core items는 product_id/quantity이며 가격·idempotency·저장·DB mapping은 host가 담당한다. excluded/비필수 필드와 금지된 결제·연락처의 부재 자체는 필수 업무 미확정이 아니지만 실제 필수 규칙의 미해결·충돌은 계속 blocking이다. pickup_window도 enabled pickup_time과 명시적 start/end 근거에서 모델이 선택해야 한다.

Generator에는 catalog product_id 기반 정수 가격 계산, 항상 존재하는 nullable field 값 검사, 기존 uppercase 오류 code pattern, render_page order null 및 엄격한 RouteResult context allowlist를 재명시한다. 예시 업무 값·완성 코드·private oracle를 제공하거나 출력을 고치지 않는다. 모델은 모든 업무 상태·값·코드를 계속 결정하며 별도 검증을 통과해야 한다.

P13은 Planner/Generator system 지시 뒤에만 문구를 추가한다. input bytes·artifact hash·response schema는 P12와 같고 P12/P13 Test Author는 같은 지시문·schema·compiler를 사용한다. P10/P11/P12의 정확한 재구성을 보존하고 원시 실패를 새 version으로 고쳐 쓰지 않는다. 의미 사전검사는 아직 Phase5 계획 사항이며 현재 실제 A/B gate가 미완료인 동안 Phase5 구현·성공을 선언하지 않는다.

ADR062 (2026-11-23): 7B Coder의 P13 B는 Planner/Test Author 반환 뒤 Generator가 business rule ID만 구현했다고 선언하고 네 feature ID를 누락해 두 번 `UNRESOLVED_REQUIREMENTS`로 거절됐다. `phase4-v14-requirement-status`는 모든 frozen feature/rule ID를 required key로 하는 status 객체를 요구한다. 모델이 implemented/unresolved를 직접 선택하고 host는 이 값만 기존 두 배열로 나눈다. 누락·미지 key와 잘못된 state를 거절하고 기본 implemented를 채우거나 unresolved를 승격하지 않는다. 파일 내용과 원시 실패도 그대로 보존한다.

동시에 Generator system 지시에 공개 argument type 모양을 명확히 한다. order.items와 catalog.products는 list, 동적 값은 order.fields이며 WorkerRequest에 spec의 field metadata가 있다고 가정하지 않는다. 필요한 metadata는 frozen spec을 보고 생성 소스가 선언한다. accepted는 errors가 비었을 때만 true이고 RouteResult context allowlist는 그대로다. 업무 값·예시 정답 코드·private oracle를 제공하거나 결과를 고치는 대안은 사용하지 않는다.

P14는 기존 profile/version 재구성, P13/P14 Planner ABI, P12–P14 Test Author 형식과 모든 후속 gate를 유지한다. 완전한 status 선언은 구현의 진실성이나 authored test의 의미·단독 위반 여부를 증명하지 않는다. 해당 검사는 별도 Phase5 과제이며 아직 gate를 통과했다고 표시하지 않는다. 실제 P14 A/B 결과는 [검증 기록](VERIFICATION.md)에서 원문·모델 digest와 함께 별도 기록한다.

### ADR063 — P0 고정 Docker CLI와 private 단일 NDJSON invocation (2026-11-23)

기존 ARCHITECTURE의 SDK transport 선택을 **고정 Docker CLI 절대 경로+argv**로 대체한다. ADR003의 worker 분리, ADR012의 신뢰 이미지, ADR013의 격리 한계와 승인·데이터 무결성 정책은 그대로다. 현재 PC에서 CLI/Engine29.9.3, Linux engine, API1.56/min1.40 및 `npipe:////./pipe/dockerDesktopLinuxEngine`을 read-only 조회했다. 프로젝트의 SDK/pywin32/requests 의존성은 설치·lock되어 있지 않다. [공식 SDK 의존성](https://raw.githubusercontent.com/docker/docker-py/7.2.0/pyproject.toml)과 [Windows pipe 구현](https://raw.githubusercontent.com/docker/docker-py/7.2.0/docker/transport/npipesocket.py)을 검토했으며 SDK의 shutdown은 방향과 무관하게 pipe 전체를 닫는다. SDK가 불가능하다는 결론이 아니라, 현재 P0에서 별도 named-pipe framing/수명 관리를 추가하는 부담을 줄이는 선택이다.

broker는 registry ID와 VERIFY만 받고 모델/caller에게 image/path/mount/command/환경·권한 옵션을 주지 않는다. 명시한 로컬 pipe, credential/proxy 자동 주입이 없는 sterile Docker config, 자식 환경 allowlist와 shell 없는 고정 argv를 사용한다. create → 시작 전 실제 inspect → non-TTY start -a -i → bounded 동시 수집 → 종료 inspect/remove를 따른다. [공식 CLI stream 코드](https://github.com/docker/cli/blob/master/cli/command/container/hijack.go)의 비TTY stream 분리와 [start 코드](https://github.com/docker/cli/blob/master/cli/command/container/start.go)를 근거로 선택하되, 설치 바이너리의 실제 I/O/취소/정리는 신뢰 probe로 별도 검증한다. CLI 조기 종료·timeout도 container 종료 증거가 아니므로 label+ID 소유권을 확인해 kill/inspect/remove하고 미정리 자원을 보존·보고한다. 무제한 communicate/capture는 금지한다.

private `WorkerInvocation`은 정확히 `{request:WorkerRequest,expected_file_sha256:exact7map,candidate_sha256}`이며 전체 UTF-8 JSON+LF≤128KiB다. broker가 typed DTO를 한 frame으로 직렬화하고 worker는 bounded LF frame 하나를 읽어 EOF 대기 없이 한 번 처리한다. 같은 frame의 중복 key/비유한 수/trailing JSON은 거절한다. stdin은 worker 종료까지 열어 두며 추가 invocation은 실행하지 않고 폐기한다. 닫힌 뒤 미래에 도착할 bytes까지 검출·거절한다고 주장하지 않는다. 응답은 공개 WorkerResponse NDJSON 한 건≤256KiB(LF 포함), stderr≤64KiB다. public wire DTO/export67개는 바꾸지 않는다.

worker는 registry 유래 기대 hash와 읽은7개 파일의 실제 bytes/크기로 candidate SHA를 확인하고 **검증한 그 bytes**만 container 안에서 실행·파싱한다. Jinja는 같은 bytes의 DictLoader를 사용하며 다시 disk를 여는 import/loader로 검증 후 경합을 만들지 않는다. routes는 정확한 공개 WorkerRequest dictionary만 받으며 가상 request.fields나 spec metadata를 삽입해 생성 코드의 ABI 오류를 보정하지 않는다. host에서 생성 Python/template를 실행하지 않는다. 단일 candidate RO bind, non-root/RO root/network none/cap-drop/CPU·메모리·PID·tmp 상한과 원래600초 deadline도 유지한다.

이 결정은 **설계 변경**이다. 실제 A/B source gate 통과와 Phase5 행동·보안 gate는 구분한다. 생성 코드에 앞서 고정 신뢰 probe로 열린 stdin에서의 정상 응답, 분리/초과 출력, 조용한 timeout, 시작 전 inspect 거절, CLI 실패 뒤 정리를 확인해야 한다. 그 전에는 CLI/worker가 검증됐다고 표시하지 않는다. 후속 지침은 [Phase5 실행 프롬프트](PHASE_5_PROMPT.md), 내부 framing의 기준은 [CONTRACTS §4.1](CONTRACTS.md#41-phase5-private-transport-설계--adr063-아직-미구현)다.

공식 근거와 PC 사양, 실행 명령, 무료 대안의 제약은 [무료 로컬 실행 안내](FREE_LOCAL_BUILD.md)에 기록한다. 11/19의 유료 시험 보류는 유지하며 이번 무료 실제 추론 허용과 구분한다. 앞 단계의 실제 검증을 통과하면 사용자의 최종 완성 요청 범위에서 다음 단계를 순차 구현한다. 유료 서비스·원격 배포·운영자 최종 승인으로 권한을 확대하지 않는다.

## 기술 위험과 마감 절충

- 줄일 것: React/이미지 해석/외부 배포/범용 기능/관측 스택.
- 줄이지 않을 것: 실제 모델 생성 증거, source/test 분리, 격리, 두 최종 승인, DB fence, key/digest/receipt, E2E 보존 검증.
- 11/24 E2E 실패 시 11/25 새 기능을 추가하지 않고 P0 결함만 수정한다. 11/27 이후 demo freeze. 부족한 실험은 수치를 꾸미지 않고 표본 수와 한계를 적는다.
- 소규모 반복 실험은 창업 적합성·production SLA·일반적 코드 안전성·비용 절감의 증거가 아니다.
