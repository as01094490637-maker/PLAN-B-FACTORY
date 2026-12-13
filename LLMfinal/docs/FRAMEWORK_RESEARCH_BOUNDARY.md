# 공개 고정 프레임워크와 실제 모델 생성의 연구 경계

검토일: 2026-11-27 KST. 읽기 전용 독립 검토의 스냅샷이다. 이 문서는 구현 계약이나 gate 결과를 대체하지 않는다. 판단 기준은 최초 사용자 요구, AGENTS, PRD, ARCHITECTURE, CONTRACTS, SECURITY와 ADR065이며, 실제 결과는 원시 기록과 검증 보고서를 따른다. 앱·모델·서버는 이 검토에서 실행하거나 수정하지 않았다.

## 1. 판정과 필요한 증거

**P17의 고정 자산 사용은 원래 허용된 안전 프레임워크 범위에 조건부로 부합한다.** 공통 폼은 상품과 모델이 작성한 필드 메타데이터를 반복 렌더링하며, 특정 복구 명세의 업무 금액·수량·필드 채택을 대신 결정하지 않는다. `routes.py`, `validation.py`, `mapping.json`은 동결 Spec에서 모델이 새로 작성한다. 다만 소스가 존재한다는 사실만으로 요구사항 충족이나 복구 성공이 증명되지는 않는다.

| 원래 요구 | 현재 소스에서 확인한 책임 분리 | 아직 실행으로 증명할 것 |
|---|---|---|
| 실제 업무 규칙 생성 | Generator가 validation.py에 Python 규칙 작성, host는 실패 응답을 수리하지 않음 | 명세별 정상·거절·경계 입력에서 독립 oracle와 같은 결과 |
| 실제 화면 필드 생성 | routes.py가 활성 필드 name/label/required 목록 작성, 고정 Jinja가 목록 렌더링 | A/B 및 미공개 변형에서 채택·제외·필수 필드가 실제 입력 폼과 일치 |
| 일부 라우트 생성 | routes.handle이 공개 page_id ABI에 맞춰 template/context 반환 | 생성 route의 필드 문맥과 dispatch가 실제 사용됨; host가 pack별 context를 주입하지 않음 |
| 미리 만든 완성 사이트로 위장 금지 | 4개 공통 자산은 공개 입력·schema enum·파서 동일성 검사로 고정 | 발표·실험에 3개 모델 업무 모듈과 4개 고정 자산을 분리 표시 |
| 독립 검증 후 승인 | 고정·생성 독립·oracle·보안·격리 gate가 별도 | 모든 실제 gate 통과와 artifact-bound 승인 이전에는 활성화 불가 |

`page_id`와 template ID는 의도적으로 고정된 프로토콜이다. 이 프로젝트의 route 차별성은 새로운 임의 URL 발명보다 **증거에 맞는 route context와 업무 동작의 실제 코드 생성**에 있다. 임의 경로·의존성·DB 권한 생성으로 연구 범위를 넓힐 필요는 없다. 반대로 routes.py가 무의미한 고정 전달자이고 host가 모든 증거별 필드·업무를 계산한다면 원래 생성 목표를 충족했다고 볼 수 없다.

## 2. 실제 구현 근거와 고정/생성 경계

검토한 소스:

- `apps/control_plane/generation/public_framework.py`: 상품·별칭·동적 필드 반복 폼, 공통 확인 문구, CSS 4파일. pack selector나 pickup/table/allergy 이름, 업무별 금액·수량 값은 없다.
- `prompts/phase4/generator_scaffold_compact.md`: 공개 고정 4파일과 실제 작성할 3개 업무 파일을 명시한다.
- `apps/control_plane/generation/compact.py:make_request`: P17/P18에서 public_framework를 Generator 입력으로 제공하고 4개 내용의 schema enum을 고정한다.
- 같은 파일의 `parse_output`: `GENERATED_FRAMEWORK_MISMATCH`로 내용 차이를 거절한다. 고정 자산을 응답 뒤 조용히 덮어써 수리하지 않는다.
- `apps/generated_runtime/contracts.py`: GeneratedMapping의 필드·필수 필드·rule ID와 Spec 일치, RouteResult context allowlist를 검증한다. 이것만으로 생성 Python의 실제 의미가 옳음을 증명하지는 않는다.
- `docs/DECISIONS.md:ADR065`: 파일7개와 새 업무 모듈3개/고정 프레임4개를 구분하는 결정이 이미 명시돼 있다.

| 파일 | P17/P18의 출처 | 신규 생성 성과에 포함 |
|---|---|---|
| generated/routes.py | 모델이 Spec에서 dispatch·필드 문맥 작성 | 예, 실제 내용·동작 차이 확인 필요 |
| generated/validation.py | 모델이 업무 규칙 구현 | 예, 독립 행동 검증 필요 |
| generated/mapping.json | 모델이 필드·필수·rule mapping 작성 | 예, 구조화 선언이며 Python 코드와 구별 |
| generated/templates/index.html | 공개 고정 프레임 | 아니오 |
| generated/templates/checkout.html | 공개 고정 프레임 | 아니오 |
| generated/templates/confirmation.html | 공개 고정 프레임 | 아니오 |
| generated/static/generated.css | 공개 고정 프레임 | 아니오 |

공통 상품 수량의 `min=0`, `max=99`, 별칭 길이 등은 공개 플랫폼 입력 한계다. 명세별 최대 수량 규칙으로 바꿔 주장하면 안 된다. 더 작은 업무 한도는 생성 validator가 검사해야 한다. 향후 플랫폼 한도를 벗어난 증거는 불명확/미지원으로 거절하고, 고정 UI의 임의 상한으로 증거를 잘라 적용하지 않는다.

공통 input은 현재 text 중심이다. 모델이 screen field를 생성했다는 주장은 **필드의 선택·표시명·필수 여부와 실제 제출**까지에 한정한다. 모델이 독창적 화면 구성이나 field type별 최적 위젯까지 만들었다고 표현하지 않는다. 타입·시간 범위의 의미는 validator에서 검증하고, 위젯 개선은 별도 UI 계약 변경으로 다룬다.

## 3. 경계가 무너지는 변경과 방지 검증

아래는 제안 검증이며 이 문서 작업에서 실행하지 않았다.

| 위험 | 통과해야 할 구체 검증 |
|---|---|
| dev_a/dev_b 이름에 따른 완성 코드 선택 | host 프레임·컴파일러·worker에 pack ID/known rule value 선택자가 없음을 검토; 같은 pack ID에 새로운 유효 값으로 새 LIVE 생성 |
| host가 모델 실패를 업무 코드로 보정 | 원시 RoleReply 파일 내용과 materialized 3모듈의 UTF-8 byte/hash 대조; 재시도는 새 응답과 실패 이력 보존 |
| 고정 UI가 실제 생성 필드보다 우선 | routes 필드에서 enabled 하나 제거·excluded 하나 추가한 변형을 별도 실패 fixture로 격리 검증; host가 자동 복원하면 실패 |
| mapping 선언만 맞고 validator는 무효 | validator를 항상 accepted로 바꾼 보안 fixture를 독립 oracle가 차단; 선언/AST 차이만으로 성공 처리 금지 |
| 내부 테스트 정답이 Generator로 유출 | Generator exact request에 TestPlan/private oracle/expected input 부재 확인; Test Author 문맥에는 생성 소스/수정 이력 부재 확인 |
| 규칙을 동시에 위반해 원인 검증 실패 | 한 번에 한 업무 규칙만 위반한 입력과 경계 바로 아래·같음·바로 위 검증 |
| host primary validator가 업무 판단을 대체 | generated validate 응답으로 업무 수락 여부가 결정되는지 확인; host는 공통 DTO·가격·권한·저장 무결성 담당 |
| route 파일은 생성됐으나 쓰이지 않음 | routes context가 렌더링에 전달되고 폼 필드/필수 속성이 달라지는지 격리 결과와 실제 브라우저로 대조 |
| 주문 접수 없이 확인 화면만 성공 | 승인 후 HTTP 주문→SQLite order+outbox commit→receipt까지 관찰; Phase5 harness의 모의 order_count_delta를 실주문으로 집계 금지 |

알려진 두 명세를 반복 튜닝한 결과는 개발 결과다. 일반화 검증에는 프롬프트·공통 프레임·정책을 먼저 동결한 뒤 사람이 별도로 준비한 미공개 지원 범위 내 명세가 필요하다. 미지원 규칙에 올바르게 중단한 경우도 별도 지표로 기록한다.

## 4. 결과 표현과 통계 기준

권장 표현: **“공개 사전학습 모델을 세 역할로 분리 호출하고, 고정 안전 프레임 안에서 증거별 업무 Python·route context·필드 mapping을 새로 생성하여 독립 검증한다.”** 프로젝트가 Qwen을 학습·미세조정했거나 내부 Transformer 구조를 변경했다고 주장하지 않는다. 같은 모델의 세 호출은 서로 다른 모델 세 개나 통계적으로 독립인 판단 세 개를 뜻하지 않는다.

| 측정 단계 | 성공 조건 | 혼동하면 안 되는 다음 단계 |
|---|---|---|
| 구조화 생성 | Planner/Test Author/Generator 계약·근거·원시 기록 완비 | 실행 가능성 |
| 소스 생성 | 모델 업무3파일 내용·hash 보존 | 정적/보안 통과 |
| 정적 통과 | 파일·AST·mapping·정책 검사 통과 | 실제 validator 의미 |
| 격리 행동 통과 | 실제 worker + 고정/독립/oracle 정확한 전체 사례 통과 | 운영 활성화·실주문 |
| 임시 주문 성공 | artifact 승인·lease·fence 후 HTTP 주문 원자 commit | 동기화·원본 복귀 |
| 장애 복구 완주 | 동기화 key/digest/receipt 일치와 별도 복귀 승인 | 일반 production SLA/안전 보장 |

실험 단위는 사전 정의된 명세 하나의 **fresh LIVE job**이다. 분모에 시간초과·스키마 오류·명세 오류·업무 오류·정책 거절·자원 부족·재시도 소진을 모두 포함한다. 첫 시도 성공률과 제한된 재시도 포함 job 성공률을 분리하고 역할별 호출 수·모델 토큰·전체 벽시계 시간을 보존한다. 장애→사용 가능 시간은 감지·수집·생성·검증·승인 대기까지 포함하고, 모델 생성 시간과 별도 보고한다. 실패 job을 성공 평균 지연에서 빼더라도 실패 수/전체 수와 timeout 상한을 같은 표에 둔다.

그룹 키: model name + distribution digest + runtime version + prompt/profile + exact settings hash + public framework hash + evidence/spec/catalog hash + verifier/oracle/policy/image hash. P14/P17/P18, Q3/Q4, 다른 모델군이나 offload 설정을 한 성공률·지연 평균으로 합치지 않는다. P14 7파일 생성 결과를 P17 “7개 신규 업무 파일”로 소급 재분류하지 않는다. FAKE·RECORDED·오프라인 단위 fixture는 fresh LIVE 분모에서 제외한다. A/B는 다른 명세 이름이며 무작위 대조 임상/통계 실험이라는 뜻이 아니다.

동결된 비교 조건당 최소 5회/명세의 소규모 탐색을 먼저 제안한다. 시간상 1회만 가능하면 n=1 사례로 보고하며 비율의 일반화를 하지 않는다. 정량 비교는 같은 명세 집합·상한·검증 정책·장비에서 시행하고 cold/warm load, 모델 순서와 GPU/메모리 상태를 남긴다. 개선을 주장할 때는 성공 수/전체 수와 불확실성을 함께 제시한다. 순차 디버깅 중 바뀐 프롬프트들의 최고 결과만 비교하면 선택 편향이다.

### 현재 실제 P17 B 기록

`tmp/p17-live-b-verification-20261127.json`을 읽었다. candidate `9b15d8e1-de7a-433a-bc7d-06b68ebe43dc`, candidate SHA `76ee020d9736cd262457aab8ef9b34bfa520a8b0509766e02f94fe8ddfacb092`의 실제 보고는 다음과 같다.

- fixed 22/24, authored 3/6, oracle 0/5; 각 required=executed, skipped=0.
- timeout=true, eligible=false, scope=verification_only_no_service_activation.
- page/static 일부 통과와 주문 행동 실패를 구분한다. 이 후보의 임시 서비스/전체 복구 성공은 성립하지 않는다.
- 이 읽기 검토는 기존 보고를 다시 실행한 검증이 아니다. 동작 오류의 구체 원인·현재 A/P18 결과는 해당 원문과 최신 보고로 갱신해야 한다.

## 5. 무료 후속 모델 선택: 캐시된 Qwen3.5 4B

**후속 제한 시험 대상으로 현실적이지만 품질 우위와 속도 우위는 미검증이다.** 현재 캐시와 이전 설치 기록이 있으므로 새 대형 다운로드 없이 다른 모델군의 ABI 준수 가능성을 확인할 수 있다. 7B Q3에서 나온 list/dict 오류가 4B에서 사라진다는 근거는 없다. P18의 공개 list iteration 예시는 ABI 설명이며 업무 정답 코드가 아니지만, 바뀐 prompt와 model 효과를 분리해야 한다.

| 모델 | 확인한 공식 배포 pin | 가중치 크기 / 별도 구성 | 이 검토 시점 판단 |
|---|---|---|---|
| qwen3.5:4b-q4_K_M | d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04 | text weights 2,648,593,216B + projector 675,569,120B; config/전 layer 총3,324,173,934B | 캐시 manifest와 과거 download-result의 full layer 검증 기록 존재; 이번에 전체 blob 재해시/추론하지 않음 |
| qwen2.5-coder:7b-instruct-q4_K_M | dae161e27b0e90dd1856c8bb3209201fd6736d8eb66298e75ed87571486f4364 | weights 4,683,074,048B; config/전 layer 총4,683,087,561B | root가 다운로드 진행; 본 검토의 추론 결과 없음 |

공식 [Qwen3.5 4B 배포 페이지](https://ollama.com/library/qwen3.5:4b-q4_K_M)는 Q4_K_M·약3.3GB·Apache2.0을 표시한다. [모델 카드](https://huggingface.co/Qwen/Qwen3.5-4B)와 [개별 config](https://huggingface.co/Qwen/Qwen3.5-4B/raw/main/config.json)는 32층의 linear/full attention 혼합 구조를 명시한다. family 소개의 MoE 문구를 이 4B의 MoE 구조나 프로젝트가 설계한 모델 구조로 옮겨 쓰지 않는다. 사용 범위는 사전학습 모델의 text-only 추론이다.

16GB RAM/GTX1050Ti4GB라는 실제 장비 관찰 기준으로, 4B text weights가 7B Q4보다 작다는 점은 메모리 측면의 장점이다. 그러나 GGUF 파일 크기는 실행 VRAM이 아니다. 컨텍스트8192, KV/recurrent state, 계산 graph/scratch, projector 로드 여부, Windows/Docker/browser 사용량이 추가된다. 7B Q4 weights만4GB VRAM을 초과하므로 전층 상주는 불가능하며 CPU/RAM 분할이 필요하다. 4B가 전체 GPU에 들어가거나 빠르다는 결론은 실제 load 로그·메모리·시간 관찰 전에는 유보한다.

[Ollama GPU 문서](https://docs.ollama.com/gpu)는1050Ti를 CC6.1에 열거하고 현재 CC5.0–6.2에 driver570+를 요구한다. 현재 프로젝트의 고정 runtime0.40.16/설치 driver 지원은 실제 로그로 별도 판정한다. 문서만 보고 driver나 runtime을 바꾸지 않는다. [FAQ](https://docs.ollama.com/faq)의 PROCESSOR/메모리 관찰 방법을 사용하고, FlashAttention·q8_0 KV 환경변수를 설정했다는 사실만으로 실제 적용됐다고 쓰지 않는다.

현재 읽은 `ollama.local_settings`는 P18+qwen3.5:4b에서 `num_gpu=99`, 나머지 bounded profile에서20을 사용한다. 이는 **요청 설정**이며 실제 offload 성공 증거가 아니다. 기존 Q3가 로드된 동안 관찰한 free VRAM1.3GB를 새로운 모델의 전층 사용 가능 공간으로 해석하지 않는다. OOM/전층 로드 실패/과도한 지연은 실패로 보존하고, 명시적 새 설정·새 profile/hash로만 후속 비교한다. 과거 기록을 바꾸지 않는다.

Qwen3.5는 기본 thinking이 있고 `/think`·`/nothink` soft switch는 공식 지원하지 않는다. 현재 adapter의 `think:false`가 고정 runtime에서 어떤 출력/토큰 메타데이터를 만드는지 실제 응답으로 확인해야 한다. 모델 카드의 다른 inference framework 파라미터를 현재 Ollama API로 그대로 옮기거나 지원이 같다고 가정하지 않는다. 공식 권장 sampling과 현 프로젝트의 temperature0/seed42도 다르므로 모델 공식 벤치마크를 현재 작업 정확도로 인용하지 않는다.

후속 시험 순서 제안: 기존 job 완료/자원 해제 확인 → 승인된 pin·캐시 검증 → 지원 명세 A/B로 동일한 제한 새 LIVE job → 세 역할 출력과 실패 원문 보존 → 동일 정적·격리·독립 gate → gate 모두 통과한 경우에만 Phase6 준비. 이 문서는 실행 요청이나 승인 우회가 아니다. 모델 전환 때문에600초/출력/격리·사람 승인 한도를 완화하지 않는다.

## 6. 모델 출처·다운로드 무결성·미검증 범위

공식 registry manifest 원시 bytes의 SHA256을 distribution pin으로 쓴다. 조회 시 registry digest header가 없었으므로 재직렬화 JSON hash나 HTML의 짧은 digest만으로 대체하지 않는다. manifest의 config와 각 layer의 정확한 크기·digest, 총8GiB 한도, 승인된 단일 대형 Q4 weights 예외를 결합한다. `scripts/local_llm.py`의 현재 Q4 예외는 해당 model+weights digest+정확한4,683,074,048B에만 적용하며 다른 모델의 기존4GiB layer 한도를 늘리지 않는다.

캐시 tag 파일은 Ollama의 provenance layer 추가로 distribution hash와 달라질 수 있다. 원본 source manifest와 canonical 구조 일치·전체 blob 검증을 유지하고, cache file hash와 배포 pin을 각각 기록한다. [Qwen2.5-Coder 공식 Q4 배포](https://ollama.com/library/qwen2.5-coder:7b-instruct-q4_K_M)와 Qwen3.5 배포는 Apache2.0 라이선스를 제시한다. 모델을 재배포할 때 해당 license/notice를 보존한다. 로컬 공개 weights의 API 과금0과 전기·장비·시간 비용0은 다른 주장이다.

읽기 관찰 당시 최신 root pull log는61%,2.9/4.7GB였다. 진행 표시를 다운로드 완료·hash검증·추론 성공으로 보지 않는다. 이 문서 작성자는 다운로드·서버 stop/restart·추론·Docker 실행·앱 파일 변경을 하지 않았다. 본 문서에는 새로운 속도·정확도 실측 결과가 없다.

## 7. 문서 연결 시 주의

`RUNTIME_INTEGRATION_GAPS.md`의 승인 설계 문단에는 후속 공유 계약을 ADR065로 만들 예정이라는 예전 참조가 있다. 현재 ADR065는 P17에 사용됐다. Architecture Lead가 공유 계약 ADR을 확정할 때 해당 참조 번호를 함께 바로잡아야 한다. 본 검토 범위는 이 새 문서뿐이므로 기존 문서는 수정하지 않았다.
