# dsh 플러그인 조합 실험 — 후보 정리와 실행 순서

작성 2026-12-02 · 대상 저장소 `deepseek-ai/deepseek-harness` · 확인한 커밋 `841f76d3`(릴리스 `dsh 0.2.3-alpha.3`)
근거는 전부 저장소 안의 파일이다(경로를 각 항목에 적었다). 네 PC의 클론은 내가 볼 수 없으니, 버전이 다르면 4장의 명령으로 네 쪽 실제 트리를 먼저 뽑아서 대조해라.

---

## 1. 큰 그림부터 — 지금 네가 쓰고 있는 게 무엇으로 조립되어 있나

dsh는 코어가 없다. 프로필 하나가 **패치 레이어 여러 장을 순서대로 겹쳐서** 만들어진 플러그인 트리다.

```
dsh-base 번들 패치        →  packages/bundle/base/cordis.patch.yml        (행 정의 102개)
dsh-web-app 번들 패치     →  packages/bundle/web-app/cordis.patch.yml     (추가·덮어쓰기 140개)
   └ 프리셋 4장           →  packages/bundle/web-app/presets/{standard,cordis,ptc,minimal}.patch.yml
네 프로필 패치            →  %USERPROFILE%\.dsh\profiles\web\cordis.patch.yml
홈 패치                   →  %USERPROFILE%\.dsh\cordis.patch.yml
--patch 로 준 오버레이    →  실행할 때마다 마지막에 얹히는 한 장
```

여기서 **웹 프로필의 가장 중요한 구조적 사실** 하나.

> 웹은 "호스트 평면"과 "에이전트 평면"을 나눈다. base가 정의한 툴 행들(`tool-fs`, `tool-bash`, `tool-result-pruner`, `tool-subagent` …)은 웹 패치에서 **일부러 `disabled: true`로 꺼 두고**, 같은 패키지를 **에이전트 프리셋의 자식으로 다시 넣는다.**
> 근거: web-app `cordis.patch.yml` 560행 근처의 주석 "the agent plane moves behind agent presets" + 그 뒤 `- id: tool-fs / disabled: true` 목록.
> 이유도 주석에 있다 — 세션마다 다른 툴 구성을 주려고. 그래서 **세션의 프리셋을 바꾸면 툴 카탈로그가 통째로 바뀐다.**

이 구조가 실험 설계에 주는 결론은 두 가지다.

1. **프리셋을 바꾸는 것이 가장 싸고 가장 극적인 "빼기" 실험**이다. 파일을 하나도 안 고치고 UI에서 고른다.
2. 반대로, 프리셋 자식(`compaction-basic`, `tool-result-pruner` 등)을 프로필 패치에서 `- id:`로 골라 끄는 건 **위험하다**. 같은 id의 행이 호스트 평면에도 (꺼진 채로) 존재해서, 어느 쪽을 치는지가 문서로 보장되지 않는다(3장 함정 참고).

### 그리고 네가 관찰한 "긴 세션에서 안 망가지는 이유"

컨텍스트 방어선이 **네 겹**으로 깔려 있다. 위에서부터(싸고 모델 호출 없음) 아래로(비싸고 모델 호출 있음) 내려간다.

| 층 | 패키지 | 언제 | 하는 일 |
|---|---|---|---|
| 0 | `dsh-spill-local` + `dsh-spill-policy` | 툴 결과가 나올 때마다 | 결과가 `maxInlineTokens`(기본 12500 추정 토큰)를 넘으면 파일로 저장하고, 모델에는 앞/뒤 일부 + 파일 경로만 보여준다 |
| 1 | `dsh-compaction-tool-result-pruner` | **압축 트리거가 걸린 뒤에만** | 8192자 넘는 툴 결과를 앞 4096자 + "중간 생략" + 뒤 1024자로 자른다 (모델 호출 없음) |
| 2 | `dsh-compaction-basic` | 문맥 압력이 임계 넘을 때 | 오래된 구간을 요약 한 덩어리로 바꾼다. 최근 16%는 원문 유지 |
| 3 | `dsh-compaction-basic`의 오버플로 복구 | 제공자가 `CONTEXT_WINDOW_EXCEEDED`를 돌려줬을 때 | 임계 무시하고 최대한 잘라 요약한 뒤 **한 번 재시도** |
| 보조 | `dsh-token-meter` | 항상 | 위 결정들이 모두 같은 자(尺)를 쓰도록 재생 기반으로 토큰을 잰다. 모델 호출 없음 |

기본 임계값은 `floor(min(W×0.8, W − O − 65536))` (W=모델 창, O=출력 예약). 요약 호출은 **원 대화의 프리픽스를 바이트 그대로 재생**해서 KV 캐시를 재사용한다 — 그래서 압축이 생각보다 싸다. (`packages/compaction/compaction-basic/README.md`)

네가 본 "가끔 max 토큰에서 잘린다"는 이 방어선과는 다른 축이다. 그건 **출력 상한** 문제이고, 위 4겹은 전부 **입력 문맥** 문제를 다룬다. 출력 상한 쪽은 웹 세션에서 화면으로 조절하는 항목을 못 찾았다(9장 확인 안 됨).

---

## 2. 웹 프로필이 실제로 싣는 플러그인 — 실제 패키지 이름으로

아래는 base + web-app + standard 프리셋을 합쳐서 **지금 세션이 실제로 쓰는 것** 기준으로 골라 적은 것이다. 221개를 다 옮기지는 않았다(4장 명령으로 전부 뽑을 수 있다).

### (a) 컨텍스트 관리·압축

| 패키지 | 역할 | 기본 |
|---|---|---|
| `@deepseek-ai/dsh-token-meter` | 문맥 압력·토큰 측정. `contextPressure`, `contextBreakdown`, `tokenUsage` 프로젝션 | 호스트, 켜짐 |
| `@deepseek-ai/dsh-compaction-basic` | 자동 요약 압축 + 오버플로 복구. `ctx.compaction` 제공 | 프리셋 자식 (standard/cordis/ptc/minimal 전부) |
| `@deepseek-ai/dsh-compaction-tool-result-pruner` | 압축 트리거 시 큰 툴 결과 트림 (8192/4096/1024) | 프리셋 자식 (standard/cordis/ptc). **minimal에는 없음** |
| `@deepseek-ai/dsh-command-compact` | `/compact` 수동 압축 명령 | 프리셋 자식 (전부) |
| `@deepseek-ai/dsh-compaction-image-offload` | 이미지 예산 초과로 요청이 거절되면 오래된 이미지를 자리표시자로 교체 후 재시도 | 호스트, 켜짐 |
| `@deepseek-ai/dsh-spill-local` / `dsh-spill-policy` | 12500 추정 토큰 초과 툴 결과를 파일로 빼고 경로를 준다 | 호스트, 켜짐 (`spill-policy.maxInlineTokens: 12500`) |
| `@deepseek-ai/dsh-session-checkpoint-policy` | 모델 요청·최상위 디스패치 전에 내구성 체크포인트 | 호스트, 켜짐 |
| `@deepseek-ai/dsh-compaction` | 위 백엔드들이 구현하는 계약(라이브러리) | — |

### (b) 툴 호출·권한

| 패키지 | 역할 | 기본 |
|---|---|---|
| `@deepseek-ai/dsh-tools` / `dsh-tool-registry-native` | 툴 정의 + 네이티브 실행기 | 호스트 |
| `@deepseek-ai/dsh-tool-registry-ptc` | PTC(프로그램형 툴 호출) 레지스트리 | 꺼짐 / `ptc` 프리셋에서 켜짐 |
| `@deepseek-ai/dsh-sandbox-local` / `dsh-sandbox-policy` | 파일 효과 경계. 기본 `workspace-write` | 호스트 |
| `@deepseek-ai/dsh-bash-sandbox` / `dsh-pwsh-sandbox` | 셸 샌드박스. **win32에서 bash는 꺼지고 pwsh가 켜진다** | 조건부 |
| `@deepseek-ai/dsh-user-approval` / `dsh-permission-presets` | 승인 정책(`ask`/`never`) + 프리셋 3종(read-only·workspace-write·danger-full-access) | 호스트 |
| `@deepseek-ai/dsh-tool-call-timeout-policy` | 툴 호출 타임아웃 | 호스트 |
| `@deepseek-ai/dsh-repeat-tool-reminder` | 같은 툴 3·5·8회 연속 호출 시 경고 삽입 (루프 감지) | 호스트, 켜짐 |
| 툴 행 | `tool-pwsh`(win에서 켜짐)/`tool-bash`(win에서 꺼짐), `tool-fs`, `tool-fs-search`, `tool-jobs`, `tool-todo`, `tool-web`, `tool-skill`, `tool-document`, `tool-present`, `tool-cordis`, `tool-schedule`, `tool-goal`, `tool-ask-user`, `tool-subagent`, `tool-subagent-fork`, `tool-subagent-control`, `tool-workflow`, `tool-plugin-manager` | 프리셋 자식 |
| `@deepseek-ai/dsh-tool-session-control` | `session_send_message` — 다른 세션에 지시 보내기 | **호스트 행이지만 `disabled: true`** |

> win32 주의: 네 PC에서는 `tool-bash`가 아니라 `tool-pwsh`가 산다. 그래서 `dsh-tool-pwsh-persistent`를 쓰는 `minimal` 프리셋이 bash 쪽과 다른 체감을 줄 수 있다.

### (c) 세션·메모리

| 패키지 | 역할 | 기본 |
|---|---|---|
| `@deepseek-ai/dsh-session` / `dsh-session-log-deepseek` | 세션 런타임 + 세션 로그 | 호스트 |
| `@deepseek-ai/dsh-session-persistence-jsonl` | 세션 로그를 `$DSH_HOME/sessions`에 JSONL로 | 호스트 |
| `@deepseek-ai/dsh-session-persistence-sqlite` | 같은 자리의 SQLite 백엔드(대안) | 미사용 |
| `@deepseek-ai/dsh-session-query-sqlite` | 세션 전문 검색 인덱스. 기본 `openAt: never`(첫 검색까지 안 연다) | 호스트, 사실상 꺼짐 |
| `@deepseek-ai/dsh-session-projection` / `-cache` | 세션 목록용 투영 + 디스크 캐시(200이벤트/5초) | 호스트 |
| `@deepseek-ai/dsh-session-title` / `-first-prompt-llm` | 세션 제목 자동 생성 | 호스트 |
| `@deepseek-ai/dsh-storage` / `-json` / `-domain` | KV 저장소 | 호스트 |
| `@deepseek-ai/dsh-attachment-local`, `file-reference-local`, `session-reference` | 첨부·파일 참조·세션 참조 | 호스트 |
| `@deepseek-ai/dsh-skill` / `-filesystem` / `tool-skill` / `upstream-skills` / `skill-office` | 스킬 레지스트리·발견·로딩 | 호스트+스킬 파일시스템은 프리셋 |
| `@deepseek-ai/dsh-mcp-manager`, `mcp-client`, `mcp-account`, `mcp-resources` | MCP 서버 함대(설정에서 추가·수정·켬) | 호스트 |

> **"메모리 플러그인"은 이 저장소에 없다.** 지속 기억은 (1) 세션 로그 + 재개, (2) `AGENTS.md`/스킬, (3) MCP 서버로 붙이는 외부 메모리 — 이 셋으로 만든다. 8장 보너스에 그 자리가 있다(`apps/cli/config/examples/mcp-memory/`).

### (d) 프로바이더·모델 연결

| 패키지 | 역할 | 기본 |
|---|---|---|
| `@deepseek-ai/dsh-llm` | LLM 서비스 계약 | 호스트 |
| `@deepseek-ai/dsh-llm-deepseek-api-key` | DeepSeek API 키 라우트 | 호스트 |
| `@deepseek-ai/dsh-llm-deepseek-account` | DeepSeek 계정 로그인 라우트 | 호스트 |
| `@deepseek-ai/dsh-llm-pi-ai` | pi-ai 다중 프로바이더/OpenAI 호환 게이트웨이. **라우트 0개로 잠들어 있다가 설정에 프로필이 들어오면 산다** | 호스트, 잠듦 |
| `@deepseek-ai/dsh-authorization`, `dsh-credentials-local`, `dsh-deepseek-auth`, `dsh-deepseek-account` | 자격증명 해석·키 저장소 | 호스트 |
| `@deepseek-ai/dsh-llm-retry` | 재시도 정책 | 호스트 |
| `@deepseek-ai/dsh-agent-default-model` | 기본 라우트 `deepseek-official / deepseek-flash` | 호스트 |

> 네가 쓴 `nvidia` 프로바이더와 모델 11개는 이 `llm-pi-ai` 설정 섹션으로 들어왔을 가능성이 크다 — base 주석에 "Supplying those profiles is exactly what the web Models page does"라고 되어 있고, 저장소에 nvidia 전용 패키지는 없다. **추정**이니 확정하려면 4장 명령으로 `llm-pi-ai` 행의 `providers` 키를 보면 된다.

### (e) 서브에이전트·오케스트레이션

| 패키지 | 역할 | 기본 |
|---|---|---|
| `@deepseek-ai/dsh-subagent` | 위임 서비스(`ctx.subagents`) — 일회성·연속 자식, 발견 | 호스트(등록부 평면) |
| `dsh-subagent-spawn-in-process` / `-fork-in-process` | 인프로세스 자식(새 대화 / 부모 히스토리 시드) | 호스트 |
| `dsh-subagent-acp` | ACP로 말하는 외부 프로세스 자식 | 미장착 |
| `dsh-subagent-codex` | 진짜 Codex app-server 자식 (`subagent_codex` 툴) | 번들, 기본 꺼짐 |
| `dsh-subagent-claude-code` | 진짜 Claude Code SDK 자식 (`subagent_claude_code` 툴) | 번들, 기본 꺼짐 |
| `dsh-subagent-dsh-sdk` | TypeScript SDK로 띄운 다른 dsh 자식 | 미장착 |
| `dsh-tool-subagent` / `tool-subagent-fork` / `tool-subagent-control` | 위임 툴 / 히스토리 시드 위임 / 자식에게 추가 지시·중단·목록 | 프리셋 자식 |
| `dsh-agent-team` + `dsh-tool-agent-team` | 자식들 사이의 공유 태스크 보드. `defaultEnabled: false` | 호스트(모드만 꺼짐) |
| `dsh-ptc-runtime-node`, `dsh-workflow-ptc`, `dsh-tool-workflow` | 모델이 JS로 툴을 엮는 워크플로 실행 | 프리셋 자식 |
| `dsh-schedule` + `dsh-tool-schedule` | 예약 작업 | 호스트+프리셋 |
| `dsh-goal`, `dsh-goal-round-driver`, `dsh-command-goal`, `dsh-tool-goal` | 세션 목표 + 반복 라운드 | 호스트+프리셋 |
| `dsh-plan-mode` | 계획 모드 | 프리셋 자식 |
| `dsh-tool-session-control` | **세션 간 메시지** — 오케스트레이션의 실질 프리미티브 | 꺼짐 |

### (f) 로깅·관찰

| 패키지 | 역할 | 기본 |
|---|---|---|
| `@deepseek-ai/dsh-otel` | OTel 계측 | 호스트 |
| `@deepseek-ai/dsh-session-telemetry-otel` | 세션 로그 프리픽스 전송. **`FEEDBACK_ONLY`** — 사용자가 피드백을 줄 때만 내보낸다 | 호스트 |
| `@deepseek-ai/dsh-host-product-telemetry-otel` | 제품 분석 | **데스크톱 프로필에서만** |
| `@deepseek-ai/dsh-session-stats`, `session-turn-outline` | 턴/스텝 수, 턴 개요 투영 | 호스트 |
| `@deepseek-ai/dsh-host-plugin-inventory` | 현재 Loader 엔트리 읽기 전용 노출 | 호스트 |
| `@deepseek-ai/dsh-session-log-export` | `/export` — 세션 로그 내려받기 | 호스트 |
| `@deepseek-ai/dsh-message-feedback` | 좋아요/싫어요 + 메모 | 호스트 |
| (실험) `dsh-experimental-session-inspector`, `dsh-experimental-inspector` | 세션 로그 원본/채팅 구조 표, Chrome DevTools 수준 검사 | 개발자 도구 번들 |

### 그 밖에 (실험 패키지 중 쓸 만한 것)

`dsh-experimental-session-search`(과거 세션 검색 툴 5개), `dsh-experimental-ralph-bundle`(반복 작업을 새 에이전트로), `dsh-experimental-auto-review`(툴 실행 전 모델 자기검토 권한), `dsh-hooks-claude-code`(Claude Code `hooks.json` 재사용), `dsh-experimental-worktree`/`tool-worktree`(git worktree 격리), `dsh-experimental-im`(IM 연결).

---

## 3. 실험 방법의 공통 규칙 — 먼저 이걸 정하고 들어가자

실험은 **"같은 일을 시키고, 한 가지만 바꾸고, 무엇이 달라졌는지 숫자와 체감을 같이 적는다"**로 간다. 그래서 방법을 세 가지로 통일한다. 위험한 것부터 아래로.

**방법 A — UI만 (가장 안전, 되돌리기 0초)**
세션 프리셋 선택, 플러그인 켜기/끄기, Settings의 값. 파일을 안 건드린다. 다음 세션부터 적용되는 것이 많다.

**방법 B — `--patch` 오버레이 (프로필 파일 안 건드림)**
실행할 때만 한 장 더 얹는다. 끄면 그대로 원상복구. 이 문서에 딸린 `overlays/` 파일들이 이것이다.

```
cd D:\project\pickle_proj\deepseek_harness
pnpm dsh --profile web --patch "D:\...\overlays\03-spill-4000.patch.yml"
```

> **준비물** — 이 문서와 같은 폴더에 `overlays\`가 있다. 네가 쓰기 좋은 곳으로 통째로 복사해라(예: `D:\project\pickle_proj\dsh-exp\overlays\`). 아래 명령의 `".\overlays\..."`는 그 복사한 위치 기준이다.

**방법 C — 프로필 패치에 직접 쓰기 (남는 변경)**
`%USERPROFILE%\.dsh\profiles\web\cordis.patch.yml` 끝에 항목을 덧붙인다(`DSH_HOME`을 잡아 뒀으면 `%DSH_HOME%\profiles\web\`). 기존 내용은 지우지 말고 뒤에 붙인다. 번들 켜기/끄기는 Plugins 페이지가 알아서 이 파일과 `package.json`을 고친다.

### 함정 하나 — 같은 id가 두 곳에 있다

`compaction-basic`, `tool-result-pruner`, `tool-fs`, `tool-bash`, `tool-subagent` … 이 id들은 **호스트 평면에도(꺼진 채로) 있고 프리셋 자식으로도** 있다. 패치 문법은 "`id`가 있으면 그 id의 기존 행을 친다"인데, 중첩된 그룹 자식까지 확실히 도달하는지는 문서에 명시가 없다(`allows patches to insert into it by id` 한 줄뿐). 그래서 **프리셋 자식을 겨냥할 때는 `- id:` 한 줄로 찌르지 말고, 프리셋을 통째로 다시 선언해서 그 안에서 고친다.** 이 문서의 `overlays/04`, `05`가 그 방식이다.

프리셋을 통째로 다시 선언할 때의 대가도 알아 둬라: **자식 목록이 통째로 교체되므로, 나중에 dsh를 업그레이드해 기본 프리셋이 바뀌어도 자동으로 따라가지 않는다.** (근거: `packages/preset/agent-preset-registry/README.md` "Known Limitations" — "A user override replaces the complete child list and does not automatically merge future changes")

---

## 4. 네 PC에서 실제 트리 확인하는 명령 (저장소 근거)

```
cd D:\project\pickle_proj\deepseek_harness

# 1) 지금 내 프로필이 실제로 조립한 전체 트리 (사용자 층 포함)
pnpm dsh --profile web --dump-config | Out-File -Encoding utf8 dump-now.yml

# 2) 사용자 층·오버레이를 뺀 기본값 (비교 기준선)
pnpm dsh --profile web --dump-default-config | Out-File -Encoding utf8 dump-default.yml

# 3) 엔트리 수 세기
(Select-String -Path dump-now.yml -Pattern '^\s*- id:').Count
(Select-String -Path dump-now.yml -Pattern "^\s*name: '@deepseek-ai/dsh-").Line |
  ForEach-Object { ($_ -split "'")[1] } | Sort-Object -Unique

# 4) 오버레이가 정말 그 행을 바꾸는지 서버 없이 확인
pnpm dsh --profile web --patch ".\overlays\03-spill-4000.patch.yml" --dump-config |
  Select-String -Pattern 'spill-policy' -Context 0,4

# 5) 프리셋 자식 목록만 보기
Select-String -Path dump-now.yml -Pattern 'preset-standard' -Context 0,40

# 6) 프로필에 깔린 패키지
pnpm dsh plugin --profile web list
```

`--dump-config` / `--dump-default-config` / `--dump-config-schema` / `--patch`는 전부 실행기(launcher) 옵션이고, 서버를 띄우지 않고 끝난다 (`docs/cli-help.md`, `apps/cli/README.md`).

프로필 위치: `--profile web`은 `$DSH_HOME/profiles/web`, `DSH_HOME`이 없으면 `~/.dsh`(= `C:\Users\<계정>\.dsh`).

세션 쪽 관찰은 **`/export`**로 로그를 내려서 본다. 압축이 실제로 돌았는지는 로그의 `compaction/summary` 이벤트(`shadowedTokenCount` = 회수 추정 토큰), 프루닝은 `compaction/prune` 이벤트로 확인된다(`docs/subsystems/compaction.md`).

---

## 5. 실험 후보 7개 (요약표)

| # | 무엇을 | 방식 | 패키지 | 난이도 | 위험 | 걸리는 시간 |
|---|---|---|---|---|---|---|
| E1 | 프리셋 standard → minimal | UI (프리셋 선택) | `dsh-agent-preset`, `dsh-agent-preset-registry` | ★ | 매우 낮음 | 10분 |
| E2 | 한 스텝 동시 툴 호출 10 → 1 | UI (Plugins → Agent loop) | `dsh-agent-loop` | ★ | 매우 낮음 | 5분 |
| E3 | 툴 결과 인라인 예산 12500 → 4000 | 오버레이 `03` | `dsh-spill-policy` | ★★ | 낮음 | 30분 |
| E4 | 툴 결과 프루너 제거 | 오버레이 `01` + 프리셋 선택 | `dsh-compaction-tool-result-pruner` | ★★★ | 중간 | 1시간 |
| E5 | 자동 압축을 더 이르게 (0.8→0.5, 보존 0.16→0.3) | 오버레이 `02` + 프리셋 선택 | `dsh-compaction-basic` | ★★★ | 중간 | 1시간 |
| E6 | 세션 간 메시지 켜기 | 오버레이 `04` | `dsh-tool-session-control` | ★★ | 중간 | 1시간 |
| E7 | Claude Code / Codex 위임 붙이기 | UI (Plugins → Official) | `dsh-subagent-claude-code`, `dsh-subagent-codex` | ★★ | 낮음~중간 | 1시간 |

추천 순서는 표의 순서 그대로다. 이유는 **"되돌리기 쉬운 것 → 어려운 것", "체감이 큰 것 → 미세한 것"** 순서이기 때문이다. E1·E2로 "바꾸면 이렇게 달라지는구나"를 먼저 몸으로 익히고, 파일을 만지는 E3부터 들어간다.

---

## 6. 후보별 상세

### E1. 프리셋을 minimal로 바꿔 보기 — 10분, 가장 안전

**무엇을 빼나** — `standard` 프리셋의 자식 24개 중 대부분. `minimal`에는 딱 4덩어리만 남는다: 페르소나, `tool-fs`(읽기 끄고 이미지 읽기만), 압축 그룹(압축+`/compact`, 프루너 없음), 영속 셸(bash/pwsh persistent). 파일 읽기·쓰기·검색이 사실상 빠진다(`tool-fs`는 남지만 `read`/`write`/`edit`가 꺼지고 `readImage`만 켜진다).
근거: `packages/bundle/web-app/presets/minimal.patch.yml`

**왜 첫 실험인가** — 툴 카탈로그·프롬프트가 한꺼번에 줄어드니, **"툴 정의가 입력 토큰에서 얼마를 먹는지"** 가 눈에 바로 보인다. `contextBreakdown.toolsTokens`가 이걸 정확히 보여준다.

**방법**
1. Settings → General → **Coding Tools** 켜기 (끄면 Standard/Creator/custom만 보인다)
2. 새 세션의 프리셋 선택에서 **Minimal** 고르기
3. 같은 프롬프트 3개를 Standard 세션과 Minimal 세션에 각각 던진다
4. 프리셋 카드의 **View configuration**으로 두 프리셋의 자식 목록을 나란히 읽어 본다

**관찰 지표** — 세션 패널의 컨텍스트 미터(압력/구성), 첫 응답까지 걸린 시간, "파일 좀 읽어 줘" 같은 요청이 어떻게 실패하는지(툴이 없으니 refusal이 나오는 게 정상).

**위험/되돌리기** — 새 세션에서 Standard를 다시 고르면 끝. 기존 세션은 원래 프리셋을 유지한다(`ui-agent-preset` README: "Existing sessions keep their selected mode").

---

### E2. 동시 툴 호출 상한 10 → 1 — 5분, 라이브 반영

**무엇을 바꾸나** — `dsh-agent-loop`의 `maxParallelToolCalls`(기본 10). 1로 두면 한 스텝의 툴이 직렬로 돈다.
근거: `packages/core/agent-loop/README.md` 설정 표 + "Live edits apply to the next batch"

**왜** — 네 관찰 중 "툴 호출은 아주 잘 된다"의 반대편을 보는 실험. 병렬 10에서 순서 의존 작업(파일 쓰고 → 읽고)이 섞이면 결과 순서가 흔들릴 수 있는데, 1로 두면 그 변수가 사라진다. 동시에 **응답 지연과 툴 실패율**이 어떻게 바뀌는지가 지표다.

**방법** — Plugins(사이드바) → Official 그룹의 **Agent loop** 카드 → **Parallel tool calls** → 1 → Save. 저장 전까지는 아무것도 안 써지고, 비우고 저장하면 기본값 복귀.

**관찰 지표** — 같은 작업(파일 5개 읽고 요약)의 총 소요 시간, 툴 실패/재시도 횟수, `repeat-tool-reminder` 경고가 뜨는지.

**위험/되돌리기** — 매우 낮음. **Reset to default** 버튼이 있다.

---

### E3. 툴 결과 인라인 예산 12500 → 4000 — 30분

**무엇을 바꾸나** — `dsh-spill-policy.maxInlineTokens`. 12500 추정 토큰을 넘는 툴 결과는 지금도 파일로 빠지지만, 4000으로 낮추면 **훨씬 자주** 빠진다. 모델은 앞/뒤 미리보기 + `(Omitted N bytes. Full formatted result stored at: …)` 안내를 받고, 필요하면 `read`로 다시 읽는다.
근거: `packages/spill/spill-policy/README.md`

**왜** — 네가 겪은 "긴 세션에서도 안 망가진다"의 **1층**을 직접 손으로 흔드는 실험. 여기를 조이면 압축(2·3층)이 덜 필요해지는 대신, 모델이 파일을 다시 읽는 툴 호출이 늘어난다. **총 토큰이 줄어드는가, 왕복이 늘어 체감이 나빠지는가**가 이 실험의 핵심 질문이다.

**방법 (오버레이)**
```
pnpm dsh --profile web --patch ".\overlays\03-spill-4000.patch.yml"
```
프로필에 남기려면 `cordis.patch.yml`에 같은 4줄을 붙인다.

**관찰 지표** — 턴당 입력 토큰(문맥 미터), 툴 호출 수(파일 다시 읽기 증가분), 한 턴의 총 소요 시간, 답변에 "전체 내용을 못 봤다"는 흔적이 생기는지.

**위험/되돌리기** — 낮음. 오버레이를 빼고 다시 띄우면 끝. 부작용은 **KV 캐시 깨짐**(결과 텍스트가 달라지므로 프리픽스 재사용이 끊긴다)과 툴 왕복 증가.

---

### E4. 툴 결과 프루너를 빼 보기 — 1시간

**무엇을 빼나** — `dsh-compaction-tool-result-pruner`. 압축 트리거가 걸릴 때 8192자 초과 결과를 잘라 주던 장치. 이걸 빼면 **압축이 요약만으로 버텨야 한다.**
근거: `packages/compaction/compaction-tool-result-pruner/README.md`

**왜** — "압축이 잘 되는 이유"의 절반이 사실 이 프루너라는 걸 확인하는 실험. 프루너가 없으면 요약 호출이 더 자주·더 크게 돌고, 요약 과정에서 세부(파일 경로·에러 문자열)가 날아갈 확률이 올라간다. **minimal 프리셋도 프루너가 없다**는 사실이 이 실험이 안전하다는 근거다(문서화된 조합).

**방법** — `overlays\04-preset-exp-nopruner.patch.yml`을 얹고 띄운 뒤, 새 세션에서 프리셋 **Exp · no pruner** 선택.
```
pnpm dsh --profile web --patch ".\overlays\04-preset-exp-nopruner.patch.yml"
```
> 이 파일은 standard 프리셋을 복제한 것이다. 자식 목록은 24개 그대로이고, `compaction` 그룹에서 `tool-result-pruner` 한 줄만 뺐다. **`skill-filesystem.customSkillDirs`만 손봤다** — 번들 안에서만 유효한 `!!js … createRequire(baseUrl)…` 표현을 절대 경로(`D:/project/pickle_proj/deepseek_harness/packages/preset/agent-preset/skills`)로 바꿨다. 설치 경로가 다르면 파일 40행 근처를 고쳐라.

**관찰 지표** — 압축이 처음 걸린 턴 번호, `compaction/summary.shadowedTokenCount`(회수 토큰), 압축 후 "아까 그 파일 경로 뭐였지" 같은 회상 질문의 정답률.

**위험** — 중간. 프리셋 YAML이 틀리면 **그 프리셋만** 로드 실패하고 호스트는 살아 있다(레지스트리가 실패한 정의를 계속 보여 준다). 다만 오타 디버깅이 귀찮다. 되돌리기는 파일을 안 쓰면 끝(오버레이 방식).

---

### E5. 자동 압축을 더 이르게 — 1시간

**무엇을 바꾸나** — `dsh-compaction-basic`의 두 값: `thresholdRatio` 0.8 → **0.5**, `retainRatio` 0.16 → **0.3**. 요약은 문맥의 절반에서 시작하고, 최근 30%는 원문으로 남는다.
근거: 같은 README의 설정 표와 "임계 = floor(min(W×0.8, W−O−65536))"

**왜** — 네 체감("한 세션에서 계속 대화해도 크게 문제없다")이 **어느 지점에서 유지되는지** 보는 실험. 미리 압축하면 요약 호출은 늘지만 턴마다 문맥이 가벼워져 응답 품질이 안정될 수 있다. 반대로 **요약 손실**이 누적되면 오히려 나빠진다. 그 손익분기점을 네 작업으로 찾는 게 목적이다.

**방법** — `overlays\05-preset-exp-compact50.patch.yml` → 새 세션에서 **Exp · compact 0.5** 선택. (E4와 동시에 쓰지 마라. 파일 두 개를 한꺼번에 얹으면 프리셋이 두 개 생기고, 세션마다 하나만 고르면 되니 괜찮지만, **비교는 한 번에 하나**.)

**관찰 지표** — 압축 발생 횟수와 시점, 요약 호출이 먹는 시간/토큰, 압축 후 5턴 안의 답변 품질, `/compact`를 직접 쳤을 때 보고되는 "회수 토큰".

**위험** — 중간. `thresholdRatio`가 `retainRatio`보다 커야 하고(0.5 > 0.3 ✓), 아니면 로드가 거부된다. 요약 모델 호출이 늘어 **비용과 지연**이 증가한다.

---

### E6. 세션 간 메시지(`session_send_message`) 켜기 — 1시간

**무엇을 넣나** — `tool-session-control` 행을 켠다. 켜면 어떤 에이전트든(서브에이전트 포함) 웹 세션 컨트롤러가 열 수 있는 **다른 일반 세션**에 지시나 결과를 보낼 수 있다(워크스페이스가 달라도).
근거: `docs/user/session-control.md` (이 문서가 정확한 켜는 방법과 한계를 다 적어 놨다)

**왜 이게 네 구상에 중요하냐** — OpenCode·Hermes를 병행 지시하는 상위 래퍼를 만들 때 필요한 건 결국 **"한 세션이 다른 세션에 일을 시키고 결과를 받는 것"**이다. dsh는 그 프리미티브를 이미 갖고 있고 기본값만 꺼 둔 상태다. 여기가 켜지면 dsh 안에서는 래퍼의 축소판을 지금 바로 실험할 수 있다.

**방법**
```
pnpm dsh --profile web --patch ".\overlays\06-session-control.patch.yml"
```
프로필에 남기려면 `cordis.patch.yml`에 `- id: tool-session-control` / `disabled: false` 두 줄. 프로필 파일을 고쳤을 때는 **재시작**이 필요하다고 문서에 적혀 있다.

**써 보는 법** — 세션 A에서 "세션 B(<B의 세션 id>)에 테스트 결과 검토를 부탁하고, 회신 오면 알려 줘"처럼 **명시적으로** 시킨다. 성공하면 `message_id`가 돌아온다(받은 쪽 인박스 삽입 확인일 뿐, 답변 대기 아님).

**관찰 지표** — 지시가 실제로 도착해 상대 세션이 턴을 시작하는지, 왕복에 걸리는 시간, 툴 호출 성공/실패, **토큰 폭주**(문서가 경고하는 자동 대화 루프).

**위험** — 중간. 권한 성격이 바뀐다: 아무 세션이나 남의 세션에 말을 걸 수 있게 된다. 서브에이전트에게는 못 보내고(회신 불가), 보관된 세션은 거부한다. 문서가 "런타임에 메시지 레이트/홉 제한이 없다"고 명시하니 **테스트는 짧게**.

---

### E7. Claude Code / Codex 위임 붙이기 — 1시간

**무엇을 넣나** — `@deepseek-ai/dsh-subagent-claude-code`(툴 `subagent_claude_code`), `@deepseek-ai/dsh-subagent-codex`(툴 `subagent_codex`). 번들이 각각 네이티브 런타임을 동봉한다(예: codex 번들은 `@openai/codex 0.153.4`를 의존성으로 갖는다 → 호스트 CLI를 따로 깔 필요 없음). 위임은 **부모 워크스페이스에서 새 일회성 스레드 하나**로 돌고, 부모 세션에는 **최종 답변만** 돌아온다(사고 과정·툴 트래픽·diff는 안 들어온다).
근거: `packages/subagent/subagent-codex/README.md`, `packages/subagent/subagent-claude-code/README.md`

**왜** — 네 래퍼 구상의 **가장 가까운 기성 부품**이다. "여러 CLI를 병행 지시·조정"의 반대 방향(한 에이전트가 다른 CLI에 위임)부터 검증해 보는 것. 여기서 감이 오면 E6과 합쳐 "세션 A는 조정, 세션 B·C는 각자 다른 CLI" 구조가 자연스럽게 나온다.

**방법** — Plugins(사이드바) → **Official** 그룹에서 **Claude Code subagent**(또는 **Codex subagent**) 켜기. 설치가 끝나면 재시작 요구가 뜰 수 있다. 끄면 레이어만 해제되고 패키지는 남는다(제거는 별도).

**관찰 지표** — 위임 1건의 성공/실패와 소요 시간, 실제 파일 변경이 워크스페이스에 남았는지, 부모 세션 토큰 소비(최종 답변만 들어오므로 작아야 정상), 실패 시 진단 문자열.

**위험** — 낮음~중간. `node_modules`가 바뀐다(설치). 그리고 **네이티브 인증이 그대로 쓰인다** — Claude Code/Codex 로그인 또는 API 키가 네 PC에 없으면 첫 위임이 `initialize`에서 실패한다(이건 내가 확인 못 했다, 9장).

---

## 7. 실험을 재는 자 — 무엇을 어떻게 볼 것인가

매 실험 **앞뒤로 같은 5개 프롬프트**를 던지고, 아래 7개를 적어라. 표 하나 만들면 끝난다.

| 지표 | 어디서 | 무엇이 보이나 |
|---|---|---|
| 문맥 압력 | 세션 패널의 컨텍스트 미터(`contextPressure`: `pressureTokens`, `projectedTokens`, `contextWindow`) | 다음 요청이 얼마나 클지 |
| 문맥 구성 | `contextBreakdown`(시스템/툴/메시지) | **툴 정의가 먹는 양** (E1에서 확 드러남) |
| 압축 시점·회수량 | 로그의 `compaction/summary` → `shadowedTokenCount` | 몇 턴에서 걸렸고 얼마나 비웠나 |
| 프루닝 여부 | 로그의 `compaction/prune` | 어느 결과가 잘렸나 |
| 툴 호출 실패·재시도 | 세션 로그 / 화면 | `repeat-tool-reminder`(3·5·8회) 발동 여부 |
| 응답 잘림 | 화면 | max 토큰에서 끊긴 횟수 |
| 체감 품질 | 내 눈 | 회상 정확도, 파일 경로·에러 문자열 보존 |

**고정 프롬프트 세트(제안)**
1. "이 저장소 `packages/compaction` 구조를 요약하고, 압축이 걸리는 조건을 코드 근거로 알려 줘" — 긴 탐색 + 다중 파일 읽기
2. "방금 요약에서 네가 인용한 파일 경로 5개만 다시 나열해 줘" — 회상(압축 손실 탐지)
3. "`docs/cli-help.md`의 `--patch` 설명을 찾아 3줄로 인용해 줘" — 검색 툴
4. "테스트 하나 돌려서 실패하면 원인 3개로 좁혀 줘" — 툴 실행 + 오류 처리
5. "지금까지 대화에서 내가 요청한 것 중 아직 안 한 것만 나열해 줘" — 문맥 유지

**절차** — ① `--dump-config`로 기준선 저장 → ② 표준 프리셋으로 5개 실행, 지표 기록 → ③ 한 가지 바꿔서 같은 5개 → ④ **바뀐 것 하나만** 적는다 → ⑤ 되돌리고 원복 확인.

---

## 8. 다음 단계 후보 (지금 7개가 끝나면)

- **팀 모드** — 루트 세션의 모델/추론 메뉴에서 **Use Agent Teams**를 켜면 자식들 사이에 공유 태스크 보드가 생긴다. 설정 파일 없이 UI 토글. 영구로 켜려면 `apps/cli/config/examples/team-mode.yml`(`agent-team.config.defaultEnabled: true`)를 오버레이로. 근거: `packages/team/agent-team/README.md`
- **세션 검색** — `dsh-experimental-session-search` 번들 켜기. 과거 세션을 검색하는 전역 툴 5개가 생기고, 첫 검색 때 인덱스가 열린다(`openAt: first-search`). '지난주에 그거 어떻게 했더라' 문제를 푼다.
- **Ralph** — `dsh-experimental-ralph-bundle`. 반복 작업을 **새 에이전트**로 계속 돌린다. 문맥이 계속 새로 시작되니 "긴 작업"의 다른 해법.
- **Auto review** — `dsh-experimental-auto-review`. 툴 실행 전에 현재 모델이 그 행동을 심사하고, 허용되면 Full access로 실행. 권한 실험의 다음 단계(실험적, 토큰 더 씀).
- **MCP 메모리** — Settings에서 MCP 서버를 추가할 수 있다(`dsh-mcp-manager`가 Settings 네임스페이스로 서버 목록을 편집). 참고 예시가 `apps/cli/config/examples/mcp-memory/`에 셋(memorix, engram, reference memory). 네가 NIM으로 만지던 mem0 계열을 MCP로 붙이는 자리.
- **PTC** — 이미 `ptc` 프리셋으로 들어 있다. 모델이 JS 한 프로그램으로 툴을 엮는다(`tool-registry-ptc`). 래퍼를 만들 때 "여러 CLI에 순서대로 지시"를 코드로 쓰는 감각을 여기서 먼저 얻을 수 있다.
- **worktree / hooks** — `dsh-experimental-worktree`(git worktree 격리), `dsh-hooks-claude-code`(기존 Claude Code 훅 재사용).

---

## 9. 확인 안 된 것 (추측으로 채우지 않았다)

1. **네 클론의 실제 엔트리 수·패키지 목록.** 내가 읽은 건 공개 저장소 커밋 `841f76d3`(v0.2.3-alpha.3)다. 브리프에 있던 "221개 엔트리 / 217종"은 내가 센 값이 아니고, 저장소 어디에도 그 수치가 없다 → 4장 3번 명령으로 확정할 것.
2. **웹 세션의 출력 토큰 상한을 화면에서 조절하는 항목.** `agents[].maxTokens`는 시작 시 선언하는 에이전트에만 있고, 웹은 세션을 클라이언트 요청으로 만든다. 화면 항목은 못 찾았다 → "응답이 max 토큰에서 잘린다"를 직접 고치려면 이 부분을 따로 파야 한다.
3. **프로필 패치의 `- id:`가 프리셋 그룹 자식까지 도달하는지.** 문서에는 "그룹은 id로 패치 삽입을 허용한다"만 있고, 중첩 자식 지정의 우선순위는 명시가 없다 → 그래서 이 문서는 프리셋 통째 재선언 방식을 쓴다. 굳이 확인하려면 `--dump-config`로 두 방식의 결과를 비교하면 된다.
4. **`nvidia` 프로바이더의 정확한 유입 경로.** 저장소에 nvidia 전용 패키지가 없어 `llm-pi-ai` 설정 섹션일 것으로 **추정**만 했다.
5. **OpenCode·Hermes가 ACP로 말할 수 있는지.** 저장소에 단서가 없다. 붙일 수 있다면 `dsh-subagent-acp`가 그 통로가 되지만, **확인 안 됨**. (붙는다면 네 래퍼 구상에서 가장 값싼 통합 경로가 된다 — 이건 별도 조사 과제로 남긴다.)
6. **네 PC의 Claude Code / Codex 인증 상태.** E7은 네이티브 인증을 그대로 쓴다. 없으면 첫 위임이 실패한다.
7. **`agent-team` 툴 행이 지금 네 세션에 실제로 붙어 있는지.** base가 넣고 웹이 끄지 않았으니 붙어 있을 것으로 보지만, `--dump-config`로 확인하는 게 정확하다.

---

## 10. 채팅으로 그대로 보낼 요약 (15줄)

1. dsh 저장소(0.2.3-alpha.3) 뜯어봤습니다. 웹 프로필은 **호스트 평면 + 세션별 프리셋** 2층입니다. 툴·압축은 프리셋 자식으로 다시 들어가서, **프리셋만 바꿔도 구성이 통째로 달라집니다.**
2. 그래서 첫 실험은 파일 없이: 새 세션에서 프리셋을 **Minimal**로. 툴 정의가 문맥에서 얼마를 먹는지 바로 보입니다.
3. 두 번째도 UI만: Plugins → **Agent loop** → Parallel tool calls 10→1(직렬). 저장 즉시 다음 배치부터 적용됩니다.
4. 긴 세션이 안 망가지는 건 방어선이 네 겹이라서: ① spill(12500 토큰 초과 툴 결과를 파일로) ② 프루너(8192자 트림, 압축 걸릴 때만) ③ 자동 요약 압축(문맥 80%에서, 최근 16% 원문 유지) ④ 오버플로 복구(한 번 요약 후 재시도).
5. **출력** 잘림은 이 방어선과 다른 축입니다. 웹에서 max 출력 토큰을 만지는 화면은 못 찾았습니다(확인 안 됨).
6. 실험 파일 4개 만들어 뒀습니다(오버레이, 프로필 안 건드림): spill 4000 / 프루너 제거 프리셋 / 압축 임계 0.5 / 세션 간 메시지.
7. 순서 추천: 최소 프리셋 → 병렬 1 → spill 4000 → 프루너 제거 → 압축 0.5 → 세션 간 메시지 → Claude Code 위임. **한 번에 하나만.**
8. 세션 간 메시지(`session_send_message`)가 기본 꺼져 있는데, 이게 네 래퍼 구상의 핵심 프리미티브입니다. 한 세션이 다른 세션에 지시하는 구조 — dsh 안에서 먼저 실험 가능.
9. Claude Code·Codex 위임 번들은 Plugins 페이지에서 켜면 끝. 네이티브 런타임을 동봉해서 CLI 설치가 필요 없습니다(인증은 각자 것).
10. 팀 모드(공유 태스크 보드)는 세션 메뉴의 **Use Agent Teams** 토글 하나로 켜집니다 — 파일 0.
11. "메모리 플러그인"은 dsh에 없습니다. 지속 기억은 세션 로그 + AGENTS.md/스킬 + **MCP 메모리 서버**로 만듭니다(설정에서 추가).
12. 함정: `compaction-basic` 같은 id가 호스트·프리셋 양쪽에 있어서 `- id:` 한 줄로 찌르면 위험합니다. 프리셋을 통째로 다시 선언하는 방식으로 파일을 만들었습니다.
13. 네 PC 실제 구성은 `pnpm dsh --profile web --dump-config`로 확정하세요. 프로필은 `%USERPROFILE%\.dsh\profiles\web`.
14. 실험 전에 저장해 둘 것: `--dump-default-config` 기준선, 그리고 `/export`로 세션 로그.
15. 자세한 문서와 오버레이 파일 경로는 따로 보냅니다.
