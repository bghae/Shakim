# Qwen4-35B-A3B UNCENSORED (IQ2_XXS) 설치 · 실행

`dealignai/Qwen4-35B-A3B-UNCENSORED-GGUF` 의 **2비트 단일 파일**을 내 PC에서 돌리는 가이드입니다.
기준: RTX 3060 Ti 12GB VRAM · RAM 16GB · Windows · llama.cpp는 `E:\Programs\llama.cpp`, 모델·작업 드라이브 D. 목표는 **128K 컨텍스트 + 웹 UI**.

- 저장소: <https://huggingface.co/dealignai/Qwen4-35B-A3B-UNCENSORED-GGUF>
- 받을 파일: `Qwen4-35B-A3B-IQ2_XXS.gguf` (단일 파일, **22.4GB**)
- 엔진: `llama.cpp` **2026-12-03 이후 빌드** (Qwen4 지원 PR #33626 이후)
- 라이선스: DealignAI Community Model License v0.3 (원본 Qwen4는 Apache 2.0)

---

## 1. 기존 unsloth 2파일 버전과 무엇이 다른가

| 항목 | unsloth `UD-IQ2_XXS` (2파일) | dealignai `IQ2_XXS` (이 문서) |
|---|---|---|
| 파일 | 가중치 + 엔그램 **2개** (`-m`은 1번만, 2번은 같은 폴더에서 자동) | **1개** (엔그램이 IQ4_NL 정밀도로 파일 안에 들어 있음) |
| 다운로드 용량 | 약 24.5GB (13 + 11.5) | **22.4GB** |
| `--lazy-mode on` 상주 | 약 10~12GB | **약 10.1GiB 활성** (엔그램은 SSD에서 그때그때) |
| 없는 파일 때문에 안 뜨는 문제 | 2번 파일이 1순위 원인 | **해당 없음** (파일 하나만 있으면 됨) |
| 그 외 | 표준 큐웬4 | 이 매트릭스로 다시 보정, 비전·MTP·DFlash2 동봉, uncensored |

두 버전은 폴더를 나눠 두고 골라 쓰면 됩니다. 기존 `D:\models\qwen4`(unsloth)는 그대로 두고,
이 모델은 **`D:\models\qwen4-uncensored`** 에 받습니다.

---

## 2. 준비물

1. **llama.cpp** — <https://github.com/ggml-org/llama.cpp/releases> 에서 최신 Windows **CUDA** zip
   (`llama-b12xxx-bin-win-cuda-12.4-x64.zip`)을 받아 `E:\Programs\llama.cpp\` 에 풉니다(이 PC의 실제 위치).
   `llama-server.exe` 가 `E:\Programs\llama.cpp\` 바로 아래에 오면 됩니다.
   `E:\llama.cpp\` 나 `D:\llama.cpp\` 에 풀어도 배치 파일이 찾습니다.
   ```
   E:\Programs\llama.cpp\llama-server.exe --version
   ```
2. **hf CLI** (Hugging Face 다운로드 명령)
   ```
   pip install -U "huggingface_hub[cli]"
   ```
3. **디스크 여유 25GB 이상** (D 또는 E).

---

## 3. 모델 다운로드

명령 프롬프트나 PowerShell에서:

```
hf download dealignai/Qwen4-35B-A3B-UNCENSORED-GGUF Qwen4-35B-A3B-IQ2_XXS.gguf --local-dir D:\models\qwen4-uncensored
```

받고 나면 이렇게 됩니다.

```
D:\models\qwen4-uncensored\
  └─ Qwen4-35B-A3B-IQ2_XXS.gguf     ← 22.4GB, 이 파일 하나로 끝
```

> E 드라이브에 받으려면 `--local-dir E:\models\qwen4-uncensored` 로 바꾸면 됩니다(배치 파일이 두 경로를 다 찾습니다).

---

## 4. 실행

`qwen4-uncensored-run.bat` 을 모델 폴더(`D:\models\qwen4-uncensored\`)에 넣고 더블클릭하거나,
이 저장소 폴더에서 그냥 실행해도 됩니다. 배치 파일은 아래 순서로 파일을 찾습니다.

- `llama-server.exe`: `E:\Programs\llama.cpp\` → `E:\llama.cpp\` → `D:\llama.cpp\` → `PATH`
- 모델: bat 파일 옆 → `D:\models\qwen4-uncensored\` → `E:\models\qwen4-uncensored\` → bat 파일 아래 하위 폴더

경로가 다르면 bat 안의 `LLAMA=` / `MODEL=` 부분만 고치면 됩니다.

핵심 명령은 이렇습니다.

```
llama-server.exe ^
  -m D:\models\qwen4-uncensored\Qwen4-35B-A3B-IQ2_XXS.gguf ^
  -ngl all --n-cpu-moe 8 ^
  --load-mode mmap --lazy-mode on -ot per_layer_token_embd=CPU ^
  -fa on -ctk q8_0 -ctv q8_0 -c 131072 ^
  -np 1 --jinja ^
  --temp 1.0 --top-p 0.95 --top-k 20 --min-p 0.01 --presence-penalty 1.5 ^
  --host 0.0.0.0 --port 8080
```

| 옵션 | 뜻 |
|---|---|
| `-ngl all` | 모든 층을 GPU에 올림 |
| `--n-cpu-moe 8` | 전문가(MoE) 층 40개 중 8개를 시스템 램에 둠 — **속도 조절의 핵심 손잡이** |
| `--load-mode mmap --lazy-mode on -ot per_layer_token_embd=CPU` | 엔그램 표(20B)를 SSD에서 필요할 때 읽기 (이게 없으면 12GB 카드에 안 들어감) |
| `-fa on` | flash attention |
| `-ctk q8_0 -ctv q8_0` | KV 캐시 8비트 → 128K 컨텍스트 메모리 절반 |
| `-c 131072` | 128K 컨텍스트 |
| `-np 1` | 슬롯 1개 (4슬롯 기본값의 메모리 낭비 방지) |
| `--jinja` | 툴 호출(에이전트) 프롬프트 사용 |
| `--min-p 0.01 --presence-penalty 1.5` | 2비트의 반복 출력 방지 |
| `--host 0.0.0.0` | 같은 네트워크의 다른 기기에서도 접속 허용 (아래 주의) |

### `0.0.0.0` 주의

`--host 0.0.0.0` 으로 띄우면 **같은 공유기(같은 랜)에 붙은 노트북·휴대폰**에서도 열립니다.
예: `http://192.168.0.12:8080` (PC의 사설 IP). 서버에는 인증이 없으므로 **집 안 네트워크에서만** 쓰고,
외부에 열어 두지 마세요. PC에서만 쓰려면 `--host 127.0.0.1` 로 되돌리면 됩니다(기존 `qwen4-run.bat` 과 같은 설정).

---

## 5. 쓰는 방법

서버 로그에 `main: server is listening` 이 뜨면:

- **웹 채팅**: 브라우저에서 <http://127.0.0.1:8080>
- **OpenAI 호환 API**: `http://127.0.0.1:8080/v1`
  ```
  curl http://127.0.0.1:8080/v1/chat/completions ^
    -H "Content-Type: application/json" ^
    -d "{\"model\":\"qwen4\",\"messages\":[{\"role\":\"user\",\"content\":\"안녕\"}]}"
  ```
- **파이썬에서**
  ```python
  from openai import OpenAI
  client = OpenAI(base_url="http://127.0.0.1:8080/v1", api_key="none")
  r = client.chat.completions.create(
      model="qwen4",
      messages=[{"role": "user", "content": "안녕"}])
  print(r.choices[0].message.content)
  ```
- 끄기는 그 창에서 `Ctrl + C`.

---

## 6. 선택 사항 (필요할 때만)

같은 저장소에서 추가로 받아 배치 파일의 명령줄 끝에 붙이면 됩니다. **기본 배치는 이 셋을 쓰지 않습니다**(12GB VRAM에서 여유 확보).

| 하고 싶은 것 | 받을 파일 | 붙일 옵션 | 비고 |
|---|---|---|---|
| 이미지·영상 인식 | `mmproj-Qwen4-35B-A3B-BF16.gguf` (861MB) | `--mmproj mmproj-Qwen4-35B-A3B-BF16.gguf` | 비전 인코더가 VRAM을 더 씀 |
| MTP 추측 디코딩(조금 빠르게) | `mtp-Qwen4-35B-A3B-Q4_K_M.gguf` (1.3GB) | `-md mtp-Qwen4-35B-A3B-Q4_K_M.gguf --spec-type draft-mtp --spec-draft-n-max 3` | IQ2_XXS에는 Q4_K_M 드래프트가 맞음(수용률 47.8%) |
| 엔그램 정밀도 올리기 | `engram/Qwen4-35B-A3B-engram-Q8_0.gguf` (21.8GB) | `--ple engram/Qwen4-35B-A3B-engram-Q8_0.gguf` | 파일 안 엔그램(IQ4_NL)을 런타임에 교체. SSD 여유 필요 |

받는 예:

```
hf download dealignai/Qwen4-35B-A3B-UNCENSORED-GGUF mmproj-Qwen4-35B-A3B-BF16.gguf --local-dir D:\models\qwen4-uncensored
```

> `--spec-draft-n-max` 는 MTP만 쓸 때 1~3이 무난합니다. 12GB 카드에서 드래프트 모델까지 올리면
> `--n-cpu-moe` 를 2 정도 올려 VRAM을 비워 주는 편이 안전합니다.

---

## 7. 안 되거나 느릴 때

1. **메모리 부족으로 죽는다** → `--n-cpu-moe` 를 2 올립니다(8 → 10 → 12). 램이 16GB라 12를 넘기면 스왑이 생길 수 있습니다.
2. **VRAM이 남는데 느리다** → `--n-cpu-moe` 를 1씩 내립니다.
3. **첫 몇백 토큰이 느리다** → 정상입니다. 엔그램이 SSD에서 올라오는 구간입니다.
4. **출력이 반복된다** → `--presence-penalty` 1.5 → 1.8. `temperature=0`(그리디)은 2비트에서 특히 반복이 생기니 쓰지 마세요.
5. **`unknown pre-tokenizer`** → llama.cpp 빌드가 낡았습니다. 2026-12-03 이후 릴리스로 다시 받으세요.
6. **`failed to load model`** → 파일이 덜 받아졌는지 확인하세요(22.4GB). `hf download` 를 다시 실행하면 이어받습니다.
7. **컨텍스트를 더 늘리고 싶다** → `-c 262144`. KV 캐시를 q8_0으로 줄여 두어 늘어나는 폭은 1~2GB 수준이지만, 12GB 카드에서는 128K를 권장합니다.

---

## 8. 예상 속도와 주의

| 조건 | 예상 |
|---|---|
| IQ2_XXS · 128K · `--n-cpu-moe 8` | **25~35 tok/s** (12GB 카드 실측 36 tok/s, 램 16GB라 조금 낮게) |
| IQ2_XXS · 32K | 35~40 tok/s |

- 이 모델은 **uncensored**(거부 응답을 걷어낸 판본)입니다. 사실 확인이 필요한 답은 원본 Qwen4나 검색으로 교차 확인하세요.
- 라이선스 v0.3: **개인·연구·사내 업무용은 허용**, 외부에 추론 서비스를 열어 주는 것은 별도 계약이 필요합니다.
- 인용할 때는 원 저장소(<https://huggingface.co/dealignai>) 출처를 밝히도록 요청하고 있습니다.
