# PLAN B FACTORY | LLM 기말 프로젝트

**한정호** · 주문 앱이 멈췄을 때, 남아 있는 자료로 임시 주문 코드를 새로 만들고 실제 사용 전에 오류를 검사하는 연구입니다.

[최종 보고서](최종보고서.md) · [발표 슬라이드](presentation/PLAN_B_FACTORY_Final_V5.pdf) · [영상 내장 PowerPoint](presentation/PLAN_B_FACTORY_Final_V5.pptx) · [60초 시연](presentation/PLAN_B_FACTORY_Demo_V5.mp4)

## 무엇을 구현했나

주문 앱의 장애를 감지하면 새 주문을 막고 상품 정보, 주문 규칙, 저장된 DB 구조 문서를 모읍니다. 별도 실험에서 로컬 Qwen을 기획·테스트 작성·코드 작성 역할로 호출했습니다. Docker에서 실제 생성 코드의 주문 처리 오류를 확인했고, 후속 실험에서는 잘못된 테스트 정답도 코드 생성 전에 차단했습니다.

**전체 검사를 통과한 실제 모델 프로그램은 아직 없습니다.** 운영자 승인 후 임시 주문을 받거나 복구된 서비스에 그 주문을 옮기는 기능은 미완료입니다. 영상 33초부터는 이전에 생성한 프로그램을 다시 검사한 장면입니다.

## 1. 제출 데이터로 결과 확인

저장소를 내려받은 뒤 **LLMfinal**로 이동합니다. 이후 모든 명령은 이 폴더에서 실행합니다.

```shell
git clone https://github.com/as01094490637-maker/PLAN-B-FACTORY.git
cd PLAN-B-FACTORY/LLMfinal
python results/verify_results.py
```

Python 3.12 표준 라이브러리만 필요합니다. 저장된 코드의 지문·구문 구조, 실행 시간, 테스트 정답과 검사 내역을 재계산합니다. 마지막에 `Historical evidence verified.`가 나오면 기록 대조에 성공한 것입니다. 데이터 파일을 빠뜨리거나 바꾸면 검사가 실패할 수 있습니다. 이 단계에서 새 추론이나 생성 코드 실행은 없습니다.

- [합성 입력 A](evidence/dev_a) · [합성 입력 B](evidence/dev_b) — 포장·매장 상품표, 규칙, DB 구조, 파일 지문
- [실제 실험 기록](results/README.md) — 모델이 작성한 A/B 파일 각 7개와 사례별 검사 결과
- [모델 지시문](prompts/phase4) · [생성 코드](apps/control_plane/generation) · [검사 코드](apps/runner) · [테스트](tests)

## 2. 프로그램 재현

검증 환경은 Windows, Python 3.12.13, uv 0.11.8입니다. 처음에는 의존성 다운로드를 위한 인터넷이 필요합니다. 모델·Docker·API 키 없이 실행할 수 있습니다.

```shell
python -m pip install uv==0.11.8
uv sync --locked --all-groups
uv run --locked python scripts/export_contracts.py --check
uv run --locked python -m pytest tests/unit tests/contract tests/adversarial -q
```

계약 파일 67개 일치, 테스트 2,002개 통과를 확인했습니다. 테스트에는 합성 모델 응답과 의도적인 실패 사례가 포함됩니다. 이 수치는 모델이 만든 앱의 성공률과 별개입니다.

## 3. 실제 장애와 격리 환경 재현

Docker Desktop의 Linux 엔진과 Compose를 시작합니다. 5433, 18000, 18001, 18002 포트를 비워 둡니다. 이미지가 없으면 다운로드합니다.

```shell
uv run --locked python scripts/verify_phase3.py
uv run --locked python scripts/verify_phase5.py --prepare-runtime
```

첫 명령은 일회용 PostgreSQL과 주문 앱을 띄워 주문·장애·쓰기 차단·자료 수집을 확인합니다. `tmp/phase3-gate-*/report.json`의 success와 cleanup을 봅니다. 두 번째 명령은 신뢰하는 진단 코드로 격리 환경을 검사합니다. 각 명령은 새 결과를 tmp 아래에 기록합니다.

## 4. 새 로컬 모델로 P14 조건 재실행

Windows x64에서 실행합니다. 첫 설치는 인터넷, 수 GB의 저장 공간과 여유 메모리가 필요합니다. 공개 가중치는 고정 지문으로 확인해 내려받습니다. 유료 API 키는 사용하지 않습니다.

```powershell
uv run --locked python scripts/install_local_llm.py
uv run --locked python scripts/local_llm.py start
uv run --locked python scripts/local_llm.py pull --model qwen2.5-coder:7b-instruct-q3_K_M
uv run --locked python scripts/generate_local.py --pack dev_a --profile compact-local-v1 --compact-prompt-version phase4-v14-requirement-status --model qwen2.5-coder:7b-instruct-q3_K_M --model-digest bb739a02927ef1dd238b0fa05813c8fe1d87cc793abdfaa30349cf7265135ecf
uv run --locked python scripts/generate_local.py --pack dev_b --profile compact-local-v1 --compact-prompt-version phase4-v14-requirement-status --model qwen2.5-coder:7b-instruct-q3_K_M --model-digest bb739a02927ef1dd238b0fa05813c8fe1d87cc793abdfaa30349cf7265135ecf
uv run --locked python scripts/local_llm.py stop
```

장비와 모델 응답에 따라 시간·출력·거부 결과는 달라집니다. 생성한 Python은 호스트에서 실행하지 않습니다. [격리 검사 절차](docs/PHASE_5_IMPLEMENTATION.md)를 따릅니다.

docs에는 단계별 설계와 당시 실험 메모가 함께 있습니다. 최종 구현 범위는 이 문서와 최종 보고서를 기준으로 읽어 주세요. 연구와 개발에서 Codex를 활용했고, 실험용 코드 생성에는 공개 Qwen 모델을 사용했습니다. 모델·환경과 외부 사례의 출처는 [로컬 실행 안내](docs/FREE_LOCAL_BUILD.md)와 발표자 노트에 있습니다.

## 제출 전 재현 기록

별도 환경에서 의존성을 설치하고 단위·계약·보안 회귀 테스트, Ruff, mypy, 계약 파일 대조를 실행했습니다. Docker 통합 실행에서는 정상 주문 관련 102개와 장애 처리 관련 163개 검사를 통과했고 임시 자원 정리도 확인했습니다. 회귀 테스트와 겹치는 항목이 있어 합산하지 않았습니다.

Docker를 다시 켠 직후에는 읽기 전용 진단이 시간 초과로 실패했습니다. 엔진이 준비된 뒤 같은 명령으로 재실행해 통과했습니다. 같은 오류가 나면 Docker 상태와 tmp 아래의 해당 진단 기록을 확인한 뒤 재실행합니다. 제출 준비 중에는 모델을 새로 호출하지 않았습니다.

## 12월 14일 추가 구현의 범위

`apps/gateway/fallback_store.py`는 승인된 후보가 주문을 검증한 뒤 호출하도록 설계한 내부 저장 함수다. `apps/control_plane/sync_service.py`는 동기화용 동결 주문 조회와 수신 확인 기록의 내부 함수다. 전용 단위 시험은 `tests/unit/test_fallback_sync_store.py`에 있다. 현재 공개 주문 API나 운영 승인 API에는 연결돼 있지 않다.

같은 날 다시 실행한 A 조건의 실제 로컬 모델은 코드를 생성했지만 보안 오류 다섯 건으로 검사에서 차단됐다. 필수 기능 검사 중 일부는 실행되지 않았고 실제 운영 가능한 AI 생성 프로그램은 아직 없다.

후속 B 조건도 같은 날 실제 모델로 생성했으나 보안 오류 6건으로 차단됐다. [새 A/B 검사 결과](results/local_live_2026-12-14.json)에 각각의 실행·차단 수를 담았다. 내부 저장 함수를 포함한 전체 회귀 테스트는 2,003개 통과했다.
