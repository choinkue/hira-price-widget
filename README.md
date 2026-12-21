# 내과 비급여 시세 조회 위젯

> **2026-12-21 · 4060 초심플 UI 개편**: 글씨를 크게(질문 18px·선택창 56px·가격 30~40px), 질문을 2개(시술·지역)로 줄이고 쉬운 말·한 줄 결론으로 바꿨습니다. 데이터 로딩·집계 로직과 postMessage(`hira-widget-height`) 계약은 그대로입니다.

티스토리 「내과 건강노트」 글에 iframe 으로 삽입하는 초경량 위젯. GitHub Pages 정적 호스팅.

```
widget.html / widget.js     위젯 (의존성 없음, 모바일 320px~)
data/prices.json            시세 데이터 (자동 생성)
data/csv/                   (선택) 심평원 CSV 를 넣어두는 폴더
scripts/build_prices.py     데이터 생성기: api | csv | sample | auto
embed_snippet.html          티스토리 HTML 블럭용 2줄 스니펫
.github/workflows/update-prices.yml   매월 1일 09:00(KST) 데이터 갱신 → pages.yml 호출 (실패해도 폴백, 워크플로는 실패하지 않음)
.github/workflows/pages.yml           GitHub Pages 배포 전용 (push / workflow_call / 수동)
pages/                      티스토리 고정 페이지 3종: terms.html · about.html · editorial-policy.html
tests/e2e.cjs               5항목 × 전 지역 필터링 검증 (Playwright)
tests/test_build_prices.py  폴백 동작 회귀 테스트 (키 없음/타임아웃/오류 응답 → exit 0)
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
| `csv` | `data/csv/*.csv` | 파일데이터 파싱 (UTF-8/CP949, 헤더 별칭 자동 인식, 주소로 시도 추출) |
| `sample` | 없음 | **추정 샘플** (위젯에 경고 배너 자동 표시) |
| `auto` | 기본 | api → csv → (기존 데이터 유지 | sample). API 실패 시 기존 실데이터가 있으면 덮어쓰지 않고 유지 |

**실패 정책**: 키 미설정, 공공데이터포털 타임아웃/오류, CSV 없음 등 어떤 경우에도 스크립트는 **종료코드 0** 으로 끝납니다.
유효한 기존 `prices.json` 은 그대로 유지하고(없거나 깨졌을 때만 샘플 생성), 사유는 로그·`::warning::`·Actions Job Summary 에 남습니다.
`--strict` 를 주면 폴백 시 종료코드 1 을 돌려줍니다. 5개 항목이 모두 수집되지 않으면(위젯이 깨지므로) 실데이터로 채택하지 않습니다.
API 호출은 요청당 90초×2회, 연속 3회 실패 시 즉시 중단, 전체 30분 예산(`--api-timeout/--api-retries/--api-budget-min`, 환경변수 `HIRA_API_TIMEOUT` 등)입니다.

```bash
python3 scripts/build_prices.py --mode sample
HIRA_API_KEY=... python3 scripts/build_prices.py --probe   # API 응답 구조 확인
HIRA_API_KEY=... python3 scripts/build_prices.py --mode api
```

- 항목 매칭 키워드·이상치 범위는 `scripts/build_prices.py` 의 `ITEMS` 에서 수정.
- 병원×항목은 중앙값 1개로 합산한 뒤 최저/평균/최고를 계산. 일반구는 시 단위로 합산(수원시 장안구 → 수원시).
- API 엔드포인트/요청변수명은 환경변수 `HIRA_API_URL`, `HIRA_KEYWORD_PARAM`, `HIRA_SIDO_PARAM` 으로 교체 가능.

## 3. 샘플 데이터 주의
샘플은 **실제 심평원 수집값이 아닙니다.** 가격 앵커는 `data/prices.json` 의 `items[].basis_note` 에 적혀 있습니다.
- 공개 수치 기반: 대상포진(싱그릭스 1회 16~27만원 보도), 수면내시경 진정료(서울≈10.3만·경기≈7.7만·광주≈6.0만·대전≈5.8만원)
- 일반 추정: 복부·갑상선 초음파, 비타민D·영양수액, 폐렴구균
- 시군구 단위 값은 시도 지수 + 결정적 난수로 만든 값이므로 세부 지역 비교용으로 쓰지 마세요.
실데이터 전환 후 `meta.is_sample=false` 가 되면 경고 배너는 자동으로 사라집니다.

## 4. 로컬 테스트
```bash
python3 -m unittest tests/test_build_prices.py -v   # 폴백 동작 (네트워크 불필요)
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
(item: `shingles` `endoscopy` `ultrasound` `vitamin` `pneumo`). 글마다 다른 기본값을 쓰려면 스니펫의 `src` 에 붙이면 됩니다.
