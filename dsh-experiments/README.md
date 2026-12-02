# dsh-experiments

`deepseek-harness`(이하 dsh)의 플러그인 트리를 직접 만져 보기 위한 실험 모음입니다.
프로필 파일을 고치지 않고, 실행할 때 `--patch`로 오버레이 YAML 한 장만 얹는 방식이라
파일을 빼고 다시 실행하면 그대로 원래 구성으로 돌아옵니다.

- 기준 버전: dsh `0.2.3-alpha.3` (저장소 커밋 `841f76d3`)
- 근거: 전부 dsh 저장소의 패키지 README와 패치 파일입니다. 각 항목에 경로를 적었습니다.
- 확인 시점: 2026-12-02

## 폴더 구성

| 파일 | 내용 |
|---|---|
| `dsh-플러그인-조합-실험.md` | 배경 설명과 실험 후보별 상세 분석(플러그인 목록, 실험 방법, 지표, 확인 안 된 것) |
| `overlays/03-spill-4000.patch.yml` | 툴 결과 인라인 예산 12500 → 4000 |
| `overlays/04-preset-exp-nopruner.patch.yml` | 툴 결과 프루너를 뺀 실험용 프리셋 |
| `overlays/05-preset-exp-compact50.patch.yml` | 자동 압축 임계 0.8 → 0.5, 보존 0.16 → 0.3 |
| `overlays/06-session-control.patch.yml` | 세션 간 메시지 도구 활성화 |
| `overlays/07-acp-3agents.patch.yml` | Gemini CLI · OpenCode · Hermes를 ACP 자식으로 붙이기 |
| `overlays/08-standard-minimal-acp.patch.yml` | 기존 standard·minimal 프리셋에 `agy acp` · `opencode acp` · `hermes acp` 위임 툴 3종 추가 |
| `overlays/09-standard-minimal-acp-nohermes.patch.yml` | `08`에서 hermes를 주석 처리한 2종(`agy` · `opencode`) 버전. opencode는 실제 `.exe` 경로, permission은 `allow` |

`03`~`06`은 모두 독립적으로 쓸 수 있고, `07`·`08`은 프리셋을 새로 만들거나 다시 선언하므로
각각 따로 얹는 것을 전제로 만들었습니다. 어느 쪽이든 한 번에 한 장만 얹습니다.

## 1. 구조 — 코어가 아니라 겹쳐 쌓은 패치 레이어

dsh에는 단일 코어가 없습니다. 프로필 하나가 여러 장의 패치 레이어를 순서대로 겹쳐서
만든 플러그인 트리입니다.

```
dsh-base 번들 패치        packages/bundle/base/cordis.patch.yml
dsh-web-app 번들 패치     packages/bundle/web-app/cordis.patch.yml
   └ 프리셋 4장           packages/bundle/web-app/presets/{standard,cordis,ptc,minimal}.patch.yml
사용자 프로필 패치        %USERPROFILE%\.dsh\profiles\web\cordis.patch.yml
홈 패치                   %USERPROFILE%\.dsh\cordis.patch.yml
--patch 로 준 오버레이    실행할 때마다 마지막에 한 장 더 얹힘
```

웹 프로필은 여기서 **두 개의 평면**을 나눕니다.

| 평면 | 성격 |
|---|---|
| 호스트 평면 | 세션·프로바이더·저장소·권한·스필처럼 호스트 수명에 붙는 플러그인 |
| 에이전트 프리셋 평면 | 세션마다 다른 구성을 주기 위해, 툴과 압축 플러그인을 프리셋의 자식으로 다시 넣은 층 |

base가 정의한 툴 행(`tool-fs`, `tool-bash`, `tool-result-pruner`, `tool-subagent` …)은
웹 패치에서 `disabled: true`로 꺼 두고, 같은 패키지를 에이전트 프리셋의 자식으로 다시
넣습니다(web-app `cordis.patch.yml`의 "the agent plane moves behind agent presets" 주석).
그래서 **세션의 프리셋을 바꾸면 툴 카탈로그가 통째로 바뀝니다.** 파일을 고치지 않고
프리셋만 골라도 되는 첫 실험이 바로 이것입니다.

주의할 함정도 여기서 나옵니다. `compaction-basic`, `tool-result-pruner`, `tool-fs` 같은
id가 호스트 평면과 프리셋 자식 양쪽에 존재합니다. 패치 문법은 id가 같으면 기존 행을
덮어쓰는데, 중첩된 그룹 자식까지 확실히 도달한다는 보장이 문서에 없습니다. 그래서
`04`, `05`, `07`은 `- id:` 한 줄로 자식을 찌르지 않고, **프리셋을 통째로 다시 선언한 뒤
그 안에서만 고칩니다.** 그 대가로 프리셋 자식 목록이 교체되므로, dsh를 업그레이드해
기본 프리셋이 바뀌어도 자동으로 따라가지 않습니다
(`packages/preset/agent-preset-registry/README.md`의 Known Limitations).

## 2. 컨텍스트 방어선 네 겹

긴 세션에서 문맥이 터지지 않는 이유입니다. 위에서부터 싸고(모델 호출 없음), 아래로 갈수록
비쌉니다(요약 모델 호출 있음).

| 층 | 패키지 | 언제 | 하는 일 |
|---|---|---|---|
| 0 | `dsh-spill-local` + `dsh-spill-policy` | 툴 결과가 나올 때마다 | `maxInlineTokens`(기본 12500 추정 토큰)를 넘으면 결과를 파일로 저장하고, 모델에는 앞·뒤 일부와 파일 경로만 보여 줍니다 |
| 1 | `dsh-compaction-tool-result-pruner` | 압축 트리거가 걸린 뒤에만 | 8192자 초과 툴 결과를 앞 4096자 + 생략 + 뒤 1024자로 자릅니다(모델 호출 없음) |
| 2 | `dsh-compaction-basic` | 문맥 압력이 임계를 넘을 때 | 오래된 구간을 요약 한 덩어리로 바꿉니다. 최근 16%는 원문 유지 |
| 3 | `dsh-compaction-basic`의 오버플로 복구 | 제공자가 `CONTEXT_WINDOW_EXCEEDED`를 돌려줬을 때 | 임계를 무시하고 최대한 잘라 요약한 뒤 한 번 재시도 |
| 보조 | `dsh-token-meter` | 항상 | 위 결정들이 같은 자를 쓰도록 재생 기반으로 토큰을 잽니다 |

기본 임계값은 `floor(min(W×0.8, W − O − 65536))`(W = 모델 창, O = 출력 예약)입니다.
요약 호출은 원 대화의 프리픽스를 바이트 그대로 재생해 KV 캐시를 재사용합니다
(`packages/compaction/compaction-basic/README.md`).

응답이 max 토큰에서 잘리는 문제는 이 네 겹과 다른 축(출력 상한)이며, 웹 세션에서 그 값을
조절하는 화면은 확인하지 못했습니다. `dsh-플러그인-조합-실험.md` 9장에 확인 안 된 항목으로
정리해 두었습니다.

## 3. 오버레이 목록

| 파일 | 바꾸는 것 | 관련 패키지 | 기대 효과 |
|---|---|---|---|
| `03-spill-4000` | `spill-policy.maxInlineTokens` 12500 → 4000 | `dsh-spill-policy` | 큰 툴 결과가 훨씬 자주 파일로 빠짐. 입력 토큰은 줄고 파일 재읽기 왕복은 늘어남 |
| `04-preset-exp-nopruner` | 표준 프리셋 복제본에서 `tool-result-pruner` 한 줄 제거 | `dsh-compaction-tool-result-pruner` | 압축이 요약만으로 버티는지 확인. 요약 손실(경로·에러 문자열) 관찰 |
| `05-preset-exp-compact50` | `compaction-basic`의 `thresholdRatio` 0.5, `retainRatio` 0.3 | `dsh-compaction-basic` | 더 이른 압축, 최근 30% 원문 유지. 요약 비용·지연과 품질의 손익분기점 탐색 |
| `06-session-control` | `tool-session-control`의 `disabled: true` → `false` | `dsh-tool-session-control` | `session_send_message`로 다른 일반 세션에 지시·결과 전달 |
| `07-acp-3agents` | `subagent-acp` 프로바이더 3개 + 그 툴을 담은 새 프리셋(`Exp · ACP 3 agents`) | `dsh-subagent-acp`, `dsh-tool-subagent` | Gemini CLI·OpenCode·Hermes에 위임하는 툴 3개 노출 |
| `08-standard-minimal-acp` | `subagent-acp` 프로바이더 3개(`agy`·`opencode`·`hermes`) + **기존 `standard`·`minimal` 프리셋을 같은 id로 다시 선언**해 delegation 그룹에 위임 툴 3개 추가 | `dsh-subagent-acp`, `dsh-tool-subagent`, `dsh-agent-preset` | 새 프리셋을 만들지 않고 원래 쓰던 standard·minimal에서 바로 `subagent_antigravity`·`subagent_opencode`·`subagent_hermes` 사용 |
| `09-standard-minimal-acp-nohermes` | `08`과 같되 hermes 행 3곳(호스트 1 + 툴 2)을 주석 처리해 **`agy`·`opencode` 2종만** 남김 | `dsh-subagent-acp`, `dsh-tool-subagent`, `dsh-agent-preset` | DSH의 Windows Job 격리에서 hermes `session/new`가 멈추는 환경을 피해 2종만 쓸 때. opencode는 `.exe` 절대 경로, permission은 `allow`(자식이 파일·명령 사용) |

### 되돌리는 방법

오버레이는 프로필 파일을 건드리지 않으므로, **`--patch` 옵션을 빼고 다시 실행하면 끝**입니다.
`04`, `05`, `07`이 추가하는 프리셋과, `08`이 다시 선언하는 `standard`·`minimal`은 그 실행에서만
보이고, 세션별 프리셋 선택도 새 세션에서 다시 고르면 됩니다(기존 세션은 원래 프리셋을 유지).

프로필에 남기고 싶을 때만 `%USERPROFILE%\.dsh\profiles\web\cordis.patch.yml` 끝에 같은
항목을 덧붙입니다. 기존 내용은 지우지 말고 뒤에 붙이고, 프로필 패치를 고쳤을 때는
재시작이 필요합니다.

## 4. 실행 방법

dsh 체크아웃에서 실행합니다(예: `D:\project\...\deepseek_harness`). 오버레이 경로는 이
폴더를 복사해 둔 위치 기준입니다.

```powershell
# 오버레이 한 장 얹어서 실행
pnpm dsh --profile web --patch ".\dsh-experiments\overlays\03-spill-4000.patch.yml"

# 서버를 띄우지 않고 결과 구성만 확인 (검증용)
pnpm dsh --profile web --patch ".\dsh-experiments\overlays\03-spill-4000.patch.yml" --dump-config |
  Select-String -Pattern 'spill-policy' -Context 0,4

# 기준선 저장
pnpm dsh --profile web --dump-default-config | Out-File -Encoding utf8 dump-default.yml

# 프리셋 자식 목록 확인
pnpm dsh --profile web --dump-config | Out-File -Encoding utf8 dump-now.yml
Select-String -Path dump-now.yml -Pattern 'preset-standard' -Context 0,40
```

`04`, `05`, `07`은 프리셋을 추가하고 `08`은 `standard`·`minimal`을 덮어쓰므로, 실행한 뒤
**새 세션에서 해당 프리셋(`08`은 기존 standard 또는 minimal)을 골라야** 효과가 나타납니다
(설정 → General → Coding Tools를 켜야 실험용 프리셋이 목록에 보입니다).

> `04`와 `05`의 `skill-filesystem.customSkillDirs`에는 특정 체크아웃 경로
> (`D:/project/pickle_proj/deepseek_harness/...`)가 적혀 있습니다. 설치 위치가 다르면 그
> 줄을 자기 경로로 고쳐야 합니다. `07`은 업스트림과 같은 패키지 해석식
> (`!!js … createRequire(baseUrl)…`)을 그대로 두었으므로, 오버레이를 dsh 체크아웃 안에
> 두면 그대로 동작합니다.

## 5. 실험 순서

되돌리기 쉬운 것부터, 체감이 큰 것부터 진행합니다. 한 번에 하나만 바꾸고, 바뀐 것 하나만
기록합니다.

| # | 실험 | 방법 | 난이도 | 시간 |
|---|---|---|---|---|
| E1 | 프리셋 standard → minimal | UI에서 프리셋 선택만 | ★ | 10분 |
| E2 | 동시 툴 호출 10 → 1 | Plugins → Agent loop → Parallel tool calls | ★ | 5분 |
| E3 | 툴 결과 인라인 예산 4000 | `overlays/03` | ★★ | 30분 |
| E4 | 툴 결과 프루너 제거 | `overlays/04` + 프리셋 선택 | ★★★ | 1시간 |
| E5 | 자동 압축을 더 이르게 | `overlays/05` + 프리셋 선택 | ★★★ | 1시간 |
| E6 | 세션 간 메시지 켜기 | `overlays/06` | ★★ | 1시간 |
| E7 | Claude Code / Codex 위임 | Plugins → Official 토글 | ★★ | 1시간 |
| E8 | Gemini CLI / OpenCode / Hermes 위임 | `overlays/07` + 프리셋 선택 | ★★★ | 1시간 |

E1·E2는 파일을 만지지 않으므로 "바꾸면 이렇게 달라지는구나"를 먼저 몸으로 익히는 단계입니다.
E8은 6장에서 따로 설명합니다.

## 6. ACP 위임 오버레이 (`07-acp-3agents`)

### 무엇을 넣나

`dsh-subagent-acp`는 ACP(Agent Client Protocol)를 말하는 외부 프로세스를 자식으로 띄우는
백엔드입니다(`packages/subagent/subagent-acp/README.md`). **인스턴스 하나가 command 하나**를
띄우므로, 에이전트마다 행을 따로 만들고 `providerName`을 다르게 줍니다.

| providerName | command | args | 비고 |
|---|---|---|---|
| `gemini` | `gemini` | `--acp` | Gemini CLI의 ACP 모드(`--experimental-acp`는 폐기 예정 별칭) |
| `opencode` | `opencode` | `acp` | OpenCode 내장 ACP 서버. 먼저 `opencode auth login` |
| `hermes` | `hermes` | `acp` | Hermes Agent. ACP extra 설치가 필요(`hermes acp --check`로 확인) |

프로바이더만 등록하면 모델에게는 아무 툴도 보이지 않습니다. 그래서 표준 프리셋 복제본
(`Exp · ACP 3 agents`)의 delegation 그룹에 `dsh-tool-subagent` 행 세 개를 넣어
`subagent_gemini`, `subagent_opencode`, `subagent_hermes` 툴로 노출했습니다. 호스트 평면과
에이전트 평면을 한 파일에서 같이 다루는 이유입니다.

### 쓰는 법

```powershell
pnpm dsh --profile web --patch ".\dsh-experiments\overlays\07-acp-3agents.patch.yml"
```

새 세션에서 프리셋 **Exp · ACP 3 agents**를 고른 뒤, "`subagent_opencode`로 이 저장소의
테스트 실패 원인을 분석해 줘"처럼 툴 이름을 지정해 위임합니다.

### 알아 둘 제약

- **실행마다 새 프로세스**입니다. 프로세스 풀링이 없어 위임 1건마다 실행·핸드셰이크 비용을
  냅니다.
- **부모 대화는 넘어가지 않습니다.** 자식은 작업 내용과 작업 디렉터리만 받고, 부모에게는
  최종 답변만 돌아옵니다(중간 메시지·툴 트래픽은 부모 세션에 안 들어옴).
- **이어서 지시할 수 없습니다.** ACP 자식은 일회성이고 `send_message`를 받지 않습니다.
- **권한 요청은 자동 응답**입니다. `permission: reject`(기본)면 파일 수정·명령 실행 요청을
  거절하고, `allow`면 첫 허용 옵션을 고릅니다. 코드 수정까지 맡기려면 `allow`로 바꿔야
  하지만, 그만큼 자식이 워크스페이스를 실제로 건드립니다.
- **시작 시 능력이 없습니다.** ACP 백엔드는 `agentPreset`, `agentOptions`, `maxDepth`,
  구조화 출력을 광고하지 않아 요청하면 거부됩니다. 그래서 툴 행에
  `maxDepth: 'provider-managed'`를 적었고, `modelSelection`/`modelDiscovery`는 붙이지
  않았습니다.
- **패키지 위치**: `dsh-subagent-acp`는 base/web-app 번들의 의존성이 아닙니다. 모노레포
  체크아웃에서 pnpm으로 돌리면 워크스페이스 패키지로 해석되지만, npm으로 dsh만 설치한
  환경이라면 따로 설치해야 합니다.
- **인증은 각 CLI의 것**을 씁니다. 부모의 자격증명 형태 환경변수는 자식에게서 지워지므로,
  API 키로 인증하는 CLI는 `config.env`에 명시해야 합니다.
- **Windows**: `command`는 실행 파일 경로여야 합니다. npm 전역 설치가 만드는 `.cmd` 심을
  그대로 부르면 실행이 실패할 수 있으니, 문제가 생기면 `where gemini` 등으로 실제 경로를
  찾아 `command`에 넣습니다.
- `dsh-subagent-acp`는 대화의 확정된 `agent_message_chunk` 텍스트만 수집합니다. 사고 과정과
  툴 활동은 자식 세션 로그에만 남습니다.

### 08 — 새 프리셋 없이 원래 프리셋에 얹기 (`08-standard-minimal-acp`)

`07`은 프리셋을 하나 더 만들어 목록에서 골라야 하지만, `08`은 **원래 쓰던 standard·minimal을
같은 id로 다시 선언하면서** delegation 그룹 끝에 위임 툴 3개만 덧붙입니다. 새 프리셋을 고르지
않아도 되고, minimal(툴이 거의 없는 프리셋)에도 위임 툴만 얹어 쓸 수 있습니다.

| providerName | command | args | 비고 |
|---|---|---|---|
| `antigravity` | `agy` | `acp` | Gemini CLI가 Antigravity CLI(`agy`)로 바뀌어 백엔드를 `agy acp`로 둠. 설치 확인 `agy acp --help`, 로그인 `agy acp --login` 또는 대화형 `agy` 1회 |
| `opencode` | `opencode` | `acp` | 먼저 `opencode auth login` |
| `hermes` | `hermes` | `acp` | ACP extra 설치 필요(`hermes acp --check`) |

```powershell
pnpm dsh --profile web --patch ".\dsh-experiments\overlays\08-standard-minimal-acp.patch.yml"
```

`07`과 달리 프리셋 자식 목록을 통째로 다시 선언하므로, dsh 업그레이드가 바꾼 standard·minimal
기본값은 자동으로 따라오지 않습니다(2장의 함정과 같은 이유). 그리고 `07`과는
`subagent-acp-opencode`·`subagent-acp-hermes` 행 id가 겹치므로, 둘 중 한 장만 얹는 것을
권합니다.

### 09 — hermes를 뺀 2종 버전 (`09-standard-minimal-acp-nohermes`)

DSH는 자식을 Windows Job 객체에 넣는데, hermes는 그 안에서 `CREATE_BREAKAWAY_FROM_JOB`을
허용받지 못해 gateway를 띄우지 못하고 `session/new`가 무응답으로 멈춥니다(`windows_breakaway_unavailable`,
WinError 5 — cmd 콘솔에서 직접 실행하면 정상). hermes 쪽도 Job이 breakaway를 거부하는 환경에서는
gateway 시작을 거부한다고 문서에 적어 둔 설계 이슈라, `09`는 hermes 행 3곳을 주석 처리하고
`agy`·`opencode` 2종만 남긴 판본입니다. hermes는 cmd에서 직접 씁니다.

`08`과 달라진 점은 세 가지입니다.

- hermes 호스트 행 1개 + 툴 행 2개를 주석 처리 (재활성화는 주석 해제)
- `opencode`의 `command`를 실제 `.exe` 절대 경로로 — DSH의 실행 파일 탐색이 확장자 없는 명령에
  `.com`/`.exe`만 시도해서, npm 전역 설치가 만드는 `.cmd` 심(`opencode`)으로는 `spawn opencode ENOENT`
- `permission: reject` → `allow` (자식이 파일을 쓰고 명령을 실행하게 함)

```powershell
pnpm dsh --profile web --patch ".\dsh-experiments\overlays\09-standard-minimal-acp-nohermes.patch.yml"
```

## 7. 무엇을 보고 판단할까

실험 앞뒤로 같은 프롬프트 5개를 던지고 아래를 적습니다.

| 지표 | 어디서 |
|---|---|
| 문맥 압력 | 세션 패널의 컨텍스트 미터(`contextPressure`) |
| 문맥 구성 | `contextBreakdown`(시스템/툴/메시지) — 툴 정의가 먹는 양 |
| 압축 시점·회수량 | 로그의 `compaction/summary` → `shadowedTokenCount` |
| 프루닝 여부 | 로그의 `compaction/prune` |
| 툴 실패·재시도 | 세션 로그, `repeat-tool-reminder` 발동 여부 |
| 응답 잘림 | 화면 |
| 위임 결과 | 툴 결과의 stop reason과 소요 시간, 워크스페이스 변경 여부 |

세션 로그는 `/export`로 내려서 확인합니다.

## 8. 확인하지 못한 것

- 이 환경에는 dsh가 설치되어 있지 않아, 오버레이를 실제로 띄워 본 검증은 하지 못했습니다.
  YAML 구조(파서 통과, 프리셋 자식 24개, delegation 그룹 8개)만 검증했습니다.
- 사용자 클론의 실제 엔트리 수와 패키지 목록.
- 웹 세션의 출력 토큰 상한을 조절하는 화면.
- 프로필 패치의 `- id:`가 프리셋 그룹의 중첩 자식까지 도달하는지.
- 세 CLI의 실제 ACP 초기화 성공 여부(인증 상태, Windows 실행 파일 경로).

## 참고

- dsh 저장소: <https://github.com/deepseek-ai/deepseek-harness>
- ACP 지원 에이전트 목록: <https://agentclientprotocol.com/get-started/agents>
- Gemini CLI ACP 모드: <https://github.com/google-gemini/gemini-cli/blob/main/docs/cli/acp-mode.md>
- OpenCode ACP: <https://opencode.ai/docs/cli/acp>
- Hermes Agent ACP: <https://hermes-agent.nousresearch.com/docs/user-guide/features/acp>
