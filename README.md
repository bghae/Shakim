# Shakim

직접 만들어 돌려 보는 실습·도구 모음입니다. 폴더마다 독립적으로 실행되며, 각 폴더의
`README.md`에 설치·사용법이 자세히 적혀 있습니다.

| 폴더 | 무엇인가 | 시작하기 |
|---|---|---|
| [`local-photo-studio/`](local-photo-studio/) | 노트북에서 칩으로 프롬프트를 조립해 **생성 요청**을 누르면, 같은 공유기의 데스크톱 **WebUI Forge**(SDXL / Flux.1)가 사진을 만들어 주는 웹 앱. 한글 프롬프트를 NIM/Gemini로 영문 번역하고, 참조 이미지가 있으면 **ReActor**로 얼굴을 얹는다 (Flask + SQLite) | `cd local-photo-studio` → `run.bat` → `.env` 에 `FORGE_API_URL`·키 입력 → 화면 `http://127.0.0.1:5000/` |
| [`nim-model-compare/`](nim-model-compare/) | NVIDIA NIM에 올라온 여러 모델에 같은 질문을 보내 응답·속도·토큰·품질 점수를 비교하는 대화형 CLI (Python) | `cd nim-model-compare` → `run.bat` (Windows) 또는 `python main.py` |
| [`dsh-experiments/`](dsh-experiments/) | deepseek-harness(dsh)의 플러그인 조합·컨텍스트 제어를 실험하는 `--patch` 오버레이와 해설 (YAML/Markdown) | `cd dsh-experiments` → `README.md` → `dsh --profile web --patch overlays/03-spill-4000.patch.yml` |
| [`wepocketmodel/`](wepocketmodel/) | Tencent WePocketModel 1.0(WePM) 4B를 로컬에 설치하고 생성·임베딩·판단 세 능력을 단계별로 확인하는 테스트 프로젝트 (Python + Windows .bat) | `cd wepocketmodel` → `00_check_env.bat` → `01_install.bat` → … → `07_report.bat` |
| [`qwen4-uncensored/`](qwen4-uncensored/) | Qwen4-35B-A3B uncensored 2비트(IQ2_XXS, 22.4GB 단일 파일)를 llama.cpp로 128K 컨텍스트·웹 UI로 돌리는 설치 가이드와 실행 `.bat` | `cd qwen4-uncensored` → `README.md` → `qwen4-uncensored-run.bat` |
| [`installation_guide/`](installation_guide/) | 툴·엔진별 설치 가이드를 폴더로 나눠 모은 곳. [`qwen4-strata-magnitude/`](installation_guide/qwen4-strata-magnitude/) — 같은 Qwen4-35B-A3B를 llama.cpp 대신 **Strata · Magnitude** 두 엔진으로 돌려 보는 한국어 가이드와 단계별 `.bat` 6개 (12GB VRAM · 16GB RAM 기준, 포트 8095 / 10100) · [`webui-forge-local/`](installation_guide/webui-forge-local/) — **WebUI Forge** 설치·모델 준비·`--api` 모드와, 한글 프롬프트를 NIM/Gemini로 영문 번역해 자동 생성하는 테스트 스크립트 (포트 7860) | `cd installation_guide` → `README.md` → 폴더 선택 → 각 폴더의 `README.md` (예: `qwen4-strata-magnitude/01_install_strata.bat`, `webui-forge-local/run_translate_test.bat`) |

앞으로 실습이 늘면 이 표에 한 줄씩 추가합니다.

## 공통 규칙

- API 키는 각 폴더의 `.env`에만 두고 저장소에는 올리지 않습니다(`.env.example`만 커밋).
- 실행 결과물(로그·CSV·모델 파일)은 `.gitignore`로 제외합니다.
- Windows 스크립트(`.bat`)는 ASCII + CRLF로 저장합니다(코드페이지 문제 예방). 화면에 한글을 내보내야 하는 경우에만 UTF-8(BOM 없음) + `chcp 65001` + CRLF를 씁니다(`installation_guide/`의 가이드들).
