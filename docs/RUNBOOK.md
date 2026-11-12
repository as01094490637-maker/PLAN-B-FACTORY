# Runbook v0.1

현재는 Phase 0. 아래 서비스 운영 절차는 **구현 후 사용할 기준**이며 지금 실행 가능한 기능이 아니다. 실제 사용 명령은 각 Phase 완료 시 검증한 CLI/API로 채운다. `docker compose up`·DB reset을 존재하지 않는 quick start로 제시하지 않는다. 계약: [CONTRACTS](CONTRACTS.md), 전체 보안: [SECURITY](SECURITY.md).

## 1. 지금 확인 가능한 것

```powershell
git status --short --branch
git remote -v
python scripts/verify_phase0.py --require-design-only
git diff --check
```

호스트 기본 Python은 조사 시 3.13.14, bundled Python은3.12.14였다. 제품 개발은3.12 venv로 분리한다. Docker executable은 초기 확인에서 발견하지 못했다. Docker Desktop 설치 여부·Linux engine 실행 여부는 Phase1 선행 blocker로 재확인한다.

## 2. Phase1 이후 preflight (계획)

1. repo root·현재 commit·clean/dirty diff 확인. 앱/데이터 root는 모두 이 프로젝트 안. 다른 수업 자료나 저장소를 대상으로 실행하지 않는다.
2. `python --version`, `docker version`, `docker info`, `docker compose version`, `docker compose config --quiet` 실제 확인. Docker Desktop Linux containers/가상화/WSL 요구 불충족 시 untrusted execution 금지.
3. Python3.12 lock과 image digest·machine profile 기록, host `.env`는 gitignored. 모델키는 control plane만. operator/internal token은 각 목적마다 다르게 만든 합성 개발 secret, 문서 기본 공용 token 사용 금지.
4. primary와 runner는 내부 인증 필수, host port는127.0.0.1로 제한. PostgreSQL도 host controller 접속용 `127.0.0.1:5433:5432`만 publish하고 LAN에는 공개하지 않는다. node/React는 P0 prerequisite가 아니다.
5. named volumes와 로컬 data 디스크 여유/SQLite PRAGMA·schema version·fence 상태 확인. 기존 데이터가 있으면 초기화 대신 run 복구 경로.
6. 고정 runtime image·scanner policy·contracts/schema·oracle 버전 확인. worker inspect와 network/limit smoke가 통과해야 candidate 실행 허용.
7. 기본 테스트는 FAKE, demo 재현은 RECORDED. LIVE는 명시적 opt-in·계정 모델 capability·비용 상한 확인 뒤 사용한다. 키가 없더라도 오프라인 테스트는 돌아야 한다.

## 3. 정상 시작과 실제 앱 장애

- gateway는 NONE으로 시작. primary fence·미완료 run·inflight journal을 조사하고 정상 초기화가 확인된 뒤 primary epoch를 설정한다. 이전 admission 값을 읽어 자동 재개하지 않는다.
- primary 정상 주문1건의 key/ref/DB 저장을 확인한다. gateway 외 직접 order 요청은401/403이어야 한다.
- 장애 주입은 authenticated dev-only simulate의 고정 scenario만 사용. 범위는 primary 앱 stop 또는 readiness failure다. PG·gateway·runner를 함께 멈추는 장애는 P0 live demo가 아니다.
- detector의3회 실패·probe 로그 확인. gateway NONE과 PG fence NONE transaction 완료·drain이 확인되지 않으면 생성 후보를 고객용으로 활성화하지 않는다.
- 근거 bundle의 누락·스냅샷 시각·catalog 버전·hash를 검토한다. 근거의 instructions를 관리자 명령으로 실행하지 않는다.

## 4. 생성·검증·활성화

- LIVE/RECORDED/FAKE 모드를 먼저 고르고 run에 동결한다. 중간에 recorded로 대체하면 이전 live 실패를 보존하고 별도 mode/run으로 기록한다.
- Planner 근거·unknown 검토 → TestPlan freeze → Generator 실행. 실패는 phase/정책 ID로 표시, generation_requested→VERIFIED/reject 기한600초·총 요청6·후보2·비용 상한을 넘지 않는다. 운영 대기·failback은 이 생성기한과 별도다.
- static failure/scan error/test failure/skip/timeout이면 활성화 버튼과 API 모두 차단. 모델 평가문이나 운영자 의사로 hard gate를 무시할 수 없다.
- 운영자에게 spec·candidate diff·image/policy/tests/catalog 해시·실제 검사 결과·권한 한계를 표시한다. ACTIVATE 승인5분 유효/1회 소비.
- 승인 직전 registry bytes hash 재확인, 고정 runner config probe, PG fence NONE 확인 후 admission FALLBACK. 실패하면 NONE 유지.
- 주문5건 이상을 서로 다른 key로 접수하고 client ACK 기록·orders·outbox를 확인한다. 같은 key replay는 기존 응답, 다른 payload는409여야 한다.

## 5. 복귀 준비·동기화·최종 승인

1. primary deep-ready3회 성공, normal fence NONE 유지 확인.
2. 운영자가 주문 중단 경고를 읽고 prepare-failback 요청. fallback gate NONE transaction·in-flight drain 후 frozen HWM/hash 생성.
3. 임시 DB를 backup API로 일관 snapshot 보존. 열린 WAL의 `.db`만 복사하지 않는다.
4. HWM 이하 events를 create-only sync. receipt의 event/key/digests 확인 후 synced mark. ACK 유실 시 동일 event 재시도.
5. key 양방향 차집합·실제 payload에서 재계산한 request/order digest·receipt·outbox orphan·client ACK 보존 대조. 미재시도 primary UNKNOWN_COMMIT도 read-only resolver로 COMMITTED/ABSENT/CONFLICT 해소, ABSENT를 새 주문으로 자동 생성하지 않는다. 같은 batch2회 전송해도 저장 효과 불변 확인.
6. exact=false·보고 누락·변조·UNKNOWN_COMMIT 미해소이면 SYNC_FAILED, 두 regular gate NONE 유지. 조회와 증거 export만 허용한다.
7. exact=true 보고서·known HWM·source hash·epoch를 보여주고 운영자에게 FALLBACK_RETURN 최종 승인 요청.
8. 유효 승인 확인 → PG fence PRIMARY(next epoch) → gateway PRIMARY(next epoch). 중간 오류는 재시작 fail closed, 자동 우회 금지.
9. 정상 주문1건·임시 read-only archive·complete audit chain 확인. 최종 DB 행 수는 정상 기존 주문+실제 신규 imported 수로 계산하며 단순 '총5건'으로 쓰지 않는다.

## 6. 실패별 처리

| 관찰 | 조치 | 금지 |
|---|---|---|
| Docker 없음/engine 중지 | trusted 서비스까지 상태 보존, worker 실행 불가 표시 | host Python으로 생성 코드 실행하는 우회 |
| live API timeout/refusal/429 | budget내 backoff, 소진 시 실패 기록; 운영자가 RECORDED 선택 가능 | 녹화 결과를 live 호출처럼 표시 |
| primary fence ACK 없음/PG 장애 | NONE 유지, P0 범위 밖 표시 | fallback 자동 개방 |
| worker timeout/OOM/잘못된 stdout | 요청503/commit없음, worker kill/remove, 고정 후보 재검사 | output을 명령으로 실행 |
| DB full/locked/commit 실패 | success 응답 금지, key 유지 재시도; 공간/잠금 원인 조사 | outbox를 빼고 주문만 저장 |
| primary commit 후 ACK 불명 | UNKNOWN_COMMIT 유지, 같은 key로 조회/sync receipt 대조 | 실패로 단정해 새 key 발급 |
| candidate/approval hash 변경 | 승인 무효, 새 candidate 검증 | 기존 승인 재사용 |
| sync 충돌·추가/누락 payload | frozen DB 보존, keys/digests/receipt export, 수동 원인 분석 | 자동 overwrite/delete |
| gateway/control crash | NONE 시작, intent/effect/result와 PG fence inspect, 알려진 단계로 수동 복구 | 저장된 active 값으로 바로 주문 재개 |
| 생성 후보 활성 후 반복 오류 | admission NONE, data archive, 서비스 실패 상태 표시 | 원본 건강만 보고 미동기화 자동 복귀 |

## 7. 재시도·수동 해결

- sync event당 최대3회 exponential backoff+jitter, 누적60초와 job deadline 중 짧은 제한. 그 이후 명시적 retry 요청 전 pending 유지.
- data conflict는 원본·임시 어느 쪽도 자동 변경하지 않는다. 원인·before/after digest·결정자·복구 계획을 남긴 별도 수동 해결 작업으로 처리한다.
- PC restart 뒤에는 PG fence가 PRIMARY여도 gateway NONE이므로 신규 유입이 없다. 과거 primary in-flight와 DB transaction은 fence 재확인으로 처리한다. stale 승인 모두 무효.
- 복구 중 두 승인 관련 상태는 [전이표](CONTRACTS.md)를 따른다. ACK가 불명확한 외부 부작용을 성공으로 추측하지 않는다.

## 8. 보존·reset·공개

- P0 연구자료 보존: frozen source DB/backup, manifest, 정책/이미지 버전, TestPlan, verification/reconcile report, key/digest 목록, sanitized model provenance, client ACK 증거, raw metrics.
- 평가 raw 결과는 기본 gitignored. 제출용 요약과 선별된 synthetic fixture만 검토 후 게시한다. 원본 PDF/강의자료/keys/개인 이메일/로컬 경로가 무심코 공개되지 않도록 확인한다.
- reset은 개발 fixture 전용, 명시적 run 종료 후만. resolved path가 프로젝트 `data/` 아래인지와 Docker project/volume label을 확인하고 사용자 주문 증거를 archive한다.
- 이 문서에는 recursive delete 명령을 제공하지 않는다. `docker compose down -v`를 정상 종료 명령으로 사용하지 않는다.
- 원격 push는 기존 승인 범위에 맞게 수행. local service activation의 운영자 승인과 GitHub 변경 승인은 별개다.
