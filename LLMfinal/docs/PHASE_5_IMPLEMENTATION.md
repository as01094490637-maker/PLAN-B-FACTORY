# Phase 5 구현·검증 기록

기록일: 2026-11-27. 이 문서는 Phase5 구현 상태와 실제 관찰을 기록한다. API·데이터 계약의 기준은 `packages/contracts/`, 보안 정책의 기준은 `docs/SECURITY.md` 및 `packages/security/`이다. **현재 새 LIVE 후보의 전체 Phase5 통과는 확인되지 않았다. Phase6 활성화·실제 임시 주문·동기화 완료를 의미하지 않는다.**

## 구현된 경계와 인터페이스

|구성|책임·산출물|
|---|---|
|`packages/security/`|정확한7경로·용량·mapping/spec·Python AST/import/call·Jinja 구문·HTML/CSS·비밀 패턴의10개 필수 정적 검사. 생성 소스를 호스트에서 import/exec하지 않는다.|
|`apps/generated_runtime/`|고정 JSON ABI, 읽은 동일 bytes의 SHA 검증, 제한 컨테이너 내부에서만 생성 Python 실행·Jinja 렌더링. 의존성/entrypoint는 고정 이미지에 포함한다.|
|`apps/runner/registry.py`|원본 JobReport·Spec·TestPlan·catalog·evidence·실제7파일을 검증하고 별도 frozen registry에 복사한다. 원래 candidate 폴더를 수정하지 않는다.|
|`apps/runner/broker.py`|VERIFY 전용 Docker 제어. 시작 전 실제 inspect, worker 요청/응답 대응 검증, 원래 job deadline, 소유 label+ID 정리. create 실패 단계와 명령 요약도 기록한다. SERVE·admission·운영자 승인을 제공하지 않는다.|
|`apps/runner/readiness.py`, `probes.py`|고정 신뢰 probe14종의 실제 Docker 관측을 image/source/profile 및 원시 출력·inspect·관측에 결합한다. `passed:true`만 있는 임의 JSON은 거절한다.|
|`apps/runner/harness.py`, `suites.py`|빈 합성 fixture의 고정 사례, 모델이 작성한 닫힌 DSL 사례, 별도 human oracle을 실행한다. fixture의201/delta1은 실제 주문 DB 저장이 아니다.|
|`apps/runner/verification.py`|F01–F24·authored·oracle의 실제 사례 ledger에서 counts/timeout/eligible 계산. source·oracle·등록·policy·runtime의 시작/끝 binding을 재검사한다.|
|`VerificationService.load_report(...)`|저장된 보고서를 다시 읽고 필수 사례/variant 집합, 정의/hash, 그룹 결과, raw worker stream/inspect, 응답ID·operation·assertion, counts/timeout을 재검산한다. 그 자체로 서비스 실행 권한이 되지 않는다.|

공개 wire DTO에 새 필드를 추가하지 않았다. private WorkerInvocation은 공개 WorkerRequest와 정확한7파일 SHA/candidate SHA를 감싼다. 호출자가 image·mount·command·network·환경변수·임의 deadline을 고를 수 없다. 경로는 프로젝트 `tmp/` 또는 `generation_workspace/`에 한정한다.

### 사용 명령

```powershell
.\.venv\Scripts\python.exe scripts/verify_phase5.py --prepare-runtime
.\.venv\Scripts\python.exe scripts/verify_phase5.py --run-dir tmp/<generation-run> --job-id <uuid> --candidate-id <uuid> --readiness tmp/<prepared>/readiness.json
```

`--prepare-runtime`은 생성 소스를 포함하지 않는 고정 신뢰 이미지를 build/inspect하고 probe를 실제 실행한다. 정상 readiness는24시간 이내이며, 실제 image/source/profile/probe bytes가 같아야 재사용할 수 있다. 생성 전에 준비하므로 이미지를 만드는 시간을 새 candidate의600초 deadline으로 위장하지 않는다. candidate 검증은 원본 JobReport.deadline_at을 상속한다.

`--diagnostic-only`는 만료된 원본을 실패 분석하는 명시적 경로이며 eligible이 될 수 없다. FAKE/RECORDED도 LIVE 통과 보고서로 승격하지 않는다. CLI exit0은 usable readiness 또는 eligible 검증, exit1은 보존된 검증 실패, exit2는 입력/선행 조건 실패다.

신뢰 프로그램의 연결 예시는 다음과 같다.

```python
service = VerificationService(cli, registry, readiness_path)
outcome = service.verify(selection)
loaded = service.load_report(selection, outcome.report_path, require_eligible=True)
```

selection은 `VerifyRequest(run_id, job_id, candidate_id, candidate_sha256, purpose="VERIFY")`다. 실패 보고서 진단만 할 때 `require_eligible=False`를 쓸 수 있으며, 해당 옵션은 결과를 eligible로 바꾸지 않는다. 과거에 기한 내 완료된 certificate를 읽는 동작과 새 worker를 실행하는 동작은 다르다. Phase6의 별도 승인·serving lease는 아직 제공하지 않는다.

## 실제 실행한 검증

### 오프라인 검증

2026-11-27 05:18 UTC 이전 최종 회귀에서 다음을 실행했다.

```powershell
.\.venv\Scripts\python.exe -m ruff check apps/runner packages/security apps/generated_runtime scripts/verify_phase5.py tests/unit/test_phase5* tests/adversarial/test_phase5* tests/integration/test_phase5.py
.\.venv\Scripts\python.exe -m mypy apps/runner packages/security apps/generated_runtime scripts/verify_phase5.py
.\.venv\Scripts\python.exe -m pytest tests/unit/test_phase5_runner.py tests/unit/test_phase5_security.py tests/unit/test_phase5_spec_evaluation.py tests/unit/test_phase5_worker.py tests/unit/test_phase5_verification.py tests/adversarial/test_phase5_security.py -q
git diff --check
```

결과: Ruff 통과, Mypy25개 source file 통과, pytest **250 passed /22.77초**, diff whitespace 오류 없음. Git의 AGENTS/README CRLF→LF 안내는 출력됐으며 다른 작업의 변경을 수정하지 않았다. 이 수치는 실제 모델 생성 성공률이 아니다.

중요 회귀에는 누락/중복 사례 counts, oracle의 evidence 결합, source/spec/plan/image/policy/deadline 변조 거절, raw 관측이 없는 `passed:true` probe 거절, 미실행 variant의 pass 위장 거절, worker 증거 없는 pass 거절, 잘못된 create stdout 이후 소유 container 정리, 분리된 폼/비활성 control/중첩 form/닫히지 않은 form 거절이 포함된다.

### Docker 격리 실측

실제 Desktop4.99.0/Engine29.9.3 Linux 환경에서 readiness14종을 실행했다. 증거는 `tmp/phase5-runtime-592179bd8ec5/readiness.json`과 그 디렉터리의 probe별 JSON/stdout/stderr다. worker image ID는 `sha256:ddd105c053f3dae45477b6a0744a804226edf82bd7aa88d5c54c7d5b63978b98`다. 최신 loader로14종의 raw stream hash, inspect, 관측값을 다시 계산해 통과를 확인했다.

|실측|관찰|
|---|---|
|stdin frame/출력 분리|stdin EOF 전에 한 줄 처리·응답, stdout/stderr 분리|
|선행 inspect 거절|unsafe network 관측을 거절하고 진단 container를 시작하지 않음|
|CLI 조기 종료|CLI가 끝나도 container가 실행 중인 것을 관측한 뒤 소유 container 정리|
|권한|UID/GID10001, effective capabilities0, no_new_privs1|
|읽기 전용|root와candidate 쓰기 EROFS|
|tmpfs|16MiB 제한·noexec·용량 초과 실패|
|network|loopback만 존재, 외부TCP ENETUNREACH101, DNS 및 host gateway 연결 차단|
|host 경계|Docker/containerd socket·mount 밖 canary 경로 접근 불가|
|출력 상한|stdout262144bytes·stderr65536bytes에서 PROCESS_OUTPUT_LIMIT|
|wall timeout|조용한 장기 실행을10초에서 종료·정리|
|memory/PIDs|512MiB에서 OOMKilled/137, 자식63개 이후 fork EAGAIN 및 자식 회수|

이 결과는 해당 로컬 구성의 관측이다. Docker를 완전한 보안 경계로 주장하지 않는다. Windows host errno.ENETUNREACH10051과 Linux probe errno101의 차이 및 `docker inspect`의 부재 응답에 포함된 공백 줄 처리 버그를 실제 시험 중 발견·수정했다.

### HAND_AUTHORED FAKE A/B 통합

별도 FAKE fixture는 Phase4의 실행 실패 tripwire를 고치지 않고 구성했다. A의 근거 line4에 있는 optional allergy field를 포함한 정상 Phase5 시험 스펙을 만들었다. 모델 출력 수정이나 모델 생성 성과가 아니다.

- 에이전트의 실제 Docker 통합: **2 passed /63.19초**. A/B 각각 fixed24/24, authored6/6, oracle5/5. 증거: `tmp/phase5-fake-integration-dev_a-819f0927fd/`, `tmp/phase5-fake-integration-dev_b-88485683d0/`.
- 이후 root의 폼 검증 강화 뒤 실제 Docker 통합: **2 passed /104.48초**(root 관측). 최신 당시 보고서: `tmp/phase5-fake-integration-dev_a-6c93aa8548/`, `tmp/phase5-fake-integration-dev_b-68dbac0656/`. 보고서의 세 suite counts를 직접 읽어 같은24/6/5 전체 통과를 확인했다.
- raw worker stream/inspect 재로딩 강화 뒤 실제 Docker 통합도 **2 passed /89.80초**로 확인했다. A/B 각각 fixed24/24·authored6/6·oracle5/5, timeout=false였다. 두 보고서 모두 `load_report(require_eligible=False)` 재로딩을 통과했고, `True`는 `VERIFICATION_NOT_ELIGIBLE`로 FAKE를 거절했다. 각 profile의15 worker에 대해15 stdout·15 stderr·30 inspect 파일을 다시 검산했다. 증거는 `tmp/phase5-fake-integration-dev_a-6e6cd5a876/`, `tmp/phase5-fake-integration-dev_b-ca0a4ed8a3/`, 종합 audit은 `tmp/phase5-loader-reload-audit-e82130395ed8.json`이다. 이번 실험의30개 소유 container 잔여는0이었다.
- 모든 FAKE 보고서의 eligible은 false다. 이전 보고서를 최신 source fingerprint로 다시 쓰지 않는다. 아래의 지연 create 정리 수정은 이89.80초 실행 뒤 추가됐으므로, 수정 버전의 실제 Docker 회귀 여부는 별도로 구분한다.

실제 통합 명령은 다음과 같으며 새 시험은 LIVE 모델 추론/다른 검증과 자원 경합을 피하도록 순차 실행한다.

```powershell
$env:PLANB_PHASE5_DOCKER='1'
$env:PLANB_PHASE5_READINESS='tmp/phase5-runtime-592179bd8ec5/readiness.json'
.\.venv\Scripts\python.exe -m pytest tests/integration/test_phase5.py -q -x
```

### LIVE 후보 실패 관찰

P15 A의 실제 모델 생성 candidate는 정적 CSS_SYNTAX로 차단됐다. fixed24개 중14개 guard/probe만 실행·통과했고 authored/oracle은 실행되지 않았다. timeout=false, eligible=false. root 관측 `tmp/p15-live-a-verification-20261127.json`; 독립 중복 확인 `tmp/p15-phase5-cli.json`은 같은 source의 추가 실패 진단이며 새 생성 성공/별도 성공 trial로 집계하지 않는다.

P17 B의 root 실제 검증(`tmp/p17-live-b-verification-20261127.json`)은 static10개를 통과했지만 validator의 `order['items'].items()` 사용이 공개 ABI의 list와 맞지 않았다. fixed22/24, authored3/6, oracle0/5, timeout=true, eligible=false였다. 원본 소스·출력은 수정하지 않았다.

P17 B F06의 별도 timeout ledger는 duration11047ms, container_id=null, inspect_before/after=null, worker command=null, cleanup_complete=true였다. 이는 생성 코드의 무한 실행을 입증하지 않으며 create/선행 제어 단계 timeout으로 해석된다. 다른 validator 사례는 약2.3–2.7초에 WORKER_EXECUTION_FAILED였다. 당시 CPU/메모리/Engine 대기열 계측이 없으므로 자원 경합이라는 원인은 **미검증**이다. 이후부터 create 명령 요약과 failure_stage를 남긴다. 기존 보고서를 새 필드로 보충하거나 timeout 성공 처리하지 않는다.

P17 A는 Author의 두 응답이 AUTHORED_CONTRACT_INCONSISTENT로 거절되어 candidate가 없었다(root 관측). provider가 raw 응답을 완료한 것과 요구 계약을 통과한 것은 다르다. 다음 LIVE 시도는 별도 job과 변경된 prompt version으로 기록한다.

### 사후 orphan 발견과 cleanup 판정 수정

위 최신 A/B 시험 뒤 전체 verification label 조회에서 이번 실험의 소유IDs에 포함되지 않은 기존 `c4e2d6334e88b444e16c1d004d348fba8955fd223c1fc4457b7c7a8ce630784a`가 발견됐다. 무관한 container를 지우지 않고 먼저 읽기 전용으로 소유권을 확인했다.

- name `/pbf-verify-d4c2f989fe6246a7a9b7b3721e8e18f1`과 label owner가 일치했다.
- 유일한 read-only host mount가 P17B의 registry `288284e75a9245558c0e5acca281db96` /candidate `9b15d8e1-de7a-433a-bc7d-06b68ebe43dc` /`source`와 정확히 일치했고 worker image도 P17B 보고서와 같았다.
- 상태는 `created`, Running=false, StartedAt은0001년으로 한 번도 시작하지 않았다. Created는05:10:36.615Z로 P17B 검증 시간 안이었다. 따라서 **P17B 후보 검증의 소유 orphan은 확인됐다**. 기존 ledger가 owner/name을 보존하지 않았고 F06의 filesystem mtime-duration 근사 구간보다 Created가 약0.876초 앞서므로 특정 F06 실행의 container라고 단정하지 않는다.
- 소유권 audit `tmp/phase5-orphan-ownership-c4e2d6334e88.json`을 먼저 보존했다. 같은 ID/name/owner/mount/image/정지 상태를 다시 검사한 뒤 해당 container 한 개만 `rm`하고 후속 inspect의 no-such를 확인했다. 증거는 `tmp/phase5-orphan-cleanup-c4e2d6334e88.json`이다. 기존 candidate/report/case는 수정하지 않았다.

이 사후 관찰 때문에 기존 `cleanup_complete=true`를 모든 생성 RPC의 최종 상태까지 보장하는 관측으로 사용할 수 없다. Docker create CLI의 timeout/출력 읽기 종료는 daemon의 진행 중인 create RPC 취소를 보장하지 않는다. 당시 name 조회에서 일시적으로 no-such였어도 이후 container가 생길 수 있다.

수정된 broker는 create 전 unique owner/name·selection·image·source·request hash·원래 deadline을 별도 `worker-executions/<owner>/intent.json`에 기록한다. ID를 알 수 없는 실패는 고정된4회 재조회(각 timeout2초, 대기0/0.2/0.5/1초)를 한다. 관측된 동일 name+owner의 container만 ID에 결합해 정리한다. 끝까지 없거나 owner가 다르면 **`unknown_pending`, cleanup_complete=false**로 보존한다. 유한 재조회 뒤의 부재로 미래 생성 불가능을 주장하지 않는다. `outcome.json`과 worker ledger에 name/owner/creation_state/failure_stage를 남겨 후속 재조회를 할 수 있게 한다. 생성되지 않은 것으로 임의 성공 처리하지 않는다.

새 비동기 create 회귀는 신뢰 FakeCLI로 `일시적 부재→지연 생성→소유 정리`, `끝까지 상태 불명`, `다른 owner 거절`의3종을 검증했다. 수정 뒤 Phase5 unit/adversarial 전체는 **253 passed /27.78초**, 전용 검증 회귀는20 passed /11.01초였다. 이는 실제 Docker 지연 RPC를 주입한 실험이 아니다. 이 수정 이후 추가 실제 Docker 실행은 LIVE 추론과 자원 경합을 피하도록 순차 확인한다.

## 남은 완료 조건

1. raw stream/inspect·report loader의 실제 Docker A/B 회귀는 통과했다. 그 뒤 추가된 지연 create 정리 수정의 실제 Docker 실행 여부를 따로 확인하며, unknown_pending은 후속 소유권 재조회가 필요하다.
2. 새 LIVE A/B 후보가 원래600초 안에 정적 검사·필수24개·독립 authored·human oracle를 모두 통과해야 한다. 현재 이 조건의 통과는 확인되지 않았다.
3. 실패/skip/누락/만료를 통과로 보정하지 않고 모델 호출 상한과 원문 증거를 유지한다.
4. 통과 뒤에만 Phase6의 실제 incident run 연결·별도 운영자 승인·serving lease·고정 gateway 브리지·SQLite orders/outbox를 구현한다. 이 문서의 worker fixture201은 그 완료 증거가 아니다.
5. 동일 OS 사용자/admin의 전체 artifact 재작성까지 암호학적으로 방어하는 설계가 아니다. P0는 합성 데이터의 관리된 로컬 시험이다. 원격 게시·운영 credential·실제 결제는 수행하지 않았다.

## P22 검증 전 기한 검토·수정

읽기 검토에서 기존 `_remaining()`과 최종 timeout이 UTC wall clock에만 의존하는 것을 확인했다. 시스템시계가 뒤로 이동하면 원래 job의 실제 남은 시간이 늘어날 수 있었으며, 선언된 container30초 상수도 제어 호출에 일관되게 적용되지 않았다. 실제 PC 시계를 조작하거나 생성 코드를 호스트에서 실행하지 않았다.

수정된 신뢰 코드의 `DeadlineBudget`은 검증 시작의 UTC 시각과 monotonic 시각을 한 번 묶는다. 저장된 원본 JobReport.deadline_at은 그대로 유지하며, 이후 각 요청은 UTC 남은 시간과 감소하는 monotonic 남은 시간 중 짧은 값을 사용한다. container별 총30초 가운데 마지막5초는 정리에 남긴다. create/start/inspect의 주실행은 그 전까지, 소유권 확인·kill/rm·지연 create 재조회는 남은 정리 budget 안에서만 시도한다. 만료 또는 제어 실패로 정리 관측을 끝내지 못하면 완료를 주장하지 않는다. Docker daemon/OS 장애 상황의 물리적 강제 종료를 보장하는 것은 아니다.

verification evidence index에는 실제 monotonic 경과 초와 원래 남은 초를 기록한다. `load_report()`가 이를 원본 deadline/started_at과 대조하고 timeout을 재계산하므로, 벽시계가 뒤로 이동해도 eligible 기한이 늘어나지 않는다. 시스템시계가 앞으로 이동하면 더 일찍 닫히며 기한을 연장하지 않는다. 현재 DTO와 worker/image/probe/readiness 소스는 바꾸지 않았다.

가짜 시계 회귀에서는 처음 남은1초인 budget에 대해 wall clock을120초 뒤로, monotonic을2초 앞으로 옮기면 남은 값이 **-1초**로 유지됨을 확인했다. container 회귀에서는 총30초 중24.5초가 지난 시점의 주실행 budget이0.5초이며25초에서 `CONTAINER_WALL_TIMEOUT`으로 닫히는 것을 확인했다. 전용 회귀 **22 passed /13.00초**, 이어 위와 같은 Phase5 unit/adversarial 전체 명령으로 **255 passed /24.11초**, Ruff 및 Mypy25개 source file 통과를 확인했다. diff whitespace 오류는 없고 기존 AGENTS/README의 CRLF→LF 안내만 출력됐다. 이 결과는 신뢰 unit 시뮬레이션이며 새 LIVE 후보의 통과 결과가 아니다. 실제 Docker/모델 동시 실행은 추가하지 않았다.
