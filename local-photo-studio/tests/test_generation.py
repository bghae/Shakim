# -*- coding: utf-8 -*-
"""로컬 포토 스튜디오 백엔드 테스트.

모의 Forge + NIM 서버를 localhost 임의 포트에 띄우고, Flask test_client 로
  POST /api/generate  →  (백그라운드 스레드 완료 대기)  →  GET /api/gallery
까지 확인합니다. 실제 Forge·API 키 없이 돌아갑니다.

실행(프로젝트 폴더에서):
    python tests/test_generation.py
"""

import base64
import io
import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# app.py 는 import 할 때 DATA_DIR 를 정합니다. 테스트는 임시 폴더를 씁니다.
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="lps-test-")
os.environ["FORGE_API_URL"] = "http://127.0.0.1:9"      # 각 테스트가 실제 모의 서버로 바꿉니다
os.environ["NVIDIA_API_KEY"] = "test-key"

from PIL import Image                                            # noqa: E402

import app as studio_app                                         # noqa: E402
import forge_client                                              # noqa: E402
import translator                                                # noqa: E402

TRANSLATED_SDXL = "korean woman, white shirt, morning light, film photo, sharp focus"
TRANSLATED_FLUX = "A Korean woman in a white shirt stands in morning light."


def make_png(size=(64, 64), color=(205, 140, 110)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


PNG_BYTES = make_png()
PNG_B64 = base64.b64encode(PNG_BYTES).decode("ascii")


class MockHandler(BaseHTTPRequestHandler):
    """WebUI Forge(/sdapi/v1/*)와 NVIDIA NIM(/v1/chat/completions)을 함께 흉내 냅니다.

    실제 Forge 처럼 GPU 를 하나만 가진 것처럼 동작합니다(gpu_lock) — 생성 요청 두 개가
    동시에 들어오면 두 번째는 첫 번째가 끝날 때까지 기다립니다. 그래서 '우리 쪽에서 요청을
    언제 보냈는지'가 그대로 'Forge 가 언제 일을 시작했는지'가 됩니다.
    """

    def log_message(self, *args):        # 테스트 출력을 조용히
        pass

    # ---- 공통 ----
    def _json(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError:
            return {}

    # ---- GET ----
    def do_GET(self):
        server = self.server
        if self.path.startswith("/sdapi/v1/options"):
            return self._json(200, {"sd_model_checkpoint": "RealVisXL_V5.0_fp16.safetensors"})
        if self.path.startswith("/sdapi/v1/sd-models"):
            return self._json(200, [
                {"title": "sdxl/RealVisXL_V5.0_fp16.safetensors [6a35a78557]"},
                {"title": "flux/flux1-dev-bnb-nf4-v2.safetensors [fef37763b8]"},
            ])
        if self.path.startswith("/sdapi/v1/script-info"):
            return self._json(200, [
                {"name": "dynamic_prompting", "title": "Dynamic Prompts"},
                {"name": "reactor", "title": "ReActor"},
            ])
        return self._json(404, {"detail": "not found"})

    def _forge_generate(self, seed):
        """txt2img/img2img 공통: 도착한 요청 수(inflight)와 실제 처리 중인 수(busy)를 셉니다."""
        server = self.server
        with server.lock:
            server.inflight += 1
            server.inflight_max = max(server.inflight_max, server.inflight)
        try:
            with server.gpu_lock:              # GPU 한 장 → 동시에 한 요청만 처리
                with server.lock:
                    server.busy += 1
                    server.busy_max = max(server.busy_max, server.busy)
                try:
                    if server.delay:
                        time.sleep(server.delay)      # 한 장 만드는 데 걸리는 시간
                    if server.fail_status:
                        return self._json(server.fail_status, {"error": "mock failure"})
                    return self._json(200, {
                        "images": [PNG_B64],
                        "info": json.dumps({"seed": seed, "sd_model_name": "mock"}),
                    })
                finally:
                    with server.lock:
                        server.busy -= 1
        finally:
            with server.lock:
                server.inflight -= 1

    # ---- POST ----
    def do_POST(self):
        server = self.server
        if self.path.startswith("/sdapi/v1/txt2img"):
            body = self._read_body()
            server.payloads.append(body)
            return self._forge_generate(12345)
        if self.path.startswith("/sdapi/v1/img2img"):
            body = self._read_body()
            server.img2img_payloads.append(body)
            return self._forge_generate(777)
        if self.path.startswith("/v1beta/models/") and self.path.endswith(":generateContent"):
            body = self._read_body()
            server.gemini_calls.append(body)
            return self._json(200, {
                "candidates": [{"content": {"parts": [{"text": TRANSLATED_SDXL}]},
                                "finishReason": "STOP"}],
            })
        if self.path.startswith("/v1/chat/completions"):
            body = self._read_body()
            server.nim_calls.append(body)
            text = TRANSLATED_FLUX if "FLUX.1" in json.dumps(body.get("messages", [])) else TRANSLATED_SDXL
            return self._json(200, {
                "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
            })
        return self._json(404, {"detail": "not found"})


class GenerationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
        cls.server.payloads = []
        cls.server.img2img_payloads = []
        cls.server.nim_calls = []
        cls.server.gemini_calls = []
        cls.server.fail_status = 0
        cls.server.lock = threading.Lock()
        cls.server.gpu_lock = threading.Lock()      # 실제 Forge 처럼 한 번에 한 장
        cls.server.delay = 0.0                      # 한 장 생성에 걸리는 시간(초)
        cls.server.busy = 0
        cls.server.busy_max = 0
        cls.server.inflight = 0
        cls.server.inflight_max = 0
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = "http://127.0.0.1:%d" % cls.server.server_address[1]
        os.environ["FORGE_API_URL"] = cls.base
        translator.NIM_BASE_URL = cls.base + "/v1"
        cls.client = studio_app.app.test_client()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.server.payloads.clear()
        self.server.img2img_payloads.clear()
        self.server.nim_calls.clear()
        self.server.gemini_calls.clear()
        self.server.fail_status = 0
        self.server.delay = 0.0
        self.server.busy = 0
        self.server.busy_max = 0
        self.server.inflight = 0
        self.server.inflight_max = 0

    # ------------------------------------------------------------------
    def _generate(self, client=None, **body):
        body.setdefault("options", {"bg": ["bg-03"]})
        body.setdefault("prompt", "카페 창가에 앉은 여성, 아침 자연광")
        body.setdefault("ref", {"id": "none", "label": "참조 없음"})
        body.setdefault("model_type", "sdxl")
        body.setdefault("translator", "nim")
        body.setdefault("restore_face", "None")
        response = (client or self.client).post("/api/generate", json=body)
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        data = response.get_json()
        self.assertTrue(data["ok"])
        return data["item"]["id"]

    def _find_item(self, gid):
        """ 갤러리 목록에서 그 카드를 찾습니다. 같은 초에 만든 줄이 많으면 목록 밖으로 밀릴 수 있어 DB 도 봅니다."""
        payload = self.client.get("/api/gallery?limit=60").get_json()
        item = next((x for x in payload["items"] if x["id"] == gid), None)
        if item:
            return item
        conn = studio_app.db()
        try:
            row = conn.execute("SELECT * FROM gallery WHERE id=?", (gid,)).fetchone()
        finally:
            conn.close()
        return studio_app.gallery_json(row) if row else None

    def _wait(self, gid, timeout=20):
        deadline = time.time() + timeout
        item = None
        while time.time() < deadline:
            item = self._find_item(gid)
            if item and item["status"] in ("done", "error"):
                return item
            time.sleep(0.1)
        self.fail("생성이 끝나지 않았습니다: %s" % item)

    # ------------------------------------------------------------------
    def test_status_reports_forge_and_reactor(self):
        data = self.client.get("/api/status").get_json()
        self.assertTrue(data["forge_ok"], data)
        self.assertTrue(data["reactor"]["found"])
        self.assertEqual(data["reactor"]["name"], "reactor")
        self.assertTrue(data["keys"]["nim"])
        # 대기열: 몇 건이 밀려 있는지, 워커를 몇 개로 돌리는지
        self.assertEqual(data["queue"]["waiting"], 0)
        self.assertEqual(data["queue"]["workers"], 1)      # 기본은 단일 워커
        self.assertEqual(data["queue"]["alive"], 1)

    def test_generate_without_reactor(self):
        gid = self._generate()
        item = self._wait(gid)

        self.assertEqual(item["status"], "done", item.get("memo"))
        self.assertTrue(item["image"].startswith("api/image/"))
        self.assertTrue(item["english_prompt"].startswith("korean woman"))
        self.assertIn("SDXL", item["memo"])
        self.assertIn("ReActor 없음", item["memo"])

        payload = self.server.payloads[-1]
        self.assertNotIn("alwayson_scripts", payload)
        self.assertEqual(payload["sampler_name"], "DPM++ 2M")
        self.assertEqual(payload["scheduler"], "Karras")
        self.assertEqual(payload["steps"], 28)
        self.assertNotIn("distilled_cfg_scale", payload)
        # 체크포인트는 해시 붙은 원본 title 로 해석되어야 한다
        self.assertEqual(payload["override_settings"]["sd_model_checkpoint"],
                         "sdxl/RealVisXL_V5.0_fp16.safetensors [6a35a78557]")

        image = self.client.get("/" + item["image"])
        self.assertEqual(image.status_code, 200)
        self.assertEqual(image.mimetype, "image/png")

    def test_generate_with_reactor_default_none(self):
        gid = self._generate(ref={"id": "portrait", "label": "기준 초상화",
                                  "url": "assets/ref-portrait.jpg",
                                  "file": "shakim_portrait_v3.png"})
        item = self._wait(gid)
        self.assertEqual(item["status"], "done", item.get("memo"))
        self.assertIn("ReActor None", item["memo"])

        payload = self.server.payloads[-1]
        scripts = payload.get("alwayson_scripts") or {}
        self.assertIn("reactor", scripts)
        args = scripts["reactor"]["args"]
        self.assertEqual(len(args), 21)
        self.assertTrue(args[1])                       # Enable
        self.assertEqual(args[2], "0")                 # source face
        self.assertEqual(args[3], "0")                 # target face
        self.assertEqual(args[4], "inswapper_128.onnx")
        self.assertEqual(args[5], "None")              # Restore Face
        expected = base64.b64encode((ROOT / "assets" / "ref-portrait.jpg").read_bytes()).decode()
        self.assertEqual(args[0], expected)            # 헤더 없는 순수 base64

    def test_reactor_codeformer_option(self):
        gid = self._generate(restore_face="CodeFormer",
                             ref={"id": "portrait", "label": "기준 초상화",
                                  "url": "assets/ref-portrait.jpg"})
        self._wait(gid)
        args = self.server.payloads[-1]["alwayson_scripts"]["reactor"]["args"]
        self.assertEqual(args[5], "CodeFormer")

    def test_flux_preset_and_prompt_style(self):
        gid = self._generate(model_type="flux")
        item = self._wait(gid)
        self.assertEqual(item["status"], "done", item.get("memo"))
        self.assertIn("Flux.1", item["memo"])

        payload = self.server.payloads[-1]
        self.assertEqual(payload["sampler_name"], "Euler")
        self.assertEqual(payload["scheduler"], "Simple")
        self.assertEqual(payload["steps"], 20)
        self.assertEqual(payload["cfg_scale"], 1.0)
        self.assertEqual(payload["distilled_cfg_scale"], 3.5)
        self.assertEqual(payload["override_settings"]["sd_model_checkpoint"],
                         "flux/flux1-dev-bnb-nf4-v2.safetensors [fef37763b8]")
        # flux 는 자연어 문장 쪽 지시문을 써야 한다
        system = self.server.nim_calls[-1]["messages"][0]["content"]
        self.assertIn("FLUX.1", system)

    def test_external_default_request_uses_flux_without_reactor(self):
        # 밖에서 부를 때의 기본값: 플럭스 NF4 + 참조 없음 + restore_face='off' → ReActor 가 붙지 않는다.
        gid = self._generate(model_type="flux", ref={"id": "none", "label": "참조 없음"},
                             restore_face="off")
        item = self._wait(gid)
        self.assertEqual(item["status"], "done", item.get("memo"))
        self.assertIn("Flux.1", item["memo"])
        self.assertIn("ReActor 없음(적용 안 함)", item["memo"])

        payload = self.server.payloads[-1]
        self.assertNotIn("alwayson_scripts", payload)      # 참조가 없고 off 라 ReActor 미적용
        self.assertEqual(payload["override_settings"]["sd_model_checkpoint"],
                         "flux/flux1-dev-bnb-nf4-v2.safetensors [fef37763b8]")
        self.assertEqual(payload["steps"], 20)
        self.assertEqual(payload["cfg_scale"], 1.0)
        self.assertEqual(payload["distilled_cfg_scale"], 3.5)

    def test_translator_none_uses_prompt_as_is(self):
        gid = self._generate(translator="none", prompt="a woman in a white shirt, morning light")
        item = self._wait(gid)
        self.assertEqual(item["status"], "done", item.get("memo"))
        self.assertEqual(item["english_prompt"], "a woman in a white shirt, morning light")
        self.assertEqual(self.server.nim_calls, [])
        self.assertEqual(self.server.gemini_calls, [])

    def test_gemini_translator(self):
        os.environ["GEMINI_API_KEY"] = "test-key"
        translator.GEMINI_BASE_URL = self.base
        try:
            gid = self._generate(translator="gemini")
            item = self._wait(gid)
            self.assertEqual(item["status"], "done", item.get("memo"))
            self.assertIn("Gemini", item["memo"])
            self.assertTrue(item["english_prompt"].startswith("korean woman"))
            self.assertEqual(len(self.server.gemini_calls), 1)
            self.assertEqual(self.server.nim_calls, [])
            call = self.server.gemini_calls[0]
            self.assertIn("SDXL", call["systemInstruction"]["parts"][0]["text"])
            self.assertEqual(call["contents"][0]["parts"][0]["text"], "카페 창가에 앉은 여성, 아침 자연광")
        finally:
            translator.GEMINI_BASE_URL = "https://generativelanguage.googleapis.com"

    def test_forge_failure_marks_error(self):
        self.server.fail_status = 500
        gid = self._generate()
        item = self._wait(gid)
        self.assertEqual(item["status"], "error")
        self.assertIn("생성 실패", item["memo"])

    def test_generate_returns_generating_immediately(self):
        data = self.client.post("/api/generate", json={
            "options": {}, "prompt": "테스트", "ref": {"id": "none"},
            "model_type": "sdxl", "translator": "none",
        }).get_json()
        self.assertEqual(data["item"]["status"], "generating")
        self.assertEqual(data["settings"]["model_type"], "sdxl")
        self._wait(data["item"]["id"])

    def test_uploaded_ref_image_is_used_for_reactor(self):
        data_url = "data:image/png;base64," + PNG_B64
        added = self.client.post("/api/refs", json={"label": "내 사진", "data_url": data_url}).get_json()
        self.assertTrue(added["ok"], added)
        ref = {"id": added["item"]["id"], "label": "내 사진", "url": added["item"]["url"]}

        gid = self._generate(ref=ref)
        item = self._wait(gid)
        self.assertEqual(item["status"], "done", item.get("memo"))
        args = self.server.payloads[-1]["alwayson_scripts"]["reactor"]["args"]
        self.assertEqual(args[0], PNG_B64)

    # ------------------------------------------------------------------
    # 5. ReActor '적용 안 함(off)'
    # ------------------------------------------------------------------
    def test_reactor_off_skips_alwayson_scripts(self):
        gid = self._generate(restore_face="off",
                             ref={"id": "portrait", "label": "기준 초상화",
                                  "url": "assets/ref-portrait.jpg"})
        item = self._wait(gid)
        self.assertEqual(item["status"], "done", item.get("memo"))
        payload = self.server.payloads[-1]
        self.assertNotIn("alwayson_scripts", payload)
        self.assertIn("적용 안 함", item["memo"])

    def test_reactor_off_keeps_restore_face_setting(self):
        settings = studio_app._generation_settings({"restore_face": "off"})
        self.assertEqual(settings["restore_face"], "off")
        settings = studio_app._generation_settings({"restore_face": "이상한값"})
        self.assertIn(settings["restore_face"], ("None", "CodeFormer"))

    # ------------------------------------------------------------------
    # 6. 엔진 생성 옵션(해상도·CFG·Steps·Seed·Negative)
    # ------------------------------------------------------------------
    def test_engine_params_are_forwarded_to_forge(self):
        gid = self._generate(width=832, height=1216, cfg_scale=7.5, steps=34,
                             seed=777, negative="blurry, low quality")
        item = self._wait(gid)
        self.assertEqual(item["status"], "done", item.get("memo"))
        payload = self.server.payloads[-1]
        self.assertEqual((payload["width"], payload["height"]), (832, 1216))
        self.assertEqual(payload["cfg_scale"], 7.5)
        self.assertEqual(payload["steps"], 34)
        self.assertEqual(payload["seed"], 777)
        self.assertEqual(payload["negative_prompt"], "blurry, low quality")
        self.assertIn("832x1216", item["memo"])

    def test_sdxl_never_sends_distilled_cfg(self):
        gid = self._generate(distilled_cfg_scale=5.0)
        self._wait(gid)
        self.assertNotIn("distilled_cfg_scale", self.server.payloads[-1])

    def test_flux_distilled_cfg_override(self):
        gid = self._generate(model_type="flux", distilled_cfg_scale=4.0, cfg_scale=1.2,
                             steps=16, width=832, height=1216, negative="")
        self._wait(gid)
        payload = self.server.payloads[-1]
        self.assertEqual(payload["distilled_cfg_scale"], 4.0)
        self.assertEqual(payload["cfg_scale"], 1.2)
        self.assertEqual(payload["steps"], 16)
        self.assertEqual(payload["negative_prompt"], "")

    def test_engine_defaults_per_model(self):
        sdxl = studio_app._generation_settings({"model_type": "sdxl"})
        self.assertEqual((sdxl["steps"], sdxl["cfg_scale"]), (28, 6.0))
        self.assertIsNone(sdxl["distilled_cfg_scale"])
        self.assertIn("lowres", sdxl["negative"])
        flux = studio_app._generation_settings({"model_type": "flux"})
        self.assertEqual((flux["steps"], flux["cfg_scale"], flux["distilled_cfg_scale"]), (20, 1.0, 3.5))
        self.assertEqual(flux["negative"], "")

    def test_engine_params_are_clamped(self):
        settings = studio_app._generation_settings({
            "width": 5000, "height": 100, "steps": 999, "cfg_scale": -3,
            "count": 99, "seed": "abc"})
        self.assertEqual(settings["width"], 2048)
        self.assertEqual(settings["height"], 256)
        self.assertEqual(settings["steps"], 150)
        self.assertEqual(settings["cfg_scale"], 0.0)
        self.assertEqual(settings["count"], 8)
        self.assertEqual(settings["seed"], -1)
        self.assertEqual(settings["width"] % 8, 0)
        self.assertEqual(studio_app._generation_settings({"count": 0})["count"], 1)

    # ------------------------------------------------------------------
    # 9. 한 번에 여러 장(count)
    # ------------------------------------------------------------------
    def test_batch_count_makes_separate_cards_with_one_translation(self):
        before = self.server.nim_calls[:]
        data = self.client.post("/api/generate", json={
            "options": {}, "prompt": "배치 테스트", "ref": {"id": "none"},
            "model_type": "sdxl", "translator": "nim", "restore_face": "None",
            "seed": 500, "count": 3,
        }).get_json()
        self.assertTrue(data["ok"], data)
        self.assertEqual(len(data["items"]), 3)
        self.assertEqual(len({it["id"] for it in data["items"]}), 3)
        self.assertTrue(all(it["status"] == "generating" for it in data["items"]))
        self.assertEqual(data["settings"]["count"], 3)
        for idx, it in enumerate(data["items"], start=1):
            self.assertIn("(%d/3)" % idx, it["title"])

        finished = [self._wait(it["id"]) for it in data["items"]]
        self.assertTrue(all(f["status"] == "done" for f in finished), finished)
        self.assertEqual(len(self.server.payloads), 3)
        self.assertEqual([p["seed"] for p in self.server.payloads], [500, 501, 502])
        self.assertEqual(len(self.server.nim_calls) - len(before), 1)   # 번역은 1회만
        self.assertTrue(all(f["image"] for f in finished))

    def test_batch_random_seed_stays_minus_one(self):
        data = self.client.post("/api/generate", json={
            "options": {}, "prompt": "랜덤 배치", "ref": {"id": "none"},
            "model_type": "sdxl", "translator": "none", "seed": -1, "count": 2,
        }).get_json()
        self.assertEqual(len(data["items"]), 2)
        for it in data["items"]:
            self._wait(it["id"])
        self.assertEqual([p["seed"] for p in self.server.payloads[-2:]], [-1, -1])

    # ------------------------------------------------------------------
    # 9-1. 회차를 연달아 보내기(랜덤 배치 개편) — 서버가 동시 요청을 받아 주는지
    # ------------------------------------------------------------------
    def test_repeated_requests_are_accepted_and_do_not_share_rows(self):
        """랜덤 배치가 회차마다 다른 client_id 로 연달아 던질 수 있어야 합니다.

        /api/generate 는 요청을 대기열에 넣고 바로 응답하므로(스레드 하나씩) 거절도, 줄 겹침도 없습니다.
        """
        ids = []
        for i in range(5):
            data = self.client.post("/api/generate", json={
                "client_id": "cbatch-b%d" % (i + 1),
                "options": {}, "prompt": "연속 %d" % (i + 1), "ref": {"id": "none"},
                "model_type": "sdxl", "translator": "none", "count": 1,
            }).get_json()
            self.assertTrue(data["ok"], data)                     # 거절되지 않습니다
            self.assertEqual(data["item"]["status"], "generating")   # 바로 돌려줍니다
            ids.append(data["item"]["id"])
        self.assertEqual(len(set(ids)), 5)                          # 회차마다 다른 줄
        rows = [x for x in self.client.get("/api/gallery?limit=200").get_json()["items"]
                if x["id"] in ids]
        self.assertEqual(len(rows), 5)                              # 서로 덮어쓰지 않음
        for gid in ids:
            self.assertEqual(self._wait(gid)["status"], "done")

    def test_same_client_id_reuses_a_pending_row_so_rounds_use_their_own(self):
        """서버는 같은 client_id 의 pending 줄을 재사용합니다 — 배치가 회차마다 client_id 를 나누는 이유."""
        def make(cid):
            return self.client.post("/api/gallery", json={
                "client_id": cid, "status": "pending", "options": {}, "prompt": "p",
            }).get_json()["item"]

        first = make("cdup")
        second = make("cdup")
        self.assertEqual(first["id"], second["id"])       # 같은 pending 줄을 고쳐 씀
        other = make("cdup-b2")                            # 회차마다 다른 client_id
        self.assertNotEqual(first["id"], other["id"])     # 새 줄
        for gid in (first["id"], other["id"]):
            self.client.post("/api/gallery/" + gid, json={"status": "done"})   # 뒤 테스트를 위해 정리

    # ------------------------------------------------------------------
    # 8. 프리셋은 '저장'할 때만 목록에 추가
    # ------------------------------------------------------------------
    def test_seed_presets_are_examples_not_saved(self):
        """첫 실행에 깔리는 예시 6개는 '저장된 프리셋'이 아니라 '예시(saved=0)'여야 한다."""
        old_path = studio_app.DB_PATH
        studio_app.DB_PATH = os.path.join(tempfile.mkdtemp(prefix="lps-seed-"), "studio.db")
        try:
            studio_app.init_db()
            conn = studio_app.db()
            try:
                studio_app.seed(conn)
                rows = conn.execute("SELECT id, saved FROM presets ORDER BY sort").fetchall()
                self.assertEqual([r["id"] for r in rows],
                                 ["p_01", "p_02", "p_03", "p_04", "p_05", "p_06"])
                self.assertTrue(all(r["saved"] == 0 for r in rows), [(r["id"], r["saved"]) for r in rows])
                # 저장 버튼을 누르기 전에는 saved 목록이 비어 있다
                self.assertEqual(self.client.get("/api/presets?saved=1").get_json()["items"], [])
                self.assertEqual(len(self.client.get("/api/presets?saved=0").get_json()["items"]), 6)
            finally:
                conn.close()
        finally:
            studio_app.DB_PATH = old_path

    def test_generate_never_adds_a_preset(self):
        before = [p["id"] for p in self.client.get("/api/presets").get_json()["items"]]
        gid = self._generate()
        self._wait(gid)
        after = [p["id"] for p in self.client.get("/api/presets").get_json()["items"]]
        self.assertEqual(before, after)

    def test_preset_appears_only_after_explicit_save(self):
        created = self.client.post("/api/presets", json={
            "name": "테스트 저장 프리셋", "category": "내 프리셋",
            "options": {"bg": ["bg-03"], "shot": ["shot-02"]},
        }).get_json()
        self.assertTrue(created["ok"], created)
        self.assertTrue(created["item"]["saved"])
        saved_ids = [p["id"] for p in self.client.get("/api/presets?saved=1").get_json()["items"]]
        self.assertIn(created["item"]["id"], saved_ids)
        examples = self.client.get("/api/presets?saved=0").get_json()["items"]
        self.assertNotIn(created["item"]["id"], [p["id"] for p in examples])
        # 생성 요청을 해도 저장된 프리셋 목록은 그대로
        gid = self._generate()
        self._wait(gid)
        saved_after = [p["id"] for p in self.client.get("/api/presets?saved=1").get_json()["items"]]
        self.assertEqual(saved_ids, saved_after)

    def test_editing_an_example_preset_marks_it_saved(self):
        examples = self.client.get("/api/presets?saved=0").get_json()["items"]
        if not examples:
            self.skipTest("예시 프리셋이 없습니다")
        pid = examples[-1]["id"]          # p_01 은 다른 테스트가 먼저 고칠 수 있어 끝에서 고른다
        updated = self.client.post("/api/presets/%s" % pid, json={"name": "내가 고친 예시"}).get_json()
        self.assertTrue(updated["ok"], updated)
        self.assertTrue(updated["item"]["saved"])

    # ------------------------------------------------------------------
    # NIM_MAX_TOKENS 환경변수
    # ------------------------------------------------------------------
    def test_nim_max_tokens_env_override(self):
        old = os.environ.get("NIM_MAX_TOKENS")
        os.environ["NIM_MAX_TOKENS"] = "10240"
        try:
            self.assertEqual(translator.nim_max_tokens(), 10240)
            gid = self._generate()
            self._wait(gid)
            self.assertEqual(self.server.nim_calls[-1]["max_tokens"], 10240)
        finally:
            if old is None:
                os.environ.pop("NIM_MAX_TOKENS", None)
            else:
                os.environ["NIM_MAX_TOKENS"] = old

    def test_nim_max_tokens_falls_back_on_bad_value(self):
        old = os.environ.get("NIM_MAX_TOKENS")
        try:
            os.environ["NIM_MAX_TOKENS"] = "abc"
            self.assertEqual(translator.nim_max_tokens(), translator.NIM_DEFAULT_MAX_TOKENS)
            os.environ["NIM_MAX_TOKENS"] = "0"
            self.assertEqual(translator.nim_max_tokens(), translator.NIM_DEFAULT_MAX_TOKENS)
            os.environ.pop("NIM_MAX_TOKENS", None)
            self.assertEqual(translator.nim_max_tokens(), translator.NIM_DEFAULT_MAX_TOKENS)
        finally:
            if old is None:
                os.environ.pop("NIM_MAX_TOKENS", None)
            else:
                os.environ["NIM_MAX_TOKENS"] = old

    # ------------------------------------------------------------------
    # img2img — /sdapi/v1/img2img · 변형 강도 · 밑그림 비율 자동 · 다중 장수
    # ------------------------------------------------------------------
    def _img2img(self, client=None, **body):
        payload = {
            "prompt": "카페 창가에 앉은 여성, 노을 조명으로",
            "source": {"kind": "ref", "id": "portrait", "label": "기준 초상화"},
            "ref": {"id": "none", "label": "참조 없음"},
            "model_type": "sdxl",
            "translator": "nim",
            "restore_face": "None",
            "size": "auto",
            "denoising_strength": 0.5,
            "count": 1,
        }
        payload.update(body)
        response = (client or self.client).post("/api/img2img", json=payload)
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        data = response.get_json()
        self.assertTrue(data["ok"], data)
        return data

    def test_img2img_calls_img2img_endpoint_with_pure_base64(self):
        data = self._img2img()
        item = self._wait(data["item"]["id"])
        self.assertEqual(item["status"], "done", item.get("memo"))
        self.assertTrue(item["image"].startswith("api/image/"))
        self.assertTrue(item["english_prompt"].startswith("korean woman"))
        # 메모에 img2img 와 강도가 남는다
        self.assertIn("img2img (강도 0.50)", item["memo"])
        self.assertIn("SDXL", item["memo"])
        self.assertIn("밑그림 비율 자동", item["memo"])

        self.assertEqual(self.server.payloads, [])          # txt2img 는 부르지 않는다
        payload = self.server.img2img_payloads[-1]
        expected = base64.b64encode((ROOT / "assets" / "ref-portrait.jpg").read_bytes()).decode()
        self.assertEqual(payload["init_images"], [expected])
        self.assertEqual(payload["denoising_strength"], 0.5)
        self.assertEqual(payload["resize_mode"], 0)
        self.assertIs(payload["include_init_images"], False)
        self.assertEqual(payload["steps"], 28)
        self.assertNotIn("distilled_cfg_scale", payload)   # SDXL
        self.assertEqual(payload["override_settings"]["sd_model_checkpoint"],
                         "sdxl/RealVisXL_V5.0_fp16.safetensors [6a35a78557]")
        self.assertEqual(self.client.get("/" + item["image"]).status_code, 200)

    def test_img2img_upload_source_uses_pure_base64(self):
        data_url = "data:image/png;base64," + PNG_B64
        data = self._img2img(source={"kind": "upload", "data_url": data_url, "label": "밑그림"})
        item = self._wait(data["item"]["id"])
        self.assertEqual(item["status"], "done", item.get("memo"))
        payload = self.server.img2img_payloads[-1]
        self.assertEqual(payload["init_images"], [PNG_B64])   # data URL 헤더가 없어야 한다

    def test_img2img_gallery_source_uses_saved_image(self):
        # seed 갤러리(g_01)는 assets/ 사진을 가리킨다
        row = None
        for candidate in ("g_01", "g_02"):
            payload = self.client.get("/api/gallery?limit=40").get_json()
            row = next((x for x in payload["items"] if x["id"] == candidate), None)
            if row:
                break
        self.assertIsNotNone(row, "seed 갤러리 항목을 찾지 못했습니다")
        data = self._img2img(source={"kind": "gallery", "id": row["id"], "label": row["title"]})
        item = self._wait(data["item"]["id"])
        self.assertEqual(item["status"], "done", item.get("memo"))
        name = row["image"].split("/")[-1]
        expected = base64.b64encode((ROOT / "assets" / name).read_bytes()).decode()
        self.assertEqual(self.server.img2img_payloads[-1]["init_images"], [expected])

    def test_img2img_denoising_strength_reaches_forge_and_is_clamped(self):
        data = self._img2img(denoising_strength=0.35)
        self._wait(data["item"]["id"])
        self.assertEqual(self.server.img2img_payloads[-1]["denoising_strength"], 0.35)

        low = studio_app._img2img_settings({"denoising_strength": 0.01})
        self.assertEqual(low["denoising_strength"], 0.05)
        high = studio_app._img2img_settings({"denoising_strength": 2})
        self.assertEqual(high["denoising_strength"], 0.95)
        step = studio_app._img2img_settings({"denoising_strength": 0.37})
        self.assertEqual(step["denoising_strength"], 0.35)     # 0.05 단위로 맞춤
        default = studio_app._img2img_settings({})
        self.assertEqual(default["denoising_strength"], 0.50)
        bad = studio_app._img2img_settings({"denoising_strength": "abc"})
        self.assertEqual(bad["denoising_strength"], 0.50)

    def test_img2img_auto_size_keeps_source_ratio(self):
        # 400x600 (2:3) 밑그림 → 64의 배수이면서 2:3 비율인 크기로 보낸다
        png = make_png((400, 600))
        data_url = "data:image/png;base64," + base64.b64encode(png).decode()
        data = self._img2img(source={"kind": "upload", "data_url": data_url}, size="auto")
        item = self._wait(data["item"]["id"])
        self.assertEqual(item["status"], "done", item.get("memo"))
        payload = self.server.img2img_payloads[-1]
        expected = forge_client.auto_img2img_size(400, 600)
        self.assertEqual((payload["width"], payload["height"]), expected)
        self.assertEqual(expected, (704, 1024))
        self.assertIn("704x1024", item["memo"])

    def test_img2img_explicit_size_is_used(self):
        data = self._img2img(size="832x1216")
        item = self._wait(data["item"]["id"])
        payload = self.server.img2img_payloads[-1]
        self.assertEqual((payload["width"], payload["height"]), (832, 1216))
        self.assertNotIn("밑그림 비율 자동", item["memo"])

    def test_img2img_reactor_on_and_off(self):
        data = self._img2img(ref={"id": "portrait", "label": "기준 초상화",
                                 "url": "assets/ref-portrait.jpg"}, restore_face="None")
        item = self._wait(data["item"]["id"])
        self.assertIn("ReActor None", item["memo"])
        args = self.server.img2img_payloads[-1]["alwayson_scripts"]["reactor"]["args"]
        self.assertEqual(len(args), 21)
        expected = base64.b64encode((ROOT / "assets" / "ref-portrait.jpg").read_bytes()).decode()
        self.assertEqual(args[0], expected)

        data = self._img2img(ref={"id": "portrait", "label": "기준 초상화",
                                 "url": "assets/ref-portrait.jpg"}, restore_face="off")
        item = self._wait(data["item"]["id"])
        self.assertIn("적용 안 함", item["memo"])
        self.assertNotIn("alwayson_scripts", self.server.img2img_payloads[-1])

    def test_img2img_flux_sends_distilled_cfg(self):
        data = self._img2img(model_type="flux")
        item = self._wait(data["item"]["id"])
        payload = self.server.img2img_payloads[-1]
        self.assertEqual(payload["distilled_cfg_scale"], 3.5)
        self.assertEqual(payload["sampler_name"], "Euler")
        self.assertIn("Flux.1", item["memo"])

    def test_img2img_batch_count_one_translation(self):
        before = len(self.server.nim_calls)
        data = self._img2img(count=3, seed=400)
        self.assertEqual(len(data["items"]), 3)
        for idx, it in enumerate(data["items"], start=1):
            self.assertIn("(%d/3)" % idx, it["title"])
        finished = [self._wait(it["id"]) for it in data["items"]]
        self.assertTrue(all(f["status"] == "done" for f in finished), finished)
        self.assertEqual(len(self.server.img2img_payloads), 3)
        self.assertEqual([p["seed"] for p in self.server.img2img_payloads], [400, 401, 402])
        self.assertEqual(len(self.server.nim_calls) - before, 1)   # 번역은 1회만
        # 모두 같은 밑그림으로 만든다
        inits = {tuple(p["init_images"]) for p in self.server.img2img_payloads}
        self.assertEqual(len(inits), 1)
        self.assertTrue(all(f["image"] for f in finished))

    def test_img2img_requires_source_and_prompt(self):
        no_source = self.client.post("/api/img2img", json={"prompt": "바꿔 줘"})
        self.assertEqual(no_source.status_code, 400)
        self.assertEqual(no_source.get_json()["error"], "source_required")

        empty_prompt = self.client.post("/api/img2img", json={
            "prompt": "   ", "source": {"kind": "ref", "id": "portrait"}})
        self.assertEqual(empty_prompt.status_code, 400)
        self.assertEqual(empty_prompt.get_json()["error"], "prompt_required")
        self.assertEqual(self.server.img2img_payloads, [])

    def test_img2img_translator_none_uses_prompt_as_is(self):
        before = len(self.server.nim_calls)
        data = self._img2img(translator="none", prompt="same pose, golden hour light")
        item = self._wait(data["item"]["id"])
        self.assertEqual(item["english_prompt"], "same pose, golden hour light")
        self.assertEqual(len(self.server.nim_calls), before)
        self.assertEqual(self.server.img2img_payloads[-1]["prompt"], "same pose, golden hour light")

    def test_img2img_forge_failure_marks_error(self):
        self.server.fail_status = 500
        data = self._img2img()
        item = self._wait(data["item"]["id"])
        self.assertEqual(item["status"], "error")
        self.assertIn("img2img", item["memo"])

    # ------------------------------------------------------------------
    # 생성 대기열(단일 워커) — 랜덤 배치로 요청이 몰려도 Forge 에는 1건씩
    # ------------------------------------------------------------------
    def test_forge_sees_one_request_at_a_time_when_requests_pour_in(self):
        """t2i·i2i 를 한꺼번에 여러 건 보내도 Forge 모의 서버에는 동시에 1건만 갑니다."""
        self.server.delay = 0.3                       # 한 장 0.3초 걸리는 셈
        ids = []
        lock = threading.Lock()

        def send(kind, n):
            client = studio_app.app.test_client()     # 스레드마다 자기 클라이언트
            if kind == "t2i":
                gid = self._generate(client=client, prompt="동시 %d" % n, translator="none")
            else:
                gid = self._img2img(client=client, prompt="동시 변형 %d" % n, translator="none")["item"]["id"]
            with lock:
                ids.append((kind, gid))

        threads = [threading.Thread(target=send, args=(("t2i", "i2i")[i % 2], i))
                   for i in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(15)
        self.assertEqual(len(ids), 4, "동시에 보낸 요청이 도중에 실패했습니다")

        for _kind, gid in ids:
            self.assertEqual(self._wait(gid, timeout=30)["status"], "done")

        # Forge 입장에서 요청이 겹치지 않았다 = 보낸 순간과 시작한 순간이 같다
        self.assertEqual(self.server.inflight_max, 1)
        self.assertEqual(self.server.busy_max, 1)
        self.assertEqual(len(self.server.payloads), 2)          # t2i 2건
        self.assertEqual(len(self.server.img2img_payloads), 2)  # i2i 2건
        workers = [t for t in threading.enumerate() if t.name.startswith("forge-worker")]
        self.assertEqual(len(workers), 1)                       # 워커는 하나(기본값 1)

    def test_timeout_counts_from_actual_start_not_from_queueing(self):
        """뒤 요청의 Forge 타임아웃은 '대기열에 들어온 때'가 아니라 '실행을 시작한 때'부터 흐릅니다.

        두 장을 합친 시간(1.2×2=2.4초)이 타임아웃(2초)보다 길어도, 각 장이 타임아웃 안에 끝나면 둘 다 성공해야 합니다.
        (예전처럼 요청마다 스레드를 띄우면, 둘째 요청은 기다리는 시간까지 세어 2초에 ReadTimeout 이 납니다.)
        """
        timeout = 2
        old_timeout = studio_app.GENERATION_TIMEOUT
        studio_app.GENERATION_TIMEOUT = timeout
        self.server.delay = 1.2                       # 한 장 1.2초 (타임아웃 2초 안)
        try:
            first = self._generate(prompt="첫 장", translator="none")
            second = self._generate(prompt="둘째 장", translator="none")
            started = time.time()
            first_item = self._wait(first, timeout=30)
            second_item = self._wait(second, timeout=30)
            elapsed = time.time() - started
        finally:
            studio_app.GENERATION_TIMEOUT = old_timeout

        self.assertEqual(first_item["status"], "done", first_item.get("memo"))
        self.assertEqual(second_item["status"], "done", second_item.get("memo"))
        self.assertGreater(elapsed, timeout)          # 둘을 합치면 타임아웃보다 오래 걸린다
        self.assertEqual(self.server.inflight_max, 1)

    def test_worker_keeps_running_after_an_unexpected_job_failure(self):
        """작업 하나가 예상 밖 예외로 터져도 워커는 살아서 다음 작업을 처리합니다."""
        def boom(_job):
            raise RuntimeError("일부러 낸 오류")

        studio_app.JOB_HANDLERS["boom-test"] = boom
        gid = "g_boomtest"
        try:
            conn = studio_app.db()
            try:
                conn.execute(
                    "INSERT OR REPLACE INTO gallery(id,client_id,title,memo,status,favorite,"
                    "options,prompt,created_at,updated_at,mode) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (gid, "", "터지는 작업", "", "generating", 0, "{}", "",
                     studio_app.now_iso(), studio_app.now_iso(), "t2i"))
                conn.commit()
            finally:
                conn.close()
            studio_app.enqueue_job("boom-test", {"gid": gid, "gids": [gid]})
            item = self._wait(gid)
            self.assertEqual(item["status"], "error")
            self.assertIn("일부러 낸 오류", item["memo"])      # 카드에 이유가 남습니다
        finally:
            studio_app.JOB_HANDLERS.pop("boom-test", None)

        following = self._generate(prompt="다음 작업", translator="none")
        self.assertEqual(self._wait(following)["status"], "done")   # 워커는 살아 있습니다

    # ------------------------------------------------------------------
    # 갤러리 생성 방식 표시 — 카드의 T2I / I2I 배지
    # ------------------------------------------------------------------
    def test_img2img_card_has_no_title_prefix_and_mode_is_i2i(self):
        prompt = "카페 창가에 앉은 여성, 노을 조명으로"
        data = self._img2img(prompt=prompt)
        self.assertEqual(data["item"]["title"], prompt)          # 제목에 img2img 를 붙이지 않는다
        self.assertEqual(data["item"]["mode"], "i2i")
        item = self._wait(data["item"]["id"])
        self.assertEqual(item["title"], prompt)
        self.assertEqual(item["mode"], "i2i")
        self.assertIn("img2img (강도 0.50)", item["memo"])       # 강도 같은 정보는 메모에 남는다

        # 제목을 따로 보내면 그 제목을 그대로 쓰고, 앞에 img2img 를 덧붙이지 않는다
        named = self._img2img(title="노을 변주")
        self._wait(named["item"]["id"])
        self.assertEqual(named["item"]["title"], "노을 변주")
        self.assertEqual(named["item"]["mode"], "i2i")

        # 갤러리 목록 API 도 같은 mode 를 준다
        payload = self.client.get("/api/gallery?limit=200").get_json()
        row = next(x for x in payload["items"] if x["id"] == item["id"])
        self.assertEqual(row["mode"], "i2i")

    def test_img2img_batch_titles_keep_numbering_without_prefix(self):
        data = self._img2img(prompt="노을 조명으로", count=2)
        for idx, it in enumerate(data["items"], start=1):
            self.assertEqual(it["title"], "노을 조명으로 (%d/2)" % idx)
            self.assertEqual(it["mode"], "i2i")
        for it in data["items"]:
            self.assertEqual(self._wait(it["id"])["status"], "done")

    def test_txt2img_card_mode_is_t2i(self):
        data = self.client.post("/api/generate", json={
            "options": {"bg": ["bg-03"]}, "prompt": "아침 창가의 여성",
            "ref": {"id": "none", "label": "참조 없음"}, "model_type": "sdxl",
            "translator": "nim", "restore_face": "None"}).get_json()
        self.assertEqual(data["item"]["mode"], "t2i")
        self.assertNotIn("img2img", data["item"]["title"])
        item = self._wait(data["item"]["id"])
        self.assertEqual(item["mode"], "t2i")

    def test_legacy_img2img_rows_are_recognized(self):
        """mode 칼럼이 없던 때 저장된 줄(NULL)도 제목·메모의 img2img 로 I2I 로 읽어야 한다."""
        conn = studio_app.db()
        try:
            stamp = "2026-12-01T10:00:00+09:00"
            for gid, title, memo in (
                    ("g_legacy_i2i", "img2img · 옛 카드", "img2img (강도 0.40) · SDXL"),
                    ("g_legacy_i2i_b", "img2img 변형", ""),
                    ("g_legacy_t2i", "홈웨어 소파 스냅", "SDXL · NIM · ReActor 없음")):
                conn.execute(
                    "INSERT OR REPLACE INTO gallery(id,client_id,title,memo,status,favorite,image,ref,"
                    "options,prompt,created_at,updated_at,mode) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                    (gid, "", title, memo, "done", 0, None, None, "{}", "", stamp, stamp))
            conn.commit()
        finally:
            conn.close()
        try:
            rows = {x["id"]: x for x in self.client.get("/api/gallery?limit=200").get_json()["items"]}
            self.assertEqual(rows["g_legacy_i2i"]["mode"], "i2i")
            self.assertEqual(rows["g_legacy_i2i_b"]["mode"], "i2i")
            self.assertEqual(rows["g_legacy_t2i"]["mode"], "t2i")
            self.assertEqual(rows["g_01"]["mode"], "t2i")      # 처음 깔리는 예시 사진
        finally:
            conn = studio_app.db()
            try:
                conn.execute("DELETE FROM gallery WHERE id LIKE 'g_legacy_%'")
                conn.commit()
            finally:
                conn.close()

    def test_init_db_adds_mode_column_and_backfills_old_rows(self):
        """mode 칼럼이 없는 예전 DB 를 열면 칼럼이 붙고, 옛 img2img 줄이 i2i 로 채워진다."""
        import sqlite3
        old_path = studio_app.DB_PATH
        path = os.path.join(tempfile.mkdtemp(prefix="lps-legacy-db-"), "studio.db")
        conn = sqlite3.connect(path)
        conn.executescript(
            "CREATE TABLE gallery (id TEXT PRIMARY KEY, client_id TEXT, title TEXT, memo TEXT,"
            " status TEXT, favorite INTEGER DEFAULT 0, image TEXT, ref TEXT, options TEXT,"
            " prompt TEXT, created_at TEXT, updated_at TEXT);"
            "INSERT INTO gallery(id,title,memo,status) VALUES"
            "('g_old_i2i','img2img · 옛 카드','img2img (강도 0.40) · SDXL','done'),"
            "('g_old_t2i','홈웨어 소파 스냅','SDXL · NIM','done');")
        conn.commit()
        conn.close()
        try:
            studio_app.DB_PATH = path
            studio_app.init_db()
            conn = studio_app.db()
            try:
                modes = {r["id"]: r["mode"] for r in conn.execute("SELECT id, mode FROM gallery")}
            finally:
                conn.close()
        finally:
            studio_app.DB_PATH = old_path
        self.assertEqual(modes, {"g_old_i2i": "i2i", "g_old_t2i": "t2i"})


class GalleryModeUnitTest(unittest.TestCase):
    """gallery_mode()/gallery_json() 의 생성 방식 판별(서버 없이)."""

    def test_explicit_mode_wins_then_legacy_title_and_memo(self):
        mode = studio_app.gallery_mode
        self.assertEqual(mode({"mode": "i2i", "title": "홈웨어", "memo": ""}), "i2i")
        self.assertEqual(mode({"mode": "T2I", "title": "img2img · 옛 카드", "memo": ""}), "t2i")
        self.assertEqual(mode({"mode": None, "title": "img2img · 옛 카드", "memo": ""}), "i2i")
        self.assertEqual(mode({"mode": "", "title": "홈웨어", "memo": "img2img (강도 0.40)"}), "i2i")
        self.assertEqual(mode({"title": "홈웨어", "memo": "SDXL · NIM"}), "t2i")   # mode 칼럼이 없던 DB
        self.assertEqual(mode({"title": "홈웨어", "memo": ""}), "t2i")


class Img2ImgUnitTest(unittest.TestCase):
    """img2img 페이로드·밑그림 비율 계산 단위 테스트(서버 없이)."""

    def test_auto_size_is_multiple_of_64_and_keeps_ratio(self):
        for width, height in ((1024, 1024), (400, 600), (600, 400), (832, 1216),
                              (1920, 1080), (1080, 1920), (900, 1600)):
            size_w, size_h = forge_client.auto_img2img_size(width, height)
            self.assertEqual(size_w % 64, 0, (width, height, size_w, size_h))
            self.assertEqual(size_h % 64, 0, (width, height, size_w, size_h))
            long_edge = max(size_w, size_h)
            self.assertGreaterEqual(long_edge, 1024)
            self.assertLessEqual(long_edge, 1216)
            # 세로/가로 방향이 뒤집히지 않고, 비율도 20% 안에서 유지된다
            self.assertEqual(size_h >= size_w, height >= width, (width, height, size_w, size_h))
            want = width / float(height)
            got = size_w / float(size_h)
            self.assertLess(abs(got - want) / want, 0.2, (width, height, size_w, size_h))

    def test_auto_size_defaults(self):
        self.assertEqual(forge_client.auto_img2img_size(1024, 1024), (1024, 1024))
        self.assertEqual(forge_client.auto_img2img_size(0, 0), (1024, 1024))
        self.assertEqual(forge_client.auto_img2img_size(None, None), (1024, 1024))
        self.assertEqual(forge_client.auto_img2img_size(1216, 832), (1024, 704))

    def test_build_img2img_payload_sdxl_vs_flux(self):
        sdxl = forge_client.build_img2img_payload(
            "a woman, golden hour", "sdxl", "QUJD", 0.55,
            checkpoint="sdxl/RealVisXL_V5.0_fp16.safetensors [6a35a78557]",
            width=704, height=1024, steps=30, cfg=5.5, seed=42)
        self.assertEqual(sdxl["init_images"], ["QUJD"])
        self.assertEqual(sdxl["denoising_strength"], 0.55)
        self.assertEqual(sdxl["resize_mode"], 0)
        self.assertEqual((sdxl["width"], sdxl["height"]), (704, 1024))
        self.assertEqual(sdxl["steps"], 30)
        self.assertEqual(sdxl["cfg_scale"], 5.5)
        self.assertEqual(sdxl["seed"], 42)
        self.assertNotIn("distilled_cfg_scale", sdxl)
        self.assertEqual(sdxl["sampler_name"], "DPM++ 2M")

        flux = forge_client.build_img2img_payload("a woman.", "flux", "QUJD")
        self.assertEqual(flux["distilled_cfg_scale"], 3.5)
        self.assertEqual(flux["cfg_scale"], 1.0)
        self.assertEqual(flux["sampler_name"], "Euler")
        self.assertEqual(flux["denoising_strength"], 0.5)     # 기본값

    def test_build_img2img_payload_strips_data_url_and_reactor(self):
        args = forge_client.build_reactor_args("RkFLRQ==", "None")
        payload = forge_client.build_img2img_payload(
            "a woman.", "sdxl", "data:image/png;base64,QUJD", 0.4,
            reactor_args=args, script_name="reactor")
        self.assertEqual(payload["init_images"], ["QUJD"])
        self.assertEqual(payload["alwayson_scripts"]["reactor"]["args"], args)
        with self.assertRaises(forge_client.ForgeError):
            forge_client.build_img2img_payload("a woman.", "sdxl", "", 0.4)


class QueueUnitTest(unittest.TestCase):
    """생성 대기열 — GENERATION_WORKERS 파싱과 카드 상태 정합성(서버 없이)."""

    def test_generation_workers_defaults_to_one(self):
        parse = studio_app.generation_workers
        self.assertEqual(parse({}), 1)
        self.assertEqual(parse({"GENERATION_WORKERS": ""}), 1)
        self.assertEqual(parse({"GENERATION_WORKERS": "   "}), 1)
        for bad in ("abc", "0", "-3", "1.5", "2개"):
            self.assertEqual(parse({"GENERATION_WORKERS": bad}), 1, bad)
        self.assertEqual(parse({"GENERATION_WORKERS": "2"}), 2)
        self.assertEqual(parse({"GENERATION_WORKERS": " 4 "}), 4)
        self.assertEqual(parse({"GENERATION_WORKERS": "16"}), 16)
        self.assertEqual(parse({"GENERATION_WORKERS": "99"}), 16)      # 상한 16
        self.assertEqual(studio_app.GENERATION_WORKERS, 1)            # 이 테스트 환경의 기본값

    def test_worker_count_follows_the_setting(self):
        old = studio_app.GENERATION_WORKERS
        try:
            studio_app.GENERATION_WORKERS = 3
            studio_app._ensure_worker()
            self.assertEqual(len(studio_app.alive_workers()), 3)
            studio_app._ensure_worker()                 # 여러 번 불러도 늘지 않습니다
            self.assertEqual(len(studio_app.alive_workers()), 3)
        finally:
            studio_app.GENERATION_WORKERS = old
            studio_app.shutdown_workers()               # 테스트가 늘린 워커 정리
            studio_app._ensure_worker()                 # 기본(1개)으로 되돌림
        self.assertEqual(len(studio_app.alive_workers()), 1)

    def test_enqueue_rejects_an_unknown_kind(self):
        with self.assertRaises(ValueError):
            studio_app.enqueue_job("nope", {"gid": "g_none"})

    def test_touch_gallery_refreshes_only_cards_still_waiting(self):
        """워커가 작업을 시작할 때 그 카드들의 updated_at 만 지금으로 올립니다."""
        old = "2026-12-01T10:00:00+09:00"
        conn = studio_app.db()
        try:
            for gid, status in (("g_q_touch", "generating"), ("g_q_done", "done")):
                conn.execute(
                    "INSERT OR REPLACE INTO gallery(id,client_id,title,memo,status,favorite,"
                    "options,prompt,created_at,updated_at,mode) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (gid, "", gid, "", status, 0, "{}", "", old, old, "t2i"))
            conn.commit()
        finally:
            conn.close()
        try:
            studio_app._touch_gallery(["g_q_touch", "g_q_done", "g_q_missing"])
            conn = studio_app.db()
            try:
                rows = {r["id"]: r for r in conn.execute(
                    "SELECT id, status, updated_at FROM gallery WHERE id LIKE 'g_q_%'")}
            finally:
                conn.close()
        finally:
            conn = studio_app.db()
            try:
                conn.execute("DELETE FROM gallery WHERE id LIKE 'g_q_%'")
                conn.commit()
            finally:
                conn.close()
        self.assertGreater(rows["g_q_touch"]["updated_at"], old)        # 기다린 카드는 지금으로
        self.assertEqual(rows["g_q_touch"]["status"], "generating")     # 상태는 그대로(생성 중)
        self.assertEqual(rows["g_q_done"]["updated_at"], old)           # 끝난 카드는 건드리지 않음


class CatalogAndPromptTest(unittest.TestCase):
    """2·3번 — 칩 그룹 순서와 인물 묘사(desc) 사용."""

    def test_default_catalog_follows_prompt_order(self):
        keys = [g["key"] for g in studio_app.DEFAULT_CATALOG_IDS]
        self.assertEqual(keys, studio_app.CATALOG_ORDER)
        self.assertEqual(keys[:3], ["shot", "subject", "pose"])

    def test_assemble_puts_shot_first_and_uses_desc(self):
        cat = studio_app.DEFAULT_CATALOG_IDS
        text = studio_app.assemble(
            {"subject": ["subject-01"], "shot": ["shot-05"], "bg": ["bg-03"],
             "pose": ["pose-01"]}, cat)
        self.assertTrue(text.startswith("구도는 눈높이 전신."), text)
        self.assertIn("긴 흑갈색 웨이브 머리", text)      # 인물 묘사(desc)
        self.assertNotIn("김비서 (기본)", text)          # 제목(text)은 넣지 않는다
        self.assertLess(text.index("구도는"), text.index("인물은"))
        self.assertLess(text.index("인물은"), text.index("포즈는"))
        self.assertLess(text.index("포즈는"), text.index("배경은"))
        # 끝에는 아무 문장도 덧붙지 않는다(참조 유지 문장 제거)
        self.assertNotIn("참조 이미지의 얼굴과 체형", text)
        self.assertTrue(text.endswith("배경은 카페 창가."), text)

    def test_assemble_ends_with_the_chip_prompt_only(self):
        """회귀 — 칩 조합 프롬프트 끝에 사족(참조 유지 문장)을 붙이지 않는다."""
        cat = studio_app.DEFAULT_CATALOG_IDS
        opts = {g["key"]: [g["chips"][0]["id"]] for g in cat}
        text = studio_app.assemble(opts, cat)
        self.assertNotIn("참조 이미지의 얼굴과 체형", text)
        self.assertNotIn("자연스럽고 고화질로", text)
        self.assertTrue(text.endswith("질감과 마감은 실사 스냅(필름)."), text)
        # 질감을 고르지 않아도 마지막은 고른 칩 문장 그대로
        opts.pop("texture")
        text = studio_app.assemble(opts, cat)
        self.assertTrue(text.endswith("조명은 이른 새벽(블루아워)."), text)
        self.assertNotIn("참조 이미지의 얼굴과 체형", text)
        # 아무것도 고르지 않으면 '김비서 화보.' 한 문장뿐
        self.assertEqual(studio_app.assemble({}, cat), "김비서 화보.")

    def test_old_catalog_is_reordered_in_place(self):
        old_order = ("subject", "bg", "style", "color", "material",
                     "pose", "shot", "mood", "light", "texture")
        by_key = {g["key"]: g for g in studio_app.DEFAULT_CATALOG_IDS}
        old_cat = []
        for i, key in enumerate(old_order):
            group = dict(by_key[key])
            group["order"] = i
            old_cat.append(group)
        conn = studio_app.db()
        try:
            studio_app.jset(conn, "catalog", old_cat)
            conn.commit()
            got = studio_app.catalog(conn)
            self.assertEqual([g["key"] for g in got][:3], ["shot", "subject", "pose"])
            self.assertEqual([g["key"] for g in got], studio_app.CATALOG_ORDER)
            # 두 번째 읽기에서도 순서가 유지된다(저장됨)
            again = studio_app.catalog(studio_app.db())
            self.assertEqual([g["key"] for g in again], studio_app.CATALOG_ORDER)
        finally:
            conn.close()

    def test_unknown_group_is_kept_after_known_ones(self):
        by_key = {g["key"]: g for g in studio_app.DEFAULT_CATALOG_IDS}
        cat = [dict(by_key["bg"]), dict(by_key["subject"]),
               {"key": "mygroup", "label": "내 그룹", "hint": "", "order": 2,
                "chips": [{"id": "mygroup-01", "text": "테스트"}]}]
        ordered = studio_app._ordered_groups(cat)
        self.assertEqual([g["key"] for g in ordered], ["subject", "bg", "mygroup"])
        self.assertEqual([g["order"] for g in ordered], [0, 1, 2])


# ---------------------------------------------------------------------------
# 화면(index.html) 기능 — 브라우저가 없으니 마크업·스크립트 구조로 확인합니다.
#   1) 랜덤 배치  2) 라이트박스 자동 재생  3) t2i / i2i 소문자 배지
# ---------------------------------------------------------------------------
HTML_TEXT = (ROOT / "index.html").read_text(encoding="utf-8")
HTML_SCRIPT = "\n".join(re.findall(r"<script\b[^>]*>(.*?)</script>", HTML_TEXT, re.S | re.I))
ADMIN_TEXT = (ROOT / "admin.html").read_text(encoding="utf-8")
ADMIN_SCRIPT = "\n".join(re.findall(r"<script\b[^>]*>(.*?)</script>", ADMIN_TEXT, re.S | re.I))


def js_function_in(src, name):
    """인라인 스크립트에서 `function 이름(...){ ... }` 본문을 잘라 옵니다(들여쓰기 기준)."""
    m = re.search(r"function %s\(.*?\n  \}" % re.escape(name), src, re.S)
    if not m:
        raise AssertionError("%s 함수를 찾지 못했습니다" % name)
    return m.group(0)


def js_function(name):
    """메인 화면(index.html) 인라인 스크립트의 함수 본문."""
    return js_function_in(HTML_SCRIPT, name)


def admin_function(name):
    """관리자 페이지(admin.html) 인라인 스크립트의 함수 본문."""
    return js_function_in(ADMIN_SCRIPT, name)


class RandomBatchUiTest(unittest.TestCase):
    """랜덤 배치: 랜덤 버튼 줄 맨 오른쪽 + 직접 입력 횟수 + 회당 1장 연속 전송 + 진행 표시·중단."""

    @staticmethod
    def actions_row():
        start = HTML_TEXT.index('id="btnRandom"')
        end = HTML_TEXT.index("</div>", HTML_TEXT.index('id="btnRandomBatch"', start))
        return HTML_TEXT[start:end]

    def test_controls_sit_at_the_right_end_of_the_random_row(self):
        row = self.actions_row()
        self.assertIn('class="randbatch"', row)
        self.assertIn('id="batchCount"', row)
        self.assertIn('id="btnRandomBatch"', row)
        # 랜덤·전체 해제·잠금 표기보다 오른쪽
        self.assertGreater(row.index('class="randbatch"'), row.index('id="btnClear"'))
        self.assertGreater(row.index('class="randbatch"'), row.index('id="lockNote"'))
        # 횟수 입력이 버튼 앞(왼쪽)
        self.assertGreater(row.index('id="btnRandomBatch"'), row.index('id="batchCount"'))
        # 줄의 오른쪽 끝에 붙는 것은 CSS 몫
        css = re.search(r"\.randbatch\{[^}]*\}", HTML_TEXT).group(0)
        self.assertIn("margin-left:auto", css.replace(" ", ""))

    def test_count_is_a_free_input_with_preset_candidates_and_default_5(self):
        tag = re.search(r'<input[^>]*id="batchCount"[^>]*>', HTML_TEXT).group(0)
        self.assertIn('list="batchCountList"', tag)     # 후보 목록은 datalist 로
        self.assertIn('value="5"', tag)                  # 기본 5회
        self.assertIn('inputmode="numeric"', tag)
        self.assertIsNone(re.search(r'<select[^>]*id="batchCount"', HTML_TEXT),
                          "횟수는 select 가 아니라 직접 입력(input + datalist)이어야 합니다")
        spies = re.search(r'<datalist id="batchCountList">(.*?)</datalist>', HTML_TEXT, re.S).group(1)
        values = [int(v) for v in re.findall(r'value="(\d+)"', spies)]
        self.assertEqual(values, [1, 2, 3, 4, 5, 10, 20, 30, 40, 50, 60, 70, 80, 90])
        self.assertNotIn(100, values, "100은 후보에서 뺐습니다")

    def test_entered_count_is_clamped_to_1_and_99(self):
        self.assertIn("var BATCH_MAX = 99", HTML_SCRIPT)
        body = js_function("batchCountValue")
        self.assertIn('/^[0-9]+$/', body)        # 문자·공백·소수점은 정수가 아님
        self.assertIn("n = 1", body)            # 빈칸·0·음수는 1로 보정
        self.assertIn("n > BATCH_MAX", body)    # 상한 초과는 막고
        self.assertIn("n = BATCH_MAX", body)
        self.assertIn("회로 맞췄어요", body)     # 안내 문구

    def test_entered_count_drives_progress_total_and_stop(self):
        start = js_function("startOrStopBatch")
        self.assertIn("batchCountValue(true)", start)    # 화면에서 직접 넣은 값을 그대로 씁니다
        self.assertIn("beginBatch(n, null)", start)      # 시작은 버튼과 외부 호출이 같은 함수로
        self.assertIn("batch.total = n", js_function("beginBatch"))
        ui = js_function("updateBatchUi")
        self.assertIn("' / ' + batch.total", ui)        # n / N 진행 표시
        self.assertIn("Math.max(batch.total - batch.sent, 0)", ui)
        self.assertIn("'중단'", ui)                      # 진행 중에는 같은 버튼이 중단
        self.assertIn("requestBatchStop()", start)       # 중단은 횟수와 무관하게 동작
        self.assertIn("batch.cancel = true", js_function("requestBatchStop"))

    def test_progress_counts_requests_sent_not_images_generating(self):
        ui = js_function("updateBatchUi")
        self.assertIn("' 요청 보냄'", ui)                 # '생성 중'이 아니라 보낸 요청 수
        self.assertNotIn("' 생성 중", ui)
        self.assertIn("'건 요청 완료'", ui)              # 끝나면 사실대로 안내
        self.assertIn("' · 대기열에서 생성 중'", ui)
        self.assertIn("' · 실패 '", ui)                 # 실패한 요청은 따로 셉니다
        self.assertIn("batch.sent - batch.failed", ui)

    def test_stop_leaves_where_it_stopped(self):
        ui = js_function("updateBatchUi")
        self.assertIn("' 에서 중단'", ui)
        done = js_function("finishBatch")
        self.assertIn("'에서 멈췄어요", done)
        self.assertIn("{ requested: total, sent: ok, failed: failed }", done)   # 외부 호출에 결과 전달

    def test_each_round_reshuffles_then_sends_without_waiting(self):
        self.assertEqual(HTML_SCRIPT.count("function shuffleRandom("), 1, "랜덤 재선택은 한 곳에만")
        # 랜덤 버튼도 같은 재선택 함수를 씁니다(복붙 금지)
        self.assertRegex(HTML_SCRIPT,
                         r"\$\('#btnRandom'\)\.onclick = function\(\)\{\s*shuffleRandom\(\)")
        round_fn = js_function("runBatchRound")
        self.assertIn("buildGenerateBody(1, batchClientId(round))", round_fn)   # 회당 1장
        self.assertLess(round_fn.index("shuffleRandom();"),
                        round_fn.index("buildGenerateBody(1, batchClientId(round))"))
        # 완료 감시 없이 바로 다음 회차 — 갤러리 폴링·회차 타임아웃은 배치 경로에서 사라졌습니다
        self.assertNotIn("waitForItemDone", HTML_SCRIPT)
        self.assertNotIn("BATCH_ITEM_TIMEOUT", HTML_SCRIPT)
        self.assertNotIn("api/gallery?limit=20", round_fn)
        self.assertLess(round_fn.index("batchClientId(round)"),
                        round_fn.index("setTimeout(runBatchRound, batchGapMs()"))
        self.assertIn("mergeGalleryItems(", round_fn)      # 보낸 카드는 바로 갤러리로
        self.assertIn("extendBatchPoll()", round_fn)

    def test_rounds_are_only_a_few_hundred_ms_apart(self):
        self.assertIn("var BATCH_GAP_MIN = 300", HTML_SCRIPT)
        self.assertIn("var BATCH_GAP_MAX = 400", HTML_SCRIPT)
        gap = js_function("batchGapMs")
        self.assertIn("BATCH_GAP_MIN", gap)
        self.assertIn("BATCH_GAP_MAX - BATCH_GAP_MIN", gap)

    def test_each_round_uses_its_own_client_id(self):
        body = js_function("buildGenerateBody")
        self.assertIn("function buildGenerateBody(count, cid)", body)
        self.assertIn("client_id: cid || clientId", body)     # 인자가 있으면 그 값을
        cid = js_function("batchClientId")
        self.assertIn("'-b' + n", cid)
        self.assertIn("clientId.slice(0, 48)", cid)          # 서버가 64자로 자르므로 그 안에서
        self.assertIn("buildGenerateBody(count)", js_function("onGenerate"))   # 수동 생성은 그대로

    def test_failures_are_counted_and_a_streak_stops_the_loop(self):
        round_fn = js_function("runBatchRound")
        self.assertIn("batch.failed += 1", round_fn)
        self.assertIn("batch.streak += 1", round_fn)
        self.assertIn("BATCH_FAIL_STREAK", round_fn)
        self.assertIn("var BATCH_FAIL_STREAK = 3", HTML_SCRIPT)
        self.assertIn("batch.streak = 0", round_fn)           # 성공하면 연속 실패는 리셋


class StudioGlobalApiTest(unittest.TestCase):
    """헤리(로컬 에이전트)용 전역 창구: window.studio.ready / randomBatch / stop / status."""

    def test_window_studio_exposes_the_four_entries(self):
        api = js_function("studioRandomBatch")
        self.assertIn("window.studio = {", HTML_SCRIPT)
        self.assertIn("ready: false", HTML_SCRIPT)
        self.assertIn("randomBatch: function(n, opts){ return studioRandomBatch(n, opts); }", HTML_SCRIPT)
        self.assertIn("stop: function(){", HTML_SCRIPT)
        self.assertIn("status: function(){", HTML_SCRIPT)
        self.assertIn("function studioRandomBatch(n, opts)", api)

    def test_ready_flips_only_after_the_chip_list_is_loaded(self):
        boot = js_function("boot")
        self.assertEqual(boot.count("window.studio.ready = true"), 2)   # 미리 넣은 데이터 · api/load
        first = boot.index("window.studio.ready = true")
        self.assertLess(boot.rindex("renderAll();", 0, first), first)   # 칩 목록이 들어온 뒤
        last = boot.rindex("window.studio.ready = true")
        self.assertLess(boot.rindex("switchTab(tab);", 0, last), last)
        self.assertLess(boot.rindex("applyData(j, !pre);", 0, last), last)

    def test_random_batch_reuses_the_button_path_and_never_clicks(self):
        api = js_function("studioRandomBatch")
        self.assertNotIn(".click(", api)                 # 클릭 흉내 금지
        self.assertIn("beginBatch(total, resolve, ov)", api) # 버튼과 같은 시작 함수
        self.assertIn("batch.running", api)              # 이미 돌고 있으면 거절
        self.assertNotIn("$('#batchCount')", api)        # 화면 횟수 칸은 건드리지 않습니다
        begin = js_function("beginBatch")
        self.assertIn("runBatchRound()", begin)          # 버튼과 완전히 같은 경로

    def test_arguments_are_validated_like_the_ui_without_touching_the_input(self):
        count = js_function("studioBatchCount")
        self.assertIn("/^[0-9]+$/", count)
        self.assertIn("return 1", count)                 # 빈칸·0·음수·글자 → 1
        self.assertIn("return BATCH_MAX", count)         # 100 이상 → 99
        self.assertIn("BATCH_MAX", count)
        self.assertNotIn("$('#batchCount')", count)
        self.assertNotIn("el.value", count)

    def test_stop_and_status_report_the_current_batch(self):
        stop = HTML_SCRIPT[HTML_SCRIPT.index("stop: function(){"):]
        stop = stop[:stop.index("}")]
        self.assertIn("requestBatchStop()", stop)
        self.assertIn("stopped: was", stop)
        status = HTML_SCRIPT[HTML_SCRIPT.index("status: function(){"):]
        status = status[:status.index("}")]
        for key in ("running:", "done:", "total:", "failed:"):
            self.assertIn(key, status)

    def test_hermes_guide_and_script_exist(self):
        guide = (ROOT / "HERMES.md").read_text(encoding="utf-8")
        script = (ROOT / "tools" / "random_batch.py").read_text(encoding="utf-8")
        self.assertIn("window.studio.randomBatch", guide)
        self.assertIn("tools/random_batch.py", guide)
        self.assertIn("127.0.0.1:5000", guide)
        self.assertIn("launch_persistent_context", script)     # 저장된 설정(프로필)을 그대로
        self.assertIn("--profile", script)
        self.assertIn('CALL_JS = "args => window.studio.randomBatch(args.count, args.opts)"', script)
        self.assertIn("page.evaluate(CALL_JS, payload)", script)  # 값은 인자로만(코드 문자열 조립 없음)
        self.assertNotIn("randomBatch(%d)", script)
        self.assertIn("context.close()", script)               # 예외가 나도 정상 종료


class ExternalCallDefaultsTest(unittest.TestCase):
    """밖에서 부르는 경로(헤리)의 기본값: 플럭스(NF4) + 참조 이미지 없음 + ReActor 미적용.

    화면(UI)의 모델·참조 선택과 버튼 동작은 그대로여야 합니다.
    """

    def test_defaults_are_flux_and_no_reference(self):
        self.assertIn("var EXT_DEFAULTS = { model_type:'flux', ref:'none', restore_face:'off' };",
                      HTML_SCRIPT)
        opts = js_function("studioBatchOptions")
        self.assertIn("opts.model_type || opts.model || EXT_DEFAULTS.model_type", opts)   # 지정 없으면 플럭스
        self.assertIn("model !== 'flux' && model !== 'sdxl'", opts)                       # 오타는 거절
        self.assertIn("studioRefOption(opts.ref)", opts)
        self.assertIn("(ref.id === 'none') ? 'off' : 'None'", opts)  # 참조 없으면 ReActor 미적용
        self.assertIn("[object Array]", opts)                        # 배열은 조건(opts)이 아님
        # 화면 설정·화면 입력칸을 읽지 않습니다(UI 는 그대로).
        self.assertNotIn("genCfg", opts)
        self.assertNotIn("$('#", opts)
        self.assertNotIn("el.value", opts)

    def test_reference_is_none_unless_the_caller_names_one(self):
        ref = js_function("studioRefOption")
        self.assertIn("{ id:'none', label:'참조 없음' }", ref)
        self.assertIn("D.refs.filter", ref)          # id 는 실제 참조 목록에서 찾습니다
        self.assertIn("'참조 없음'", ref)
        self.assertIn("참조 '", ref)                 # 없는 id 는 시작 전에 거절

    def test_defaults_are_visible_and_the_promise_reports_them(self):
        self.assertIn("defaults: { model_type: EXT_DEFAULTS.model_type, ref: EXT_DEFAULTS.ref,",
                      HTML_SCRIPT)
        done = js_function("finishBatch")
        self.assertIn("out.model_type = ov.model_type", done)
        self.assertIn("out.ref = (ov.ref && ov.ref.id) || 'none'", done)
        self.assertIn("out.restore_face = ov.restore_face", done)
        self.assertIn("batch.overrides = null", done)     # 다음 수동 생성이 물려받지 않도록

    def test_ui_path_keeps_its_own_model_and_reference(self):
        self.assertIn("var genCfg = { model:'sdxl'", HTML_SCRIPT)          # 화면 기본값 그대로
        self.assertIn("beginBatch(n, null)", js_function("startOrStopBatch"))   # 버튼은 조건 없음
        self.assertIn("buildGenerateBody(count)", js_function("onGenerate"))    # 수동 생성 그대로
        body = js_function("buildGenerateBody")
        self.assertIn("var ext = batch.overrides || null", body)
        self.assertIn("ext ? ext.model_type : genCfg.model", body)
        self.assertIn("ref: ext ? ext.ref : req.ref", body)
        self.assertIn("restore_face: ext ? ext.restore_face : genCfg.restore", body)
        self.assertIn("seed: pickSetting(ext, 'seed', ext ? -1 : genCfg.seed)", body)

    def test_external_model_change_uses_that_model_defaults(self):
        body = js_function("buildGenerateBody")
        self.assertIn("MODEL_DEFAULTS[model] || MODEL_DEFAULTS.sdxl", body)   # 화면 설정 대신 모델 기본값
        self.assertIn("pickSetting(ext, 'steps', base.steps)", body)
        self.assertIn("pickSetting(ext, 'cfg_scale', base.cfg)", body)
        self.assertIn("pickSetting(ext, 'negative', base.negative || '')", body)
        self.assertIn("if (model === 'flux' && distilled !== null", body)

    def test_prompt_has_no_trailing_reference_sentence(self):
        """회귀 — 화면 프롬프트도 외부 호출 프롬프트도 끝에 사족을 붙이지 않는다."""
        self.assertNotIn("REF_FACE_SENTENCE", HTML_SCRIPT)
        self.assertNotIn("externalPrompt", HTML_SCRIPT)
        self.assertNotIn("참조 이미지의 얼굴과 체형", HTML_TEXT)
        self.assertNotIn("자연스럽고 고화질의 사진으로.", HTML_SCRIPT)   # 예전 대체 문장도 없음
        build = js_function("buildPrompt")
        tail = build.split("if (tex) bits.push('질감과 마감은 ' + tex + '.');")[-1]
        self.assertIn("return bits.join(' ');", tail)                  # 마지막은 칩 문장 그대로
        self.assertNotIn("bits.push(", tail)
        body = js_function("buildGenerateBody")
        self.assertIn("prompt: req.prompt,", body)                     # 외부 호출도 조합 그대로
        self.assertNotIn("externalPrompt", body)

    def test_script_sends_the_defaults_as_one_argument(self):
        script = (ROOT / "tools" / "random_batch.py").read_text(encoding="utf-8")
        self.assertIn('DEFAULT_MODEL = "flux"', script)
        self.assertIn('DEFAULT_REF = "none"', script)
        self.assertIn('"--model"', script)
        self.assertIn('"--ref"', script)
        self.assertIn('"--restore-face"', script)
        self.assertIn("args => window.studio.randomBatch(args.count, args.opts)", script)
        self.assertIn('payload = {"count": count, "opts": opts}', script)
        self.assertIn("page.evaluate(CALL_JS, payload)", script)
        self.assertNotIn("randomBatch(%d)", script)
        self.assertIn("context.close()", script)

    def test_hermes_guide_documents_the_external_defaults(self):
        guide = (ROOT / "HERMES.md").read_text(encoding="utf-8")
        self.assertIn("randomBatch(n[, opts])", guide)
        self.assertIn("플럭스", guide)
        self.assertIn("ReActor", guide)
        self.assertIn("`--model`", guide)
        self.assertIn("`--ref`", guide)
        self.assertIn("EXT_DEFAULTS", guide)


class LightboxAutoplayUiTest(unittest.TestCase):
    """라이트박스 우측 상단 자동 재생(슬라이드쇼)."""

    def test_controls_sit_in_the_top_right_of_the_lightbox_bar(self):
        bar = re.search(r'<div class="lb-bar">(.*?)</div>\s*<div class="lb-body"',
                        HTML_TEXT, re.S).group(1)
        self.assertIn('class="lb-play"', bar)
        self.assertIn('id="lbPlay"', bar)
        self.assertIn('id="lbSpeed"', bar)
        self.assertGreater(bar.index('class="lb-play"'), bar.index('id="lbTitle"'))
        self.assertLess(bar.index('class="lb-play"'), bar.index('id="lbClose"'))   # 우측 상단
        speeds = [int(v) for v in re.findall(
            r'<option value="(\d+)"', re.search(r'<select id="lbSpeed".*?</select>', bar, re.S).group(0))]
        self.assertEqual(speeds, [2000, 3000, 5000, 10000])
        self.assertIn('<option value="3000" selected>', bar)      # 기본 3초
        self.assertIn('aria-pressed="false"', bar)

    def test_playback_follows_screen_order_and_loops(self):
        step = js_function("lbPlayStep")
        self.assertIn("getLightboxNavList()", step)              # 화면 순서(.gno 순) 그대로
        self.assertIn("% list.length", step)                     # 끝에 닿으면 처음으로
        self.assertIn("openLightbox(next)", step)
        self.assertIn("visibilityState !== 'visible'", step)     # 가려진 탭에서는 넘기지 않음

    def test_pause_close_and_manual_move_reset_the_timer(self):
        self.assertIn("lbPlayOff()", js_function("closeLightbox"))       # 닫으면 정지
        self.assertIn("lbPlayStop()", js_function("lbPlayToggle"))       # 일시정지
        self.assertIn("lbPlaySchedule()", js_function("openLightbox"))   # 사진이 바뀌면 간격 새로 시작
        sched = js_function("lbPlaySchedule")
        self.assertIn("lbPlayStop()", sched)                             # 이전 타이머를 지우고
        self.assertIn("clearTimeout(lbPlayTimer)", js_function("lbPlayStop"))
        self.assertIn("lbGapMs()", sched)                                # 고른 간격으로 다시 겁니다
        self.assertIn("visibilityState !== 'visible'", sched)            # 탭이 가려지면 타이머를 겁니다 않음
        self.assertIn("lbPlaySync()", HTML_SCRIPT)                       # visibilitychange 에서 다시 맞춤


class ModeBadgeCaseTest(unittest.TestCase):
    """갤러리 카드 배지와 라이트박스 메타는 소문자 t2i / i2i."""

    def test_badges_are_lowercase(self):
        self.assertNotIn("'T2I'", HTML_SCRIPT)
        self.assertNotIn("'I2I'", HTML_SCRIPT)
        self.assertIn("isI2i ? 'i2i' : 't2i'", HTML_SCRIPT)
        self.assertIn("(galleryMode(g) === 'i2i' ? 'i2i' : 't2i')", HTML_SCRIPT)
        css = re.search(r"\.gmode\{[^}]*\}", HTML_TEXT).group(0)
        self.assertNotIn("text-transform", css)      # CSS 가 대문자로 바꾸지 않습니다

    def test_backend_mode_values_are_untouched(self):
        # 화면 표기만 바꿨습니다 — 내부 값·API 는 't2i' / 'i2i' 그대로입니다.
        self.assertIn('function galleryMode(g)', HTML_SCRIPT)
        for mode in ('t2i', 'i2i'):
            self.assertIn("return '%s'" % mode, HTML_SCRIPT)


class GalleryModelBadgeUiTest(unittest.TestCase):
    """갤러리 카드 좌측 상단 배지 — 완료된 사진은 '완료' 대신 모델 머리글자(F = Flux.1 / S = SDXL)만.

    대기(pending)·생성 중(generating)·차단(blocked)·실패(error)는 지금까지처럼 상태 배지,
    모델을 알 수 없는 옛 예시 사진(g_01~g_05, 메모가 빈 카드)은 완료일 때 배지를 달지 않습니다.
    """

    # app.py 가 실제로 저장하는 메모 꼴
    #   _run_one / api_generate      : 'Flux.1 · …' / 'SDXL · …'
    #   _run_one_img2img / api_…     : 'img2img (강도 …) · Flux.1 · …'
    FLUX_MEMO = "Flux.1 · 번역 없이 · 832x1216 · 28 steps · ReActor 적용 안 함"
    SDXL_MEMO = "SDXL · NIM · 832x1216 · 28 steps · ReActor 적용 안 함"
    FLUX_I2I_MEMO = "img2img (강도 0.65) · Flux.1 · 번역 없이 · 832x1216 · 28 steps"

    @staticmethod
    def rule():
        """galleryModelBadge 본문에서 상태 가드와 모델 분기(정규식·글자·색 클래스·툴팁)를 꺼냅니다."""
        body = js_function("galleryModelBadge")
        guard = re.search(r"if \(g\.status && g\.status !== 'done'\) return null;", body)
        branches = re.findall(
            r"if \((/[^/\n]+/[a-z]*)\.test\(memo\)\)\s*"
            r"return \{ text: '([^']+)', cls: '([^']*)', title: '([^']+)' \};", body)
        return body, guard, branches

    @staticmethod
    def compile_js(literal):
        """'/flux/i' 꼴의 JS 정규식을 파이썬 re 로 옮깁니다(여기서 쓰는 문법은 둘이 같습니다)."""
        m = re.match(r"^/(.*)/([a-z]*)$", literal, re.S)
        if not m:
            raise AssertionError("JS 정규식을 읽지 못했습니다: %s" % literal)
        flags = re.I if "i" in m.group(2) else 0
        return re.compile(m.group(1), flags)

    def badge(self, status, memo):
        """화면이 고르는 좌측 상단 배지 — JS 분기를 같은 순서로 파이썬에서 적용한 값."""
        body, guard, branches = self.rule()
        self.assertIsNotNone(guard, "완료가 아닌 상태에는 모델 배지를 달지 않아야 합니다")
        if status and status != "done":
            return None
        for literal, text, cls, title in branches:
            if self.compile_js(literal).search(memo or ""):
                return {"text": text, "cls": cls.strip(), "title": title}
        return None

    def test_done_cards_show_the_model_initial(self):
        self.assertEqual(self.badge("done", self.FLUX_MEMO),
                         {"text": "F", "cls": "flux", "title": "Flux.1"})
        self.assertEqual(self.badge("done", self.SDXL_MEMO),
                         {"text": "S", "cls": "sdxl", "title": "SDXL"})
        self.assertEqual(self.badge("done", self.FLUX_I2I_MEMO)["text"], "F")   # img2img 로 만든 Flux 사진
        self.assertEqual(self.badge("done", "img2img (강도 0.80) · SDXL · NIM")["text"], "S")
        self.assertEqual(len(self.rule()[2]), 2)                                  # 두 모델만

    def test_done_card_without_model_hides_the_badge(self):
        # 옛 예시 사진(g_01~g_05)은 메모가 빈 카드입니다 — '완료' 대신 아무것도 달지 않습니다.
        self.assertIsNone(self.badge("done", ""))
        self.assertIsNone(self.badge("done", None))
        self.assertIsNone(self.badge("done", "밑그림 없이 만든 사진"))   # 모델 이름이 없는 옛 메모
        self.assertIsNone(self.badge("", ""))                           # status 가 비어도 마찬가지

    def test_other_states_keep_their_status_badge(self):
        for status in ("pending", "generating", "blocked", "error"):
            self.assertIsNone(self.badge(status, self.FLUX_MEMO))   # 모델을 알아도 상태를 먼저 보여 줍니다
        label = js_function("statusLabel")
        for text in ("생성 대기", "생성 중", "필터 차단", "생성 실패"):
            self.assertIn("'%s'" % text, label)
        card = js_function("galleryCard")
        for cls in (" gen", " wait", " block"):                     # 상태별 색도 그대로
            self.assertIn("'%s'" % cls, card)
        self.assertIn("statusLabel(g.status)", card)

    def test_card_puts_the_model_badge_where_the_status_badge_was(self):
        card = js_function("galleryCard")
        self.assertIn("galleryModelBadge(g)", card)
        self.assertIn("'gbadge model' + model.cls", card)
        self.assertIn("modelBadge.title = model.title", card)     # 마우스 올리면 Flux.1 / SDXL
        self.assertNotIn("'완료'", card)                            # '완료' 글자는 카드에서 사라졌습니다
        self.assertGreater(card.index("'gbadge model'"), card.index("frame ="))

    def test_css_gives_each_model_its_own_quiet_colour(self):
        card_css = re.search(r"\.gbadge\{[^}]*\}", HTML_TEXT).group(0)
        self.assertIn("left:6px", card_css)                       # 자리는 좌측 상단 그대로
        self.assertIn("top:12px", card_css)
        flux = re.search(r"\.gbadge\.flux\{([^}]*)\}", HTML_TEXT).group(1)
        sdxl = re.search(r"\.gbadge\.sdxl\{([^}]*)\}", HTML_TEXT).group(1)
        for css in (flux, sdxl):
            self.assertIn("background:", css)
            self.assertIn("color:", css)
        self.assertNotEqual(flux, sdxl)                            # 두 모델을 색으로 구분
        self.assertIn(".gbadge.model{", HTML_TEXT)                 # 한 글자용 여백·글꼴


class GalleryBulkDeleteTest(unittest.TestCase):
    """갤러리 상태 필터 5종 건수(gallery_counts)와 선택된 상태 일괄 삭제(DB 기준).

    Forge 없이 DB 와 API 만으로 확인합니다 — 테스트용 카드와 files/ 파일을 직접 만듭니다.
    """

    def setUp(self):
        self.client = studio_app.app.test_client()
        self._clean()
        # 예시 사진(g_01~g_05)이 이미 깔려 있게 한 번 불러 두고, 그 상태를 기준선으로 삼습니다.
        # (다른 테스트도 이 예시 사진을 쓰므로 지우지 않습니다.)
        self.client.get("/api/load")
        self.before = self._meta()
        self.pre_ids = set(self.before)

    def tearDown(self):
        self._clean()
        self._reseed()

    # ------------------------------------------------------------------ 도우미
    MY_PLAN = [("done", 0), ("done", 1), ("pending", 0), ("generating", 0),
               ("error", 0), ("error", 0), ("error", 1), ("blocked", 0)]

    def _clean(self):
        """이 테스트가 만든 카드(g_bulk…)와 파일만 지웁니다 — 예시 사진은 그대로 둡니다."""
        conn = studio_app.db()
        try:
            conn.execute("DELETE FROM gallery WHERE id LIKE 'g_bulk%'")
            conn.commit()
        finally:
            conn.close()
        for name in os.listdir(studio_app.FILES_DIR):
            if name.startswith("gbulk"):
                try:
                    os.remove(os.path.join(studio_app.FILES_DIR, name))
                except OSError:
                    pass

    def _reseed(self):
        """'전체 삭제' 테스트가 지운 예시 사진(g_01~g_05)을 되돌려 둡니다(뒤 테스트가 그것을 씁니다)."""
        seeded = ("g_01", "g_02", "g_03", "g_04", "g_05")
        conn = studio_app.db()
        try:
            left = conn.execute(
                "SELECT COUNT(*) c FROM gallery WHERE id IN (?,?,?,?,?)", seeded).fetchone()["c"]
            if left == len(seeded):
                return
            conn.execute("DELETE FROM meta WHERE k='seeded'")
            conn.commit()
            studio_app.seed(conn)        # INSERT OR REPLACE 로 예시 5장을 그대로 되돌립니다
        finally:
            conn.close()

    def _meta(self):
        """지금 DB 의 카드별 상태·즐겨찾기(건수를 서버 SQL 과 다른 방식으로 직접 세 보기 위해)."""
        conn = studio_app.db()
        try:
            return {r["id"]: {"status": r["status"], "favorite": bool(r["favorite"])}
                    for r in conn.execute("SELECT id, status, favorite FROM gallery")}
        finally:
            conn.close()

    @staticmethod
    def _match(meta, key):
        if key == "all":
            return True
        if key == "fav":
            return meta["favorite"]
        if key == "pending":
            return meta["status"] in ("pending", "generating")
        return meta["status"] == key

    def _counts_of(self, rows, gone=()):
        """rows(카드별 상태·즐겨찾기)에서 gone 을 뺀 상태별 건수 — 서버 gallery_counts 와 대조용."""
        out = {"all": 0, "fav": 0, "pending": 0, "error": 0, "blocked": 0}
        for gid, meta in rows.items():
            if gid in gone:
                continue
            out["all"] += 1
            if meta["favorite"]:
                out["fav"] += 1
            if meta["status"] in ("pending", "generating"):
                out["pending"] += 1
            if meta["status"] == "error":
                out["error"] += 1
            if meta["status"] == "blocked":
                out["blocked"] += 1
        return out

    def _allrows(self, mine):
        rows = dict(self.before)
        for gid, row in mine.items():
            rows[gid] = {"status": row["status"], "favorite": bool(row["favorite"])}
        return rows

    def _gone(self, rows, key):
        return {gid for gid, meta in rows.items() if self._match(meta, key)}

    def _row(self, gid, status="done", favorite=0, image=None):
        now = studio_app.now_iso()
        conn = studio_app.db()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO gallery(id,client_id,title,memo,status,favorite,"
                "image,ref,options,prompt,created_at,updated_at,mode) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (gid, "", gid, "", status, favorite, image, None, "{}", "", now, now, "t2i"))
            conn.commit()
        finally:
            conn.close()

    def _image(self, gid):
        """files/ 에 진짜 PNG 를 하나 두고 그 카드에 붙일 image 값과 경로를 돌려줍니다."""
        name = "gbulk%s.png" % gid.replace("_", "")
        path = os.path.join(studio_app.FILES_DIR, name)
        with open(path, "wb") as f:
            f.write(PNG_BYTES)
        return "api/image/" + name, path

    def _seed(self):
        """상태·즐겨찾기가 섞인 8장. 모두 files/ 에 파일이 있습니다."""
        rows = {}
        for i, (status, fav) in enumerate(self.MY_PLAN):
            gid = "g_bulk_%02d" % i
            image, path = self._image(gid)
            self._row(gid, status=status, favorite=fav, image=image)
            rows[gid] = {"status": status, "favorite": fav, "path": path}
        return rows

    def _bulk(self, key, client=None):
        return (client or self.client).post("/api/gallery/bulk-delete", json={"filter": key})

    def _db_ids(self):
        conn = studio_app.db()
        try:
            return {r["id"] for r in conn.execute("SELECT id FROM gallery").fetchall()}
        finally:
            conn.close()

    # ------------------------------------------------------------------ 건수
    def test_counts_come_from_the_db_not_from_the_page_list(self):
        mine = self._seed()
        rows = self._allrows(mine)
        page = self.client.get("/api/gallery?limit=1").get_json()
        self.assertEqual(len(page["items"]), 1)                 # 목록은 1건만
        self.assertEqual(page["gallery_counts"], self._counts_of(rows))   # 건수는 DB 전체 기준
        self.assertEqual(page["gallery_counts"]["pending"],
                         len(self._gone(rows, "pending")))       # pending + generating 함께

    def test_bootstrap_response_carries_the_counts_too(self):
        mine = self._seed()
        data = self.client.get("/api/load").get_json()
        self.assertEqual(data["gallery_counts"], self._counts_of(self._allrows(mine)))

    # ------------------------------------------------------------------ 상태별 삭제
    def _check_filter(self, key):
        """필터 하나로 일괄 삭제 — 지워진 건수·남은 줄·건수·파일을 한 번에 확인합니다."""
        mine = self._seed()
        rows = self._allrows(mine)
        gone = self._gone(rows, key)
        response = self._bulk(key)
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        data = response.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["deleted"], len(gone))
        self.assertEqual(self._db_ids(), set(rows) - gone)          # 그 상태만 지워짐
        self.assertEqual(data["gallery_counts"], self._counts_of(rows, gone))
        self.assertEqual(data["gallery_total"], len(rows) - len(gone))
        for gid, row in mine.items():
            self.assertEqual(os.path.exists(row["path"]), gid not in gone, gid)   # 파일도 함께
        return data, rows, gone

    def test_error_filter_deletes_only_errors_and_keeps_other_files(self):
        data, rows, gone = self._check_filter("error")
        self.assertTrue(all(rows[gid]["status"] == "error" for gid in gone))
        self.assertEqual(data["gallery_counts"]["error"], 0)
        self.assertGreater(data["gallery_counts"]["fav"], 0)       # 즐겨찾기(완료)는 살아 있음

    def test_favorite_filter_deletes_only_favorites(self):
        data, rows, gone = self._check_filter("fav")
        self.assertTrue(all(rows[gid]["favorite"] for gid in gone))
        self.assertEqual(data["gallery_counts"]["fav"], 0)

    def test_pending_filter_includes_generating(self):
        data, rows, gone = self._check_filter("pending")
        self.assertEqual({rows[gid]["status"] for gid in gone}, {"pending", "generating"})
        self.assertEqual(data["gallery_counts"]["pending"], 0)

    def test_blocked_filter_deletes_only_blocked(self):
        data, rows, gone = self._check_filter("blocked")
        self.assertEqual({rows[gid]["status"] for gid in gone}, {"blocked"})
        self.assertEqual(data["gallery_counts"]["blocked"], 0)

    def test_all_filter_empties_the_gallery_and_files(self):
        data, rows, gone = self._check_filter("all")
        self.assertEqual(gone, set(rows))
        self.assertEqual(data["deleted"], len(rows))
        self.assertEqual(data["gallery_total"], 0)
        self.assertEqual(data["gallery_counts"],
                         {"all": 0, "fav": 0, "pending": 0, "error": 0, "blocked": 0})
        self.assertEqual(self._db_ids(), set())

    def test_an_empty_filter_deletes_nothing_and_stays_200(self):
        self._seed()
        again = self._bulk("blocked").get_json()          # 마지막에 걷은 뒤 → 0건
        third = self._bulk("blocked").get_json()
        self.assertTrue(again["ok"])
        self.assertEqual(third["deleted"], 0)

    def test_admin_summary_shows_the_same_counts_before_and_after(self):
        """관리자 화면의 건수(/api/admin/summary)가 갤러리 카운트와 같고, 일괄 삭제 뒤 바로 줄어드는지."""
        mine = self._seed()
        rows = self._allrows(mine)
        before = self.client.get("/api/admin/summary").get_json()
        self.assertEqual(before["gallery"]["counts"], self._counts_of(rows))
        gone = self._gone(rows, "error")
        data = self._bulk("error").get_json()
        after = self.client.get("/api/admin/summary").get_json()
        self.assertEqual(after["gallery"]["counts"], self._counts_of(rows, gone))
        self.assertEqual(after["gallery"]["total"], before["gallery"]["total"] - data["deleted"])
        self.assertEqual(after["gallery"]["counts"]["error"], 0)

    def test_unknown_filter_is_rejected_with_400(self):
        rows = self._seed()
        for bad in ("done", "nope", "", None, 3):
            response = self._bulk(bad)
            self.assertEqual(response.status_code, 400, bad)
            self.assertEqual(response.get_json()["error"], "bad_filter")
        self.assertEqual(self._db_ids(), self.pre_ids | set(rows.keys()))   # 아무 것도 지우지 않음
        for row in rows.values():
            self.assertTrue(os.path.exists(row["path"]))

    def test_assets_sample_images_are_never_deleted(self):
        """단건 삭제와 같은 안전 규칙 — assets/ 기본 그림은 일괄 삭제로도 건드리지 않습니다."""
        portrait = ROOT / "assets" / "ref-portrait.jpg"
        self.assertTrue(portrait.exists())
        self._row("g_bulk_asset", status="error", image="assets/ref-portrait.jpg")
        rows = self._allrows({"g_bulk_asset": {"status": "error", "favorite": 0}})
        data = self._bulk("error").get_json()
        self.assertEqual(data["deleted"], len(self._gone(rows, "error")))
        self.assertTrue(portrait.exists())                        # 기본 그림은 그대로

    # ------------------------------------------------------------------ 워커 방어
    def _job(self, gid):
        return {"gid": gid, "gids": [gid], "prompt": "테스트", "options": {},
                "ref": None, "model_type": "sdxl", "translator": "none",
                "restore_face": "off", "seed": -1, "width": 512, "height": 512,
                "steps": 1, "cfg_scale": 1.0, "distilled_cfg_scale": None, "negative": ""}

    def test_worker_skips_a_card_deleted_before_it_starts(self):
        """대기중이던 카드를 일괄 삭제하면, 뒤늦게 도는 워커는 Forge 도 번역도 부르지 않고 넘어갑니다."""
        gid = "g_bulk_gone"
        calls = []

        def boom(*args, **kwargs):
            calls.append(args)
            raise AssertionError("지워진 카드로 Forge 를 부르면 안 됩니다")

        before = set(os.listdir(studio_app.FILES_DIR))
        for keep in ("ensure_forge_ready", "resolve_checkpoint"):
            old = getattr(forge_client, keep)
            setattr(forge_client, keep, boom)
            try:
                studio_app._generation_job(self._job(gid))          # 예외 없이 그냥 끝나야 합니다
                studio_app._img2img_job(dict(self._job(gid), init_b64="", denoising_strength=0.5))
            finally:
                setattr(forge_client, keep, old)
        self.assertEqual(calls, [])
        self.assertEqual(set(os.listdir(studio_app.FILES_DIR)), before)

    def test_queued_job_for_a_deleted_card_does_not_call_forge(self):
        """대기열에 들어간 뒤 지워진 경우도 실제 워커 경로에서 그냥 넘어갑니다."""
        calls = []

        def boom(*args, **kwargs):
            calls.append(args)
            raise AssertionError("지워진 카드로 Forge 를 부르면 안 됩니다")

        old = forge_client.ensure_forge_ready
        forge_client.ensure_forge_ready = boom
        try:
            studio_app.enqueue_job("t2i", self._job("g_bulk_gone_in_queue"))
            deadline = time.time() + 5
            while time.time() < deadline and studio_app.queue_waiting():
                time.sleep(0.05)
            time.sleep(0.3)
        finally:
            forge_client.ensure_forge_ready = old
        self.assertEqual(calls, [])

    def test_result_for_a_deleted_card_leaves_no_orphan_file(self):
        """만드는 사이 카드가 지워졌으면, 방금 만든 이미지를 files/ 에 남기지 않습니다."""
        image, path = self._image("g_bulk_orphan")
        self.assertTrue(os.path.exists(path))
        self.assertFalse(studio_app._finish_gallery("g_bulk_deleted", status="done", image=image))
        self.assertFalse(os.path.exists(path))                     # 고아 파일 정리
        self.assertEqual(studio_app._set_gallery("g_bulk_deleted", status="error", memo="x"), 0)

        self._row("g_bulk_ok")
        image2, path2 = self._image("g_bulk_alive")
        self.assertTrue(studio_app._finish_gallery("g_bulk_ok", status="done", image=image2))
        self.assertTrue(os.path.exists(path2))                     # 살아 있는 카드는 그대로


class GalleryFilterBulkUiTest(unittest.TestCase):
    """갤러리 화면 — 5개 상태 필터(브라우저 없이 구조로 확인).

    상태별 **일괄 삭제**는 메인 화면에서 빼고 관리자 페이지(/admin)로 옮겼습니다.
    그쪽 화면은 AdminGalleryBulkDeleteUiTest 가, 백엔드(/api/gallery/bulk-delete)는
    GalleryBulkDeleteTest 가 확인합니다.
    """

    @staticmethod
    def filter_block():
        return re.search(r"var GALLERY_FILTERS = \[.*?\];", HTML_SCRIPT, re.S).group(0)

    @staticmethod
    def gallery_actions():
        start = HTML_TEXT.index('id="view-gallery"')
        return HTML_TEXT[start:HTML_TEXT.index('id="galleryFilters"', start)]

    def test_five_filters_replace_the_old_done_one(self):
        block = self.filter_block()
        keys = re.findall(r"\['([a-z]+)'", block)
        self.assertEqual(keys, ["all", "fav", "pending", "error", "blocked"])
        for label in ("'전체'", "'★ 즐겨찾기'", "'대기중'", "'실패'", "'차단'"):
            self.assertIn(label, block)
        self.assertNotIn("['done'", block)                 # '완료' 필터는 뺐습니다
        self.assertNotIn("대기·생성 중", HTML_SCRIPT)
        self.assertNotIn("'필터 차단')", HTML_SCRIPT)

    def test_pending_filter_matches_pending_and_generating(self):
        body = js_function("galleryMatch")
        self.assertIn("'pending'", body)
        self.assertIn("g.status === 'generating'", body)
        self.assertIn("'fav'", body)
        self.assertIn("g.favorite", body)

    def test_chips_show_the_db_count_behind_each_filter(self):
        body = js_function("renderGalleryFilters")
        self.assertIn("galleryFilterCount(f[0])", body)      # 페이지 목록이 아니라 DB 건수
        count = js_function("galleryFilterCount")
        self.assertIn("D.galleryCounts", count)
        self.assertIn("typeof counts[key] === 'number'", count)
        self.assertIn("d.gallery_counts", js_function("applyData"))

    def test_gallery_toolbar_keeps_only_the_refresh_button(self):
        """갤러리 상단은 상태 필터와 `새로고침` 만 — 되돌릴 수 없는 버튼은 이 화면에 두지 않습니다."""
        actions = self.gallery_actions()
        self.assertIn('id="btnGalleryRefresh"', actions)
        self.assertNotIn("btnGalleryBulkDelete", actions)
        self.assertNotIn("btn-bulk-danger", actions)
        self.assertNotIn("bulkconfirm", actions)
        self.assertNotIn("일괄 삭제", actions)
        self.assertIn('id="galleryFilters"', HTML_TEXT)       # 필터 5종은 그대로

    def test_bulk_delete_left_no_trace_on_the_main_screen(self):
        """버튼·확인줄·CSS·스크립트까지 메인 화면에서 모두 빠졌는지(관리자 화면에만 남김)."""
        for gone in ("btnGalleryBulkDelete", "btn-bulk-danger", "bulkconfirm",
                     "galleryBulkConfirm", "bulkDeleteMessage", "syncBulkDeleteButton",
                     "armBulkDelete", "runBulkDelete", "galleryFilterName"):
            self.assertNotIn(gone, HTML_TEXT, gone)
        self.assertNotIn("api/gallery/bulk-delete", HTML_TEXT)   # 요청은 관리자 화면에서만
        self.assertNotIn("\uC77C\uAD04 \uC0AD\uC81C", HTML_SCRIPT)   # 화면 스크립트에 남은 말도 없음


class AdminGalleryBulkDeleteUiTest(unittest.TestCase):
    """관리자 페이지(/admin)의 **갤러리 상태별 일괄 삭제** — 메인 갤러리에서 옮겨 온 기능(구조 확인)."""

    @staticmethod
    def bulk_block():
        return re.search(r"var BULK_FILTERS = \[.*?\];", ADMIN_SCRIPT, re.S).group(0)

    def test_section_sits_in_the_admin_page_with_the_five_states(self):
        self.assertIn("갤러리 상태별 일괄 삭제", ADMIN_TEXT)
        for html_id in ('id="bulkTable"', 'id="bulkChk"', 'id="btnBulk"',
                        'id="bulkConfirmBox"', 'id="btnBulkFinal"', 'id="btnBulkCancel"'):
            self.assertIn(html_id, ADMIN_TEXT)
        block = self.bulk_block()
        self.assertEqual(re.findall(r"\['([a-z]+)'", block),
                         ["all", "fav", "pending", "error", "blocked"])
        for label in ("'전체'", "'★ 즐겨찾기'", "'대기중'", "'실패'", "'차단'"):
            self.assertIn(label, block)

    def test_counts_come_from_the_admin_summary(self):
        self.assertIn("summary.gallery.counts", admin_function("bulkCounts"))   # DB 기준 건수
        render = admin_function("renderBulk")
        self.assertIn("d.gallery.counts", render)
        self.assertIn("renderBulk(d)", admin_function("render"))                # 요약을 읽을 때마다 다시

    def test_empty_state_is_disabled_and_cannot_be_deleted(self):
        render = admin_function("renderBulk")
        self.assertIn("off = n <= 0", render)
        self.assertIn("(off ? ' disabled' : '')", render)        # 0건이면 고를 수 없음
        sync = admin_function("syncBulk")
        self.assertIn("n > 0", sync)
        self.assertIn("btn.disabled", sync)
        arm = admin_function("armBulk")
        self.assertIn("n <= 0", arm)
        self.assertNotIn("fetch(", arm)                          # 확인 전에는 요청 없음

    def test_two_step_confirm_shows_the_state_name_and_db_count(self):
        msg = admin_function("bulkMessage")
        self.assertIn("bulkCount(bulkFilter)", msg)
        self.assertIn("bulkLabel(bulkFilter)", msg)
        self.assertIn("되돌릴 수 없습니다", msg)
        self.assertIn("[전체]", msg)                            # 전체 삭제 경고
        arm = admin_function("armBulk")
        self.assertIn("bulkMessage()", arm)
        self.assertIn("$('bulkConfirmBox').hidden = false", arm)
        self.assertNotIn("fetch(", arm)
        # 체크박스 + 2단계 확인 — 체크 없이는 큰 버튼이 잠깁니다.
        self.assertIn("$('bulkChk').checked", admin_function("syncBulk"))
        self.assertIn('id="bulkChk"', ADMIN_TEXT)

    def test_every_id_the_admin_script_reaches_exists(self):
        """관리자 스크립트는 $(\'이름\') 로 요소를 찾습니다 — 오타(없는 id)를 여기서 잡습니다."""
        ids = set(re.findall(r'id="([A-Za-z0-9_-]+)"', ADMIN_TEXT))
        used = set(re.findall(r"\$\(\'([A-Za-z0-9_-]+)\'\)", ADMIN_SCRIPT))
        self.assertEqual(sorted(used - ids), [])

    def test_delete_uses_the_same_backend_then_reloads_the_summary(self):
        run = admin_function("runBulk")
        self.assertIn("fetch('/api/gallery/bulk-delete'", run)      # 갤러리와 같은 백엔드
        self.assertIn("JSON.stringify({ filter: filter })", run)
        self.assertIn("return load()", run)                       # /api/admin/summary 즉시 갱신
        self.assertIn("d.deleted", run)
        self.assertIn("d.gallery_total", run)
        self.assertEqual(ADMIN_SCRIPT.count("/api/gallery/bulk-delete"), 1)


class AdminCatalogTest(unittest.TestCase):
    """새 기본 카탈로그(10그룹·154칩)와 별개 관리 페이지(/admin)·카탈로그 초기화 API."""

    @classmethod
    def setUpClass(cls):
        cls.client = studio_app.app.test_client()
        cls.client.get("/api/load")          # seed() — 갤러리·프리셋이 있는 보통 상태로

    def test_default_catalog_has_ten_groups_and_the_agreed_chips(self):
        groups = studio_app.DEFAULT_CATALOG_IDS
        self.assertEqual([g["key"] for g in groups], studio_app.CATALOG_ORDER)
        counts = {g["key"]: len(g["chips"]) for g in groups}
        self.assertEqual(counts, {"shot": 12, "subject": 10, "pose": 16, "style": 22,
                                  "color": 16, "material": 14, "bg": 21, "mood": 15,
                                  "light": 14, "texture": 14})
        self.assertEqual(sum(counts.values()), 154)

    def test_chip_texts_are_unique_and_trimmed(self):
        texts = [c["text"] for g in studio_app.DEFAULT_CATALOG_IDS for c in g["chips"]]
        self.assertEqual(len(texts), len(set(texts)), "같은 이름의 칩이 두 번 들어 있습니다")
        self.assertEqual([t for t in texts if t != t.strip()], [], "앞뒤 공백이 있는 칩이 있습니다")
        self.assertIn("배경 흐림(아웃포커싱)", texts)

    def test_subject_group_keeps_descriptions_and_fixes_the_typo(self):
        subject = next(g for g in studio_app.DEFAULT_CATALOG_IDS if g["key"] == "subject")
        by_text = {c["text"]: c for c in subject["chips"]}
        self.assertIn("한국인", by_text["커리어우먼"]["desc"])
        self.assertNotIn("힌국인", json.dumps(studio_app.DEFAULT_CATALOG, ensure_ascii=False))
        # 홈서버에서 직접 추가해 쓰던 칩 + 새로 넣은 3개
        for text in ("k-pop 여자 아이돌", "스포티·피트니스 모델", "고혹적 팜므파탈", "청순 글래머"):
            self.assertIn(text, by_text)
            self.assertTrue(by_text[text].get("desc"), "%s 에 묘사(desc)가 없습니다" % text)
        self.assertIn("서구적 느낌 여성", by_text)
        self.assertNotIn("이국적 모델", by_text)          # 새 통합본에는 없는 이름

    def test_get_admin_returns_a_standalone_page(self):
        res = self.client.get("/admin")
        self.assertEqual(res.status_code, 200)
        self.assertIn("text/html", res.headers["Content-Type"])
        html = res.get_data(as_text=True)
        self.assertIn("카탈로그 초기화", html)
        self.assertIn("갤러리 상태별 일괄 삭제", html)               # 갤러리 화면에서 옮겨 온 기능
        self.assertIn('id="bulkTable"', html)
        self.assertIn('id="bulkConfirmBox"', html)                 # 2단계 확인
        self.assertIn('id="confirmChk"', html)                  # 체크 없이는 버튼이 잠김
        self.assertIn('id="btnResetFinal"', html)               # 2단계 확인
        self.assertIn("/api/admin/catalog-reset", html)
        self.assertIn('href="/"', html)                        # 스튜디오로 돌아가기

    def test_main_screen_does_not_link_to_admin(self):
        self.assertNotIn("/admin", HTML_TEXT, "평소 화면에는 관리자 주소가 나오면 안 됩니다")
        self.assertNotIn("관리자", HTML_TEXT)

    def test_summary_reports_catalog_gallery_and_queue(self):
        data = self.client.get("/api/admin/summary").get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["catalog"]["groups"], 10)
        self.assertEqual(data["catalog"]["default_chips"], 154)
        self.assertEqual(len(data["catalog"]["detail"]), 10)
        self.assertEqual(sorted(data["gallery"]["counts"]), sorted(studio_app.GALLERY_FILTER_ORDER))
        self.assertIn("total", data["gallery"])
        self.assertIn("waiting", data["queue"])
        self.assertIn("unlinked", data["links"]["gallery"])

    def test_reset_without_confirmation_does_nothing(self):
        conn = studio_app.db()
        try:
            before = [c["text"] for g in studio_app.catalog(conn) for c in g["chips"]]
        finally:
            conn.close()
        for body in ({}, {"confirm": False}, {"confirm": "yes"}):
            res = self.client.post("/api/admin/catalog-reset", json=body)
            self.assertEqual(res.status_code, 400, body)
            self.assertEqual(res.get_json()["error"], "confirm_required")
        conn = studio_app.db()
        try:
            after = [c["text"] for g in studio_app.catalog(conn) for c in g["chips"]]
        finally:
            conn.close()
        self.assertEqual(after, before)

    def test_reset_replaces_the_catalog_and_keeps_gallery(self):
        conn = studio_app.db()
        try:
            gallery_before = conn.execute("SELECT COUNT(*) c FROM gallery").fetchone()["c"]
            presets_before = conn.execute("SELECT COUNT(*) c FROM presets").fetchone()["c"]
            self.assertGreater(gallery_before, 0)
            cat = studio_app.catalog(conn)
            cat = [g for g in cat if g["key"] != "texture"]      # 그룹 하나 지우고
            cat[0] = dict(cat[0], chips=[{"id": "shot-01", "text": "내가 바꾼 칩"}])
            studio_app.jset(conn, "catalog", cat)                # 칩도 바꿔 둔 상태
            conn.commit()
        finally:
            conn.close()

        res = self.client.post("/api/admin/catalog-reset", json={"confirm": True})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["groups_count"], 10)
        self.assertEqual(data["chips_count"], 154)
        self.assertEqual(data["before"]["catalog"]["groups"], 9)     # 초기화 전 상태도 함께
        self.assertEqual(data["after"]["gallery"]["total"], gallery_before)

        conn = studio_app.db()
        try:
            got = studio_app.catalog(conn)
            self.assertEqual([g["key"] for g in got], studio_app.CATALOG_ORDER)
            self.assertEqual([c["text"] for g in got for c in g["chips"]],
                             [c["text"] for g in studio_app.DEFAULT_CATALOG_IDS for c in g["chips"]])
            self.assertEqual(conn.execute("SELECT COUNT(*) c FROM gallery").fetchone()["c"],
                             gallery_before)
            self.assertEqual(conn.execute("SELECT COUNT(*) c FROM presets").fetchone()["c"],
                             presets_before)
        finally:
            conn.close()

    def test_reset_twice_stays_on_defaults(self):
        for _ in range(2):
            data = self.client.post("/api/admin/catalog-reset", json={"confirm": True}).get_json()
            self.assertEqual((data["groups_count"], data["chips_count"]), (10, 154))
        data = self.client.get("/api/admin/summary").get_json()
        self.assertTrue(data["catalog"]["is_default"])


class GalleryEditFormUiTest(unittest.TestCase):
    """갤러리 카드 '수정' 폼: 레이블 없이 제목·메모만, 메모는 기본 7줄, 상태 선택 없음."""

    def setUp(self):
        self.body = js_function("galleryEditForm")

    def test_labels_are_gone_and_placeholder_takes_their_place(self):
        self.assertNotIn("fieldlabel", self.body, "수정 폼에 레이블을 다시 넣지 않습니다")
        self.assertNotIn("el('label'", self.body)
        self.assertIn("tIn.placeholder = '제목'", self.body)
        self.assertIn("memoT.placeholder = '메모'", self.body)

    def test_memo_starts_at_seven_lines(self):
        self.assertIn("memoT.rows = 7", self.body)
        self.assertNotIn("memoT.rows = 2", self.body)
        self.assertIn("line-height:1.5", self.body)      # 일곱 줄이 빡빡해 보이지 않게

    def test_status_select_is_removed(self):
        self.assertNotIn("el('select')", self.body, "상태 셀렉트는 수정 폼에서 뺐습니다")
        self.assertNotIn("'생성 대기'", self.body)
        self.assertNotIn("'필터 차단'", self.body)
        self.assertNotIn("st.value", self.body)

    def test_form_has_only_two_inputs_and_the_button_row(self):
        children = re.findall(r"wrap\.appendChild\((.*?)\);", self.body)
        self.assertEqual(children, ["tIn", "memoT", "row"])

    def test_save_sends_only_title_and_memo(self):
        save = [line for line in self.body.splitlines() if "save.onclick" in line]
        self.assertEqual(len(save), 1)
        self.assertIn("updateGallery(g.id, { title: tIn.value, memo: memoT.value });", save[0])
        self.assertNotIn("status", save[0], "수정 폼은 status 를 보내지 않습니다")


class GalleryUpdateKeepsStatusTest(unittest.TestCase):
    """POST /api/gallery/<gid> 는 보낸 키만 바꿉니다 — 제목·메모만 보내면 상태는 그대로.

    수정 폼에서 상태를 빼고 나니, 실패(error)·차단(blocked)·생성 대기(pending) 카드가
    저장 한 번에 '완료'로 둔갑하지 않는지 DB 로 확인합니다.
    """

    GID = "g_editform_status"

    def setUp(self):
        self.client = studio_app.app.test_client()
        self._drop()

    def tearDown(self):
        self._drop()

    def _drop(self):
        conn = studio_app.db()
        try:
            conn.execute("DELETE FROM gallery WHERE id=?", (self.GID,))
            conn.commit()
        finally:
            conn.close()

    def _insert(self, status):
        now = studio_app.now_iso()
        conn = studio_app.db()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO gallery(id,client_id,title,memo,status,favorite,"
                "image,ref,options,prompt,created_at,updated_at,mode)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (self.GID, "", "예전 제목", "예전 메모", status, 0, None, None, "{}", "",
                 now, now, "t2i"))
            conn.commit()
        finally:
            conn.close()

    def _status_in_db(self):
        conn = studio_app.db()
        try:
            return conn.execute("SELECT status FROM gallery WHERE id=?", (self.GID,)).fetchone()["status"]
        finally:
            conn.close()

    def _save(self, payload=None):
        payload = payload if payload is not None else {"title": "새 제목", "memo": "새 메모"}
        res = self.client.post("/api/gallery/" + self.GID, json=payload)
        self.assertEqual(res.status_code, 200)
        return res.get_json()["item"]

    def test_title_and_memo_only_keeps_existing_status(self):
        self._insert("error")
        item = self._save()
        self.assertEqual(item["title"], "새 제목")
        self.assertEqual(item["memo"], "새 메모")
        self.assertEqual(item["status"], "error", "실패 카드가 완료로 바뀌면 안 됩니다")
        self.assertEqual(self._status_in_db(), "error")

    def test_every_status_survives_a_title_or_memo_save(self):
        for status in ("pending", "generating", "blocked", "done"):
            self._insert(status)
            self.assertEqual(self._save()["status"], status)
            self.assertEqual(self._status_in_db(), status)

    def test_status_can_still_be_sent_explicitly(self):
        self._insert("done")
        self.assertEqual(self._save({"status": "blocked"})["status"], "blocked")


class HtmlSanityTest(unittest.TestCase):
    """인라인 JS 문법(esprima) · id 중복/참조 · 태그 짝."""

    def test_inline_script_parses_with_esprima(self):
        try:
            import esprima
        except ImportError:
            self.skipTest("esprima 가 없어 문법 검사는 건너뜁니다")
        for src in re.findall(r"<script\b[^>]*>(.*?)</script>", HTML_TEXT, re.S | re.I):
            esprima.parseScript(src)        # 문법 오류면 예외

    def test_dom_ids_are_unique_and_referenced(self):
        sys.path.insert(0, str(ROOT / "tools"))
        try:
            import check_html
        finally:
            sys.path.pop(0)
        problems, stats = check_html.find_problems(HTML_TEXT)
        self.assertEqual(problems, [], "\n".join(problems))
        self.assertGreater(stats["ids"], 100)

    def test_admin_page_dom_ids_and_script(self):
        sys.path.insert(0, str(ROOT / "tools"))
        try:
            import check_html
        finally:
            sys.path.pop(0)
        problems, stats = check_html.find_problems(ADMIN_TEXT)
        self.assertEqual(problems, [], "\n".join(problems))
        self.assertIn('id="confirmChk"', ADMIN_TEXT)
        try:
            import esprima
        except ImportError:
            self.skipTest("esprima 가 없어 문법 검사는 건너뜁니다")
        esprima.parseScript(ADMIN_SCRIPT)


if __name__ == "__main__":
    unittest.main(verbosity=2)