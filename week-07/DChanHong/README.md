# 7주차

## 1. Observability와 비용 구조 조사

1. [Trace·Span·Session의 의미와 한 요청의 실행 흐름](./THEORY.md#1-trace와-span-session또는-run과-thread은-각각-무엇을-나타내나요)
2. [관측 기록에서 확인한 사실과 목표 달성 평가의 차이](./THEORY.md#2-관측-기록으로-확인하는-사실과-agent가-목표를-달성했는지-판단하는-평가는-어떻게-다른가요)
3. [Langfuse를 선택한 이유와 자동 수집·직접 계측 항목](./THEORY.md#3-langfuse-langsmith-arize-phoenix-같은-관측-도구-가운데-자신의-agent에-고른-도구와-이유를-적어주세요-자동-수집되는-항목과-직접-계측해야-하는-항목도-구분하세요)
4. [프롬프트 캐싱·결과 캐시·입력 및 도구 결과 축소·모델 라우팅의 효과 조건과 한계](./THEORY.md#4-비용-최적화-방법은-어떤-조건에서-효과가-있고-어떤-한계가-있나요)

## 2. 관측 연결과 비용 최적화

### Agent 목적

- **청약 일정과 기관 반응 확인**

  - 한국투자증권(KIS) API에서 지정한 기간의 일반청약 일정을 조회하고, 질문 조건에 맞는 종목을 선택.
  - 해당 종목의 DART 공시에서 수요예측 경쟁률과 의무보유확약 수량 비중을 확인하고, 답변에 근거 쪽수를 표시.

- **후속 질문 처리**

  - “그 종목의 확정 공모가는 얼마야?”라는 질문에는 직전 대화의 종목과 검증된 공시 근거를 활용.
  - 대화 이력이 없어 종목을 특정할 수 없으면 종목명을 되물음.

### 측정 기준과 허용 범위

- **품질 — 요청 4건 모두 목표 달성**

  - 첫 질문은 종목·마감일을 KIS 일정과 대조하고, 경쟁률·확약 비중을 공시 원문과 대조. 후속 질문은 같은 종목의 확정 공모가를 답했는지, 신규 사용자에게는 종목명을 되물었는지 확인.
  - **허용 범위** — 4건 중 4건 달성. 근거 누락이나 잘못된 종목 선택으로 비용이 줄어든 경우는 실패로 판정.

- **비용 — 같은 요청 4건의 합산 추정액 감소**

  - 모델 입력·출력, 캐시 읽기·쓰기, 검색어 임베딩 비용을 합산. 추가 검색과 재시도로 발생한 호출도 포함.
  - **허용 범위** — 품질을 유지하면서 기준선보다 총비용 감소. 캐시가 적중해도 공시를 다시 검색하면 요청 전체 비용이 늘 수 있어 합계로 판정.

- **속도 — 전체 응답 시간과 첫 질문 대기 시간 유지**

  - 각 요청의 시작부터 답변까지 걸린 시간을 측정. 4건 합계와 새 세션 A·B의 첫 질문 시간을 각각 비교.
  - **허용 범위** — 4건 합계와 두 첫 질문이 각각 기준선 이내. 빠른 후속 답변이 첫 질문의 지연을 가리지 않도록 개별 시간도 확인.

### 선택한 관측 도구와 계측 범위

- **Langfuse 선택 이유**

  - 기존 OpenAI Agents SDK 하네스에 OpenTelemetry로 연결하기 편리해 선택.
  - 질문 한 건을 Trace 하나로 기록하고, 같은 대화의 첫 질문과 후속 질문은 같은 Session으로 묶어 확인.

- **API 응답에서 수집한 값**

  - 모델 입력·출력 토큰, 캐시 읽기·쓰기 토큰, 검색어 임베딩 토큰을 응답 사용량에서 수집.
  - 처리 등급 비교 실험에서는 모델이 실제로 응답한 Standard·Flex 등급도 기록.

- **하네스에서 직접 계측한 값**

  - 모델 호출과 도구 실행의 횟수·소요 시간을 기록. 공시 검색은 임베딩 API 호출과 로컬 Chroma 조회를 나눠 측정.
  - KIS API 오류, 재시도, 도구 한도 차단과 종료 이유를 기록. 호출별 사용량에 단가를 적용해 추정 비용을 계산.

### 적용한 비용 최적화 방법과 코드 위치

- **명시적 프롬프트 캐싱 실험**

  - `--stage prompt-caching`에서 이전 분석과 검증된 공시 근거를 현재 질문 앞에 배치하고, 재사용할 입력의 끝에 캐시 경계를 지정. [캐시 경계 지정](./ipo-agent/main.py#L125) · [캐싱 모드 설정](./ipo-agent/main.py#L149)
  - 후속 질문에서는 2,329토큰이 캐시에 적중. 다만 공시를 다시 검색한 런에서는 모델 호출도 늘어, 4건 합산 비용이 기준선보다 **1차 1.56%, 2차 6.27% 증가**. 최종 구성에서는 모델 기본 캐싱을 사용.

- **도구 선택과 답변 작성의 처리 등급 비교**

  - 같은 `gpt-6-luna` 모델에서 도구 선택·인자 작성에는 Flex, 답변 작성에는 Standard를 적용해 비교. 기간과 청약 조회 의도가 명확한 새 요청에서 도구 호출을 필수로 지정. [조회 필요 여부 판정](./ipo-agent/main.py#L40) · [Flex 실험 당시 설정](https://github.com/DChanHong/ai-agent-repo2/blob/e99a04ff4577ff6038f634c4eefbbe9ac69c7c80/week-07/DChanHong/ipo-agent/main.py#L20)
  - Flex 구성에서는 첫 질문이 기준선보다 A에서 **10.99초**, B에서 **6.09초** 더 소요. 최종 구성에서는 도구 선택과 답변 작성에 모두 Standard를 적용. [최종 처리 등급 설정](./ipo-agent/main.py#L20)

- **공모가 표를 함께 반환해 공시 재조회 감소**

  - 공모가나 희망밴드를 찾는 검색에서는 기존 임베딩 인덱스에서 같은 공시 접수번호의 **희망밴드·확정 공모가 표**를 함께 반환. 금액이 같은 중복 표는 한 번만 포함. [가격표 추출](./ipo-agent/tools/filing_index.py#L114) · [검색 결과에 표 반영](./ipo-agent/tools/filing_index.py#L197)
  - 첫 질문에서 공모가 근거까지 확보한 덕분에, A의 후속 질문은 기존 Memory에 저장된 같은 공시의 인용을 재사용. 공시 재조회 **1회 → 0회**, 모델 호출 **2회 → 1회**. [저장 근거 검증](./ipo-agent/runtime/memory.py#L73)

- **답변 길이 조정과 수치 단위 검증**

  - 답변 작성 단계에 `verbosity="low"`를 적용해 간결한 출력을 요청. [응답 길이 설정](./ipo-agent/main.py#L68)
  - 수요예측 표의 참여 신청 수는 **건**으로 표시하고, 고유 기관 수를 확인한 경우에만 **곳**으로 표시하도록 지시문을 보완. [수요예측 단위 지시문](./ipo-agent/main.py#L77)

## 3. 설치·실행 방법과 환경변수

### 설치

Python 3.13과 `uv`를 사용합니다. 저장소 루트에서 실행합니다.

```bash
cd week-07/DChanHong/ipo-agent
uv sync --frozen
```

공시 검색에는 기존 Chroma 인덱스를 사용합니다. 이 폴더의 `.cache/chroma/`에 인덱스를 두고, 기준선도 같은 인덱스를 사용하도록 처음 한 번 연결합니다. 인덱스가 없다면 5주차 안내에 따라 생성합니다. [공시 PDF 인덱스 생성 방법](https://github.com/DChanHong/ai-agent-repo2/blob/b4b78822f88577f7c252e4a7c5692e75db49b220/week-05/DChanHong/README.md#설치-및-실행)

```bash
mkdir -p ../baseline/.cache
test -e ../baseline/.cache/chroma || ln -s ../../ipo-agent/.cache/chroma ../baseline/.cache/chroma
```

### 환경변수

처음 설정할 때는 `ipo-agent/.env.example`을 같은 폴더의 `.env`로 복사하고 값을 입력합니다. 기준선과 최종 구성은 같은 파일을 사용합니다. [환경변수 예시 파일](./ipo-agent/.env.example)

| 환경변수 이름 | 용도 |
|---|---|
| `OPENAI_API_KEY` | OpenAI 모델 호출과 공시 검색어 임베딩 생성 |
| `KIS_APP_KEY` | 한국투자증권 실전 API 인증에 사용하는 앱 키 |
| `KIS_APP_SECRET` | 한국투자증권 실전 API 인증에 사용하는 앱 시크릿 |
| `LANGFUSE_PUBLIC_KEY` | Trace를 전송할 Langfuse 프로젝트의 공개 키 |
| `LANGFUSE_SECRET_KEY` | Langfuse 프로젝트의 Trace 전송 인증용 비밀 키 |
| `LANGFUSE_BASE_URL` | Langfuse 프로젝트가 있는 서버의 기본 URL |

### 실행

같은 질문으로 기준선과 최종 Standard 구성을 각각 실행합니다.

```bash
question='2026년 11월 2~6일 일반청약 중 가장 먼저 마감하는 공모주 하나를 골라줘. 그 종목의 기관 반응은 어땠어?'

# 개선 전
uv run --frozen --env-file .env python ../baseline/main.py "$question" \
  --stage baseline --comparison-id demo --scenario normal \
  --user-id demo-a --langfuse --session-id demo-baseline-a

# 개선 후
uv run --frozen --env-file .env python main.py "$question" \
  --stage model-cost --comparison-id demo --scenario normal \
  --user-id demo-a --langfuse --session-id demo-standard-a
```

- **결과 위치** — `week-07/DChanHong/output/demo/` 아래 `baseline/`과 `model-cost/`에 각각 저장.
- **후속 질문** — 각 구성에서 같은 사용자·세션 ID를 유지하고 `--scenario follow-up`으로 실행. 빈 대화 상태에서 새 비교를 시작할 때는 새 사용자·세션 ID를 사용. [비교에 사용한 질문과 실행 순서](./results.md#비교-1회차--베이스라인)
