---
name: handoff-at-14
description: AI 작업 한도(사용량·컨텍스트)가 14% 이하로 남았을 때, 다음 AI가 그대로 이어받을 수 있는 HANDOFF.md 인수인계서를 만든다. "인계 md 만들어 줘", "한도 14% 남았어", "다음 AI한테 넘길 문서 만들어줘", "세션 마무리하고 인수인계해" 같은 요청이나 /handoff-at-14 호출에 사용한다.
license: MIT
compatibility: Claude Code (번들 스크립트 실행에 python3 필요, 외부 패키지 없음). 스크립트를 실행할 수 없으면 Claude가 아래 템플릿으로 직접 HANDOFF.md를 작성한다.
allowed-tools:
  - Read
  - Write
  - Bash("${CLAUDE_SKILL_DIR}/scripts/handoff_guard.py" *)
  - Bash(python3 "${CLAUDE_SKILL_DIR}/scripts/handoff_guard.py" *)
  - Bash(git status *)
  - Bash(git diff *)
  - Bash(git log *)
metadata:
  version: 1.0.0
  author: handoff-at-14 contributors
---

# handoff-at-14 — 한도 14% 인수인계서 만들기

지금 세션의 남은 작업 한도가 바닥나 가기 직전(기본 14%)에, **새 AI 세션(Claude · ChatGPT · Gemini 등)이 그대로 이어받을 수 있는 `HANDOFF.md`**를 프로젝트 루트에 만든다.

## 언제 이 스킬을 쓰나
- 사용자가 `/handoff-at-14` 를 호출했을 때
- "인계 md 만들어 줘", "한도 14% 남았어", "다음 AI한테 넘길 문서 만들어 줘" 등으로 요청했을 때
- 작업을 중간에 접고 다른 AI 세션에 넘겨야 할 때

## 절차

### 1. 인계 내용을 대화 맥락에서 정리한다
사용자에게 되묻지 말고, 지금까지의 대화와 도구 결과로 **확인된 사실만** 채운다.
- **goal**: 이번 세션의 최종 목표 1~2문장
- **done**: 이미 끝내고 검증까지 마친 작업 (추측 포함 금지)
- **issues**: 미해결 버그, 막힌 것, 확인하지 못한 것
- **next**: 다음 AI가 바로 할 일 — 실행 가능한 단위로, 우선순위 순
- **notes** (선택): 맥락·제약·결정 이유
- **title** (선택): 예 `HANDOFF — 로그인 버그 수정` (생략하면 `HANDOFF — <프로젝트명>`)

### 2. `.handoff/draft.json` 을 작성한다
프로젝트 루트 기준 `.handoff/draft.json` 에 Write 도구로 저장한다. (디렉터리가 없으면 함께 만든다.)

~~~json
{
  "goal": "…",
  "done": ["…", "…"],
  "issues": ["…"],
  "next": ["…", "…"],
  "notes": "- …",
  "title": "HANDOFF — …"
}
~~~

### 3. 번들 스크립트를 실행한다
수동 호출이므로 `--force` 로 한도와 무관하게 즉시 생성한다.

~~~bash
"${CLAUDE_SKILL_DIR}/scripts/handoff_guard.py" --force --session-id "${CLAUDE_SESSION_ID}"
~~~

스크립트가 자동으로 해 주는 것:
- `git status` · `git diff --stat` · 최근 커밋 · 브랜치를 모아 3절에 넣는다 (`HANDOFF.md`, `HANDOFF.md.bak-*`, `.handoff/` 는 목록에서 제외)
- 기존 `HANDOFF.md` 가 있으면 `HANDOFF.md.bak-YYYYMMDD-HHMMSS` 로 백업하고 새로 쓴다
- stdin 에 사용량 JSON이 있으면 남은 한도(%)를 기록한다 (없으면 "사용량 정보 없음")
- 비밀값처럼 보이는 문자열(API 키, 토큰, 비밀번호 대입, 주민번호·전화번호 형태)을 `[REDACTED…]` 로 마스킹한다
- "다음 AI에게 그대로 복붙할 첫 명령어" 블록을 저장소 경로·목표·다음 할 일로 만들어 넣는다

스크립트가 없거나 실행할 수 없다면(예: claude.ai 업로드 환경) 아래 템플릿으로 `HANDOFF.md` 를 **직접** Write 한다.

### 4. 결과를 확인하고 보고한다
- 스크립트 출력에서 `✅ HANDOFF.md 생성 완료: <경로>` 를 확인한다.
- `⚠️` 경고가 나오면(예: goal 누락, next 누락) `.handoff/draft.json` 을 고치고 3번을 다시 실행한다.
- 사용자에게는 **경로 + 핵심 3줄**(현재 목표 / 다음 할 일 / 미해결 이슈 개수)만 짧게 보고한다. 문서 전체를 채팅에 붙이지 않는다.

## 규칙
- 문서는 사용자의 언어로 쓴다(기본 한국어).
- **사실과 추정을 섞지 않는다.** 확인 못 한 항목은 "미확인"이라고 적는다.
- `git diff` 에 비밀번호·API 키·개인정보가 보이면 HANDOFF.md에 옮기지 않는다. 스크립트의 자동 마스킹은 일반적인 패턴만 잡으므로 보장이 아니다.
- 다음 AI의 첫 명령어는 저장소 경로·목표·다음 할 일을 포함해 **그대로 붙여넣어도 동작하는 완결된 문장**이어야 한다.
- `HANDOFF.md` 는 작업이 진척되면 다시 생성해 최신으로 유지한다.

## HANDOFF.md 템플릿 (스크립트를 못 쓸 때)

~~~~markdown
# 🤝 HANDOFF — <프로젝트명>

> **생성 시각**: <YYYY-MM-DD HH:MM:SS TZ>
> **저장소**: `<프로젝트명>` · 브랜치 `<브랜치>` · 경로 `<절대경로>`
> **트리거**: 수동 요청 · <남은 한도 %> (임계치 14%) 또는 "사용량 정보 없음"
> **도구**: handoff-at-14

## 1. 현재 목표
<1~2문장>

## 2. 완료된 작업
- <검증된 것만>

## 3. 변경된 파일 (git status · diff --stat)
<`git status` 와 `git diff --stat HEAD` 결과 블록>

### 최근 커밋
- `<해시>` (<날짜>) <제목>

## 4. 미해결 버그 · 이슈
- <막힌 것 / 미확인>

## 5. 다음 할 일 (우선순위 순)
1. <바로 실행 가능한 단위>

## 6. 다음 AI에게 — 그대로 복붙할 첫 명령어
~~~text
너는 지금부터 이 프로젝트를 이어받는 새 AI 세션이다. 먼저 저장소 루트의 HANDOFF.md를 끝까지 읽어라.
- 저장소: <절대경로> (브랜치: <브랜치>)
- 현재 목표: <목표>
- 다음 할 일: <다음 할 일>
작업 순서:
1) git status와 git diff로 현재 변경사항을 확인하고, 기존 변경을 덮어쓰지 마라.
2) HANDOFF.md 4절의 '미해결 버그·이슈'를 확인해라.
3) 5절 '다음 할 일'부터 순서대로 구현하고, 각 단계마다 테스트로 검증해라.
4) 막히면 무엇이 막혔는지와 시도한 것을 먼저 보고해라.
완료한 항목은 HANDOFF.md에 체크(✅)로 표시해라.
~~~
~~~~

## 참고
- 자동 트리거(statusline/hook) 설정은 저장소의 `hooks/settings.example.json` 과 `README.md` 참고.
- 결과 예시는 `examples/HANDOFF.example.md` 참고.
