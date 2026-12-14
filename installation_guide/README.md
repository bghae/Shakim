# installation_guide

같은 PC에서 엔진·런타임을 바꿔 가며 설치하고 돌려 보는 가이드를 모아 둡니다.
**가이드 하나가 폴더 하나**이고, 각 폴더 안에 `README.md`(설명)와 실행 순서대로 번호를 붙인 `.bat` 파일이 들어 있습니다.

| 가이드 | 무엇을 다루나 | 기준 환경 | 시작하기 |
|---|---|---|---|
| [`qwen4-strata-magnitude/`](qwen4-strata-magnitude/) | 같은 Qwen4-35B-A3B를 llama.cpp 대신 **Strata · Magnitude** 두 엔진으로 돌려 보기 | RTX 3060 Ti 12GB VRAM · RAM 16GB, 포트 8095 / 10100 | [`README.md`](qwen4-strata-magnitude/README.md) → `01_install_strata.bat` → … → `06_magnitude_register_local_gguf.bat` |
| [`webui-forge-local/`](webui-forge-local/) | 로컬 이미지 생성 툴 **WebUI Forge** 설치·모델 준비·`--api` 켜기와, 한글 프롬프트를 NIM/Gemini로 영문 번역해 자동 생성하는 테스트 스크립트 | RTX 3060 Ti 12GB VRAM · RAM 16GB, 포트 7860 | [`README.md`](webui-forge-local/README.md) → `run_translate_test.bat` |

## 폴더 규칙

- **가이드 하나 = 폴더 하나.** 폴더 이름은 `모델-엔진` 꼴로, 소문자와 하이픈만 씁니다 (예: `qwen4-strata-magnitude`).
- 배치 파일은 `01_`, `02_` … 처럼 **실행 순서대로 번호**를 붙이고, 그 폴더 `README.md`의 "실행 순서" 표와 번호를 맞춥니다.
- `.bat`는 UTF-8(BOM 없음) + `chcp 65001` + CRLF로 저장합니다. 화면에 한글을 내보내는 스크립트가 많기 때문입니다. (ASCII만 쓰는 스크립트는 ASCII + CRLF로 두어도 됩니다.)
- 새 가이드를 추가하면 이 표에 한 줄을 넣고, 루트 `README.md` 표의 `installation_guide/` 설명에도 반영합니다.
