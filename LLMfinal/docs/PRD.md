# Product Requirements v0.1

상태: Phase0에서 확정한 제품 요구사항 기준. 후속 Phase1/2의 구현·검증 상태는 README/VERIFICATION에서 추적한다. 전체 LLM 복구·실험은 아직 미완료다. 최초 기준일2026-11-12 KST.

## 문제와 연구 가설

원본 주문 앱이 멈추었지만 읽을 수 있는 상품 스냅샷·업무 문서·DB 스키마가 남아 있고, 사전 제작한 도메인별 대체 앱은 없는 상황. LLM의 역할은 이 증거에서 최소 업무 명세를 추론하고 실제 Python 검증/라우트와 화면을 작성하는 것. 장애 탐지·권한·저장·동기화는 결정론적 코드가 수행한다.

고객 가설: 상시 대체 서비스를 유지하기 어려운 소규모 주문 서비스 운영자. 시장 수요·비용 우위는 검증되지 않았다. 전통 DR보다 빠르거나 저렴하다는 전제 대신, 미리 정의되지 않은 업무 규칙을 얼마나 복구하는지 측정한다.

## P0 사용자 흐름

1. 운영자가 정상 primary 주문을 확인하고 개발용 장애를 발생시킨다.
2. detector가 3회 연속 readiness 실패를 확인한다. gateway 주문 유입을 닫고 primary DB fence NONE을 확정한다.
3. collector가 로컬 allowlist 증거를 해시·용량·버전 검증한다.
4. Planner가 근거 ID를 포함한 RecoverySpec을 생성한다. 알 수 없는 필수 규칙은 중단 조건으로 남긴다.
5. 별도 호출 Test Author가 명세만 보고 테스트를 작성하고 동결한다. Generator는 그 테스트를 보지 않고 코드를 생성한다.
6. static 정책 + 격리 실행 + 고정 계약/보안 테스트 + 생성 독립 테스트가 모두 통과해야 승인 대기한다.
7. 운영자가 artifact 해시와 결과를 확인해 임시 서비스 활성화를 승인한다.
8. 실제 로컬 HTTP 주문 5건 이상을 받아 SQLite orders+outbox에 원자적으로 저장한다.
9. 원본 앱이 복구돼도 regular write는 닫힌 상태. 운영자가 복귀 준비를 요청하면 주문 중단을 표시하고 임시 쓰기를 동결·drain한다.
10. frozen high-water mark까지 재전송 가능한 sync를 수행한다. 원본 order+receipt를 한 transaction으로 처리한다.
11. key 집합·digest·receipt·ACK 보존이 일치한 결과와 high-water mark에 운영자가 최종 복귀를 승인해야 원본을 연다. 임시 DB는 보존한다.

## 우선순위

| 등급 | 기능 | 이유/완료 증거 |
|---|---|---|
| P0 | 단일 primary 앱 장애, 지속 감지, 증거 bundle | 1회 오류 오탐 방지, artifact 누락/변조 차단 |
| P0 | 3개 실제 독립 모델 호출·bounded retry | 모델 response ID/usage·prompt hash·출력 provenance |
| P0 | 상황별 Python 규칙·라우트·UI 생성 | 개발 A/B에서 행동 경계 테스트와 semantic diff 모두 다름 |
| P0 | generator/test 정보 분리·고정 oracle | 자기 코드에 맞춘 테스트와 공통 명세 오류 구분 |
| P0 | 격리 worker, 정적/동적 hard gate | 정책 fixture 차단·정상 후보 통과; 무제한 호스트 실행 없음 |
| P0 | 두 승인·artifact 결합·재시작 fail closed | 승인 전 주문 불가·변조 승인 무효 |
| P0 | orders+outbox·global key·digest·DB fence | ACK 유실/동시성/동기화 재시도에 중복 저장 효과 없음 |
| P0 | 완전 E2E·로컬 대시보드·기록 모드 | 첫 E2E 11/24 목표, API 장애에도 정직한 재현 |
| P0 | 3개 holdout × 3회 fresh 실험 | 제출 전 최소 비교 증거; 실패도 분모 포함 |
| P1 | 최종 누적 3개 × 10회·확장 실패주입 | 재현성과 불확실성 보고 강화 |
| P1 | React/Vite 대시보드 | 기존 Jinja 충분, 11/28 전 기능 위험을 늘리지 않음 |
| P1 | 이미지 증거 해석·추가 schema 버전·성능 개선 | 텍스트/JSON 근거보다 추론 오류와 검증 비용이 큼 |
| P1 | DB 장애·동기화 장기 중단 연구 | 신뢰 fence 경로가 사라지는 장애는 P0 안전 조건 충족 불가 |
| P2 | microVM/별도 VM·다중 tenant·원격 배포 | 운영 신뢰 경계와 비용/인증/격리 재설계 필요 |
| P2 | 범용 앱·결제·재고·active-active·다중 리전 | 외부 부작용·동시성·정확성 범위가 학기 일정 초과 |

## P0 범위와 가정

- 정상/임시 주문은 하나의 신뢰 gateway를 통한다. primary direct port는 사용자에 공개하지 않는다.
- P0 primary 애플리케이션은 **협조 가능한 시험 대상**: regular write transaction마다 DB fence 검사를 구현한다. 임의의 기존 SaaS에 바로 부착할 수 있는 제품이 아니다.
- PostgreSQL·gateway 저장소·Docker Desktop·control plane이 살아 있고 primary fence에 접근할 수 있어야 한다. fence 확인이 안 되면 안전하게 중단한다.
- 임시 주문은 예약/접수이며 실시간 재고 보장·결제가 아니다. 카탈로그 스냅샷 버전을 표시한다. 오래된 가격/필수 규칙 충돌이면 승인 불가.
- 사용자 식별은 합성 별칭. 배송 주소·전화·카드·외부 알림 없음. 관리자 인증은 별도 로컬 운영자 세션.
- 동기화는 insert-or-return만 허용. 취소/환불/원본 변경 반영은 P2.
- 단일 gateway writer, 단일 recovery run. PC/디스크 파손 이후 RPO=0은 보장하지 않는다.

## P0 완료 조건

- 배포 후보에 대한 실제 LIVE 생성 기록 존재. RECORDED/FAKE는 live 성공률에서 제외.
- 공개 개발 A/B 외 별도 동결 holdout에 동일 평가 oracle 적용. 문자열 hash 차이만으로 생성 의미 차이를 주장하지 않음.
- 모든 hard gate·P0 테스트 통과, activation·failback 승인 각각 기록.
- 최소 5개 임시 ACK 주문과 outbox가 restart 후 보존; sync 2회 후 key/digest/receipt 전수 일치, 의도적 불일치에서는 failback 차단.
- primary 늦은 commit·동일 key 상이 payload·sync ACK 손실·gate 재시작을 실패주입으로 검증.
- 결과 원시 기록에서 성공률·복구 시간·비용을 계산. 목표값과 실제값을 분리.
- 후속 Phase 구현 여부와 검증 상태는 `docs/VERIFICATION.md`로 추적.

## 생성의 진정성

고정 부분: HTTP 입구, writer, 보안 정책, DB, dependency image, JSON worker adapter, 테스트 harness. 생성 부분: `routes.py`의 허용 화면 경로 dispatch, `validation.py`의 근거별 필수 필드/업무 규칙, mapping, HTML 필드. 고정 프레임은 pack 이름으로 완성 구현을 선택하지 않는다. Generator에게 pack별 완성 코드·정답 oracle을 주지 않는다. 코드·모델 호출 기록·행동 테스트를 함께 제시한다.
