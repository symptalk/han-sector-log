# HAN SECTOR LOG — 섹터 등락 이유 기록기

> 매일 미국 8개 섹터 ETF가 **얼마나 움직였고, 왜 움직였는지**를 한 줄 이유와 실제 기사 링크로 쌓아 가는 기록기.
> 라이브: https://symptalk.github.io/han-sector-log/ · 자매 페이지: [HAN RESEARCH](https://symptalk.github.io/han-research/)

## 추적 섹터 (8개 벤치마크 ETF)

| 섹터 | ETF | 참고 구성종목(뉴스 조회용) |
|---|---|---|
| S&P 500 (시장 기준) | `SPY` | NVDA, MSFT, AAPL, GOOGL, AMZN, META |
| 빅테크 (M7) | `XLK` | AAPL, MSFT, NVDA, AVGO, GOOGL, META, AMZN, TSLA, PLTR |
| 반도체 / AI | `SMH` | NVDA, TSM, AVGO, AMD, ASML, MU |
| 금융 | `XLF` | JPM, BAC, GS, WFC, C, BRK-B |
| 헬스케어 / 제약 | `XLV` | LLY, UNH, JNJ, ABBV, MRK, PFE |
| 바이오 | `XBI` | MRNA, VRTX, REGN, GILD, AMGN, ALNY |
| 소비재 (필수소비재) | `XLP` | PG, KO, PEP, WMT, COST, MDLZ |
| 산업 / 에너지 | `XLE` | XOM, CVX, COP, SLB, EOG, GE, CAT |

## 화면

1. **히어로 — 오늘의 섹터 움직임**: 기준 세션 날짜, 최강 상승 섹터(▲), 최약 하락 섹터(▼), 누적 기록 건수.
2. **섹터 그리드**: 카드마다 1일/5일/YTD 등락률, 최근 20거래일 종가 스파크라인(SVG), 오늘의 한 줄 이유 배지. 필터 칩 `전체 · 상승 ▲ · 하락 ▼ · 큰 변동(±1.5%↑)`. 이유 배지를 누르면 그 섹터만 걸러진 타임라인으로 이동.
3. **등락 이유 타임라인 (`data/history.json`)**: 날짜별 그룹, 섹터·방향 필터, 검색(섹터·이유·헤드라인·내 메모), `더 보기` 페이징.
4. **내 메모**: 각 기록에 내 가설·복기 메모를 붙이고 브라우저 `localStorage`(`hsl.notes.v1`)에 저장. 상단 `메모 내보내기` / `메모 가져오기`로 JSON 백업·복원.

## 자동 갱신 파이프라인 (서버 없음 · GitHub Actions)

`.github/workflows/update-sectors.yml` — 매일 **22:10 UTC = 07:10 KST**(미국 장 마감 후, HAN RESEARCH 07:00 실행 10분 뒤) + 수동 `workflow_dispatch`.

1. `pip install yfinance` → `python scripts/update_sectors.py`
2. `data/sectors.json` — 최신 종가 기준 1D·5D·YTD, 20거래일 종가, 오늘의 이유·출처
3. `data/history.json` — 날짜+티커 기준 중복 제거, 기존 기록은 절대 덮어쓰지 않고 append
4. `data/`가 바뀐 경우에만 `HAN SECTOR LOG Bot` 이름으로 commit & push

### 기록 규칙

- **첫 실행 시드**: 최근 20거래일(19거래일 + 기준일)의 **실제 yfinance 종가 등락**을 기록. 그날의 뉴스를 수집하지 못한 과거일은 이유를 지어내지 않고 `"가격 변동 기록 · 당일 뉴스 미수집"`(`category: "가격 변동 기록"`, `ai_mode: "price-only"`)으로 표시.
- **매일 기록**: `|1D| ≥ 1.5%`인 **모든 큰 변동**을 기록하고, 조용한 날(큰 변동이 0~1개)은 그날의 **최상위 상승/하락 한 쌍**을 함께 기록(하루 최소 2건).
- **이유 분류**: 기준일 세션에 맞는 뉴스 헤드라인을 Yahoo Finance(`yfinance .news`: ETF + 주요 구성종목)에서, 부족하면 Google News RSS(표준 라이브러리)로 보완해 모으고, 다음 규칙으로 분류:
  `실적/가이던스` · `금리/연준` · `정책/관세` · `신약/임상` · `수급/차익실현` · `일반/확인필요`
  - 헤드라인 **제목**에 해당 카테고리 키워드가 실제로 있을 때만 그 카테고리를 채택(요약문만 맞으면 채택하지 않음 → `일반/확인필요`)
  - 통신·주요 매체(Reuters, MT Newswires 등)를 우선하고, 종목 추천·리스트 기사(Motley Fool, 24/7 Wall St 등)와 세션과 무관한 시간대 기사는 가중치를 낮춤
  - `ai_mode: "rule-based"`로 정직하게 라벨링. **선택 사항**: 저장소 시크릿 `GEMINI_API_KEY`를 추가하면 `gemini-2.5-flash`가 같은 헤드라인으로 카테고리·한 줄 이유를 다듬고 `ai_mode: "gemini-2.5-flash"`로 기록(실패 시 규칙 기반으로 자동 폴백).
- 뉴스가 전혀 없으면 카테고리 `가격 변동 기록` / `가격 변동 기록 · 당일 뉴스 미수집`.

### 데이터 스키마

`data/sectors.json`

```jsonc
{
  "schema": "han-sector-log/sectors@1",
  "as_of": "2026-12-24", "as_of_kr": "2026-12-24 (목)",
  "generated_at": "2026-12-25T15:21:40Z", "generated_at_kr": "2026-12-26 00:21 KST",
  "threshold_pct": 1.5,
  "top": { "ticker": "XLF", "name": "금융", "chg1d": 1.04 },
  "bottom": { "ticker": "SMH", "name": "반도체 / AI", "chg1d": -0.67 },
  "sectors": [
    { "id": "smh", "name": "반도체 / AI", "sub": "칩 · AI 인프라", "ticker": "SMH",
      "last": 448.65, "chg1d": -0.67, "chg5d": -4.19, "ytd": 24.58,
      "spark": [ /* 최근 20거래일 종가 */ ],
      "significant": false, "category": "정책/관세", "reason": "하락 — 정책·관세 헤드라인 영향: \"…\"",
      "sources": [ { "title": "…", "url": "https://…", "publisher": "Reuters", "published": "2026-12-24T21:48:42Z" } ],
      "ai_mode": "rule-based", "news_count": 28, "constituents": ["NVDA", "TSM", "…"] }
  ]
}
```

`data/history.json`

```jsonc
{
  "schema": "han-sector-log/history@1",
  "updated_at": "2026-12-25T15:21:40Z", "as_of": "2026-12-24", "threshold_pct": 1.5,
  "stats": { "entries": 56, "days": 20, "first_date": "2026-11-27", "last_date": "2026-12-24",
             "with_sources": 2, "price_only": 54 },
  "entries": [
    { "date": "2026-12-24", "sector_id": "smh", "sector": "반도체 / AI", "ticker": "SMH",
      "chg1d": -0.67, "close": 448.65, "significant": false,
      "category": "정책/관세", "reason": "…", "sources": [ /* … */ ],
      "ai_mode": "rule-based", "origin": "live", "logged_at": "2026-12-25T15:21:40Z" }
  ]
}
```

## 파일 구조

```
index.html                  정적 페이지 (외부 CDN·프레임워크 없음)
styles.css                  HAN RESEARCH와 같은 다크 터미널 토큰 (#0B0D10 · emerald/rose)
app.js                      렌더링 · 필터 · 검색 · 메모(localStorage) · 내보내기/가져오기
data/sectors.json           최신 그리드 데이터 (자동 생성)
data/history.json           누적 타임라인 (자동 생성 · append only)
scripts/update_sectors.py   yfinance + 뉴스 규칙 분류 수집 스크립트
.github/workflows/update-sectors.yml   매일 22:10 UTC (07:10 KST) cron + workflow_dispatch
assets/fonts/               Pretendard woff2 (로컬)
```

## 로컬 실행

```bash
pip install yfinance
python scripts/update_sectors.py     # data/*.json 갱신 (Yahoo Finance 접속 필요)
python3 -m http.server 8790          # http://localhost:8790/
```

## 정직성 · 개인정보 원칙

- 뉴스가 수집되지 않은 과거일의 이유는 **절대 지어내지 않는다** — `"가격 변동 기록 · 당일 뉴스 미수집"`.
- 이유는 실제 헤드라인 키워드 규칙 기반 분류이며 `ai_mode`로 표기한다. 단정이 어려운 날은 `일반/확인필요`.
- 출처 링크는 원문 기사 URL(`target="_blank" rel="noopener noreferrer"`).
- 커밋되는 파일에는 이름·이메일·전화번호·소속 등 개인정보가 없다. 시세와 공개 뉴스 헤드라인뿐이다.
- 투자 조언이 아닌 개인 기록 도구이며 `noindex`로 검색 노출을 막는다.
