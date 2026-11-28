"""NIM 모델 비교 CLI (nim-model-compare).

NVIDIA NIM(OpenAI 호환 API)에 올라온 여러 모델에 같은 질문을 보내고,
응답 본문·응답 시간·토큰 수를 나란히 보여 주며, 심판 모델로 품질 점수를 매기는
텍스트 기반 도구입니다.

패키지 구성
    api.py        NIM 호출 계층(NimClient) + 네트워크 없는 DryRunClient
    config.py     환경변수(.env)와 실행 설정
    commands.py   슬래시 명령 파서
    selection.py  비교 대상 모델 선택 상태
    render.py     콘솔 출력용 표/텍스트 정렬
    progress.py   진행 상황 한 줄(도착·대기·문항 진행) 문장
    judge.py      심판 프롬프트와 점수 파싱
    suite.py      기본 질문 묶음(10~15개)
    store.py      결과 누적 및 CSV 저장
    app.py        대화형 REPL 본체
"""

__version__ = "0.3.1"
