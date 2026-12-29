# 🤝 HANDOFF — 할인 계산기 CLI (데모)

> **생성 시각**: 2026-12-30 02:17:52 KST (2026-12-29T17:17:52Z)
> **저장소**: `handoff-at-14-example` · 브랜치 `main` · 경로 `/tmp/handoff-at-14-example`
> **트리거**: 자동 감지 (데모 시뮬레이션) · 남은 한도 **12.5%** (임계치 14%) · 기준: 5시간 한도 — 감지값: 5시간 한도 12.5%, 7일 한도 46%, 컨텍스트 창 38%
> **도구**: handoff-at-14 v1.0.0

이 문서 하나만 새 AI 세션에 넘기면 바로 이어서 작업할 수 있도록 정리한 인수인계서입니다.

## 1. 현재 목표

할인 계산기 CLI에 `--round`(소수점 반올림) 옵션과 0으로 나눌 때의 안전한 오류 처리를 추가하고, 테스트를 ALL PASS 상태로 만든다.

## 2. 완료된 작업

- `apply_discount()` 함수와 기본 단위 테스트 작성 (커밋 완료)
- `divide()` 헬퍼 추가 (커밋 완료)
- 작업 트리에 `src/calc.py`의 `apply_tax()` 초안과 `src/format.py` 신규 파일 준비

## 3. 변경된 파일 (git status · diff --stat)

마지막 커밋: `14a1187 feat: divide() 헬퍼 추가`

### git status

```text
## main
 M src/calc.py
A  src/format.py
?? notes.txt
```

### diff --stat (마지막 커밋(HEAD) 대비 · staged + unstaged)

```text
 src/calc.py   | 4 ++++
 src/format.py | 5 +++++
2 files changed, 9 insertions(+)
```

### 최근 커밋

- `14a1187` (2026-12-30) feat: divide() 헬퍼 추가
- `47be4c5` (2026-12-30) feat: 기본 할인 계산기와 테스트 추가

## 4. 미해결 버그 · 이슈

- `divide(a, 0)` 호출 시 `ZeroDivisionError`로 프로그램이 죽는다
- `--round` 옵션은 아직 구현되지 않았다 (인자 파서 미연결)

## 5. 다음 할 일 (우선순위 순)

1. `divide()`가 0 나눗셈일 때 `ValueError("0으로 나눌 수 없습니다")`를 던지도록 수정하고 테스트 추가
2. CLI 인자 파서에 `--round` 플래그를 연결
3. `python3 -m unittest` 전체 통과 확인 후 커밋

## 6. 참고 메모 (맥락 · 제약 · 결정 이유)

- 출력은 한국어, 금액은 `fmt_krw()`로 천 단위 구분.
- 기존 `apply_discount()` 시그니처는 바꾸지 말 것 (외부 호출 있음).

## 7. 다음 AI에게 — 그대로 복붙할 첫 명령어

새 AI 세션(Claude · ChatGPT · Gemini 무엇이든)에 아래 블록을 통째로 붙여넣으면 됩니다.

```text
너는 지금부터 이 프로젝트를 이어받는 새 AI 세션이다. 먼저 저장소 루트의 HANDOFF.md를 끝까지 읽어라.
- 저장소: /tmp/handoff-at-14-example (브랜치: main)
- 현재 목표: 할인 계산기 CLI에 `--round`(소수점 반올림) 옵션과 0으로 나눌 때의 안전한 오류 처리를 추가하고, 테스트를 ALL PASS 상태로 만든다.
- 다음 할 일: `divide()`가 0 나눗셈일 때 `ValueError("0으로 나눌 수 없습니다")`를 던지도록 수정하고 테스트 추가 / CLI 인자 파서에 `--round` 플래그를 연결 / `python3 -m unittest` 전체 통과 확인 후 커밋
작업 순서:
1) git status와 git diff로 현재 변경사항을 확인하고, 기존 변경을 덮어쓰지 마라.
2) HANDOFF.md 4절의 '미해결 버그·이슈'를 확인해라.
3) 5절 '다음 할 일'부터 순서대로 구현하고, 각 단계마다 테스트로 검증해라.
4) 막히면 무엇이 막혔는지와 시도한 것을 먼저 보고해라.
완료한 항목은 HANDOFF.md에 체크(✅)로 표시해라.
```

---
*handoff-at-14 v1.0.0 · 남은 한도 ≤ 임계치(14%)일 때 자동 생성 · 작업을 마치면 이 파일을 다시 생성해 최신으로 유지하세요.*
