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
import sys
import tempfile
import threading
import time
import unittest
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
    """WebUI Forge(/sdapi/v1/*)와 NVIDIA NIM(/v1/chat/completions)을 함께 흉내 냅니다."""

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

    # ---- POST ----
    def do_POST(self):
        server = self.server
        if self.path.startswith("/sdapi/v1/txt2img"):
            body = self._read_body()
            server.payloads.append(body)
            if server.fail_status:
                return self._json(server.fail_status, {"error": "mock failure"})
            return self._json(200, {
                "images": [PNG_B64],
                "info": json.dumps({"seed": 12345, "sd_model_name": "mock"}),
            })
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
        cls.server.nim_calls = []
        cls.server.gemini_calls = []
        cls.server.fail_status = 0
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
        self.server.nim_calls.clear()
        self.server.gemini_calls.clear()
        self.server.fail_status = 0

    # ------------------------------------------------------------------
    def _generate(self, **body):
        body.setdefault("options", {"bg": ["bg-03"]})
        body.setdefault("prompt", "카페 창가에 앉은 여성, 아침 자연광")
        body.setdefault("ref", {"id": "none", "label": "참조 없음"})
        body.setdefault("model_type", "sdxl")
        body.setdefault("translator", "nim")
        body.setdefault("restore_face", "None")
        response = self.client.post("/api/generate", json=body)
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        data = response.get_json()
        self.assertTrue(data["ok"])
        return data["item"]["id"]

    def _wait(self, gid, timeout=20):
        deadline = time.time() + timeout
        item = None
        while time.time() < deadline:
            payload = self.client.get("/api/gallery?limit=20").get_json()
            item = next((x for x in payload["items"] if x["id"] == gid), None)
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
