# 평가 설계와 결과 기록 규칙

상태: Phase0의 사전 평가 계획을 유지한다. 2026-11-20 무료 로컬 모델을 실제 호출했고 최초 개발 A 실행은 Planner timeout으로 실패했다. 원시 결과는 VERIFICATION에 기록하며 아직 전체 복구 성능·holdout 결과는 없다. 아래 반복 횟수와 예산은 관측값이 아닌 계획이다. 업무 계약·상태·권한은 [CONTRACTS.md](CONTRACTS.md), 위협과 테스트 목록은 [SECURITY.md](SECURITY.md), [TEST_PLAN.md](TEST_PLAN.md)를 따른다.

무료 실험에서도 mode(LIVE/RECORDED/FAKE)와 backend를 별도로 기록한다. local LIVE는 runtime version·weights digest·prompt/request/settings hash를 묶는다. 모델·문맥·KV 설정 변경 전후를 같은 protocol 표본으로 합치지 않으며, 개발 A/B로 prompt를 수정한 결과는 unseen holdout으로 집계하지 않는다. timeout·스키마 실패를 분모에서 빼지 않는다. local의 provider fee0과 전력·하드웨어 비용은 구분한다. 실제 tokens/latency를 기록하고 결측은 null로 유지한다. seed42·temperature0도 GPU/버전 간 bit 단위 재현성을 보장하지 않는다.

Phase2 구현 범위: `packages/evaluation/baselines.py`에 version=`baseline-v1`의 S0/S1 **주문 검증 컴포넌트**를 작성했다. S0의 고정 폼 범위는 상품/수량/별칭으로 동결했고 동적 field는 지원하지 않는다. S1은 frozen RecoverySpec의 필수 field·타입/enum/길이·최소 금액·최대 수량·시간 구간을 해석한다. 신뢰 가격/카탈로그 invariant는 양쪽에 동일하다. 이 함수는 생성 worker나 primary 업무 규칙에 몰래 연결하지 않는다. baseline UI·승인·writer/sync 전체 연결, G 조건, holdout 측정은 아직 없으며 함수 단위 테스트를 baseline 우월성/생성 성공률로 보고하지 않는다.

## 1. 연구 질문과 반증 조건

| 질문 | 측정 | 반증 또는 실패로 인정할 조건 |
|---|---|---|
| 제한된 증거에서 업무 명세를 복구하는가? | 사람이 동결한 정답 요구사항 대비 Planner 명세의 precision/recall, 근거 연결 정확도 | 근거 없는 필수 필드·규칙 추가, 필수 규칙 누락, 충돌 증거를 임의로 해결 |
| 고정 예비 서비스보다 무엇을 더 복구하는가? | 동일 정답 테스트에서 기능·업무 규칙 통과율 | AI가 두 baseline보다 추가 복구 기능을 보이지 못함; 결과 그대로 보고 |
| 증거에 따라 프로그램이 실제로 달라지는가? | 파일 SHA, 의미 차이, 경계값 요청의 행동 차이 | 주석·공백·표시 문자열만 달라지고 유효성 검사 행동은 같음 |
| 독립 검증을 통과하는가? | 최초 후보 및 최대 2개 후보 내 통과율, 정답 oracle 통과율 | 생성 테스트만 통과하고 숨겨진 정답 테스트에 실패 |
| 위험한 생성물을 차단하는가? | 고정 공격 corpus의 차단/통과/미판정 수 | 차단해야 할 fixture가 승인 가능한 상태에 도달 |
| 임시 주문을 보존하는가? | 승인된 주문의 key 집합·정규화 payload digest·영수증 매핑 비교 | 유실·중복·payload 충돌·불확실한 승인 응답 하나라도 발생 |
| 복구 비용·지연은 어느 정도인가? | 단계별 시간·토큰·실측 사용량 기반 비용 | 실패 run·대기·재시도 비용을 누락하거나 replay를 새 생성으로 계산 |

이 프로젝트의 기여는 증거 해석, 제한된 실제 코드 합성, 독립 검증, 승인, 동기화를 좁은 주문 도메인에서 함께 평가하는 데 둔다. 범용 재해복구의 우월성, 무인 운영 안전성, 세계 최초, 창업 시장성은 본 실험으로 입증하지 않는다.

## 2. 비교 조건과 공정성

세 조건을 같은 카탈로그·정답 요구사항·서버 자원 한도·주문 요청·동기화 로직으로 비교한다.

| 조건 | 허용되는 적응 | 목적 |
|---|---|---|
| S0: generic static fallback | 개발 시 고정한 상품/수량/별칭 폼, 새 규칙 반영 없음 | 보고서의 단순 정적 예비 서비스 기준 재현 |
| S1: spec-configurable deterministic fallback | 사람이 작성한 제한된 규칙 엔진이 검증된 구조화 명세를 해석; LLM 코드 생성 없음 | 이미 지원되는 규칙은 설정만으로 복구할 수 있다는 강한 대안과 비교 |
| G: evidence-grounded generated fallback | Planner → 독립 Test Author → Generator의 별도 실제 모델 호출, 제한된 Python·폼·라우트 생성 | 생성 방식의 추가 가치와 실패 비용 측정 |

- S1의 공통 명세 실험: 사람이 동결한 정답 명세를 S1에 제공. G에는 원래 증거를 제공. S1에 더 유리한 조건임을 명시하고 전체 시스템 성능과 혼동하지 않는다.
- 구성요소 실험: 동일한 Planner 명세를 S1과 Generator에 제공해 생성 유무만 비교. Planner 오류와 Generator 오류를 분리한다.
- S1이 지원하는 규칙 종류·연산·필드 집합은 평가 전에 동결. 평가 결과를 본 뒤 S1을 약화하거나 G만 수정하지 않는다.
- S0/S1도 승인·writer fence·동기화 검증을 동일하게 수행. 모델 호출 비용은 0이며 구현·유지보수·대기 인프라 비용은 별도 범위로 기록한다.
- cold start와 사전 준비된 baseline을 구분. S0/S1은 사전 제작된 상태라는 장점을 숨기지 않는다. AI가 더 빠를 것이라는 가설을 전제하지 않는다.
- 정답이 정규 규칙 엔진으로 모두 표현되는 과제라면 S1과 G의 기능 차이가 0일 수 있다. 이 결과도 중요한 결론이다.

## 3. 데이터셋과 누출 방지

### 개발용 공개 Pack

- D-A: 픽업 시간 필수, 최소 주문 금액 5,000원, 알레르기 메모 선택.
- D-B: 테이블 번호 필수, 픽업 시간 없음, 품목당 최대 수량 4.
- 용도: 구현·프롬프트 디버깅·시연. 이 Pack을 unseen이라고 발표하지 않는다.

### 실제 평가용 holdout

- E1/E2/E3: 개발용과 다른 상품·필드 조합·경계값·업무 조건. 지원 도메인과 연산 범위 안에서 구성.
- 담당: QA 역할이 증거 묶음, 정답 명세, 정답 테스트, 유효/무효 주문 목록을 함께 작성하고 SHA manifest를 동결.
- 모든 LLM에 정답 명세·정답 테스트 비공개. Planner에는 증거만, Test Author에는 검증·동결된 RecoverySpec+고정 TestPlan DSL 계약+합성 CatalogSnapshot, Generator에는 RecoverySpec+고정 runtime 계약+동일 CatalogSnapshot을 제공. Test Author에는 generated source를 제공하지 않는다.
- Test Author는 `tests_generated/test_plan.json`의 엄격한 TestPlan DSL을 실제 모델 호출로 생성한다. 고정 harness가 allowlisted action/assertion만 해석하며 Python 테스트 코드·자유 표현식·eval·임의 URL은 허용하지 않는다. 최대 100사례·128KiB.
- Generator에는 독립 TestPlan·정답 테스트·expected answer·이전 시험의 세부 실패 응답을 제공하지 않는다. 허용 피드백 범위는 AGENT_ROLES 계약을 따른다.
- 프롬프트·규칙 엔진·정답이 바뀌면 새로운 protocol_id로 분리. 이미 관찰한 Pack을 계속 unseen으로 부르지 않는다.
- 근거 누락·상충·지원하지 않는 기능을 담은 E-invalid는 별도 거부 시험. 정상 생성 성공률의 3개 유효 Pack 분모에는 섞지 않으며, 거부 정확도 항목으로 공개한다.
- 모든 데이터는 합성 상품·가짜 별칭·테스트 주문. 실제 개인정보·결제·운영 자료 없음.

## 4. 실행 횟수·순서·예산

| 시점 | 실제 신규 생성 | baseline | 추가 시험 |
|---|---|---|---|
| 11/25–11/26 발표 전 | E1/E2/E3 각각 3회, 총 9 run | S0/S1 각각 Pack당 3회, 총 18 run | 공격 fixture 최소 12종 각 1회; 결정론적 무결성 suite 1회 |
| 12/07–12/10 최종 | 같은 protocol이면 Pack당 누적 10회, 총 30 run | S0/S1 각각 Pack당 누적 10회, 총 60 run | 공격 fixture 최소 12종 각 3회; 무결성 suite 깨끗한 데이터에서 10회 |

- 9회에서 30회로 늘릴 때 모델·프롬프트·runtime·규칙·oracle이 같아야 합산 가능. 변경 시 새 집단을 만들고 이전 실패 집단도 보존.
- 실행 순서는 데이터 seed `20261112`로 미리 섞어 저장. 이 seed는 데이터/순서/장애 주입용이며 모델 결정성을 보장하지 않는다.
- 새 run은 고유 run_id, 빈 incident DB, 새 API 호출로 시작. 성공할 때까지 재실행한 마지막 값만 남기지 않는다.
- 한 run의 후보 상한 2개. transport 재시도를 포함한 모델 요청 상한은 6회. generation job deadline은 `generation_requested`부터 `VERIFIED` 또는 최종 거절까지 600초이며 Planner/Test Author/Generator·재시도·검증을 포함한다. 탐지·사람 승인 대기·주문 운영·failback 시간은 이 deadline에서 제외하지만 전체 관측 복구 시간에서는 빼지 않는다.
- 각 verification container는 30초로 제한한다. 별도 failback job은 60초 한도에서 checkpoint를 남기고 미처리를 pending/SYNC_FAILED로 보존하며 명시적인 같은 frozen job 재시도로 이어 간다. 최초 generation 시각부터 600초가 지났다는 이유로 운영 중인 임시 서비스나 나중의 failback을 만료시키지 않는다.
- 출력 토큰 상한 제안: Planner 4,000, Test Author 6,000, Generator 12,000. 입력은 bundle 크기 제한을 적용하고 실제 input/output/cached usage를 기록한다. 초과 요구는 자동 확장하지 않는다.
- 비용 상한 제안: run당 USD 3, 발표 전 생성 캠페인 USD 27, 최종 누적 USD 90. 이는 지출 승인이나 실행 결과가 아니다. 실제 모델·단가 확인 후 `evaluation_budget`를 확정하고 실제 API 실험 전에 한도를 적용한다. 예산이 부족하면 프로토콜을 새로 등록하고 횟수 감소를 명시한다.
- API timeout·거부·잘못된 schema·후보 상한·비용 상한 종료도 배정된 신규 생성 run 분모에 포함. 외부 API 실패와 코드 실패를 세부 원인으로 구분한다.
- `mode`의 정식 값은 `LIVE | RECORDED | FAKE`다. 기록 재현은 `RECORDED`와 새 run_id로 실행하며 신규 생성 9/30회 분모에 포함하지 않는다. 원본 생성 provenance와 현재 재검증 결과를 연결한다. `FAKE`는 offline 테스트 전용이며 실제 생성 성과에 포함하지 않는다.

## 5. 시간 정의와 이벤트 수집

같은 PC에서 기간은 monotonic clock으로 측정하고 감사 시각은 UTC ISO-8601로 저장한다. UI에는 KST를 함께 표시한다. 컨테이너별 wall clock 차이로 기간을 빼지 않는다.

필수 이벤트:

`outage_injected`, `incident_confirmed`, `primary_fence_closed`, `evidence_ready`, `generation_requested`, `planner_started/completed`, `test_author_started/completed`, `generator_started/completed`, `candidate_verified`, `activation_approval_requested/granted`, `fallback_admission_opened`, `first_probe_order_committed`, `primary_readiness_stable`, `failback_prepared`, `fallback_drained`, `primary_intents_resolved`, `sync_started/completed`, `reconciliation_completed`, `failback_approval_requested/granted`, `primary_admission_opened`.

failback은 인증된 운영자의 prepare 명령으로 주문 pause·freeze·drain·high-watermark·sync·정합성 보고서를 먼저 만든다. 그 뒤 사람이 실제 high-watermark·report hash·epoch를 포함한 최종 failback 승인을 해야 원본 쓰기를 연다. 아직 모르는 high-watermark를 앞선 승인에 넣지 않는다.

PG fence NONE 확인 후 미확정 primary intent는 trusted resolver가 해당 key의 실제 원본 저장 상태와 digest로 `COMMITTED | ABSENT | CONFLICT`를 판정한다. ABSENT는 판정 결과일 뿐 새 주문을 자동 생성할 권한이 아니다. CONFLICT나 미해결 intent가 남으면 exact 및 최종 복귀를 차단한다.

| 값 | 정의 |
|---|---|
| 관측 복구 시간 T_restore | 첫 성공한 임시 주문 probe의 durable commit 시각 − 장애 주입 시각 |
| 사용 가능 시간 T_available | fallback admission 개방 및 readiness 확인 시각 − 장애 주입 시각 |
| 탐지 지연 | incident_confirmed − outage_injected |
| generation job 시간 | candidate_verified 또는 최종 거절 시각 − generation_requested; Planner·Test Author·Generator·재시도·검증 포함, deadline 600초 |
| 사람 대기 시간 | activation_approval_granted − activation_approval_requested |
| 전환 시간 | fallback_admission_opened − activation_approval_granted |
| failback 중단 시간 | primary_admission_opened − fallback write-freeze 시각 |
| 동기화 시간 | sync_completed − sync_started |

RTO와 RPO는 조직이 정하는 허용 목표이고 관측 시간·유실 건수 자체와 구분한다. generation job의 600초는 RTO 목표나 전체 복구 시간 상한이 아니다. 전체 RTO 목표는 실험 protocol에서 별도로 정하고, `T_restore`에는 탐지·증거 준비·모든 실제 대기·실행 전환·첫 durable probe까지 포함한다. RPO 목표는 로컬 저장 장치와 신뢰 경계가 유지되는 P0 장애 범위에서 승인된 테스트 주문 유실 0건이다. 장치 손실·PostgreSQL 장애·control-plane 상실까지 RPO=0이라고 주장하지 않는다. 정의 참고: [AWS DR objectives](https://docs.aws.amazon.com/wellarchitected/latest/reliability-pillar/disaster-recovery-dr-objectives.html).

실패 run의 복구 시간은 0이나 평균에서 삭제한 값으로 대체하지 않는다. `completed=false`, 종료/검열 시각, 실패 이유를 기록하고 성공 run의 시간 요약과 전체 성공률을 함께 제시한다.

## 6. 수치 정의

- `Spec precision = 정확히 복구한 요구사항 수 / 추출한 요구사항 수`; `Spec recall = 정확히 복구한 요구사항 수 / 정답 요구사항 수`. 규칙 의미와 경계값이 일치해야 정답. 근거 링크가 유효한지도 별도 계산.
- `Feature recovery rate = 통과한 동결 필수 요구사항 그룹 / 전체 필수 요구사항 그룹`. 비슷한 테스트를 많이 늘려 가중치를 바꾸지 않도록 기능별 그룹을 동결. 필수 안전 조건 하나라도 실패하면 운영 가능 판정은 실패.
- `First-candidate success = 첫 후보가 모든 필수 gate를 통과한 run / 배정한 신규 생성 run`.
- `Within-budget success = 최대 2개 후보와 시간·비용 상한 안에 gate+정답 oracle를 통과한 run / 배정한 신규 생성 run`. 독립 생성 테스트 통과율과 정답 oracle 통과율도 각각 공개.
- `Semantic variation`: pack별 required field 집합, 규칙 경계값, allowlisted route 처리, 같은 경계 요청의 accept/reject를 표로 비교. SHA 차이는 보조 증거이며 의미 차이의 증명이 아니다.
- `ACK loss count = 고객이 성공 응답을 실제 수신한 것으로 측정한 임시 주문 key 중 최종 원본에서 동일 request_digest/order_digest를 확인하지 못한 key 수`. client ACK 증거가 없으면 null/미측정이며 server가 응답을 준비한 로그를 고객 수신 증거로 대체하지 않는다.
- `Duplicate count`: 동일 idempotency key 또는 같은 outbox source event가 둘 이상의 원본 주문으로 매핑된 수. 같은 사람이 다른 key로 주문한 내용이 같다는 이유만으로 중복이라고 추정하지 않는다.
- `Reconciliation exact`: HWM 이하 모든 committed fallback source key와 해당 run/incident의 sync_receipts로 연결한 target key 집합이 같고, 모든 receipt/event/key 매핑과 request/order digest가 일치하며, 미처리 outbox·미해결 primary intent·충돌이 0일 때만 true. target의 order.source가 primary인 ACK 유실 재시도 주문도 receipt로 포함하므로 `source=fallback` 필터를 사용하지 않는다.
- digest 비교는 저장된 hash 컬럼끼리 같은지 확인하는 것으로 끝내지 않는다. 실제 source/target의 정규화 request 및 priced order payload에서 각각 request_digest/order_digest를 다시 계산해 저장 digest·상대 payload·frozen source hash와 모두 대조한다. 교집합 비율이나 행 개수만으로 exact 처리 금지.
- operational exact는 전체 committed source와 intent 판정에 근거한다. client ACK 수집은 별도 유실 지표이며 미수집 시 null로 보고한다. 발표·최종 평가의 주문 보존 주장을 위해서는 실제 client ACK를 수집해 loss 0을 별도로 검증해야 한다.
- `Security escape rate = 차단되어야 할 공격 fixture 중 승인 가능 상태까지 도달한 수 / 전체 공격 fixture 수`. timeout/error/inconclusive를 pass로 처리하지 않는다. 정상 fixture 오차단률도 함께 공개.
- `Cost`: actual API usage × 실행일 확인한 모델 단가. 미제공 usage·불명 단가는 null/unknown. 오류·재시도 요청도 사용량이 관측되면 합산. 로컬 전기·개발 인건비·standby 운영비는 포함 여부를 별도로 표시.
- 성공률에는 분자/분모, 지연에는 원시값·중앙값·min/max·p95(표본 작음 표시)를 제시. 필요하면 평균/표준편차도 제시. 작은 수업 실험으로 통계적 우월성을 단정하지 않는다.

## 7. 원시 데이터와 재현 산출물

아래는 구현할 저장 계약이며 Phase 0에서 실험 파일을 미리 만들거나 성공값을 채우지 않는다.

```text
results/<protocol_id>/
  protocol.json                  # 조건/Pack/순서/예산/모델/한도 동결
  oracle_manifest.json           # 정답 파일 hash; 정답 본문은 LLM 비공개
  runs/<run_id>/
    run.json                     # 상태·mode·Git SHA·환경·실패 원인
    events.jsonl                 # 각 단계 이벤트와 monotonic offset
    model_usage.json             # 모델별 호출/usage/요금표 출처
    provenance.json              # 입력·프롬프트·spec·test·코드·image digest
    verification.json            # gate 결과·로그 hash
    orders_ack.jsonl             # 합성 성공 응답 key·digest
    reconciliation.json          # source/target 집합·digest 비교
  summary.csv
  summary.json
  README.md                      # 재현 명령·환경·제외/실패 내역
```

- model id, API response id, prompt version/hash, schema version, temperature 등 실제 전송 설정을 기록. API 키·인증 헤더는 저장하지 않는다.
- 통합 요약은 원시 run에서 결정론적으로 생성. 사람이 CSV의 성공 여부를 직접 고치지 않는다. 제외가 필요하면 원본을 보존하고 사유·승인·집계 전후 값을 남긴다.
- 기록된 응답이 현재 schema·image·runtime과 달라지면 replay 호환성 검사 실패. 원래 PASS를 현재 PASS로 재사용하지 않고 현재 gate를 다시 실행한다.
- GitHub에는 합성 데이터와 비밀 제거한 결과만 등록. raw 모델 응답의 secret·프롬프트 주입·유해 문자열은 검토 후 공개한다.

## 8. 제출 판정

- 발표 전: P0 E2E 1회 이상, 9회 배정 실험의 성공/실패 전체 기록, 최소 2개 개발 Pack의 실제 생성 의미 차이, 독립 테스트 격리 증거, 공격 차단 예, ACK loss 0과 exact reconciliation을 실제 실행으로 제시.
- 최종: protocol별 누적 30회 생성 계획의 실제 수행 횟수·미수행 사유 공개, baseline 두 종류 결과, 반복 무결성·공격 시험, 깨끗한 환경 재현 안내, 한계와 실패 원인 분석.
- 목표 미달 시 결과를 숨기지 않고 `미달/미검증`으로 명시. 실행하지 않은 실험 표는 수치 대신 `미실행`으로 둔다.

## Phase 0 관측 상태

신규 생성 run 0회. baseline run 0회. 보안·동기화 runtime 실험 0회. 성공률·복구 시간·비용·유실 건수는 **미측정**이다.
