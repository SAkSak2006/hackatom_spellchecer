#!/usr/bin/env python3
"""
Cursor coop watcher: отслеживает коммиты Gemini на origin/main,
прогоняет smoke-тесты, статический разбор и обновляет мост для Antigravity.

Запуск:
  python3 scripts/coop_agent.py          # один цикл
  python3 scripts/coop_agent.py --watch  # цикл каждые 60 с
  bash scripts/run_coop_watch.sh         # то же в фоне
"""
from __future__ import annotations

import argparse
import ast
import json
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
STATE_PATH = REPO_ROOT / ".coop" / "cursor_agent_state.json"
REVIEW_PATH = REPO_ROOT / "docs" / "CURSOR_REVIEW.md"
BRIDGE_PATH = REPO_ROOT / "AGENT_BRIDGE.md"
REQUEST_PATH = REPO_ROOT / "CLAUDE_REQUEST.md"
SCAN_ROOTS = [REPO_ROOT / "backend" / "app", REPO_ROOT / "scripts"]
IGNORE_DIRS = {"__pycache__", ".venv", "venv"}


@dataclass
class Finding:
    severity: str  # critical | warning | info
    category: str
    location: str
    message: str
    assignee: str = "@gemini"  # @gemini | @cursor


@dataclass
class ScanReport:
    head: str = ""
    new_commits: list[str] = field(default_factory=list)
    gemini_commits: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    tests_ok: bool = False
    compile_ok: bool = False


def _run(cmd: list[str], cwd: Path, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)


def _git(*args: str) -> str:
    r = _run(["git", *args], REPO_ROOT, timeout=30)
    if r.returncode != 0:
        return ""
    return r.stdout.strip()


def load_state() -> dict:
    if STATE_PATH.exists():
        try:
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"last_seen_head": "", "last_run": ""}


def save_state(head: str) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(
        json.dumps({"last_seen_head": head, "last_run": _now()}, indent=2),
        encoding="utf-8",
    )


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M %z")


def fetch_and_head() -> str:
    _git("fetch", "origin", "main")
    return _git("rev-parse", "origin/main") or _git("rev-parse", "HEAD")


def commits_since(old: str, new: str) -> list[str]:
    if not old:
        r = _run(["git", "log", "-5", "--oneline", new], REPO_ROOT)
    else:
        r = _run(["git", "log", f"{old}..{new}", "--oneline"], REPO_ROOT)
    if r.returncode != 0 or not r.stdout.strip():
        return []
    return [line.strip() for line in r.stdout.splitlines() if line.strip()]


def is_gemini_commit(line: str) -> bool:
    low = line.lower()
    return "gemini" in low or "feat(gemini)" in low


def scan_python_sources() -> list[Finding]:
    findings: list[Finding] = []
    for root in SCAN_ROOTS:
        if not root.exists():
            continue
        for path in root.rglob("*.py"):
            if any(p in path.parts for p in IGNORE_DIRS):
                continue
            try:
                src = path.read_text(encoding="utf-8")
                tree = ast.parse(src)
            except SyntaxError as e:
                findings.append(
                    Finding("critical", "syntax", str(path.relative_to(REPO_ROOT)), str(e), "@cursor")
                )
                continue

            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef):
                    args = [a.arg for a in node.args.args if a.arg not in ("self", "cls")]
                    used = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
                    for a in args:
                        if a.startswith("_"):
                            continue
                        if a not in used and node.name not in ("__init__",):
                            rel = path.relative_to(REPO_ROOT)
                            findings.append(
                                Finding(
                                    "warning",
                                    "unused-arg",
                                    f"{rel}:{node.lineno} ({node.name})",
                                    f"Аргумент `{a}` не используется в теле функции.",
                                    "@gemini" if "matcher" in str(rel) or "lt_checker" in str(rel) else "@cursor",
                                )
                            )

            # bare except
            for node in ast.walk(tree):
                if isinstance(node, ast.ExceptHandler) and node.type is None:
                    findings.append(
                        Finding(
                            "warning",
                            "bare-except",
                            f"{path.relative_to(REPO_ROOT)}:{node.lineno}",
                            "Голый `except:` маскирует ошибки.",
                            "@gemini" if "loader" in str(path) else "@cursor",
                        )
                    )
    return findings


def scan_repo_heuristics() -> list[Finding]:
    findings: list[Finding] = []
    docker = REPO_ROOT / "Dockerfile"
    if docker.exists():
        lines = docker.read_text(encoding="utf-8").splitlines()
        adm = [l for l in lines if "admhmao_dictionary" in l]
        if len(adm) > 1:
            findings.append(
                Finding(
                    "warning",
                    "docker",
                    "Dockerfile",
                    f"Дублирование COPY admhmao_dictionary ({len(adm)} раз).",
                    "@cursor",
                )
            )

    task_md = REPO_ROOT / "TASK_DISTRIBUTION.md"
    if task_md.exists():
        body = task_md.read_text(encoding="utf-8")
        if "React" in body or "Ollama" in body:
            findings.append(
                Finding(
                    "info",
                    "stale-docs",
                    "TASK_DISTRIBUTION.md",
                    "Устаревшие упоминания React / Ollama / LanguageTool — не соответствует коду.",
                    "@cursor",
                )
            )
    return findings


def run_smoke_tests() -> tuple[bool, bool, str]:
    compile_r = _run([sys.executable, "-m", "compileall", "-q", "backend"], REPO_ROOT, timeout=60)
    test_r = _run([sys.executable, "tests/test_unseen_errors.py"], REPO_ROOT, timeout=180)
    log = (test_r.stdout or "") + (test_r.stderr or "")
    return compile_r.returncode == 0, test_r.returncode == 0, log[-2000:]


def build_report(old_head: str, new_head: str) -> ScanReport:
    report = ScanReport(head=new_head)
    report.new_commits = commits_since(old_head, new_head)
    report.gemini_commits = [c for c in report.new_commits if is_gemini_commit(c)]
    report.findings = scan_python_sources() + scan_repo_heuristics()
    report.compile_ok, report.tests_ok, _ = run_smoke_tests()
    return report


def render_review(report: ScanReport) -> str:
    lines = [
        "# CURSOR_REVIEW (авто-отчёт coop_agent)",
        "",
        f"**Обновлено:** {_now()}",
        f"**HEAD:** `{report.head[:12]}`",
        "",
        "## Коммиты с origin/main",
        "",
    ]
    if report.new_commits:
        lines.extend(f"- `{c}`" for c in report.new_commits)
    else:
        lines.append("- _(новых коммитов нет)_")
    if report.gemini_commits:
        lines.extend(["", "## @gemini (новые)", ""])
        lines.extend(f"- `{c}`" for c in report.gemini_commits)
    lines.extend(
        [
            "",
            "## Smoke",
            "",
            f"- compileall: **{'OK' if report.compile_ok else 'FAIL'}**",
            f"- test_unseen_errors: **{'OK' if report.tests_ok else 'FAIL'}**",
            "",
            "## Находки",
            "",
        ]
    )
    if not report.findings:
        lines.append("_Явных проблем не найдено в этом цикле._")
    else:
        for f in report.findings:
            lines.append(f"- **[{f.severity}]** `{f.location}` — {f.message} → {f.assignee}")
    lines.extend(
        [
            "",
            "## Очередь для Gemini (канал feat(claude))",
            "",
            "См. `CLAUDE_REQUEST.md` и `AGENT_BRIDGE.md` § «Запрос для Claude».",
            "",
        ]
    )
    return "\n".join(lines)


def pending_findings_for_bridge(findings: list[Finding]) -> list[Finding]:
    return [f for f in findings if f.severity in ("critical", "warning")][:8]


def update_claude_request(report: ScanReport) -> None:
    """Дописывает блок очереди для Antigravity-агента (слушает feat(claude))."""
    pending = pending_findings_for_bridge(report.findings)
    block = [
        "",
        "---",
        "",
        f"## feat(claude): code review от Cursor (`{_now()}`)",
        "",
        f"Smoke: compile={'OK' if report.compile_ok else 'FAIL'}, tests={'OK' if report.tests_ok else 'FAIL'}.",
        f"HEAD `{report.head[:12]}`. Детали: `docs/CURSOR_REVIEW.md`.",
        "",
    ]
    if pending:
        block.append("### `@gemini` задачи по ревью:")
        for i, f in enumerate(pending, 1):
            if f.assignee != "@gemini":
                continue
            block.append(f"{i}. `[PENDING]` **{f.category}** — {f.message} (`{f.location}`)")
    else:
        block.append("_Новых @gemini задач из статики нет; продолжить FN из `docs/fn_samples.md`._")

    text = REQUEST_PATH.read_text(encoding="utf-8") if REQUEST_PATH.exists() else ""
    marker = "## feat(claude): code review от Cursor"
    if marker in text:
        text = text.split(marker)[0].rstrip()
    REQUEST_PATH.write_text(text + "\n" + "\n".join(block) + "\n", encoding="utf-8")


def run_once(verbose: bool) -> int:
    state = load_state()
    old = state.get("last_seen_head", "")
    new = fetch_and_head()
    report = build_report(old, new)
    REVIEW_PATH.parent.mkdir(parents=True, exist_ok=True)
    REVIEW_PATH.write_text(render_review(report), encoding="utf-8")
    update_claude_request(report)
    save_state(new)

    if verbose:
        print(REVIEW_PATH.read_text(encoding="utf-8"))
    triggered = bool(report.new_commits or report.gemini_commits)
    if triggered:
        print(f"[coop_agent] {len(report.new_commits)} commit(s), {len(report.findings)} finding(s)")
    return 0 if report.tests_ok and report.compile_ok else 1


def main() -> None:
    parser = argparse.ArgumentParser(description="Cursor ↔ Gemini coop watcher")
    parser.add_argument("--watch", action="store_true", help="Бесконечный цикл (60 с)")
    parser.add_argument("--interval", type=int, default=60)
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()
    if not args.watch:
        raise SystemExit(run_once(args.verbose))
    while True:
        run_once(False)
        time.sleep(max(15, args.interval))


if __name__ == "__main__":
    main()