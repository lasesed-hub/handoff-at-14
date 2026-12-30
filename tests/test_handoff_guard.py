# -*- coding: utf-8 -*-
"""Tests for handoff-at-14 (scripts/handoff_guard.py).

Run from the repository root:

    python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "handoff_guard.py"

# Import the script as a module for unit-level checks.
_spec = importlib.util.spec_from_file_location("handoff_guard", SCRIPT)
hg = importlib.util.module_from_spec(_spec)
sys.modules["handoff_guard"] = hg
_spec.loader.exec_module(hg)  # type: ignore[union-attr]


def _git_env() -> dict:
    """Isolated git environment so the developer's global config cannot interfere."""
    env = os.environ.copy()
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_SYSTEM"] = os.devnull
    env["GIT_AUTHOR_NAME"] = env["GIT_COMMITTER_NAME"] = "Test User"
    env["GIT_AUTHOR_EMAIL"] = env["GIT_COMMITTER_EMAIL"] = "test@example.invalid"
    env.pop("HANDOFF_REMAINING", None)
    return env


class BaseCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="handoff-at-14-test-")
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # -- helpers ---------------------------------------------------------
    def git(self, repo: Path, *args: str) -> str:
        proc = subprocess.run(
            ["git", "-C", str(repo), "-c", "commit.gpgsign=false", *args],
            capture_output=True,
            text=True,
            env=_git_env(),
            check=True,
        )
        return proc.stdout

    def new_repo(self, name: str = "proj") -> Path:
        repo = self.tmp / name
        repo.mkdir(parents=True, exist_ok=True)
        self.git(repo, "init", "-q")
        self.git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
        self.git(repo, "config", "user.name", "Test User")
        self.git(repo, "config", "user.email", "test@example.invalid")
        return repo

    def commit(self, repo: Path, message: str) -> None:
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", message)

    def run_cli(self, *args: str, repo: Path = None, stdin_text: str = None, env_extra: dict = None, cwd: Path = None):
        env = _git_env()
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            input=stdin_text if stdin_text is not None else "",
            capture_output=True,
            text=True,
            env=env,
            cwd=str(cwd or repo or self.tmp),
        )

    @staticmethod
    def section(doc: str, heading: str) -> str:
        """Return a '## ...' section, stopping at the next H2 heading outside code fences."""
        out = []
        in_fence = False
        started = False
        for line in doc.splitlines():
            stripped = line.strip()
            if stripped.startswith("```") or stripped.startswith("~~~"):
                in_fence = not in_fence
            if not started:
                if line.startswith(heading):
                    started = True
                    out.append(line)
                continue
            if not in_fence and line.startswith("## "):
                break
            out.append(line)
        return "\n".join(out)


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------
class HelperTests(unittest.TestCase):
    def test_fmt_pct(self) -> None:
        self.assertEqual(hg.fmt_pct(14.0), "14")
        self.assertEqual(hg.fmt_pct(12.5), "12.5")
        self.assertEqual(hg.fmt_pct(0.0), "0")
        self.assertEqual(hg.fmt_pct(100), "100")

    def test_extract_rate_limit_signals(self) -> None:
        payload = {
            "rate_limits": {
                "five_hour": {"used_percentage": 87.5},
                "seven_day": {"used_percentage": 40},
                "spend_limit": {"used_usd": 10, "limit_usd": 100},
            }
        }
        sigs = {s.name: s for s in hg.extract_signals(payload)}
        self.assertAlmostEqual(sigs["rate_limits.five_hour"].remaining, 12.5)
        self.assertAlmostEqual(sigs["rate_limits.seven_day"].remaining, 60.0)
        self.assertNotIn("rate_limits.spend_limit", sigs)  # no used_percentage -> ignored
        self.assertEqual(sigs["rate_limits.five_hour"].category, "rate")

    def test_extract_context_window_variants(self) -> None:
        sigs = hg.extract_signals({"context_window": {"remaining_percentage": 86, "used_percentage": 14}})
        self.assertEqual(len(sigs), 1)
        self.assertAlmostEqual(sigs[0].remaining, 86.0)
        self.assertEqual(sigs[0].category, "context")

        sigs = hg.extract_signals({"context_window": {"remaining_percentage": None, "used_percentage": 30}})
        self.assertAlmostEqual(sigs[0].remaining, 70.0)

        sigs = hg.extract_signals(
            {"context_window": {"context_window_size": 200000, "total_input_tokens": 50000}}
        )
        self.assertAlmostEqual(sigs[0].remaining, 75.0)

        # Nulls everywhere -> no signal at all
        self.assertEqual(hg.extract_signals({"context_window": {"remaining_percentage": None, "used_percentage": None}}), [])
        self.assertEqual(hg.extract_signals({}), [])
        self.assertEqual(hg.extract_signals("not a dict"), [])

    def test_extract_top_level_percentage(self) -> None:
        sigs = hg.extract_signals({"remaining_percentage": 9})
        self.assertEqual(sigs[0].remaining, 9.0)
        sigs = hg.extract_signals({"used_percentage": 95})
        self.assertAlmostEqual(sigs[0].remaining, 5.0)

    def test_estimate_from_transcript(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            transcript = Path(td) / "session.jsonl"
            lines = [
                json.dumps({"type": "user", "message": {"role": "user", "content": "hi"}}),
                json.dumps(
                    {
                        "type": "assistant",
                        "message": {
                            "role": "assistant",
                            "usage": {
                                "input_tokens": 1000,
                                "cache_creation_input_tokens": 9000,
                                "cache_read_input_tokens": 180000,
                            },
                        },
                    }
                ),
                json.dumps({"type": "system", "subtype": "noise"}),
            ]
            transcript.write_text("\n".join(lines) + "\n", encoding="utf-8")
            sig = hg.estimate_from_transcript(str(transcript), 200000)
            self.assertIsNotNone(sig)
            self.assertAlmostEqual(sig.remaining, 5.0)
            self.assertEqual(sig.category, "context")
            self.assertEqual(hg.estimate_from_transcript(str(Path(td) / "missing.jsonl"), 200000), None)
            self.assertEqual(hg.estimate_from_transcript(str(transcript), 0), None)

    def test_extract_signals_uses_transcript_as_hook_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            transcript = Path(td) / "t.jsonl"
            transcript.write_text(
                json.dumps({"message": {"usage": {"input_tokens": 150000, "cache_read_input_tokens": 40000}}}) + "\n",
                encoding="utf-8",
            )
            payload = {"session_id": "abc", "transcript_path": str(transcript), "hook_event_name": "UserPromptSubmit"}
            sigs = hg.extract_signals(payload)
            self.assertEqual(len(sigs), 1)
            self.assertEqual(sigs[0].name, "transcript.usage")
            self.assertAlmostEqual(sigs[0].remaining, 5.0)

            # context_window wins over transcript when both exist
            payload["context_window"] = {"remaining_percentage": 70}
            sigs = hg.extract_signals(payload)
            self.assertEqual([s.name for s in sigs], ["context_window"])

    def test_select_effective_picks_tightest(self) -> None:
        sigs = [
            hg.UsageSignal("rate_limits.five_hour", "5시간 한도", 12.5, "rate"),
            hg.UsageSignal("rate_limits.seven_day", "7일 한도", 46.0, "rate"),
            hg.UsageSignal("context_window", "컨텍스트 창", 38.0, "context"),
        ]
        eff, _ = hg.select_effective(sigs, "any")
        self.assertEqual(eff.name, "rate_limits.five_hour")
        eff, _ = hg.select_effective(sigs, "context")
        self.assertEqual(eff.name, "context_window")
        eff, _ = hg.select_effective(sigs, "rate")
        self.assertEqual(eff.name, "rate_limits.five_hour")
        eff, _ = hg.select_effective([], "any")
        self.assertIsNone(eff)

    def test_signals_from_usage_cmd(self) -> None:
        sigs = hg.signals_from_usage_cmd("echo 12.5", 5, 200000)
        self.assertEqual(len(sigs), 1)
        self.assertAlmostEqual(sigs[0].remaining, 12.5)
        self.assertEqual(sigs[0].category, "rate")

        json_cmd = "echo '{\"rate_limits\":{\"five_hour\":{\"used_percentage\":90}}}'"
        sigs = hg.signals_from_usage_cmd(json_cmd, 5, 200000)
        self.assertAlmostEqual(sigs[0].remaining, 10.0)
        self.assertEqual(sigs[0].category, "rate")
        self.assertTrue(sigs[0].name.startswith("usage_cmd."))

        self.assertEqual(hg.signals_from_usage_cmd("exit 3", 5, 200000), [])
        self.assertEqual(hg.signals_from_usage_cmd("echo nope", 5, 200000), [])

    def test_redact_secrets(self) -> None:
        key = "sk-" + "test1234567890abcdef"
        gh_token = "ghp_" + "A" * 30
        phone = "01" + "0-1234-5678"
        rrn = "900" + "101-1234567"
        text = (
            f"api_key: {key}\n"
            f"token={gh_token}\n"
            f"password=hunter2secret\n"
            f"연락처 {phone}, 주민번호 {rrn}\n"
            f"password: required\n"
            f"token: none\n"
        )
        out, count = hg.redact_secrets(text)
        self.assertGreaterEqual(count, 5)
        for raw in (key, gh_token, "hunter2secret", phone, rrn):
            self.assertNotIn(raw, out)
        self.assertIn("[REDACTED-KEY]", out)
        self.assertIn("[REDACTED-TOKEN]", out)
        self.assertIn("[REDACTED-PHONE]", out)
        self.assertIn("[REDACTED-RRN]", out)
        self.assertIn("password: required", out)  # harmless value kept
        self.assertIn("token: none", out)

        # idempotent on already-redacted text
        out2, count2 = hg.redact_secrets(out)
        self.assertEqual(count2, 0)
        self.assertEqual(out2, out)

    def test_is_artifact_path(self) -> None:
        for path in (
            "HANDOFF.md",
            "HANDOFF.md.bak-20261230-021500",
            "docs/HANDOFF.md",
            ".handoff/state.json",
            ".handoff/draft.json",
            ".handoff/",
            "...handoff/state.json",
        ):
            self.assertTrue(hg.is_artifact_path(path), path)
        for path in ("app.py", "src/handoff.md", "README.md", "HANDOFF.example.md", "docs/notes.md"):
            self.assertFalse(hg.is_artifact_path(path), path)


# ---------------------------------------------------------------------------
# CLI behaviour in a real (temp) git repository
# ---------------------------------------------------------------------------
class CliTests(BaseCase):
    def test_statusline_generates_below_threshold(self) -> None:
        repo = self.new_repo()
        (repo / "app.py").write_text("print('hello')\n", encoding="utf-8")
        self.commit(repo, "feat: initial app")

        payload = {
            "session_id": "s-gen",
            "rate_limits": {"five_hour": {"used_percentage": 90}, "seven_day": {"used_percentage": 20}},
        }
        proc = self.run_cli("--statusline", stdin_text=json.dumps(payload), repo=repo)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("HANDOFF 10% → HANDOFF.md", proc.stdout)
        doc = (repo / "HANDOFF.md").read_text(encoding="utf-8")
        self.assertIn("## 1. 현재 목표", doc)
        self.assertIn("남은 한도 **10%** (임계치 14%)", doc)
        self.assertIn("5시간 한도", doc)
        self.assertTrue((repo / ".handoff" / "state.json").is_file())

    def test_threshold_boundary(self) -> None:
        # exactly 14.0 remaining -> triggers
        repo = self.new_repo("edge-at")
        payload = {"session_id": "e1", "rate_limits": {"five_hour": {"used_percentage": 86}}}
        proc = self.run_cli("--statusline", stdin_text=json.dumps(payload), repo=repo)
        self.assertEqual(proc.returncode, 0)
        self.assertTrue((repo / "HANDOFF.md").is_file())
        self.assertIn("HANDOFF 14% → HANDOFF.md", proc.stdout)

        # 14.01 remaining -> does not trigger
        repo2 = self.new_repo("edge-above")
        payload = {"session_id": "e2", "rate_limits": {"five_hour": {"used_percentage": 85.99}}}
        proc = self.run_cli("--statusline", stdin_text=json.dumps(payload), repo=repo2)
        self.assertEqual(proc.returncode, 0)
        self.assertFalse((repo2 / "HANDOFF.md").exists())
        self.assertNotIn("→", proc.stdout)
        self.assertTrue(proc.stdout.strip().startswith("HANDOFF "))

    def test_threshold_is_configurable(self) -> None:
        repo = self.new_repo()
        payload = {"session_id": "t20", "rate_limits": {"five_hour": {"used_percentage": 75}}}  # 25% left
        proc = self.run_cli("--statusline", "--threshold", "30", stdin_text=json.dumps(payload), repo=repo)
        self.assertIn("HANDOFF 25% → HANDOFF.md", proc.stdout)
        self.assertTrue((repo / "HANDOFF.md").is_file())
        doc = (repo / "HANDOFF.md").read_text(encoding="utf-8")
        self.assertIn("임계치 30%", doc)

    def test_check_mode_above_threshold_does_nothing(self) -> None:
        repo = self.new_repo()
        payload = {"session_id": "s-high", "rate_limits": {"five_hour": {"used_percentage": 50}}}
        proc = self.run_cli("--check", stdin_text=json.dumps(payload), repo=repo)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), "")
        self.assertFalse((repo / "HANDOFF.md").exists())
        self.assertIn("생성 안 함", proc.stderr)

    def test_check_mode_triggers_and_emits_hook_notice(self) -> None:
        repo = self.new_repo()
        payload = {"session_id": "s-low", "rate_limits": {"five_hour": {"used_percentage": 91}}}
        proc = self.run_cli("--check", stdin_text=json.dumps(payload), repo=repo)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("[handoff-at-14]", proc.stdout)
        self.assertTrue((repo / "HANDOFF.md").is_file())

    def test_check_mode_no_usage_does_nothing_without_force(self) -> None:
        repo = self.new_repo()
        proc = self.run_cli("--check", repo=repo)
        self.assertEqual(proc.returncode, 0)
        self.assertFalse((repo / "HANDOFF.md").exists())

        # --force overrides "no usage"
        proc = self.run_cli("--check", "--force", "--goal", "강제 생성 테스트", repo=repo)
        self.assertEqual(proc.returncode, 0)
        self.assertTrue((repo / "HANDOFF.md").exists())
        self.assertIn("강제 생성 테스트", (repo / "HANDOFF.md").read_text(encoding="utf-8"))

    def test_hook_transcript_estimation_triggers_check(self) -> None:
        repo = self.new_repo()
        transcript = self.tmp / "hook.jsonl"
        transcript.write_text(
            json.dumps({"message": {"usage": {"input_tokens": 100000, "cache_read_input_tokens": 90000}}}) + "\n",
            encoding="utf-8",
        )
        payload = {
            "session_id": "s-hook",
            "cwd": str(repo),
            "hook_event_name": "UserPromptSubmit",
            "transcript_path": str(transcript),
        }
        proc = self.run_cli("--check", stdin_text=json.dumps(payload), repo=self.tmp)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((repo / "HANDOFF.md").is_file())
        doc = (repo / "HANDOFF.md").read_text(encoding="utf-8")
        self.assertIn("컨텍스트(트랜스크립트 추정)", doc)
        self.assertIn("남은 한도 **5%**", doc)

    def test_same_session_is_not_regenerated_until_budget_drops(self) -> None:
        repo = self.new_repo()
        payload = {"session_id": "same", "rate_limits": {"five_hour": {"used_percentage": 90}}}
        proc1 = self.run_cli("--statusline", stdin_text=json.dumps(payload), repo=repo)
        self.assertIn("→ HANDOFF.md", proc1.stdout)
        handoff = repo / "HANDOFF.md"
        handoff.write_text(handoff.read_text(encoding="utf-8") + "\n<!-- marker -->\n", encoding="utf-8")

        # same session, same remaining -> skipped, marker survives
        proc2 = self.run_cli("--statusline", stdin_text=json.dumps(payload), repo=repo)
        self.assertIn("HANDOFF 10% ✓", proc2.stdout)
        self.assertIn("<!-- marker -->", handoff.read_text(encoding="utf-8"))

        # same session, remaining dropped by 1.0 -> regenerated
        payload_drop = {"session_id": "same", "rate_limits": {"five_hour": {"used_percentage": 91}}}
        proc3 = self.run_cli("--statusline", stdin_text=json.dumps(payload_drop), repo=repo)
        self.assertIn("HANDOFF 9% → HANDOFF.md", proc3.stdout)
        self.assertNotIn("<!-- marker -->", handoff.read_text(encoding="utf-8"))

        # stable again -> skipped
        proc4 = self.run_cli("--statusline", stdin_text=json.dumps(payload_drop), repo=repo)
        self.assertIn("HANDOFF 9% ✓", proc4.stdout)

        # a new session triggers again
        payload_new = {"session_id": "next-session", "rate_limits": {"five_hour": {"used_percentage": 91}}}
        proc5 = self.run_cli("--statusline", stdin_text=json.dumps(payload_new), repo=repo)
        self.assertIn("HANDOFF 9% → HANDOFF.md", proc5.stdout)

    def test_min_drop_controls_regeneration(self) -> None:
        repo = self.new_repo()
        payload = {"session_id": "md", "rate_limits": {"five_hour": {"used_percentage": 90}}}
        self.run_cli("--statusline", "--min-drop", "5", stdin_text=json.dumps(payload), repo=repo)
        payload2 = {"session_id": "md", "rate_limits": {"five_hour": {"used_percentage": 93}}}  # drop 3 < 5
        proc = self.run_cli("--statusline", "--min-drop", "5", stdin_text=json.dumps(payload2), repo=repo)
        self.assertIn("✓", proc.stdout)

    def test_same_session_regenerates_after_quota_window_reset(self) -> None:
        # 4-A: 5% -> generated; the 5h window resets (100% left -> above threshold);
        # the same session dips to 14% again and must regenerate right there.
        repo = self.new_repo()
        p_low = {"session_id": "reset", "rate_limits": {"five_hour": {"used_percentage": 95}}}
        proc = self.run_cli("--statusline", stdin_text=json.dumps(p_low), repo=repo)
        self.assertIn("HANDOFF 5% → HANDOFF.md", proc.stdout)

        p_full = {"session_id": "reset", "rate_limits": {"five_hour": {"used_percentage": 0}}}
        proc = self.run_cli("--statusline", stdin_text=json.dumps(p_full), repo=repo)
        self.assertNotIn("→", proc.stdout)
        self.assertIn("HANDOFF 100%", proc.stdout)

        handoff = repo / "HANDOFF.md"
        handoff.write_text(handoff.read_text(encoding="utf-8") + "\n<!-- marker -->\n", encoding="utf-8")
        p_again = {"session_id": "reset", "rate_limits": {"five_hour": {"used_percentage": 86}}}
        proc = self.run_cli("--statusline", stdin_text=json.dumps(p_again), repo=repo)
        self.assertIn("HANDOFF 14% → HANDOFF.md", proc.stdout)
        self.assertNotIn("<!-- marker -->", handoff.read_text(encoding="utf-8"))

        # and the normal suppression resumes after that regeneration
        proc = self.run_cli("--statusline", stdin_text=json.dumps(p_again), repo=repo)
        self.assertIn("✓", proc.stdout)

    def test_same_session_regenerates_when_remaining_rises_below_threshold(self) -> None:
        repo = self.new_repo()
        p1 = {"session_id": "rise", "rate_limits": {"five_hour": {"used_percentage": 95}}}  # 5%
        proc = self.run_cli("--statusline", stdin_text=json.dumps(p1), repo=repo)
        self.assertIn("HANDOFF 5% → HANDOFF.md", proc.stdout)
        # remaining rose to 12% (window reset) without ever being above threshold
        p2 = {"session_id": "rise", "rate_limits": {"five_hour": {"used_percentage": 88}}}
        proc = self.run_cli("--statusline", stdin_text=json.dumps(p2), repo=repo)
        self.assertIn("HANDOFF 12% → HANDOFF.md", proc.stdout)

    def test_rising_remaining_without_reset_does_not_bypass_min_drop(self) -> None:
        repo = self.new_repo()
        p1 = {"session_id": "stay", "rate_limits": {"five_hour": {"used_percentage": 90}}}  # 10%
        proc = self.run_cli("--statusline", "--min-drop", "5", stdin_text=json.dumps(p1), repo=repo)
        self.assertIn("HANDOFF 10% → HANDOFF.md", proc.stdout)
        # remaining goes UP (e.g. a stale/oscillating reading): this is a reset
        # signal, so it is NOT skipped by the min-drop rule.
        p2 = {"session_id": "stay", "rate_limits": {"five_hour": {"used_percentage": 89}}}  # 11%
        proc = self.run_cli("--statusline", "--min-drop", "5", stdin_text=json.dumps(p2), repo=repo)
        self.assertIn("HANDOFF 11% → HANDOFF.md", proc.stdout)

    def test_force_regenerates_in_auto_mode(self) -> None:
        repo = self.new_repo()
        payload = {"session_id": "f1", "rate_limits": {"five_hour": {"used_percentage": 90}}}
        self.run_cli("--statusline", stdin_text=json.dumps(payload), repo=repo)
        handoff = repo / "HANDOFF.md"
        handoff.write_text(handoff.read_text(encoding="utf-8") + "\n<!-- marker -->\n", encoding="utf-8")
        proc = self.run_cli("--statusline", "--force", "--goal", "다시 만든 목표", stdin_text=json.dumps(payload), repo=repo)
        self.assertIn("→ HANDOFF.md", proc.stdout)
        text = handoff.read_text(encoding="utf-8")
        self.assertNotIn("<!-- marker -->", text)
        self.assertIn("다시 만든 목표", text)

    def test_cooldown_when_no_session_id(self) -> None:
        repo = self.new_repo()
        payload = {"rate_limits": {"five_hour": {"used_percentage": 90}}}  # no session_id
        proc1 = self.run_cli("--statusline", stdin_text=json.dumps(payload), repo=repo)
        self.assertIn("→ HANDOFF.md", proc1.stdout)
        proc2 = self.run_cli("--statusline", stdin_text=json.dumps(payload), repo=repo)
        self.assertIn("✓", proc2.stdout)

    def test_existing_handoff_is_backed_up(self) -> None:
        repo = self.new_repo()
        (repo / "HANDOFF.md").write_text("OLD CONTENT\n", encoding="utf-8")
        payload = {"session_id": "bk", "rate_limits": {"five_hour": {"used_percentage": 90}}}
        proc = self.run_cli("--statusline", stdin_text=json.dumps(payload), repo=repo)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        backups = sorted(repo.glob("HANDOFF.md.bak-*"))
        self.assertEqual(len(backups), 1, backups)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "OLD CONTENT\n")
        self.assertNotIn("OLD CONTENT", (repo / "HANDOFF.md").read_text(encoding="utf-8"))

        # a second generation makes a second, differently named backup
        self.run_cli("--statusline", "--force", stdin_text=json.dumps(payload), repo=repo)
        backups = sorted(repo.glob("HANDOFF.md.bak-*"))
        self.assertEqual(len(backups), 2, backups)

    def test_manual_mode_with_flags(self) -> None:
        repo = self.new_repo()
        (repo / "app.py").write_text("v1\n", encoding="utf-8")
        self.commit(repo, "feat: add app")
        (repo / "app.py").write_text("v2\n", encoding="utf-8")

        proc = self.run_cli(
            "--goal", "로그인 버그를 고친다",
            "--done", "원인 재현 완료",
            "--done", "테스트 작성",
            "--issue", "쿠키 만료 시 500 오류",
            "--next", "만료 처리 수정",
            "--next", "회귀 테스트 추가",
            "--notes", "세션 저장은 파일 기반 유지",
            repo=repo,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("✅ HANDOFF.md 생성 완료", proc.stdout)
        doc = (repo / "HANDOFF.md").read_text(encoding="utf-8")

        goal = self.section(doc, "## 1. 현재 목표")
        self.assertIn("로그인 버그를 고친다", goal)
        done = self.section(doc, "## 2. 완료된 작업")
        self.assertIn("- 원인 재현 완료", done)
        self.assertIn("- 테스트 작성", done)
        changes = self.section(doc, "## 3. 변경된 파일")
        self.assertIn("feat: add app", changes)
        self.assertIn("M app.py", changes)
        self.assertIn("app.py", changes)
        issues = self.section(doc, "## 4. 미해결 버그")
        self.assertIn("쿠키 만료 시 500 오류", issues)
        nxt = self.section(doc, "## 5. 다음 할 일")
        self.assertIn("1. 만료 처리 수정", nxt)
        self.assertIn("2. 회귀 테스트 추가", nxt)
        notes = self.section(doc, "## 6. 참고 메모")
        self.assertIn("세션 저장은 파일 기반 유지", notes)
        cmd = self.section(doc, "## 7. 다음 AI에게")
        self.assertIn("```text", cmd)
        self.assertIn("로그인 버그를 고친다", cmd)
        self.assertIn("만료 처리 수정", cmd)
        self.assertIn(str(repo), cmd)
        self.assertIn("브랜치: main", cmd)

    def test_missing_goal_and_next_warn_and_leave_placeholders(self) -> None:
        repo = self.new_repo()
        proc = self.run_cli(repo=repo)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        doc = (repo / "HANDOFF.md").read_text(encoding="utf-8")
        self.assertIn("현재 목표가 기록되지 않았습니다", doc)
        self.assertIn("아직 정리되지 않음", doc)
        self.assertIn("현재 목표(goal)가 비어 있습니다", proc.stdout)
        self.assertIn("다음 할 일(next)이 비어 있습니다", proc.stdout)

    def test_draft_json_and_cli_override(self) -> None:
        repo = self.new_repo()
        draft_dir = repo / ".handoff"
        draft_dir.mkdir()
        (draft_dir / "draft.json").write_text(
            json.dumps(
                {
                    "title": "HANDOFF — 드래프트 제목",
                    "goal": "드래프트 목표",
                    "done": ["드래프트 완료 1"],
                    "issues": ["드래프트 이슈"],
                    "next": ["드래프트 다음 1"],
                    "notes": "드래프트 메모",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        proc = self.run_cli("--goal", "CLI가 이긴 목표", repo=repo)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        doc = (repo / "HANDOFF.md").read_text(encoding="utf-8")
        self.assertIn("# 🤝 HANDOFF — 드래프트 제목", doc)
        self.assertIn("CLI가 이긴 목표", doc)
        self.assertNotIn("드래프트 목표", doc)
        self.assertIn("드래프트 완료 1", doc)
        self.assertIn("드래프트 이슈", doc)
        self.assertIn("드래프트 다음 1", doc)
        self.assertIn("드래프트 메모", doc)

    def test_custom_draft_path(self) -> None:
        repo = self.new_repo()
        custom = self.tmp / "my-draft.json"
        custom.write_text(json.dumps({"goal": "커스텀 드래프트 목표"}), encoding="utf-8")
        proc = self.run_cli("--draft", str(custom), repo=repo)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("커스텀 드래프트 목표", (repo / "HANDOFF.md").read_text(encoding="utf-8"))

        bad = self.tmp / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        proc = self.run_cli("--draft", str(bad), "--goal", "그래도 생성", repo=repo)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("draft 파일을 읽지 못했습니다", proc.stderr)

    def test_git_status_diff_commits_and_artifact_filter(self) -> None:
        repo = self.new_repo()
        (repo / "README.md").write_text("# demo\n", encoding="utf-8")
        self.commit(repo, "feat: first commit")
        (repo / "lib.py").write_text("x = 1\n", encoding="utf-8")
        self.commit(repo, "feat: add lib")
        (repo / "README.md").write_text("# demo v2\n", encoding="utf-8")
        (repo / "new_file.py").write_text("print(1)\n", encoding="utf-8")
        self.git(repo, "add", "new_file.py")
        (repo / "scratch.txt").write_text("todo\n", encoding="utf-8")
        (repo / "HANDOFF.md").write_text("stale handoff\n", encoding="utf-8")

        proc = self.run_cli("--goal", "필터 확인", repo=repo)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        doc = (repo / "HANDOFF.md").read_text(encoding="utf-8")

        status_section = doc.split("### git status", 1)[1].split("### diff --stat", 1)[0]
        status_block = status_section.split("```text", 1)[1].split("```", 1)[0]
        diff_section = doc.split("### diff --stat", 1)[1].split("### 최근 커밋", 1)[0]
        diff_block = diff_section.split("```text", 1)[1].split("```", 1)[0]
        self.assertIn("M README.md", status_block)
        self.assertIn("A  new_file.py", status_block)
        self.assertIn("?? scratch.txt", status_block)
        self.assertNotIn("HANDOFF", status_block)
        self.assertNotIn(".handoff", status_block)
        self.assertIn("README.md", diff_block)
        self.assertNotIn("HANDOFF", diff_block)
        self.assertIn("제외", status_section)

        commits_block = doc.split("### 최근 커밋", 1)[1].split("## 4.", 1)[0]
        self.assertIn("feat: add lib", commits_block)
        self.assertIn("feat: first commit", commits_block)
        self.assertIn("마지막 커밋:", doc)

    def test_repo_without_commits(self) -> None:
        repo = self.new_repo()
        (repo / "draft.txt").write_text("wip\n", encoding="utf-8")
        proc = self.run_cli("--goal", "커밋 없는 저장소", repo=repo)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        doc = (repo / "HANDOFF.md").read_text(encoding="utf-8")
        self.assertIn("?? draft.txt", doc)
        self.assertIn("아직 커밋 없음", doc)
        self.assertIn("(아직 커밋 없음)", doc)

    def test_plain_directory_not_a_git_repo(self) -> None:
        plain = self.tmp / "plain"
        plain.mkdir()
        proc = self.run_cli("--root", str(plain), "--goal", "git 없어도 생성", repo=plain)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        doc = (plain / "HANDOFF.md").read_text(encoding="utf-8")
        self.assertIn("git 저장소 아님", doc)
        self.assertIn("git 저장소가 아니어서", doc)
        self.assertIn("git 없어도 생성", doc)

    def test_custom_out_path_creates_parent(self) -> None:
        repo = self.new_repo()
        proc = self.run_cli("--out", "docs/HANDOFF.md", "--goal", "출력 경로", repo=repo)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((repo / "docs" / "HANDOFF.md").is_file())
        self.assertFalse((repo / "HANDOFF.md").exists())

    def test_redaction_end_to_end(self) -> None:
        repo = self.new_repo()
        key = "sk-" + "test1234567890abcdef"
        proc = self.run_cli(
            "--goal", f"API 키 {key} 설정하고 password=hunter2secret 지우기",
            "--next", "키를 환경변수로 옮기기",
            repo=repo,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        doc = (repo / "HANDOFF.md").read_text(encoding="utf-8")
        self.assertNotIn(key, doc)
        self.assertNotIn("hunter2secret", doc)
        self.assertIn("[REDACTED", doc)
        self.assertIn("비밀값 마스킹", proc.stdout)

    def test_remaining_and_used_flags_override_stdin(self) -> None:
        repo = self.new_repo()
        high = {"session_id": "ov", "rate_limits": {"five_hour": {"used_percentage": 20}}}
        proc = self.run_cli("--statusline", "--remaining", "5", stdin_text=json.dumps(high), repo=repo)
        self.assertIn("HANDOFF 5% → HANDOFF.md", proc.stdout)
        doc = (repo / "HANDOFF.md").read_text(encoding="utf-8")
        self.assertIn("CLI --remaining", doc)

        repo2 = self.new_repo("proj2")
        proc = self.run_cli("--statusline", "--used", "95", stdin_text=json.dumps(high), repo=repo2)
        self.assertIn("HANDOFF 5% → HANDOFF.md", proc.stdout)
        self.assertIn("CLI --used", (repo2 / "HANDOFF.md").read_text(encoding="utf-8"))

    def test_env_remaining_and_usage_cmd(self) -> None:
        repo = self.new_repo()
        proc = self.run_cli(
            "--statusline", repo=repo, env_extra={"HANDOFF_REMAINING": "9"}
        )
        self.assertIn("HANDOFF 9% → HANDOFF.md", proc.stdout)
        self.assertIn("HANDOFF_REMAINING", (repo / "HANDOFF.md").read_text(encoding="utf-8"))

        repo2 = self.new_repo("proj2")
        proc = self.run_cli("--statusline", "--usage-cmd", "echo 7", repo=repo2)
        self.assertIn("HANDOFF 7% → HANDOFF.md", proc.stdout)
        self.assertIn("사용자 명령", (repo2 / "HANDOFF.md").read_text(encoding="utf-8"))

    def test_input_json_file(self) -> None:
        repo = self.new_repo()
        payload_file = self.tmp / "payload.json"
        payload_file.write_text(
            json.dumps({"session_id": "fj", "rate_limits": {"five_hour": {"used_percentage": 92}}}),
            encoding="utf-8",
        )
        proc = self.run_cli("--check", "--input-json", str(payload_file), repo=repo)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((repo / "HANDOFF.md").is_file())

    def test_root_resolved_from_stdin_workspace(self) -> None:
        repo = self.new_repo("from-payload")
        payload = {
            "session_id": "cwd1",
            "workspace": {"project_dir": str(repo), "current_dir": str(repo)},
            "rate_limits": {"five_hour": {"used_percentage": 90}},
        }
        proc = self.run_cli("--statusline", stdin_text=json.dumps(payload), cwd=self.tmp)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((repo / "HANDOFF.md").is_file())

    def test_version_and_help(self) -> None:
        proc = self.run_cli("--version")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), f"handoff-at-14 {hg.VERSION}")
        proc = self.run_cli("--help")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("--threshold", proc.stdout)
        self.assertIn("--statusline", proc.stdout)


# ---------------------------------------------------------------------------
# Demo mode + shipped files
# ---------------------------------------------------------------------------
class DemoAndPackagingTests(BaseCase):
    def test_demo_mode_temp_dir(self) -> None:
        proc = self.run_cli("--demo")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("1차 statusline 출력: HANDOFF 12.5% → HANDOFF.md", proc.stdout)
        self.assertIn("1차 결과: generated", proc.stdout)
        self.assertIn("2차(같은 세션, 5초 뒤) 결과: skipped", proc.stdout)
        self.assertIn("2차 statusline 출력: HANDOFF 12.5% ✓", proc.stdout)
        self.assertIn("## 1. 현재 목표", proc.stdout)
        self.assertIn("할인 계산기 CLI", proc.stdout)
        self.assertIn("M src/calc.py", proc.stdout)
        self.assertIn("A  src/format.py", proc.stdout)
        self.assertIn("?? notes.txt", proc.stdout)
        # clean up the temp sandbox the demo created
        for line in proc.stdout.splitlines():
            if line.startswith("[handoff-at-14 demo] 샌드박스 저장소: "):
                sandbox = line.split(": ", 1)[1].strip()
                if sandbox.startswith(tempfile.gettempdir()):
                    shutil.rmtree(sandbox, ignore_errors=True)
                break

    def test_demo_dir_option(self) -> None:
        demo_dir = self.tmp / "demo-out"
        proc = self.run_cli("--demo", "--demo-dir", str(demo_dir))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((demo_dir / "HANDOFF.md").is_file())
        self.assertTrue((demo_dir / ".handoff" / "state.json").is_file())
        doc = (demo_dir / "HANDOFF.md").read_text(encoding="utf-8")
        self.assertIn("자동 감지 (데모 시뮬레이션)", doc)

        # refuses to overwrite a non-empty directory
        proc2 = self.run_cli("--demo", "--demo-dir", str(demo_dir))
        self.assertEqual(proc2.returncode, 2)
        self.assertIn("비어 있지 않습니다", proc2.stderr)

    def test_skill_md_frontmatter(self) -> None:
        text = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\n"))
        front = text.split("---\n", 2)[1]
        self.assertIn("name: handoff-at-14", front)
        self.assertIn("license: MIT", front)
        self.assertIn("allowed-tools:", front)
        self.assertIn("${CLAUDE_SKILL_DIR}/scripts/handoff_guard.py", front)
        desc_line = next(l for l in front.splitlines() if l.startswith("description:"))
        desc = desc_line.split("description:", 1)[1].strip()
        self.assertGreater(len(desc), 50)
        self.assertLessEqual(len(desc), 1024)
        self.assertEqual(ROOT.name, "handoff-at-14")

        body = text.split("---\n", 2)[2]
        self.assertIn("draft.json", body)
        self.assertIn("--force", body)
        self.assertIn("HANDOFF.md", body)
        self.assertIn("CLAUDE_SESSION_ID", body)

    def test_settings_example_json(self) -> None:
        data = json.loads((ROOT / "hooks" / "settings.example.json").read_text(encoding="utf-8"))
        self.assertEqual(data["statusLine"]["type"], "command")
        self.assertIn("handoff_guard.py --statusline", data["statusLine"]["command"])
        hook = data["hooks"]["UserPromptSubmit"][0]["hooks"][0]
        self.assertEqual(hook["type"], "command")
        self.assertIn("handoff_guard.py --check", hook["command"])
        self.assertIn("timeout", hook)

    def test_example_handoff_exists(self) -> None:
        text = (ROOT / "examples" / "HANDOFF.example.md").read_text(encoding="utf-8")
        for needle in ("## 1. 현재 목표", "## 3. 변경된 파일", "## 5. 다음 할 일", "복붙할 첫 명령어", "```text"):
            self.assertIn(needle, text)

    def test_readme_bilingual_and_license(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for needle in ("한국어", "English", "MIT", "handoff_guard.py", "--statusline", "14", "python3 -m unittest"):
            self.assertIn(needle, readme)
        self.assertIn("MIT License", (ROOT / "LICENSE").read_text(encoding="utf-8"))
        self.assertIn("__pycache__", (ROOT / ".gitignore").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
