# handoff-at-14 🤝

**AI 작업 한도가 14% 남았을 때, 다음 AI가 그대로 이어받을 수 있는 `HANDOFF.md`를 만든다.**
*Writes a ready-to-paste `HANDOFF.md` right before your AI session runs out of budget (default: 14% left).*

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.8+](https://img.shields.io/badge/python-3.8%2B-blue.svg)](https://www.python.org/)
[![Zero dependencies](https://img.shields.io/badge/dependencies-0-brightgreen.svg)](#-기술-스택)
[![Claude Code Skill](https://img.shields.io/badge/Claude%20Code-skill-orange.svg)](#a-수동-호출--claude-code-스킬)
[![Tests: 45 passing](https://img.shields.io/badge/tests-45%20passing-success.svg)](#-테스트)

**핵심 3줄 · Key features**
- 남은 AI 작업 한도가 임계치(기본 14%) 이하로 떨어지면 `HANDOFF.md`를 자동 생성 (Claude Code statusLine/hook 연동)
- 목표·완료 작업·`git status`/`diff --stat`·최근 커밋·다음 할 일·첫 명령어를 한 문서로 정리 (민감값 자동 마스킹)
- 의존성 0 · 단일 파일 `scripts/handoff_guard.py` · Python 3.8+, 훅이 없는 환경은 `/handoff-at-14` 수동 호출

**복붙 퀵스타트 · Quick start (10초)**
```bash
git clone https://github.com/lasesed-hub/handoff-at-14.git && cd handoff-at-14
python3 scripts/handoff_guard.py --demo     # 임시 git 저장소로 12.5% 시나리오 체험
python3 -m unittest discover -s tests       # 45 tests
```

한국어 · [English](#english)

---

## 🇰🇷 한국어

### 한눈에 보기

AI와 오래 작업하다 보면 한도가 바닥나서 세션이 끊긴다. 새 세션(또는 ChatGPT·Gemini)을 열면 **"어디까지 했고, 뭘 만들고 있었고, 다음에 뭘 해야 하지?"**를 처음부터 다시 설명해야 한다.

`handoff-at-14`는 그 순간에 필요한 문서를 자동으로 만든다.

- **`HANDOFF.md`** 하나에 현재 목표 · 완료된 작업 · `git status` / `git diff --stat` / 최근 커밋 · 미해결 버그 · 다음 할 일 · **다음 AI에 그대로 붙여넣을 첫 명령어**를 정리한다.
- 남은 한도가 **임계치(기본 14%) 이하**로 떨어지면 **자동 생성**한다 (Claude Code statusLine / hook 연동).
- 자동 감지가 안 되는 환경에서는 `/handoff-at-14` **한 줄 수동 호출**로 만든다.
- 외부 패키지 **0개**, 파일 **1개**(`scripts/handoff_guard.py`), Python 3.8+.

### ⚠️ 솔직한 기술 전제 — 무엇을 자동으로 알 수 있고, 없는가

"AI가 자기 남은 한도를 스스로 읽는다"는 말은 대개 사실이 아니다. 그래서 이 도구는 **① 남은 %를 아는 일**과 **② 문서를 만드는 일**을 분리해서, 아는 것만으로 동작하게 만들었다.

| 환경 | 남은 %를 아는 방법 | 자동 트리거 |
|---|---|---|
| **Claude Code (claude.ai Pro/Max/Ultra 또는 게이트웨이 지출 한도)** | statusLine 명령에 Claude Code가 stdin JSON으로 넘겨주는 `rate_limits.five_hour.used_percentage` / `seven_day.used_percentage` (첫 API 응답 이후부터 존재) | ✅ `--statusline` |
| **Claude Code (모든 요금제)** | 같은 JSON의 `context_window.remaining_percentage` (컨텍스트 창 잔량) | ✅ `--statusline` / `--check` |
| **Claude Code 훅 (UserPromptSubmit 등)** | 훅 입력에는 사용량 필드가 없다 → `transcript_path`의 마지막 `usage`로 **컨텍스트 잔량만 추정** | ✅ `--check` (컨텍스트 기준) |
| **다른 CLI·크론·외부 사용량 계산기** | `--usage-cmd "명령"` (숫자 또는 JSON 출력) / `--remaining N` / 환경변수 `HANDOFF_REMAINING` | ✅ (`--check`·`--statusline`) |
| **ChatGPT · Gemini · claude.ai 웹 등 훅이 없는 곳** | 사용자가 한도 화면을 보고 직접 알려주거나, 스킬이 Claude Code 안에서 실행될 때 | ➖ **수동 호출** (`/handoff-at-14` 또는 스크립트 실행) |

정리하면:

- **자동 모드는 Claude Code의 statusLine/hook 안에서만** 완전히 동작한다. "14%에서 정확히 한 번"이 아니라, Claude Code가 statusLine을 다시 불러올 때(기본은 이벤트 기반, `refreshInterval`로 주기 보강) 감지하므로 **±한 번의 갱신 지연**이 있다.
- 훅 입력에는 한도 %가 없으므로, 훅만으로는 **5시간/7일 한도**를 모른다. 한도 기준 자동 감지를 원하면 **statusLine 연동**을 쓴다.
- ChatGPT·Gemini에서는 자동 감지가 불가능하므로 **수동 모드**를 쓴다. (반쯤 지쳤을 때 "한도 14% 남았어, 인계 md 만들어 줘"라고 말하면 된다.)
- `HANDOFF.md`의 품질은 **목표·다음 할 일 섹션을 누가 채우느냐**에 달렸다. Claude Code 스킬(`SKILL.md`)을 쓰면 Claude가 대화 맥락에서 채워 주고, 스크립트만 쓰면 git 정보만 자동이고 나머지는 자리표시자(`⛔`)로 남는다.

### 📦 설치 (10초)

**Claude Code 스킬로 설치 (권장)**

```bash
git clone https://github.com/lasesed-hub/handoff-at-14.git
mkdir -p ~/.claude/skills
cp -r handoff-at-14 ~/.claude/skills/handoff-at-14
```

끝이다. Claude Code를 다시 열면 `/handoff-at-14` 가 보인다. (프로젝트별로만 쓰려면 `cp -r` 대신 `.claude/skills/`에 복사한다.)

**스킬 없이 스크립트만 쓰기** — 파이썬 파일 하나면 된다.

```bash
python3 handoff-at-14/scripts/handoff_guard.py --remaining 12 --goal "로그인 버그 수정" --next "재현 테스트 작성"
```

**github-repos / 로컬 경로에서 바로 쓰기** (설치 없이):

```bash
python3 github-repos/handoff-at-14/scripts/handoff_guard.py --demo
```

### 🚀 사용법

#### A. 수동 호출 — Claude Code 스킬

한도가 14%쯤 남았을 때 아래 중 하나만 하면 된다.

- `/handoff-at-14`
- "인계 md 만들어 줘" / "한도 14% 남았어, 다음 AI한테 넘길 문서 만들어줘"

스킬은 대화 맥락에서 목표·완료 작업·이슈·다음 할 일을 정리해 `.handoff/draft.json`에 쓰고, 번들 스크립트로 `HANDOFF.md`를 만든다. 기존 `HANDOFF.md`는 자동 백업된다.

스킬 없이 직접 실행할 때:

```bash
python3 scripts/handoff_guard.py \
  --goal "로그인 버그를 고친다" \
  --done "원인 재현 완료" \
  --done "테스트 작성" \
  --issue "쿠키 만료 시 500 오류" \
  --next "만료 처리 수정" \
  --next "회귀 테스트 추가" \
  --notes "세션 저장은 파일 기반 유지"
```

#### B. 자동 트리거 — statusLine 연동 (권장)

`hooks/settings.example.json`의 내용을 `~/.claude/settings.json`에 **기존 키와 합쳐서** 넣는다.

```json
{
  "statusLine": {
    "type": "command",
    "command": "python3 ~/.claude/skills/handoff-at-14/scripts/handoff_guard.py --statusline",
    "padding": 1,
    "refreshInterval": 30
  },
  "hooks": {
    "UserPromptSubmit": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 ~/.claude/skills/handoff-at-14/scripts/handoff_guard.py --check",
            "timeout": 15
          }
        ]
      }
    ]
  }
}
```

상태 줄 표시:

| 표시 | 의미 |
|---|---|
| `HANDOFF 42%` | 남은 한도 42% — 임계치 초과, 아직 안 만듦 |
| `HANDOFF 12.5% → HANDOFF.md` | 방금 자동 생성함 |
| `HANDOFF 12.5% ✓` | 이번 세션에서 이미 생성됨 (한도가 1%p 이상 더 줄면 다시 생성) |
| `HANDOFF —` | 사용량 정보 없음 (Pro/Max가 아니거나 첫 API 응답 전) |

동작 규칙:

- `statusLine`은 이벤트(새 응답, `/compact` 등)마다 호출되고, 사용량 JSON이 stdin으로 들어온다.
- 임계치 이하가 되면 `HANDOFF.md`를 백업하고 새로 쓴다. **같은 세션에서 중복 생성하지 않는다**(`.handoff/state.json`에 세션 ID·남은 %·시각 기록, 남은 %가 `--min-drop` 이상 줄면 재생성). 한도 창이 리셋되어 남은 %가 **오히려 늘어나면**(이전 기록보다 커지면) 워터마크를 비우므로, 같은 세션에서도 다시 임계치 이하로 내려오는 순간 바로 재생성한다.
- statusLine이 무엇을 출력하든 Claude Code는 상태 줄에 그 한 줄만 표시한다. 생성·오류 안내는 stderr로 간다.
- `refreshInterval`은 선택이다. 빼면 이벤트가 있을 때만 갱신된다.

#### C. 자동 트리거 — 훅만 쓰기 (컨텍스트 기준)

`hooks/settings.example.json`의 `hooks.UserPromptSubmit` 부분만 넣어도 된다. 프롬프트를 보낼 때마다 대화 트랜스크립트의 마지막 `usage`로 컨텍스트 잔량을 추정해, 14% 이하면 `HANDOFF.md`를 만들고 Claude에게 한 줄 안내를 준다.

> ⚠️ 훅 입력에는 5시간/7일 한도가 없다. 한도 % 기준 자동 감지는 **B(statusLine)** 를 써야 한다.

#### D. 어디서든 — CLI · 크론 · 다른 도구

```bash
# 남은 %를 직접 알려준다
handoff_guard.py --root ~/my-project --remaining 12 --goal "…"

# 외부 사용량 계산기가 남은 %(또는 JSON)를 출력한다면
handoff_guard.py --statusline --usage-cmd "my-usage-cli --remaining-percent"

# 시스템 예약 작업 (stdin 없이, 세션 ID 없이: 10분 쿨다운)
handoff_guard.py --check --remaining 9 --root ~/my-project --quiet
```

#### E. 설치 없이 체험 — `--demo`

```bash
python3 scripts/handoff_guard.py --demo
```

임시 폴더에 작은 git 저장소(커밋 2개 + 수정/스테이징/미추적 파일)를 만들고, "5시간 한도 87.5% 사용 → 남은 12.5%"를 시뮬레이션해 자동 생성 과정을 보여준다. `--demo-dir ./demo-out` 으로 결과를 남길 수 있다. 결과 예시는 [`examples/HANDOFF.example.md`](examples/HANDOFF.example.md).

### 🔎 한도 감지 구조 (우선순위)

1. `--remaining N` / `--used N` — 직접 지정 (다른 값 무시)
2. 환경변수 `HANDOFF_REMAINING`
3. **stdin JSON** (statusLine / hook)
   - `rate_limits.five_hour.used_percentage` → 남은 5시간 한도
   - `rate_limits.seven_day.used_percentage` → 남은 7일 한도
   - `rate_limits.spend_limit.used_percentage` → 지출 한도 (게이트웨이)
   - `context_window.remaining_percentage` (없으면 `used_percentage`, `total_input_tokens`/`context_window_size`)
   - 훅 입력처럼 `transcript_path`만 있으면 → 마지막 assistant `usage`의 `input_tokens + cache_creation_input_tokens + cache_read_input_tokens` ÷ 컨텍스트 창
   - 최상위 `remaining_percentage` / `used_percentage`
4. `--usage-cmd "명령"` — 3번이 비었을 때만 실행

여러 신호가 있으면 **가장 빡빡한 값**(최솟값)으로 판단한다 (`--signal any`). `--signal rate` 로 한도만, `--signal context` 로 컨텍스트만 보게 할 수 있다. 트리거 조건은 **`남은 % ≤ 임계치`** (기본 14)이다.

### 🧰 CLI 옵션

| 옵션 | 기본값 | 설명 |
|---|---|---|
| `--threshold N` | `14` | 자동 생성 임계치(%) |
| `--statusline` | – | statusLine 자동 모드 (한 줄 상태 출력) |
| `--check` | – | 훅 자동 모드 (임계치일 때만 생성, stdout은 훅 안내문) |
| `--force` | – | 자동 모드에서 임계치·중복 검사 무시하고 생성 |
| `--remaining N` / `--used N` | – | 남은 % / 사용 % 직접 지정 |
| `--usage-cmd "CMD"` | – | 남은 % 또는 JSON을 출력하는 외부 명령 |
| `--signal any\|rate\|context` | `any` | 판단에 쓸 신호 |
| `--context-window N` | `200000` | 컨텍스트 창 토큰 수 (트랜스크립트 추정용) |
| `--root DIR` | JSON의 `workspace.project_dir`→`cwd`→현재 폴더 | 프로젝트 루트 |
| `--out PATH` | `<root>/HANDOFF.md` | 출력 파일 |
| `--goal`, `--done`, `--issue`, `--next`, `--notes`, `--title` | – | 문서 섹션 내용 (`--done`·`--issue`·`--next`는 반복 지정) |
| `--draft PATH` | `<root>/.handoff/draft.json` | `{"goal","done","issues","next","notes","title"}` JSON (CLI 옵션이 우선) |
| `--session-id ID` | JSON의 `session_id` | 중복 생성 방지용 세션 ID |
| `--min-drop N` | `1.0` | 같은 세션에서 재생성할 최소 %p 하락 |
| `--cooldown SEC` | `600` | 세션 ID가 없을 때 재생성 최소 간격 |
| `--max-log N` | `5` | 최근 커밋 개수 |
| `--input-json PATH` | – | stdin 대신 읽을 JSON 파일 (`-` = stdin) |
| `--quiet` | – | 안내문 최소화 |
| `--demo` / `--demo-dir DIR` | – | 샌드박스 데모 |
| `--version` | – | 버전 출력 |

### 📄 생성 파일과 규칙

| 경로 | 설명 |
|---|---|
| `HANDOFF.md` | 인수인계서 본문 (프로젝트 루트) |
| `HANDOFF.md.bak-YYYYMMDD-HHMMSS` | 덮어쓰기 전 기존 `HANDOFF.md` 백업 (같은 초에 여러 번이면 `-2`, `-3`…) |
| `.handoff/state.json` | 마지막 생성 세션·시각·남은 % (중복 생성 방지) |
| `.handoff/draft.json` | 스킬이 쓰는 선택 입력 (goal/done/issues/next/notes/title) |

- `HANDOFF.md`·백업·`.handoff/` 는 `git status`·`diff --stat` 섹션에서 **자동 제외**된다.
- `.handoff/draft.json` 은 남아 있으면 **이후 자동 생성에서도 계속 사용**된다. 내용이 낡았으면 갱신하거나 파일을 지운다.
- 다른 프로젝트에서 쓸 때는 `.gitignore`에 아래를 넣는 것을 권한다.

```gitignore
HANDOFF.md
HANDOFF.md.bak-*
.handoff/
```

- 문서에는 **비밀값 마스킹**이 적용된다: `sk-…`, `ghp_…`/`github_pat_…`, `AKIA…`, `AIza…`, `xox?-…`, Stripe 키, 주민번호·휴대폰 번호 형태, `password=`/`api_key:` 같은 대입값 → `[REDACTED…]`. **자동 마스킹은 일반적인 패턴만 잡으므로 보장이 아니다.** `git diff`에 민감 정보가 보이면 문서에 옮기지 마라.

### 🧪 테스트

```bash
python3 -m unittest discover -s tests -v
```

임시 git 저장소를 만들어 statusLine JSON 파싱, 14% 경계값, 중복 생성 방지, 백업, draft 우선순위, 비밀값 마스킹, 데모 모드, 스킬/설정 파일 형식까지 검증한다.

### 🧱 기술 스택

- Python 3.8+ 표준 라이브러리만 사용 (`argparse`, `json`, `subprocess`, `re`, `pathlib`)
- 실행 시 프로젝트에 닿는 것: `HANDOFF.md` 쓰기(+백업), `.handoff/state.json` 쓰기, `git status`/`git diff`/`git log` 읽기
- 네트워크 요청 없음, 원격 전송 없음

### 🚧 한계와 하지 않는 것

- Claude Code 밖에서는 **자동으로 한도를 알 수 없다** (수동 또는 `--remaining`/`--usage-cmd`).
- 임계치 감지는 statusLine 갱신 시점 기준이라 정확히 14.000%에서 멈추지 않는다.
- `HANDOFF.md`의 서술 품질은 스킬(Claude)이 채운 내용에 달려 있다. 스크립트만 쓰면 git 사실과 자리표시자만 들어간다.
- 비밀값 마스킹은 best-effort다.
- 이 도구는 **아무것도 커밋·푸시하지 않는다**.

### 🤝 기여

이슈·PR 환영합니다.

1. 이 저장소를 fork하고 브랜치를 만든다.
2. `scripts/handoff_guard.py`는 **외부 의존성 없이** Python 3.8+ 호환을 유지한다.
3. 동작을 바꾸면 `tests/test_handoff_guard.py`에 테스트를 추가하고 `python3 -m unittest discover -s tests -v` 가 전부 통과하게 한다.
4. `SKILL.md`의 frontmatter(`name`, `description`, `allowed-tools`)와 `hooks/settings.example.json`이 실제 Claude Code 형식과 맞는지 확인한다.
5. PR 본문에 무엇을·왜 바꿨는지 적는다.

참고 문서: Claude Code [Skills](https://code.claude.com/docs/en/skills) · [Status line](https://code.claude.com/docs/en/statusline) · [Hooks reference](https://code.claude.com/docs/en/hooks) · [Agent Skills specification](https://agentskills.io/specification)

### 📜 라이선스

[MIT](LICENSE) © 2026 handoff-at-14 contributors

---

## English

### What it is

**handoff-at-14** writes a `HANDOFF.md` handoff document for the *next* AI session before the current one runs out of budget (default threshold: **14% remaining**).

`HANDOFF.md` contains: current goal, completed work, `git status` / `git diff --stat` / recent commits, open bugs, prioritized next steps, and a **copy-paste first prompt** for the next AI (Claude, ChatGPT, Gemini…).

Two modes, and we are honest about which one can know what:

1. **Automatic (`--statusline` / `--check`)** — for Claude Code. The script reads the usage JSON that Claude Code pipes to status-line and hook commands on stdin:
   - `rate_limits.five_hour.used_percentage` / `rate_limits.seven_day.used_percentage` (claude.ai Pro/Max/Ultra subscribers or gateways with a spend limit, after the first API response)
   - `context_window.remaining_percentage` (all plans)
   - From hooks, which carry no usage fields, it estimates context usage from the newest `usage` record in `transcript_path`
   - Or bring your own number: `--usage-cmd "…"`, `--remaining N`, `HANDOFF_REMAINING`
2. **Manual (`/handoff-at-14` skill, or the CLI)** — works everywhere, including ChatGPT and Gemini where no status-line hook exists. Invoke it yourself when you are getting close to the limit.

When the tightest remaining budget is **≤ threshold**, `HANDOFF.md` is generated (existing file backed up to `HANDOFF.md.bak-<timestamp>`). Regeneration is deduplicated per session via `.handoff/state.json`, and re-fires when the budget drops by `--min-drop` percentage points. If the remaining budget **rises** (the rolling quota window reset), the watermark is cleared, so the next dip to/below the threshold in the same session generates again immediately.

### Honest limitations

- Outside Claude Code, nothing can read your remaining quota automatically — tell the script with `--remaining`, or just call the skill manually.
- Status-line detection is sampled when Claude Code refreshes the line (event-driven, optionally every `refreshInterval` seconds), not at exactly 14.000%.
- Hook payloads do **not** include rate-limit percentages; hook-only setups trigger on **context** usage. Use status-line integration for 5-hour/7-day limits.
- Text sections (goal, next steps) are filled by Claude when the skill runs; the bare script fills only git facts and leaves `⛔` placeholders for the rest.
- Secret redaction is best-effort (common key/token shapes, `password=`/`api_key:` assignments, KR RRN/phone shapes).

### Install (10 seconds)

```bash
git clone https://github.com/lasesed-hub/handoff-at-14.git
mkdir -p ~/.claude/skills
cp -r handoff-at-14 ~/.claude/skills/handoff-at-14
```

Then in Claude Code: `/handoff-at-14` (or just say "make a handoff md, I'm at 14%").
No third-party packages. Python 3.8+. The only files it touches in your project are `HANDOFF.md`, its backups, and `.handoff/`.

### Enable automatic triggering

Merge [`hooks/settings.example.json`](hooks/settings.example.json) into `~/.claude/settings.json`:

```json
{
  "statusLine": {
    "type": "command",
    "command": "python3 ~/.claude/skills/handoff-at-14/scripts/handoff_guard.py --statusline",
    "padding": 1,
    "refreshInterval": 30
  },
  "hooks": {
    "UserPromptSubmit": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 ~/.claude/skills/handoff-at-14/scripts/handoff_guard.py --check",
            "timeout": 15
          }
        ]
      }
    ]
  }
}
```

Status line output: `HANDOFF 42%` (above threshold) · `HANDOFF 12.5% → HANDOFF.md` (generated) · `HANDOFF 12.5% ✓` (already generated this session) · `HANDOFF —` (no usage data).

### Manual CLI

```bash
python3 scripts/handoff_guard.py \
  --goal "Fix the login bug" \
  --done "Reproduced the issue" \
  --issue "500 error when cookie expires" \
  --next "Fix expiry handling" --next "Add regression test"
```

Key flags: `--threshold N` (14) · `--statusline` · `--check` · `--force` · `--remaining N` / `--used N` · `--usage-cmd "CMD"` · `--signal any|rate|context` · `--root DIR` · `--out PATH` · `--draft PATH` (`.handoff/draft.json`) · `--session-id ID` · `--min-drop N` · `--cooldown SEC` · `--quiet` · `--demo` / `--demo-dir DIR`. Run `--help` for the full list.

### Demo and tests

```bash
python3 scripts/handoff_guard.py --demo                  # sandbox repo, simulated 12.5% remaining
python3 -m unittest discover -s tests -v                 # full test suite
```

Sample output: [`examples/HANDOFF.example.md`](examples/HANDOFF.example.md).

### Contributing

Issues and PRs are welcome. Fork, branch, keep `scripts/handoff_guard.py` dependency-free and Python 3.8+ compatible, add tests for behaviour changes, and make sure `python3 -m unittest discover -s tests -v` passes. Keep `SKILL.md` frontmatter and `hooks/settings.example.json` valid for Claude Code.

### License

[MIT](LICENSE) © 2026 handoff-at-14 contributors

---

## Repository layout

```text
handoff-at-14/
├── SKILL.md                      # Claude Code / Agent Skills skill (name: handoff-at-14)
├── scripts/
│   └── handoff_guard.py          # zero-dependency CLI: detect, collect git, render HANDOFF.md
├── hooks/
│   └── settings.example.json     # statusLine + UserPromptSubmit hook example
├── examples/
│   └── HANDOFF.example.md        # real output from `--demo`
├── tests/
│   └── test_handoff_guard.py     # python3 -m unittest
├── README.md
├── LICENSE                       # MIT
└── .gitignore
```


---

## 🧰 More tools from @lasesed-hub

무의존성(MIT) AI 생산성 툴 시리즈입니다. 하나가 도움이 됐다면 다른 툴도 둘러보고 ⭐를 눌러 주세요 — 해외 사용자를 위해 모든 README는 영문 + 한국어입니다.

| Repo | What it does |
|---|---|
| [benefit-radar-kr](https://github.com/lasesed-hub/benefit-radar-kr) | Korean birthday perks, welfare programs & free contest deadlines in one PWA — [live demo](https://lasesed-hub.github.io/benefit-radar-kr/) |
| [multi-ai-hub](https://github.com/lasesed-hub/multi-ai-hub) | Quota, task log & prompt handoff hub for ChatGPT / Claude / Gemini / Ollama (CLI + local dashboard) |
| [handoff-at-14](https://github.com/lasesed-hub/handoff-at-14) **(this repo)** | Writes a ready-to-paste `HANDOFF.md` when your AI budget hits 14% (Claude Code skill + CLI) |
| [ai-quota-queue](https://github.com/lasesed-hub/ai-quota-queue) | Auto-pause → sequential queue scheduler that stops parallel AI calls from burning quota |
| [thermal-governor-ai](https://github.com/lasesed-hub/thermal-governor-ai) | CPU/GPU thermal guardian: warn → throttle → pause → auto-resume (dry-run by default) |
| [ps-agent-runner](https://github.com/lasesed-hub/ps-agent-runner) | Guarded PowerShell batch runner for isolated environments (dry-run by default) |
| [human-ai-desk](https://github.com/lasesed-hub/human-ai-desk) | Emergency input-lock killswitch + human desk ↔ AI workspace separation launcher & HUD |
| [hallu-guard-testbed](https://github.com/lasesed-hub/hallu-guard-testbed) | Hallucination taxonomy, zero-trust claim verifier, replay detection, rollback & freeze |
| [path-anchor-a](https://github.com/lasesed-hub/path-anchor-a) | Freezes project paths into `WORKSPACE_MAP.md` once so AI sessions stop hunting folders |

If one of these saves you time, a ⭐ on the repo helps others find it.
