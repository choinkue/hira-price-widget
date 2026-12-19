#!/usr/bin/env python3
"""build_prices.py 오프라인 단위 테스트 (표준 라이브러리만 사용, 외부 네트워크 불필요).

  python3 tests/test_build_prices.py

 로컬 가짜 HTTP 서버로 HIRA API(15001700) 응답을 흉내 내 아래를 검증한다.
  - 비급여항목병원목록요약(getNonPaymentItemHospList2) 응답의 minPrc/maxPrc → 중간값 가격 사용
  - 수집 요청이 공식 필수 요청변수 itemCd 를 보내는지 (npayCd 아님)
  - 연결 타임아웃 재시도 / HTTP 4xx 즉시 실패 / preflight 연결 실패 메시지
"""
import importlib.util
import json
import socket
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("build_prices", ROOT / "scripts" / "build_prices.py")
bp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bp)

CODE_LIST = [
    {"npayCd": "ABC123", "npayKorNm": "대상포진백신(싱그릭스)", "cmmtTxt": "", "adtFrDd": "20240101"},
    {"npayCd": "XYZ999", "npayKorNm": "수면내시경(진정)", "cmmtTxt": "", "adtFrDd": "20240101"},
]

HOSP_LIST = {
    "ABC123": [
        {"ykiho": "H1", "yadmNm": "한빛병원", "sidoCdNm": "서울", "sgguCdNm": "강남구",
         "npayKorNm": "대상포진백신(싱그릭스)", "minPrc": "180000", "maxPrc": "220000", "adtEndDd": "99991231"},
        {"ykiho": "H2", "yadmNm": "대구큰병원", "sidoCdNm": "대구", "sgguCdNm": "수성구",
         "npayKorNm": "대상포진백신(싱그릭스)", "minPrc": "240000", "maxPrc": "260000", "adtEndDd": "99991231"},
    ],
}


def _json_resp(items):
    return json.dumps({
        "response": {
            "header": {"resultCode": "00", "resultMsg": "NORMAL SERVICE."},
            "body": {"items": {"item": items}, "numOfRows": len(items), "pageNo": 1, "totalCount": len(items)},
        }
    }, ensure_ascii=False)


class FakeHira(BaseHTTPRequestHandler):
    queries = []
    slow_hits = 0
    err_hits = 0

    def log_message(self, *args):  # 테스트 출력 정리
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):  # 클라이언트가 타임아웃으로 먼저 끊은 경우
            pass

    def do_GET(self):
        u = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        FakeHira.queries.append((u.path, q))
        if u.path.endswith("/slow"):
            FakeHira.slow_hits += 1
            time.sleep(2.5)
            return self._send(200, _json_resp([]))
        if u.path.endswith("/err401"):
            FakeHira.err_hits += 1
            return self._send(401, "SERVICE_KEY_IS_NOT_REGISTERED_ERROR", "text/plain")
        if u.path.endswith("/getNonPaymentItemCodeList2"):
            return self._send(200, _json_resp(CODE_LIST))
        if u.path.endswith("/getNonPaymentItemHospList2"):
            return self._send(200, _json_resp(HOSP_LIST.get(q.get("itemCd", ""), [])))
        return self._send(404, "")


class TestToRecord(unittest.TestCase):
    def test_minmax_midpoint(self):
        rec = bp.to_record({"ykiho": "H1", "yadmNm": "한빛병원", "sidoCdNm": "서울", "sgguCdNm": "강남구",
                            "npayKorNm": "대상포진백신(싱그릭스)", "minPrc": "180000", "maxPrc": "220000",
                            "adtEndDd": "99991231"})
        self.assertEqual(rec, {"item": "shingles", "sido": "서울", "sgg": "강남구", "hosp": "H1", "price": 200000})

    def test_cur_amt_preferred(self):
        rec = bp.to_record({"npayKorNm": "대상포진백신", "curAmt": "199000", "minPrc": "1", "maxPrc": "999999",
                            "sidoCdNm": "서울", "sgguCdNm": "강남구", "yadmNm": "a"})
        self.assertEqual(rec["price"], 199000)

    def test_snake_case_keys(self):
        rec = bp.to_record({"npay_kor_nm": "수면내시경(진정)", "min_prc": "70000", "max_prc": "90000",
                            "sido_cd_nm": "부산", "sggu_cd_nm": "해운대구", "yadm_nm": "x", "adt_end_dd": "99991231"})
        self.assertEqual(rec["price"], 80000)
        self.assertEqual((rec["item"], rec["sido"], rec["sgg"]), ("endoscopy", "부산", "해운대구"))

    def test_no_price_and_expired(self):
        self.assertIsNone(bp.to_record({"npayKorNm": "대상포진백신", "sidoCdNm": "서울", "sgguCdNm": "강남구"}))
        self.assertIsNone(bp.to_record({"npayKorNm": "대상포진백신", "minPrc": "180000", "maxPrc": "220000",
                                        "sidoCdNm": "서울", "sgguCdNm": "강남구", "adtEndDd": "20200101"}))


class TestApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeHira)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.orig_api_url = bp.API_URL

    @classmethod
    def tearDownClass(cls):
        bp.API_URL = cls.orig_api_url
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        FakeHira.queries.clear()
        FakeHira.slow_hits = 0
        FakeHira.err_hits = 0
        bp.API_URL = f"http://127.0.0.1:{self.port}/B551182/nonPaymentDamtInfoService/getNonPaymentItemHospList2"

    def test_collect_api_uses_item_cd_and_parses_minmax(self):
        recs = bp.collect_api("test-key", max_pages=1, rows=1000, budget_min=1)
        hosp_queries = [q for p, q in FakeHira.queries if p.endswith("/getNonPaymentItemHospList2")]
        self.assertTrue(hosp_queries)
        self.assertTrue(all("itemCd" in q and "npayCd" not in q for q in hosp_queries))
        self.assertEqual({q["itemCd"] for q in hosp_queries}, {"ABC123", "XYZ999"})

        agg = bp.aggregate(recs)
        self.assertEqual(agg["national"]["shingles"], [200000, 225000, 250000, 2])
        self.assertEqual(agg["regions"]["shingles"]["서울"]["sgg"]["강남구"], [200000, 200000, 200000, 1])
        self.assertEqual(agg["regions"]["shingles"]["대구"]["all"], [250000, 250000, 250000, 1])

    def test_timeout_retries_then_fails(self):
        bp.API_URL = f"http://127.0.0.1:{self.port}/slow"
        t0 = time.time()
        with self.assertRaises(RuntimeError) as cm:
            bp.api_get("k", {"pageNo": 1}, timeout=0.3, retries=2)
        self.assertIn("API 요청 실패", str(cm.exception))
        self.assertEqual(FakeHira.slow_hits, 2)          # 재시도 횟수만큼만 요청
        self.assertLess(time.time() - t0, 6)

    def test_http_401_fails_immediately(self):
        bp.API_URL = f"http://127.0.0.1:{self.port}/err401"
        with self.assertRaises(RuntimeError) as cm:
            bp.api_get("k", {"pageNo": 1}, timeout=5, retries=3)
        self.assertIn("HTTP 401", str(cm.exception))
        self.assertEqual(FakeHira.err_hits, 1)            # 4xx 는 재시도하지 않음

    def test_preflight_reports_tcp_failure(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        free_port = s.getsockname()[1]
        s.close()
        with self.assertRaises(RuntimeError) as cm:
            bp.preflight(f"http://127.0.0.1:{free_port}/x", timeout=1)
        self.assertIn("TCP 연결 실패", str(cm.exception))

    def test_collect_api_aborts_after_consecutive_network_failures(self):
        orig_get, orig_codes = bp.api_get, bp.find_codes
        calls = {"n": 0}

        def boom(*args, **kwargs):
            calls["n"] += 1
            raise bp.ApiNetworkError("API 요청 실패: timed out")

        bp.api_get = boom
        bp.find_codes = lambda key, **kw: {it["id"]: {"C1": "대상포진백신"} for it in bp.ITEMS}
        try:
            with self.assertRaises(bp.ApiNetworkError) as cm:
                bp.collect_api("k", max_pages=1, budget_min=1)
            self.assertIn("3회 연속", str(cm.exception))
            self.assertEqual(calls["n"], 3)  # 125개 코드를 다 돌지 않고 3회 연속 실패에서 중단
        finally:
            bp.api_get, bp.find_codes = orig_get, orig_codes


if __name__ == "__main__":
    unittest.main(verbosity=2)
