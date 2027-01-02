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
