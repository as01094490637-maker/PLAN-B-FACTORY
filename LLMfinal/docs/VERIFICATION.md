# Phase 0 Verification Record

Phase0 작업일: 2026-11-12–2026-11-13 KST. §1–5는 당시 설계/문서 검증 이력, §6–8은 Phase1, §9는 Phase2 이력이다. **최신 상태는 §10의 Phase3 장애 탐지·상태 기록·증거 수집 로컬 완료**다. 종료 문서 기록일은 클라이언트 기준2026-11-17 KST이며 실제 raw run 완료 시각2026-11-16T07:39:24Z와 구분한다. 전체 생성·배포·주문 복구 성공률을 측정한 기록이 아니다.

## 1. 작업 공간과 승인

- 최초 cwd: `<workspace>`. `git status`/`git remote`는 not a git repository. 기존 `새 폴더` 안 강의 자료는 읽기 목록 확인 외 수정하지 않음.
- 사용자 지시에 따라 cwd 내부 `PLAN-B-FACTORY` 하위 프로젝트만 생성, `git init -b main` 성공.
- 연결 GitHub 계정 somi0712 확인, 대상 `somi0712/project`는 metadata size0 및 `git ls-remote`의 refs 없음으로 재확인.
- 사용자는 이 대상과 Phase0 문서 push를 안내한 질문에 '해도돼'로 승인. `origin=https://github.com/somi0712/project.git` 로컬 설정 완료. 최종 remote commit/readback은 아래 절차 후 최종 보고에서 확인한다.
- 초기에는 새 저장소 생성 승인이 없어 원격 생성하지 않았다. 이후 사용자의 명시적 승인에 따른 새 대상/생성 기록은 아래 §4에 추가했다. merge·서비스 배포·모델 API 호출은 수행하지 않았다.

## 2. 실제 수행·관찰

| 명령/작업 | 관찰 | 의미·제한 |
|---|---|---|
| `Get-Location`, `Get-ChildItem`, `rg --files -g AGENTS.md` | 초기 cwd/수업 자료·실제 AGENTS 파일 부재 확인 | 사용자 메시지 지시는 유효, 기존 파일을 덮어쓰지 않음 |
| `pdfinfo <첨부PDF>` | 57쪽, PDF1.7, 비암호화 | 일부 tool file-size 표시는0이라 실제 문서 크기 판정에 쓰지 않음 |
| bundled Python `pypdf.PdfReader` 전체 추출 | 57쪽, 추출65,309자, page marker 기록 | 원문/추출물은 tmp 안, gitignored |
| Poppler render + image inspection | p7 상태도, p8 SQL, p37 Compose 시각 확인 | SQL 공백의 추출 오류를 실제 오타로 보고하지 않음 |
| 공식 1차 출처 열람 | 감사 문서에 18개 검증 기록 및 미검증 출처 구분 | 기술·출처 존재 확인이며 구현 성능 증거 아님 |
| 독립 서브 에이전트3개 병렬 검토 | 감사25개, 보안/QA, 로드맵/평가 작성·교차검토 | 실제 수행한 작업만 기록 |
| `git init -b main` / `git remote -v` | 로컬 main 초기화, origin 대상 확인 | 초기 기존 commit 없음 |
| `git ls-remote origin` | 최초/게시 전 refs 없음 | metadata size만으로 빈 repo라 단정하지 않음 |
| `python --version` | 기본 Python3.13.14 | 제품 목표3.12와 다름, 별도 venv 필요 |
| bundled Python version | Python3.12.14, SQLite3.53.1 | 문서 추출/검증에 사용 가능한 runtime, 제품 venv 설치 증거 아님 |
| `Get-Command docker` 및 기존 Program Files 경로 확인 | executable 발견 못함 | Docker Desktop/engine/WSL 실효 격리 미검증. Phase1 preflight blocker |

## 3. 최종 문서 검증 절차

```powershell
python scripts/verify_phase0.py --require-design-only
git add -- .gitignore AGENTS.md README.md docs scripts apps packages tests evidence generation_workspace .github
git diff --cached --check
git diff --cached --stat
git ls-files --cached
```

추가 표준 라이브러리 검증으로 Phase0–10 각각 항목1–10/복사 프롬프트, 테스트 ID 중복/우선순위 수, 문서 UTF8·코드 fence·local links를 확인한다. staged tree를 검사해 원본 PDF/이미지/강의자료/tmp/API key/DB가 포함되지 않았는지 확인한다. 결과는 실제 실행 후 최종 보고에 명시하며 실행 전 성공값을 미리 채우지 않는다.

2026-11-13 실제 결과:

- `python scripts/verify_phase0.py --require-design-only`: exit0, documents_checked=16, test_case_ids=74, unique=74, PASS.
- 표준 라이브러리 단계/사례 검사: exit0, Phase11개·각10항목·프롬프트11개, 사례74개(69 P0/5 P1), ID중복0.
- `git diff --cached --check`: exit0. staged tree36개 파일을 확인했으며 앱 구현 파일은 없음. `.github/workflows`도 placeholder만 존재, CI를 실행했다고 주장하지 않음.
- staged 텍스트/파일종류 검사: 실제 secret 형태3종 패턴, PDF/이미지/강의자료/DB/tmp 포함 여부를 확인. 이 제한된 패턴 검사와 파일 목록 검토는 포괄적 secret 부재 증명이 아니다.

## 4. 원격 게시 확인 절차

검증한 tracked text/placeholder만 GitHub connector로 게시한다. 기존 remote head를 재확인하고 fast-forward/CAS로 반영한다. 게시 후 fetch·remote SHA·local tree 일치·working tree clean 여부를 확인한다. 원격 게시를 서비스 배포나 Phase1 구현으로 해석하지 않는다.

GitHub connector의 README 초기 게시 요청은 실제 `403 Resource not accessible by integration`으로 거부됐다. 이 요청으로 remote commit은 생성되지 않았다. 계정 read 연결과 Contents write 권한이 다름을 확인했다. 동일한 사용자 승인 범위에서 로컬 Git의 기존 인증으로 push 가능한지 별도로 확인하며, 결과를 최종 보고한다.

- 로컬 최초 commit: `a739f0c` (`docs: complete PLAN B FACTORY Phase 0 architecture and development blueprint`),36파일.
- `git -c credential.interactive=never push -u origin main`: exit1, `Cannot prompt because user interactivity has been disabled` / `unable to get password from user`. 사용자 인증을 대신하거나 credential을 추출하지 않았다.
- 브라우저 대안도 확인했으나 현재 Chrome 창은 minimized 상태로 관찰 실패, 재개방 후에도 같은 오류. browser의 로그인 여부나 write 권한은 확인하지 못했다. UI를 통해 remote를 변경하지 않았다.
- **당시 상태: 원격 게시 미완료**. 해당 대상의 권한 문제를 기록했으며, 이후 아래 명시적 승인으로 대상 저장소를 변경했다.
- 최종 로컬 문서 상태를 별도 후속 commit으로 보존한다. 최종 SHA는 `git log -1`과 작업 보고가 기준이다.

후속 인증 확인:

- `git credential-manager github login --browser --username somi0712`의 사용자 인증 절차가 exit0으로 종료됐다.
- `git credential-manager github list` 결과 실제 인증 계정은 `as01094490637-maker`였다. 로그인 요청의 username 인자만으로 실제 OAuth 계정이 선택됐다고 가정하지 않는다.
- `git -c credential.interactive=never push -u origin main` 재시도는 exit1: `Permission to somi0712/project.git denied to as01094490637-maker` / HTTP403.
- 이 시점의 문제는 인증 정보 부재에서 **인증 계정과 대상 저장소 권한 불일치**로 바뀌었다. 이 상태에서 사용자에게 대상 변경을 확인했으며 명시적 승인 전에는 origin 변경·새 저장소 생성을 하지 않았다.
- 재확인한 `git ls-remote origin`은 refs가 없었다. 원격 게시 성공을 주장하지 않는다.

새 대상에 대한 명시적 승인·생성:

- 사용자가 `as01094490637-maker` 계정으로 대상 변경을 선택하고, 이어서 **새 공개 저장소 PLAN-B-FACTORY 생성 및 게시 승인**을 명시했다.
- 연결된 GitHub connector에는 저장소 생성 기능이 없어, 기존 Git Credential Manager 인증을 GitHub 공식 API 요청에만 사용했다. credential을 파일·로그·모델 입력·원격 저장소에 출력하지 않았다.
- GitHub API 응답: `created=true`, `full_name=as01094490637-maker/PLAN-B-FACTORY`, `private=false`, default branch main. README/license 자동 생성 없이 빈 저장소 생성 성공.
- `git remote set-url origin https://github.com/as01094490637-maker/PLAN-B-FACTORY.git` 완료. 새 origin의 `git ls-remote`에서 초기 refs 없음 확인.
- 게시 전 독립 read-only 검토:36개 tracked 파일(문서16·문서검증 스크립트1·gitignore1·빈 placeholder18), 원본 PDF/이미지/강의자료/DB/credential/앱 구현 없음, 문서 검사 PASS.
- 이번 승인은 Phase0 게시이며 Phase1 구현 승인으로 확장하지 않는다.

게시 성공·실제 검증:

- `git -c credential.interactive=never push -u origin main`: exit0, 새 main 생성 및 origin/main upstream 설정.
- `git fetch origin main`: exit0.
- 첫 게시 검증에서 `git rev-parse HEAD`, `git rev-parse origin/main`, `git ls-remote origin refs/heads/main` 모두 `33f4ba02708177b8a277631d592e1eb339631b4d`로 일치했다.
- `git diff --exit-code HEAD origin/main`: exit0, 원격 내용과 로컬 내용 일치. `git status --short --branch`는 변경 파일 없는 `main...origin/main`.
- 저장소: https://github.com/as01094490637-maker/PLAN-B-FACTORY (public). 기존 sch-gradai/korea-lead/somi0712/project의 내용을 변경하지 않았다.
- 이 게시 결과를 기록한 후속 문서 commit도 같은 main에 push하고 다시 fetch/SHA/working-tree 검증한다. 최종 commit SHA는 Git 이력과 최종 작업 보고가 기준이다.

## 5. Phase 0 종료 당시 미검증/미실행

- Pydantic/DDL 실제 구현, DB schema 설치/transaction/fence race, runtime service startup.
- 실제 LLM 호출·생성 성공률·응답 사용량·가격·모델 접근성.
- Docker/Compose configuration·worker mount/network/resource restrictions·실행 시간.
- 74개 계획 테스트의 runtime 결과, 주문·Outbox·ACK·receipt·sync·failback E2E.
- baseline/holdout 실험, 복구 시간/비용/손실/차단율. 모든 수치는 미측정.
- 발표 선정 여부 및12/13 제출창의 정확한 마감 시각.

위 목록은 Phase0 종료 당시 상태다. 후속 요청으로 진행한 Phase1 결과는 아래에 별도 기록한다.

## 6. Phase 1 로컬 구현·검증 (2026-11-16 KST)

### 범위·환경

- 사용자의 '계속 진행해'를 직전 안내한 Phase1 요청으로 적용했다. Phase2는 시작하지 않았다.
- 시작 상태: main clean, Phase0 commit ddfc4f5. `git fetch origin main` 후 HEAD...origin/main ahead/behind0/0을 확인했다. 로컬 작업 브랜치는 `phase1-contract-foundation`이다. 이번 변경의 원격 push/merge/배포는 수행하지 않았다.
- 기본 Python3.13.14와 분리해 `.venv`/`.venv-repro`에 Python3.12.13 사용. uv0.11.8, Pydantic2.14.3, FastAPI0.163.1, pytest9.2.0, Ruff0.17.5, Mypy1.20.2. 실제 dependency versions/hashes는 uv.lock/runtime requirements.lock에 기록한다.
- build backend setuptools80.9.0은 공식 PyPI metadata로 존재 확인 후 pin했다. source distribution/wheel에는 신뢰 앱·계약·SQL·schema만 포함하며 generated workspace나 테스트를 포함하지 않는다.

### 실제 작성한 기반

- strict Pydantic DTO·closed JSON TestPlan·근거/ID/hash/버전 참조 검사·순수 상태 전이 guard.
- source model/schema export와 drift 검사, API·이벤트·approval·sync typed 계약, 부작용 없는 역할 adapter Protocol.
- SQLite/PostgreSQL DDL 초안, 복합 FK/UNIQUE/CHECK, 초기 gate/fence NONE. 실제 PG role grants/row lock writer나 migration controller는 없다.
- 모든 app package import scaffold, primary GET health 두 endpoint만. liveness200 / readiness503 / order/admin routes404.
- dev_a/dev_b 합성 증거·해시 manifest, LF 고정. 실제 모델 출력이나 holdout 정답이 아니다.
- dependency/runtime lock, SHA-pinned 최소권한 CI, pinned official image Dockerfile·loopback Compose. CI는 로컬 작성 상태이며 원격 실행하지 않았다.

### 실제 관찰한 검증

- `uv sync --locked --group dev`: Python3.12 환경에36개 package 설치/동기화 성공. LLM API 키 없음/호출 없음.
- 별도 `.venv-repro`의 `uv sync --locked --group dev --offline`: cached lock 기반 동일36개 재설치 성공. 네트워크 없이 새 환경 생성 확인.
- `python -m pytest tests/unit tests/contract -q -m phase1`: 최종 기본 환경416 passed(2.45s), 별도 재현 환경416 passed(2.32s), warning0. 이는 전체74개 live/E2E 계획 ID를 완료했다는 의미가 아니다.
- `python -m ruff check .`: 통과. `python -m mypy apps packages`:14개 source file 통과.
- `python scripts/export_contracts.py --check`:65개 export(모델 schema63개+manifest/전이2개)가 원본 모델/DDL·전이와 일치.
- `uv export --locked --no-dev --no-emit-project --format requirements-txt --output-file requirements.lock` 전후 SHA256이 같음을 확인.
- `uv build --offline --out-dir tmp/dist`: 최종 source/wheel 구축 성공. SQL·schema63개·meta·health 모듈 포함, tests/generated workspace 제외를 wheel zip 검사로 확인했다. 빌드 로그/산출물은 gitignored tmp 안에만 있다.
- 신뢰 uvicorn 실제 host process를 loopback 임시 port로 시작: live200, ready503, orders404 확인 후 terminate/wait로 종료. Docker container smoke와 구분한다.
- 초기 health test의 Starlette/httpx deprecation은 httpx.ASGITransport 방식으로 수정했고 최신 suite는 warning 없이 통과했다.
- `git diff --check`: 통과. 최종 상태에서 다시 확인하며 비밀/.env/DB/venv/tmp/build 산출물은 Git에서 제외한다.
- 전체146개 tracked/new 텍스트 파일 검토에서 일반 API/Git token·private key 형태 탐지0. DB/PDF/강의자료/venv/build/tmp 포함 없음. lock의 registry/wheel URL은 pypi.org/files.pythonhosted.org이며 URL credential/query가 없음을 확인했다. 패턴 검사는 모든 secret의 부재 증명이 아니다.
- 독립 infra 통합 검토에서 CI·lock·Docker build allowlist·package data·health 의미의 충돌 없음 확인. Docker 실행 증거는 별개다.

### Docker gate: 미완료

- `Get-Command docker`, 두 일반 Docker Desktop 설치 경로, com.docker.service 확인에서 실행 파일/서비스가 발견되지 않았다.
- `docker version` 실제 시도는 command-not-found, exit1.
- Docker CLI의 info/Compose plugin 명령과 image build/trusted PG+primary container smoke/inspect는 미실행·미검증이다. 아래 standalone 정적 검증과 engine 실행을 구분한다.
- [공식 Docker Compose v5.7.1 release](https://github.com/docker/compose/releases/tag/v5.7.1)의 Windows x86_64 standalone executable과 checksums를 gitignored tmp/tools에만 다운로드했다. API asset digest/공식 checksums/로컬 SHA256 모두 `e4316597452650ae92fe9719a2a7c2fce8f56c5ceafed88d2aed6e39b2b2b2d0`로 일치함을 확인했다.
- `tmp/tools/docker-compose-v5.7.1-windows-x86_64.exe version`: exit0, v5.7.1. 같은 도구 `-f compose.yaml config --quiet`: exit0, 출력 없음. synthetic PG_PASSWORD와 COMPOSE_DISABLE_ENV_FILE을 해당 자식 프로세스에만 전달해 .env/실제 secret 출력이나 시스템 설치 없이 검증했다. 이 결과는 **Compose 정적 구성 통과**이며 Docker daemon/컨테이너 동작 증거가 아니다.
- 공식 registry의 Python3.12-slim/PG17 image digest 및 GitHub Actions ref SHA는 확인했다. 이는 이미지 pull/build/run의 성공 증거가 아니다.
- Phase1의 컨테이너 AC가 남아 있으므로 전체 완료/Phase2 진입으로 처리하지 않는다. Docker Desktop Linux engine 준비 뒤 해당 명령과 trusted health smoke를 실제 실행해야 한다.

### 남은 범위

실제 주문 저장·LLM 호출·코드 생성·scanner/worker 실행·승인·fence/sync/reconciliation 제어·실험은 구현하지 않았다. 계약 shape의 검증 통과를 보안성·데이터 유실0·복구 시간·생성 성공률로 해석하지 않는다.

## 7. Phase 1 환경 준비 후속 (2026-11-16 KST)

사용자의 '그럼 이제 다음꺼 진행해'를 남은 Phase1 환경 gate 진행으로 적용했다. Phase2/원격 push/서비스 배포는 시작하지 않았다.

### 준비 전 관찰

- Windows11 Pro x64 build26200, 약16GiB RAM, firmware virtualization/SLAT 지원, HypervisorPresent=false, 충분한 디스크 여유 확인. Docker/WSL 패키지는 미설치였다.
- WSL 및 VirtualMachinePlatform feature는 Disabled, 준비 전 reboot-pending registry marker는 없었다.
- `wsl --install --no-distribution --web-download --no-launch`는 inbox stub에서 exit1(WSL 미설치)로 종료됐다. 이를 성공으로 처리하지 않고 공식 MSI 경로로 전환했다.

### 실제 수행한 설치·검증

- `Enable-WindowsOptionalFeature -Online -FeatureName <WSL/VMP> -All -NoRestart`: 두 feature 모두 성공, 각각 RestartNeeded=true. 재조회 State=Enabled, RebootPending=true 확인. 자동 재부팅 없음.
- [Microsoft WSL3.0.5 공식 MSI](https://github.com/microsoft/WSL/releases/tag/3.0.5)367,788,032bytes, SHA256 `2313efc5873e3f8552f42e77f950fabd913c0289078fa89d2100f3421a525eaa`가 공식 API digest와 일치. Authenticode Valid, Microsoft Corporation 서명 확인.
- `msiexec /i <verified MSI> /qn /norestart`: exit0. 설치기 성공과 별개로 앞서 활성화한 Windows feature의 재부팅 요구는 유지된다. Ubuntu 등 별도 사용자 distro는 설치하지 않았다.
- [Docker Desktop4.99.0 공식 installer](https://docs.docker.com/desktop/release-notes/#4990)623,969,712bytes, SHA256 `a5e299131c9c53d60f3f752b162078945eb5faf6eedcf0be20a214c6e6cea444`가 공식 checksums와 일치. Authenticode Valid, Docker Inc 서명 확인.
- Docker installer `install --user --quiet --backend=wsl-2`: exit0. `--accept-license` 미사용, EULA 설정 조작 없음. 사용자 전용 `%LOCALAPPDATA%\Programs\DockerDesktop`에 desktop/CLI 설치와 registry DisplayVersion4.99.0 확인. 자동 Desktop 실행/재부팅을 하지 않았다.
- `wsl --version`: exit0, WSL3.0.5.0/kernel6.18.58.1-1. `wsl --status`는 default2를 보고하지만 아직 가상화 platform이 적용되지 않아 WSL2 시작 불가라고 보고했다. feature=Enabled/RebootPending=true/HypervisorPresent=false와 함께 **재부팅 필요 상태**로 판단한다.
- 설치된 전체 경로로 `docker.exe --version`: exit0,29.9.3(build5457199). `docker.exe compose version`: exit0,v5.7.0. 기존 standalone Compose5.7.1과 구분한다.
- `docker.exe context inspect default`: exit0, endpoint `npipe:////./pipe/docker_engine`(로컬). 이 context의 engine version 조회는 exit1, named pipe/server 미실행. CLI가 있다는 이유로 engine 성공 처리하지 않았다.
- installer/체크섬/로그는 gitignored tmp/tools·tmp/setup에만 보관했다. 다운로드와 설치 파일 검증은 실제 서브 에이전트2개가 독립 수행했고 root가 설치 직전 다시 hash/signature를 확인했다.

### 현재 남은 사용자 작업·검증

1. 사용자가 작업을 저장하고 Windows를 재부팅한다. 에이전트는 열린 작업을 방해하는 자동 reboot를 하지 않았다.
2. Docker Desktop을 실행해 약관을 직접 검토한다. 동의를 선택해 Linux engine이 실행되면 알려준다. [공식 문서](https://docs.docker.com/desktop/setup/install/windows-install/#start-docker-desktop)상 약관 동의 전에는 Desktop이 실행되지 않는다.
3. 이후 로컬 context/OSType linux 확인, 고유 임시 Compose project에서 config/build/up/health/inspect를 실제 수행한다. 자세한 기준은 RUNBOOK의 재부팅 후 gate 항목과 기존 CI다.

따라서 **설치는 완료, Phase1 engine/container gate는 아직 미완료**다. 실제 이미지 build/PG 기동·primary 컨테이너 제한 검증·Phase2 주문 기능·LLM 호출·원격 게시를 완료했다고 주장하지 않는다.

## 8. Phase 1 재부팅 후 실제 Docker gate 완료 (2026-11-16 KST)

### 범위·최종 관찰

- 사용자 '재부팅하고 다시 왔어 계속 진행해줘', '로그인 다 해놨어' 후 남은 Phase1 검증을 재개했다. reboot-pending marker=false, HypervisorPresent=true. Docker Desktop 실행·상태 확인에 Computer Use를 사용했으며 인증은 사용자가 직접 완료했다.
- local context=`desktop-linux`, endpoint=`npipe:////./pipe/dockerDesktopLinuxEngine`. Docker client/server29.9.3, bundled Compose5.7.0, OSType=linux, x86_64, kernel6.18.58.1-microsoft-standard-WSL2. engine CPU12/메모리8,253,087,744bytes; 컨테이너별 제한은 별도다.
- Phase1 완료. Phase2 업무 기능·모델 호출·생성 worker·원격 push/merge/CI 실행은 수행하지 않았다. 현재 로컬 작업 branch는 `phase1-contract-foundation`; 로컬 commit은 Git 이력으로 확인한다.

### 실제 실패와 수정

1. 첫 gate `phase1-gate-675b701bb269`:8001 bind가 WinError10013으로 실패했다. `netsh interface ipv4 show excludedportrange protocol=tcp`에서7937–8036 등 예약을 확인했고5433/18001은 실제 bind에 성공했다. OS 예약을 삭제하지 않고 `PRIMARY_HOST_PORT`로 loopback host port만 선택하게 했다(ADR031). 기본8001/이 PC18001/container8000.
2. 두 번째 gate `phase1-gate-722885a1a3eb`: image build exit0(65.88s), PG/primary up/healthy exit0(78.44s)였지만 host HTTP는 WinError10061. requested binding은 있었으나 primary `NetworkSettings.Ports={"8000/tcp":[]}`였다. 이 실행은 실패로 보존했고 project-owned container/network/volume은 정리했다.
3. Architecture/Security 독립 검토 후 고정 신뢰 primary/PG만 project bridge `internal:false`로 변경했다(ADR032). internal-only에서는 gateway가 없어 published port를 만들지 않는다는 [Moby maintainer 설명](https://github.com/moby/moby/discussions/53256)과 실측이 부합한다. 일반 bridge는 outbound 격리를 제공하지 않는다. generated worker의 network=none/bridge 연결 금지는 유지했다. CI에 실제 primary·PG mapping 검사를 추가했다.

### 최종 성공 실행·명령

최종 일회용 project=`phase1-gate-392de2f9a0ce`. 실행 시간11:37:38–11:38:22 KST. 자식 환경에만 합성 PG_PASSWORD, PRIMARY_HOST_PORT=18001, COMPOSE_DISABLE_ENV_FILE=true를 전달했고 .env를 만들지 않았다. 실제 명령은 모두 설치된 Docker CLI의 `--context desktop-linux`를 사용했다.

| 실제 명령/검사 | 결과 |
|---|---|
| `docker context inspect desktop-linux`, `docker version`, `docker info`, `docker compose version` | exit0; local Linux engine 및 위 버전 확인 |
| `docker compose -p phase1-gate-392de2f9a0ce -f compose.yaml config --quiet` | exit0 |
| 같은 project의 `build --pull primary` | exit0,3.41s; 신뢰 고정 source/lock/image만 build |
| 같은 project의 `up --no-build --detach --wait --wait-timeout 90 postgres primary` | exit0,25.56s; 두 컨테이너 healthy |
| `http://127.0.0.1:18001/health/live`, `/health/ready`, `/api/orders` | 각각200(scope=health_scaffold),503(reason=phase1_business_not_implemented),404 |
| primary `docker inspect`와 container 내 uid/gid 조회 |10001:10001, read-only root, privileged=false, cap-drop ALL, no-new-privileges; CPU1/256MiB/PID64; /tmp16MiB tmpfs 외 host mount 없음 |
| primary write probe `/var/tmp/phase1-write-probe` | errno30(EROFS), 실제 rootfs 쓰기 거부 |
| primary env·requested/effective port mapping | PGHOST/PGPORT topology만; PG password/API key 없음;127.0.0.1:18001→8000 일치 |
| PG inspect·host TCP connect | healthy;127.0.0.1:5433→5432 실제 접근;CPU1/512MiB/PID128/no-new-privileges; project named volume만 |
| network/volume inspect | project label 일치; 두 서비스만 같은 bridge, Internal=false. outbound 차단 주장이 아님 |
| `compose exec -T postgres psql -X -v ON_ERROR_STOP=1 -U plan_b_factory -d plan_b_factory -A -t` | BEGIN 안에서 trusted postgres.sql 실행: CREATE TABLE3개, fence=1/NONE/0. ROLLBACK 후 public tables0. schema syntax/초기 제약 smoke이며 writer·role grants·동시성 검증이 아님 |
| 정확한 project/volume label 검증 후 `compose -p phase1-gate-392de2f9a0ce -f compose.yaml down --volumes` | exit0; 해당 project container/network/volume 잔여0. 전역 prune 없음; build cache/image는 유지 |

이 일회성 검증 harness의 최종 관찰41개와 Docker 명령25개 모두 통과, exit0. 스크립트는 gitignored `tmp/verify_phase1_docker_gate.py`, 원시 command 로그·report는 `tmp/phase1-gate-392de2f9a0ce/`에 있다. 실패한 두 실행의 report도 각 project의 tmp 폴더에 보존했다. 재검증 절차는 RUNBOOK/CI가 기준이며 tmp의 원시 로그를 공개 저장소에 게시하지 않는다.

### 최종 오프라인 회귀와 남은 범위

- `.venv/Scripts/python.exe -m pytest tests/unit tests/contract -q -m phase1`: exit0, **418 passed in5.93s**, warning0. 이번에 port profile/신뢰 bridge 정책 반례 방지2개를 추가했다. 전체74개 업무·공격·E2E 계획 사례 완료가 아니다.
- `python -m ruff check .`: exit0. `python -m mypy apps packages`: exit0,14 source files.
- `python scripts/export_contracts.py --check`: exit0,65개 일치. `python scripts/verify_phase0.py`: exit0,문서16개/계획ID74개 고유.
- Compose/CI YAML parse와 CI 내부 Python AST syntax 확인 exit0. 원격 GitHub Actions는 미실행이며 로컬 검증을 원격 결과로 표시하지 않는다.
- 문서/보안/포트 결정·CI를 갱신했다. 최종 staged whitespace exit0, tracked146개/staged122개 범위 검사에서 원본 PDF/이미지/설치기/DB/tmp/credential 파일 포함0, 일반 credential/private-key 패턴 탐지0, unstaged 변경0을 확인했다. 패턴 검사는 모든 secret 부재의 증명은 아니다. 독립 종료 검토에서도 현재 상태·과거 실패 기록·생성 worker/Phase2 미구현 구분에 필수 수정 없음 확인.
- 주문/fence 경쟁·Outbox 실제 writer·승인·동기화·LLM·생성 worker network-none 강제·보안 scanner·평가 수치는 이후 단계에 남아 있다. 이번 결과로 운영 안전성이나 DR 성공을 주장하지 않는다.

## 9. Phase2 정상 주문·단일 쓰기 경로 로컬 완료 (2026-11-16 KST)

### 요청·기준·변경 범위

- Phase1 gate 완료 후 local commit `edcb94de9a137151192445d56e9f4fade155932e`로 보존했다. 이후 사용자의 별도 '계속 진행해'를 Phase2 진행 요청으로 적용하고 `phase2-primary-gateway` branch를 만들었다. 원격 push/merge/CI 실행/서비스 배포는 하지 않았다.
- 구현: 인증된 primary catalog/order/read, 신뢰 가격·원본 dev_a/dev_b 규칙, 전역 key·정규 request/order digest, 고정 PG submit function의 fence FOR UPDATE, DB 역할 분리, gateway sole writer·SQLite journal/audit·admission CAS/drain·재시작 NONE, 제한 HTTP/JSON/Host/Origin.
- 기본 Compose의 무설정 phase1 health profile은 유지했다. `compose.phase2.yaml`은 regular-role credential/token만 primary에 전달한다. Docker build allowlist도 고정 primary·공통 계약·합성 catalog만 확장했다. gateway는 host18000, primary18001, PG5433로 실제 검증했다.
- S0/S1은 `packages/evaluation/baselines.py`의 frozen validation component만 구현했다. baseline UI/승인/writer/sync 통합·G 조건·holdout 실험 결과는 없다.

### 독립 검토에서 보완한 결함

1. gateway body read에5초 total deadline·disconnect 오류를 추가하고, close/drain 중 admission reopen 명령을 별도 transition mutex로 직렬화했다. slow stream/동시 명령 회귀 테스트로 확인했다.
2. local DSN의 표시 host만 검사하면 `hostaddr`/PGHOSTADDR로 실제 접속 대상을 바꿀 수 있어 명시적 actual hostaddr127.0.0.1을 강제했다. 다른 hostaddr/port/DB 반례7개를 테스트했다.
3. initializer가 테이블 수만 보던 범위를 public relation/sequence/routine/type까지 확대하고 기존 role을 거부했다. SQL은 CREATE FUNCTION만 사용해 기존 함수를 덮어쓰지 않는다. 기존 DB migration 기능이 아니다.
4. S1의 선언 field type 검사를 추가했다. CatalogSnapshot.sha256은 정규형(JSON에서 sha256 제외), EvidenceArtifact.sha256은 raw bytes로 구분하고 fixture/문서를 일치시켰다.
5. AdmissionRequest를 공통 models.py로 승격하고 새 runtime SQL의 hash를 schema manifest에 포함했다. export는 모델64개+manifest/전이2개=66개다.

### 실제 실행 결과

- `.venv/Scripts/python.exe -m pytest tests/unit tests/contract -q -m 'phase1 or phase2'`: **508 passed in9.46s**, exit0. Phase1 회귀420개와 Phase2 오프라인88개다. 공유 AdmissionRequest schema 검사2개가 Phase1 범위에 추가됐다.
- `python -m ruff check .`: exit0. `python -m mypy apps packages`: exit0,22 source files. `python scripts/export_contracts.py --check`: exit0,66개 일치. 문서 검사 exit0,16문서/74고유 계획ID. Compose/overlay/CI YAML 및 CI 내부 Python AST syntax 통과.
- `python scripts/verify_phase2.py`: 첫 실제 run `phase2-gate-774f6bedfc79`도 통과했고, 독립 검토 보완 뒤 최종 run **phase2-gate-604e56684d49**가 exit0으로 다시 통과했다. 최종 완료15:23:38 KST. Docker client/server29.9.3, local desktop-linux context를 사용했다.
- 최종 runtime suite: **102 passed,420 deselected in13.37s**, failed0/error0/skipped0. 이102개는 위88개 오프라인 Phase2 테스트와 **실제 PG 통합14개**이며508+102개 모두 서로 다른 테스트라는 뜻이 아니다.
- 실제 PG14개는 같은 key20개 병렬 저장1건/상이 payload충돌/NONE·stale epoch 거부/실제 row-lock 대기 관측/진행 중 commit과 fence close 직렬화/regular role raw DML 및 PUBLIC execute 차단/observer 쓰기 차단/인증 우회·client price 거절/DB 불가/commit 후 ACK 유실과 같은 key 재시도/actual payload 변조 차단을 검증한다.
- 별도 실제 socket HTTP: gateway NONE 부팅503, configured primary deep-ready200, primary 무인증 접근401, 인증된 fence CAS+admission 개방 후 ready200. 같은 key20개 동시 POST는 **신규201 1회+replay200 19회, 동일 ref, PG row1개**였다. 다른 payload409, matching key 조회200/다른 key404.
- 인증된 gateway close+drain→PG fence NONE CAS 뒤 신규 주문503. gateway host process를 재시작해 NONE과 journal COMMITTED20개를 재확인했다. 실제 `compose stop postgres` 후 primary readiness503을 확인했다.
- 최종 harness observation25개/Docker·Python 자식 명령18개 통과. primary·PG fixture container 및 volume label 확인 후 해당 project만 `down --volumes`; gateway process 종료, 해당 container/network/volume 잔여0. 전역 prune/다른 프로젝트 정리 없음.
- 실제 bootstrap role: primary_regular=SELECT orders/fence+고정 함수 EXECUTE, raw table DML 없음; controller_fence=SELECT/fence 지정 컬럼 UPDATE만; gateway_fence_read=SELECT fence만. 앱에 admin DB password를 전달하지 않았다. API 키/결제/실제 개인정보를 쓰지 않았다.
- 재현 명령은 저장소의 `scripts/verify_phase2.py`이며 결과/JUnit/합성 SQLite journal·sanitized 로그는 gitignored `tmp/phase2-gate-604e56684d49/`에 있다. Windows 실행 결과이며 Linux CI 원격 결과는 미검증이다.
- 종료 검토: tracked165개/Phase2 staged42개, 금지 경로(PDF/이미지/설치기/DB/tmp/venv/실제.env) 포함0·일반 credential/private-key 패턴 탐지0·unstaged0을 확인했다. 패턴 검사는 모든 secret 부재의 증명은 아니다. 독립 QA가 raw JUnit102/skip0, 보고서25관찰/18명령/cleanup, schema64+meta2와 문서 범위를 다시 확인했고 오래된 현재 단계 문구4개를 수정했다. 문서/whitespace 검사 후 local commit으로 보존하며 원격에는 push하지 않는다.

### 남은 범위

Phase2 종료 당시에는 Phase3를 시작하지 않았다. detector·collector·RecoveryRun controller·LLM 호출·생성 scanner/worker·임시 주문 writer/Outbox·사람 승인·sync/intent resolver·reconciliation·전체 E2E/holdout 측정을 이후 단계로 남겼다. 후속 Phase3 결과는 아래 §10이다. read의 Idempotency-Key 보유 증명은 합성 로컬 데모용이며 실제 계정 인증이 아니다. 신뢰 primary/PG bridge의 outbound는 차단하지 않는다. 초기화 도구는 기존 DB 업그레이드/운영 배포용이 아니다.

## 10. Phase3 장애 탐지·상태 기록·증거 수집 로컬 완료 (종료 기록2026-11-17 KST)

종료 파일 검사: tracked185개/Phase3 변경39개, staged whitespace exit0, 금지 경로·문서 원본·DB·실제.env·제출용 Word/QA 산출물 포함0, 일반 credential/private-key 패턴 탐지0, unstaged0. 패턴 검사는 모든 secret 부재의 증명이 아니다. 구현은 로컬 commit으로 보존하며 원격에는 push하지 않는다.

### 요청·범위·시각

- Phase2 기준 commit은 `3e3a3e3`이며 이후 사용자의 별도 계속 요청으로 `phase3-detection-evidence` branch에서 Phase3를 진행했다. Phase4·모델 호출·원격 push/merge/CI 실행·서비스 배포는 시작하지 않았다. 최종 local commit은 Git 이력으로 확인하며 미리 hash를 기재하지 않는다.
- 구현은 deterministic detector/prober, 고정 development fault, gateway의 한정 workflow/state/audit, PG fence 닫기, evidence collector/registry, 인증 JSON control API와 재현 harness다. SQLite sole writer를 유지하기 위한 gateway workflow 확장 근거는 ADR037–040이다. 별도 control DB는 만들지 않았다.
- 이 종료 문서 기록일은 클라이언트 날짜2026-11-17 KST다. 최종 raw report의 `finished_utc`는 **2026-11-16T07:39:24Z**(같은 시각 KST11/16 16:39:24)이며 이를11/17 실행값으로 바꾸지 않는다.

### 실제 보완과 재실행

1. standalone Phase3 wrapper의 초기 직접 실행에서 `ModuleNotFoundError: scripts`를 관측했다. 고정 신뢰 repository root를 import 경로에 넣는 입구 수정 후 같은 명령을 재실행했다. 외부 evidence/source 디렉터리를 Python import 경로에 추가하지 않았다.
2. 첫 기능 통과 run `phase3-gate-0ae33b4f6054` 이후 service child 환경 allowlist를 보완했다. gateway에는 observer role과 필요한 gateway/controller capability만, control에는 controller_fence role과 네 capability만 명시 전달했다. admin/primary-writer DB credential, model key, PBF_TEST_* fixture secret이 불필요한 서비스에 상속되지 않음을 검사했다.
3. harness가 만든 process handle만 terminate/wait10초→필요 시 kill/wait5초로 정리하도록 했다. fixture reset SQL은 고유 project의 명시적으로 준비한 빈 disposable DB 안에서만 사용하고, 기존 데이터/다른 프로젝트의 cleanup/reset으로 재사용하지 않는다.
4. 독립 검토로 control startup close/drain·unfinished run의 RECOVERY_REQUIRED, bounded pending retry3회·오류 보존, gateway 반복 restart의 RECOVERY_REQUIRED 자기 전이 방지를 보완했다. source의 빈 일반 .gitkeep만 scaffold 예외로 허용하며 registry에는 복사하지 않는다.
5. shared `DevFaultRequest`를 공통 models에 두고 schema/export를 갱신했다. 현재67개는 모델 schema65개와 manifest/전이2개다. future workflow command/target은501로 닫는다.

### 최종 실제 명령·결과

최종 일회용 project는 **phase3-gate-d2ebb594ba63**이다. 원시 report/JUnit/SQLite journal/source/registry/로그는 gitignored `tmp/phase3-gate-d2ebb594ba63/`에 보존했다.

| 실제 명령/검사 | 관찰 결과 |
|---|---|
| `python -m pytest tests/unit tests/contract tests/adversarial -q -m 'phase1 or phase2 or phase3'` | exit0, **673 passed in32.57s**. 현재 오프라인 회귀 전체이며 전체74개 복구 시나리오 완료가 아님 |
| `python -m ruff check .` | exit0 |
| `python -m mypy apps packages` | exit0,30 source files |
| `python scripts/export_contracts.py --check` | exit0,67개 export 일치 |
| `python scripts/verify_phase3.py` | 최종 success=true, 명시적 로컬 Linux engine29.9.3과 기본/Phase2/Phase3 Compose overlay 사용 |
| harness의 Phase2 pytest/JUnit | **102 passed**, failures0/errors0/skipped0. 오프라인88개+실제 PG14개 |
| harness의 Phase3 pytest/JUnit | **163 passed**, failures0/errors0/skipped0. detector/fault52+evidence55+workflow22+control30+runtime helper4 |
| harness command 기록 | Docker/Python 자식 명령19개 모두 exit0, 관찰49회 통과 |
| 정확한 project label 확인 후 cleanup | cleanup=passed, 소유 host gateway/control 종료, 해당 fixture container/network/volume 잔여0; 전역 prune 없음 |

102와163은 최종 오프라인673개에 포함된 테스트를 다시 실행한 부분이 있으므로 세 수를 독립 표본으로 더하지 않는다. 실제 HTTP/PG 장애 관찰은 위 pytest와 별도로 runtime harness가 수행했다. 최종 raw report와 두 JUnit의 test/failure/error/skip 수를 다시 읽어 위 수치와 일치함을 확인했다.

### 실제 런타임 흐름

- 선행 정상 주문 회귀: 실제 gateway→primary HTTP에서 같은 key20개 동시 요청은 신규201 1회+replay200 19회, 동일 ref, PG 저장1건이었다. 다른 payload409, matching key 조회200/다른 key404, close/drain·journal 재시작을 재확인했다.
- 기본 fault 비활성/명시적 overlay를 구분했다. operator 인증이 없으면 control API를 거절하고 별도 fault capability로 고정 readiness_failure/clear만 주입했다. primary liveness와 실제 앱 readiness/business503을 구분한다.
- transient 한 probe round 실패에서는 incident를 확정하지 않았다. 지속 장애는 기본2초 간격3회 실패 후 **동일 incident/run → gateway NONE+drain → 실제 PG fence NONE(epoch4) → CONTEXT_READY(revision1)**와 registered byte/hash binding으로 이어졌다. 추가 outage tick에서 run ID가 유지됐다.
- clear 뒤3회 정상 probe로 primary_stable이 되어도 gateway admission은 NONE이었다. 원본 회복을 자동 주문 재개로 처리하지 않았다.
- frozen registry의 service.md에 합성 변조를 주입하자 read-time 재검증이 false였다. control process restart는 같은 run ID를 보존하고 RECOVERY_REQUIRED와 closed admission으로 남겼다.
- 별도의 새 gateway SQLite로 차단 시나리오를 분리한 뒤 실제 PostgreSQL container를 중지했다. fence 확인이 불가능하므로 RECOVERY_REQUIRED이며 해당 run의 evidence publication도 없었다. DB 장애를 대체 서비스 성공으로 표시하지 않았다.
- source는 실제 GET catalog의 상품/버전을 읽어 현재 관측 시각의 새 합성 snapshot으로 만들고 checked-in service.md/schema.sql의 bytes를 복사해 별도 tmp pack에 기록했다. **DB schema query를 수행한 것은 아니다.** 기존 fixture bytes/날짜를 수정하거나 새 bundle 수집을 AI 생성 성과로 집계하지 않았다.
- gateway/control 자식 환경에 admin/model/PBF_TEST secret이 없음을 검사했다. control은 controller_fence DB role만, gateway는 read-only observer DB role만 받으며 gateway/controller/fault/operator 네 capability는 서로 다르다. 실제 개인정보·결제·LLM API key는 사용하지 않았다.

### 잔여 위험·현재 경계

Phase3 로컬 gate는 완료했다. LLM 호출/세 역할 생성·생성 코드 실행/검사·임시 주문/Outbox writer·operator activation/failback 승인·sync/intent resolver/reconciliation·전체 E2E/holdout·성능/비용 실험은 이후 단계다. Phase4는 별도 요청 전 시작하지 않는다. run events API는 첫100개만 읽고 pagination/전체 export는 미구현이다. evidence의 freshness는 비신뢰 timestamp 검사이며 업무 내용의 진위 인증이 아니다. Windows filesystem 검사는 동일 OS 사용자/admin에 대한 완전한 경계가 아니다.

원격 CI와 이후 원격 push는 수행하지 않았다. 최종 staged 파일/비밀 패턴/working-tree 검사와 local commit 기록은 이 문서 작성 후 root의 종료 검토에서 별도로 남긴다. 실행하지 않은 외부 검증이나 최종 파일 수를 미리 채우지 않는다.


## 11. Phase4 소스 생성 파이프라인 오프라인 검증 2026년 11월 19일 KST

사용자의 다음 개발 요청을 Phase4 로컬 구현으로 적용했다. `phase3-detection-evidence`의 검증된 기준에서 `phase4-llm-generation` branch를 만들었다. 원격 push/merge/서비스 배포는 수행하지 않았다. Phase4의 **실제 모델 A/B 생성 gate는 미완료**이며 Phase5로 넘어가지 않는다.

### 구현과 실제 검증 범위

- 세 역할의 stateless prompt/JSON schema와 입력 hash를 분리했다. Planner만 원문을 받고, Test Author/Generator에는 각각 공개 DSL/함수 계약과 frozen spec/catalog만 제공한다. Generator에는 독립 테스트·oracle의 내용과 hash를 제공하지 않는다.
- 기존 httpx lock으로 LIVE REST adapter를 구현했고 MockTransport로 검증했다. 공식 Structured Outputs/Responses 문서의 text.format·refusal·incomplete 계약을 확인했다. **이 HTTP mock은 실제 모델 호출이 아니다.**
- 정확한 evidence ID·quote/locator·run/bundle/catalog binding, 핵심 기능·필수 field 규칙·충돌·unknown, TestPlan 정상/거절 coverage, generated requirement coverage를 검증한다. 검출된 필수 규칙 충돌은 같은 job의 모델 재시도로 자동 해결하지 않는다.
- job 최대6요청, 역할별2시도, 후보2개, 600초 deadline 확인·명시적 가격/보수적 비용 예약·nullable usage를 구현했다. 느린 원본 응답 chunk마다 기한을 확인하고 늦게 도착한 완료 결과를 차단한다. 동기 I/O blocking 중 엄격한 총 wall 기한의 강제 중단은 아직 보장하지 않는다.
- TestPlan은 별도 경로에 동결한다. 후보7파일은 허용 경로·byte cap·UTF8·Python 구문만 검사하고 실행하지 않는다. O_EXCL/fsync·링크 검사·manifest-last·재해시·정확한 tree/binding 검사로 source-only CandidateDraft를 보존한다. runtime image digest를 가짜로 채우지 않고 NOT_VERIFIED를 유지한다.
- RECORDED는 원 LIVE exchange의 exact request만 재생한다. 원문 JSON 오류→일반 feedback→재시도 성공도 같은4요청으로 재현하는 테스트를 통과했다. 새 run으로 자동 rebind하지 않으며, 로컬 provenance hash가 실제 provider 발급을 암호학적으로 증명한다고 주장하지 않는다.
- CLI의 LIVE opt-in/비용/가격/키 gate, 오프라인 키 접근0·네트워크0, 경로 제한·오류 원문/합성 secret 비출력과 모드 표시를 검증했다. 해당 CLI QA에서 context/adapter/pipeline은 명시적인 mock이고 실제 ArtifactStore를 사용했다.

### 실행한 명령과 관찰값

아래 명령은 같은 `.venv` Python3.12와 기존 고정 dependency lock에서 실행했다.

| 명령 | 실제 결과 |
|---|---|
| `.venv/Scripts/python.exe -m pytest tests/unit tests/contract tests/integration -q -m phase4 --junitxml=tmp/phase4-offline.xml` | **235 passed**, 648 deselected, 12.88초. JUnit failures/errors/skipped=0 |
| `.venv/Scripts/python.exe -m pytest tests/unit tests/contract tests/adversarial -q -m 'phase1 or phase2 or phase3 or phase4' --junitxml=tmp/phase4-regression.xml` | **908 passed**, 18.39초. JUnit failures/errors/skipped=0 |
| `.venv/Scripts/python.exe -m ruff check .` | All checks passed |
| `.venv/Scripts/python.exe -m mypy apps packages` | 38 source files, no issues |
| `.venv/Scripts/python.exe scripts/export_contracts.py --check` | PASS, 67 files. 공통 wire schema 변경 없음 |
| `.venv/Scripts/python.exe scripts/verify_phase0.py` | PASS, 문서16개·74개 고유 테스트 ID/참조 확인 |
| `.venv/Scripts/python.exe -m apps.control_plane.generation --help` | CLI 파싱·진입점 정상 |
| `git diff --check` | PASS |
| API 환경변수 존재 여부만 확인 | Process/User/Machine 모두 OPENAI_API_KEY 미설정. 값/credential 저장소 탐색·출력 없음 |

235개는 client117 + pipeline30 + storage52 + evidence/prompt/DTO validation21 + CLI15로 구성된다. 235개는908개 회귀에 포함되므로 두 수를 더하지 않는다. 회귀908개는 기존 오프라인673개와 새235개다. 이번 단계에서는 PostgreSQL/Docker runtime suite를 다시 실행하지 않았으며 과거14개 실제 PG 통합 관측을 이번 결과로 재집계하지 않는다.

JUnit timestamp는 각각2026-11-19T14:03:45.820904+09:00, 2026-11-19T14:03:59.473517+09:00이다. pytest terminal의 경과시간과 JUnit suite.time(12.403/17.808초)은 측정 구간이 조금 다르므로 위 표에는 terminal 값을 사용했다. 원시 JUnit은 gitignored tmp에 보존한다.

### 미검증과 다음 필수 작업

실제 provider 요청0회, 실제 신규 생성 run0회, 실제 모델 생성 성공률/비용/복구 시간 미측정이다. 단위 테스트에서 Mode.LIVE를 사용한 ScriptedAdapter/MockTransport는 billing·replay 검사용 합성 대역이며 LIVE 연구 성과로 집계하지 않는다. API 키·계정 모델 권한·확인한 모델/가격·승인된 지출 한도가 없어서 실제 A/B 생성 smoke를 실행하지 않았다. 기존 GitHub 로그인은 이 키가 아니다.

다음은 승인된 한도 내 A/B 신규 모델 요청과 provenance·소스 의미 차이를 확보하는 일이다. Phase5 worker/scanner·독립 동적 검증, activation/failback 승인, 임시 주문·Outbox writer·동기화·전체 E2E는 미구현이다. 권위 gateway 상태는 CONTEXT_READY에 그대로 남고 자동 생성/상태 승격 연결도 하지 않았다. source-only 결과로 활성화하거나 안전성/주문 보존을 주장하지 않는다.

### 이후 사용자 선택 2026년 11월 19일

사용자는 제안된 실제 생성 시험에 대해 **API 사용 보류 — 오프라인 구현 유지**를 선택했다. A/B 합계 최대 US$2 지출은 승인되지 않았다. 실제 모델 호출0회와 LIVE gate 미완료 상태를 유지한다. Phase4 코드·235개 오프라인 테스트·전체908개 회귀의 기존 관측은 보존한다. 이번 후속 변경은 선택을 기록한 문서뿐이며 애플리케이션·테스트·의존성을 바꾸지 않고 기능 테스트도 재실행하지 않는다. 문서 참조 검사와 diff 공백 검사만 수행한다. 명시적 재개 전에는 API 키·지출 승인을 반복 요청하지 않는다.

## 12. 무료 로컬 실제 추론 경로 — 2026년 11월 20일

사용자는 결제 API 없이 실제 모델로 최종 프로젝트 개발을 계속하도록 요청했다. 기존 유료 보류를 해제하거나 계정·과금 제한을 우회하지 않았다. 공식 Ollama portable0.40.16을 repo `.local/`에 설치하고 loopback/클라우드 비활성/credential 미상속 환경으로 실행했다. 외부 provider inference API 요청은0이며 아래 **PC 내부 실제 모델 요청**과 구분한다. 원격 Git push·서비스 게시·생성 코드 호스트 실행은 하지 않았다.

### 실제 설치와 최초 실패

- 하드웨어: RAM17,031,770,112bytes, i7-8750H6코어12스레드, GTX1050Ti4096MiB/compute6.1, NVIDIA572.16. Docker Linux engine29.9.3/Compose5.7.0도 실제 확인했다. 이번 절에서 PG/주문 통합 suite를 재실행한 것은 아니다.
- 공식 portable ZIP1,618,244,995bytes의 SHA256 `50fcf5ad54277f2fa5d173ebfc93bcb017adbc0c9ef2314daabc96ca9e6aa64e` 전체를 확인했다. `scripts/install_local_llm.py` 실제 실행은 INSTALLED/files75/runtime_started=false였다. 기존 bootstrap metadata는 별도 보존하고 공식 installer 형식의 기록을 새로 만들었다.
- 최초 모델 qwen3:4b의 manifest SHA `359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7`, 가중치 blob2,497,280,480bytes/SHA `3e4cb14174460404e7a233e531675303b2fbf7749c02f91864fe311ab6344e4f` 및 config/나머지 layer hash를 확인했다. 해당 alias의 실제 GGUF는 Thinking2507이었다.
- `.venv/Scripts/python.exe scripts/generate_local.py --pack dev_a`는 실제 LIVE/ollama_local로 실행했다. `tmp/local-generation-dev_a-44a848081f0e/summary.json`, report의 run5d95ca8a-8ac9-4fda-88d8-028d9637951b/job9500b8ba-12d0-487e-b8b4-173eca57e6fe가 원시 근거다.
- 05:46:18.143537Z→05:50:18.220267Z, Planner2회 각각120000/120014ms OLLAMA_TIMEOUT, exit1/REJECTED/NOT_VERIFIED. spec/test/candidate는 null이며 출력 tokens는 측정 불가(null)다. fee0은 외부 API 요금이며 전력비를 뜻하지 않는다. 이 실패를 신규 생성 성공으로 바꾸지 않는다.
- server 로그에서 cold load41.2초, 16K context KV약2304MiB, GPU16/37layers/부분 CPU 적재, decode약6tokens/s를 관찰했다. 이 숫자는 실패한 Thinking 모델/구설정에 한정된다.

### 설정 보완과 로드만 수행한 관찰

Instruct 명시 tag `qwen3:4b-instruct-2507-q4_K_M`를 선택했다. 기대 manifest SHA는 `0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0`이며 신규 모델 다운로드·전체 검증/실제 생성 결과는 별도 관찰 후 추가한다. adapter는8192context/batch128/GPUlayers99, launcher는FA=1/KV=q8_0/병렬1을 요청한다. runtime0.40.16을 고정하고 truncate/shift=false를 설정해 입력 소실을 허용하지 않는다.

`tmp/check_local_preload.py`는 기존 Thinking 모델에 빈 messages로 로딩만 요청했다(추론·소스 생성 아님). 원시 `.local/ollama/preload-q8-8192.json`: 2026-11-20T06:06:19.880230Z,15.656초,HTTP200/done_reason=load, `/api/ps`의 size와size_vram이 모두3,181,085,982bytes/context8192였다. 이 모델의 전체 GPU 적재를 관찰했으며 Instruct 생성 속도·성공을 측정한 결과는 아니다.

### 오프라인·명령 경로 관찰

중간 회귀 `.venv/Scripts/python.exe -m pytest tests/unit tests/contract tests/adversarial -q -m 'phase1 or phase2 or phase3 or phase4' --junitxml=tmp/free-local-regression-2.xml`: **1146 passed**,57.90초. 이후 추가된 테스트가 있으므로 최종 tree 수치는 별도 최종 실행을 기준으로 한다. 이 수는 실제 모델 생성 표본 수가 아니다.

`tmp/run_phase4_cli_smoke.py`의 실제 trusted CLI subprocess4시나리오를 실행했다. `tmp/phase4-cli-smoke-e9e3719656f8/result.json`에 dev_a/dev_b valid(GENERATED,각3calls), invalid_quote(REJECTED,2calls), retry_generator(GENERATED,4calls)를 보존했다. 입력은 명시적 **수작업 FAKE**이며 소스는 실행 시 예외를 내는 tripwire placeholder다. 네트워크/추가 child 실행 guard 아래 통과했고 모델 호출은0이다. 최초 임시 harness의 인자 순서 오류2회는 수정 후 재실행했으며 성공한 결과와 혼동하지 않는다.

Ruff, Mypy43sources, 공통 export67files, 문서16개/테스트ID74개, diff 공백 검사 통과를 관찰했다. `docker compose config --quiet`는 PG_PASSWORD 미설정 상태에서 먼저 거절됐고, 해당 프로세스에만 합성 config용 값을 설정한 뒤 통과했다. 실제 DB credential을 읽거나 Compose 서비스를 시작하지 않았다.

아직 Phase4 A/B source gate, 생성물 격리 실행·운영 승인·임시 주문·동기화·전체 E2E는 미완료다. 실제 결과를 확인한 뒤 이 절에 기록하고 앞 gate를 넘기지 않는다.

## 13. 무료 로컬 생성의 후속 실패와 compact 전송 — 2026년 11월 23일

이 절은 §12 이후 관측을 추가한다. 아래는 모두 합성 개발 명세 A에 대한 PC 내부 **LIVE/ollama_local** 호출이며 FAKE·HTTP mock·RECORDED 성공과 구분한다. 다른 prompt/model로 수행한 개발 시도를 하나의 고정 연구 프로토콜 성공률로 합치지 않는다. 실패한 원시 exchange·report·source snapshot은 gitignored `tmp/`에 보존한다. 외부 inference API 요금은 0이며 전력·하드웨어 비용은 미측정이다.

| 원시 run 디렉터리 (`tmp/` 아래) | 전송/모델 | 실제 결과 |
|---|---|---|
| `local-generation-dev_a-22afaa7fc75e` | 초기 Instruct 시도 | 프로세스 중단. 최종 report/exchange 없음. 원인은 미확인, 성공·완료 표본으로 계산하지 않음 |
| `local-generation-dev_a-4e5a76df8890` | v4 / Qwen3 4B Instruct | Planner 2회 INVALID_OUTPUT_SCHEMA, 105672/89156ms, 1689/1616 output tokens |
| `local-generation-dev_a-8b5f4006e36a` | v5 / 같은 Instruct | REQUIRED_RULE_MISMATCH 후 BLOCKING_UNKNOWN. 102358/103078ms, 1684/1809 tokens |
| `local-generation-dev_a-2e1a2bddee23` | v6 / 같은 Instruct | 당시 lexical 정책에서 Planner 통과 74891ms/1239 tokens. Test Author는 2회 각각 240014/240000ms timeout, output tokens null |
| `local-generation-dev_a-ff0f5eccda11` | v7 / 같은 Instruct | 당시 Planner 통과 82296ms/1354 tokens. Test Author 2회 INVALID_OUTPUT_SCHEMA, 87843/87750ms, 1450/1480 tokens |
| `local-generation-dev_a-1d5db9ec5319` | v8 / Qwen3.5 2B | Planner FIELD_EVIDENCE_MISMATCH 후 INVALID_OUTPUT_SCHEMA. 52109/26390ms, 1145/767 tokens |
| `local-generation-dev_a-509ee8b586f7` | v9 / Qwen3 4B Instruct | Planner INVALID_OUTPUT_SCHEMA 후 REQUIRED_RULE_MISMATCH. 92750/99046ms, 1360/1686 tokens |
| `local-generation-dev_a-f30917f76887` | v10 compact / Qwen3.5 4B | Planner 2회 EVIDENCE_QUOTE_MISMATCH. 78858/61922ms, 989/990 tokens. 최종 REJECTED, spec/test/candidate 없음 |
| `local-generation-dev_a-f3b7bb5715eb` | v11 exact refs / Qwen3.5 4B | Planner 첫 시도 통과 71218ms/992 tokens. Test Author 2회 INVALID_ROLE_OUTPUT, 77500/82782ms, 1237/1319 tokens. 최종 REJECTED, spec만 동결 |

v6/v7의 Planner 통과는 당시 판정에 한정된다. 후속 검토에서 field 자체 인용의 불일치와 제외가 명시된 table_number의 잘못된 추가를 발견했다. 현재는 필드 이름·required/optional·명시적 제외에 대한 제한된 검사를 추가했다. 과거 통과를 현재의 적격성으로 표시하지 않으며 인용 원문 substring 검사도 유지한다.

compact-local-v1은 모델이 선택한 상태·값·인용을 그대로 받아 host가 identity와 고정 DTO 구조만 채운다. required-field 이중 선언을 없애고 생성7파일은 object의 값으로 받는다. 코드 문자열은 수정하지 않고 UTF-8/CRLF를 보존한다. P10 실제 시험은 업무 판단이 맞았지만 catalog의 긴 JSON 인용을 바꿔 써서 거절됐다. 원문 인용 후보 선택을 확장하는 P11은 이 체크포인트에서 아직 실행하지 않았다.

### 이 체크포인트에서 실행한 검증

| 명령 | 실제 결과 |
|---|---|
| `.venv/Scripts/python.exe -m pytest -q --tb=short --junitxml=tmp/p10-regression-20261123.xml` | **1399 passed**, 118.47초. 추가 감사 테스트 이전의 tree에 대한 결과이며 최종 tree의 개수와 구분 |
| `.venv/Scripts/python.exe -m ruff check .` | PASS |
| `.venv/Scripts/python.exe -m mypy apps packages` | PASS, 41 source files |
| 신규 로컬 관련5 scripts를 지정한 Mypy | PASS, 5 source files |
| `.venv/Scripts/python.exe scripts/export_contracts.py --check` | PASS, 67 files |
| `.venv/Scripts/python.exe scripts/verify_phase0.py` | PASS, 문서16·고유 test ID74 |
| `git diff --check` | PASS |

전체 scripts로 범위를 넓힌 추가 Mypy는 기존 `export_contracts.py`·`verify_phase2.py`·`phase3_runtime.py`에서12개 타입 오류를 보고했다. CI의 타입 검사 범위 `apps packages`와 이번에 추가한5 scripts는 통과했다. 기존 scripts의 타입 수정은 미실시이며 전체 scripts 타입 검사가 통과했다고 주장하지 않는다. 이번 PostgreSQL/Docker 실제 동작 시험은 재실행하지 않았다.

Phase4 A/B source gate는 미완료다. Code Generator까지 도달한 실제 시험이 없으며 생성 프로그램의 동작·안전성·주문 동기화는 미검증이다. Phase5 worker 구현은 시작하지 않았다.

### P11의 실제 관측과 재생 확인

P11은 원문 줄의 정확한 인용 후보를 decoder에 노출했고 실제 Planner가 픽업 시간 필수·최소5000원·알레르기 메모 선택·테이블 번호 제외를 올바르게 선택했다. Spec SHA는 `23a95002e06e3d00412f05612a3b638a2df7dd33e70d2c4cb309a55f37e96b12`다. 이후 Test Author가 거절 응답의 error_code를 null로 작성하고 정상 business-rule 커버리지 등을 누락해 두 번 모두 차단됐다. 두 번째 응답은 최소 금액 미만 주문을 tea1개1500원으로 수정했으나 나머지 오류가 남았다. 이를 생성 성공으로 집계하지 않는다.

`tmp/p10-exact-replay-20261123/`에 실제 P10 실패 기록을 CLI `--mode RECORDED --profile compact-local-v1`로 재생했다. 결과는 동일한 EVIDENCE_QUOTE_MISMATCH/REJECTED/2calls이며 두 요청·원문 내용이 원 기록과 같고 prompt version도 v10을 유지한다. 새 provider tokens는 각0이다. 이 재생은 새 모델 호출이나 성공 후보 재현이 아니다.

`tmp/local-audit-checkpoint-p10.json`은 P10까지의 완료된 실패8건에서 원문·artifact binding 일관성을 확인했다. 중단된 `22afaa7fc75e`는 report 등이 없어 INVALID_OR_MISSING_RUN_ARTIFACT로 분류했고, 그1건을 포함한 전체 감사 명령의 exit는1이다. 감사 통과를 프로그램의 동작·안전성 통과로 해석하지 않는다.

P11 동결 tree의 전체 `.venv/Scripts/python.exe -m pytest -q --tb=short --junitxml=tmp/p11-regression-20261123.xml`은 **1424 passed,115.06초**였다. P10 결과1399개와 중복되므로 합산하지 않는다. 이후 P12 변경의 검증은 별도 기록한다.

P12 소스 동결 후 `audit_local_generation.py`에 완료된 실제 실패9건(P11 포함)을 명시해 재검사한 결과, `tmp/local-audit-complete-through-p11.json`의 audit_integrity_passed=true, REJECTED=9, ab_source_generation_observed=false, generated_code_executed=false를 확인했다. 이 재검사는 과거 P10/P11 요청을 당시 버전으로 재구성하며 실패 기록의 일관성만 확인한다. 앞서 누락으로 분류한 중단1건은 그대로 보존했다.

## 14. P12의 첫 실제 소스 생성과 발견한 결함 — 2026년 11월 23일

`scripts/generate_local.py --pack dev_a --model qwen3.5:4b-q4_K_M --model-digest d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04`를 실행했다. `tmp/local-generation-dev_a-1564dcd0f390/`의 원시 report는 run `a98cc6b3-fbad-44b3-854a-e86ff90e2973`, job `87a1a811-75a1-420a-bc49-d2771181eb0a`, candidate `819c3377-a92c-476b-a53d-c14a482970c2`다.

| 역할 | 실제 latency ms | input/output tokens | 결과 |
|---|---:|---:|---|
| Recovery Planner | 71250 | 2139/991 | 완료, 원문 근거·현재 명세 검사 통과 |
| Independent Test Author | 43531 | 2244/631 | 완료,6개 canonical 사례의 형식·선언 coverage 검사 통과 |
| Code Generator | 97202 | 2508/1605 | 완료, allowlist7파일·구문·binding 검사 통과 |

job wall은 08:50:06.035601Z→08:53:38.363634Z, **212.328초**다. 모두 새 로컬 LIVE 호출이며 외부 provider fee0이다. 다른 개발 시험과 오프라인 검사도 같은 PC에서 진행했으므로 이 시간을 고립된 성능 벤치마크나 보장 RTO로 사용하지 않는다. 후보 상태는 **GENERATED/NOT_VERIFIED**이고 실행·배포 승인을 뜻하지 않는다.

### 원문을 수정하지 않고 발견한 결함

`source-review.json`은 모델 결과를 읽은 개발자의 정적 계약 검토이며 모델 출력이나 실행 결과가 아니다. 다음 결함을 기록했다.

- min_total 거절 사례가 rice1개5000원으로 기준5000원과 같으므로 명세상 거절 사례가 아니다.
- 필수 픽업 시간 거절 사례가 tea1개1500원도 함께 사용해 최소 금액 규칙까지 동시에 위반한다. 단독 규칙 검증이 아니다.
- 생성 validator가 catalog가 아닌 요청 item에서 price_krw를 읽는다. CanonicalOrderRequest item은 product_id·quantity만 가지므로 해당 코드의 가격은 기본0이 된다.
- 필수 값 검사가 null 여부가 아닌 dict key 존재 여부를 검사한다. canonical fields에는 nullable key가 항상 존재한다.
- 생성 errors.code는 lowercase인 반면 고정 ValidationIssue는 uppercase 식별자를 요구한다.

생성 코드를 호스트에서 실행하거나 소스를 수작업으로 고치지 않았다. 이 후보를 활성화하지 않는다. Spec+Catalog 기반 테스트 의미 검사와 실제 코드 동작·고정 oracle·격리 검증은 Phase5에 남아 있다. Test Author의 선언 coverage를 실질적 규칙 검증 성공으로 보고하지 않는다.

### 같은 P12에서의 B 시험

| 원시 run | 모델 | 실제 결과 |
|---|---|---|
| `local-generation-dev_b-07a9dd6b9503` | Qwen3.5 4B, 위와 같은 digest | Planner1회72327ms/1154 output tokens, BLOCKING_UNKNOWN. 확인 기능을 unsupported로 판단하고 제외된 픽업 시간의 시간대를 생성함 |
| `local-generation-dev_b-c1f56c417252` | Qwen3 4B Instruct, digest `0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0` | Planner1회84047ms/1248 output tokens, BLOCKING_UNKNOWN. 업무 규칙·필드 선택은 맞았으나 명시적으로 제외된 픽업 시간과 host 소관 주문 저장 구조를 blocking unknown으로 판단함 |

두 실패의 원문·시각·provenance도 보존한다. A와 첫 B를 감사한 `tmp/p12-qwen35-source-audit.json`은 artifact 일관성=true, GENERATED1/REJECTED1, A/B source observed=false, generated code executed=false였다. **Phase4 A/B gate와 Phase5는 여전히 미완료**다.

## 15. P13 플랫폼 계약 명시와 오프라인 동결 — 2026년 11월 23일

P13은 Planner에 고정 host 소관의 core 주문 구조·가격/저장 책임과 범위 밖 기능의 의미를 명시하고, Generator에는 catalog 가격 조회·nullable 필수 값·uppercase 오류 코드·render_page의 null order를 명시한다. 업무 값이나 코드 예제를 대신 작성하지 않고 과거 P10–P12 요청·schema·지시문 재구성을 보존했다(ADR061).

`tmp/local-generation-dev_b-b3a61858ce4f/`의 실제 Qwen3.5 4B P13 B 시험은 Planner1회64625ms/808 output tokens 후 BLOCKING_UNKNOWN이었다. 필드·max_quantity 선택은 맞았으나 명시된 cart/confirmation을 unsupported로 판단했다. 실패를 보존했으며 이를 통과시키도록 차단 규칙을 바꾸지 않았다.

실제 `.venv/Scripts/python.exe -m pytest -q --tb=short --junitxml=tmp/p13-regression-20261123.xml`은 **1470 passed,148.15초**였다. Ruff 전체와 Mypy `apps packages` 및 신규5 scripts(총46sources), contract export67files, Phase0 문서16/testID74, diff 검사를 통과했다. 오프라인 회귀 수이며 실제 주문·Docker worker·보안 실행 통과 수가 아니다. 앞서 기록한 부분·과거 tree의 테스트 수와 합산하지 않는다.

공식 `qwen2.5-coder:7b-instruct-q3_K_M` manifest를 조회해 SHA256 `bb739a02927ef1dd238b0fa05813c8fe1d87cc793abdfaa30349cf7265135ecf`, model layer3,808,391,680bytes를 확인하고 프로젝트 `.local/`에 다운로드를 시작했다. 당시 설치·실제 추론·PC 성능은 아직 미검증이며, 최종 layer 검증과 실행 결과는 후속 관측으로 구분한다. 공식 tag와 [Apache2.0 license](https://huggingface.co/Qwen/Qwen2.5-Coder-7B-Instruct/blob/main/LICENSE)를 확인했다. 모델 성능이나 GPU 완전 적재를 추정하지 않는다.

## 16. P15–P21 실제 실패와 무료 모델 캐시 재현 기록 — 2026년 11월 27일

이 절은 기존 원문을 변경하지 않고 완료된 LIVE job의 `summary.json`, `jobs/<run>/<job>/report.json`, `exchanges/*.json`과 후속 Phase5 보고서를 읽어 추가한 관측이다. 앞 절의 “Phase5 미구현/미시작”은 당시 상태다. 현재 Phase5 검증 장치는 구현돼 실제 Docker fixture 시험도 존재하지만, **아래 실제 모델 후보는 모두 행동 gate 미통과**다. P22의 실제 시험은 이 기록 작성 시 진행 중이므로 결과·성공·실패를 기재하지 않는다. 새 추론이나 Docker 명령은 이 문서 갱신에서 실행하지 않았다.

### 실제 LIVE job별 관측

아래 경로는 저장소 루트 기준 `tmp/` 아래이며, 역할 latency는 원시 report의 millisecond 값이다. `P/T/G`는 Planner/Test Author/Generator다. 한 job의 재시도는 별도 성공 trial로 세지 않는다. 모수·프롬프트가 계속 달라진 개발 시험이므로 통합 성공률·통합 평균 지연을 계산하지 않는다.

| 버전·명세 / 모델 | 원시 디렉터리 | 호출 latency ms | 관측과 후속 gate |
|---|---|---|---|
| P15 A / Qwen2.5-Coder 7B Q3 | `local-generation-dev_a-1637ff1a8310` | P103156 / T77000 / G102843 | GENERATED/NOT_VERIFIED. 정적 CSS_SYNTAX 차단, eligible=false |
| P16 B / 같은 7B Q3 | `local-generation-dev_b-10be4de1c762` | P108578 / T72578 / G102296 | GENERATED/NOT_VERIFIED. 정적 CSS_SYNTAX 차단, eligible=false |
| P17 B / 같은 7B Q3 | `local-generation-dev_b-b6a142ad440d` | P106860 / T73358 / G159452 | GENERATED/NOT_VERIFIED. 정적10/10 뒤 주문 동작 실패·timeout, eligible=false |
| P17 A / 같은 7B Q3 | `local-generation-dev_a-d2717e6e0552` | P99765 / T78468 / T70858 | Author 두 응답 모두 AUTHORED_CONTRACT_INCONSISTENT. REJECTED, candidate=null |
| P18 A / Qwen3.5 4B Q4 | `local-generation-dev_a-4fe4b154f5ee` | P54500 | BLOCKING_UNKNOWN/REJECTED, candidate=null |
| P19 A / 같은 4B Q4 | `local-generation-dev_a-5af36b5b7d43` | P235531 / P231265 | 두 응답 모두 OLLAMA_OUTPUT_LIMIT, output_tokens 각4000. REJECTED, candidate=null |
| P20 A / Qwen2.5-Coder 7B Q4 | `local-generation-dev_a-69d358eb9e72` | P107250 / T80312 / T76500 | Author 두 응답 모두 AUTHORED_CONTRACT_INCONSISTENT. REJECTED, candidate=null |
| P21 A / 같은 7B Q4 | `local-generation-dev_a-6f919cae1bb9` | P104015 / T80391 / T77000 | Author 두 응답 모두 AUTHORED_CONTRACT_INCONSISTENT. REJECTED, candidate=null |

모두 mode=LIVE, backend=ollama_local, runtime=0.40.16, 외부 provider fee 기록은0이다. 전기·장비 비용은 측정하지 않았다. 서로 다른 모델·version·설정의 위 결과를 P14 A/B의 소스 생성 시간과 같은 조건으로 비교하지 않는다. P15/P16은 모델 반환7파일이며 P17 이후는 공개 고정4자산+모델 업무3모듈이다. 고정 자산을 새 업무 코드 생성량에 포함하지 않는다.

P18의 raw Planner는 unknowns=[]였지만 cart/order_submit/order_confirmation을 supported=false, evidence_refs=[]로 선언했다. 호스트가 true로 보정하지 않고 필수 feature 미지원으로 차단했다. P19의 thinking 토큰 상한 도달도 성공 응답으로 보정하지 않았다.

P20/P21의 Planner는 필수 픽업 시간·최소5000원을 추론했다. Author는 최소 금액 거절 사례를 rice1개5000원+tea1개1500원으로 작성했고 예상422를 선언했다. 실제 합계6500원은 해당 규칙을 위반하지 않는다. `exchanges/02.json`과 `03.json`의 provider `reply.status=completed`는 원문 수신 완료이고, `record.status=error`와 AUTHORED_CONTRACT_INCONSISTENT는 공개 Spec/Catalog 의미 검사 실패다. Generator를 호출하거나 테스트 입력을 호스트가 수정하지 않고 종료했다. 이 차단은 생성 프로그램이 실제 정상 동작했다는 증거가 아니다.

### 실제 모델 후보의 Phase5 검사와 FAKE fixture를 분리

| 원시 후속 보고서 | 고정 required/executed/pass/fail | authored required/executed/pass/fail | oracle required/executed/pass/fail | timeout / eligible |
|---|---|---|---|---|
| `tmp/p15-live-a-verification-20261127.json` | 24/14/14/0 | 6/0/0/0 | 5/0/0/0 | false / false |
| `tmp/p16-live-b-verification-20261127.json` | 24/14/14/0 | 6/0/0/0 | 5/0/0/0 | false / false |
| `tmp/p17-live-b-verification-20261127.json` | 24/24/22/2 | 6/6/3/3 | 5/5/0/5 | true / false |

P15/P16의 fixed14개 통과는 신뢰 guard/probe 검사다. 보안 정책 실패로 나머지 후보 동작·독립·oracle는 blocked이며, skipped=0이나 failed=0이라는 부분 수치로 전체 통과를 주장할 수 없다. registry의 원본 `security.json`은 두 후보 모두 CSS_SYNTAX fatal1, P17 B는 fatal0/정적10개 pass다.

P17 B는 상품·주문·확인 화면의 authored3개를 통과했지만 생성 validator의 `order['items'].items()`가 list ABI와 맞지 않았다. 주문 authored3개와 oracle5개는 WORKER_EXECUTION_FAILED였다. 고정 F06은 별도 PROCESS_TIMEOUT이며 당시 container_id/inspect/worker command가 null인 제어 단계 실패다. 이를 생성 코드 무한 반복이나 측정하지 않은 자원 경합 탓으로 단정하지 않는다. 정적 검사·렌더링 통과는 주문 처리 성공이 아니다. 위 보고서 scope도 모두 verification_only_no_service_activation이다.

별도의 `tmp/phase5-fake-integration-dev_a-6e6cd5a876/integration-result.json`과 `tmp/phase5-fake-integration-dev_b-ca0a4ed8a3/integration-result.json`은 **사람이 준비한 FAKE 후보를 실제 Docker에서 검증한 통합 시험**이다. 각각 fixed24/24, authored6/6, oracle5/5, timeout=false, eligible=false를 확인했다. 이는 harness·격리·기록 재로딩을 검증하며 LIVE 모델의 후보 성공률이나 실제 주문·동기화 성과에 포함하지 않는다. raw stream 재검산 근거는 `tmp/phase5-loader-reload-audit-e82130395ed8.json`이며 상세 실행 명령과 당시 회귀 수치는 [Phase5 구현 기록](PHASE_5_IMPLEMENTATION.md)에 분리돼 있다.

### P17 사후 orphan과 잘못된 cleanup 완료 판정 보완

P17 B의 기존 F06 ledger는 cleanup_complete=true를 기록했으나, 사후 P17 B와 동일 candidate read-only mount·image·owner/name을 가진 created 상태의 orphan 한 개가 발견됐다. `tmp/phase5-orphan-ownership-c4e2d6334e88.json`에서 소유권을 먼저 확인했으며, 해당 컨테이너는 한 번도 시작하지 않았다. 기존 ledger가 owner/name을 보존하지 않아 특정 F06 사례에 귀속시키는 것은 확정하지 않는다.

`tmp/phase5-orphan-cleanup-c4e2d6334e88.json`은 확인된 소유 컨테이너 ID 한 개를 정리한 명령의 exit0와 이후 inspect의 no-such/exit1, old_report_or_case_changed=false를 기록한다. **이 후속 정리는 당시 cleanup=true 판정을 소급해서 올바르게 만들지 않는다.** 원본 report/case/source를 재작성하지 않고 실패·후속 조치를 별도로 보존했다.

현재 broker 코드에는 create 전 intent 기록, 고정 횟수의 owner/name 재조회, 관측 불명 시 `creation_state=unknown_pending` 및 cleanup_complete=false, 별도 outcome 기록이 추가돼 있다. 이 소스 보완과 FakeCLI 회귀는 [Phase5 구현 기록의 사후 orphan 절](PHASE_5_IMPLEMENTATION.md#사후-orphan-발견과-cleanup-판정-수정)에 있다. 문서 갱신 작업에서는 지연 create를 실제 Docker로 다시 주입하지 않았으며, 보완 전 FAKE Docker 통합 결과를 보완 후 실제 Docker 회귀로 재분류하지 않는다.

### Q4 배포 pin·캐시 관찰과 기록 검산

승인된 7B Q4 배포 pin은 `dae161e27b0e90dd1856c8bb3209201fd6736d8eb66298e75ed87571486f4364`다. 실제 cache tag 파일 `.local/models/manifests/registry.ollama.ai/library/qwen2.5-coder/7b-instruct-q4_K_M`의 SHA256은 `4aaba1ee422af93aad53ecbdfc8a159770cf254a9950b7a4304cf9ee3555ef31`였다. 마지막 layer가 위 배포 pin의 원본858-byte manifest를 참조하며, 해당 작은 blob의 실제 SHA도 배포 pin과 일치했다. weights metadata는 digest `60e05f2100071479f596b964f89f510f057ce397ea22f2833a0cfe029bfc2463`, 크기4,683,074,048bytes다.

P20/P21 summary는 verified_cache_manifest_sha256=4aaba1…과 expected_served_model_digest=dae161…을 별도로 기록하고 실제 exchange provenance도 배포 pin을 기록한다. Q4 pull log `.local/ollama/logs/72d2c91fd6a044499124b90c86b137d6.pull.log` 끝에는 verifying sha256 digest→writing manifest→success가 있다. 설치·캐시 검증 성공과 생성 계약 실패를 함께 보존한다. 본 문서 작업은 작은 manifest 두 개를 직접 재해시하고 원본 JSON을 읽었으며, 수GB weights를 다시 해시하거나 추론하지 않았다. 전체 blob 검증은 기존 generate_local 시작 전 검증 경로와 해당 summary의 관측이며 새 실행으로 주장하지 않는다.

문서 갱신에서 실행한 검산은 `Get-Content`, `rg`, `git status --short --branch`, `.venv/Scripts/python.exe -`의 pathlib/json/hashlib 읽기, 문서 대상 `git diff --check`다. 원시 job의 version·role·latency·status 및 위 후속 보고서 수치를 읽어 대조했으며 앱·생성 소스를 실행하지 않았다. 로그 원문 출력 1회가 Windows cp949 문자 인코딩으로 실패해 ASCII-escaped JSON 출력으로 재확인했다. 새로운 앱 테스트나 모델 생성 성공 수치를 만들지 않았다.

### 후속 추가 — P22 A / Qwen2.5-Coder 7B Q4 실패

앞의 P15–P21 스냅샷 뒤 P22 7B Q4 job이 완료돼 원문을 추가로 읽었다. 별도 후속 P22/Qwen3.5 4B 시험은 아직 진행 중이며 이 절은 그 결과를 포함하지 않는다.

- 디렉터리: `tmp/local-generation-dev_a-56c0cba7e05e/`.
- run: `2d08e088-fcac-4936-8da3-233c13f70d0e`; job: `6d2eb35f-efec-43ad-9aa4-14e81c3fc8b6`.
- prompt: `phase4-v22-single-item-tests`; model: `qwen2.5-coder:7b-instruct-q4_K_M`; 승인 배포 pin=dae161…, cache tag hash=4aaba1…으로 위와 동일하다.
- LIVE Planner107233ms, Author79093ms/73468ms. Planner 완료 뒤 Author 두 번 모두 AUTHORED_CONTRACT_INCONSISTENT, 최종 REJECTED/NOT_VERIFIED, candidate/test_plan SHA=null, 외부 provider fee0.
- `exchanges/02.json`과 `03.json` 모두 min_total 거절을 rice1개5000원으로 작성했다. 기준5000원과 같으므로 거절 사례가 아니다. valid_order는 tea1개1500원으로 기준 미만이며, required_pickup_time 거절도 같은1500원 주문에 pickup=null을 사용해 두 규칙을 동시에 위반했다.

P22는 Author가 선택하는 item 개수만 하나로 제한하는 가설이며 상품·수량·정답 payload를 호스트가 대신 만들지 않는다. 이 한 LIVE job은 해당 가설의 성공 증거가 아니다. Generator 미호출이며 서비스 활성화·주문·동기화도 수행되지 않았다. 이후 다른 모델·새 job의 결과는 별도로 기록한다.

이번 읽기 전용 교차 검산은 위9개 job의 version/status/call 수·후속 LIVE gate3건·FAKE 통합2건·orphan 원문/후속 기록·Q4 작은 manifest 등18개 근거 묶음을 assertion으로 대조해 exit0이었다. 특히 P17 원본 F06 case와 원본 verification report의 현재 SHA가 사후 소유권 audit에 보존된 SHA와 각각 일치했다. 문서 대상 `git diff --check -- docs/FREE_LOCAL_BUILD.md docs/VERIFICATION.md`도 exit0이었다. 이는 기존 기록의 정합성 확인이며18개 앱 테스트 통과나 새 LIVE 성공이 아니다.
