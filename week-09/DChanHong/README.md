# 9주차 · LLM Architecture와 GPU 기초

이론정리 : [THEORY.md](./THEORY.md)

## 3.1 Transformer Explainer로 생성 흐름 관찰

GPT-2 Small이 `South` 다음에 어떤 토큰을 예측하는지 확인하기 위해 아래 문장을 입력했습니다.

> Lotte World Tower is a supertall skyscraper in South

### 입력 문장의 토큰화

입력 문장을 공백으로 나누면 **9개 단어**, GPT-2 Small의 토크나이저로 나누면 **12개 토큰**이 됩니다.

`L` `otte` `␠World` `␠Tower` `␠is` `␠a` `␠super` `tall` `␠skysc` `raper` `␠in` `␠South`

`␠`는 토큰 앞에 포함된 공백 한 칸을 나타냅니다.

→ **단어보다 토큰이 3개 더 많은 이유는 무엇일까?** `Lotte`, `supertall`, `skyscraper`가 각각 두 토큰으로 나뉘었기 때문입니다.

Ex) `supertall`은 `super`와 `tall`로, `skyscraper`는 `skysc`와 `raper`로 나뉘었습니다. 두 단어를 비교해 보니 토큰의 경계가 단어의 의미 단위와 항상 일치하지는 않았습니다.

### Tower가 참고한 토큰과 Causal Mask

첫 번째 Transformer 블록의 첫 번째 Attention 헤드에서 네 번째 토큰인 `Tower`를 선택했습니다. Softmax 행렬에서 `Tower`에 해당하는 행(Query)을 따라가며 각 열(Key)의 가중치를 확인했습니다.

| 참고 대상 | `L` | `otte` | `World` | `Tower` | `is`부터 `South`까지 |
|---|---:|---:|---:|---:|---:|
| Attention 가중치 | 0.53 | 0.32 | 0.08 | 0.07 | 모두 0 |

이 헤드에서 `Tower`가 가장 많이 참고한 토큰은 `L`이었습니다. `Lotte`를 구성하는 두 토큰 `L`과 `otte`의 가중치를 합하면 <strong>약 85%</strong>입니다.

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

로컬에서 코딩에 활용할 모델을 찾으면서 Qwen/Qwen3-4B를 골랐습니다.

모델 카드 : [Qwen/Qwen3-4B](https://huggingface.co/Qwen/Qwen3-4B)

- 파라미터 수 : 약 **40억 개**(4B)
- 가중치 자료형 : **BF16**

![Qwen3-4B 모델 카드의 Model size 4B params와 Tensor type BF16](./images/qwen3-4b-model-card.webp)

### `config.json`으로 따라가 본 토큰 생성 과정

주요 항목 7개를 먼저 정리했습니다.

설정 파일 : [config.json](https://huggingface.co/Qwen/Qwen3-4B/blob/main/config.json)

| 설정 항목 | 확인값 | 토큰을 생성할 때의 역할 |
|---|---:|---|
| `vocab_size` | `151936` | 다음 토큰 후보는 151,936개이며, 출력층에서 각 후보의 점수를 계산. |
| `hidden_size` | `2560` | 토큰 하나를 숫자 2,560개로 이루어진 벡터로 표현해 다음 블록에 전달. |
| `num_hidden_layers` | `36` | Transformer 블록 36개를 차례로 거치며 각 토큰의 벡터에 문맥을 반영. |
| `num_attention_heads` | `32` | 블록마다 32개의 헤드가 각자 어떤 토큰을 얼마나 참고할지 계산. |
| `max_position_embeddings` | `40960` | 입력과 출력을 합쳐 최대 40,960개 토큰의 위치를 구분. |
| `eos_token_id` | `151645` | 종료 토큰의 ID는 151645이며, 이 토큰이 나오면 답변 생성을 종료. |
| `torch_dtype` | `bfloat16` | 가중치의 기본 자료형은 BF16이고, 가중치 하나당 2바이트를 차지. |

모델 카드에는 기본 문맥 길이가 32,768토큰으로 적혀 있습니다. 설정값 40,960은 일반적인 입력 8,192토큰과 출력 32,768토큰을 합쳐 잡은 값입니다.

참고 : [긴 입력에 관한 설명](https://huggingface.co/Qwen/Qwen3-4B#processing-long-texts)

![Qwen3-4B의 config.json에서 확인한 26개 설정 항목과 값](./images/qwen3-4b-config.webp)

<details>
<summary>나머지 19개 설정과 역할 보기</summary>

| 설정 항목 | 확인값 | 역할 |
|---|---|---|
| `architectures` | `["Qwen3ForCausalLM"]` | 앞선 토큰을 바탕으로 다음 토큰을 예측하는 모델 클래스를 지정. |
| `attention_bias` | `false` | Attention에서 Q, K, V와 출력 벡터를 계산할 때 별도의 편향값을 생략. |
| `attention_dropout` | `0.0` | 학습 중 Attention 가중치를 무작위로 0으로 바꾸는 비율을 0%로 설정. |
| `bos_token_id` | `151643` | 토큰 시퀀스의 시작을 나타내는 특수 토큰 ID로 151643을 지정. |
| `head_dim` | `128` | 헤드 하나에서 Q, K, V를 각각 128차원 벡터로 표현. |
| `hidden_act` | `silu` | 피드포워드 신경망에서 입력값의 크기에 따라 신호를 조절하는 SiLU 함수를 사용. |
| `initializer_range` | `0.02` | 가중치를 초기화할 때 사용하는 분포의 표준편차를 0.02로 설정. |
| `intermediate_size` | `9728` | 피드포워드 신경망에서 토큰의 표현을 9,728차원으로 넓혀 계산한 뒤 다시 2,560차원으로 축소. |
| `max_window_layers` | `36` | 전체 Attention을 적용할 앞쪽 블록의 수이며, 이 모델은 36개 블록 모두에서 전체 Attention을 사용. |
| `model_type` | `qwen3` | Transformers가 모델 계열을 식별하고 알맞은 설정을 불러올 때 사용하는 이름. |
| `num_key_value_heads` | `8` | KV 헤드는 8개이며, Query 헤드 4개가 하나의 KV 헤드를 공유해 캐시 사용량을 절약. |
| `rms_norm_eps` | `1e-06` | RMSNorm에서 0으로 나누는 문제를 막기 위해 0.000001을 더해 계산. |
| `rope_scaling` | `null` | 긴 문맥을 처리하기 위한 별도의 RoPE 확장 설정 없이 기본 방식을 사용. |
| `rope_theta` | `1000000` | RoPE가 토큰 위치에 따라 벡터의 각 부분을 얼마나 빠르게 회전시킬지 정하는 기준값. |
| `sliding_window` | `null` | 최근 몇 개의 토큰까지 참고할지 정하는 창 크기이며, 이 모델에서는 별도 지정 없음. |
| `tie_word_embeddings` | `true` | 입력 토큰의 임베딩을 조회할 때와 출력 후보의 점수를 계산할 때 같은 가중치 표를 공유. |
| `transformers_version` | `4.51.0` | 설정 파일을 저장할 때 사용한 Transformers 라이브러리 버전을 기록. |
| `use_cache` | `true` | 이전 토큰의 Key와 Value를 저장해 다음 토큰을 생성할 때 재사용. |
| `use_sliding_window` | `false` | 슬라이딩 윈도우를 사용하지 않고 현재 토큰과 앞선 모든 토큰을 참고 대상으로 설정. |

참고 : [Transformers의 Qwen3 문서](https://huggingface.co/docs/transformers/v5.3.0/en/model_doc/qwen3)

</details>

### 가중치만 올렸을 때의 VRAM

- 계산 기준 : Qwen3-4B의 파라미터 약 **40억 개**
- 계산식 : **파라미터 수 × 가중치 하나당 바이트 수**
- 비교 결과 : GiB로 환산한 직접 계산값과 Hugging Face 계산기의 `Total Size` 간 차이는 최대 **약 0.08 GiB**

| 자료형 | 직접 계산 | GiB로 환산 | 계산기 `Total Size` |
|---|---:|---:|---:|
| FP32 | 40억 × 4바이트 = 16 GB | 14.90 GiB | 14.98 GiB |
| FP16 / BF16 | 40억 × 2바이트 = 8 GB | 7.45 GiB | 7.49 GiB |
| INT8 | 40억 × 1바이트 = 4 GB | 3.73 GiB | 3.75 GiB |
| INT4 | 40억 × 0.5바이트 = 2 GB | 1.86 GiB | 1.87 GiB |

→ **BF16 가중치가 계산기에는 왜 8 GB가 아닌 7.49 GB로 표시될까?** 직접 계산에서는 1 GB를 10억 바이트로 잡았습니다. 계산기는 화면에 GB라고 표시하지만 실제로는 1 GiB(1,024³바이트)를 기준으로 계산합니다.

Ex) 파라미터 수를 40억 개로 반올림해 계산한 8 GB는 **7.45 GiB**이며, 실제 BF16 가중치 크기인 8,044,936,192바이트를 환산하면 계산기와 같은 **7.49 GiB**가 됩니다.

계산기 : [Hugging Face Model Memory Calculator](https://huggingface.co/spaces/hf-accelerate/model-memory-usage)

![Hugging Face 계산기에서 확인한 Qwen3-4B의 자료형별 Total Size](./images/qwen3-4b-memory-calculator.webp)

참고 : [계산기 단위 변환 코드](https://github.com/huggingface/accelerate/blob/main/src/accelerate/utils/other.py) · [Qwen3-4B 가중치 인덱스](https://huggingface.co/Qwen/Qwen3-4B/blob/main/model.safetensors.index.json)

### 단일 GPU에서 실행할 수 있을까?

해당 자료형을 지원하는 GPU에서 요청 한 건(입력과 답변을 합쳐 4,096토큰)을 처리한다고 가정하고, VRAM 용량을 기준으로 실행 가능 여부를 추정했습니다.

| 자료형 | 16GB GPU | 24GB GPU | 80GB GPU |
|---|---|---|---|
| FP32 | 여유 부족 | 가능 | 가능 |
| FP16 / BF16 | 가능 | 가능 | 가능 |
| INT8 | 가능 | 가능 | 가능 |
| INT4 | 가능 | 가능 | 가능 |

→ **16GB GPU에서 FP32로 실행하기 어려운 이유는 무엇일까?** 가중치만 약 16GB를 차지해 KV 캐시와 중간 계산값을 저장할 공간이 부족하기 때문입니다.

Ex) Qwen3-4B의 KV 캐시를 BF16으로 저장하면 문맥이 4,096토큰에서 32,768토큰으로 길어질 때 캐시 용량도 **576 MiB에서 4.5 GiB**로 늘어납니다.
