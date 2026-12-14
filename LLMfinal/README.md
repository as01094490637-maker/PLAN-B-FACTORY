# PLAN B FACTORY | LLM 기말 프로젝트

**한정호** · 주문 앱이 멈췄을 때, 남아 있는 자료로 임시 주문 코드를 생성하고 실제 사용 전에 검증하는 복구 프로토타입입니다.

[최종 보고서](최종보고서.md) · [기존 발표자료(PDF)](presentation/PLAN_B_FACTORY_Final_V5.pdf) · [영상 내장 PowerPoint](presentation/PLAN_B_FACTORY_Final_V5.pptx) · [60초 시연](presentation/PLAN_B_FACTORY_Demo_V5.mp4) · [최종 개발 결과 추가 발표자료](presentation/PLAN_B_FACTORY_Final_Update_20261214.pdf) · [추가 발표자료 PPTX](presentation/PLAN_B_FACTORY_Final_Update_20261214.pptx)

## 무엇을 구현했나

주문 앱의 장애를 감지하면 신규 주문을 차단하고 상품 정보, 주문 규칙, DB 구조 문서를 모읍니다. 로컬 Qwen을 기획·테스트 작성·코드 작성 역할로 호출하고, 생성 코드를 Docker에서 독립적으로 검사합니다. 잘못된 코드와 테스트는 사용 전에 차단합니다.

12월 14일 최종 보완에서는 내부 주문 저장 기능을 고객 주문 API, 운영자 승인, Docker 기반 검증 실행, PostgreSQL 동기화 및 최종 복귀 절차와 연결했습니다. 임시 주문과 전송 기록(outbox)을 함께 저장하고, 수신 기록(receipt)과 원본 데이터를 대조한 뒤 운영자 승인으로 기존 서비스의 주문 접수를 재개하도록 구성했습니다.

**실제 PostgreSQL을 이용한 합성 시작 상태의 복구 통합 시험은 성공했습니다. 그러나 실제 LLM 생성 후보가 전체 검사를 통과해 활성화되는 종단간 시나리오는 아직 검증되지 않았습니다.** 기존 발표 영상은 당시의 실험 기록이며, 33초부터는 이전에 생성한 프로그램을 다시 검사한 장면입니다.

## 1. 최종 구현 범위

| 기능 | 최종 상태 |
|---|---|
| 정상 주문 처리·장애 감지·신규 주문 차단·복구 자료 수집 | 실제 장애 통합 시험 통과 |
| 기획·테스트·코드 생성 | 실제 로컬 LLM 실험 기록 확보 |
| 독립 검사와 사용 적격성 판단 | 실제 실패 후보 차단 확인 |
| 관리자 승인·검증 후보 활성화·임시 주문 API | 코드 구현, 실제 적격 LLM 후보 연계 미검증 |
| SQLite 주문 및 outbox 저장 | 구현 및 회귀 시험, 합성 상태 기반 복구 시험 |
| PostgreSQL 동기화 및 중복 방지 | 실제 DB 통합 시험 통과 (합성 시작 상태) |
| 관리자 최종 복귀 승인 및 정상 주문 재개 | 실제 DB 통합 시험 통과 (합성 시작 상태) |
| 실제 LLM 생성부터 최종 복귀까지 전체 자동 실행 | 미검증 |

주요 보완 파일: `apps/gateway/fallback_store.py`, `apps/gateway/recovery_runtime.py`, `apps/gateway/failback.py`, `apps/gateway/app.py`, `apps/primary/recovery_import.py`, `apps/primary/recovery_sync.sql`, `apps/primary/service.py`, `scripts/recovery_operator.py`, `scripts/verify_failback_postgres.py`. 자세한 설정과 제약은 [복구 확장 실행 안내](RECOVERY_EXTENSION.md)를 참고합니다.

## 2. 제출 데이터로 기존 실험 결과 확인

저장소를 내려받은 뒤 반드시 **LLMfinal** 폴더로 이동합니다. 이후 명령은 이 폴더에서 실행합니다.

```shell
git clone https://github.com/as01094490637-maker/PLAN-B-FACTORY.git
cd PLAN-B-FACTORY/LLMfinal
python results/verify_results.py
```

Python 3.12 표준 라이브러리만 필요합니다. 저장된 코드의 지문·구문 구조, 실행 시간, 테스트 정답과 검사 내역을 재계산합니다. `Historical evidence verified.`는 역사적 기록의 일치 여부를 확인한 결과이며, 새 모델 호출이나 Docker 통합 실행은 아닙니다.

- [합성 입력 A](evidence/dev_a) · [합성 입력 B](evidence/dev_b): 상품표, 주문 규칙, DB 구조 및 파일 지문
- [실제 실험 기록](results/README.md) · [12월 14일 A/B 요약](results/local_live_2026-12-14.json)
- [모델 지시문](prompts/phase4) · [생성 코드](apps/control_plane/generation) · [검사 코드](apps/runner) · [테스트](tests)

## 3. 프로그램 재현

Python 3.12와 uv 0.11.8을 사용합니다. 기존 로컬 검증은 Windows/Python 3.12.13, 최신 자동 검증은 Ubuntu 24.04/Python 3.12 환경에서 수행했습니다. 처음에는 의존성 다운로드를 위한 인터넷 연결이 필요합니다.

```shell
python -m pip install uv==0.11.8
uv sync --locked --all-groups
uv run --locked python scripts/export_contracts.py --check
uv run --locked python -m pytest tests/unit tests/contract tests/adversarial -q
```

모델·Docker·유료 API 키 없이 회귀 테스트를 수행할 수 있습니다. 최신 성공 실행에서 **2,018개 통과, 2개 건너뜀**, 계약 파일 **67개 일치**를 확인했습니다. 이는 프로젝트 구성 요소의 테스트 수이며 실제 모델의 기능 성공률이 아닙니다. 앞선 2,002개 및 2,003개 통과 기록은 최종 보완 이전의 별도 검증 결과입니다. 최신 성공 워크플로는 Ruff/mypy 재실행을 포함하지 않으므로 이전 정적 검사 결과와 구분합니다.

## 4. 실제 장애와 격리 환경 재현

Docker Desktop Linux 엔진(또는 호환 Linux Docker 엔진)과 Compose를 준비하고 5433, 18000, 18001, 18002 포트를 비워 둡니다. 필요한 이미지는 다운로드합니다.

```shell
uv run --locked python scripts/verify_phase3.py
uv run --locked python scripts/verify_phase5.py --prepare-runtime
```

첫 명령은 일회용 PostgreSQL과 주문 서비스를 사용해 실제 HTTP 주문, 장애 감지, 쓰기 차단, 자료 수집과 임시 자원 정리를 확인합니다. `tmp/phase3-gate-*/report.json`의 결과와 cleanup을 봅니다. 두 번째 명령은 직접 작성한 신뢰 코드로 Docker 격리 환경의 14개 진단 항목을 확인합니다.

최종 보완 과정에서 Linux의 테스트용 빈 폴더 접근 권한 때문에 `read_only` 진단이 실패했습니다. 테스트용 폴더에만 접근 권한을 부여하도록 수정하였고, 기존 읽기 전용 마운트·비특권 사용자·보안 검사 기준을 유지한 상태에서 14개 진단을 통과했습니다.

## 5. 최종 자동 검증 결과 (2026-12-14)

검증한 커밋: [`781009f`](https://github.com/as01094490637-maker/PLAN-B-FACTORY/commit/781009f5d2385a7d294a57ab904c3e98aa1870d7)

성공한 GitHub Actions 실행: [#49291889048](https://github.com/as01094490637-maker/PLAN-B-FACTORY/actions/runs/49291889048)

| 자동 검사 | 실제 결과 |
|---|---|
| offline | 2,018 passed, 2 skipped; 계약 67개 일치 |
| postgres-failback | 임시 주문 5건 이전, 동일 주문 재요청 5건, 수신 기록 5건, 복귀 후 신규 주문 1건 성공 |
| docker-incident | 실제 장애 통합 시험 및 Docker 환경 진단 14/14 통과 |

PostgreSQL 시험은 합성 초기 상태에서 실제 PostgreSQL·SQLite와 Gateway/Primary ASGI HTTP 경로를 사용했습니다. 결과에 `live_candidate: false`, `final_state: CLOSED`, `primary_epoch: 2`가 기록되었습니다. `CLOSED`는 복구 실행(run)의 종료 상태이며 정상 주문 쓰기 재개와 신규 주문 성공을 별도로 확인했습니다. 이 시험은 실제 모델 후보의 활성화 검증이 아닙니다.

같은 커밋의 다른 실행 [#49291889045](https://github.com/as01094490637-maker/PLAN-B-FACTORY/actions/runs/49291889045)은 `setup-uv`의 `fetch failed`로 Docker 시험을 시작하지 못했습니다. 동일 커밋에서 성공한 실행과 구분합니다. 전체 실행 기록은 [Actions](https://github.com/as01094490637-maker/PLAN-B-FACTORY/actions)에서 확인할 수 있습니다.

복구 통합 시험의 재현 명령은 다음과 같습니다. **일회용 합성 PostgreSQL 17 DB를 준비하고 지정한 테스트 전용 환경변수를 설정한 상태에서만 실행합니다. 운영 DB에 실행하지 않습니다.** 저장소 최상위 `.github/workflows/llmfinal-recovery.yml`의 postgres-failback 작업에 DB 설정과 명령이 명시되어 있습니다.

```shell
uv run --locked python -m scripts.verify_failback_postgres
```

## 6. 실제 로컬 모델 재실행 (P14 조건)

Windows x64에서 공개 가중치를 고정 지문으로 확인해 내려받습니다. 첫 설치에는 인터넷, 수 GB 저장 공간 및 여유 메모리가 필요합니다. 별도의 유료 API 키를 사용하지 않습니다.

```powershell
uv run --locked python scripts/install_local_llm.py
uv run --locked python scripts/local_llm.py start
uv run --locked python scripts/local_llm.py pull --model qwen2.5-coder:7b-instruct-q3_K_M
uv run --locked python scripts/generate_local.py --pack dev_a --profile compact-local-v1 --compact-prompt-version phase4-v14-requirement-status --model qwen2.5-coder:7b-instruct-q3_K_M --model-digest bb739a02927ef1dd238b0fa05813c8fe1d87cc793abdfaa30349cf7265135ecf
uv run --locked python scripts/generate_local.py --pack dev_b --profile compact-local-v1 --compact-prompt-version phase4-v14-requirement-status --model qwen2.5-coder:7b-instruct-q3_K_M --model-digest bb739a02927ef1dd238b0fa05813c8fe1d87cc793abdfaa30349cf7265135ecf
uv run --locked python scripts/local_llm.py stop
```

이는 과거 실험 조건의 재실행 방법이며 활성화 시험과는 다릅니다. 장비 및 모델 응답에 따라 시간과 결과가 달라집니다. 생성 Python은 호스트에서 실행하지 않습니다. [격리 검사 절차](docs/PHASE_5_IMPLEMENTATION.md) 및 [복구 확장 실행 안내](RECOVERY_EXTENSION.md)를 따릅니다. 새 실제 후보는 현재 검증기와 새로 생성한 readiness 증거로 검사하고, `eligible=true`인 경우에만 운영자 승인 절차로 진행합니다.

## 7. 12월 14일 실제 모델 실험과 연구 한계

Qwen2.5-Coder 7B Q3를 사용한 실제 로컬 실험 결과는 다음과 같습니다.

| 항목 | A | B |
|---|---:|---:|
| 코드 생성 | 성공 | 성공 |
| 보안 오류 | 5건 | 6건 |
| 고정 검사 | 14/24 실행·통과 | 14/24 실행·통과 |
| 모델 작성 검사 | 0/6 실행 | 0/6 실행 |
| 사람 정답 검사 | 0/5 실행 | 0/5 실행 |
| 사용 적격성 | false | false |

두 조건 모두 보안 오류로 사용이 차단되었습니다. 미실행 검사를 성공으로 집계하지 않습니다. 최종 CI 성공은 신뢰 코드 및 합성 상태 기반 복구 시험이며, 이전 실제 모델 후보의 `eligible=false`를 변경하지 않습니다.

프로젝트의 기여는 생성 코드와 테스트의 오류를 독립적으로 확인하고, 검사를 통과하지 못한 후보는 차단하며, 이후 주문 데이터의 안전한 복구 경로까지 구현한 것입니다. 대규모 운영 장애, 실제 고객의 생성 앱 사용, 브라우저 기반 전체 임시 주문 화면, 새 실제 LLM 후보의 승인부터 복귀까지 연속 실행, 대안 방식과 반복 성능 비교는 미검증입니다. 따라서 상용 서비스 완성이나 기존 방식 대비 성능 우위를 주장하지 않습니다.

연구와 개발에서 Codex를 활용했으며 실험용 코드 생성에는 공개 Qwen 모델을 사용했습니다. 이전 발표자료와 개발 문서에는 당시의 구현 범위와 실험 기록이 남아 있으므로 최종 범위는 본 README, [최종보고서](최종보고서.md), [최종 제출 검증](제출검증.md)을 기준으로 읽어 주세요. 모델과 환경의 출처는 [로컬 실행 안내](docs/FREE_LOCAL_BUILD.md)에 있습니다.
