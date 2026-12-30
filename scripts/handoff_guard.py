#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""handoff-at-14 — write a HANDOFF.md before an AI session runs out of budget.

Two modes
---------
* auto   (--statusline / --check)
    Reads the usage JSON that Claude Code pipes into a status line or hook on
    stdin.  Generates HANDOFF.md only when the remaining budget drops to the
    threshold (default 14%).
* manual (default, and what the Claude Code skill calls)
    Generates HANDOFF.md right away, with no usage data required.

No third-party dependencies.  Python 3.8+.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

VERSION = "1.0.0"
DEFAULT_THRESHOLD = 14.0
DEFAULT_CONTEXT_WINDOW = 200000.0
DEFAULT_COOLDOWN = 600.0
DEFAULT_MIN_DROP = 1.0
DEFAULT_USAGE_TIMEOUT = 10.0
DEFAULT_MAX_LOG = 5
STATE_DIRNAME = ".handoff"
STATE_FILENAME = "state.json"
DRAFT_FILENAME = "draft.json"

ARTIFACT_FILE_RE = re.compile(r"^HANDOFF\.md(\.bak-\d{8}-\d{6}(?:-\d+)?)?$")

EPILOG = """\
예시:
  # 1) Claude Code 스킬(수동 호출) — 목표·할 일을 넘겨 즉시 생성
  handoff_guard.py --force --goal "로그인 버그 수정" --next "재현 테스트 작성" --next "원인 수정"

  # 2) Claude Code statusLine 자동 모드 (사용량 JSON이 stdin으로 들어옴)
  handoff_guard.py --statusline

  # 3) 훅(UserPromptSubmit) 자동 모드 — 트랜스크립트로 컨텍스트 잔량 추정
  handoff_guard.py --check

  # 4) 어디서든 수동 (남은 한도를 직접 알려줄 때)
  handoff_guard.py --root ~/my-project --remaining 12 --goal "..."

  # 5) 설치 없이 동작 확인 (임시 샌드박스 저장소에서 데모 실행)
  handoff_guard.py --demo
"""


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------
def clamp_pct(value: float) -> float:
    """Clamp a percentage to the 0..100 range."""
    return max(0.0, min(100.0, float(value)))


def fmt_pct(value: float) -> str:
    """Format a percentage compactly: 14.0 -> '14', 12.5 -> '12.5'."""
    rounded = round(float(value), 1)
    if abs(rounded - round(rounded)) < 1e-9:
        return str(int(round(rounded)))
    return f"{rounded:.1f}"


def _num(value: Any) -> Optional[float]:
    """Best-effort numeric conversion; returns None for null/bool/garbage."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip().rstrip("%").strip())
        except ValueError:
            return None
    return None


# --------------------------------------------------------------------------
# Usage signals
# --------------------------------------------------------------------------
@dataclass
class UsageSignal:
    """One way of knowing how much budget is left (0..100 percent)."""

    name: str
    label: str
    remaining: float
    category: str = "rate"  # "rate" (usage limit) | "context" (context window)

    @property
    def is_rate(self) -> bool:
        return self.category == "rate"


def select_effective(
    signals: Sequence[UsageSignal], signal_mode: str = "any"
) -> Tuple[Optional[UsageSignal], List[UsageSignal]]:
    """Pick the tightest remaining budget among the considered signals."""
    if signal_mode == "rate":
        candidates = [s for s in signals if s.category == "rate"]
    elif signal_mode == "context":
        candidates = [s for s in signals if s.category == "context"]
    else:
        candidates = list(signals)
    if not candidates:
        return None, []
    return min(candidates, key=lambda s: s.remaining), candidates


RATE_LIMIT_LABELS = (
    ("five_hour", "5시간 한도"),
    ("seven_day", "7일 한도"),
    ("spend_limit", "지출 한도"),
)


def estimate_from_transcript(path: str, window: float) -> Optional[UsageSignal]:
    """Estimate context usage from the last usage record in a Claude Code JSONL transcript.

    Hook payloads do not carry rate_limits/context_window, but they do carry
    ``transcript_path``.  Claude Code transcripts store the API ``usage`` object
    on each assistant message; the newest one tells us how many tokens were in
    the context window on the last call.
    """
    if not window or window <= 0:
        return None
    p = Path(str(path)).expanduser()
    try:
        if not p.is_file():
            return None
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for raw in reversed(lines):
        raw = raw.strip()
        if not raw:
            continue
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        usage = None
        message = entry.get("message")
        if isinstance(message, dict) and isinstance(message.get("usage"), dict):
            usage = message["usage"]
        elif isinstance(entry.get("usage"), dict):
            usage = entry["usage"]
        if not usage:
            continue
        inp = _num(usage.get("input_tokens")) or 0.0
        cache_create = _num(usage.get("cache_creation_input_tokens")) or 0.0
        cache_read = _num(usage.get("cache_read_input_tokens")) or 0.0
        total = inp + cache_create + cache_read
        if total <= 0:
            continue
        remaining = clamp_pct(100.0 - (total / window) * 100.0)
        return UsageSignal("transcript.usage", "컨텍스트(트랜스크립트 추정)", remaining, category="context")
    return None


def extract_signals(payload: Any, context_window: float = DEFAULT_CONTEXT_WINDOW) -> List[UsageSignal]:
    """Extract usage signals from a Claude Code statusline/hook JSON payload."""
    signals: List[UsageSignal] = []
    if not isinstance(payload, dict):
        return signals

    rate_limits = payload.get("rate_limits")
    if isinstance(rate_limits, dict):
        for key, label in RATE_LIMIT_LABELS:
            window_data = rate_limits.get(key)
            if not isinstance(window_data, dict):
                continue
            used = _num(window_data.get("used_percentage"))
            if used is not None:
                signals.append(
                    UsageSignal(f"rate_limits.{key}", label, clamp_pct(100.0 - used), category="rate")
                )

    cw = payload.get("context_window")
    cw_size = None
    if isinstance(cw, dict):
        cw_size = _num(cw.get("context_window_size"))
        remaining = _num(cw.get("remaining_percentage"))
        used = _num(cw.get("used_percentage"))
        total_in = _num(cw.get("total_input_tokens"))
        size = cw_size or context_window
        if remaining is not None:
            signals.append(UsageSignal("context_window", "컨텍스트 창", clamp_pct(remaining), category="context"))
        elif used is not None:
            signals.append(UsageSignal("context_window", "컨텍스트 창", clamp_pct(100.0 - used), category="context"))
        elif total_in is not None and size and size > 0:
            signals.append(
                UsageSignal(
                    "context_window",
                    "컨텍스트 창",
                    clamp_pct(100.0 - (total_in / size) * 100.0),
                    category="context",
                )
            )

    if not signals:
        remaining = _num(payload.get("remaining_percentage"))
        if remaining is not None:
            signals.append(UsageSignal("remaining_percentage", "남은 한도", clamp_pct(remaining), category="rate"))
        else:
            used = _num(payload.get("used_percentage"))
            if used is not None:
                signals.append(UsageSignal("used_percentage", "사용량", clamp_pct(100.0 - used), category="rate"))

    has_context = any(s.category == "context" for s in signals)
    if not has_context:
        transcript_path = payload.get("transcript_path")
        if isinstance(transcript_path, str) and transcript_path.strip():
            est = estimate_from_transcript(transcript_path, cw_size or context_window)
            if est is not None:
                signals.append(est)

    return signals


def signals_from_usage_cmd(cmd: str, timeout: float, context_window: float) -> List[UsageSignal]:
    """Run a user supplied command that prints a remaining % or a JSON payload."""
    try:
        proc = subprocess.run(
            cmd,
            shell=True,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return []
    if proc.returncode != 0:
        return []
    out = (proc.stdout or "").strip()
    if not out:
        return []
    try:
        data = json.loads(out)
    except ValueError:
        data = None
    if isinstance(data, dict):
        sigs = extract_signals(data, context_window)
        for sig in sigs:
            sig.name = "usage_cmd." + sig.name
            sig.label = f"사용자 명령 · {sig.label}"
        return sigs
    if isinstance(data, (int, float)) and not isinstance(data, bool):
        return [UsageSignal("usage_cmd.remaining", "사용자 명령(--usage-cmd)", clamp_pct(float(data)), category="rate")]
    match = re.search(r"-?\d+(?:\.\d+)?", out)
    if match:
        return [
            UsageSignal(
                "usage_cmd.remaining",
                "사용자 명령(--usage-cmd)",
                clamp_pct(float(match.group(0))),
                category="rate",
            )
        ]
    return []


def collect_signals(args: argparse.Namespace, payload: Dict[str, Any]) -> List[UsageSignal]:
    """Decide where the remaining-budget number comes from, in priority order."""
    context_window = float(args.context_window or DEFAULT_CONTEXT_WINDOW)
    if args.remaining is not None:
        return [UsageSignal("cli.remaining", "CLI --remaining", clamp_pct(float(args.remaining)), category="rate")]
    if args.used is not None:
        return [UsageSignal("cli.used", "CLI --used", clamp_pct(100.0 - float(args.used)), category="rate")]
    env_value = _num(os.environ.get("HANDOFF_REMAINING"))
    if env_value is not None:
        return [
            UsageSignal(
                "env.HANDOFF_REMAINING",
                "환경변수 HANDOFF_REMAINING",
                clamp_pct(env_value),
                category="rate",
            )
        ]
    signals = extract_signals(payload, context_window)
    if not signals and args.usage_cmd:
        signals = signals_from_usage_cmd(args.usage_cmd, args.usage_timeout, context_window)
    return signals


# --------------------------------------------------------------------------
# Git collection
# --------------------------------------------------------------------------
def run_git(root: Path, *args: str, timeout: float = 15.0) -> Tuple[int, str, str]:
    """Run git -C root <args>; never raises."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", "git not found"
    except subprocess.TimeoutExpired:
        return 124, "", "git timeout"
    except OSError as exc:  # pragma: no cover - platform dependent
        return 1, "", str(exc)


def is_artifact_path(path: str) -> bool:
    """True for files this tool itself creates (HANDOFF.md, backups, .handoff/)."""
    p = path.strip().strip('"').strip("'").replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    parts = [x for x in p.split("/") if x not in ("", ".")]
    if not parts:
        return False
    if ARTIFACT_FILE_RE.match(parts[-1]):
        return True
    for part in parts[:-1]:
        if part == STATE_DIRNAME or part.endswith(STATE_DIRNAME):
            return True
    if len(parts) == 1 and (p == STATE_DIRNAME or p.rstrip("/") == STATE_DIRNAME):
        return True
    return False


@dataclass
class GitInfo:
    is_repo: bool = False
    has_commits: bool = False
    branch: str = ""
    last_commit: str = ""
    status_head: str = ""
    status_lines: List[str] = field(default_factory=list)
    diff_stat: List[str] = field(default_factory=list)
    diff_title: str = ""
    commits: List[Tuple[str, str, str]] = field(default_factory=list)
    tracked_changes: int = 0
    untracked: int = 0
    filtered: int = 0


def collect_git(root: Path, max_log: int = DEFAULT_MAX_LOG) -> GitInfo:
    """Collect branch, status, diff --stat and recent commits."""
    info = GitInfo()
    code, out, _ = run_git(root, "rev-parse", "--is-inside-work-tree")
    if code != 0 or out.strip() != "true":
        return info
    info.is_repo = True

    code, _, _ = run_git(root, "rev-parse", "--verify", "--quiet", "HEAD")
    info.has_commits = code == 0

    if info.has_commits:
        code, out, _ = run_git(root, "rev-parse", "--abbrev-ref", "HEAD")
        info.branch = out.strip() if code == 0 else ""
        if not info.branch or info.branch == "HEAD":
            code2, out2, _ = run_git(root, "symbolic-ref", "--short", "HEAD")
            if code2 == 0 and out2.strip():
                info.branch = out2.strip()
    else:
        code, out, _ = run_git(root, "symbolic-ref", "--short", "HEAD")
        info.branch = out.strip() if code == 0 else ""

    if info.has_commits and max_log > 0:
        code, out, _ = run_git(
            root, "log", f"-n{max_log}", "--date=short", "--pretty=format:%h%x09%ad%x09%s"
        )
        if code == 0:
            for line in out.splitlines():
                parts = line.split("\t", 2)
                if len(parts) == 3 and parts[0].strip():
                    info.commits.append((parts[0].strip(), parts[1].strip(), parts[2].strip()))
        if info.commits:
            h, _d, s = info.commits[0]
            info.last_commit = f"{h} {s}"

    code, out, _ = run_git(root, "status", "--porcelain=v1", "-b")
    if code == 0:
        for line in out.splitlines():
            if not line.strip():
                continue
            if line.startswith("## "):
                info.status_head = line.rstrip()
                continue
            raw_path = line[3:].strip() if len(line) > 3 else ""
            if " -> " in raw_path:
                raw_path = raw_path.split(" -> ", 1)[1].strip()
            clean = raw_path.strip('"')
            if is_artifact_path(clean):
                info.filtered += 1
                continue
            info.status_lines.append(line.rstrip())
            if line.startswith("??"):
                info.untracked += 1
            else:
                info.tracked_changes += 1

    if info.has_commits:
        code, out, _ = run_git(root, "diff", "--stat", "HEAD")
        diff_title = "마지막 커밋(HEAD) 대비 · staged + unstaged"
    else:
        code1, out1, _ = run_git(root, "diff", "--stat")
        code2, out2, _ = run_git(root, "diff", "--cached", "--stat")
        out = "\n".join(x for x in (out1.strip(), out2.strip()) if x)
        code = 0 if (code1 == 0 or code2 == 0) else 1
        diff_title = "아직 커밋 없음 · 작업 트리 + 인덱스 기준"
    info.diff_title = diff_title

    diff_lines: List[str] = []
    summary: Optional[str] = None
    filtered_diff = False
    if code == 0:
        for line in out.splitlines():
            if not line.strip():
                continue
            if re.match(r"^\s*\d+ files? changed", line):
                summary = line.strip()
                continue
            if " | " in line:
                path_part = line.split(" | ", 1)[0].strip()
                if is_artifact_path(path_part):
                    filtered_diff = True
                    info.filtered += 1
                    continue
            diff_lines.append(line.rstrip())
    if summary and not filtered_diff:
        diff_lines.append(summary)
    elif filtered_diff and summary:
        diff_lines.append("(HANDOFF 생성물 제외 — 합계 생략)")
    info.diff_stat = diff_lines
    return info


# --------------------------------------------------------------------------
# Secrets redaction
# --------------------------------------------------------------------------
SECRET_PATTERNS: Sequence[Tuple[re.Pattern, str]] = (
    (re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_\-]{12,}"), "[REDACTED-KEY]"),
    (re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{12,}"), "[REDACTED-KEY]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"), "[REDACTED-TOKEN]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"), "[REDACTED-TOKEN]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED-KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}"), "[REDACTED-KEY]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}"), "[REDACTED-TOKEN]"),
    (re.compile(r"(?<!\d)\d{6}-[1-4]\d{6}(?!\d)"), "[REDACTED-RRN]"),
    (re.compile(r"(?<!\d)01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)"), "[REDACTED-PHONE]"),
)

GENERIC_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token|refresh[_-]?token|client[_-]?secret)"
    r"\b(\s*[:=]\s*)([\"']?)([^\s\"'`]{6,})"
)

_SAFE_VALUES = {
    "none", "null", "true", "false", "required", "missing", "empty", "example",
    "changeme", "없음", "미정", "필요", "비어있음",
}


def _generic_assignment_repl_unchanged(match: "re.Match[str]") -> bool:
    value = match.group(4)
    if value.startswith("[REDACTED"):
        return True
    low = value.lower().strip(".,;()[]{}")
    return low in _SAFE_VALUES


def redact_secrets(text: str) -> Tuple[str, int]:
    """Mask well-known secret shapes and personal numbers; returns (text, count)."""
    total = 0
    for pattern, replacement in SECRET_PATTERNS:
        text, n = pattern.subn(replacement, text)
        total += n
    changed = 0

    def _repl(match: "re.Match[str]") -> str:
        nonlocal changed
        if _generic_assignment_repl_unchanged(match):
            return match.group(0)
        changed += 1
        return f"{match.group(1)}{match.group(2)}{match.group(3)}[REDACTED]"

    text = GENERIC_ASSIGNMENT_RE.sub(_repl, text)
    total += changed
    return text, total


# --------------------------------------------------------------------------
# Sections (goal / done / issues / next / notes)
# --------------------------------------------------------------------------
def _as_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if v is not None and str(v).strip()]
    return [str(value)]


def _strip_bullet(item: str) -> str:
    return re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", str(item).strip())


def load_draft(path: Path) -> Tuple[Dict[str, Any], Optional[str]]:
    """Load .handoff/draft.json — optional structured input written by the skill."""
    if not path.is_file():
        return {}, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {}, f"draft 파일을 읽지 못했습니다({path}): {exc}"
    if not isinstance(data, dict):
        return {}, f"draft 파일 형식이 올바르지 않습니다({path}): JSON 객체여야 합니다"
    return data, None


def resolve_sections(args: argparse.Namespace, draft: Dict[str, Any]) -> Dict[str, Any]:
    """CLI flags win over draft.json; draft.json wins over nothing."""
    if args.goal is not None:
        goal = args.goal
    else:
        goal = draft.get("goal") or ""

    if args.done:
        done = _as_list(args.done)
    else:
        done = _as_list(draft.get("done"))

    if args.issue:
        issues = _as_list(args.issue)
    else:
        issues = _as_list(draft.get("issues") if draft.get("issues") is not None else draft.get("issue"))

    if args.next:
        next_items = _as_list(args.next)
    else:
        next_items = _as_list(draft.get("next") if draft.get("next") is not None else draft.get("next_steps"))

    notes = args.notes if args.notes is not None else (draft.get("notes") or "")
    title = args.title if args.title else (draft.get("title") or "")

    return {
        "goal": str(goal).strip(),
        "done": done,
        "issues": issues,
        "next": next_items,
        "notes": str(notes).strip(),
        "title": str(title).strip(),
    }


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------
def _one_line(text: Any, limit: int = 200) -> str:
    s = re.sub(r"```+", "'''", str(text))
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > limit:
        s = s[: limit - 1].rstrip() + "…"
    return s


def build_copy_prompt(
    root: Path,
    branch: str,
    goal: str,
    next_items: Sequence[str],
    issues: Sequence[str],
) -> str:
    """A ready-to-paste first message for the next AI session."""
    goal_short = _one_line(goal, 240) if goal else "(HANDOFF.md 1절 '현재 목표' 참고)"
    if next_items:
        next_short = " / ".join(_one_line(_strip_bullet(i), 100) for i in next_items[:5])
    else:
        next_short = "(HANDOFF.md 5절 '다음 할 일' 참고)"
    repo_line = f"- 저장소: {root}" + (f" (브랜치: {branch})" if branch else "")
    lines = [
        "너는 지금부터 이 프로젝트를 이어받는 새 AI 세션이다. 먼저 저장소 루트의 HANDOFF.md를 끝까지 읽어라.",
        repo_line,
        f"- 현재 목표: {goal_short}",
        f"- 다음 할 일: {next_short}",
        "작업 순서:",
        "1) git status와 git diff로 현재 변경사항을 확인하고, 기존 변경을 덮어쓰지 마라.",
        "2) HANDOFF.md 4절의 '미해결 버그·이슈'를 확인해라.",
        "3) 5절 '다음 할 일'부터 순서대로 구현하고, 각 단계마다 테스트로 검증해라.",
        "4) 막히면 무엇이 막혔는지와 시도한 것을 먼저 보고해라.",
        "완료한 항목은 HANDOFF.md에 체크(✅)로 표시해라.",
    ]
    return "\n".join(lines)


def format_times(now: Optional[float] = None) -> Tuple[str, str, float]:
    ts = now if now is not None else time.time()
    dt_local = datetime.fromtimestamp(ts).astimezone()
    dt_utc = dt_local.astimezone(timezone.utc)
    local_str = dt_local.strftime("%Y-%m-%d %H:%M:%S %Z").strip()
    utc_str = dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    return local_str, utc_str, ts


def render_handoff(
    root: Path,
    git: GitInfo,
    sections: Dict[str, Any],
    *,
    effective: Optional[UsageSignal],
    signals: Sequence[UsageSignal],
    threshold: float,
    trigger_label: str,
    now: Optional[float] = None,
) -> Tuple[str, int]:
    """Render HANDOFF.md; returns (markdown, redaction_count)."""
    local_str, utc_str, _ = format_times(now)
    repo_name = root.name or str(root)
    title = sections.get("title") or ""
    if not title:
        title = f"HANDOFF — {repo_name}"
    elif not title.upper().startswith("HANDOFF"):
        title = f"HANDOFF — {title}"
    if title == "HANDOFF" or title == "HANDOFF —":
        title = f"HANDOFF — {repo_name}"

    L: List[str] = []
    L.append(f"# 🤝 {title}")
    L.append("")
    L.append("> **생성 시각**: " + f"{local_str} ({utc_str})")
    repo_bits = [f"`{repo_name}`"]
    if git.is_repo:
        repo_bits.append(f"브랜치 `{git.branch}`" if git.branch else "브랜치 (감지 안 됨)")
    else:
        repo_bits.append("git 저장소 아님")
    repo_bits.append(f"경로 `{root}`")
    L.append("> **저장소**: " + " · ".join(repo_bits))
    trig = trigger_label
    if effective is not None:
        trig += (
            f" · 남은 한도 **{fmt_pct(effective.remaining)}%** (임계치 {fmt_pct(threshold)}%)"
            f" · 기준: {effective.label}"
        )
        all_sig = ", ".join(f"{s.label} {fmt_pct(s.remaining)}%" for s in signals)
        if all_sig:
            trig += f" — 감지값: {all_sig}"
    else:
        trig += " · 사용량 정보 없음"
    L.append(f"> **트리거**: {trig}")
    L.append(f"> **도구**: handoff-at-14 v{VERSION}")
    L.append("")
    L.append("이 문서 하나만 새 AI 세션에 넘기면 바로 이어서 작업할 수 있도록 정리한 인수인계서입니다.")
    L.append("")

    # 1. goal
    L.append("## 1. 현재 목표")
    L.append("")
    if sections["goal"]:
        L.append(sections["goal"])
    else:
        L.append("> ⛔ **현재 목표가 기록되지 않았습니다.** 수동으로 1~2문장 적어 주세요.")
        if git.last_commit:
            L.append(">")
            L.append(f"> 참고 — 최근 커밋: `{git.last_commit}`")
    L.append("")

    # 2. done
    L.append("## 2. 완료된 작업")
    L.append("")
    if sections["done"]:
        for item in sections["done"]:
            L.append(f"- {_strip_bullet(item)}")
    else:
        L.append("- ⛔ _(아직 정리되지 않음 — 이전 세션에서 완료한 것을 적어 주세요.)_")
    L.append("")

    # 3. changes
    L.append("## 3. 변경된 파일 (git status · diff --stat)")
    L.append("")
    if not git.is_repo:
        L.append("> ⚠️ 여기는 git 저장소가 아니어서 변경 파일 목록을 자동 수집하지 못했습니다.")
        L.append("")
    else:
        if git.last_commit:
            L.append(f"마지막 커밋: `{git.last_commit}`")
            L.append("")
        L.append("### git status")
        L.append("")
        L.append("```text")
        if git.status_head:
            L.append(git.status_head)
        if git.status_lines:
            L.extend(git.status_lines)
        else:
            L.append("(작업 트리 깨끗함 — 변경/미추적 파일 없음)")
        L.append("```")
        if git.filtered:
            L.append("")
            L.append(
                f"_(HANDOFF.md · HANDOFF.md.bak-* · {STATE_DIRNAME}/ 는 목록에서 제외: {git.filtered}건)_"
            )
        L.append("")
        L.append(f"### diff --stat ({git.diff_title})")
        L.append("")
        L.append("```text")
        if git.diff_stat:
            L.extend(git.diff_stat)
        else:
            L.append("(변경 없음)")
        L.append("```")
        L.append("")
        L.append("### 최근 커밋")
        L.append("")
        if git.commits:
            for h, d, s in git.commits:
                L.append(f"- `{h}` ({d}) {s}")
        else:
            L.append("- (아직 커밋 없음)")
        L.append("")

    # 4. issues
    L.append("## 4. 미해결 버그 · 이슈")
    L.append("")
    if sections["issues"]:
        for item in sections["issues"]:
            L.append(f"- {_strip_bullet(item)}")
    else:
        L.append("- _(기록된 미해결 이슈 없음)_")
    L.append("")

    # 5. next
    L.append("## 5. 다음 할 일 (우선순위 순)")
    L.append("")
    if sections["next"]:
        for i, item in enumerate(sections["next"], 1):
            L.append(f"{i}. {_strip_bullet(item)}")
    else:
        L.append("1. ⛔ _(아직 정리되지 않음 — 위 '미해결 버그·이슈'와 git status를 보고 정하세요.)_")
    L.append("")

    num = 6
    if sections["notes"]:
        L.append(f"## {num}. 참고 메모 (맥락 · 제약 · 결정 이유)")
        L.append("")
        L.append(sections["notes"])
        L.append("")
        num += 1

    prompt = build_copy_prompt(
        root, git.branch if git.is_repo else "", sections["goal"], sections["next"], sections["issues"]
    )
    L.append(f"## {num}. 다음 AI에게 — 그대로 복붙할 첫 명령어")
    L.append("")
    L.append("새 AI 세션(Claude · ChatGPT · Gemini 무엇이든)에 아래 블록을 통째로 붙여넣으면 됩니다.")
    L.append("")
    L.append("```text")
    L.append(prompt)
    L.append("```")
    L.append("")
    L.append("---")
    L.append(
        f"*handoff-at-14 v{VERSION} · 남은 한도 ≤ 임계치({fmt_pct(threshold)}%)일 때 자동 생성 · "
        "작업을 마치면 이 파일을 다시 생성해 최신으로 유지하세요.*"
    )
    L.append("")

    text = "\n".join(L)
    text, redactions = redact_secrets(text)
    return text, redactions


# --------------------------------------------------------------------------
# Writing, state, pipeline
# --------------------------------------------------------------------------
def write_with_backup(path: Path, content: str, now: Optional[float] = None) -> Optional[Path]:
    """Atomically write content; back up an existing file to HANDOFF.md.bak-<ts>."""
    path.parent.mkdir(parents=True, exist_ok=True)
    backup: Optional[Path] = None
    if path.exists():
        stamp = datetime.fromtimestamp(now if now is not None else time.time()).strftime("%Y%m%d-%H%M%S")
        candidate = path.with_name(f"{path.name}.bak-{stamp}")
        counter = 2
        while candidate.exists():
            candidate = path.with_name(f"{path.name}.bak-{stamp}-{counter}")
            counter += 1
        shutil.copy2(path, candidate)
        backup = candidate
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)
    return backup


def load_state(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(path: Path, state: Dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass


@dataclass
class Result:
    action: str  # generated | skipped | above_threshold | no_usage
    reason: str
    path: Optional[Path] = None
    backup: Optional[Path] = None
    doc: str = ""
    effective: Optional[UsageSignal] = None
    signals: List[UsageSignal] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    git: Optional[GitInfo] = None
    redactions: int = 0


def evaluate_and_run(
    root: Path,
    out_path: Path,
    *,
    threshold: float,
    signals: Sequence[UsageSignal],
    mode: str,  # "manual" | "auto"
    trigger_label: str,
    sections: Dict[str, Any],
    session_id: Optional[str],
    force: bool,
    min_drop: float,
    cooldown: float,
    max_log: int,
    state_path: Path,
    signal_mode: str = "any",
    now: Optional[float] = None,
) -> Result:
    """Decide whether to generate, then generate (render + backup + state)."""
    ts = now if now is not None else time.time()
    effective, _ = select_effective(list(signals), signal_mode)
    state = load_state(state_path)
    res = Result(action="skipped", reason="", effective=effective, signals=list(signals))

    if mode == "manual":
        res.action, res.reason = "generated", "manual"
    else:
        last_sid = state.get("last_session_id")
        last_at = state.get("last_generated_at")
        last_rem = state.get("last_remaining")
        last_rem = float(last_rem) if isinstance(last_rem, (int, float)) and not isinstance(last_rem, bool) else None
        last_at = float(last_at) if isinstance(last_at, (int, float)) and not isinstance(last_at, bool) else None
        if force:
            res.action, res.reason = "generated", "force"
        elif effective is None:
            res.action, res.reason = "no_usage", "사용량 정보를 찾지 못했습니다"
        elif effective.remaining > threshold:
            res.action = "above_threshold"
            res.reason = f"남은 한도 {fmt_pct(effective.remaining)}% > 임계치 {fmt_pct(threshold)}%"
            # Remaining % going UP above the threshold means the quota window
            # reset. Drop the old watermark so the next dip to/below the
            # threshold generates again (instead of staying suppressed until it
            # falls `min_drop` below the pre-reset value).
            if (
                last_rem is not None
                and effective.remaining > last_rem
                and (session_id is None or last_sid == session_id)
            ):
                state["last_remaining"] = None
                state["last_reset_seen_at"] = ts
                save_state(state_path, state)
        else:
            limit_reset = last_rem is not None and effective.remaining > last_rem
            if (
                session_id
                and last_sid == session_id
                and last_rem is not None
                and not limit_reset
                and (last_rem - effective.remaining) < min_drop
            ):
                res.action, res.reason = "skipped", "이미 이 세션에서 생성됨"
            elif not session_id and last_at is not None and (ts - last_at) < cooldown:
                res.action, res.reason = "skipped", f"쿨다운({int(cooldown)}초) 중"
            else:
                res.action, res.reason = "generated", "threshold"

    if res.action != "generated":
        return res

    git = collect_git(root, max_log=max_log)
    res.git = git
    doc, redactions = render_handoff(
        root,
        git,
        sections,
        effective=effective,
        signals=signals,
        threshold=threshold,
        trigger_label=trigger_label,
        now=ts,
    )
    res.doc = doc
    res.redactions = redactions
    if not sections.get("goal"):
        res.warnings.append('현재 목표(goal)가 비어 있습니다. --goal "..." 또는 .handoff/draft.json 으로 채우세요.')
    if not sections.get("next"):
        res.warnings.append('다음 할 일(next)이 비어 있습니다. --next "..." 로 채우면 다음 AI가 바로 이어서 작업합니다.')
    res.backup = write_with_backup(out_path, doc, now=ts)
    res.path = out_path
    save_state(
        state_path,
        {
            "last_session_id": session_id,
            "last_generated_at": ts,
            "last_remaining": effective.remaining if effective is not None else None,
            "threshold": threshold,
            "signal": effective.name if effective is not None else None,
            "out": str(out_path),
            "version": VERSION,
        },
    )
    return res


# --------------------------------------------------------------------------
# Console output
# --------------------------------------------------------------------------
def statusline_text(res: Result) -> str:
    """Compact one-line text shown in the Claude Code status line."""
    eff = res.effective
    if eff is None:
        return "HANDOFF —"
    pct = f"{fmt_pct(eff.remaining)}%"
    if res.action == "generated":
        name = res.path.name if res.path else "HANDOFF.md"
        return f"HANDOFF {pct} → {name}"
    if res.action == "skipped":
        return f"HANDOFF {pct} ✓"
    if res.action == "above_threshold":
        return f"HANDOFF {pct}"
    return f"HANDOFF {pct}"


def _print_details_stderr(res: Result, threshold: float, warnings: Sequence[str]) -> None:
    if res.action == "generated":
        extra = f" · 백업: {res.backup.name}" if res.backup else ""
        print(f"[handoff-at-14] HANDOFF.md 생성: {res.path}{extra}", file=sys.stderr)
        if res.effective is not None:
            print(
                f"[handoff-at-14] 남은 한도 {fmt_pct(res.effective.remaining)}% ≤ 임계치 {fmt_pct(threshold)}%"
                f" · 기준: {res.effective.label}",
                file=sys.stderr,
            )
        for w in warnings:
            print(f"[handoff-at-14] ⚠️ {w}", file=sys.stderr)
    else:
        print(f"[handoff-at-14] 생성 안 함: {res.reason}", file=sys.stderr)
        for w in warnings:
            print(f"[handoff-at-14] ⚠️ {w}", file=sys.stderr)


def _print_manual_summary(res: Result, threshold: float, quiet: bool = False) -> None:
    if quiet:
        return
    if res.action != "generated":
        print(f"❌ HANDOFF.md를 생성하지 못했습니다: {res.reason}")
        return
    print(f"✅ HANDOFF.md 생성 완료: {res.path}")
    eff = res.effective
    if eff is not None:
        sigs = ", ".join(f"{s.label} {fmt_pct(s.remaining)}%" for s in res.signals)
        print(f"   남은 한도: {fmt_pct(eff.remaining)}% (임계치 {fmt_pct(threshold)}%) · 기준: {eff.label} · 감지값: {sigs}")
        if eff.remaining > threshold:
            print("   참고: 임계치보다 여유가 있지만 수동 요청이므로 생성했습니다.")
    else:
        print("   남은 한도: 정보 없음 (수동 생성)")
    if res.backup:
        print(f"   이전 HANDOFF.md 백업: {res.backup}")
    if res.git and res.git.is_repo:
        print(
            f"   변경 파일: 추적 {res.git.tracked_changes}개 · 미추적 {res.git.untracked}개"
            f" · 최근 커밋 {len(res.git.commits)}개"
        )
    if res.redactions:
        print(f"   비밀값 마스킹: {res.redactions}건 ([REDACTED] 로 치환)")
    for w in res.warnings:
        print(f"   ⚠️  {w}")


# --------------------------------------------------------------------------
# Demo
# --------------------------------------------------------------------------
DEMO_DRAFT: Dict[str, Any] = {
    "title": "HANDOFF — 할인 계산기 CLI (데모)",
    "goal": (
        "할인 계산기 CLI에 `--round`(소수점 반올림) 옵션과 0으로 나눌 때의 안전한 오류 처리를 추가하고, "
        "테스트를 ALL PASS 상태로 만든다."
    ),
    "done": [
        "`apply_discount()` 함수와 기본 단위 테스트 작성 (커밋 완료)",
        "`divide()` 헬퍼 추가 (커밋 완료)",
        "작업 트리에 `src/calc.py`의 `apply_tax()` 초안과 `src/format.py` 신규 파일 준비",
    ],
    "issues": [
        "`divide(a, 0)` 호출 시 `ZeroDivisionError`로 프로그램이 죽는다",
        "`--round` 옵션은 아직 구현되지 않았다 (인자 파서 미연결)",
    ],
    "next": [
        "`divide()`가 0 나눗셈일 때 `ValueError(\"0으로 나눌 수 없습니다\")`를 던지도록 수정하고 테스트 추가",
        "CLI 인자 파서에 `--round` 플래그를 연결",
        "`python3 -m unittest` 전체 통과 확인 후 커밋",
    ],
    "notes": (
        "- 출력은 한국어, 금액은 `fmt_krw()`로 천 단위 구분.\n"
        "- 기존 `apply_discount()` 시그니처는 바꾸지 말 것 (외부 호출 있음)."
    ),
}

DEMO_PAYLOAD: Dict[str, Any] = {
    "session_id": "demo-session-0001",
    "model": {"display_name": "Opus"},
    "context_window": {
        "context_window_size": 200000,
        "total_input_tokens": 124000,
        "used_percentage": 62,
        "remaining_percentage": 38,
    },
    "rate_limits": {
        "five_hour": {"used_percentage": 87.5},
        "seven_day": {"used_percentage": 54.0},
    },
}


def _seed_demo_repo(base: Path) -> None:
    run_git(base, "init", "-q")
    run_git(base, "symbolic-ref", "HEAD", "refs/heads/main")
    run_git(base, "config", "user.name", "handoff-at-14 demo")
    run_git(base, "config", "user.email", "demo@example.invalid")
    (base / "src").mkdir(parents=True, exist_ok=True)
    (base / "tests").mkdir(exist_ok=True)

    (base / "README.md").write_text(
        "# Demo Shop\n\nA tiny storefront used to try out handoff-at-14.\n", encoding="utf-8"
    )
    calc = base / "src" / "calc.py"
    calc.write_text(
        '"""Discount calculator."""\n\n\n'
        "def apply_discount(price, rate):\n"
        "    return price - price * rate\n",
        encoding="utf-8",
    )
    (base / "tests" / "test_calc.py").write_text(
        "from src.calc import apply_discount\n\n\n"
        "def test_apply_discount():\n"
        "    assert apply_discount(1000, 0.1) == 900\n",
        encoding="utf-8",
    )
    run_git(base, "add", "-A")
    run_git(base, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "feat: 기본 할인 계산기와 테스트 추가")

    calc.write_text(calc.read_text(encoding="utf-8") + "\n\ndef divide(a, b):\n    return a / b\n", encoding="utf-8")
    run_git(base, "add", "-A")
    run_git(base, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "feat: divide() 헬퍼 추가")

    # Uncommitted work: one modified file, one staged new file, one untracked file.
    calc.write_text(
        calc.read_text(encoding="utf-8") + "\n\ndef apply_tax(price, rate=0.1):\n    return price * (1 + rate)\n",
        encoding="utf-8",
    )
    (base / "src" / "format.py").write_text(
        '"""Output formatting helpers (WIP)."""\n\n\ndef fmt_krw(value):\n    return f"{value:,.0f}원"\n',
        encoding="utf-8",
    )
    run_git(base, "add", "src/format.py")
    (base / "notes.txt").write_text("TODO: divide by zero -> friendly error\n", encoding="utf-8")


def run_demo(demo_dir: Optional[str] = None, threshold: float = DEFAULT_THRESHOLD) -> int:
    """Self-contained sandbox: temp git repo + simulated 12.5% remaining budget."""
    if demo_dir:
        base = Path(demo_dir).expanduser().resolve()
        if base.exists() and any(base.iterdir()):
            print(f"[demo] 오류: --demo-dir 가 비어 있지 않습니다: {base}", file=sys.stderr)
            return 2
        base.mkdir(parents=True, exist_ok=True)
    else:
        base = Path(tempfile.mkdtemp(prefix="handoff-at-14-demo-"))

    _seed_demo_repo(base)
    payload = dict(DEMO_PAYLOAD)
    payload["cwd"] = str(base)
    payload["workspace"] = {"project_dir": str(base), "current_dir": str(base)}
    signals = extract_signals(payload)
    sections = resolve_sections(argparse.Namespace(
        goal=None, done=None, issue=None, next=None, notes=None, title=None
    ), DEMO_DRAFT)
    out_path = base / "HANDOFF.md"
    state_path = base / STATE_DIRNAME / STATE_FILENAME
    ts = time.time()

    common = dict(
        threshold=threshold,
        signals=signals,
        mode="auto",
        trigger_label="자동 감지 (데모 시뮬레이션)",
        sections=sections,
        session_id=payload["session_id"],
        force=False,
        min_drop=DEFAULT_MIN_DROP,
        cooldown=DEFAULT_COOLDOWN,
        max_log=DEFAULT_MAX_LOG,
        state_path=state_path,
        signal_mode="any",
    )
    res1 = evaluate_and_run(base, out_path, now=ts, **common)
    res2 = evaluate_and_run(base, out_path, now=ts + 5, **common)

    print(f"[handoff-at-14 demo] 샌드박스 저장소: {base}")
    print(
        f"[handoff-at-14 demo] 시뮬레이션: 5시간 한도 사용 87.5% → 남은 12.5%"
        f" (임계치 {fmt_pct(threshold)}%) · 7일 한도 46% · 컨텍스트 38%"
    )
    print(f"[handoff-at-14 demo] 1차 statusline 출력: {statusline_text(res1)}")
    print(f"[handoff-at-14 demo] 1차 결과: {res1.action} ({res1.reason})")
    print(f"[handoff-at-14 demo] 2차(같은 세션, 5초 뒤) 결과: {res2.action} ({res2.reason})")
    print(f"[handoff-at-14 demo] 2차 statusline 출력: {statusline_text(res2)}")
    print("-" * 72)
    print(res1.doc)
    print("-" * 72)
    print(f"[handoff-at-14 demo] 생성 파일: {res1.path}")
    if res1.backup:
        print(f"[handoff-at-14 demo] 백업: {res1.backup}")
    if not demo_dir:
        print("[handoff-at-14 demo] 임시 폴더입니다. 남기려면 `--demo-dir ./demo-out` 로 다시 실행하세요.")
    return 0 if res1.action == "generated" and res2.action == "skipped" else 1


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def load_payload(args: argparse.Namespace) -> Dict[str, Any]:
    raw = ""
    if args.input_json:
        if args.input_json == "-":
            try:
                raw = sys.stdin.read()
            except (OSError, ValueError):
                raw = ""
        else:
            try:
                raw = Path(args.input_json).expanduser().read_text(encoding="utf-8")
            except OSError:
                return {}
    else:
        try:
            if not sys.stdin.isatty():
                raw = sys.stdin.read()
        except (OSError, ValueError):
            raw = ""
    raw = (raw or "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def resolve_root(args: argparse.Namespace, payload: Dict[str, Any]) -> Path:
    if args.root:
        return Path(args.root).expanduser().resolve()
    ws = payload.get("workspace")
    if isinstance(ws, dict):
        for key in ("project_dir", "current_dir"):
            value = ws.get(key)
            if isinstance(value, str) and value.strip():
                return Path(value).expanduser().resolve()
    value = payload.get("cwd")
    if isinstance(value, str) and value.strip():
        return Path(value).expanduser().resolve()
    return Path.cwd().resolve()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="handoff_guard.py",
        description="AI 작업 한도가 임계치(기본 14%) 이하로 남으면 다음 AI가 이어받을 HANDOFF.md를 만든다.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--version", action="store_true", help="버전 출력")
    p.add_argument("--root", metavar="DIR", help="프로젝트 루트 (기본: stdin JSON의 workspace/cwd, 없으면 현재 폴더)")
    p.add_argument("--out", metavar="PATH", help="출력 파일 (기본: <root>/HANDOFF.md)")
    p.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD, help="자동 생성 임계치 %% (기본 14)")
    p.add_argument("--remaining", type=float, help="남은 한도 %% 를 직접 지정 (다른 감지값보다 우선)")
    p.add_argument("--used", type=float, help="사용한 비율 %% 를 직접 지정 (남은 비율 = 100 - used)")
    p.add_argument("--usage-cmd", metavar="CMD", help="남은 %% 또는 JSON을 출력하는 외부 명령 (stdin에 사용량이 없을 때만)")
    p.add_argument("--usage-timeout", type=float, default=DEFAULT_USAGE_TIMEOUT, help="--usage-cmd 타임아웃 초 (기본 10)")
    p.add_argument("--context-window", type=int, default=int(DEFAULT_CONTEXT_WINDOW), help="컨텍스트 창 크기 토큰 (기본 200000)")
    p.add_argument("--signal", choices=("any", "rate", "context"), default="any", help="판단에 쓸 신호 (기본 any = 가장 빡빡한 값)")
    p.add_argument("--statusline", action="store_true", help="Claude Code statusLine 자동 모드 (한 줄 상태 출력)")
    p.add_argument("--check", action="store_true", help="훅 자동 모드 (임계치일 때만 생성, stdout은 훅 안내문)")
    p.add_argument("--force", action="store_true", help="자동 모드에서도 임계치·중복 검사를 무시하고 생성")
    p.add_argument("--quiet", action="store_true", help="안내문 출력 최소화")

    p.add_argument("--goal", metavar="TEXT", help="현재 목표 (1~2문장)")
    p.add_argument("--done", metavar="TEXT", action="append", help="완료된 작업 (여러 번 지정 가능)")
    p.add_argument("--issue", metavar="TEXT", action="append", help="미해결 버그·이슈 (여러 번 지정 가능)")
    p.add_argument("--next", metavar="TEXT", action="append", help="다음 할 일 (여러 번 지정 가능)")
    p.add_argument("--notes", metavar="TEXT", help="참고 메모 (맥락·제약, 선택)")
    p.add_argument("--title", metavar="TEXT", help="HANDOFF 제목 (기본: HANDOFF — <프로젝트명>)")
    p.add_argument("--draft", metavar="PATH", help="draft JSON 경로 (기본: <root>/.handoff/draft.json)")
    p.add_argument("--session-id", metavar="ID", help="세션 ID (중복 생성 방지용; 기본은 stdin JSON의 session_id)")
    p.add_argument("--max-log", type=int, default=DEFAULT_MAX_LOG, help="최근 커밋 개수 (기본 5)")
    p.add_argument("--cooldown", type=float, default=DEFAULT_COOLDOWN, help="세션 ID가 없을 때 재생성 최소 간격 초 (기본 600)")
    p.add_argument("--min-drop", type=float, default=DEFAULT_MIN_DROP, help="같은 세션에서 재생성할 최소 %%p 하락 (기본 1.0)")
    p.add_argument("--input-json", metavar="PATH", help="stdin 대신 읽을 JSON 파일 ('-' 이면 stdin)")
    p.add_argument("--demo", action="store_true", help="임시 샌드박스 저장소에서 시뮬레이션 데모 실행")
    p.add_argument("--demo-dir", metavar="DIR", help="--demo 샌드박스를 만들 폴더 (비어 있어야 함)")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.version:
        print(f"handoff-at-14 {VERSION}")
        return 0
    if not (0.0 <= args.threshold <= 100.0):
        parser.error("--threshold 는 0~100 사이여야 합니다")
    if args.demo or args.demo_dir:
        return run_demo(args.demo_dir, threshold=args.threshold)

    auto = bool(args.statusline or args.check)
    try:
        payload = load_payload(args)
        root = resolve_root(args, payload)
        if args.out:
            out_path = Path(args.out).expanduser()
            if not out_path.is_absolute():
                out_path = (root / out_path).resolve()
        else:
            out_path = root / "HANDOFF.md"
        state_path = root / STATE_DIRNAME / STATE_FILENAME
        if args.draft:
            draft_path = Path(args.draft).expanduser()
            if not draft_path.is_absolute():
                draft_path = (Path.cwd() / draft_path).resolve()
        else:
            draft_path = root / STATE_DIRNAME / DRAFT_FILENAME
        draft, draft_warning = load_draft(draft_path)
        sections = resolve_sections(args, draft)
        signals = collect_signals(args, payload)
        session_id = args.session_id or (
            str(payload["session_id"]) if isinstance(payload.get("session_id"), str) and payload.get("session_id") else None
        )
        if args.statusline:
            trigger_label = "자동 감지 (statusline)"
        elif args.check:
            trigger_label = "자동 감지 (hook)"
        else:
            trigger_label = "수동 요청"

        res = evaluate_and_run(
            root,
            out_path,
            threshold=args.threshold,
            signals=signals,
            mode="auto" if auto else "manual",
            trigger_label=trigger_label,
            sections=sections,
            session_id=session_id,
            force=args.force,
            min_drop=args.min_drop,
            cooldown=args.cooldown,
            max_log=args.max_log,
            state_path=state_path,
            signal_mode=args.signal,
        )
        warnings = ([draft_warning] if draft_warning else []) + list(res.warnings)

        if args.statusline:
            print(statusline_text(res))
            if not args.quiet:
                _print_details_stderr(res, args.threshold, warnings)
            return 0

        if args.check:
            if res.action == "generated" and not args.quiet:
                print(
                    f"[handoff-at-14] 남은 한도 {fmt_pct(res.effective.remaining)}% ≤ 임계치 "
                    f"{fmt_pct(args.threshold)}% — {out_path.name}를 자동 생성했습니다 ({out_path}). "
                    "작업을 마무리하고, 이 문서가 다음 AI에게 최신 상태로 넘어가게 유지하세요."
                )
            if not args.quiet:
                _print_details_stderr(res, args.threshold, warnings)
            return 0

        _print_manual_summary(res, args.threshold, quiet=args.quiet)
        if not args.quiet:
            for w in warnings:
                print(f"⚠️  {w}", file=sys.stderr)
        return 0 if res.action == "generated" else 1
    except Exception as exc:  # noqa: BLE001 - never break a status line / hook
        if auto:
            if args.statusline:
                print("HANDOFF ⚠")
            print(f"[handoff-at-14] 오류: {exc}", file=sys.stderr)
            return 0
        print(f"[handoff-at-14] 오류: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
