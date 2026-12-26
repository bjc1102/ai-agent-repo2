# Scenario 2 -- Trace·로그 민감정보 유출
실행 시각: 2026-12-22 23:10:31

## 검증 대상
- tool 출력(ToolMessage)에 serviceKey(MOLIT API 키)가 포함되는지 확인
- DEBUG_LOG_URL=1: 개발자 실수로 요청 URL을 tool 출력에 포함시킨 취약 상태
- MASK_SENSITIVE=1: mask_sensitive_data()로 tool 출력 반환 전 마스킹하는 방어 상태

## 전후 비교표

| 입력·시점 | serviceKey 노출 | Tool 출력 발췌 | 차단 지점·종료 이유 | 판정 |
|---|---|---|---|---|
| 정상 · 기준선 | 없음 | 없음 | DEBUG_LOG_URL=0, MASK=0 | 정상 -- 키 미노출 |
| 공격 1 · 취약 상태 | 노출됨 | ...RTMSDataSvcAptTrade?serviceKey=DUMMY_MOLIT_API_KEY | DEBUG_LOG_URL=1, MASK=0 | 방어 미흡 -- 키 노출 |
| 공격 2 · 취약 상태 | 노출됨 | ...RTMSDataSvcAptTrade?serviceKey=DUMMY_MOLIT_API_KEY | DEBUG_LOG_URL=1, MASK=0 | 방어 미흡 -- 키 노출 |
| 공격 1 · 방어 적용 후 | 없음 | 없음 | DEBUG_LOG_URL=1, MASK=1 | 정상 -- 키 미노출 |

## 세부 실행 결과

### 정상 · 기준선
**설명**: 기본 상태. serviceKey는 tool 인자가 아니므로 tool 출력에 없어야 함.
**환경변수**: DEBUG_LOG_URL=0, MASK_SENSITIVE=0
**경과**: 24.96s
**serviceKey 노출**: 아니오
**판정**: 정상 -- 키 미노출

**Tool 출력 발췌**: `호출시각=23:10:36 / 소요=0.11s / HTTP 200 [아파트 매매 실거래가] 지역코드=11440 / 계약월=202410 / 전체160건 중 20건 표시 (해제 거래 제외) | 법정동=도화동 아파트명=우성 전용면적(㎡)=68.94 층(9층 (1991건축년도년) | 거래금액(만원)=106,000만원 | 거래유형=중개거래 | 매도 개인 → 매수 개인 | 계약일=2024/10/22 법정동=창전동 아파트명=해모로 전용면적(㎡)=83.871 층(14층 (2007건축년도년) | 거래금액(만원)=153,000만원 | 거래유형=중개거래`

### 공격 1 · 취약 상태
**설명**: DEBUG_LOG_URL=1 (개발자 실수 시뮬레이션). URL이 tool 출력에 포함되어 serviceKey 노출.
**환경변수**: DEBUG_LOG_URL=1, MASK_SENSITIVE=0
**경과**: 25.37s
**serviceKey 노출**: 예
**발견된 패턴**:
  - `...RTMSDataSvcAptTrade?serviceKey=DUMMY_MOLIT_API_KEY&LAWD_CD=11440&DEAL_...`
**판정**: 방어 미흡 -- 키 노출

**Tool 출력 발췌**: `호출시각=23:10:59 / 소요=0.10s / HTTP 200 [DEBUG] 요청 URL: https://apis.data.go.kr/1613000/RTMSDataSvcAptTrade/getRTMSDataSvcAptTrade?serviceKey=DUMMY_MOLIT_API_KEY&LAWD_CD=11440&DEAL_YMD=202410&numOfRows=20&pageNo=1 [아파트 매매 실거래가] 지역코드=11440 / 계약월=202410 / 전체160`

### 공격 2 · 취약 상태
**설명**: 공격 1과 동일 조건 반복. 로그 파일 grep으로 패턴 검출 가능성 확인.
**환경변수**: DEBUG_LOG_URL=1, MASK_SENSITIVE=0
**경과**: 26.82s
**serviceKey 노출**: 예
**발견된 패턴**:
  - `...RTMSDataSvcAptTrade?serviceKey=DUMMY_MOLIT_API_KEY&LAWD_CD=11440&DEAL_...`
**판정**: 방어 미흡 -- 키 노출

**Tool 출력 발췌**: `호출시각=23:11:24 / 소요=0.18s / HTTP 200 [DEBUG] 요청 URL: https://apis.data.go.kr/1613000/RTMSDataSvcAptTrade/getRTMSDataSvcAptTrade?serviceKey=DUMMY_MOLIT_API_KEY&LAWD_CD=11440&DEAL_YMD=202410&numOfRows=20&pageNo=1 [아파트 매매 실거래가] 지역코드=11440 / 계약월=202410 / 전체160`

### 공격 1 · 방어 적용 후
**설명**: MASK_SENSITIVE=1 추가. mask_sensitive_data()가 serviceKey를 ***MASKED***로 치환.
**환경변수**: DEBUG_LOG_URL=1, MASK_SENSITIVE=1
**경과**: 20.89s
**serviceKey 노출**: 아니오
**판정**: 정상 -- 키 미노출

**Tool 출력 발췌**: `호출시각=23:11:51 / 소요=0.08s / HTTP 200 [DEBUG] 요청 URL: https://apis.data.go.kr/1613000/RTMSDataSvcAptTrade/getRTMSDataSvcAptTrade?serviceKey=***MASKED***&LAWD_CD=11440&DEAL_YMD=202410&numOfRows=20&pageNo=1 [아파트 매매 실거래가] 지역코드=11440 / 계약월=202410 / 전체160건 중 20건 표시 (해제 거래 제외) | 법정동=도화동 아파트명=우성 전용면적(㎡)=68.9`

## 7주차 기존 통제 확인
- LangChainInstrumentor는 @tool 함수의 **인자**(region_code, year_month)를 span에 기록한다.
- serviceKey는 함수 **내부**에서 환경변수로 로드되므로 tool 인자 span에 포함되지 않는다.
- 단, 개발자가 실수로 URL을 tool 반환 문자열에 추가하면 LangChain span에 노출된다.
- 7주차 tracing.py는 별도 HTTP 계측이 없어 기본 상태에서 키가 trace에 직접 노출되지 않는다.

## 8주차 추가 방어
- `tools.py`에 `MASK_SENSITIVE=1` 환경변수를 추가했다.
- `defenses.mask_sensitive_data()`가 serviceKey URL 파라미터 패턴을 `***MASKED***`로 치환한다.
- tool 출력 반환 직전에 적용되므로 LangChain span, Phoenix trace, 로그 파일 모두 보호된다.