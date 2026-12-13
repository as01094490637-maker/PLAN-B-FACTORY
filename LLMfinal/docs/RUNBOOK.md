# Runbook v0.3

Phase3의 결정론적 장애 탐지·쓰기 닫기·workflow·증거 수집까지 로컬 완료했다(종료 기록2026-11-17 KST, VERIFICATION §10). 현재 동작은 CONTEXT_READY 또는 차단 상태까지며 LLM·worker·임시 주문·승인·sync는 없다. 아래 후반의 전체 생성/복구 절차는 **후속 구현 기준**이다. 검증용 container/volume과 host process는 정리되어 현재 서비스가 켜져 있다는 뜻은 아니다. 계약: [CONTRACTS](CONTRACTS.md), 전체 보안: [SECURITY](SECURITY.md).

## 1. 지금 확인 가능한 것

```powershell
git status --short --branch
git remote -v
uv run --locked python scripts/verify_phase0.py
uv run --locked python -m pytest tests/unit tests/contract tests/adversarial -q -m 'phase1 or phase2 or phase3'
git diff --check
```

호스트 기본 Python은3.13.14, Phase1 개발/재현 venv는3.12.13으로 분리했다. uv0.11.8과 lock으로 동일 의존성을 재설치했다. WSL3.0.5·Docker Desktop4.99.0 per-user 설치 후 사용자 재부팅·초기 로그인과 Linux engine 검증을 완료했다. client/server29.9.3·Compose5.7.0이다. `--require-design-only`는 과거 Phase0 전용 검사이므로 이제 사용하지 않는다.

### 환경 gate 재검증 절차 (2026-11-16 통과)

1. 작업을 저장하고 Windows를 직접 재부팅한다. 에이전트는 자동 재부팅하지 않는다.
2. Docker Desktop을 실행하고 약관을 직접 검토한다. 동의를 선택해 엔진이 실행되면 개발 검증을 재개한다. 에이전트는 `--accept-license`나 설정 파일 조작으로 약관을 자동 수락하지 않았다.
3. 새 terminal에서 `wsl --version`, `docker --version`, `docker compose version` 확인. PATH가 아직 갱신되지 않았다면 Docker CLI는 `%LOCALAPPDATA%\Programs\DockerDesktop\resources\bin\docker.exe`에 있다.
4. context endpoint가 로컬 npipe/로컬 socket이고 `docker info`의 OSType이 linux인지 확인한다. 외부 DOCKER_HOST/ssh/tcp context에 테스트를 실행하지 않는다.
5. 임의의 고유 `phase1-gate-<uuid>` Compose project 이름으로 synthetic PG_PASSWORD와 `PRIMARY_HOST_PORT=18001`을 자식 환경에만 주고 `COMPOSE_DISABLE_ENV_FILE=true`로 자동 .env 읽기를 차단한다. config→고정 이미지 build→trusted postgres/primary up→health/inspect 순서로 확인한다. 이 PC는 OS 제외 범위 때문에8001 bind가 불가했다. PG는5433이다.
6. 기대 결과는18001의 live200, ready503, orders404다. primary non-root/read-only/cap-drop/no-new-privileges·자원 제한·loopback port·모델키/DB비밀 미전달을 inspect하고, PG health/host5433 접속·프로젝트 전용 volume을 확인한다. requested HostConfig뿐 아니라 NetworkSettings의 실제 port mapping도 비교한다. 신뢰 서비스의 project bridge는 internal=false이며 outbound 격리를 보장하지 않는다. generated worker를 연결하지 않는다.
7. 증거 수집 후 project/volume label이 해당 일회용 project인지 확인한 자원만 종료한다. 무인자 prune이나 다른 프로젝트 volume 삭제는 금지한다.
8. 실제 결과를 VERIFICATION에 남긴다. 이 Phase1 절차는11/16에 통과했고, 이후 별도 요청으로 Phase2/3도 완료했다(§9–10). Phase4는 별도 요청 전 시작하지 않는다.

### Phase2 실제 DB·HTTP 재검증

```powershell
uv run --locked python scripts/verify_phase2.py
```

- local Linux engine과18000/18001/5433을 확인하고 고유 `phase2-gate-<uuid>`만 만든다. 기본 compose와 phase2 overlay를 함께 사용한다. secrets는 자식 메모리에 생성하고 .env/실제 credential을 읽지 않는다.
- disposable marker·host/실제hostaddr127.0.0.1·port5433·DB이름·빈 schema/roles를 확인한 뒤에만 초기화한다. `scripts/init_phase2_db.py`는 기존 데이터/함수/role을 갱신하지 않으며 운영 DB에 사용하지 않는다.
- primary regular-role·controller-fence·read-only observer 권한, PG 잠금/응답 유실 테스트를 실제 실행한다. PG를 쓴 테스트가 skip이면 성공 처리하지 않는다.
- host gateway는 별도 SQLite에서 NONE으로 부팅한다. 테스트만 인증된 명시적 PG fence CAS→gateway PRIMARY를 수행한다. 이 명령은 자동 복구 controller 구현이 아니다.
- HTTP 주문20개/충돌/조회 key/close+drain/restart/DB stop을 확인하고 host process를 종료한다. 소유 label을 확인한 정확한 project의 fixture volume만 정리한다. 원시 결과는 tmp project 폴더에 보존한다.
- 기본 compose만 실행한 primary는 phase1 health profile(live200/ready503)이다. phase2 overlay+빈 fixture 준비 후 primary deep-ready는 fenceNONE에서도200일 수 있지만 gateway admission NONE의 readiness/주문은503이다.

### Phase3 실제 장애·증거·재시작 재검증

```powershell
uv run --locked python scripts/verify_phase3.py
```

- 이 wrapper는 선행 Phase2 fixture와 DB/HTTP 검증을 포함한다. localhost18000/18001/18002/5433이 비어 있어야 하며 고유 `phase3-gate-<uuid>` project만 준비한다. 기본 Compose+Phase2/3 overlay를 사용한다. 다른 서비스/DB를 종료하거나 reset하지 않는다.
- fault는 기본 비활성이다. Phase3 overlay의 명시적 true flag와 별도 fault token으로 fixed readiness_failure/clear만 활성화한다. gateway/controller/fault/operator 네 capability는 서로 다르게 만들고 admin DB/model key는 서비스 자식 환경에 주지 않는다. gateway는 observer role만, control은 controller_fence role만 갖는다. PBF_TEST_* fixture secret을 이들 서비스에 상속하지 않는다.
- source pack은 실제 GET catalog의 상품/버전을 현재 채집 시각의 별도 합성 snapshot으로 만들고 checked-in service.md/schema.sql을 텍스트로 읽는다. DB schema query를 수행했다고 표시하지 않는다. 원본 fixture 날짜/bytes를 수정하지 않으며 source/registry는 해당 tmp project에만 만든다.
- control은 startup 시 gateway close/drain을 먼저 수행한다. 정상 주문을 확인할 때는 그 이후 harness가 명시적으로 정상 PG fence/admission을 연다. 자동 개방이 아니다. transient1회는 incident가 없어야 하고, 지속3회 실패는 동일 incident/run에서 admission NONE/drain→PG NONE→byte-bound CONTEXT_READY로 이어져야 한다.
- clear 뒤3회 정상 probe는 stable 관찰만 남긴다. gateway는 NONE을 유지한다. registry 변조는 재검사 실패, control restart는 같은 run의 RECOVERY_REQUIRED, 실제 PG 중지는 RECOVERY_REQUIRED와 evidence 미게시로 확인한다.
- events API는 첫100개만 반환하며 pagination이 없다. 전체 audit 증거는 보존한 원시 SQLite/JUnit/report와 함께 확인한다. bounded 조회를 전체 export라고 표시하지 않는다.
- host process는 이 harness가 생성한 핸들만 terminate→최대10초 wait→필요 시 kill→최대5초 wait로 정리한다. project/volume label 확인 후 해당 fixture만 down한다. build cache/image와 검증 원시 파일은 유지한다. 정상 서비스 종료에 fixture용 volume 삭제 명령을 그대로 적용하지 않는다.
- 최종 기록은 `tmp/phase3-gate-d2ebb594ba63/report.json`의 success=true/cleanup=passed, raw finished_utc=2026-11-16T07:39:24Z다. 종료 문서 기록일11/17과 구분하며 Phase4·실제 모델 호출은 시작하지 않는다.

## 2. 전체 복구 구현을 위한 preflight (후속 단계 기준)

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
- 현재 장애 주입은 authenticated dev-only simulate의 고정 readiness_failure/clear만 사용한다. primary 앱 stop은 향후 운영 시나리오이며 현재 endpoint에 임의 process/network 인자를 받지 않는다. PG 중지는 fence 불가 시 차단을 검증하는 별도 실패 실험이고 P0 대체 서비스 성공으로 표시하지 않는다.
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
- reset은 개발 fixture 전용, 명시적 run 종료 후만. 지속 runtime DB는 프로젝트 `data/` 경로를 확인하고 증거를 archive한다. 재현 harness의 별도 예외는 프로젝트 `tmp/<고유 gate>/` 및 소유 label이 확인된 새 disposable PG volume뿐이다. 다른 프로젝트/기존 데이터/사용자 주문을 reset하지 않는다.
- 이 문서에는 recursive delete 명령을 제공하지 않는다. `docker compose down -v`를 정상 종료 명령으로 사용하지 않는다.
- 원격 push는 기존 승인 범위에 맞게 수행. local service activation의 운영자 승인과 GitHub 변경 승인은 별개다.
