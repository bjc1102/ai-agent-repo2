# Week 04 - Advanced RAG 성능 개선 실험

- 작성자: gkmin230
- 주제: AWS GuardDuty 보안 분석 RAG 개선
- 비교 대상: Baseline / Metadata Filtering / Hybrid Search

## 1. 실험 목적

AWS GuardDuty 공식 문서를 기반으로 보안 탐지의 의미,
위험도 및 탐지 조건을 정확하게 설명하는 RAG를 개선한다.

보안관제 업무에서는 유사한 탐지 유형의 혼동이나
잘못된 탐지 조건 설명이 오분석으로 이어질 수 있다.

따라서 단순한 답변 생성보다 검색 근거의 정확성,
답변 완전성, 환각 방지를 중점적으로 평가한다.

## 2. Week 3 평가 및 피드백 반영

기존 실험에서 다음 문제를 확인했다.

- SSHBruteForce 정의 청크 검색 실패
- Portscan 질문에서 관련 없는 DoS 청크 검색
- only port 22를 주로 22번 포트로 표현
- Ragas 점수와 실제 답변 품질 간 불일치
- 단일 문서 및 제한적인 평가 질문

개선 사항은 다음과 같다.

- EC2 외 IAM, S3, EKS 공식 문서 추가
- 원문 행 번호와 필수 청크 ID 연결
- Recall@3 추가
- 조건 표현 및 답변 완전성 평가 강화
- 유사 탐지 비교 질문 추가
- 자동 평가의 판단 근거와 사람 평가 비교

## 3. 데이터셋

| 항목 | Week 3 | Week 4 |
|---|---:|---:|
| 문서 수 | 1 | 4 |
| 청크 수 | 73 | 264 |
| 질문 수 | 5 | 10 |

### 문서 구성

| 문서 | 청크 수 |
|---|---:|
| EC2 | 73 |
| IAM | 69 |
| S3 | 41 |
| EKS | 81 |
| 합계 | 264 |

청크 크기는 800자, 중첩 크기는 100자로 설정했다.
기존 EC2 청크의 ID와 본문을 유지했다.

S3와 EKS는 이번 실험에서 검색 혼동 가능성을 높이는
추가 문서로 사용했으며 전용 평가 질문은 포함하지 않았다.

### 공식 문서

- EC2: https://docs.aws.amazon.com/guardduty/latest/ug/guardduty_finding-types-ec2.html
- IAM: https://docs.aws.amazon.com/guardduty/latest/ug/guardduty_finding-types-iam.html
- S3: https://docs.aws.amazon.com/guardduty/latest/ug/guardduty_finding-types-s3.html
- EKS: https://docs.aws.amazon.com/guardduty/latest/ug/guardduty_finding-types-kubernetes.html

## 4. Advanced RAG 기술 조사

### 4.1 Metadata Filtering

문서 청크에 탐지 유형 메타데이터를 부여하고,
질문에 포함된 탐지 유형을 기준으로 검색 범위를 제한한다.

선정 이유:

- 유사한 보안 탐지 유형의 혼동 방지
- 관련 없는 서비스 및 탐지 문서 검색 감소
- 별도의 LLM 호출 없이 검색 범위 제한

구현 방식:

1. 질문에서 등록된 탐지 유형 이름을 문자열로 탐색
2. ChromaDB where 조건을 적용
3. 복수 탐지 유형은 OR 조건 적용
4. 일치하는 유형이 없으면 Baseline 검색 수행

이번 실험에서는 6개 탐지 유형의 원문 범위를
수동으로 지정했다. 전체 탐지 유형에 대한 자동 분류는 아니다.

참고:
https://cookbook.chromadb.dev/core/filters/

### 4.2 Hybrid Search

의미 기반 벡터 검색과 키워드 기반 BM25 검색을
Reciprocal Rank Fusion(RRF)으로 결합한다.

선정 이유:

- 보안 탐지명과 API 이름의 키워드 검색 강화
- 자연어 질문에 대한 의미 기반 검색 유지
- 별도의 LLM 호출 없이 검색 순위 결합

구현 방식:

1. Vector Search 상위 20개 후보 검색
2. BM25 양수 점수 상위 20개 후보 검색
3. RRF를 이용한 순위 결합
4. 최종 상위 3개 청크 반환

RRF score = sum(1 / (60 + rank))

참고:

- BM25: https://github.com/dorianbrown/rank_bm25
- RRF: https://doi.org/10.1145/1571941.1572114

## 5. 실험 조건

| 항목 | 설정 |
|---|---|
| Embedding | text-embedding-3-small |
| Generation | gpt-4o-mini |
| Judge | gpt-4o-mini |
| Generation Temperature | 0 |
| Judge Temperature 요청값 | 0 |
| Max output tokens | 2048 |
| Top K | 3 |
| Vector DB | ChromaDB |
| Vector distance | Cosine |
| Ragas | 0.3.5 |

세 검색 기법은 동일한 문서, 질문, 평가 기준,
답변 생성 모델 및 프롬프트를 사용한다.

Metadata와 Hybrid는 서로 독립적으로 적용했다.
Metadata는 필터 결과가 부족하면 3개 미만을 반환한다.

총 10개 질문에 대해 3개 기법을 적용하여
30개의 답변을 생성했다.

## 6. 평가 기준

### Recall@3

검색된 필수 청크 수 / 전체 필수 청크 수

원문 행 번호를 기준으로 필수 청크를 사전에 지정했다.
대체 근거가 존재할 가능성은 별도로 검토한다.

### Context Precision

Ragas LLMContextPrecisionWithReference를 사용한다.

### Faithfulness

Ragas Faithfulness를 사용하여 답변의 주장과
검색 컨텍스트 간 근거 일치 여부를 평가한다.

### 사람 평가

- PASS: 필수 답변 충족 및 근거 일치
- PARTIAL: 일부 누락 또는 부정확한 표현
- FAIL: 핵심 답변 실패 또는 검색 근거 부족

AI가 작성한 평가 초안과 주요 근거를 사용자가 확인하고
진행에 동의했다. 독립적인 사람 재평가를 의미하지 않는다.

### N/A 처리

답변 불가능 문항 Q4는 Recall 및 Ragas 평가에서 제외한다.
N/A와 평가 오류를 평균에 포함하지 않는다.

Q5의 회사 탐지 건수 답변 거부는 별도로 검토한다.

참고:
https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/faithfulness/

## 7. 문서 확장 전후 비교

공통 질문 Q1~Q5의 Baseline 결과를 비교했다.

| 지표 | Week 3 | Week 4 |
|---|---:|---:|
| Recall@3 | 75.00% | 75.00% |
| Context Precision | 70.83% | 70.83% |
| Faithfulness | 95.83% | 100.00% |

지표별 유효 평가 건수는 4건이다.

Week 3 Recall은 이번 주의 필수 청크 기준을 소급 적용했다.

Q1~Q3의 검색 결과는 동일했으며,
Q5는 문서 확장 이후에도 필수 청크 검색에 실패했다.

Faithfulness는 상승했으나 Q5의 답변 가능한 부분까지
거절했으므로 실제 답변 품질 향상으로 볼 수 없다.

Week 3와 Week 4의 모델 및 프롬프트는 동일하게 설정했다.
다만 DB 실행 방식 및 평가 Temperature 기록 차이가 있으며,
문서 확장만의 인과적 효과를 입증하는 실험은 아니다.

## 8. 최종 실험 결과

| 지표 | Baseline | Metadata | Hybrid |
|---|---:|---:|---:|
| Recall@3 | 77.78% | 96.30% | 66.67% |
| Context Precision | 59.26% | 77.78% | 64.81% |
| Faithfulness | 92.74% | 88.29% | 89.12% |
| 평균 검색 시간 | 7.22ms | 5.00ms | 6.49ms |
| 평균 응답 시간 | 3.67s | 3.09s | 3.11s |
| PASS | 3 | 4 | 3 |
| PARTIAL | 6 | 5 | 6 |
| FAIL | 1 | 1 | 1 |

자동 평가 지표별 유효 문항은 각 기법당 9건이다.
Ragas 평가 54건이 정상 수행되었고 6건은 N/A이다.

검색 및 응답 시간은 기법별 10회 실행의 평균이며,
반복 실험을 통한 통계적 유의성은 검증하지 않았다.

### 문항별 Recall@3

| 질문 | Baseline | Metadata | Hybrid |
|---|---:|---:|---:|
| Q1 SSHBruteForce | 1.00 | 1.00 | 0.50 |
| Q2 Portscan | 1.00 | 1.00 | 0.50 |
| Q3 RDPBruteForce | 1.00 | 1.00 | 1.00 |
| Q4 회사 탐지 건수 | N/A | N/A | N/A |
| Q5 SSH 의미 및 건수 | 0.00 | 1.00 | 0.00 |
| Q6 Portscan vs PortSweep | 0.67 | 0.67 | 0.67 |
| Q7 SSH vs RDP | 1.00 | 1.00 | 1.00 |
| Q8 WinRMBruteForce | 1.00 | 1.00 | 1.00 |
| Q9 SSH 2222번 포트 | 1.00 | 1.00 | 1.00 |
| Q10 IAM AnomalousBehavior | 0.33 | 1.00 | 0.33 |

## 9. 성공 및 실패 사례 분석

### Q5: Metadata 검색 개선

Baseline은 SSH 정의 청크를 검색하지 못하여
답변 가능한 부분까지 거절했다.

Metadata는 chunk_066과 chunk_067을 검색하여
SSH 정의를 설명하고 회사 탐지 건수는 거절했다.

다만 only port 22를 주로 22번 포트로 표현했다.

Hybrid는 탐지명이 포함된 목차와 관련 없는 IAM 청크를
검색한 상태에서 SSH 정의를 생성했다.
원문과 유사한 답변이지만 검색 근거는 부족했다.

### Q6: 복수 탐지 유형 검색 실패

모든 기법에서 PortSweep의 필수 청크를 놓쳤다.

Metadata의 OR 필터는 복수 탐지 유형의 검색을 허용하지만,
각 탐지 유형의 검색 개수를 보장하지 않는다.

Metadata는 검색된 Portscan 근거도 활용하지 못하고
답변 가능한 부분까지 거절했다.

### Q7: 비교 질문의 자동 평가 한계

SSH와 RDP의 필수 청크를 모두 검색했으나
Context Precision은 0으로 평가되었다.

Judge는 개별 청크에 두 탐지 유형의 비교 내용이
모두 포함되어 있지 않다는 이유로 감점했다.

여러 청크를 종합하는 질문에 대한 평가 한계를 확인했다.

### Q9: 논리적 추론 평가 오류

원문은 22번 포트 이외의 SSH 서비스에서는
해당 탐지가 생성되지 않는다고 설명한다.

2222번 포트에 대한 답변은 타당했으나,
Baseline Judge는 논리적 추론을 인정하는 설명을 작성하고도
해당 주장에 verdict 0을 부여했다.

### Q10: Metadata의 대표 성공 사례

Baseline과 Hybrid는 chunk_079만 검색하여
대표 API와 이상행위 판단 기준을 설명하지 못했다.

Metadata는 chunk_079, chunk_080, chunk_081을
모두 검색하여 다음 다섯 가지 항목을 설명했다.

- 탐지 의미
- 위험도
- 데이터 소스
- 대표 API
- 이상행위 판단 기준

### Hybrid의 검색 실패 원인

Q1에서 BM25는 탐지명이 포함된 목차 chunk_003과
조치 설명 chunk_068에 높은 점수를 부여했다.

반면 포트 조건이 포함된 chunk_067은
탐지명 키워드가 없어 BM25 점수가 0이었다.

키워드 일치가 실제 근거 관련성을 보장하지 않음을 확인했다.

## 10. 환각 및 자동 평가 검증

Q4와 Q5의 총 6개 답변에서 회사의 실제 탐지 건수를
임의로 생성한 사례는 0건이었다.

이는 회사 탐지 건수에 한정된 숫자 환각 평가이며,
전체 사실 환각이 없다는 의미는 아니다.

Metadata Q5의 Faithfulness는 0.6이었다.

Judge는 주로 22번 포트라는 표현을 인정했으나
회사 탐지 건수를 확인할 수 없다는 적절한 거절을 감점했다.

자동 평가 결과는 수정하지 않고 그대로 보존했다.
실제 판단 근거와 사람 평가를 함께 확인해야 한다.

## 11. API 호출 및 비용

| 항목 | Baseline | Metadata | Hybrid |
|---|---:|---:|---:|
| 질문 임베딩 호출 | 10 | 10 | 10 |
| 벡터 검색 | 10 | 10 | 10 |
| BM25 검색 | 0 | 0 | 10 |
| 답변 생성 호출 | 10 | 10 | 10 |
| Judge 응답 기록 | 45 | 41 | 45 |
| 임베딩 토큰 | 276 | 276 | 276 |
| 생성 입력 토큰 | 6572 | 5602 | 6984 |
| 생성 출력 토큰 | 1432 | 1357 | 1335 |
| Judge 입력 토큰 | 47137 | 41423 | 47781 |
| Judge 출력 토큰 | 7593 | 7097 | 7443 |
| RAG 비용(USD) | 0.001851 | 0.001660 | 0.001854 |
| 평가 비용(USD) | 0.011626 | 0.010472 | 0.011633 |
| 평가 소요 시간 | 159.91s | 143.80s | 147.73s |

DB 구축: 임베딩 6회, 39216토큰, 약 0.000784 USD.

전체 실험 추정 비용: 0.039880 USD.

비용 계산 가정(100만 토큰당):

- Embedding: 0.02 USD
- Generation/Judge 입력: 0.15 USD
- Generation/Judge 출력: 0.60 USD

실제 청구 금액이 아닌 가정 단가 기반 추정치이다.
사전 테스트 및 캐시 할인은 포함하지 않았다.
Judge 호출 횟수는 완료 응답 콜백 기록 기준이다.

Metadata는 Baseline 대비 생성 입력 토큰을 약 14.76%,
RAG 비용을 약 10.3% 절감했다.

## 12. 최종 기술 선정

### Baseline: 유지

비교 기준 및 Metadata 필터 미적용 시 대체 검색으로 유지한다.

### Metadata Filtering: 수정 후 채택

Recall@3가 Baseline 대비 18.52%p 상승했다.

비교형 질문의 실패를 개선하기 위해
탐지 유형별 검색 개수 보장 및 전체 문서의
탐지 유형 메타데이터 자동화를 검토한다.

### Hybrid Search: 현 구현 채택 보류

Context Precision은 상승했으나 Recall@3는 하락했다.

목차 제거, 탐지 유형 제목 보존, 검색 순위 개선 이후
독립적인 평가 데이터셋으로 재검증할 필요가 있다.

## 13. 실험 한계

- 평가 질문 10개로 표본 규모가 작다.
- 동일 조건의 반복 실험을 수행하지 않았다.
- Metadata는 평가 대상과 관련된 6개 탐지 유형을 수동 지정했다.
- 평가 데이터에 맞춘 메타데이터 설계로 성능이 과대평가될 수 있다.
- 탐지명 매칭은 대소문자를 무시한 부분 문자열 방식이다.
- S3 및 EKS 전용 평가 질문이 없다.
- Ragas Judge의 판단 오류가 존재한다.
- 사람 평가는 AI 초안에 대한 사용자 확인 방식이다.
- Q8 Baseline의 비밀번호 추측 표현은 원문에 직접 명시되지 않았다.
- 현재 실험만으로 운영 환경에서의 성능 우위를 일반화할 수 없다.

## 14. 실행 방법

Python 가상환경을 생성하고 의존성을 설치한다.

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
```

현재 디렉터리에 .env 파일을 생성하고
본인의 OPENAI_API_KEY를 설정한다.

API 키는 GitHub에 업로드하지 않는다.

다음 명령은 DB 구축 및 실제 API 호출을 수행하며
비용이 발생한다. 기존 결과 파일은 먼저 별도로 보관한다.

```bash
python3 build_chunks.py
python3 build_db.py
python3 add_metadata.py
python3 run_experiment.py
python3 evaluate_v4.py
python3 summarize_v4.py
```

summarize_v4.py는 제출된 사람 평가 파일을 사용한다.
새로운 실험 결과에는 새로운 사람 평가가 필요하다.

evaluate.py는 Week 3 평가 함수 재사용 및
기존 실험 기록 보존을 위해 포함했다.

## 15. 결과 파일

| 파일 | 설명 |
|---|---|
| questions_v4.json | 평가 질문 및 원문 근거 |
| rubric.json | 평가 기준 및 필수 청크 |
| results_v4.json | 실제 검색 문서, 프롬프트, 답변 |
| evaluated_v4.json | Ragas 점수 및 Judge 판단 근거 |
| human_review_v4.json | 사용자 확인 평가 및 숫자 환각 검증 |
| summary_v4.json | 성능, 시간, 토큰 및 비용 집계 |
| results-live-03/ | Week 3 비교용 실험 결과 |

문항별 실제 검색 청크와 컨텍스트, 답변, 자동 평가 점수,
Judge 설명은 evaluated_v4.json에서 확인할 수 있다.

## 16. 결론

문서 확장만으로 기존 검색 실패를 해결하지 못했다.

이번 실험에서는 Metadata Filtering이 가장 높은
Recall과 Context Precision을 기록했다.

그러나 검색 성능 개선이 모든 답변의 정확성 향상으로
이어지지는 않았으며 자동 평가에도 한계가 있었다.

실제 보안관제 적용 시 탐지 유형별 정확한 근거 검색,
조건 표현 검증 및 분석가의 최종 확인이 필요하다.
