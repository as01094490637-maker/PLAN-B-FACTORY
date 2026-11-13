# Phase 0 Verification Record

작업일: 2026-11-12–2026-11-13 KST. **설계/문서 검증 기록**이며 서비스·생성·보안 동작 검증이 아니다.

## 1. 작업 공간과 승인

- 최초 cwd: `C:\Users\Admin\Desktop\LLM ppt 모음`. `git status`/`git remote`는 not a git repository. 기존 `새 폴더` 안 강의 자료는 읽기 목록 확인 외 수정하지 않음.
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

## 5. 현재 미검증/미실행

- Pydantic/DDL 실제 구현, DB schema 설치/transaction/fence race, runtime service startup.
- 실제 LLM 호출·생성 성공률·응답 사용량·가격·모델 접근성.
- Docker/Compose configuration·worker mount/network/resource restrictions·실행 시간.
- 74개 계획 테스트의 runtime 결과, 주문·Outbox·ACK·receipt·sync·failback E2E.
- baseline/holdout 실험, 복구 시간/비용/손실/차단율. 모든 수치는 미측정.
- 발표 선정 여부 및12/13 제출창의 정확한 마감 시각.

Phase1은 요청 전 시작하지 않는다. 이번에 만든 `.py`는 문서 구조 검증 스크립트1개뿐이며 앱/주문/생성 코드는 없다.
