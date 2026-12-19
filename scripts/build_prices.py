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
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import re
import socket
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

# 비급여진료비정보 서비스 (공공데이터포털 15001700). 오퍼레이션/요청변수는 환경변수로 교체 가능.
API_URL = os.environ.get(
    "HIRA_API_URL",
    "https://apis.data.go.kr/B551182/nonPaymentDamtInfoService/getNonPaymentItemHospList2",
)
API_KEYWORD_PARAM = os.environ.get("HIRA_KEYWORD_PARAM", "npayKorNm")
API_SIDO_PARAM = os.environ.get("HIRA_SIDO_PARAM", "sidoCd")

MIN_API_RECORDS = 50  # 이보다 적으면 API 수집 실패로 간주(필터 미적용/오류 가능성)

# 요청 타임아웃·재시도 (환경변수로 조정 가능).
# apis.data.go.kr 은 정상이면 1~3초 안에 응답한다. 연결 자체가 막힌 환경(해외/클라우드 IP 등)에서는
# 아무리 기다려도 연결되지 않으므로, 긴 타임아웃으로 오래 매달리지 않고 짧은 선행 TCP 확인과
# 짧은 타임아웃·소수 재시도로 빨리 실패하며 원인을 로그에 남긴다. (40초×3회·120초×4회 모두 연결 타임아웃으로 실패한 이력 있음)
API_TIMEOUT = float(os.environ.get("HIRA_TIMEOUT", "30"))
API_RETRIES = int(os.environ.get("HIRA_RETRIES", "3"))
API_CONNECT_TIMEOUT = float(os.environ.get("HIRA_CONNECT_TIMEOUT", "8"))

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
        "unit": "1회 접종 기준 (싱그릭스 등 사백신은 2회 접종)",
        "include": ["대상포진백신", "대상포진예방", "대상포진접종", "싱그릭스", "조스타박스", "스카이조스터"],
        "exclude": ["치료", "신경차단", "통증", "검사"],
        "api_keywords": ["대상포진", "싱그릭스", "조스타박스"],
        "bounds": [40000, 450000],
        "sample": {"avg": 190000, "elast": 0.35, "lo": [0.80, 0.90], "hi": [1.10, 1.30],
                   "hard": [150000, 280000], "basis": "public",
                   "basis_note": "2024년 심평원 공개 싱그릭스 1회 약 16~27만원(보도)"},
    },
    {
        "id": "endoscopy",
        "name": "수면 위·대장내시경",
        "unit": "수면(진정) 추가비용 기준 (내시경 검사비 별도)",
        "include": ["수면내시경", "수면위내시경", "수면대장내시경", "내시경수면", "진정내시경",
                    "수면마취", "수면(진정)", "수면진정", "수면관리", "수면유도"],
        "exclude": ["비수면", "캡슐", "기관지", "복강경", "관절경", "치과", "임플란트"],
        "api_keywords": ["수면내시경", "수면마취", "수면진정"],
        "bounds": [10000, 400000],
        "sample": {"avg": 80000, "elast": 1.0, "lo": [0.45, 0.65], "hi": [1.40, 2.00],
                   "hard": [30000, 200000], "basis": "public",
                   "basis_note": "가격비교 사이트(심평원 공개자료 기반) 지역 평균: 서울 약 10.3만, 경기 약 7.7만, 광주 약 6.0만, 대전 약 5.8만원"},
    },
    {
        "id": "ultrasound",
        "name": "복부·갑상선 초음파",
        "unit": "1회 검사 기준 (비급여 적용 시)",
        "include": ["복부초음파", "갑상선초음파", "갑상샘초음파"],
        "exclude": ["산부", "태아", "임신", "유방", "심장", "경동맥", "치과"],
        "api_keywords": ["복부초음파", "갑상선초음파"],
        "bounds": [20000, 400000],
        "sample": {"avg": 85000, "elast": 0.8, "lo": [0.50, 0.70], "hi": [1.40, 1.90],
                   "hard": [40000, 200000], "basis": "estimate",
                   "basis_note": "일반적으로 알려진 병·의원 가격대를 참고한 추정치(항목별 공개 통계 미확인)"},
    },
    {
        "id": "vitamin",
        "name": "비타민D·영양수액",
        "unit": "1회 기준 (비타민D 검사·영양수액·주사 포함)",
        "include": ["비타민d", "25-oh", "영양수액", "영양주사", "비타민수액", "비타민주사", "마늘주사", "피로회복"],
        "exclude": ["태반", "백옥", "미용", "다이어트", "지방분해", "항암", "임산부"],
        "api_keywords": ["비타민D", "영양수액", "마늘주사"],
        "bounds": [5000, 500000],
        "sample": {"avg": 60000, "elast": 0.9, "lo": [0.30, 0.55], "hi": [1.50, 2.40],
                   "hard": [15000, 250000], "basis": "estimate",
                   "basis_note": "일반적으로 알려진 병·의원 가격대를 참고한 추정치(항목별 공개 통계 미확인)"},
    },
    {
        "id": "pneumo",
        "name": "폐렴구균 예방접종",
        "unit": "1회 접종 기준 (백신 종류에 따라 상이)",
        "include": ["폐렴구균", "프리베나", "뉴모박스", "박스뉴반스", "캡박시브", "pcv", "ppsv"],
        "exclude": ["검사", "항원", "항체", "pcr"],
        "api_keywords": ["폐렴구균", "프리베나", "박스뉴반스"],
        "bounds": [30000, 400000],
        "sample": {"avg": 125000, "elast": 0.4, "lo": [0.65, 0.82], "hi": [1.15, 1.45],
                   "hard": [70000, 220000], "basis": "estimate",
                   "basis_note": "일반적으로 알려진 병·의원 가격대를 참고한 추정치(항목별 공개 통계 미확인)"},
    },
]

# ---------------------------------------------------------------------------
# 지역
# ---------------------------------------------------------------------------
SIDO_ORDER = ["서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종",
              "경기", "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주"]

SIDO_CODE = {  # 심평원 시도코드
    "서울": "110000", "부산": "210000", "인천": "220000", "대구": "230000", "광주": "240000",
    "대전": "250000", "울산": "260000", "경기": "310000", "강원": "320000", "충북": "330000",
    "충남": "340000", "전북": "350000", "전남": "360000", "경북": "370000", "경남": "380000",
    "제주": "390000", "세종": "410000",
}

SIDO_FULL = {
    "서울특별시": "서울", "부산광역시": "부산", "대구광역시": "대구", "인천광역시": "인천",
    "광주광역시": "광주", "대전광역시": "대전", "울산광역시": "울산", "세종특별자치시": "세종",
    "경기도": "경기", "강원도": "강원", "강원특별자치도": "강원", "충청북도": "충북",
    "충청남도": "충남", "전라북도": "전북", "전북특별자치도": "전북", "전라남도": "전남",
    "경상북도": "경북", "경상남도": "경남", "제주특별자치도": "제주", "제주도": "제주",
}

SGG = {
    "서울": "종로구 중구 용산구 성동구 광진구 동대문구 중랑구 성북구 강북구 도봉구 노원구 은평구 서대문구 마포구 양천구 강서구 구로구 금천구 영등포구 동작구 관악구 서초구 강남구 송파구 강동구",
    "부산": "중구 서구 동구 영도구 부산진구 동래구 남구 북구 해운대구 사하구 금정구 강서구 연제구 수영구 사상구 기장군",
    "대구": "중구 동구 서구 남구 북구 수성구 달서구 달성군 군위군",
    "인천": "중구 동구 미추홀구 연수구 남동구 부평구 계양구 서구 강화군 옹진군",
    "광주": "동구 서구 남구 북구 광산구",
    "대전": "동구 중구 서구 유성구 대덕구",
    "울산": "중구 남구 동구 북구 울주군",
    "세종": "세종시",
    "경기": "수원시 성남시 의정부시 안양시 부천시 광명시 평택시 동두천시 안산시 고양시 과천시 구리시 남양주시 오산시 시흥시 군포시 의왕시 하남시 용인시 파주시 이천시 안성시 김포시 화성시 광주시 양주시 포천시 여주시 연천군 가평군 양평군",
    "강원": "춘천시 원주시 강릉시 동해시 태백시 속초시 삼척시 홍천군 횡성군 영월군 평창군 정선군 철원군 화천군 양구군 인제군 고성군 양양군",
    "충북": "청주시 충주시 제천시 보은군 옥천군 영동군 증평군 진천군 괴산군 음성군 단양군",
    "충남": "천안시 공주시 보령시 아산시 서산시 논산시 계룡시 당진시 금산군 부여군 서천군 청양군 홍성군 예산군 태안군",
    "전북": "전주시 군산시 익산시 정읍시 남원시 김제시 완주군 진안군 무주군 장수군 임실군 순창군 고창군 부안군",
    "전남": "목포시 여수시 순천시 나주시 광양시 담양군 곡성군 구례군 고흥군 보성군 화순군 장흥군 강진군 해남군 영암군 무안군 함평군 영광군 장성군 완도군 진도군 신안군",
    "경북": "포항시 경주시 김천시 안동시 구미시 영주시 영천시 상주시 문경시 경산시 의성군 청송군 영양군 영덕군 청도군 고령군 성주군 칠곡군 예천군 봉화군 울진군 울릉군",
    "경남": "창원시 진주시 통영시 사천시 김해시 밀양시 거제시 양산시 의령군 함안군 창녕군 고성군 남해군 하동군 산청군 함양군 거창군 합천군",
    "제주": "제주시 서귀포시",
}
SGG = {k: v.split() for k, v in SGG.items()}

# 샘플 전용: 시도별 상대 지수(경기=1.0)와 가중치(인구 백만 단위 근사)
SAMPLE_SIDO_INDEX = {"서울": 1.33, "부산": 0.92, "대구": 0.90, "인천": 0.97, "광주": 0.78, "대전": 0.75,
                     "울산": 0.88, "세종": 0.75, "경기": 1.00, "강원": 0.82, "충북": 0.80, "충남": 0.82,
                     "전북": 0.78, "전남": 0.78, "경북": 0.80, "경남": 0.85, "제주": 0.90}
SAMPLE_SIDO_WEIGHT = {"서울": 9.4, "부산": 3.3, "대구": 2.4, "인천": 3.0, "광주": 1.4, "대전": 1.4,
                      "울산": 1.1, "세종": 0.4, "경기": 13.6, "강원": 1.5, "충북": 1.6, "충남": 2.1,
                      "전북": 1.8, "전남": 1.8, "경북": 2.6, "경남": 3.3, "제주": 0.7}
SAMPLE_PREMIUM = {("서울", "강남구"), ("서울", "서초구"), ("서울", "송파구"), ("서울", "용산구"),
                  ("경기", "성남시"), ("경기", "과천시"), ("부산", "해운대구"), ("대구", "수성구")}

SOURCE_LABELS = {
    "api": "건강보험심사평가원 비급여진료비정보 (공공데이터포털 data.go.kr)",
    "csv": "건강보험심사평가원 비급여 진료비 정보 파일데이터 (공공데이터포털 data.go.kr)",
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
    "name": ["npayKorNm", "npay_kor_nm", "yadmNpayCdNm", "npayCdNm", "비급여항목명", "비급여명", "항목명", "비급여코드명",
             "요양기관비급여코드명", "비급여한글명", "비급여항목", "항목"],
    "price": ["curAmt", "cur_amt", "금액", "현재금액", "가격", "비급여금액", "현재가"],
    # getNonPaymentItemHospList2(비급여항목병원목록요약)는 현재금액(curAmt) 대신 최소·최대가격만 준다
    "minprice": ["minPrc", "min_prc", "최소가격", "최소비용"],
    "maxprice": ["maxPrc", "max_prc", "최대가격", "최대비용"],
    "sido": ["sidoCdNm", "sido_cd_nm", "sidoNm", "시도", "시도명", "시도코드명"],
    "sgg": ["sgguCdNm", "sggu_cd_nm", "sgguNm", "시군구", "시군구명", "시군구코드명"],
    "hosp": ["yadmNm", "yadm_nm", "요양기관명", "병원명", "의료기관명"],
    "hid": ["ykiho", "암호화요양기호", "요양기호", "요양기관기호"],
    "addr": ["addr", "주소", "요양기관주소"],
    "end": ["adtEndDd", "adt_end_dd", "적용종료일자", "종료일자"],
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
    if not digits:
        # 비급여항목병원목록요약(getNonPaymentItemHospList2)은 최소가격(minPrc)·최대비용(maxPrc)만 제공 → 중간값을 대표가로 사용
        lo = re.sub(r"[^\d]", "", pick(row, "minprice").split(".")[0])
        hi = re.sub(r"[^\d]", "", pick(row, "maxprice").split(".")[0])
        if lo and hi:
            digits = str((int(lo) + int(hi)) // 2)
        else:
            digits = lo or hi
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
class ApiNetworkError(RuntimeError):
    """API 호스트와의 연결/응답 자체가 실패한 경우(타임아웃·연결 오류·5xx)."""


def preflight(url: str = API_URL, timeout: float | None = None) -> None:
    """API 호스트의 TCP 연결만 짧게 확인한다.

    연결 자체가 안 되는 환경(해외/클라우드 IP에서 공공데이터포털 게이트웨이가 응답하지 않는 경우 등)에서는
    요청을 여러 번 되풀이해도 결과가 같으므로, 수집을 시작하기 전에 빨리 실패하고 원인을 알린다.
    """
    u = urllib.parse.urlsplit(url)
    host = u.hostname or ""
    port = u.port or (443 if u.scheme == "https" else 80)
    timeout = API_CONNECT_TIMEOUT if timeout is None else timeout
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return
    except OSError as e:
        raise RuntimeError(
            f"{host}:{port} TCP 연결 실패({e.__class__.__name__}: {e}) — "
            "공공데이터포털 게이트웨이가 이 네트워크(해외·클라우드 IP 등)의 연결을 받지 않을 수 있습니다. "
            "국내 네트워크에서 실행하거나 --mode csv / sample 로 우회하세요."
        ) from e


def api_get(key: str, params: dict, timeout: float | None = None, retries: int | None = None, op: str | None = None) -> tuple[list[dict], int]:
    k = key if "%" in key else urllib.parse.quote(key, safe="")  # 인코딩/디코딩 키 모두 허용
    base = (API_URL.rsplit("/", 1)[0] + "/" + op) if op else API_URL
    url = f"{base}?serviceKey={k}&{urllib.parse.urlencode(params)}"
    timeout = API_TIMEOUT if timeout is None else timeout
    retries = API_RETRIES if retries is None else retries
    last: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "hira-price-widget/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return parse_api_body(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", "replace")[:300]
            except Exception:  # noqa: BLE001
                pass
            # 4xx(키 오류 등)는 다시 보내도 같으므로 바로 실패, 408/429/5xx 만 재시도
            if e.code not in (408, 429) and e.code < 500:
                raise RuntimeError(f"API HTTP {e.code}: {body or e.reason}") from e
            last = e
            log(f" [api] HTTP {e.code} (시도 {attempt}/{retries})")
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last = e
            log(f" [api] 요청 실패 (시도 {attempt}/{retries}, timeout={timeout:g}s): {e}")
        if attempt < retries:
            time.sleep(2 ** attempt)
    raise ApiNetworkError(f"API 요청 실패: {last}")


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
    code = root.findtext(".//resultCode") or "00"
    if code not in ("00", "0"):
        raise RuntimeError(f"API 오류 {code}: {root.findtext('.//resultMsg')}")
    items = [{c.tag: (c.text or "") for c in it} for it in root.iter("item")]
    return items, int(root.findtext(".//totalCount") or 0)


def find_codes(key: str, rows: int = 1000, max_pages: int = 30) -> dict:
    """비급여항목코드조회(16.3월이후)로 5개 항목에 해당하는 비급여 코드(npayCd)를 찾는다."""
    codes: dict[str, dict[str, str]] = {it["id"]: {} for it in ITEMS}
    page = 1
    while True:
        items, total = api_get(key, {"pageNo": page, "numOfRows": rows, "_type": "json"},
                               op="getNonPaymentItemCodeList2")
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

def collect_api(key: str, max_pages: int, rows: int = 1000, budget_min: int = 100, max_codes: int = 25) -> list[dict]:
    """항목코드(itemCd; 비급여코드 npayCd 값)별로 전국 병원 가격을 순차 수집한다. 서버가 느리므로 시간 예산(budget_min) 내에서만 수행."""
    deadline = time.time() + budget_min * 60
    codes = find_codes(key)
    records, seen = [], set()
    net_fail = 0  # 연속 네트워크 실패 횟수 (연결이 끊기면 빈궁하게 재시도하지 않고 중단)
    for it in ITEMS:
        for code, cname in list(codes[it["id"]].items())[:max_codes]:
            page = 1
            while time.time() < deadline:
                try:
                    # 공식 스펙(15001700): getNonPaymentItemHospList2 의 필수 요청변수는 itemCd (npayCd 아님)
                    items, total = api_get(key, {"itemCd": code, "pageNo": page, "numOfRows": rows, "_type": "json"})
                    net_fail = 0
                except ApiNetworkError as e:
                    log(f" ! {code} {cname}: {e}")
                    net_fail += 1
                    if net_fail >= 3:
                        raise ApiNetworkError(f"네트워크 연결 실패 {net_fail}회 연속 — 수집 중단: {e}") from e
                    break
                except RuntimeError as e:
                    log(f" ! {code} {cname}: {e}")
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
    preflight()
    try:
        with urllib.request.urlopen(url, timeout=API_TIMEOUT) as r:
            print("HTTP", r.status)
            print(r.read().decode("utf-8", "replace")[:3000])
    except urllib.error.HTTPError as e:
        print("HTTP", e.code, e.read().decode("utf-8", "replace")[:1500])
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        print("요청 실패:", e)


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
def build_payload(mode: str, agg: dict, base_date: str, extra_note: str = "") -> dict:
    items_meta = []
    for it in ITEMS:
        m = {"id": it["id"], "name": it["name"], "unit": it["unit"]}
        if mode == "sample":
            m["basis"] = it["sample"]["basis"]
            m["basis_note"] = it["sample"]["basis_note"]
        items_meta.append(m)
    notes = {
        "api": "병·의원이 신고한 비급여 가격 기준이며 진찰료·재료비 등은 별도일 수 있습니다.",
        "csv": "병·의원이 신고한 비급여 가격 기준이며 진찰료·재료비 등은 별도일 수 있습니다.",
        "sample": "실제 심평원 수집값이 아닌 참고용 추정 샘플입니다. 정확한 가격은 병원에 확인하세요.",
    }
    return {
        "meta": {
            "mode": mode,
            "is_sample": mode == "sample",
            "base_date": base_date,
            "generated_at": dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime("%Y-%m-%dT%H:%M:%S+09:00"),
            "source_label": SOURCE_LABELS[mode],
            "note": (notes[mode] + (" " + extra_note if extra_note else "")).strip(),
        },
        "items": items_meta,
        "sido_order": SIDO_ORDER,
        "national": agg["national"],
        "regions": agg["regions"],
    }


def write_json(payload: dict, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    kb = out.stat().st_size / 1024
    log(f"저장: {out} ({kb:.1f} KB, mode={payload['meta']['mode']})")


def existing_is_real(out: Path) -> bool:
    try:
        return not json.loads(out.read_text(encoding="utf-8"))["meta"].get("is_sample", True)
    except Exception:
        return False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=["auto", "api", "csv", "sample"], default="auto")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--csv-dir", type=Path, default=DEFAULT_CSV_DIR)
    ap.add_argument("--max-pages", type=int, default=30, help="API 질의당 최대 페이지 수")
    ap.add_argument("--base-date", default=dt.date.today().isoformat(), help="기준일(YYYY-MM-DD)")
    ap.add_argument("--probe", action="store_true", help="API 원본 응답 일부만 출력하고 종료")
    args = ap.parse_args()

    key = os.environ.get("HIRA_API_KEY", "").strip()
    if args.probe:
        if not key:
            log("HIRA_API_KEY 환경변수가 필요합니다.")
            return 2
        probe(key)
        return 0

    def try_api():
        if not key:
            raise RuntimeError("HIRA_API_KEY 미설정")
        preflight()
        log("[api] 수집 시작")
        recs = collect_api(key, args.max_pages)
        agg = aggregate(recs)
        n = sum(v[3] for v in agg["national"].values())
        if n < MIN_API_RECORDS:
            raise RuntimeError(f"유효 기관-항목 {n}건 < {MIN_API_RECORDS} (요청변수/키워드 필터 확인 필요, --probe 참고)")
        return agg

    def try_csv():
        files = list(args.csv_dir.glob("*.csv")) if args.csv_dir.exists() else []
        if not files:
            raise RuntimeError(f"{args.csv_dir} 에 CSV 없음")
        log("[csv] 파싱 시작")
        agg = aggregate(collect_csv(args.csv_dir))
        if not agg["national"]:
            raise RuntimeError("CSV 에서 5개 항목에 매칭되는 행이 없음")
        return agg

    mode = args.mode
    if mode in ("api", "csv"):
        try:
            agg = try_api() if mode == "api" else try_csv()
        except Exception as e:  # noqa: BLE001
            log(f"[{mode}] 실패: {e}")
            return 1
        write_json(build_payload(mode, agg, args.base_date), args.out)
        return 0
    if mode == "sample":
        write_json(build_payload("sample", sample_data(), args.base_date), args.out)
        return 0

    # auto
    errors = []
    if key:
        try:
            write_json(build_payload("api", try_api(), args.base_date), args.out)
            return 0
        except Exception as e:  # noqa: BLE001
            errors.append(f"api: {e}")
            log(f"[auto] API 실패 -> {e}")
            if existing_is_real(args.out):
                log("[auto] 기존 실데이터(prices.json)를 유지합니다 (샘플로 덮어쓰지 않음).")
                return 0
    try:
        write_json(build_payload("csv", try_csv(), args.base_date), args.out)
        return 0
    except Exception as e:  # noqa: BLE001
        errors.append(f"csv: {e}")
        log(f"[auto] CSV 건너뜀 -> {e}")
    write_json(build_payload("sample", sample_data(), args.base_date,
                             extra_note="(자동 fallback: " + "; ".join(errors) + ")"), args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
