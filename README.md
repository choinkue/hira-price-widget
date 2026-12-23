# 내과 비급여 시세 조회 위젯

> **2026-12-22 · 심평원 실측 데이터 반영**: 공공데이터포털 API 키 없이도 동작하도록, **건강보험심사평가원 비급여 진료비용 정보(www.hira.or.kr/npay) 2026년 공개분(기준연월 2026-08, 2026-09-03 공개) 실측값**을 `data/hira_202608.json` 으로 정적 번들링했습니다. `data/prices.json` 은 이 스냅샷으로 생성되며 `meta.is_sample=false` 이라 위젯의 샘플 경고 배너가 표시되지 않습니다.
>
> **2026-12-22 · 친근·실용·재방문 UX 리뉴얼**: 생활 예시 칩(60대 부모님 대상포진·40대 직장인 수면내시경·50대 갑상선 초음파), 가격 범위 막대(지역 최저~최고 + 지역 평균 핀 + 전국 평균 선), "그래서 지금 뭐 하면 되나요?" 행동 가이드, 직전 선택 `localStorage` 자동 저장 + "새로 입력", 가족 공유용 3줄 요약 복사 버튼, 관련 건강 위젯 2개 연결을 넣었습니다. `data/prices.json`(2026-08 심평원 46,250행·`is_sample=false`)·5종 조회 로직·postMessage(`hira-widget-height`)·iframe 높이 계약은 그대로입니다.
>
> **2026-12-21 · 4060 초심플 UI 개편**: 글씨를 크게(질문 18px·선택창 56px·가격 30~40px), 질문을 2개(시술·지역)로 줄이고 쉬운 말·한 줄 결론으로 바꿨습니다. 데이터 로딩·집계 로직과 postMessage(`hira-widget-height`) 계약은 그대로입니다.

티스토리 「내과 건강노트」 글에 iframe 으로 삽입하는 초경량 위젯. GitHub Pages 정적 호스팅.

```
widget.html / widget.js     위젯 (의존성 없음, 모바일 320px~)
data/prices.json            시세 데이터 (자동 생성, 현재 mode=hira · is_sample=false)
data/hira_202608.json       심평원 2026년 공개분 실측 스냅샷 (시도·시군구별 최저/평균/최고/기관수)
data/csv/                   (선택) 심평원 CSV 를 넣어두는 폴더
scripts/build_prices.py     데이터 생성기: api | hira | csv | sample | auto
embed_snippet.html          티스토리 HTML 블럭용 2줄 스니펫
.github/workflows/update-prices.yml   매월 1일 09:00(KST) 데이터 갱신 → pages.yml 호출 (실패해도 폴백, 워크플로는 실패하지 않음)
.github/workflows/pages.yml           GitHub Pages 배포 전용 (push / workflow_call / 수동)
pages/                      티스토리 고정 페이지 3종: terms.html · about.html · editorial-policy.html
tests/e2e.cjs               위젯 UI·지역 필터링 검증 (Playwright)
tests/test_build_prices.py  폴백·스냅샷 동작 회귀 테스트 (키 없음/타임아웃/오류 응답 → exit 0)
tests/check_pages.py        고정 페이지 정적 검증 (태그·링크·앵커·접근성·빈칸)
tests/pages_layout.cjs      고정 페이지 반응형 검증 (320~1280px, Playwright)
```

## 1. 배포 (최초 1회)
1. GitHub 에 `hira-price-widget` 저장소를 만들고 이 폴더를 push (저장소 이름이 다르면 `embed_snippet.html` 의 URL 수정).
2. Settings → Pages → **Source: GitHub Actions**.
3. (선택) Settings → Secrets → Actions 에 `HIRA_API_KEY` 등록. 없어도 워크플로는 성공합니다(기존/샘플 데이터 유지).
4. Actions → `update-prices` → Run workflow. 배포 후 `https://<계정>.github.io/<저장소>/widget.html` 확인.
5. `embed_snippet.html` 내용을 티스토리 글 **HTML 모드 → HTML 블럭**에 붙여넣기.

## 2. 데이터 모드
| 모드 | 조건 | 결과 |
|---|---|---|
| `api` | `HIRA_API_KEY` | data.go.kr 심평원 비급여진료비정보 → 병원별 가격을 시도/시군구로 집계 |
| `hira` | `data/hira_*.json` (기본 `hira_202608.json`) | **심평원 비급여 진료비용 정보 실측 스냅샷**을 그대로 `prices.json` 으로 반영 (`is_sample=false`) |
| `csv` | `data/csv/*.csv` | 파일데이터 파싱 (UTF-8/CP949, 헤더 별칭 자동 인식, 주소로 시도 추출) |
| `sample` | 없음 | **추정 샘플** (위젯에 경고 배너 자동 표시) |
| `auto` | 기본 | api → csv → (기존 데이터 유지 | sample). API 실패 시 기존 실데이터가 있으면 덮어쓰지 않고 유지 |

**실패 정책**: 키 미설정, 공공데이터포털 타임아웃/오류, CSV 없음 등 어떤 경우에도 스크립트는 **종료코드 0** 으로 끝납니다.
유효한 기존 `prices.json` 은 그대로 유지하고(없거나 깨졌을 때만 샘플 생성), 사유는 로그·`::warning::`·Actions Job Summary 에 남습니다.
`--strict` 를 주면 폴백 시 종료코드 1 을 돌려줍니다. 5개 항목이 모두 수집되지 않으면(위젯이 깨지므로) 실데이터로 채택하지 않습니다.
API 호출은 요청당 90초×2회, 연속 3회 실패 시 즉시 중단, 전체 30분 예산(`--api-timeout/--api-retries/--api-budget-min`, 환경변수 `HIRA_API_TIMEOUT` 등)입니다.

```bash
python3 scripts/build_prices.py --mode hira     # data/hira_202608.json → data/prices.json
python3 scripts/build_prices.py --mode sample
HIRA_API_KEY=... python3 scripts/build_prices.py --probe   # API 응답 구조 확인
HIRA_API_KEY=... python3 scripts/build_prices.py --mode api
```

- 항목 매칭 키워드·이상치 범위는 `scripts/build_prices.py` 의 `ITEMS` 에서 수정.
- 병원×항목은 중앙값 1개로 합산한 뒤 최저/평균/최고를 계산.
- API 엔드포인트/요청변수명은 환경변수 `HIRA_API_URL`, `HIRA_KEYWORD_PARAM`, `HIRA_SIDO_PARAM` 으로 교체 가능.

## 3. 실측 데이터 (2026년 공개분) — 출처·기준일·항목 코드
- **출처**: 건강보험심사평가원 비급여 진료비용 정보 (`https://www.hira.or.kr/npay/index.do`, 공공누리 제1유형 출처표시)
- **기준**: 2026년 공개분 · 기준연월 `202608` · 공개일 2026-09-03 · 수집일 2026-12-22
- **집계 방법**: 의료기관이 신고한 비급여 가격(최소금액)을 병원별 대표가(중앙값)로 합산한 뒤 시도·시군구별 최저·평균(원 단위 반올림)·최고·기관수를 계산. 항목별 비현실적 입력값은 `ITEMS[].bounds` 로 제외(전체 47,319행 중 1,069행 제외 — 진정내시경환자관리료 Ⅰ·Ⅳ 등 대상 외 코드 포함).
- `data/hira_202608.json` 의 `meta.rows_collected=47319`, `rows_used=46250` 에 수집·사용 행 수가 남아 있습니다.

| id | 위젯 표시명 | 심평원 비급여 항목(코드) | 기준 | 전국 실측 (최저 / 평균 / 최고 / 기관수) |
|---|---|---|---|---|
| `shingles` | 대상포진 예방접종 | 예방접종료/대상포진/**싱그릭스주** (`3Z5200303`) | 싱그릭스주 1회 접종 기준 (2회 접종 · 다른 백신은 별도) | 150,000 / 246,570 / 500,000 / 13,268 |
| `endoscopy` | 수면 위·대장내시경 | 내시경, 천자 및 생검료/**진정내시경환자관리료 Ⅱ·Ⅲ** (`EA0020000`, `EA0030000`) | Ⅱ=위내시경, Ⅲ=대장(결장)내시경. 내시경 검사비 별도 | 10,000 / 61,528 / 265,000 / 5,346 |
| `ultrasound` | 복부 초음파 | 초음파검사료(진단초음파)/복부-복부 초음파/**간·담낭·담도·비장·췌장-일반** (`EB4410000`) | 1회 기준 | 20,000 / 82,279 / 313,000 / 3,202 |
| `thyroid` | 갑상선 초음파 | 초음파검사료(진단초음파)/두경부-경부 초음파/**갑상선·부갑상선** (`EB4140000`) | 1회 기준 | 20,000 / 57,840 / 500,000 / 8,242 |
| `pneumo` | 폐렴구균 예방접종 | 예방접종료/폐렴구균/**프리베나13주** (`3Z5201701`) | 프리베나13주 1회 접종 기준 (다른 백신은 별도) | 65,000 / 126,833 / 300,000 / 12,207 |

- **제외한 항목**: 기존 `vitamin`(비타민D·영양수액) — 비타민D 검사(비급여)는 심평원 공개 항목 중 `검체검사료/비타민 D1 [RIA법]`(`CY1530000`) 1종뿐이고 전국 신고 기관이 극소수(서울 19곳)이며, 영양수액·영양주사는 심평원 비급여 공개 항목(753개)에 없어 실측 확보가 불가능해 위젯 항목에서 뺐습니다. 대신 실측이 충분한 `thyroid`(갑상선 초음파)를 추가했습니다.
- **지역 표기**: 2026년 심평원 공개자료의 시도 구분에 맞춰 광주·전남은 통합명칭인 **전남광주**로, 인천은 신설 구(검단구·서해구·제물포구·영종구)를 반영했습니다.
- **주의**: 공개 가격은 의료기관이 신고한 가격이고, 진찰료·치료재료·검사료 등 실제 총진료비와 다를 수 있습니다. 진료 전 병원에 확인 안내를 위젯 하단에 넣습니다.

## 4. 로컬 테스트
```bash
python3 -m unittest tests/test_build_prices.py -v   # 폴백·스냅샷 동작 (네트워크 불필요)
python3 tests/check_pages.py                        # 고정 페이지 정적 검증
python3 -m http.server 8765 &
node tests/e2e.cjs http://127.0.0.1:8765            # 위젯 (playwright 필요)
node tests/pages_layout.cjs http://127.0.0.1:8765   # 고정 페이지 반응형
```

## 4-1. 티스토리 고정 페이지 (`pages/`)
- `pages/*.html` 은 GitHub Pages 에도 배포되지만(`noindex`), 정식 페이지는 티스토리에 만듭니다.
  티스토리 관리자 → 페이지 → HTML 모드에서 파일 안의 `▼ 복사 시작` ~ `▲ 복사 끝` 사이(`<style>`+`<article>`)를 붙여넣으세요. CSS 는 전부 `.kh-page` 로 한정되어 스킨과 충돌하지 않습니다.
- 노란색 빈칸(`[... 입력]`)은 운영자 정보·문의 이메일입니다. **게시 전에 모두 채우세요**: `python3 tests/check_pages.py --no-placeholders` 가 통과하면 빈칸이 없는 것입니다.
- 상단·하단 이동 메뉴의 `terms.html` 등 상대 링크는 티스토리 페이지 주소로 바꿔 주세요.

## 5. 위젯 옵션
`widget.html?item=shingles&sido=서울&sgg=강남구` 처럼 초기 선택 지정 가능
(item: `shingles` `endoscopy` `ultrasound` `thyroid` `pneumo`). 글마다 다른 기본값을 쓰려면 스니펫의 `src` 에 붙이면 됩니다.

## 📌 내과 건강노트

- <a href="https://health-liver.tistory.com/entry/national-checkup-deadline-dec31-2026">국가건강검진 12월 31일 마감, 미루면 생기는 불이익과 예약 팁</a>
