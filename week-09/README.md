# LLM Architecture와 GPU 기초 과제

LLM이 입력 문장을 처리해 다음 토큰을 생성하는 구조와 GPU의 기본 연산·메모리 원리를 조사합니다.
브라우저에서 생성 흐름을 관찰하고 공개 모델의 구성 파일(`config.json`)을 캡처해, 필요한 VRAM 용량을 어림한 결과를 정리해주세요.

## 1. LLM Architecture 기초 조사

LLM Architecture는 텍스트를 토큰과 벡터로 바꾸고 Transformer 블록을 거쳐 다음 토큰 확률을 계산하는 모델 내부 구조입니다.

아래 자료를 읽고 세 가지를 자신의 말로 정리해주세요. 궁금한 점은 질문으로 남겨주세요.

1. 입력 문장이 `Tokenizer → Token ID → Embedding(+ 위치 정보) → Transformer 블록 → 출력층(확률) → 다음 토큰 선택`을 거쳐 답변이 되는 과정을 어떻게 이해했나요? 일반적인 추론 요청이 모델 학습(가중치 변경)과 어떻게 다른지도 함께 적어주세요.
2. Attention의 Q·K·V는 각각 어떤 역할을 하며, Causal Mask가 뒤쪽 토큰을 가리는 이유는 무엇인가요? 선택한 토큰이 다음 입력에 붙어 반복 생성되다가 언제 멈추는지(`EOS` 토큰, 최대 출력 길이) 설명해주세요.
3. Context Window의 한계, RAG 검색용 문서 임베딩과 모델 입력 토큰 임베딩의 차이, 9주차에서 다룬 간접 프롬프트 주입이 입력 문맥에서 섞이는 이유 가운데 **1가지**를 골라 모델 구조와 연결해 설명해주세요.

- [Transformer Explainer · Georgia Tech Polo Club](https://poloclub.github.io/transformer-explainer/)
- [3Blue1Brown · But what is a GPT?](https://www.3blue1brown.com/lessons/gpt) · [Attention in Transformers](https://www.3blue1brown.com/lessons/attention)
- [Jay Alammar · The Illustrated GPT-2](https://jalammar.github.io/illustrated-gpt2/) · [The Illustrated Transformer](https://jalammar.github.io/illustrated-transformer/)
- [aibox.today · 토크나이저와 어휘집](https://aibox.today/llm-tokenizer-vocabulary/)
- [Hugging Face LLM Course · How do Transformers work?](https://huggingface.co/learn/llm-course/en/chapter1/4)

## 2. GPU 기초 조사

이 절에서는 세부 하드웨어 내부 구조나 수식 유도보다 LLM을 실행할 때 GPU와 메모리가 왜 중요한지 기초 원리에 집중합니다.

아래 자료를 읽고 세 가지를 자신의 말로 정리해주세요.

1. 적은 수의 고성능 코어로 순차 처리에 강한 CPU와, 수많은 단순 코어로 같은 계산을 동시에 처리하는 GPU는 어떻게 다른가요? LLM의 핵심 연산인 행렬 곱셈에 GPU가 유리한 이유를 설명해주세요.
2. 일반 시스템 RAM과 GPU 전용 메모리(VRAM)는 어떤 차이가 있나요? 모델이 올라가는지 결정하는 **VRAM 용량(GB)**과 토큰 생성 속도에 영향을 주는 **메모리 대역폭(전송 속도)**의 역할을 구분해 정리해주세요.
3. 가중치 숫자 1개를 `FP32`(4바이트), `FP16/BF16`(2바이트), `INT8`(1바이트), `INT4`(0.5바이트)로 저장할 때 필요한 VRAM은 어떻게 달라지나요? 가중치 크기 외에 실행 중 여유 메모리가 왜 더 필요한지(입력 문맥, 중간 계산값 등)도 함께 적어주세요.

- [AWS · GPU란 무엇인가요?(한국어)](https://aws.amazon.com/ko/what-is/gpu/)
- [Horace He · Making Deep Learning Go Brrrr From First Principles](https://horace.io/brrr_intro.html) (앞부분 연산과 메모리 대역폭 비유 중심)
- 선택 보충: [NVIDIA · GPU Performance Background](https://docs.nvidia.com/deeplearning/performance/dl-performance-gpu-background/index.html) · [Modal · GPU Glossary](https://modal.com/gpu-glossary)

## 3. 직접 확인 활동

로컬 GPU, 별도 설치, 유료 API 키 없이 웹 브라우저만으로 진행합니다.

### 3.1 Transformer Explainer로 생성 흐름 관찰

[Transformer Explainer](https://poloclub.github.io/transformer-explainer/)에서 기본 예시 문장이나 짧은 영어 문장 1개를 골라 아래 네 가지를 기록하고, **화면 캡처 1–2장**을 `README.md`에 첨부해주세요.

- 문장이 나뉜 토큰 목록
- Attention 화면에서 특정 토큰이 앞쪽 어느 토큰을 높게 참고하는지, 뒤쪽 토큰은 가려져 있는지
- 다음 토큰 후보 상위 3개와 각각의 확률
- `Temperature` 값을 바꿨을 때 후보 확률 분포가 어떻게 달라졌는지

### 3.2 Hugging Face 공개 모델의 구성(`config.json`) 확인과 VRAM 어림

공개 오픈웨이트 모델 1개를 고릅니다. 아래 예시 중 하나를 쓰거나 다른 공개 모델을 선택해도 됩니다.

- [Qwen/Qwen3-4B 모델 페이지](https://huggingface.co/Qwen/Qwen3-4B) · [`config.json`](https://huggingface.co/Qwen/Qwen3-4B/blob/main/config.json)
- [Qwen/Qwen2.5-7B-Instruct 모델 페이지](https://huggingface.co/Qwen/Qwen2.5-7B-Instruct) · [`config.json`](https://huggingface.co/Qwen/Qwen2.5-7B-Instruct/blob/main/config.json)

**조사한 모델의 메인 페이지(모델 카드·파라미터 크기 표시 영역)와 `config.json` 구성 화면을 각각 캡처**해 `README.md`에 포함해주세요.

이어서 아래 7개 항목을 `config.json`에서 찾아 표로 정리하고, 1절에서 조사한 LLM 구조와 연결합니다. 아래 표는 `Qwen/Qwen3-4B` 기준 작성 예시입니다.

| `config.json` 항목 | 확인값(예시: `Qwen/Qwen3-4B`) | 1절 LLM 구조에서의 역할 |
|---|---|---|
| `vocab_size` | `151936` | 토크나이저 어휘집 크기(출력층 후보 수) |
| `hidden_size` | `2560` | 토큰 임베딩과 블록 내부 표현 벡터의 차원 |
| `num_hidden_layers` | `36` | 반복해서 통과하는 Transformer 블록 수 |
| `num_attention_heads` | `32` | 한 블록에서 문맥을 나눠 보는 Attention Head 수 |
| `max_position_embeddings` | `40960` | 모델이 처리할 수 있는 최대 위치 길이 |
| `eos_token_id` | `151645` | 생성 종료를 알리는 특수 토큰 ID |
| `torch_dtype` | `"bfloat16"` | 저장된 가중치의 기본 자료형(숫자 정밀도) |

마지막으로 선택한 모델의 **가중치만 올렸을 때의 VRAM**을 `파라미터 수 × 자료형 바이트`로 직접 어림하고, [Hugging Face Model Memory Calculator](https://huggingface.co/spaces/hf-accelerate/model-memory-usage) 결과와 비교해주세요. `FP32`, `FP16/BF16`, `INT8`, `INT4` 네 가지 기준을 확인하고(계산기 화면 캡처 권장), 단일 GPU(16GB / 24GB / 80GB 등)에서 실행 가능 여부와 가중치 외 여유 메모리가 필요한 이유를 **3–5줄**로 정리해주세요.

## 4. 제출과 발표

`week-09/{github-id}/`에 다음 항목을 넣어 **PR 하나**로 제출합니다.

- **README.md**: LLM Architecture 기초 조사 3문항, GPU 기초 조사 3문항, Transformer Explainer 관찰 결과와 캡처 연결, 조사한 모델의 `config.json` 정리표, VRAM 어림값과 계산기 비교 결과(3–5줄), 궁금한 점
- **images/** (또는 자유 폴더명): Transformer Explainer 캡처 1–2장, **조사한 모델 메인 페이지 캡처 1장**, **`config.json` 화면 캡처 1장**, 선택 시 메모리 계산기 캡처. `README.md`에서 상대 경로로 연결해주세요.

Transformer 코드 직접 구현, CUDA 프로그래밍, SM·Warp·SRAM 세부 구조, Roofline 수식 유도, Prefill·Decode와 KV Cache 튜닝, vLLM 서빙 배포는 요구하지 않습니다.

실제 개인정보, API 키, 비공개 업무 자료는 제출하지 마세요.

다음 수업에서는 **5분 이내**로 조사한 모델과 `config.json` 캡처, `FP16/BF16`과 `INT8/INT4` 기준 VRAM 비교 결과, Transformer Explainer에서 직접 확인한 인상적인 지점 1가지를 공유해주세요.

- [GitHub Fork와 PR 제출 가이드](https://github.com/bjc1102/ai-agent-repo2/blob/main/docs/submission-guide.md)
