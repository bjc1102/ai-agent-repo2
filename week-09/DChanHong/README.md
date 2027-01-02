# 9주차 · LLM Architecture와 GPU 기초

**[1·2절 이론 정리 보기 (THEORY.md)](./THEORY.md)**

## 3.1 Transformer Explainer로 생성 흐름 관찰

[Transformer Explainer](https://poloclub.github.io/transformer-explainer/)에서 GPT-2 Small에 아래 문장을 입력하고, `South` 다음에 어떤 토큰이 이어지는지 관찰했습니다.

> Lotte World Tower is a supertall skyscraper in South

### 입력 문장의 토큰화

공백으로 구분한 **9개 단어가 12개 토큰**으로 나뉘었습니다. 아래에서 `␠`는 토큰에 포함된 앞쪽 공백 한 칸을 나타냅니다.

`L` `otte` `␠World` `␠Tower` `␠is` `␠a` `␠super` `tall` `␠skysc` `raper` `␠in` `␠South`

`supertall`은 `super`와 `tall`로 나뉘었지만, `skyscraper`는 `skysc`와 `raper`로 나뉘었습니다. 두 단어를 비교해 보니 토큰의 경계가 항상 단어의 의미 단위와 일치하지는 않았습니다.

### Tower가 참고한 토큰과 Causal Mask

첫 번째 Transformer 블록의 첫 번째 Attention 헤드에서 네 번째 토큰인 `Tower`를 선택했습니다. Softmax 행렬에서 `Tower`에 해당하는 행(Query)을 따라가며 각 열(Key)의 가중치를 확인했습니다.

| 참고 대상 | `L` | `otte` | `World` | `Tower` | `is`부터 `South`까지 |
|---|---:|---:|---:|---:|---:|
| Attention 가중치 | 0.53 | 0.32 | 0.08 | 0.07 | 모두 0 |

이 헤드에서 `Tower`가 가장 많이 참고한 토큰은 `L`이었습니다. `Lotte`를 구성하는 두 토큰 `L`과 `otte`의 가중치를 합하면 **약 85%**입니다.

아래 화면에서 `Tower` 뒤의 8개 토큰은 가운데 **Scaling · Mask** 단계부터 회색으로 가려집니다. Causal Mask가 적용되어 `Tower` 위치에서는 자신과 앞의 세 토큰만 참고할 수 있습니다.

![첫 번째 Attention 헤드에서 Tower 행과 L 열이 만나는 셀의 가중치 0.53과 뒤쪽 토큰의 마스킹](./images/attention-tower.webp)

### 다음 토큰 후보와 Temperature에 따른 확률 변화

같은 문장에서 **Top-k를 5로 고정**하고 Temperature만 바꿨습니다. 각 설정에서 다섯 후보 중 확률이 가장 높은 세 개를 기록했습니다. 기준값인 0.8에서는 `Korea`가 선택되어 문장이 `South Korea`로 이어졌습니다.

| Temperature | 1위 · `Korea` | 2위 · `Africa` | 3위 · `Carolina` |
|---:|---:|---:|---:|
| 0.2 | 85.78% | 12.34% | 1.69% |
| **0.8** | **42.69%** | **26.29%** | **16.00%** |
| 2.0 | 28.62% | 23.57% | 19.33% |

![Temperature 0.8, Top-k 5에서 South 다음 토큰으로 Korea가 선택된 화면과 상위 후보별 확률](./images/probabilities-t08.webp)

세 설정에서 **후보 순위는 같았지만 1위와 2위의 확률 차이는 달라졌습니다.** Temperature가 0.2일 때 `Korea`와 `Africa`의 격차는 73.44%p였고, 2.0에서는 5.05%p로 좁아졌습니다. Temperature가 낮을수록 1위에 확률이 집중됐고, 높을수록 다른 후보도 선택될 가능성이 커졌습니다.

## 3.2 Qwen3-4B의 모델 구성과 VRAM 어림

로컬에서 코딩에 활용할 모델을 찾으면서 [Qwen/Qwen3-4B](https://huggingface.co/Qwen/Qwen3-4B)를 골랐습니다. 모델 카드 오른쪽에서 파라미터 수가 약 **40억 개(4B)**이고 가중치의 자료형이 **BF16**인 것을 확인했습니다.

![Qwen3-4B 모델 카드의 Model size 4B params와 Tensor type BF16](./images/qwen3-4b-model-card.webp)

### `config.json`으로 따라가 본 토큰 생성 과정

[설정 파일](https://huggingface.co/Qwen/Qwen3-4B/blob/main/config.json)에서 [LLM 기초 이론](./THEORY.md#1-llm-architecture)과 연결되는 7개 항목을 먼저 정리했습니다.

| 설정 항목 | 확인값 | 토큰을 생성할 때의 역할 |
|---|---:|---|
| `vocab_size` | `151936` | 토큰 ID를 위한 자리가 151,936개입니다. 출력층은 각 ID가 다음에 올 점수를 계산합니다. |
| `hidden_size` | `2560` | 토큰 하나를 숫자 2,560개로 표현해 다음 블록에 전달합니다. |
| `num_hidden_layers` | `36` | 토큰의 표현이 Transformer 블록 36개를 차례로 거치며 문맥을 반영합니다. |
| `num_attention_heads` | `32` | 블록마다 32개 헤드가 각자 어떤 토큰을 얼마나 참고할지 계산합니다. |
| `max_position_embeddings` | `40960` | 입력과 출력을 합쳐 40,960개 토큰까지 위치를 구분하도록 설정했습니다. |
| `eos_token_id` | `151645` | 생성 중 이 ID의 토큰이 나오면 답변을 끝낼 수 있습니다. |
| `torch_dtype` | `bfloat16` | 저장된 가중치의 기본 자료형입니다. 가중치 하나가 2바이트를 차지합니다. |

모델 카드에는 기본 문맥 길이가 32,768토큰으로 적혀 있습니다. [긴 입력에 관한 설명](https://huggingface.co/Qwen/Qwen3-4B#processing-long-texts)에 따르면 설정값 40,960은 일반적인 입력 8,192토큰과 출력 32,768토큰을 합쳐 잡은 값입니다.

![Qwen3-4B의 config.json에서 확인한 26개 설정 항목과 값](./images/qwen3-4b-config.webp)

<details>
<summary>나머지 19개 설정과 역할 보기</summary>

| 설정 항목 | 확인값 | 의미 |
|---|---|---|
| `architectures` | `["Qwen3ForCausalLM"]` | 지금까지의 토큰을 바탕으로 다음 토큰을 예측하는 모델 클래스입니다. |
| `attention_bias` | `false` | Attention에서 Q, K, V와 출력을 만들 때 별도의 편향값을 더하지 않습니다. |
| `attention_dropout` | `0.0` | 학습 중 Attention 가중치를 무작위로 0으로 만드는 비율이 0%입니다. |
| `bos_token_id` | `151643` | 모델 설정에서 시퀀스 시작용으로 지정한 특수 토큰 ID입니다. |
| `head_dim` | `128` | 헤드 하나가 토큰마다 사용하는 Q, K, V 벡터의 차원입니다. |
| `hidden_act` | `silu` | 피드포워드 신경망에서 입력값의 크기에 따라 신호를 조절하는 활성화 함수입니다. |
| `initializer_range` | `0.02` | 가중치를 새로 초기화할 때 쓰는 분포의 표준편차입니다. |
| `intermediate_size` | `9728` | 피드포워드 신경망에서 2,560차원 표현을 9,728차원으로 넓혀 계산한 뒤 다시 줄입니다. |
| `max_window_layers` | `36` | 전체 Attention을 적용할 앞쪽 블록 수입니다. 이 모델은 36개 블록 모두 전체 Attention을 씁니다. |
| `model_type` | `qwen3` | Transformers가 Qwen3 계열의 설정을 불러올 때 쓰는 이름입니다. |
| `num_key_value_heads` | `8` | Query 헤드 32개가 4개씩 한 묶음으로 Key와 Value를 공유해 KV 캐시를 줄입니다. |
| `rms_norm_eps` | `1e-06` | RMSNorm에서 0으로 나누는 문제를 막기 위해 더하는 작은 값입니다. |
| `rope_scaling` | `null` | 긴 문맥을 위한 별도의 RoPE 확장 설정이 없습니다. |
| `rope_theta` | `1000000` | 토큰 위치를 반영할 때 RoPE가 벡터의 각 부분을 얼마나 빠르게 회전시킬지 정하는 기준값입니다. |
| `sliding_window` | `null` | 최근 몇 개의 토큰까지 참고할지 정하는 창 크기가 지정되지 않았습니다. |
| `tie_word_embeddings` | `true` | 입력 토큰의 임베딩을 찾을 때와 출력 후보의 점수를 계산할 때 같은 가중치 표를 씁니다. |
| `transformers_version` | `4.51.0` | 설정 파일을 저장할 때 기록된 Transformers 라이브러리 버전입니다. |
| `use_cache` | `true` | 이전 토큰의 Key와 Value를 저장해 다음 토큰을 생성할 때 재사용합니다. |
| `use_sliding_window` | `false` | Attention이 참고할 수 있는 이전 토큰을 최근 일정 구간으로 제한하지 않습니다. |

각 설정의 의미는 [Transformers의 Qwen3 문서](https://huggingface.co/docs/transformers/v5.3.0/en/model_doc/qwen3)를 참고했습니다.

</details>

### 가중치만 올렸을 때의 VRAM

모델 카드의 4B를 40억 개로 두고 **파라미터 수 × 가중치 하나당 바이트 수**로 계산했습니다. [Hugging Face Model Memory Calculator](https://huggingface.co/spaces/hf-accelerate/model-memory-usage)에 같은 모델을 입력하고, 전체 가중치 크기에 해당하는 **Total Size** 열과 비교했습니다.

| 자료형 | 직접 계산 | GiB로 환산 | 계산기 Total Size | 계산기 값에 20% 여유를 둔 예시 |
|---|---:|---:|---:|---:|
| FP32 | 40억 × 4바이트 = 16 GB | 14.90 GiB | 14.98 GiB | 17.98 GiB |
| FP16 / BF16 | 40억 × 2바이트 = 8 GB | 7.45 GiB | 7.49 GiB | 8.99 GiB |
| INT8 | 40억 × 1바이트 = 4 GB | 3.73 GiB | 3.75 GiB | 4.50 GiB |
| INT4 | 40억 × 0.5바이트 = 2 GB | 1.86 GiB | 1.87 GiB | 2.24 GiB |

![Hugging Face 계산기에서 확인한 Qwen3-4B의 자료형별 Total Size](./images/qwen3-4b-memory-calculator.webp)

직접 계산한 BF16의 **8 GB**와 화면의 **7.49 GB**가 달라 보여서 단위를 맞춰 봤습니다. 직접 계산에서는 1 GB를 10억 바이트로 잡았습니다. 계산기는 화면에 GB라고 표시하지만 [바이트 수를 1,024씩 세 번 나눕니다](https://github.com/huggingface/accelerate/blob/main/src/accelerate/utils/other.py). 이 기준으로 8 GB는 **7.45 GiB**입니다.

남은 차이는 모델 카드에 반올림해 표시된 40억 개로 계산했기 때문입니다. [BF16 가중치 인덱스](https://huggingface.co/Qwen/Qwen3-4B/blob/main/model.safetensors.index.json)에 기록된 8,044,936,192바이트를 환산하면 계산기와 같은 **7.49 GiB**가 됩니다.

### 단일 GPU에서 실행할 수 있을까?

해당 자료형을 지원하는 GPU에서 한 번에 요청 하나를 처리하고, 입력과 답변을 합쳐 4,096토큰을 사용하는 경우를 가정했습니다. 아래는 메모리 용량을 기준으로 추정한 결과입니다.

| 자료형 | 16GB GPU | 24GB GPU | 80GB GPU |
|---|---|---|---|
| FP32 | 여유 부족 | 가능 | 가능 |
| FP16 / BF16 | 가능 | 가능 | 가능 |
| INT8 | 가능 | 가능 | 가능 |
| INT4 | 가능 | 가능 | 가능 |

- **16GB**에서는 FP32 가중치만으로 메모리가 거의 차지만, BF16으로 바꾸면 가중치 크기가 절반으로 줄어듭니다.
- **24GB와 80GB**에서는 네 자료형 모두 실행할 여유가 있습니다. 24GB에서 FP32를 쓰면 긴 문맥을 처리할 때 여유가 줄어듭니다.
- 가중치 외에도 이전 토큰의 **KV 캐시, 중간 계산값, GPU 연산용 작업 공간**이 필요합니다. 위에서 더한 20%는 여유 공간을 가늠하기 위한 예시입니다.
- 예를 들어 KV 캐시를 BF16으로 저장하면 토큰당 `36개 층 × 8개 KV 헤드 × 128차원 × 2(K와 V) × 2바이트`가 필요합니다. 캐시만 4,096토큰에서 **576 MiB**, 32,768토큰에서 **4.5 GiB**로 늘어납니다.

### 궁금한 점

**정밀도를 낮추면 파라미터 수도 줄어들까?** 같은 모델을 양자화하면 파라미터 수는 그대로이고 숫자 하나를 저장하는 데 필요한 비트 수가 줄어듭니다. 위 계산에서 BF16과 INT4 모두 40억 개를 곱했지만, 가중치 용량은 8 GB에서 2 GB로 줄었습니다. 실제 양자화 모델은 값을 복원하는 데 쓰는 배율 등도 저장하므로 이론값보다 더 많은 공간이 필요할 수 있습니다.
