# 기말 발표와 시연 운영안

상태: Phase 0 계획. 시연 기능·명령은 아직 구현하거나 실행하지 않았다. 상태·API 이름은 [CONTRACTS.md](CONTRACTS.md), 장애 대처는 [RUNBOOK.md](RUNBOOK.md), 실험 수치는 [EVALUATION.md](EVALUATION.md)를 기준으로 한다.

## 1. 일정과 발표 범위

- 2026-11-28 토요일 19:00 KST: 발표자료 제출. 내부 완료 목표는 당일 17:00.
- 2026-11-30 월요일 10:00–12:00: 첨부 공지의 발표 평가 시간. 우수 작품 중심 일부 학생, 10명 이내 선발 안내이므로 발표 대상 선정·개별 발표 길이는 확정 정보가 아님.
- 2026-12-13 일요일: 최종 보고서·GitHub 코드 링크 제출. 공지에 최종 제출 시각은 없으므로 수업 제출창에서 확인. 내부 마감은 전날 18:00 KST.
- 발표는 임시 서비스의 실제 생성, 독립 검증, 사람 승인, 주문 보존의 증거에 집중. 과장된 완전자율복구·실서비스 운영·보안 보증 주장은 제외.

## 2. 발표 전 고정할 항목

11/27 기능 동결 전에 다음을 실제 확인하고 결과를 남긴다.

1. 제출할 Git commit SHA와 사용하는 모델 id·프롬프트·schema·image digest.
2. Docker Desktop의 Linux container 모드, 필요한 이미지 사전 준비, CPU/메모리 여유, 포트 충돌 없음. 호스트 controller가 PG fence role로 접근할 PostgreSQL 포트는 `127.0.0.1:5433:5432`만 게시하고 LAN에 열지 않음. worker는 frozen candidate의 `/candidate:ro` bind 하나만 허용하고 root는 read-only, 다른 host mount·DB·secret은 없음.
3. P0 장애는 원본 앱의 프로세스/응답 장애. PostgreSQL·control plane·trusted gateway·로컬 디스크는 살아 있어야 함. 이 전제는 화면/발표에 표시.
4. 웹 주문 진입점은 trusted gateway 한 곳. PostgreSQL primary write fence를 닫고 in-flight 주문을 drain한 뒤에만 임시 주문 admission을 열 수 있음.
5. 증거 Pack D-A/D-B, 합성 상품 데이터, 운영자용 데모 자격증명, 고정 테스트 주문 5건. 실제 개인정보·결제 없음.
6. 독립 Test Author의 `test_plan.json`이 Generator context에 없고, 숨겨진 oracle가 어느 모델에도 노출되지 않았음을 보여줄 provenance. 테스트는 자유 Python이 아닌 고정 action/assertion DSL로 수행.
7. 녹화용 실제 생성 transcript와 candidate. 모델 요청·응답 id, 입력·출력 SHA, 생성 일시, 사용 당시 모델, 검증 결과를 보존.
8. replay도 현재 보안 검사와 독립 테스트를 다시 통과하고 새 실행 승인을 받는지 확인.
9. 승인/복구 중 화면 새로고침·중복 클릭이 상태를 건너뛰지 않는지 확인. 승인 digest가 바뀐 후보에 재사용되지 않음.
10. SQLite 데이터와 outbox 복사본, 감사 로그·정답 비교 리포트의 내보내기 방법. reset은 선택한 데모 run만 대상으로 하며 자동으로 주문 기록을 지우지 않음.

준비 명령은 각 Phase에서 실제 파일이 생긴 뒤 실행한다. Phase 0에서 다음을 성공한 것으로 표시하지 않는다.

```powershell
docker version
docker compose config --quiet
python -m pytest tests/e2e -q
python -m pytest tests/adversarial -q
git status --short --branch
```

E2E 테스트가 데이터 fixture를 생성·초기화하도록 하고, 운영 DB를 지울 수 있는 범용 `reset --all`은 데모 준비 절차로 만들지 않는다.

## 3. 8–10분 기준 발표 구성

실제 시간 제한을 받으면 동일 순서로 압축한다. 모델 지연이 길면 무편집 생성 구간을 녹화로 제공하고 핵심 코드·검증·주문·동기화는 로컬에서 계속 보여준다.

| 시간 예시 | 전달할 근거 | 보여줄 화면 |
|---|---|---|
| 0:00–0:50 | 준비된 예비 앱이 없는 상황에서 남은 증거로 최소 주문 업무를 복구한다는 문제 | 목표 흐름 1장, P0 장애 범위 |
| 0:50–1:40 | 생성형 앱 자체보다 증거→명세→독립 검증→승인→데이터 원복의 결합을 평가 | 기존 방식 비교, S0/S1 baseline |
| 1:40–2:20 | 세 LLM 역할과 결정론적 안전 제어 분리 | 구성도와 권한 경계 |
| 2:20–6:20 | 아래 E2E 절차의 실제 증거 | 관리자/주문/리포트 화면 |
| 6:20–7:10 | 악성 import/승인 hash 변조/중복 sync가 거부되는 사례 | 미리 실행한 테스트 로그 또는 짧은 live 실패 주입 |
| 7:10–8:30 | 실제 분자/분모, 성공/실패, 지연·비용, baseline 두 조건 | 원시 결과와 연결된 표 |
| 8:30–9:20 | Docker·증거 불완전성·PC 단일 장애 지점·짧은 관측 기간 | 명시적 한계 |
| 9:20–10:00 | 어디까지 검증했으며 무엇을 아직 검증하지 않았는지 | 결과와 최종 제출 보완 계획 |

발표자료에서 아직 수행하지 않은 반복 실험은 `계획`으로 표시. 수치를 예상해서 채우지 않는다.

## 4. E2E 시연 순서와 통과 증거

| 순서 | 수행 | 화면/로그에서 확인할 것 | 실패 시 |
|---|---|---|---|
| 1 | primary 정상 주문 1건 | gateway 모드 PRIMARY, PostgreSQL commit, key·digest | 초기 상태부터 복구; 이후 단계 진행 금지 |
| 2 | 개발 전용 장애 주입 | 실제 응답 실패, 연속 threshold, incident id | 버튼 애니메이션만으로 장애 감지라고 설명 금지 |
| 3 | primary fence NONE 및 drain | PG ack, 활성 primary 주문 0, admission NONE | PG fence 확인 불가면 fallback 전환 차단 |
| 4 | 증거 수집·생성 시작 | manifest SHA, untrusted 표시, LIVE/RECORDED mode badge | 손상·누락 증거는 거부/unknown 처리 |
| 5 | Planner 명세 확인 | 필수 필드·규칙·근거 id·unknowns | 근거 없는 요구사항을 발표 중 수작업 추가하지 않음 |
| 6 | 독립 테스트·실제 코드 생성 | 별도 model call provenance, 허용 파일, 코드 diff와 의미 차이 | 실패 후보도 run 기록에 남김 |
| 7 | 보안·테스트 gate | network-none worker, hard gate PASS, test/oracle 결과 | 하나라도 FAIL이면 승인 버튼 비활성 |
| 8 | 운영자가 activation 승인 | 정확한 candidate/spec/test/image/catalog/epoch digest, 유효한 1회 승인 | 후보가 바뀌면 재검증·새 승인 |
| 9 | 임시 앱에서 5건 접수 | 새 필드 실제 표시, 잘못된 경계값 거부, key·canonical digest, SQLite orders=outbox | commit 실패 시 성공 응답 금지 |
| 10 | primary 앱 복구 | readiness 연속 성공이지만 normal write fence는 닫힘 | 정상 응답만으로 자동 failback 금지 |
| 11 | 인증된 운영자가 prepare-failback 실행 | 주문 pause 안내, admission NONE, 임시 쓰기 freeze, in-flight drain·high-watermark 고정 | 새 주문은 명시적 503/재시도 안내 |
| 12 | primary intent 판정·동기화 후 같은 batch 재전송 | PG fence NONE에서 COMMITTED/ABSENT/CONFLICT 판정; 미해결·충돌 0. 원본 반영 5건, receipt 5건, 반복 전송 뒤에도 추가 0건. ABSENT intent를 자동 새 주문으로 만들지 않음 | 불일치는 SYNC_FAILED로 남기고 자동 삭제 금지 |
| 13 | 정합성 확인 후 운영자가 최종 failback 승인·primary 전환 | HWM committed source와 run receipts 연결 target의 key 집합 일치. 실제 payload에서 재계산한 request/order digest·receipt 일치, outbox/미해결 intent 0. exact=true·HWM·report hash·epoch에 묶인 승인 후 PG PRIMARY | exact=false 또는 승인 없으면 primary admission 열지 않음 |
| 14 | 감사·실험 내보내기 | 전체 상태·actor·승인·측정값·실패 원인·mode | 미측정 값은 null/미검증 |

원본 정상 주문 1건과 임시 주문 5건을 구분한다. 최종 전체 행 수는 원래 주문 포함 6건일 수 있으며, “primary가 5건”은 해당 run의 receipt로 연결한 주문 집합임을 화면에서 명확히 한다. 원본에서 이미 commit됐지만 ACK가 유실된 주문은 order.source=primary여도 포함하므로 source=fallback 필터로 누락시키지 않는다. 주문 보존 시연에서는 실제 브라우저/테스트 클라이언트의 성공 응답 수신을 기록하고 ACK loss=0을 별도로 검증한다. 수신 증거가 없으면 미측정으로 표시한다.

### 실제 생성임을 보여줄 최소 증거

- 같은 고정 runtime에서 D-A와 D-B의 새 `validation.py`, route 처리, form field가 달라짐.
- D-A의 픽업 시간 누락/최소금액 미만이 거부되고 D-B의 테이블 번호 누락/품목당 수량 5가 거부됨.
- 파일 SHA뿐 아니라 같은 요청에 대한 다른 결과와 독립 계약 테스트를 함께 표시.
- 개발용 Pack은 개발용이라고 명시. unseen 성능은 별도 E1/E2/E3 평가에서 제시.
- 화면 소스·검증 로직을 장애 전에 완성해 둔 뒤 API 호출만 연출하는 방식 금지. replay인 경우 최초 실제 생성 때의 provenance를 공개.

## 5. LIVE와 RECORDED 전환

### LIVE

- 장애 뒤 실제 Planner/Test Author/Generator 요청을 수행.
- API 지연·실패·사용량 포함 현재 run에 저장.
- 실패하면 제한된 재시도까지만 수행. live 실패 run을 삭제하지 않는다.

### RECORDED

- 배너: `기록된 LLM 생성 응답 재현 / 현재 신규 생성 아님`.
- 원본 생성 run id·일시·모델·candidate SHA를 표시.
- 입력 evidence·schema·runtime compatibility가 맞는 기록만 선택. 없으면 replay 불가로 종료.
- 현재 sandbox gate·독립 테스트 재실행, 현재 운영자 승인, 실제 로컬 주문 접수·동기화는 계속 수행.
- 실제 신규 생성 성공률·모델 지연·현재 모델 비용에는 포함하지 않음. 현재 재현 실행 시간은 별도 표기.
- 사전 녹화 전체 영상은 `사전 녹화`라고 표시. live 장애 복구를 성공한 것처럼 편집하지 않음.

정식 mode는 `LIVE | RECORDED | FAKE`다. FAKE는 offline 테스트 전용이며 실제 생성 성과에 포함하지 않는다. generation job 600초는 생성 요청부터 VERIFIED/최종 거절까지의 한도다. 탐지·사람 대기·주문 운영·failback은 별도 측정한다. failback job은 별도 60초 checkpoint 한도를 사용하고 남은 event를 보존하며, 전체 관측 복구 시간에서는 어떤 실제 대기도 빼지 않는다.

## 6. 시연 중 중단 조건

- PostgreSQL fence ack 또는 drain 상태 불명확: admission NONE 유지. “DB까지 죽어도 대체 서비스가 열린다”고 설명하지 않는다.
- SQLite commit/disk 오류: 새 주문을 받지 않고 incident DB·outbox 보존. 데이터 손상 의심 시 failback 승인 진행 금지.
- 독립 테스트 실패·보안 hard gate 실패·승인 hash 불일치: 후보 실행 금지. 정상 후보를 쓰려면 새 candidate 검증·승인 경로 수행.
- sync 중 ACK 유실: 같은 idempotency key/event id로 재전송. 새 key 생성 금지.
- reconciliation mismatch: primary 전환 차단. 불일치 화면을 보여주고 수동 조사 절차로 이동.
- Docker/API 불가: 준비 영상과 원시 로그로 전환하고 어떤 부분을 현재 실행하지 못했는지 명시.

## 7. 교수 질문에 답할 근거

| 예상 질문 | 근거 중심 답변 요소 |
|---|---|
| 미리 만든 사이트 아닌가? | 고정 인프라·runtime과 생성 business code/route/form 구분, 실제 요청 provenance, 의미 diff, 개발 Pack과 holdout 구분 |
| 규칙 엔진이면 충분하지 않나? | S1 baseline 결과 공개. 지원 범위 안에서는 설정형 접근이 더 단순·빠를 수 있음을 인정하고 생성 방식의 이득/실패를 수치로 비교 |
| 왜 LLM 역할이 3개인가? | 의미 추출·독립 테스트 작성·코드 합성만 모델 사용, 권한·배포·동기화는 결정론적 |
| 테스트가 독립적인가? | 분리 context, 읽기 권한 로그, Generator에 비공개 테스트, 모든 모델에 비공개인 QA oracle |
| 악성 코드가 나오면? | host 실행 금지, worker에 DB/secret/network 없음, 정적+동적 gate, Docker 한계, 합성 로컬 입력으로 제한 |
| 중복·split-brain은? | 전역 client idempotency key 유지, digest 충돌 거부, PostgreSQL transaction fence, gateway admission+drain, order/outbox 원자 기록, receipt와 최종 비교 |
| 원본 DB 장애도 해결하나? | P0는 앱 장애만. DB fence를 확인할 수 없으면 가용성보다 무결성을 우선해 열지 않음 |
| 상용 DR보다 좋은가? | 이 실험은 생성 비용·추가 업무 복구 범위를 평가. 준비된 standby보다 지연이 길 수 있고 production 보증 없음 |

## Phase 0 관측 상태

본 문서는 시연 계획이다. 녹화본·live run·검증된 candidate·발표용 측정 수치는 아직 생성하지 않았다.
