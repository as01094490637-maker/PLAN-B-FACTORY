# Phase4 소스 생성 파이프라인 사용과 경계

이 단계는 frozen evidence에서 세 역할의 명세·독립 TestPlan·후보 소스를 생성·검사·동결한다. 생성 코드를 실행하거나 보안 통과·활성화·주문 보존을 인증하지 않는다. 실제 모델 호출 전에는 오프라인 구현만으로 Phase4 gate 완료를 선언하지 않는다.

현재 상태(2026-11-23): 사용자는 유료 API 보류를 유지하면서 무료 로컬 모델로 실제 개발을 계속하도록 요청했다. P12 dev_a에서 실제 로컬 세 역할이 소스7파일을 새로 생성했지만 소스·authored TestPlan의 정적 결함을 발견했고, B 명세는 blocking unknown으로 중단됐다. **Phase4 실제 A/B gate는 미완료이며 Phase5는 시작하지 않았다.** 생성물은 NOT_VERIFIED다. 실제 P10 실패 응답의 RECORDED 재생도 같은 실패를 재현했으며 성공 프로그램 재현과 구분한다. 유료 OpenAI 호출과 기존 A/B 합계 US$2 제안은 승인되지 않았다. 설치·현재 compact 실행법은 [FREE_LOCAL_BUILD.md](FREE_LOCAL_BUILD.md), 개별 관측은 [VERIFICATION.md](VERIFICATION.md)를 따른다.

## 입력과 결과

- 입력은 Phase3 `EvidenceCollector`가 게시한 registry root, run UUID, 기대 bundle SHA다. `load_context`는 하나의 검증된 read에서 원문 bytes와 CatalogSnapshot을 얻는다. 기본24시간 freshness를 임의로 늘리거나 수업 fixture의 날짜를 바꿔 실제 증거로 사용하지 않는다. `generate_local.py`의 별도 합성 snapshot은 현재 운영 증거라는 주장을 하지 않으며 원래 fixture hash·시각·출처를 `evidence-origin.json`에 보존한다.
- job마다 새 UUID와 새 `generation_workspace/<run_id>/<job_id>/`를 사용한다. spec.json, 별도 tests_generated/test_plan.json, 요청별 exchanges/01–06.json, candidates/<candidate_id>/generated/... 및 draft.json, report.json을 보존한다. 부분 실패도 덮어쓰거나 삭제하지 않는다.
- 후보 source wrapper는 `phase4-source-1` CandidateDraft이고 NOT_VERIFIED다. 파일 hash·명세·catalog·call binding을 신뢰 코드가 계산한다. `GenerationManifest` 및 VERIFIED는 실제 image digest와 Phase5 gate가 있어야 생성할 수 있다.
- gateway의 권위 상태는 CONTEXT_READY에 머문다. 이 CLI는 원본 쓰기/임시 쓰기/승인/상태 전이 API를 호출하지 않는다. 현재 control monitor가 생성 CLI를 자동 실행하지도 않는다.

## 역할 입력과 재시도

Planner는 EvidenceBundle+한정 원문+catalog를 받는다. Test Author는 frozen spec+catalog+공개 DSL만, Generator는 같은 spec+catalog+공개 함수 계약만 받는다. Generator에는 독립 TestPlan 및 oracle의 내용과 hash를 주지 않는다. 역할마다 별도 stateless 요청이며 tool·previous_response_id·공유 대화가 없다.

Planner/Test Author는 각각 최대2회, Generator는 최대2후보, 총 요청은 최대6회다. refused/timeout/HTTP 오류/invalid schema도 모두 요청 수를 소비한다. 근거 quote와 locator, spec/catalog/run binding, required-field 일관성, blocking unknown, TestPlan 정상·거절 coverage, exact7파일 및 requirement coverage를 검사한다. 구문 파싱은 실행/보안 인증이 아니다. blocking unknown은 다음 역할로 넘기지 않는다.

자동 생성 job 기한은 시작부터 최대600초다. Phase4는 GENERATED draft에서 멈추며 후속 검증이나 승인 대기 동안 기한이 새로 시작된다고 주장하지 않는다. 실제 E2E의 generation→VERIFIED 기한 연결은 Phase5에서 구현·검증한다.

local 요청별 상한은240초, 비local은120초다(기본 유료 경로90초). 로컬의 큰 응답에 맞춘 설정이며 모든 요청은 남은 job600초 안에 끝나야 한다. Phase4에서 소스가 생성돼도 안전한 실행·활성화 승인을 의미하지 않는다.

동기 httpx client는 호출 시작의 남은 시간을 각 I/O timeout에 적용하고 underlying 응답 chunk 및 호출 전후에 monotonic 기한을 검사한다. 기한을 넘긴 응답은 후보로 승격하지 않는다. 다만 이미 blocking 중인 DNS/connect/read를 정확한 총 wall 시각에 강제 취소하는 경계는 없어, I/O의 엄격한 전체 wall 종료를 보장하지 않는다. 로컬 endpoint도 이 제약이 있다. transport가 요청을 재시도하지 않으며 재시도 횟수와 총 기한은 pipeline이 관리한다. HTTP timeout만으로 서버에서 진행 중인 추론이 취소됐다고 가정하지 않는다.

## 명시적 실행 모드

공통 명령 형식은 다음과 같다. 아래 `<...>`는 사용자가 실제 registry·ID·파일을 넣어야 하는 표시이며 실행 결과가 아니다.

### 무료 로컬 LIVE

설치·모델 pull·관리 대상 서버 시작은 [로컬 실행 절차](FREE_LOCAL_BUILD.md)에 따라 따로 수행한다. 생성 CLI는 모델 설치나 서버 교체를 자동 수행하지 않는다. 기본 모델은 Thinking 전용 가중치를 가리킬 수 있는 `qwen3:4b` alias 대신 `qwen3:4b-instruct-2507-q4_K_M`를 명시한다. `think:false`만으로 가중치 종류가 바뀐다고 가정하지 않는다.

```powershell
uv run --locked python -m apps.control_plane.generation `
  --mode LIVE --backend ollama --allow-local `
  --registry-root <registry> --run-id <uuid> --bundle-sha256 <sha256> `
  --model qwen3:4b-instruct-2507-q4_K_M --model-digest <설치한-실제-전체-64hex-digest>
```

`--model-digest`는 알려진 설치 가중치를 명시적으로 고정할 때 사용한다. 생략해도 adapter가 최초 tags 조회의 실제 digest를 고정하고 매 call 직전 재확인한다. 태그가 없거나 가중치가 바뀌면 조용히 다른 모델로 전환하지 않는다. version/tags/chat의 고정 loopback endpoint만 허용하고 외부 host·cloud tag/metadata·proxy·redirect·credential·도구는 사용하지 않는다.

로컬 호출은 실제 추론이므로 mode `LIVE`, backend `ollama_local`이다. 신뢰된 `OllamaAdapter` 타입만 외부 provider fee를0으로 기록한다. provenance 문자열이나 모델의 자기 선언으로 이 가격 정책을 선택할 수 없다. `InferenceProvenance`에 runtime version·model digest·실제 설정 hash를 보존하며 미보고 token/cache/response ID는 null이다. 전력·기기 비용은 측정하지 않았다. 로컬 모드에 `--allow-live`, `--exchange`, 가격·지출 옵션을 같이 넣으면 거부한다.

### FAKE와 RECORDED

```powershell
uv run --locked python -m apps.control_plane.generation --help

uv run --locked python -m apps.control_plane.generation `
  --mode RECORDED --registry-root <registry> --run-id <uuid> `
  --bundle-sha256 <sha256> --model <원래-모델-ID> `
  --exchange <원래-job/exchanges/01.json> `
  --exchange <원래-job/exchanges/02.json> `
  --exchange <원래-job/exchanges/03.json>
```

RECORDED는 원 call이 LIVE인 녹화만 허용한다. exact request와 원 run/spec/bundle/hash/model/prompt 버전이 다르면 차단하고 UUID나 hash를 몰래 수정하지 않는다. 원문·원 call ID/기록 시각과 새 재생 report의 시각·source hash를 함께 보존한다. 로컬 source도 원 provenance·0 provider fee 정책·record/reply binding 검증을 거쳐야 하며, cache 측정이 null이라는 이유로0을 만들어 원 기록을 바꾸지 않는다. 새 provider token은0이지만 이는 원 추론의 실제 token 수가0이었다는 뜻이 아니다.

FAKE 응답은 `--mode FAKE`로만 주입한다. FAKE/RECORDED에서는 키를 읽거나 live adapter/네트워크를 구성하지 않는다. `--backend ollama`, `--allow-local`, `--model-digest`를 붙여 local LIVE로 승격할 수 없다. 모델 장애 때 자동으로 모드를 바꾸지 않는다. timeout source의 재생과 성공 후보의 재현을 같은 결과로 집계하지 않는다.

### 유료 OpenAI LIVE — 현재 보류

다음 명령은 향후 별도 유료 호출 승인과 실제 pricing 확인 후 사용할 형식이며 현재 실행 대상이 아니다.

```powershell
uv run --locked python -m apps.control_plane.generation `
  --mode LIVE --backend openai --allow-live --registry-root <registry> --run-id <uuid> `
  --bundle-sha256 <sha256> --model <확인한-정확한-모델-ID> `
  --budget-usd <승인한-job한도-최대3> --pricing-version <확인일과-출처> `
  --input-per-million <입력-USD> --cached-per-million <캐시-USD> `
  --output-per-million <출력-USD>
```

OpenAI backend만 `OPENAI_API_KEY`를 해당 control 프로세스 환경에서 읽는다. GitHub/ChatGPT 로그인은 이 설정을 대신하지 않는다. 키는 채팅·명령 인자·프롬프트·로그·Git에 넣지 않는다. `.env` 자동 로딩도 없다. 모델을 임의 기본값으로 선택하거나 가격을 추측하지 않는다. 가격 설정 model과 requested/reported model ID의 정확한 일치를 요구하므로, alias가 다른 snapshot ID를 돌려주면 검토 후 설정을 고쳐 새 job으로 재실행한다. 무료 로컬 경로가 추가돼도 이 backend의 명시적 승인·가격·지출·키 gate는 유지한다.

유료 비용은 입력 byte/token 보수 추정과 출력 cap으로 매 요청 전에 예약하고, 실제 usage가 있으면 정산한다. usage 불명은0원으로 바꾸지 않고 비용 null과 예약을 유지한다. 이는 지정한 가격·token framing 가정에 따른 앱 예산 제어이며 공급자의 청구 한도를 보장하지 않는다. 계정별 청구·모델 지원은 유료 live preflight에서 별도 확인한다.

## 오프라인 검증과 live gate

```powershell
uv run --locked python -m pytest tests/unit tests/contract tests/integration -q -m phase4
uv run --locked python -m ruff check .
uv run --locked python -m mypy apps packages
uv run --locked python scripts/export_contracts.py --check
```

오프라인 callback/HTTP mock/합성 source는 실제 생성의 증거가 아니다. local API가 연결되거나 모델이 응답한 것만으로도 완료하지 않는다. dev_a/dev_b에서 실제 모델을 새로 호출한 provenance·근거에 맞는 서로 다른 명세·독립 TestPlan·exact7파일 후보 원문과 정보 분리를 확보해야 live gate를 평가할 수 있다. 2026-11-23까지 실제 로컬 시도에서 timeout·스키마·업무/인용 불일치로 거절된 결과를 확인했으며 A/B 생성 성공은 미검증이다. 개별 결과는 VERIFICATION §13, 현재 compact 실행법은 FREE_LOCAL_BUILD를 따른다. 실패 원문과 job은 보존하고 설정·prompt·모델 변경은 새 job으로 남긴다.

실제 행동 차이와 보안 차단은 Phase5에서 격리 실행으로 확인한다. 현재 미구현: 생성 worker/scanner/승인/임시 주문·Outbox writer/동기화/전체 E2E. NOT_VERIFIED는 배포 승인이 아니며 Phase4 미완료 상태에서 후속 Phase를 자동 시작하지 않는다.
