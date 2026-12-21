#!/usr/bin/env python3
"""내과 비급여 시세 JSON(data/prices.json) 생성기.

모드
  api     data.go.kr 심평원 비급여진료비정보 API (환경변수 HIRA_API_KEY 필요)
  csv     data/csv/*.csv 로컬 파일 파싱 (data.go.kr 파일데이터 등)
  sample  공개 보도·가격비교 자료의 가격대를 참고한 '추정 샘플' (키·파일 없이 동작)
  auto    api -> csv -> sample 순서로 시도 (기본값)

표준 라이브러리만 사용하므로 별도 설치가 필요 없다.

  python3 scripts/build_prices.py                 # auto
  python3 scripts/build_prices.py --mode sample
  python3 scripts/build_prices.py --mode csv --csv-dir data/csv
  HIRA_API_KEY=... python3 scripts/build_prices.py --mode api
  HIRA_API_KEY=... python3 scripts/build_prices.py --probe   # API 응답 구조 확인
  python3 scripts/build_prices.py --check                    # prices.json 형식 검증(CI 용)

실패 정책(중요)
  키 미설정 / API 타임아웃 / 응답 오류 / CSV 없음 등 어떤 이유로든 갱신에 실패해도
  종료코드 0 으로 끝나며, 기존 prices.json 을 유지하거나(없거나 깨졌을 때만) 샘플을 생성한다.
  결과 요약은 로그와 $GITHUB_STEP_SUMMARY 에 남긴다. 실패 시 종료코드 1 이 필요하면 --strict.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import http.client
import json
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "data" / "prices.json"
DEFAULT_CSV_DIR = ROOT / "data" / "csv"


def find_snapshot() -> Path | None:
    """data/hira_YYYYMM.json 스냅샷 중 가장 최신 파일."""
    files = sorted((ROOT / "data").glob("hira_*.json"))
    return files[-1] if files else None

# 비급여진료비정보 서비스 (공공데이터포털 15001700). 오퍼레이션/요청변수는 환경변수로 교체 가능.
API_URL = os.environ.get(
    "HIRA_API_URL",
    "https://apis.data.go.kr/B551182/nonPaymentDamtInfoService/getNonPaymentItemHospList2",
)
API_KEYWORD_PARAM = os.environ.get("HIRA_KEYWORD_PARAM", "npayKorNm")
API_SIDO_PARAM = os.environ.get("HIRA_SIDO_PARAM", "sidoCd")

MIN_API_RECORDS = 50  # 이보다 적으면 API 수집 실패로 간주(필터 미적용/오류 가능성)

# 네트워크 정책 (공공데이터포털은 GitHub 러너에서 자주 느리거나 응답하지 않는다 → 빠르게 포기하고 폴백)
API_TIMEOUT = int(os.environ.get("HIRA_API_TIMEOUT", "90"))      # 요청 1회 타임아웃(초)
API_RETRIES = int(os.environ.get("HIRA_API_RETRIES", "2"))       # 요청당 시도 횟수
API_BUDGET_MIN = int(os.environ.get("HIRA_API_BUDGET_MIN", "30"))  # API 수집 전체 시간 예산(분)
RETRY_SLEEP = float(os.environ.get("HIRA_RETRY_SLEEP", "3"))     # 재시도 간 대기 기본값(초)
MAX_CONSECUTIVE_FAILURES = 3  # 연속 요청 실패가 이 횟수면 API 가 죽은 것으로 보고 수집 중단

# ---------------------------------------------------------------------------
# 항목 정의
#  include/exclude : 비급여 항목명(공백 제거·소문자) 부분일치 규칙
#  bounds          : 이상치 제거용 가격 범위(원)
#  sample          : 샘플 fallback 파라미터 (avg=전국 평균 앵커, elast=지역차 탄력성,
#                    lo/hi=지역 내 최저/최고가가 평균 대비 갖는 배수 범위, hard=공개 가격대 하·상한)
# ---------------------------------------------------------------------------
ITEMS = [
    {
        "id": "shingles",
        "name": "대상포진 예방접종",
        "unit": "싱그릭스주 1회 접종 기준 (2회 접종 · 다른 백신은 별도)",
        "include": ["대상포진백신", "대상포진예방", "대상포진접종", "싱그릭스", "조스타박스", "스카이조스터"],
        "exclude": ["치료", "신경차단", "통증", "검사"],
        "api_keywords": ["대상포진", "싱그릭스", "조스타박스"],
        "codes": ["3Z5200303"],  # 심평원 비급여 항목: 예방접종료/대상포진/싱그릭스주
        "bounds": [50000, 600000],
        "sample": {"avg": 245000, "elast": 0.05, "lo": [0.65, 0.75], "hi": [1.15, 1.40],
                   "hard": [150000, 500000], "basis": "public",
                   "basis_note": "2026년 심평원 공개 싱그릭스주 1회 실측: 전국 최저 15만·평균 24.7만·최고 50만원"},
    },
    {
        "id": "endoscopy",
        "name": "수면 위·대장내시경",
        "unit": "진정내시경환자관리료(Ⅱ 위내시경·Ⅲ 대장내시경) 기준 (내시경 검사비 별도)",
        "include": ["진정내시경환자관리료", "수면내시경", "수면위내시경", "수면대장내시경", "내시경수면", "진정내시경",
                    "수면마취", "수면(진정)", "수면진정", "수면관리", "수면유도"],
        "exclude": ["비수면", "캡슐", "기관지", "복강경", "관절경", "치과", "임플란트"],
        "api_keywords": ["진정내시경환자관리료", "수면내시경", "수면마취"],
        "codes": ["EA0020000", "EA0030000"],  # 진정내시경환자관리료 Ⅱ(위내시경)·Ⅲ(대장내시경)
        "bounds": [10000, 500000],
        "sample": {"avg": 61500, "elast": 0.7, "lo": [0.50, 0.70], "hi": [1.40, 2.00],
                   "hard": [15000, 250000], "basis": "public",
                   "basis_note": "2026년 심평원 공개 진정내시경환자관리료(Ⅱ·Ⅲ) 실측: 전국 최저 1만·평균 6.15만·최고 26.5만원"},
    },
    {
        "id": "ultrasound",
        "name": "복부 초음파",
        "unit": "복부 초음파(간·담낭·담도·비장·췌장 일반) 1회 기준",
        "include": ["복부초음파"],
        "exclude": ["산부", "태아", "임신", "유방", "심장", "경동맥", "치과"],
        "api_keywords": ["복부초음파"],
        "codes": ["EB4410000"],  # 초음파검사료(진단초음파)/복부-복부 초음파/간·담낭·담도·비장·췌장-일반
        "bounds": [20000, 500000],
        "sample": {"avg": 82300, "elast": 0.6, "lo": [0.50, 0.70], "hi": [1.50, 2.00],
                   "hard": [20000, 300000], "basis": "public",
                   "basis_note": "2026년 심평원 공개 복부 초음파(일반) 실측: 전국 최저 2만·평균 8.23만·최고 31.3만원"},
    },
    {
        "id": "thyroid",
        "name": "갑상선 초음파",
        "unit": "갑상선·부갑상선 초음파 1회 기준",
        "include": ["갑상선초음파", "갑상샘초음파"],
        "exclude": ["산부", "태아", "임신", "유방", "심장", "경동맥", "치과"],
        "api_keywords": ["갑상선초음파"],
        "codes": ["EB4140000"],  # 초음파검사료(진단초음파)/두경부-경부 초음파/갑상선·부갑상선
        "bounds": [20000, 500000],
        "sample": {"avg": 57800, "elast": 0.6, "lo": [0.40, 0.65], "hi": [1.50, 2.20],
                   "hard": [20000, 300000], "basis": "public",
                   "basis_note": "2026년 심평원 공개 갑상선·부갑상선 초음파 실측: 전국 최저 2만·평균 5.78만·최고 50만원"},
    },
    {
        "id": "pneumo",
        "name": "폐렴구균 예방접종",
        "unit": "프리베나13주 1회 접종 기준 (다른 백신은 별도)",
        "include": ["폐렴구균", "프리베나", "뉴모박스", "박스뉴반스", "캡박시브", "pcv", "ppsv"],
        "exclude": ["검사", "항원", "항체", "pcr"],
        "api_keywords": ["폐렴구균", "프리베나"],
        "codes": ["3Z5201701"],  # 예방접종료/폐렴구균/프리베나13주
        "bounds": [30000, 400000],
        "sample": {"avg": 127000, "elast": 0.3, "lo": [0.65, 0.82], "hi": [1.15, 1.45],
                   "hard": [65000, 200000], "basis": "public",
                   "basis_note": "2026년 심평원 공개 프리베나13주 1회 실측: 전국 최저 6.5만·평균 12.7만·최고 30만원"},
    },
]

# ---------------------------------------------------------------------------
# 지역
# ---------------------------------------------------------------------------
SIDO_ORDER = ["서울", "부산", "대구", "인천", "전남광주", "대전", "울산", "세종",
              "경기", "강원", "충북", "충남", "전북", "경북", "경남", "제주"]

SIDO_CODE = {  # 심평원 시도코드 (공공데이터포털 API는 6자리 코드 사용)
    "서울": "110000", "부산": "210000", "인천": "220000", "대구": "230000",
    "대전": "250000", "울산": "260000", "경기": "310000", "강원": "320000", "충북": "330000",
    "충남": "340000", "전북": "350000", "전남광주": "360000", "경북": "370000", "경남": "380000",
    "제주": "390000", "세종": "410000",
}

SIDO_FULL = {
    "서울특별시": "서울", "부산광역시": "부산", "대구광역시": "대구", "인천광역시": "인천",
    "광주광역시": "전남광주", "전라남도": "전남광주", "전남광주통합특별시": "전남광주",
    "대전광역시": "대전", "울산광역시": "울산", "세종특별자치시": "세종",
    "경기도": "경기", "강원도": "강원", "강원특별자치도": "강원", "충청북도": "충북",
    "충청남도": "충남", "전라북도": "전북", "전북특별자치도": "전북", "경상북도": "경북",
    "경상남도": "경남", "제주특별자치도": "제주", "제주도": "제주",
}

SGG = {  # 2026년 심평원 비급여 공개자료 주소 기준 (인천 신설구·전남광주 통합 반영)
    "서울": "강남구 강동구 강북구 강서구 관악구 광진구 구로구 금천구 노원구 도봉구 동대문구 동작구 마포구 서대문구 서초구 성동구 성북구 송파구 양천구 영등포구 용산구 은평구 종로구 중구 중랑구",
    "부산": "강서구 금정구 기장군 남구 동구 동래구 부산진구 북구 사상구 사하구 서구 수영구 연제구 영도구 중구 해운대구",
    "대구": "군위군 남구 달서구 달성군 동구 북구 서구 수성구 중구",
    "인천": "강화군 검단구 계양구 남동구 미추홀구 부평구 서해구 연수구 영종구 제물포구",
    "전남광주": "강진군 고흥군 곡성군 광산구 광양시 구례군 나주시 남구 담양군 동구 목포시 무안군 보성군 북구 서구 순천시 신안군 여수시 영광군 영암군 완도군 장성군 장흥군 진도군 함평군 해남군 화순군",
    "대전": "대덕구 동구 서구 유성구 중구",
    "울산": "남구 동구 북구 울주군 중구",
    "세종": "세종시",
    "경기": "가평군 고양시 과천시 광명시 광주시 구리시 군포시 김포시 남양주시 동두천시 부천시 성남시 수원시 시흥시 안산시 안성시 안양시 양주시 양평군 여주시 연천군 오산시 용인시 의왕시 의정부시 이천시 파주시 평택시 포천시 하남시 화성시",
    "강원": "강릉시 고성군 동해시 삼척시 속초시 양구군 양양군 영월군 원주시 인제군 정선군 철원군 춘천시 태백시 평창군 홍천군 화천군 횡성군",
    "충북": "괴산군 단양군 보은군 영동군 옥천군 음성군 제천시 증평군 진천군 청주시 충주시",
    "충남": "계룡시 공주시 금산군 논산시 당진시 보령시 부여군 서산시 서천군 아산시 예산군 천안시 청양군 태안군 홍성군",
    "전북": "고창군 군산시 김제시 남원시 무주군 부안군 순창군 완주군 익산시 임실군 장수군 전주시 정읍시 진안군",
    "경북": "경산시 경주시 고령군 구미시 김천시 문경시 봉화군 상주시 성주군 안동시 영덕군 영양군 영주시 영천시 예천군 울진군 의성군 청도군 청송군 칠곡군 포항시",
    "경남": "거제시 거창군 고성군 김해시 남해군 밀양시 사천시 산청군 양산시 의령군 진주시 창녕군 창원시 통영시 하동군 함안군 함양군 합천군",
    "제주": "서귀포시 제주시",
}
SGG = {k: v.split() for k, v in SGG.items()}

# 샘플 전용: 시도별 상대 지수(경기=1.0)와 가중치(인구 백만 단위 근사)
SAMPLE_SIDO_INDEX = {"서울": 1.33, "부산": 0.92, "대구": 0.90, "인천": 0.97, "전남광주": 0.78, "대전": 0.75,
                     "울산": 0.88, "세종": 0.75, "경기": 1.00, "강원": 0.82, "충북": 0.80, "충남": 0.82,
                     "전북": 0.78, "경북": 0.80, "경남": 0.85, "제주": 0.90}
SAMPLE_SIDO_WEIGHT = {"서울": 9.4, "부산": 3.3, "대구": 2.4, "인천": 3.0, "전남광주": 3.2, "대전": 1.4,
                      "울산": 1.1, "세종": 0.4, "경기": 13.6, "강원": 1.5, "충북": 1.6, "충남": 2.1,
                      "전북": 1.8, "경북": 2.6, "경남": 3.3, "제주": 0.7}
SAMPLE_PREMIUM = {("서울", "강남구"), ("서울", "서초구"), ("서울", "송파구"), ("서울", "용산구"),
                  ("경기", "성남시"), ("경기", "과천시"), ("부산", "해운대구"), ("대구", "수성구")}

SOURCE_LABELS = {
    "api": "건강보험심사평가원 비급여진료비정보 (공공데이터포털 data.go.kr)",
    "csv": "건강보험심사평가원 비급여 진료비 정보 파일데이터 (공공데이터포털 data.go.kr)",
    "hira": "건강보험심사평가원 비급여 진료비용 정보 (hira.or.kr/npay, 2026년 공개분)",
    "sample": "샘플(추정) 데이터 — 공개 보도·가격비교 자료의 가격대 참고, 심평원 수집값 아님",
}


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


# ---------------------------------------------------------------------------
# 공통: 지역명 정규화 / 항목 매칭 / 통계
# ---------------------------------------------------------------------------
def norm_sido(s: str) -> str:
    s = (s or "").strip()
    if s in SIDO_FULL:
        return SIDO_FULL[s]
    for short in SIDO_ORDER:
        if s.startswith(short):
            return short
    return s


def norm_sgg(s: str) -> str:
    """'수원시장안구' -> '수원시' (일반구는 시 단위로 합산). 세종은 '세종시'."""
    s = re.sub(r"\s+", "", s or "")
    m = re.match(r"^(.+?시)(.+구)$", s)
    return m.group(1) if m else s


def match_item(name: str) -> str | None:
    n = re.sub(r"\s+", "", name or "").lower()
    if not n:
        return None
    for it in ITEMS:
        if any(k.lower() in n for k in it["include"]) and not any(k.lower() in n for k in it["exclude"]):
            return it["id"]
    return None


def stat(prices: list[int]) -> list:
    """[최저, 평균(백원 단위 반올림), 최고, 기관수]"""
    return [min(prices), int(round(statistics.fmean(prices), -2)), max(prices), len(prices)]


def aggregate(records: list[dict]) -> dict:
    """records: item, sido, sgg(없을 수 있음), hosp, price -> prices.json 의 national/regions"""
    bounds = {it["id"]: it["bounds"] for it in ITEMS}
    per_hosp: dict[tuple, list[int]] = {}
    where: dict[tuple, tuple[str, str]] = {}
    for r in records:
        lo, hi = bounds[r["item"]]
        if not (lo <= r["price"] <= hi):
            continue
        k = (r["item"], r["hosp"])
        per_hosp.setdefault(k, []).append(r["price"])
        where[k] = (r["sido"], r["sgg"])
    rows = [(k[0], *where[k], int(statistics.median(v))) for k, v in per_hosp.items()]

    national, regions = {}, {}
    for it in ITEMS:
        iid = it["id"]
        sub = [x for x in rows if x[0] == iid]
        if not sub:
            continue
        national[iid] = stat([x[3] for x in sub])
        regions[iid] = {}
        for sido in SIDO_ORDER:
            s_rows = [x for x in sub if x[1] == sido]
            if not s_rows:
                continue
            sgg_map = {}
            for g in sorted({x[2] for x in s_rows if x[2]}):
                sgg_map[g] = stat([x[3] for x in s_rows if x[2] == g])
            regions[iid][sido] = {"all": stat([x[3] for x in s_rows]), "sgg": sgg_map}
    return {"national": national, "regions": regions}


# ---------------------------------------------------------------------------
# 필드 별칭 (API 응답 / CSV 헤더 공통)
# ---------------------------------------------------------------------------
ALIASES = {
    "name": ["npayKorNm", "yadmNpayCdNm", "npayCdNm", "비급여항목명", "비급여명", "항목명", "비급여코드명",
             "요양기관비급여코드명", "비급여한글명", "비급여항목", "항목"],
    "price": ["curAmt", "금액", "현재금액", "가격", "비급여금액", "현재가"],
    "sido": ["sidoCdNm", "sidoNm", "시도", "시도명", "시도코드명"],
    "sgg": ["sgguCdNm", "sgguNm", "시군구", "시군구명", "시군구코드명"],
    "hosp": ["yadmNm", "요양기관명", "병원명", "의료기관명"],
    "hid": ["ykiho", "암호화요양기호", "요양기호", "요양기관기호"],
    "addr": ["addr", "주소", "요양기관주소"],
    "end": ["adtEndDd", "적용종료일자", "종료일자"],
}


def pick(row: dict, key: str) -> str:
    low = {re.sub(r"\s+", "", str(k)).lower(): v for k, v in row.items()}
    for a in ALIASES[key]:
        v = low.get(a.lower())
        if v not in (None, ""):
            return str(v).strip()
    return ""


def to_record(row: dict, default_sido: str = "") -> dict | None:
    item = match_item(pick(row, "name"))
    if not item:
        return None
    digits = re.sub(r"[^\d]", "", pick(row, "price").split(".")[0])
    if not digits or int(digits) <= 0:
        return None
    end = re.sub(r"[^\d]", "", pick(row, "end"))
    if len(end) == 8 and end < dt.date.today().strftime("%Y%m%d"):
        return None  # 적용 종료된 가격
    sido, sgg = norm_sido(pick(row, "sido") or default_sido), norm_sgg(pick(row, "sgg"))
    if not sido or sido not in SIDO_ORDER:
        parts = pick(row, "addr").split()  # 시도 컬럼이 없으면 주소에서 추출
        if len(parts) >= 2:
            sido, sgg = norm_sido(parts[0]), norm_sgg(parts[1])
    if sido not in SIDO_ORDER:
        return None
    hosp = pick(row, "hid") or f"{pick(row, 'hosp')}|{sido}|{sgg}"
    return {"item": item, "sido": sido, "sgg": sgg, "hosp": hosp, "price": int(digits)}


# ---------------------------------------------------------------------------
# API 모드
# ---------------------------------------------------------------------------
class ApiError(RuntimeError):
    """API 수집 실패(타임아웃·인증·응답 오류 등). 호출부는 폴백으로 처리한다."""


class BadResponse(ApiError):
    """200 이지만 API 응답 형식이 아님(게이트웨이 오류 페이지 등). 일시적일 수 있어 재시도한다."""


def _mask(text: str, key: str) -> str:
    for secret in {key, urllib.parse.quote(key, safe="")}:
        if secret:
            text = text.replace(secret, "***")
    return text


def api_get(key: str, params: dict, timeout: int | None = None, retries: int | None = None,
            op: str | None = None, deadline: float | None = None) -> tuple[list[dict], int]:
    """API 1회 호출(재시도 포함). 실패는 항상 RuntimeError(ApiError 포함)로만 올라온다."""
    timeout = timeout or API_TIMEOUT
    retries = retries or API_RETRIES
    k = key if "%" in key else urllib.parse.quote(key, safe="")  # 인코딩/디코딩 키 모두 허용
    base = (API_URL.rsplit("/", 1)[0] + "/" + op) if op else API_URL
    url = f"{base}?serviceKey={k}&{urllib.parse.urlencode(params)}"
    last: Exception | None = None
    for attempt in range(retries):
        remain = None if deadline is None else deadline - time.time()
        if remain is not None and remain < 1:
            raise ApiError("API 시간 예산 소진")
        t = timeout if remain is None else max(1, min(timeout, int(remain)))
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "hira-price-widget/1.0"})
            with urllib.request.urlopen(req, timeout=t) as resp:
                body = resp.read().decode("utf-8", "replace")
            return parse_api_body(body)
        except urllib.error.HTTPError as e:  # URLError 보다 먼저 잡아야 한다
            detail = ""
            try:
                parse_api_body(e.read().decode("utf-8", "replace"))
            except Exception as pe:  # noqa: BLE001
                detail = f" - {pe}"
            last = ApiError(f"HTTP {e.code}{detail}")
            if 400 <= e.code < 500 and e.code != 429:  # 인증/요청 오류는 재시도해도 같다
                break
        except (OSError, http.client.HTTPException, ValueError, ET.ParseError, BadResponse) as e:
            # URLError/타임아웃/연결 끊김/불완전 응답/JSON·XML 파싱 오류 전부 재시도 대상
            last = e
        if attempt + 1 < retries:
            time.sleep(min(RETRY_SLEEP * (attempt + 1), 10))
    raise ApiError(_mask(f"API 요청 실패: {type(last).__name__}: {last}", key))


def parse_api_body(text: str) -> tuple[list[dict], int]:
    text = text.strip()
    if text.startswith("{"):
        body = json.loads(text)
        resp = body.get("response", body)
        code = str(resp.get("header", {}).get("resultCode", "00"))
        if code not in ("00", "0"):
            raise RuntimeError(f"API 오류 {code}: {resp.get('header', {}).get('resultMsg')}")
        b = resp.get("body", {})
        items = b.get("items") or {}
        items = items.get("item", []) if isinstance(items, dict) else items
        if isinstance(items, dict):
            items = [items]
        return list(items or []), int(b.get("totalCount") or 0)
    root = ET.fromstring(text)
    msg = root.findtext(".//returnAuthMsg") or root.findtext(".//errMsg")
    if msg:
        raise RuntimeError(f"API 인증/게이트웨이 오류: {msg} ({root.findtext('.//returnReasonCode')})")
    if root.find(".//resultCode") is None and root.find(".//totalCount") is None and root.find(".//items") is None:
        raise BadResponse(f"예상하지 못한 응답 형식 (<{root.tag}>): {text[:80]!r}")
    code = root.findtext(".//resultCode") or "00"
    if code not in ("00", "0"):
        raise RuntimeError(f"API 오류 {code}: {root.findtext('.//resultMsg')}")
    items = [{c.tag: (c.text or "") for c in it} for it in root.iter("item")]
    return items, int(root.findtext(".//totalCount") or 0)


def find_codes(key: str, rows: int = 1000, max_pages: int = 30, deadline: float | None = None) -> dict:
    """비급여항목코드조회(16.3월이후)로 5개 항목에 해당하는 비급여 코드(npayCd)를 찾는다.
    첫 페이지 호출은 API 생존 확인(preflight)을 겸한다: 실패하면 바로 예외 → 호출부가 폴백."""
    codes: dict[str, dict[str, str]] = {it["id"]: {} for it in ITEMS}
    page = 1
    while True:
        try:
            items, total = api_get(key, {"pageNo": page, "numOfRows": rows, "_type": "json"},
                                   op="getNonPaymentItemCodeList2", deadline=deadline)
        except RuntimeError as e:
            if page == 1:
                raise
            log(f" ! 코드 조회 {page}페이지 실패 - 지금까지 찾은 코드로 진행: {e}")
            break
        for raw in items:
            name, code = str(raw.get("npayKorNm", "")), str(raw.get("npayCd", "")).strip()
            iid = match_item(name)
            if iid and code:
                codes[iid][code] = name
        if page * rows >= total or not items or page >= max_pages:
            break
        page += 1
    for iid, c in codes.items():
        log(f" 코드 {iid}: {len(c)}개 " + ", ".join(list(c.values())[:3]))
    return codes


def collect_api(key: str, max_pages: int, rows: int = 1000, budget_min: int | None = None,
                max_codes: int = 25) -> list[dict]:
    """항목코드(npayCd)별로 전국 병원 가격을 순차 수집한다.
    서버가 느리므로 시간 예산(budget_min) 안에서만 수행하고, 연속 실패가 누적되면 즉시 중단한다."""
    deadline = time.time() + (budget_min or API_BUDGET_MIN) * 60
    codes = find_codes(key, deadline=deadline)
    if not any(codes.values()):
        raise ApiError("비급여 항목코드 조회 결과에 대상 5개 항목이 없음")
    records, seen = [], set()
    fails = 0
    for it in ITEMS:
        for code, cname in list(codes[it["id"]].items())[:max_codes]:
            page = 1
            while time.time() < deadline:
                try:
                    items, total = api_get(key, {"npayCd": code, "pageNo": page, "numOfRows": rows, "_type": "json"},
                                           deadline=deadline)
                    fails = 0
                except RuntimeError as e:
                    fails += 1
                    log(f" ! {code} {cname}: {e} (연속 실패 {fails}/{MAX_CONSECUTIVE_FAILURES})")
                    break
                for raw in items:
                    sig = tuple(sorted((k, str(v)) for k, v in raw.items()))
                    if sig in seen:
                        continue
                    seen.add(sig)
                    rec = to_record(raw)
                    if rec:
                        records.append(rec)
                if page * rows >= total or not items or page >= max_pages:
                    break
                page += 1
                time.sleep(0.2)
            log(f" {it['id']}/{code}: 누적 {len(records)}건")
            if fails >= MAX_CONSECUTIVE_FAILURES:
                log(" ! API 연속 실패 - 수집 중단, 지금까지 수집한 데이터로 진행")
                return records
            if time.time() >= deadline:
                log(" ! 시간 예산 소진 - 지금까지 수집한 데이터로 진행")
                return records
    return records


def probe(key: str) -> None:
    """키/URL/요청변수 확인용: 서울 + 첫 키워드 1페이지의 원본 응답 일부를 출력."""
    k = key if "%" in key else urllib.parse.quote(key, safe="")
    kw = ITEMS[0]["api_keywords"][0]
    params = {API_SIDO_PARAM: SIDO_CODE["서울"], API_KEYWORD_PARAM: kw, "pageNo": 1, "numOfRows": 3, "_type": "json"}
    url = f"{API_URL}?serviceKey={k}&{urllib.parse.urlencode(params)}"
    print("URL:", url.replace(k, "***KEY***"))
    try:
        with urllib.request.urlopen(url, timeout=40) as r:
            print("HTTP", r.status)
            print(r.read().decode("utf-8", "replace")[:3000])
    except urllib.error.HTTPError as e:
        print("HTTP", e.code, e.read().decode("utf-8", "replace")[:1500])
    except (OSError, http.client.HTTPException) as e:
        print("요청 실패:", _mask(f"{type(e).__name__}: {e}", key))


# ---------------------------------------------------------------------------
# CSV 모드
# ---------------------------------------------------------------------------
def read_csv_rows(path: Path):
    for enc in ("utf-8-sig", "cp949", "euc-kr"):
        try:
            with path.open(newline="", encoding=enc) as f:
                yield from csv.DictReader(f)
            return
        except UnicodeDecodeError:
            continue
    raise RuntimeError(f"인코딩을 판별할 수 없음: {path}")


def collect_csv(csv_dir: Path) -> list[dict]:
    recs = []
    files = sorted(csv_dir.glob("*.csv"))
    for p in files:
        before = len(recs)
        for row in read_csv_rows(p):
            rec = to_record(row)
            if rec:
                recs.append(rec)
        log(f"  {p.name}: {len(recs) - before}건 매칭")
    return recs


# ---------------------------------------------------------------------------
# 샘플 모드
# ---------------------------------------------------------------------------
def _u(*parts: str) -> float:
    h = hashlib.sha256("|".join(parts).encode("utf-8")).digest()
    return int.from_bytes(h[:8], "big") / 2**64  # 결정적 의사난수 [0,1)


def sample_data() -> dict:
    wsum = sum(SAMPLE_SIDO_WEIGHT.values())
    national, regions = {}, {}
    for it in ITEMS:
        sp, iid = it["sample"], it["id"]
        raw = {s: SAMPLE_SIDO_INDEX[s] ** sp["elast"] for s in SIDO_ORDER}
        norm = sum(raw[s] * SAMPLE_SIDO_WEIGHT[s] for s in SIDO_ORDER) / wsum
        hmin, hmax = sp["hard"]
        regions[iid], sido_avgs, mins, maxs = {}, {}, [], []
        for s in SIDO_ORDER:
            sgg_map = {}
            for g in SGG[s]:
                idx = raw[s] / norm * (0.95 + 0.10 * _u(iid, s, g, "idx"))
                if (s, g) in SAMPLE_PREMIUM:
                    idx *= 1.10
                avg = sp["avg"] * idx
                lo = avg * (sp["lo"][0] + (sp["lo"][1] - sp["lo"][0]) * _u(iid, s, g, "lo"))
                hi = avg * (sp["hi"][0] + (sp["hi"][1] - sp["hi"][0]) * _u(iid, s, g, "hi"))
                lo, hi = max(lo, hmin), min(hi, hmax)
                avg = min(max(avg, lo), hi)
                r = lambda v: int(round(v, -3))  # noqa: E731
                sgg_map[g] = [r(lo), r(avg), r(hi), None]
            vals = list(sgg_map.values())
            all_stat = [min(v[0] for v in vals), int(round(statistics.fmean(v[1] for v in vals), -3)),
                        max(v[2] for v in vals), None]
            regions[iid][s] = {"all": all_stat, "sgg": sgg_map}
            sido_avgs[s] = all_stat[1]
            mins.append(all_stat[0])
            maxs.append(all_stat[2])
        nat_avg = sum(sido_avgs[s] * SAMPLE_SIDO_WEIGHT[s] for s in SIDO_ORDER) / wsum
        national[iid] = [min(mins), int(round(nat_avg, -3)), max(maxs), None]
    return {"national": national, "regions": regions}


# ---------------------------------------------------------------------------
# 출력
# ---------------------------------------------------------------------------
def build_payload(mode: str, agg: dict, base_date: str, extra_note: str = "",
                  snapshot_meta: dict | None = None) -> dict:
    items_meta = []
    snap_items = (snapshot_meta or {}).get("items", {})
    for it in ITEMS:
        m = {"id": it["id"], "name": it["name"], "unit": it["unit"]}
        if mode == "sample":
            m["basis"] = it["sample"]["basis"]
            m["basis_note"] = it["sample"]["basis_note"]
        elif mode == "hira":
            sm = snap_items.get(it["id"], {})
            m["codes"] = sm.get("codes") or it.get("codes", [])
            m["code_names"] = sm.get("code_names", [])
            m["basis_note"] = it["sample"]["basis_note"]
        items_meta.append(m)
    notes = {
        "api": "병·의원이 신고한 비급여 가격 기준이며 진찰료·재료비 등은 별도일 수 있습니다.",
        "csv": "병·의원이 신고한 비급여 가격 기준이며 진찰료·재료비 등은 별도일 수 있습니다.",
        "hira": "병·의원이 신고한 비급여 가격 기준이며 진찰료·재료비 등은 별도일 수 있습니다.",
        "sample": "실제 심평원 수집값이 아닌 참고용 추정 샘플입니다. 정확한 가격은 병원에 확인하세요.",
    }
    meta = {
        "mode": mode,
        "is_sample": mode == "sample",
        "base_date": base_date,
        "generated_at": dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime("%Y-%m-%dT%H:%M:%S+09:00"),
        "source_label": SOURCE_LABELS[mode],
        "note": (notes[mode] + (" " + extra_note if extra_note else "")).strip(),
    }
    if snapshot_meta:
        for k in ("source", "source_url", "pub_ym", "publication_date", "collected_at", "method",
                  "rows_collected", "rows_used", "rows_excluded"):
            if k in snapshot_meta:
                meta[k] = snapshot_meta[k]
    return {
        "meta": meta,
        "items": items_meta,
        "sido_order": SIDO_ORDER,
        "national": agg["national"],
        "regions": agg["regions"],
    }


def write_json(payload: dict, out: Path) -> None:
    """임시 파일에 쓴 뒤 교체한다(중간에 죽어도 prices.json 이 반쯤 쓰인 상태로 남지 않는다)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    tmp.replace(out)
    kb = out.stat().st_size / 1024
    log(f"저장: {out} ({kb:.1f} KB, mode={payload['meta']['mode']})")


def validate_file(path: Path) -> tuple[bool, str]:
    """prices.json 이 위젯이 읽을 수 있는 형태인지 검사한다."""
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False, "파일 없음"
    except Exception as e:  # noqa: BLE001
        return False, f"JSON 파싱 실패: {e}"
    try:
        meta = d["meta"]
        for f in ("mode", "is_sample", "base_date", "source_label"):
            if f not in meta:
                return False, f"meta.{f} 없음"
        ids = [i["id"] for i in d["items"]]
        if ids != [it["id"] for it in ITEMS]:
            return False, f"items 가 현재 ITEMS 와 다름: {ids}"
        if not d["national"] or not d["regions"] or not d["sido_order"]:
            return False, "national/regions/sido_order 비어 있음"
        for iid in ids:
            n = d["national"][iid]
            if len(n) != 4 or n[0] > n[2]:
                return False, f"national.{iid} 값 이상: {n}"
            if not d["regions"][iid]:
                return False, f"regions.{iid} 비어 있음"
    except (KeyError, TypeError, IndexError) as e:
        return False, f"구조 오류: {type(e).__name__}: {e}"
    return True, f"OK (mode={meta['mode']}, base_date={meta['base_date']}, is_sample={meta['is_sample']})"


def require_full_coverage(agg: dict) -> None:
    """위젯은 5개 항목 전부의 전국/지역 값을 전제로 한다. 하나라도 비면 실데이터로 채택하지 않는다."""
    missing = [it["id"] for it in ITEMS if it["id"] not in agg["national"]]
    if missing:
        raise RuntimeError("수집 결과에 데이터가 없는 항목이 있음: " + ", ".join(missing))


def existing_state(out: Path) -> str | None:
    """기존 파일 상태: 'real'(실데이터) | 'sample'(샘플) | None(없음/깨짐)."""
    ok, _ = validate_file(out)
    if not ok:
        return None
    try:
        return "sample" if json.loads(out.read_text(encoding="utf-8"))["meta"].get("is_sample", True) else "real"
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------------
# 실행 흐름: 어떤 실패도 폴백으로 흡수 (기본 종료코드 0)
# ---------------------------------------------------------------------------
def make_outcome(requested: str, status: str, used: str, errors: list[str]) -> dict:
    return {"requested": requested, "status": status, "used": used, "errors": errors}


def keep_or_sample(args, errors: list[str]) -> dict:
    """갱신 실패 시: 유효한 기존 파일은 그대로 두고, 없거나 깨졌을 때만 샘플을 만든다."""
    state = existing_state(args.out)
    if state:
        log(f"[폴백] 기존 {'실데이터' if state == 'real' else '샘플'} prices.json 을 그대로 유지합니다.")
        return make_outcome(args.mode, "kept", state, errors)
    log("[폴백] 사용할 수 있는 기존 prices.json 이 없어 샘플 데이터를 생성합니다.")
    write_json(build_payload("sample", sample_data(), args.base_date,
                             extra_note="(자동 fallback: " + "; ".join(errors) + ")" if errors else ""), args.out)
    return make_outcome(args.mode, "fallback", "sample", errors)


def load_snapshot(path: Path) -> dict:
    """정적 번들 심평원 실측 스냅샷(data/hira_YYYYMM.json)을 읽고 구조를 검사한다."""
    d = json.loads(path.read_text(encoding="utf-8"))
    meta = d.get("meta") or {}
    if not meta.get("source") or not meta.get("base_date") or not meta.get("pub_ym"):
        raise RuntimeError("스냅샷 meta(source/base_date/pub_ym) 없음")
    if not d.get("national") or not d.get("regions"):
        raise RuntimeError("스냅샷 national/regions 비어 있음")
    for it in ITEMS:
        iid = it["id"]
        n = d["national"].get(iid)
        if not n or len(n) != 4 or not (n[0] <= n[1] <= n[2]) or not n[3]:
            raise RuntimeError(f"스냅샷 national.{iid} 값 이상: {n}")
        regs = d["regions"].get(iid) or {}
        if not regs:
            raise RuntimeError(f"스냅샷 regions.{iid} 비어 있음")
        for sido, v in regs.items():
            if sido not in SIDO_ORDER or not v.get("all") or not v.get("sgg"):
                raise RuntimeError(f"스냅샷 regions.{iid}.{sido} 값 이상")
            for g, st in v["sgg"].items():
                if len(st) != 4 or not (st[0] <= st[1] <= st[2]) or not st[3]:
                    raise RuntimeError(f"스냅샷 regions.{iid}.{sido}.{g} 값 이상: {st}")
    return d


def build(args, key: str) -> dict:
    mode, errors = args.mode, []

    if mode == "sample":
        write_json(build_payload("sample", sample_data(), args.base_date), args.out)
        return make_outcome(mode, "updated", "sample", errors)

    if mode == "hira":
        try:
            snap_path = args.snapshot or find_snapshot()
            if not snap_path or not snap_path.exists():
                raise RuntimeError("심평원 스냅샷 파일 없음 (data/hira_*.json)")
            snap = load_snapshot(snap_path)
            agg = {"national": snap["national"], "regions": snap["regions"]}
            require_full_coverage(agg)
            meta = snap["meta"]
            extra = f"{meta['pub_ym'][:4]}년 {int(meta['pub_ym'][4:])}월 기준연월"
            if meta.get("publication_date"):
                extra += f", {meta['publication_date']} 공개"
            write_json(build_payload("hira", agg, meta["base_date"], extra_note=f"({extra}.)", snapshot_meta=meta), args.out)
            log(f"[hira] 스냅샷 사용: {snap_path.name} (pub_ym={meta['pub_ym']}, rows_used={meta.get('rows_used')})")
            return make_outcome(mode, "updated", "hira", errors)
        except Exception as e:  # noqa: BLE001
            errors.append(f"hira: {e}")
            log(f"[hira] 실패 -> {e}")

    if mode in ("api", "auto"):
        if not key:
            errors.append("api: HIRA_API_KEY 미설정")
            log("[api] HIRA_API_KEY 미설정 - API 수집을 건너뜁니다.")
        else:
            try:
                log("[api] 수집 시작")
                agg = aggregate(collect_api(key, args.max_pages, budget_min=args.api_budget_min))
                n = sum(v[3] for v in agg["national"].values())
                if n < MIN_API_RECORDS:
                    raise ApiError(f"유효 기관-항목 {n}건 < {MIN_API_RECORDS} (요청변수/키워드 필터 확인 필요, --probe 참고)")
                require_full_coverage(agg)
                write_json(build_payload("api", agg, args.base_date), args.out)
                return make_outcome(mode, "updated", "api", errors)
            except Exception as e:  # noqa: BLE001
                errors.append(f"api: {_mask(str(e), key)}")
                log(f"[api] 실패 -> {_mask(str(e), key)}")
                if mode == "auto" and existing_state(args.out) == "real":
                    return keep_or_sample(args, errors)  # 실데이터를 CSV/샘플로 덮어쓰지 않는다

    if mode in ("csv", "auto"):
        try:
            files = list(args.csv_dir.glob("*.csv")) if args.csv_dir.exists() else []
            if not files:
                raise RuntimeError(f"{args.csv_dir} 에 CSV 없음")
            log("[csv] 파싱 시작")
            agg = aggregate(collect_csv(args.csv_dir))
            if not agg["national"]:
                raise RuntimeError("CSV 에서 5개 항목에 매칭되는 행이 없음")
            require_full_coverage(agg)
            write_json(build_payload("csv", agg, args.base_date), args.out)
            return make_outcome(mode, "updated", "csv", errors)
        except Exception as e:  # noqa: BLE001
            errors.append(f"csv: {e}")
            log(f"[csv] 건너뜀 -> {e}")

    return keep_or_sample(args, errors)


def summarize(outcome: dict, out: Path, elapsed: float, summary_file: str | None) -> None:
    """콘솔 로그 + GitHub Actions 요약(GITHUB_STEP_SUMMARY)에 결과를 남긴다."""
    status_txt = {"updated": "✅ 갱신 성공", "kept": "♻️ 기존 데이터 유지(폴백)", "fallback": "⚠️ 샘플 데이터 생성(폴백)"}[outcome["status"]]
    ok, msg = validate_file(out)
    meta, national = {}, {}
    if ok:
        d = json.loads(out.read_text(encoding="utf-8"))
        meta, national = d["meta"], d["national"]
    names = {it["id"]: it["name"] for it in ITEMS}

    log("=" * 60)
    log(f"요약: 요청모드={outcome['requested']} / 결과={outcome['status']} / 사용데이터={outcome['used']} / {elapsed:.1f}s")
    for e in outcome["errors"]:
        log(f"  - 사유: {e}")
    log(f"  - prices.json 검증: {msg}")
    log("=" * 60)
    if outcome["status"] != "updated":
        reason = "; ".join(outcome["errors"]) or "알 수 없음"
        print(f"::warning title=비급여 시세 갱신 폴백::{status_txt} — {reason}", flush=True)

    if not summary_file:
        return
    lines = ["### 내과 비급여 시세 데이터 갱신 결과", "",
             "| 항목 | 값 |", "|---|---|",
             f"| 요청 모드 | `{outcome['requested']}` |",
             f"| 결과 | {status_txt} |",
             f"| 사용 데이터 | `{outcome['used']}`" + (" (추정 샘플)" if meta.get("is_sample") else "") + " |",
             f"| 기준일 | {meta.get('base_date', '-')} |",
             f"| 파일 검증 | {'✅' if ok else '❌'} {msg} |",
             f"| 소요 시간 | {elapsed:.1f}초 |"]
    if outcome["errors"]:
        lines += ["", "**폴백 사유**", ""] + [f"- {e}" for e in outcome["errors"]]
    if national:
        lines += ["", "| 항목 | 전국 평균 | 최저 | 최고 | 기관수 |", "|---|---:|---:|---:|---:|"]
        for iid, v in national.items():
            lines.append(f"| {names.get(iid, iid)} | {v[1]:,}원 | {v[0]:,}원 | {v[2]:,}원 | {v[3] if v[3] is not None else '-'} |")
    try:
        with open(summary_file, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    except OSError as e:
        log(f"요약 파일 기록 실패(무시): {e}")


def main() -> int:
    global API_TIMEOUT, API_RETRIES
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=["auto", "api", "csv", "hira", "sample"], default="auto")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--csv-dir", type=Path, default=DEFAULT_CSV_DIR)
    ap.add_argument("--snapshot", type=Path, default=None, help="심평원 실측 스냅샷 JSON (기본: data/hira_*.json 최신)")
    ap.add_argument("--max-pages", type=int, default=30, help="API 질의당 최대 페이지 수")
    ap.add_argument("--base-date", default=dt.date.today().isoformat(), help="기준일(YYYY-MM-DD)")
    ap.add_argument("--api-timeout", type=int, default=API_TIMEOUT, help="API 요청 1회 타임아웃(초)")
    ap.add_argument("--api-retries", type=int, default=API_RETRIES, help="API 요청당 시도 횟수")
    ap.add_argument("--api-budget-min", type=int, default=API_BUDGET_MIN, help="API 수집 전체 시간 예산(분)")
    ap.add_argument("--summary-file", default=os.environ.get("GITHUB_STEP_SUMMARY"), help="요약 마크다운을 덧붙일 파일")
    ap.add_argument("--strict", action="store_true", help="갱신 실패(폴백) 시 종료코드 1 (기본: 항상 0)")
    ap.add_argument("--check", action="store_true", help="prices.json 형식만 검증하고 종료(유효 0 / 무효 1)")
    ap.add_argument("--probe", action="store_true", help="API 원본 응답 일부만 출력하고 종료")
    args = ap.parse_args()
    API_TIMEOUT, API_RETRIES = max(1, args.api_timeout), max(1, args.api_retries)

    if args.check:
        ok, msg = validate_file(args.out)
        print(("OK: " if ok else "INVALID: ") + f"{args.out} - {msg}")
        return 0 if ok else 1

    key = os.environ.get("HIRA_API_KEY", "").strip()
    if args.probe:
        if not key:
            log("HIRA_API_KEY 환경변수가 필요합니다.")
            return 2
        probe(key)
        return 0

    t0 = time.time()
    try:
        outcome = build(args, key)
    except Exception as e:  # noqa: BLE001  - 예상 밖의 오류도 폴백으로 흡수
        err = _mask(f"예상치 못한 오류 {type(e).__name__}: {e}", key)
        log(f"[오류] {err}")
        try:
            outcome = keep_or_sample(args, [err])
        except Exception as e2:  # noqa: BLE001
            log(f"[오류] 폴백 처리도 실패: {type(e2).__name__}: {e2}")
            outcome = make_outcome(args.mode, "kept", "unknown", [err])
    summarize(outcome, args.out, time.time() - t0, args.summary_file)
    return 1 if (args.strict and outcome["status"] != "updated") else 0


if __name__ == "__main__":
    sys.exit(main())
