"""build_prices.py 폴백 동작 회귀 테스트 (표준 라이브러리만 사용, 네트워크 불필요).

  python3 -m unittest tests/test_build_prices.py -v

로컬 가짜 API 서버로 '타임아웃 / 쓰레기 응답 / 500 / 인증 오류 / 정상 응답' 을 재현하고,
어떤 경우에도 종료코드 0 + 유효한 prices.json 이 유지되는지(= 워크플로가 실패하지 않는지) 확인한다.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "build_prices.py"
sys.path.insert(0, str(ROOT / "scripts"))
import build_prices as bp  # noqa: E402


# ----------------------------------------------------------------------------- 가짜 API
class FakeApi(BaseHTTPRequestHandler):
    behavior = "ok"  # ok | hang | garbage | http500 | auth401 | xml_auth

    def log_message(self, *a):  # 조용히
        pass

    def _send(self, code: int, body: str, ctype: str = "application/json") -> None:
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        b = type(self).behavior
        if b == "hang":
            time.sleep(8)
            return
        if b == "garbage":
            return self._send(200, "<html><body>Gateway Timeout page</body></html>", "text/html")
        if b == "http500":
            return self._send(500, "boom", "text/plain")
        if b == "auth401":
            return self._send(401, "<OpenAPI_ServiceResponse><cmmMsgHeader><returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR"
                              "</returnAuthMsg><returnReasonCode>30</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>",
                              "application/xml")
        if b == "xml_auth":
            return self._send(200, "<OpenAPI_ServiceResponse><cmmMsgHeader><returnAuthMsg>UNREGISTERED_IP</returnAuthMsg>"
                              "</cmmMsgHeader></OpenAPI_ServiceResponse>", "application/xml")
        # ok: 코드조회 + 항목별 가격 (5개 항목 모두, 항목당 60개 병원)
        names = {"S1": "대상포진백신 접종(싱그릭스)", "E1": "진정내시경환자관리료", "U1": "복부초음파",
                 "T1": "갑상선초음파", "P1": "폐렴구균 예방접종"}
        base = {"S1": 190000, "E1": 80000, "U1": 85000, "T1": 60000, "P1": 125000}
        if "getNonPaymentItemCodeList2" in self.path:
            items = [{"npayKorNm": n, "npayCd": c} for c, n in names.items()]
            return self._send(200, json.dumps({"response": {"header": {"resultCode": "00"},
                                                            "body": {"items": {"item": items}, "totalCount": len(items)}}}))
        code = next((c for c in names if f"npayCd={c}" in self.path), "S1")
        items = [{"npayKorNm": names[code], "curAmt": str(base[code] + i * 1000), "sidoCdNm": "서울",
                  "sgguCdNm": "강남구", "yadmNm": f"테스트의원{i}", "ykiho": f"{code}-{i:04d}"} for i in range(60)]
        return self._send(200, json.dumps({"response": {"header": {"resultCode": "00"},
                                                        "body": {"items": {"item": items}, "totalCount": 60}}}))


class Server:
    def __enter__(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeApi)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/B551182/nonPaymentDamtInfoService/getNonPaymentItemHospList2"
        return self

    def __exit__(self, *a):
        self.httpd.shutdown()
        self.httpd.server_close()


def run(out: Path, *extra: str, key: str | None = "TESTKEY", url: str | None = None, summary: Path | None = None,
        timeout: int = 60) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HIRA_", "GITHUB_STEP"))}
    env["HIRA_RETRY_SLEEP"] = "0.05"
    if key is not None:
        env["HIRA_API_KEY"] = key
    if url:
        env["HIRA_API_URL"] = url
    args = [sys.executable, str(SCRIPT), "--out", str(out), "--csv-dir", str(out.parent / "no-csv"), *extra]
    if summary:
        args += ["--summary-file", str(summary)]
    return subprocess.run(args, env=env, capture_output=True, text=True, timeout=timeout)


def write_real(out: Path) -> dict:
    """'실데이터' 처럼 보이는 유효 prices.json 을 만든다(샘플 payload 의 is_sample 만 뒤집음)."""
    payload = bp.build_payload("sample", bp.sample_data(), "2026-11-01")
    payload["meta"].update(mode="api", is_sample=False, source_label=bp.SOURCE_LABELS["api"])
    out.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return payload


class FallbackTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.out = self.dir / "prices.json"

    def tearDown(self):
        self._tmp.cleanup()

    def assert_valid(self):
        ok, msg = bp.validate_file(self.out)
        self.assertTrue(ok, msg)

    # --- 키 없음 -----------------------------------------------------------
    def test_no_key_mode_api_exits_zero_and_creates_sample_when_missing(self):
        r = run(self.out, "--mode", "api", key=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_valid()
        d = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertTrue(d["meta"]["is_sample"])
        self.assertIn("HIRA_API_KEY 미설정", d["meta"]["note"])
        self.assertIn("::warning", r.stdout)

    def test_no_key_auto_keeps_existing_real_data(self):
        before = write_real(self.out)
        raw = self.out.read_bytes()
        r = run(self.out, "--mode", "auto", key=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.out.read_bytes(), raw, "실데이터가 덮어써졌다")
        self.assertFalse(json.loads(self.out.read_text(encoding="utf-8"))["meta"]["is_sample"])
        self.assertEqual(before["meta"]["base_date"], "2026-11-01")

    def test_empty_key_string_is_treated_as_missing(self):
        r = run(self.out, "--mode", "api", key="")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_valid()

    # --- API 장애 ----------------------------------------------------------
    def test_api_failures_never_fail_and_keep_real_data(self):
        for behavior, expect in [("garbage", "API 요청 실패"), ("http500", "HTTP 500"),
                                 ("auth401", "SERVICE_KEY_IS_NOT_REGISTERED_ERROR"), ("xml_auth", "UNREGISTERED_IP")]:
            with self.subTest(behavior=behavior), Server() as srv:
                FakeApi.behavior = behavior
                write_real(self.out)
                raw = self.out.read_bytes()
                r = run(self.out, "--mode", "api", "--api-timeout", "2", "--api-retries", "2", url=srv.url)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.out.read_bytes(), raw)
                self.assertIn(expect, r.stderr)
                self.assertNotIn("TESTKEY", r.stderr + r.stdout, "API 키가 로그에 노출됨")

    def test_api_timeout_fails_fast_and_exits_zero(self):
        with Server() as srv:
            FakeApi.behavior = "hang"
            write_real(self.out)
            t0 = time.time()
            r = run(self.out, "--mode", "api", "--api-timeout", "1", "--api-retries", "2", url=srv.url)
            elapsed = time.time() - t0
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertLess(elapsed, 15, f"타임아웃 폴백이 너무 느림: {elapsed:.1f}s")
        self.assertIn("timed out", r.stderr)
        self.assertFalse(json.loads(self.out.read_text(encoding="utf-8"))["meta"]["is_sample"])

    def test_connection_refused_exits_zero(self):
        r = run(self.out, "--mode", "api", "--api-timeout", "1", url="http://127.0.0.1:9/x/getNonPaymentItemHospList2")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_valid()

    def test_auto_with_key_and_api_down_falls_back_to_sample_when_nothing_exists(self):
        with Server() as srv:
            FakeApi.behavior = "http500"
            r = run(self.out, "--mode", "auto", "--api-timeout", "1", url=srv.url)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_valid()
        d = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(d["meta"]["mode"], "sample")
        self.assertIn("api:", d["meta"]["note"])

    # --- 깨진 기존 파일 ------------------------------------------------------
    def test_corrupt_existing_file_is_replaced_by_sample(self):
        self.out.write_text("{ not json", encoding="utf-8")
        r = run(self.out, "--mode", "api", key=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_valid()

    # --- 정상 경로 ----------------------------------------------------------
    def test_happy_path_api_writes_real_data(self):
        with Server() as srv:
            FakeApi.behavior = "ok"
            r = run(self.out, "--mode", "api", url=srv.url, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assert_valid()
        d = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(d["meta"]["mode"], "api")
        self.assertFalse(d["meta"]["is_sample"])
        for iid in ("shingles", "endoscopy", "ultrasound", "thyroid", "pneumo"):
            self.assertEqual(d["national"][iid][3], 60, iid)
        self.assertEqual(d["national"]["shingles"][0], 190000)

    def test_partial_item_coverage_is_rejected_and_falls_back(self):
        """5개 항목 중 일부만 수집되면(위젯이 깨짐) 실데이터로 채택하지 않고 기존 데이터를 유지한다."""
        agg = bp.aggregate([{"item": "shingles", "sido": "서울", "sgg": "강남구", "hosp": f"h{i}", "price": 190000}
                            for i in range(80)])
        with self.assertRaises(RuntimeError):
            bp.require_full_coverage(agg)

    def test_sample_mode_still_works(self):
        r = run(self.out, "--mode", "sample", key=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_valid()
        self.assertTrue(json.loads(self.out.read_text(encoding="utf-8"))["meta"]["is_sample"])

    # --- hira 스냅샷 모드 ---------------------------------------------------
    def test_hira_mode_writes_real_data_from_bundled_snapshot(self):
        r = run(self.out, "--mode", "hira", key=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_valid()
        d = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(d["meta"]["mode"], "hira")
        self.assertFalse(d["meta"]["is_sample"])
        self.assertEqual(d["meta"]["pub_ym"], "202608")
        self.assertEqual(d["meta"]["base_date"], "2026-08")
        self.assertEqual([i["id"] for i in d["items"]], ["shingles", "endoscopy", "ultrasound", "thyroid", "pneumo"])
        self.assertIn("전남광주", d["sido_order"])
        for iid in ("shingles", "endoscopy", "ultrasound", "thyroid", "pneumo"):
            n = d["national"][iid]
            self.assertEqual(len(n), 4)
            self.assertGreater(n[3], 100, iid)
            self.assertTrue(n[0] <= n[1] <= n[2], iid)

    def test_hira_mode_missing_snapshot_falls_back_and_exits_zero(self):
        r = run(self.out, "--mode", "hira", "--snapshot", str(self.dir / "nope.json"), key=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_valid()
        self.assertTrue(json.loads(self.out.read_text(encoding="utf-8"))["meta"]["is_sample"])

    def test_hira_snapshot_validates_avg_between_min_max(self):
        snap = bp.load_snapshot(bp.find_snapshot())
        self.assertEqual(snap["meta"]["pub_ym"], "202608")
        for iid, regs in snap["regions"].items():
            for sido, v in regs.items():
                for g, st in v["sgg"].items():
                    self.assertTrue(st[0] <= st[1] <= st[2], f"{iid}/{sido}/{g}: {st}")

    # --- 옵션 ---------------------------------------------------------------
    def test_strict_flag_returns_one_on_fallback(self):
        r = run(self.out, "--mode", "api", "--strict", key=None)
        self.assertEqual(r.returncode, 1)
        self.assert_valid()  # 그래도 파일은 유효해야 한다

    def test_check_flag(self):
        self.assertEqual(run(self.out, "--check", key=None).returncode, 1)  # 없음
        run(self.out, "--mode", "sample", key=None)
        self.assertEqual(run(self.out, "--check", key=None).returncode, 0)
        self.out.write_text("{}", encoding="utf-8")
        self.assertEqual(run(self.out, "--check", key=None).returncode, 1)

    def test_step_summary_file_is_written(self):
        summ = self.dir / "summary.md"
        r = run(self.out, "--mode", "api", key=None, summary=summ)
        self.assertEqual(r.returncode, 0, r.stderr)
        text = summ.read_text(encoding="utf-8")
        for needle in ("갱신 결과", "폴백 사유", "HIRA_API_KEY 미설정", "전국 평균"):
            self.assertIn(needle, text)

    def test_no_tmp_file_left_behind(self):
        run(self.out, "--mode", "sample", key=None)
        self.assertFalse(list(self.dir.glob("*.tmp")))


class UnitTests(unittest.TestCase):
    def test_api_get_masks_key_and_raises_runtimeerror(self):
        old = bp.API_URL
        bp.API_URL = "http://127.0.0.1:9/x/y"
        try:
            with self.assertRaises(RuntimeError) as cm:
                bp.api_get("SECRET-KEY", {}, timeout=1, retries=1)
        finally:
            bp.API_URL = old
        self.assertNotIn("SECRET-KEY", str(cm.exception))

    def test_parse_api_body_errors_are_runtimeerror(self):
        with self.assertRaises(RuntimeError):
            bp.parse_api_body('{"response":{"header":{"resultCode":"99","resultMsg":"x"}}}')


if __name__ == "__main__":
    unittest.main(verbosity=2)
