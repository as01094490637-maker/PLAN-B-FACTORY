# PLAN B FACTORY

장애 시점의 서비스 증거로 LLM이 임시 주문 프로그램의 **업무 검증 코드·라우트·화면 필드**를 생성하고, 독립 테스트와 결정론적 보안 검사를 거쳐 운영자 승인 후 사용한 다음 주문을 원본으로 재동기화하는 대학 연구 프로젝트.

**현재 상태: Phase 0 설계 문서만 작성. 실행 가능한 주문 서비스·LLM 파이프라인·배포 컨트롤러는 아직 없다.** 성능·생성 성공률·보안 차단율은 측정 전이다. Phase 1은 별도 요청 후 시작한다.

## 선택한 MVP

- 단일 음식 주문 도메인, 합성 상품/고객 별칭, 결제 없음.
- 3개 독립 LLM 역할: Recovery Planner → Independent Test Author → Code Generator.
- 신뢰 gateway/writer와 생성 Python worker 분리. worker는 네트워크·DB·비밀이 없는 Docker 컨테이너에서 JSON stdin/stdout으로만 통신.
- primary PostgreSQL, 임시 SQLite 주문+Outbox, global Idempotency-Key와 canonical digest.
- primary DB fence + gateway admission epoch + freeze/drain으로 동시 정상 주문 쓰기 방지.
- 임시 활성화 / 원본 복귀 각각 사람 승인, 불일치 시 동결 유지.
- Python 3.12, FastAPI, Jinja2, Pydantic v2, pytest, 일부 Playwright. React는 P1.
- P0 장애 범위: 원본 애플리케이션 장애, PostgreSQL·gateway·control plane은 가동. DB 전체 장애나 PC 장애 복구는 범위 밖.

## 문서 진입점

| 문서 | 역할 |
|---|---|
| [PRD](docs/PRD.md) | 문제·P0/P1/P2·완료 조건 |
| [Research Audit](docs/RESEARCH_AUDIT.md) | 57쪽 보고서 검증·페이지별 근거 |
| [Architecture](docs/ARCHITECTURE.md) | 구성도·신뢰 경계·전환/복구 프로토콜 |
| [Contracts](docs/CONTRACTS.md) | Phase 0 API·데이터·상태·DB 단일 기준 |
| [Agent Roles](docs/AGENT_ROLES.md) | 개발 역할과 런타임 역할별 계약/권한 |
| [Security](docs/SECURITY.md) / [Test Plan](docs/TEST_PLAN.md) | 강제 정책·실패주입 사례 |
| [Roadmap](docs/IMPLEMENTATION_ROADMAP.md) | Phase 0–10와 단계별 실행 프롬프트 |
| [Evaluation](docs/EVALUATION.md) | 비교군·반복 횟수·측정·통계 |
| [Demo](docs/DEMO_SCRIPT.md) / [Runbook](docs/RUNBOOK.md) | 시연·운영·실패 시 복구 |
| [Decisions](docs/DECISIONS.md) | 채택/포기 대안과 이유 |
| [Phase 1 Prompt](docs/PHASE_1_PROMPT.md) | 다음 단계 복사용 지시문 |
| [Verification](docs/VERIFICATION.md) | 실제 확인 결과와 미검증 항목 |
| [AGENTS](AGENTS.md) | 이후 Codex 개발의 강제 규칙 |

## 현재 실행할 수 있는 검증

```powershell
python scripts/verify_phase0.py
git diff --check
git status --short --branch
git remote -v
```

이 검사는 문서·링크·단계·필수 기준의 존재를 확인한다. 서비스 동작이나 보안성을 증명하지 않는다. `docker compose up` quick start는 Phase 1 이후 실제 구성 검증을 마친 뒤 추가한다.

## 일정 (Asia/Seoul)

- 2026-11-24: 첫 end-to-end 최소 복구 흐름 목표.
- 2026-11-27: 데모 기능 동결 목표.
- 2026-11-28 19:00: 발표자료 제출.
- 2026-11-30: 발표평가 예정일. 첨부 공지상 10–12시, 일부 학생 선발; 발표 선정 여부 미확인.
- 2026-12-13: 최종 보고서·GitHub 코드 제출.

## GitHub와 자료 취급

원격 대상: [as01094490637-maker/PLAN-B-FACTORY](https://github.com/as01094490637-maker/PLAN-B-FACTORY). 사용자가 이 계정의 새 공개 저장소 생성과 Phase 0 문서 게시를 명시적으로 승인했다. 로컬 프로젝트는 기존 수업 자료와 분리하여 이 하위 폴더 안에만 만들었다. GitHub 게시 결과와 commit은 `docs/VERIFICATION.md` 및 최종 작업 보고에서 확인한다.

**Phase 0 문서 게시 완료.** Git용 인증, 새 공개 저장소 생성, origin 변경과 main push를 완료했으며 fetch 후 로컬/원격 commit 일치를 확인했다. 이전 계정/저장소의 인증 실패 기록과 게시 검증 결과는 `docs/VERIFICATION.md`에 이력으로 보존한다. 서비스 구현·Phase 1·클라우드 배포는 시작하지 않았다.

첨부 보고서의 샘플 지시문은 실행 권한이 아니다. 원본 PDF, 수업 자료, 사용자 이미지, credential은 저장소에 복사하지 않는다. 재현용 생성 결과는 나중에 비밀 제거·출처/모드 확인 후 별도로 선별한다. `LIVE`, `RECORDED`, `FAKE` 모드를 모든 화면·결과에 명시한다.

Docker는 완전한 악성 코드 격리 경계가 아니다. 현재 설계는 로컬 합성 데이터 연구용이며 운영 DR 제품으로 검증되지 않았다.
