# Shakim

직접 만들어 돌려 보는 실습·도구 모음입니다. 폴더마다 독립적으로 실행되며, 각 폴더의
`README.md`에 설치·사용법이 자세히 적혀 있습니다.

| 폴더 | 무엇인가 | 시작하기 |
|---|---|---|
| [`nim-model-compare/`](nim-model-compare/) | NVIDIA NIM에 올라온 여러 모델에 같은 질문을 보내 응답·속도·토큰·품질 점수를 비교하는 대화형 CLI (Python) | `cd nim-model-compare` → `run.bat` (Windows) 또는 `python main.py` |
| [`dsh-experiments/`](dsh-experiments/) | deepseek-harness(dsh)의 플러그인 조합·컨텍스트 제어를 실험하는 `--patch` 오버레이와 해설 (YAML/Markdown) | `cd dsh-experiments` → `README.md` → `dsh --profile web --patch overlays/03-spill-4000.patch.yml` |

앞으로 실습이 늘면 이 표에 한 줄씩 추가합니다.

## 공통 규칙

- API 키는 각 폴더의 `.env`에만 두고 저장소에는 올리지 않습니다(`.env.example`만 커밋).
- 실행 결과물(로그·CSV·모델 파일)은 `.gitignore`로 제외합니다.
- Windows 스크립트(`.bat`)는 ASCII + CRLF로 저장합니다(코드페이지 문제 예방).
