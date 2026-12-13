# 유료 API 없이 개발하는 로컬 실행 경로

사용자는 2026년 11월 20일 유료 API 지출 없이 실제 LLM으로 최종 프로젝트를 완성하도록 요청했다. 이 요청은 모델 자체를 가짜 응답으로 대체하라는 뜻이 아니다. 공식 공개 가중치를 PC에 내려받아 실제 추론하고, 이전에 정한 생성·독립 검증·승인·동기화 목표를 유지한다.

현재 상태: **무료 로컬 LIVE 호출을 시작했으나 Phase4의 실제 A/B gate는 미완료다.** 최초 timeout과 이후 canonical/P10/P11 거절 기록은 보존한다. P12 dev_a는7파일을 생성해 `GENERATED/NOT_VERIFIED`가 됐지만, 소스·요청 검토에서 가격·필수 필드 처리와 authored TestPlan의 의미적 결함을 발견했다. 이는 생성 코드 실행 검증이 아니다. Qwen3.5의 P12 dev_b는 `BLOCKING_UNKNOWN`으로 중단됐다. 파일 생성·선언된 coverage를 동작 검증으로 표시하지 않는다. 원시 실행 결과와 후속 모델 시험은 [검증 기록](VERIFICATION.md)에 별도로 남기며 유료 OpenAI API 사용은 계속 보류한다.

## 채택한 구성과 대안

| 경로 | 장점 | 제약 | 선택 |
|---|---|---|---|
| Ollama와 Qwen2.5-Coder 7B Q3_K_M 로컬 | API 키·카드·토큰 청구 없이 실제 추론, 다운로드 후 인터넷 없이 모델 사용 가능 | PC 메모리·속도·출력 품질을 모델·profile 조합별로 검증해야 함 | 현재 P14 시험 대상, 설치 SHA 확인 완료; 이전 Qwen3.5/Instruct 실패도 별도 보존 |
| Gemini Developer API 무료 제공 범위 | 지원 모델에서 무료 input/output 제공 | 계정·키·모델별 한도·약관·데이터 이용 조건, 서비스 정책 변경 의존 | 선택적 대안, 지금 사용하지 않음 |
| Groq Free Plan | 무료 제공 범위의 원격 추론 | 계정·키·RPM/TPM 등 조직별 한도 의존 | 선택적 대안, 지금 사용하지 않음 |
| 기존 FAKE/HTTP mock | 키 없이 기능·오류 처리 회귀 | 실제 모델 생성의 증거가 아님 | 테스트 전용 |

[Ollama 로컬 전용 설정](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features), [구조화 출력](https://docs.ollama.com/capabilities/structured-outputs), [Qwen3 4B Instruct 2507 Q4_K_M 배포](https://ollama.com/library/qwen3:4b-instruct-2507-q4_K_M), [Gemini 가격·무료 범위](https://ai.google.dev/gemini-api/docs/pricing), [Groq 한도](https://console.groq.com/docs/rate-limits)를 참고한다. 무료 한도를 넘기거나 계정·결제·인증 제한을 우회하지 않는다. 유료 서비스로 자동 전환하는 경로도 사용하지 않는다.

## 이 PC의 구성과 배치

확인한 하드웨어는 i7-8750H 6코어/12스레드, RAM 약16GB, GTX1050Ti VRAM4096MiB·compute6.1이다. 모델 다운로드와 추론의 실제 소요 시간·GPU 메모리 사용은 별도 실측으로 기록한다. 아직 측정하지 않은 성능을 보장하지 않는다.

- Runtime: 공식 `ollama/ollama` release v0.40.16 Windows amd64 portable. [Windows 공식 배치 설명](https://docs.ollama.com/windows#standalone-cli), [공식 release](https://github.com/ollama/ollama/releases/tag/v0.40.16).
- 공식 archive: `1,618,244,995` bytes, SHA256 `50fcf5ad54277f2fa5d173ebfc93bcb017adbc0c9ef2314daabc96ca9e6aa64e`. 전체 size/hash 검증 후에만 압축을 푼다. 설치 스크립트 자체는 runtime을 시작하거나 모델을 pull하지 않는다.
- 이전4B 시험의 명시적 모델 tag: `qwen3.5:4b-q4_K_M`. 설치 manifest SHA256은 `d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04`이며 로컬 manifest 파일의 SHA와 일치한다. `.local/model-download-qwen35-4b-q4_K_M/download-result.json`에 모든 layer의 전체 SHA 검증 완료가 기록돼 있다. 설치 준비 기록 당시에는 **새 모델/P10의 실제 시험을 아직 실행하지 않았고**, 그 뒤의 실제 실행 결과는 별도 기록한다. 설치 확인은 실제 추론·메모리 적재·출력 품질 검증과 구분한다.
- 이전 `qwen3:4b` Thinking 2507 및 `qwen3:4b-instruct-2507-q4_K_M`의 실패·녹화는 별도 표본으로 유지한다. `think:false`가 가중치를 다른 모델로 바꾼다고 가정하지 않는다. helper와 launcher의 model 기본값은 아직 이전 Instruct tag이므로 새 시험에서는 model과 digest를 모두 명시한다.
- 후속 P14 시험에는 `qwen2.5-coder:7b-instruct-q3_K_M`을 명시한다. manifest SHA256은 `bb739a02927ef1dd238b0fa05813c8fe1d87cc793abdfaa30349cf7265135ecf`이며 `.local/model-download-qwen25coder-7b-q3_K_M/download-result.json`에 모든 layer SHA 검증 완료가 기록돼 있다. P13에서 Planner/Test Author가 반환됐어도 Generator의 불완전한 requirement 선언으로 거절됐으므로 전체 생성 성공이나 실제 동작 통과를 뜻하지 않는다. 모델 변경 표본을 기존4B 결과와 합치지 않는다.
- 7B 모델의 이전 실제 적재에서 `/api/ps`가 size와 size_vram을 모두 `3,858,654,821` bytes, context를8192로 보고했다. 이는 서버 관찰값이며 다른 설정·PC의 적재나 일반 성능을 보장하지 않는다. P14 B는 별도 실제 시험으로 진행 중이며 완료 결과는 [검증 기록](VERIFICATION.md)에 남긴다.
- Runtime·models·사용자 데이터·로그는 gitignored `.local/` 안에 배치한다. 서버는 `127.0.0.1:11434`, `OLLAMA_NO_CLOUD=1`, 단일 모델·단일 병렬 요청이다. 계정 키나 실제 모델 API credential을 상속하지 않는다.
- 코드·의존성 lock·Docker 보안 경계는 그대로 유지한다. 공개 모델 설치는 생성 코드가 의존성을 임의 설치하는 권한이 아니다.

설치기는 `.local/ollama/v0.40.16.zip`과 같은 버전 디렉터리만 사용한다. archive가 없을 때 공식 HTTPS 배포본을 최대8 worker·8MiB range로 받고, 일치하는 자체 cache manifest 안의 부분 chunk만 재개한다. 기존 ZIP의 size/hash가 다르면 덮어쓰거나 다시 받아 숨기지 않고 실패한다. ZIP 경로 탈출·ADS·역슬래시·대소문자 충돌·link/reparse를 거부하고 기존 추출 파일은 size/CRC가 같을 때만 보존한다. 버전·URL·hash 등은 `.local/ollama/runtime.json`에 기록한다. 설치 시 인터넷·디스크가 필요하며 전역 설치·관리자 권한·레지스트리/전역 환경 변경은 수행하지 않는다.

런처의 start/status/pull/stop은 설치와 별도다. start는 archive hash와 local runtime version을 확인하고, stop은 기록한 PID·생성 시각·실행 경로·명령의 소유권이 일치하는 프로세스만 종료한다. 기존11434 listener가 관리 대상인지 불확실하면 교체하거나 종료하지 않는다. runtime 자식은 OS 실행에 필요한 제한 환경과 프로젝트 전용 home/models/temp만 받는다. loopback 및 cloud 차단 설정이 generated worker의 `network=none` 격리를 대신하지는 않는다.

## 실제 생성과 요금 기록

| 모드 | 의미 | 새 추론 | 성공 집계 |
|---|---|---|---|
| LIVE + ollama | 이번 job에서 실제 로컬 모델 호출 | 있음; timeout도 실제 시도 | 검증된 생성 결과가 있어야 성공 |
| LIVE + openai | 명시적으로 승인한 유료 원격 호출 | 현재 보류 | 현재 실험 결과 없음 |
| FAKE | 합성 callback/fixture/HTTP mock | 없음 | 회귀 테스트만 |
| RECORDED | 검증 가능한 원 LIVE 교환의 exact request 재생 | 없음 | 원 생성 성공률·fresh latency에 포함하지 않음 |

`InferenceProvenance`에 loopback origin, Ollama 버전, 모델 digest, 실제 요청 설정 hash, provider fee 정책을 보존한다. 모델 이름만 같다는 이유로 다른 가중치·설정의 결과를 같은 실행으로 취급하지 않는다. 각 call 직전 tag digest를 다시 확인하며 변경되면 POST하지 않고 차단한다. 이 provenance는 호스트가 관찰한 기록이며 악성 host 관리자나 provider의 실제 실행을 인증하는 외부 서명은 아니다.

기존 OpenAI 경로는 명시적 가격·지출·키 없이는 여전히 차단한다. 신뢰된 `OllamaAdapter`만 외부 provider fee가0인 경로로 취급하며, 호출 수·역할별 재시도·총 시간·입출력 상한은 유지한다. `cost_usd=0`은 외부 API 요금이다. 전력·기기 사용 비용까지0이라고 주장하지 않는다. Ollama가 보고하지 않은 cache token이나 응답 ID는 null로 보존한다.

로컬 모드는 `--mode LIVE --backend ollama --allow-local`로 선택하며 API 키를 읽지 않는다. `--allow-live`, 가격·지출 옵션, `--exchange`를 같이 쓰면 거절한다. FAKE/RECORDED에 로컬 backend 옵션을 붙여 실제 생성으로 승격할 수도 없다. transport는 고정 loopback의 version/tags/chat만 사용하고 proxy·redirect·도구·공유 대화 없이 요청한다.

## 선택적 compact profile과 기본값

| 진입점 | profile 기본값 | 의미 |
|---|---|---|
| `python -m apps.control_plane.generation` 및 `GenerationPipeline` | `canonical` | 기존 P9 요청·canonical DTO 출력 경로 유지 |
| `scripts/generate_local.py` | `compact-local-v1` | 로컬 시험 helper가 현재 P14 raw transport를 명시적으로 CLI에 전달 |

두 profile은 `--profile canonical` 또는 `--profile compact-local-v1`로 선택한다. compact의 현재 prompt version은 `phase4-v14-requirement-status`다. P10–P13의 지시문·schema·입력 재구성은 과거 녹화의 정확한 재검증을 위해 보존한다. P14는 이전 Planner/Test Author 형식과 ABI 지시를 유지하고 Generator의 requirement 선언을 고정 key별 model status로 바꾼다. 원문 evidence·catalog·RAG 인용 후보·frozen spec 입력과 artifact hash는 그대로 사용하고 hidden oracle나 완성 응답을 추가하지 않는다.

- Planner는 고정된 세 필드의 상태(required/optional/excluded/not_evidenced), 네 feature의 supported 여부, nullable constraint 값·인용, unknowns를 직접 결정한다. host는 선언된 상태를 canonical 필드·required-field 규칙으로 옮기고, 같은 인용과 모델이 선택한 값을 사용한다. 입력의 run/bundle/catalog identity를 붙이고 포함된 참조의 source ID 합집합을 계산할 뿐, 영문 문장에서 필수 여부나 금액을 대신 추론하지 않는다.
- Generator는 허용된 정확히 일곱 경로를 key로 하는 files 객체를 반환한다. P10–P13은 구현/미해결 ID 배열, P14는 모든 frozen feature/rule ID를 key로 하는 requirement_status 객체를 사용한다. 모델이 각 key의 implemented/unresolved를 직접 선택하며 host는 그 선언만 canonical 배열로 옮긴다. 빠진 key를 채우거나 unresolved를 implemented로 바꾸지 않는다. 내용 문자열의 UTF-8 bytes·CRLF를 보존하고 코드를 고치거나 실행하지 않는다.
- P10/P11 Test Author는 canonical `TestPlan`을 직접 반환한다. P12/P13은 catalog/cart/confirmation의 expected, valid_order의 request/expected, 각 frozen rule ID의 rule_rejections request/expected를 모델이 작성한다. host는 공개 action·page·case ID·requirement tag와 identity만 붙여 기존 `TestPlan`으로 옮긴다. 주문의 상품·수량·별칭·동적 값과 expected 객체를 대신 만들거나 고치지 않는다. 네 framework 사례와 rule별 한 거절 사례로 구성하며 `4+rule 수≤8`을 넘으면 `TEST_PLAN_JOB_CASE_LIMIT`으로 중단한다. wire DTO 최대100사례와 별도 고정 검사는 바꾸지 않는다.

원시 `RoleReply`와 `RecordedExchange`는 그대로 남고, 컴파일한 canonical artifact는 별도로 검증·해시한다. `excluded`는 적어도 한 개의 자체 인용이 필요하며 그 인용이 해당 필드를 명시적으로 required/optional이라고 하면 거절한다. `not_evidenced`는 인용과 검색 후보가 모두 없을 때만 허용한다. 포함된 필드의 기존 quote·No-field·필수 여부 검사는 계속 적용한다. 이는 제한된 P0 영문 패턴의 모순 거절이며 일반 의미 추론이나 출력 보정이 아니다.

P11의 일반 `EvidenceRef`는 원문 artifact/locator/quote의 literal 묶음 중에서만 선택한다. 각 원문 content의 path·bytes·SHA를 bundle과 확인한 뒤 artifact/줄 순서대로 비어 있지 않은 줄을 최대64개 제공한다. 긴 줄은 원문 첫240 codepoint를 그대로 인용한다. 정규화된 catalog 객체가 아닌 `untrusted_evidence.content`를 사용하므로 원문의 `+00:00`을 `Z`로 바꾸거나 구두점을 고치지 않는다. 필드별 인용은 기존의 더 좁은 후보를 유지한다. 입력 본문을 자르는 기능이 아니며 전체 요청128KiB와 문맥 초과 거절도 유지한다.

선택한 원문 조각이 해당 feature나 constraint의 의미를 충분히 뒷받침하는지는 이 literal 결합만으로 증명하지 않는다. 모델이 상태·업무 값을 선택하고 후속 독립 검사를 통과해야 한다. P10 지시문 파일은 바꾸지 않고 P11 Planner 요청에만 짧은 인용 선택 지시를 붙였으며 P12는 이 Planner 본문을 그대로 유지한다. 과거 P10/P11 녹화는 원 version으로 재구성하며 새 제약이나 raw 형식을 소급 적용하지 않는다.

P12 Test Author의 native schema는 UI200/null/0, 유효 주문201/null/1, rule 거절422/BUSINESS_RULE_VIOLATION/0 등 공개 프로토콜을 제한한다. host는 모델이 실제 반환한 expected를 검사하고 그대로 복사하며 잘못된 값을 채워 넣지 않는다. 고정 metadata에 의한 **선언된 coverage는 주문이 실제로 모든 규칙을 만족하거나 한 규칙만 위반한다는 증거가 아니다.** source/test 입력 분리도 별도의 요청·hash 감사로 확인한다.

실제 P12 A에는 pickup 누락과 최소 금액 위반이 함께 있는 거절 사례, 최소 금액과 같은 주문을 거절로 기대한 사례가 남아 있다. 이를 자동 수정하지 않으며 알려진 결함은 Phase5 검증 통과를 막아야 한다. Spec+Catalog만으로 정상 주문과 rule별 단독 위반 여부를 확인하는 semantic preflight는 Phase5 고정 harness의 검토 사항이며 아직 구현·통과했다고 주장하지 않는다. 별도 보안·core·human oracle 검사도 유지한다.

P13의 추가 system 지시는 고정 플랫폼 책임을 명확히 한다. core item은 product_id/quantity만 가지며 가격·idempotency·DB mapping은 host가 소유하므로 전용 SQL item table 부재를 업무 unknown으로 요구하지 않는다. 명시적 제외·비필수 필드나 금지된 결제/연락처의 부재도 그 자체로 blocking 사유가 아니다. 실제 필수 업무의 미확정·충돌은 계속 blocking이며 필드 상태·값은 모델이 결정한다.

Generator에는 가격을 item에서 읽지 않고 catalog의 product_id로 조회해 정수 수량과 계산할 것, 항상 존재하는 nullable field key의 membership 대신 값을 검사할 것, 오류 코드는 기존 uppercase pattern을 따를 것, 모든 render_page의 order가 null이며 RouteResult context key도 기존 allowlist만 사용할 것을 재명시한다. 업무 값·완성 코드·수정된 출력은 제공하지 않으며 이 지시만으로 올바른 동작이 검증되지는 않는다.

P14는 items와 products가 list이며 동적 값은 order.fields에 있다는 공개 타입 모양을 추가로 명시한다. WorkerRequest에는 field 정의·required_fields·rule_ids가 없으므로 필요한 metadata는 frozen spec에서 생성 소스가 선언해야 한다. accepted는 errors가 비었을 때만 true다. 모든 requirement key의 status를 요구하는 것은 누락 방지이며 구현의 진실성을 증명하지 않는다. 미해결 선언과 의미적으로 잘못된 소스는 기존 후속 gate를 통과할 수 없다.

compact LIVE는 신뢰된 로컬 Ollama 경로에만 허용하고 FAKE는 회귀 테스트에만 사용한다. P10–P14 RECORDED는 원 local LIVE provenance·지원 runtime·exact request 결합을 확인한다. 기존 canonical 녹화를 compact raw로 재해석하거나 profile/version 간에 rebind하지 않는다. 호출6회·역할별2회·600초, byte/token cap, digest 고정, NOT_VERIFIED 및 후속 격리·승인 gate는 유지한다.

## 사용 명령과 단계 검증

```powershell
uv run --locked python scripts/install_local_llm.py
uv run --locked python scripts/local_llm.py start
.venv/Scripts/python.exe scripts/local_llm.py pull --model qwen2.5-coder:7b-instruct-q3_K_M
uv run --locked python scripts/local_llm.py status
uv run --locked python scripts/generate_local.py --pack dev_a --profile compact-local-v1 --model qwen2.5-coder:7b-instruct-q3_K_M --model-digest bb739a02927ef1dd238b0fa05813c8fe1d87cc793abdfaa30349cf7265135ecf
uv run --locked python scripts/generate_local.py --pack dev_b --profile compact-local-v1 --model qwen2.5-coder:7b-instruct-q3_K_M --model-digest bb739a02927ef1dd238b0fa05813c8fe1d87cc793abdfaa30349cf7265135ecf
uv run --locked python scripts/local_llm.py stop
```

위 명령은 **재현용 실행 예시**이며 실행 완료 기록이 아니다. `pull --model`은 승인된 이전 Instruct, Qwen3.5 4B, Qwen2.5-Coder 7B의 고정 tag/pin 중에서 선택한다. 모델을 생략한 기본값은 이전 Instruct 그대로다. 7B의 기대 manifest 전체 SHA는 `bb739a02927ef1dd238b0fa05813c8fe1d87cc793abdfaa30349cf7265135ecf`다.

공개 pull 경로는 관리 중인 loopback runtime의 공식 CLI를 제한된 환경에서 호출하고 manifest 및 모든 cache blob의 전체 size/SHA를 확인한 뒤에만 model_downloaded를 기록한다. 경로·link 검사를 유지하며 모델 추론은 수행하지 않는다. 현재 설치된 7B layer의 검증은 기존 임시 다운로드 helper로 마쳤고, 새 공개 `pull --model` 명령 자체의 실제 실행은 아직 하지 않았다. 설치 자료와 새 명령의 검증 상태를 혼동하지 않는다. 모델이나 profile을 바꾼 추론은 새 job으로 분리한다.

`generate_local.py`는 기존 합성 개발 자료의 원문·무결성을 확인하고 별도 tmp에 새 합성 snapshot을 만든다. timestamp는 이번 파일 읽기 시점이며 현재 운영 서비스에서 채집한 데이터라는 뜻이 아니다. 원본 fixture와 기존 녹화는 고치지 않는다. 수작업 모델 응답·완성 예비 사이트·정답 oracle을 모델 입력으로 사용하지 않는다.

Planner/Test Author/Generator는 별도 요청이며 테스트의 내용·hash를 Generator에 넘기지 않는다. 실제 후보는 우선 NOT_VERIFIED 소스로 동결한다. Phase4 실제 생성 gate를 통과한 뒤에만 Phase5의 정적·격리 동적 검사로 진행한다. 임시 서비스 활성화와 원본 복귀에는 별도 운영자 승인을 요구한다. 전체 프로젝트의 완료 여부는 테스트·실제 주문·동기화·감사 로그 관측으로 판단한다.

## 최초 실제 관찰과 남은 gate

실제 기록: `tmp/local-generation-dev_a-44a848081f0e/summary.json` 및 그 안의 report 경로. 원 report의 UTC 시각은 `2026-11-20T05:46:18.143537Z`부터 `2026-11-20T05:50:18.220267Z`이며 시각을 재작성하지 않는다.

- backend `ollama_local`, mode `LIVE`, model `qwen3:4b`, runtime `0.40.16`.
- Planner 두 호출의 기록 latency는 각각 `120000`ms, `120014`ms이며 모두 `OLLAMA_TIMEOUT`. 최종 `REJECTED`, exit code1, `NOT_VERIFIED`다.
- spec/test plan/candidate hash와 token 측정은 null이다. 생성 후보가 없으며 모델 응답·성공 비용을 추정하지 않는다. 기록된 외부 provider fee는0이다.
- 최초 모델 digest는 `359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7`이다. 이 결과를 새 Instruct tag의 성능 결과로 사용하지 않는다.

최초 timeout 뒤의 Instruct, 후속 canonical, 새 Qwen3.5 4B/P10 및 후속 P11/P12 시험 결과도 기존 시각·원문을 보존해 [검증 기록](VERIFICATION.md)에서 구분한다. P10의 원시 JSON 인용 불일치를 수작업으로 고쳐 성공으로 바꾸지 않는다. GPU offload 요청이 실제 full-GPU 실행이나 지연 개선으로 이어지는지는 별도 실측 대상이다. dev_a/dev_b의 유효 명세·서로 다른 후보·문맥 분리 gate를 확인하기 전에는 Phase4 완료로 표시하지 않는다. authored test의 동작 의미와 생성 코드의 실제 행동 검증은 별도 Phase5 gate다. timeout이나 거절 결과를 지우거나 FAKE로 채우지 않으며 Phase5는 아직 시작하지 않았다.

## 2026-11-27 추가 관찰 — P15–P21 및 Q4 캐시 구분

위 문단들은 당시의 관측 기록이다. 이후 Phase5 worker·정적 검사·고정/독립/oracle 검증이 로컬 구현됐지만, **아래 실제 LIVE 후보 중 전체 행동 gate를 통과한 후보는 없다.** 소스 생성, 격리 검증, 승인 후 서비스 활성화, 실제 주문·동기화는 각각 별도의 완료 조건이다. P22는 이 추가 기록의 범위 밖인 진행 중 시험이며 결과를 기재하지 않는다. 상세 원시 경로·호출 latency·실패 집계는 [검증 기록 §16](VERIFICATION.md#16-p15p21-실제-실패와-무료-모델-캐시-재현-기록--2026년-11월-27일)을 따른다.

| 실제 시험 | 관측 결과 | 완료로 볼 수 없는 부분 |
|---|---|---|
| P15 A / 7B Q3 | 3회 LIVE로 후보 생성, CSS_SYNTAX 차단 | 독립·oracle 동작 사례 미실행, eligible=false |
| P16 B / 7B Q3 | 3회 LIVE로 후보 생성, CSS_SYNTAX 차단 | 정적 정책 실패로 실제 후보 실행 차단 |
| P17 B / 7B Q3 | 정적 10/10, 화면 3개 통과; fixed 22/24, authored 3/6, oracle 0/5 | 주문 validator의 list/dict ABI 오류와 별도 제어 단계 timeout, eligible=false |
| P17 A / 7B Q3 | Planner 뒤 Author 2회 계약 불일치 | Generator 미호출, 후보 없음 |
| P18 A / Qwen3.5 4B | Planner 1회 BLOCKING_UNKNOWN | 필수 feature 일부를 unsupported로 선언, 후보 없음 |
| P19 A / Qwen3.5 4B | thinking 설정에서 Planner 2회 모두 출력 4,000 token 상한 | OLLAMA_OUTPUT_LIMIT, 후보 없음 |
| P20·P21 A / 7B Q4 | 각 Planner 완료 뒤 Author 2회 계약 불일치 | 최소 금액 거절 사례가 실제로는 6,500원 정상 주문, Generator 미호출 |

P15/P16까지는 7개 파일 전체를 모델이 반환하는 방식이다. P17 이후의 공개 프레임 방식은 **4개 고정 HTML/CSS 자산과 모델이 새로 작성하는 3개 업무 모듈(routes.py·validation.py·mapping.json)**을 구분한다. 고정 자산을 신규 생성 성과로 집계하지 않는다. 자세한 책임 경계는 [프레임 연구 경계](FRAMEWORK_RESEARCH_BOUNDARY.md)에 있다. 특정 상품의 정답 코드나 숨긴 oracle를 프롬프트에 넣거나, 실패 출력의 업무 값을 호스트가 수정해 통과시키지 않는다.

### 현재 버전 선택과 자원 설정

현재 compact 기본값은 `phase4-v16-authored-contracts`다. P17–P22는 `--compact-prompt-version`을 명시하는 별도 시험이다. 앞부분의 P14 기본값 설명·명령은 당시의 재현 기록이며 현재 기본값 설명이 아니다. 과거 RECORDED 요청은 당시 prompt/version/schema/settings로 재구성하고 새 버전 제약을 소급하지 않는다.

`local_settings`의 bounded 버전은 일반적으로 `num_gpu=20`을 요청한다. 정확한 `qwen3.5:4b-q4_K_M` tag와 P18–P22 조합은 99를 요청하며, 그중 P19만 `think:true`다. 문맥 8,192, 최대 출력 4,000 token과 job 600초 상한을 유지한다. 이 숫자는 **요청 설정**이며 실제 전층 GPU 적재·성능 향상 보장이 아니다. 모델·prompt·settings hash가 다른 trial을 한 성공률이나 평균 지연으로 합치지 않는다.

### 7B Q4의 승인 배포 pin과 실제 캐시 hash

| 항목 | 확인한 값 |
|---|---|
| 승인 tag | `qwen2.5-coder:7b-instruct-q4_K_M` |
| 승인 배포 manifest SHA256 | `dae161e27b0e90dd1856c8bb3209201fd6736d8eb66298e75ed87571486f4364` |
| 현재 cache tag manifest SHA256 | `4aaba1ee422af93aad53ecbdfc8a159770cf254a9950b7a4304cf9ee3555ef31` |
| 고정 weights SHA256 | `60e05f2100071479f596b964f89f510f057ce397ea22f2833a0cfe029bfc2463` |
| weights 크기 | 4,683,074,048 bytes |

Ollama가 배포 원본 manifest를 가리키는 858-byte provenance layer 하나를 cache tag에 추가해 두 manifest hash가 다르다. `local_llm.py`는 원본 manifest의 pin·원본 구조와 추가 layer를 제외한 구조의 일치·config와 모든 blob의 전체 크기/SHA를 검증한다. Q4의 4GiB 초과 허용은 **위 tag+정확한 weights digest+정확한 크기**에만 적용하며 다른 모델의 한도를 넓히지 않는다. 검증기는 캐시나 tag를 다시 쓰지 않는다.

`generate_local.py`는 cache 검증 결과를 `verified_cache_manifest_sha256`에, 실제 호출에 요구한 승인 배포 pin을 `expected_served_model_digest`에 별도로 기록한다. P20/P21 summary와 실제 exchange provenance에서 이 구분을 확인했다. cache hash를 배포 pin 인자로 대신 넘기지 않는다. Q4 pull log의 `success`만으로 생성 코드 정확성이나 서비스 복구를 주장하지 않는다.

다음은 **향후 재현용 예시이며 이 문서 갱신 작업에서 실행하지 않았다**. 서버가 이미 켜져 있으면 중복 시작하지 않고, 같은 장비의 추론·Docker 검증은 순차로 수행한다.

```powershell
.venv/Scripts/python.exe scripts/generate_local.py --pack dev_a --profile compact-local-v1 --compact-prompt-version phase4-v21-public-feedback --model qwen2.5-coder:7b-instruct-q4_K_M --model-digest dae161e27b0e90dd1856c8bb3209201fd6736d8eb66298e75ed87571486f4364
```

실제 P20/P21은 위와 같은 Q4 배포 pin을 사용했으나 모두 실패했다. 외부 provider fee는 기록상 US$0이며 전기·장비·작업 시간 비용은 측정하지 않았다. FAKE fixture의 Docker 통합 통과는 검증 장치에 대한 증거이며 실제 모델 후보 통과를 대신하지 않는다. P17 사후 orphan의 소유권 확인·개별 정리와 `unknown_pending` 보완도 원래 실패 보고서를 보존한 별도 후속 기록이다.

### 후속 관찰 — P22 A / 7B Q4 실패

위 P15–P21 스냅샷 뒤 완료된 `tmp/local-generation-dev_a-56c0cba7e05e/`를 추가 확인했다. P22 `phase4-v22-single-item-tests`와 위 7B Q4 pin의 실제 LIVE3회는 Planner107233ms, Author79093ms/73468ms였다. Author 두 응답 모두 AUTHORED_CONTRACT_INCONSISTENT로 거절됐고 최종 REJECTED/NOT_VERIFIED, candidate=null이다. 단일 item으로 제한해 산술 오류를 줄이려던 가설은 이 한 표본에서 성공하지 않았다. 최소5000원 규칙에 rice1개5000원을 거절 사례로, tea1개1500원을 정상 사례로 작성했으며 호스트가 고치지 않았다.

후속 **P22 + Qwen3.5 4B의 별도 시험은 진행 중**이다. 7B Q4 실패를 다른 모델의 결과로 옮기거나 해당 4B 시험의 성공·실패를 미리 기재하지 않는다. 이 구분과 원시 run/job ID는 검증 기록의 P22 후속 절을 따른다.
