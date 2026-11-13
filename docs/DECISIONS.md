# Architecture Decisions v0.1

모든 결정은 Phase 0 설계 채택이며 runtime 검증 완료가 아니다. 기준일 2026-11-12 KST. 변경 시 새 ADR로 이전 결정을 supersede하고 계약/소비자/테스트/시연을 함께 수정한다.

| ADR | 결정·근거 | 포기/연기 대안과 비용 | 재검토 조건 |
|---|---|---|---|
| 001 | 음식 주문 1도메인, 합성 정보, 결제/재고 보장 없음 | 범용 복구·외부 API는 검증 공간/부작용 증가 | 도메인 1개 실제 완주 후 |
| 002 | 실제 Planner/Test Author/Generator 3 LLM 역할 | 9개 LLM agent는 비용/오류/handoff 증가; 결정 가능한 단계는 코드 | 측정된 추가 역할 효용 있을 때 |
| 003 | 고정 gateway+별도 network-none 생성 worker, DB 권한 분리 | 생성 FastAPI router를 trusted writer와 같은 프로세스에 import하면 scanner 우회 시 DB 장악 | 강한 remote sandbox 연구 |
| 004 | Test Author는 closed JSON TestPlan DSL 작성 | 임의 Python pytest는 추가 untrusted 실행/패치/결과 위조 면 증가. DSL 표현력 제한은 수용 | 필요한 assertion이 현재 DSL로 표현 안 될 때 검토 |
| 005 | primary PostgreSQL + gateway SQLite/outbox | 모두 SQLite는 이종 저장소 연구 증거 약화; 임시까지 Postgres는 로컬 운영 부담 증가 | 일정 위기면 정확성 유지 범위의 단순화 별도 ADR |
| 006 | 단일 gateway admission + primary PG row-lock fence | 화면 write-freeze만으로 direct/late primary writes 못 막음; 분산 합의/active-active는 과도 | multi-host 지원 시 프로토콜 재설계 |
| 007 | P0 원본 APP 장애, PG/control 생존 전제 | PG 접근 불가 시 fence 증명 불가. 가용성보다 무결성 우선, fallback 차단 | 별도 fencing infra 도입·검증 후 |
| 008 | global client key + canonical request/order digest + receipts | key UNIQUE만으로 상이 payload 충돌/ACK 불명 중복을 못 구분 | 취소/수정/재고 등 외부 효과 추가 시 |
| 009 | 임시 activate와 최종 primary return 승인 분리, artifact-bound | 모델 판단·단순 승인 bool·버튼만으로 권한 처리 금지 | 조직 인증/다중 승인 P2 |
| 010 | failback prepare→freeze/HWM/sync/exact→최종 복귀 승인 | 보고서처럼 초기에 승인받고 아직 모르는 HWM에 결합했다고 할 수 없음. prepare는 인증된 주문 중단 작업, return이 최종 승인 | 자동 복귀가 필요할 때 별도 위험 평가 |
| 011 | P0 Jinja 관리자·호스트 trusted Python, primary/PG Compose | React/Vite·모든 서비스 container화는 npm과 Docker socket 전달 복잡성 | P0 E2E 안정 후 React P1 |
| 012 | 고정 의존성 이미지·digest, 생성 때 install/build 없음 | network-none build에 dependency fetch 요구하는 모순 제거; 자유 package 생성 제한 | 지원 기능 추가가 lock 변경을 정당화할 때 |
| 013 | Docker는 로컬 연구 격리 계층, production 보안 증명 아님 | microVM/gVisor·remote runner는 PC 환경/일정 부담 | 공개 서비스/실제 데이터 전에 필수 재검토 |
| 014 | LIVE/RECORDED/FAKE 명시, 녹화 결과 재검증 후 사용 | replay를 새 생성으로 집계하면 평가 무효 | 없음, 영구 연구 정직성 기준 |
| 015 | generic static+spec-configurable deterministic 두 baseline | generic form만 비교하면 약한 비교군. 설정형 baseline은 과제에서 AI 필요성 반박 가능 | 최종 평가 protocol 동결 전 비교군 검토 |
| 016 | A/B 개발 예시와 E1/E2/E3 holdout 분리, 9→30 fresh runs | 공개 예시를 unseen이라고 부르거나 seed로 모델 결정성 주장 금지 | 예산 부족 시 실패/표본한계를 투명하게 축소 보고 |
| 017 | SQL audit+hash chain, 서명 공증 주장 없음 | Prometheus/Temporal/Redis는 P0 불필요; local admin 변조 방지는 별도 infra 필요 | 다중 사용자 운영 요구 시 |
| 018 | Phase0 문서/빈 폴더/문서검증만 작성 | 보고서 Phase0 scaffold의 runnable compose/API를 이번에 구현하지 않음 | 사용자가 Phase1 명시 요청할 때 |
| 019 (025로 대체) | 최초 대상은 기존 공개 `somi0712/project` | 인증 계정의 쓰기 권한이 없어 게시 실패. 최초 대상·승인 이력만 보존 | 현재 대상은 ADR025 참조 |
| 020 | 미래 모델 ID·가격은 설정/실측 capability probe 후 freeze | 최신 모델명/단가 추정으로 설계 고정 금지; API credentials 요구는 Phase4 opt-in 시 | account 모델 접근·budget 확인 시 |
| 021 | PG host loopback5433, frozen candidate 단일 ro bind, runner VERIFY/SERVE guard 구분 | port 없음+host접속/ro root에 사후copy/검증전 verified 요구의 실행 불가능성 교정 | Phase1/5 smoke로 실제 확인 |
| 022 | gateway typed WorkflowCommand가 state/approval/audit의 원자 저장 주체 | control 별도 SQLite나 무정의 내부수정은 단일 transaction 가정과 충돌 | 다중 control writer 요구 시 |
| 023 | read-only primary intent resolver, actual payload digest 재계산, receipt ref mapping | 재시도 없는 UNKNOWN_COMMIT/저장 digest 유지 변조/원본 ref 변경 사례를 놓치지 않음 | Phase7 failure tests로 검증 |
| 024 | 생성 job600초와 failback job60초 분리, 승인에 verification report hash 포함 | 운영자 대기 후 원본 run deadline 소진/검사보고 바꿔치기 방지 | 실제 처리량·비용 측정 후 versioned tuning |
| 025 | 공개 `as01094490637-maker/PLAN-B-FACTORY`를 새로 만들고 Phase0 문서만 게시 | 사용자가 인증 계정으로 대상 변경 후 새 공개 저장소 생성·게시를 명시 승인. 기존 sch-gradai/korea-lead의 내용은 변경하지 않음 | Phase1 구현·서비스 배포·다른 원격 변경은 승인 범위에 포함되지 않음 |

## 기술 위험과 마감 절충

- 줄일 것: React/이미지 해석/외부 배포/범용 기능/관측 스택.
- 줄이지 않을 것: 실제 모델 생성 증거, source/test 분리, 격리, 두 최종 승인, DB fence, key/digest/receipt, E2E 보존 검증.
- 11/24 E2E 실패 시 11/25 새 기능을 추가하지 않고 P0 결함만 수정한다. 11/27 이후 demo freeze. 부족한 실험은 수치를 꾸미지 않고 표본 수와 한계를 적는다.
- 소규모 반복 실험은 창업 적합성·production SLA·일반적 코드 안전성·비용 절감의 증거가 아니다.
