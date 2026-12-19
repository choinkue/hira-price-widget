# 내과 비급여 시세 조회 위젯

티스토리 「내과 건강노트」 글에 iframe 으로 삽입하는 초경량 위젯. GitHub Pages 정적 호스팅.

```
widget.html / widget.js     위젯 (의존성 없음, 모바일 320px~)
data/prices.json            시세 데이터 (자동 생성)
data/csv/                   (선택) 심평원 CSV 를 넣어두는 폴더
scripts/build_prices.py     데이터 생성기: api | csv | sample | auto
embed_snippet.html          티스토리 HTML 블럭용 2줄 스니펫
.github/workflows/update-prices.yml   매월 1일 09:00(KST) 갱신 + Pages 배포
tests/e2e.cjs               5항목 × 전 지역 필터링 검증 (Playwright)
```

## 1. 배포 (최초 1회)
1. GitHub 에 `hira-price-widget` 저장소를 만들고 이 폴더를 push (저장소 이름이 다르면 `embed_snippet.html` 의 URL 수정).
2. Settings → Pages → **Source: GitHub Actions**.
3. (선택) Settings → Secrets → Actions 에 `HIRA_API_KEY` 등록.
4. Actions → `update-prices` → Run workflow. 배포 후 `https://<계정>.github.io/<저장소>/widget.html` 확인.
5. `embed_snippet.html` 내용을 티스토리 글 **HTML 모드 → HTML 블럭**에 붙여넣기.
   - 배포 후 `https://<계정>.github.io/<저장소>/`(루트)도 `widget.html`과 같은 위젯을 보여줍니다(배포 시 `widget.html`을 `_site/index.html`로 복사).

## 2. 데이터 모드
| 모드 | 조건 | 결과 |
|---|---|---|
| `api` | `HIRA_API_KEY` | data.go.kr 심평원 비급여진료비정보 → 병원별 가격을 시도/시군구로 집계 |
| `csv` | `data/csv/*.csv` | 파일데이터 파싱 (UTF-8/CP949, 헤더 별칭 자동 인식, 주소로 시도 추출) |
| `sample` | 없음 | **추정 샘플** (위젯에 경고 배너 자동 표시) |
| `auto` | 기본 | api → csv → sample. API 실패 시 기존 실데이터가 있으면 덮어쓰지 않고 유지 |

### API 모드 주의 — GitHub-hosted 러너에서의 연결 타임아웃
2026-12-19 확인: GitHub Actions(해외 클라우드 IP)에서 `apis.data.go.kr:443` **TCP 연결 자체가 타임아웃**돼 API 모드가 실패했습니다(40초×3회, 120초×4회 모두 동일 — 타임아웃 길이 문제가 아님). 스크립트는 이제 수집 전에 짧은 TCP 연결 확인(`HIRA_CONNECT_TIMEOUT`, 기본 8초)을 하고, 요청 타임아웃 30초·재시도 3회(`HIRA_TIMEOUT`, `HIRA_RETRIES`)로 빨리 실패하며 원인을 로그에 남깁니다.

- **실데이터 갱신 방법(권장)**: 국내 네트워크(집 PC 등)에서 `HIRA_API_KEY=... python3 scripts/build_prices.py --mode api` 실행 → 바뀐 `data/prices.json`을 커밋·푸시 → push 이벤트에서는 빌드 없이 그 파일로 Pages만 재배포됩니다.
- 또는 국내에서 받은 심평원 CSV를 `data/csv/`에 넣고 Actions에서 `update-prices` → `Run workflow` → mode `csv` 로 실행(또는 로컬에서 `--mode csv`).
- API 키가 실제로 승인됐는지는 국내 회선에서 `HIRA_API_KEY=... python3 scripts/build_prices.py --probe`로 확인합니다.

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
python3 tests/test_build_prices.py          # 수집 스크립트 단위 테스트(표준 라이브러리만, 외부 네트워크 불필요)
python3 -m http.server 8765 &
node tests/e2e.cjs http://127.0.0.1:8765     # playwright 필요
```

## 5. 위젯 옵션
`widget.html?item=shingles&sido=서울&sgg=강남구` 처럼 초기 선택 지정 가능
(item: `shingles` `endoscopy` `ultrasound` `vitamin` `pneumo`). 글마다 다른 기본값을 쓰려면 스니펫의 `src` 에 붙이면 됩니다.
