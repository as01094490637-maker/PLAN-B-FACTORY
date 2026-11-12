# Next Codex Prompt - Phase 1 전용

아래 프롬프트는 다음 요청에서 복사해 사용한다. **이번 Phase 0 작업에서 실행하지 않는다.** 전체 단계 프롬프트는 [IMPLEMENTATION_ROADMAP](IMPLEMENTATION_ROADMAP.md).

```text
PLAN B FACTORY Phase 1만 구현하라. Phase 2 이후는 시작하지 마라.

프로젝트 루트:
C:\Users\Admin\Desktop\LLM ppt 모음\PLAN-B-FACTORY

1. 목적
설계 문서의 계약을 실행 가능한 Python3.12 scaffold, Pydantic 모델, DDL/전이표,
오프라인 계약 테스트와 CI로 옮긴다. 주문 처리/LLM/배포 컨트롤러는 구현하지 않는다.

2. 선행 확인
AGENTS.md, README, docs/PRD.md, ARCHITECTURE.md, CONTRACTS.md, SECURITY.md,
TEST_PLAN.md, DECISIONS.md, VERIFICATION.md와 IMPLEMENTATION_ROADMAP Phase1을 읽어라.
git status/remote/current branch와 사용자의 변경을 먼저 확인하라.
현재 문서가 설계일 뿐이고 앱 테스트는 아직 미검증임을 인식하라.
계약이 충돌하면 관련 작업을 중지하고 정확한 차이를 보고하되 독립 작업은 계속하라.

3. 담당 개발 역할
Architecture Lead가 계약 변경/범위를 통합한다. Backend가 Pydantic/DDL,
Security가 Docker/권한 정적 구성을 검토, QA가 정상·반례 계약 테스트를 작성한다.
가능하면 실제 서브 에이전트를 겹치지 않는 파일에 병렬 배정한다.

4. 구현 대상
- Python3.12 pyproject와 재현 가능한 dependency lock, ruff/mypy/pytest 설정.
- packages/contracts의 strict Pydantic DTO, 공통 enum, 전이표와 guard 정의,
  PostgreSQL/SQLite DDL 초안 및 JSON Schema export. 이 패키지를 기계 단일 기준으로 승격.
- 모든 evidence ID/근거 refs, extra forbid, null 선택값, limits, TestPlan JSON DSL,
  GenerationManifest/worker/approval/order/sync/report/event/model record 계약을 반영.
- DB DDL에 SQLite admission/order/outbox/audit 원자성 경계, global key+digest,
  PostgreSQL fence+orders+sync_receipts unique/FK/CHECK를 명시.
- apps/{control_plane,gateway,primary,generated_runtime,runner}는 신뢰된 빈 package/health
  scaffold까지만. 생성 코드나 주문 business handler를 추가하지 않는다.
- evidence/dev_a,dev_b fixture 구조와 manifest 형식; 비공개 holdout 정답을 모델 입력에 넣지 않는다.
- 생성 workspace가 host pytest/compile/type 자동 수집에서 제외되도록 설정.
- compose.yaml은 trusted PostgreSQL/primary health scaffold만 포함하고 host loopback binding,
  서비스별 최소 env, named volume, PG는 host fence접속용127.0.0.1:5433:5432만 publish,
  container primary는 postgres:5432로 접속함을 검증한다. runner Docker socket mount 금지.
- .env.example은 빈 placeholder, 실제 token/key 없이 역할별 env 범위를 설명.
- .github/workflows/ci.yml: contents read, 오프라인 lint/type/contract tests/schema drift 검사,
  action commit SHA pin. API key/실제 모델 호출/생성 Python host 실행 없음.

5. 허용 변경
pyproject.toml, dependency lock, compose.yaml, 사람이 작성한 Dockerfile,
.env.example, .gitignore, .github/workflows/ci.yml,
apps/**의 빈 package/health scaffold, packages/contracts/**,
tests/unit/**, tests/contract/**, evidence/dev_a/**, evidence/dev_b/**,
scripts/export_contracts.py, scripts/verify_phase0.py,
README.md, docs/CONTRACTS.md, docs/VERIFICATION.md와 실제 영향 문서.

6. 금지
실제 주문 insert endpoint, LLM live adapter/호출, generated Python 실행,
scanner gate 구현, 배포/동기화 로직, Docker socket 전달, React 설치,
실제 secret/PII, 상위 폴더/원본 PDF 수정, 테스트 완화, 외부 push/merge/deploy.
새 승인 없는 원격 변경은 하지 마라. 기존 Phase0 push 승인을 개발/배포 승인으로 확대하지 마라.

7. 검증
python --version (3.12 환경)
python scripts/verify_phase0.py
python -m ruff check .
python -m mypy apps packages
python -m pytest tests/unit tests/contract -q -m phase1
python scripts/export_contracts.py --check
docker version
docker info
docker compose version
docker compose config --quiet
git diff --check

Docker가 초기 조사에서 발견되지 않았으므로 설치/engine 상태를 먼저 재확인하라.
없으면 문서/계약/오프라인 테스트 작업은 완료하고 Docker 검증은 명확한 blocker로 보고하라.
컨테이너 관련 AC가 미완료이면 Phase1 전체를 완료 처리하거나 Phase2로 넘어가지 마라.
실제로 실행하지 않은 명령을 passed라고 쓰지 마라. inspect/프로세스 결과는 관찰값만 보고하라.

8. 성공 기준
계약·DDL·export의 같은 타입/필드가 일치하고 정상/추가필드/근거누락/key-digest충돌/
잘못된 전이/빈 TestPlan 반례가 검증된다. 모든 문서 링크와 offline CI 구성이 일관된다.
3.12 lock 재설치가 재현되고 Compose 정적검증·trusted health smoke가 실제 통과한다.
생성 Python은 host collection에서 제외되며 주문/LLM/배포 구현은 아직 없다.

9. 실패 보완
dependency/Docker/권한/포트 문제를 분리하고 무관한 계약 테스트를 계속 진행하라.
격리 미지원이나 환경 오류를 안전 검사 제거로 해결하지 마라.
설계 변경이 필요하면 ADR+계약+소비자+테스트를 같은 diff로 제시하고 근거를 기록하라.

10. 최종 보고
변경 파일, 구현 동작, 실제 실행 명령/exit code, 통과·실패·미검증,
남은 위험, Phase1 AC 충족 여부와 다음 Phase 조건을 보고하라.
Phase2를 자동으로 시작하지 마라.
```
