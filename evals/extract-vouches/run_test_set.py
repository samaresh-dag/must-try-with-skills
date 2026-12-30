"""Run /extract-vouches 3 times over a labelled test set, ready for `musttry score`.

    uv run python evals/extract-vouches/run_test_set.py <test set folder> <output folder>

Every note gets a fresh Claude Code session in its own temporary folder, holding only the
skill and that note. The session can't read the home folder, so it can't see the labels.
Answers already in the output folder are kept, so an interrupted run can be continued.
This uses the owner's Claude plan: one session per note per run.
"""

import json
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from musttry.score import RUNS

SKILL = Path(__file__).parents[2] / ".claude" / "skills" / "extract-vouches" / "SKILL.md"
AT_ONCE = 6
TIMEOUT_SECONDS = 600


def extract(note: Path, answer: Path) -> str | None:
    """Have one session read one note. Returns what went wrong, if anything did."""
    with tempfile.TemporaryDirectory(prefix="extract-") as temporary:
        folder = Path(temporary)
        skill = folder / ".claude" / "skills" / "extract-vouches"
        skill.mkdir(parents=True)
        shutil.copy(SKILL, skill)
        (folder / "cleaned").mkdir()
        (folder / "answers").mkdir()
        shutil.copy(note, folder / "cleaned")
        command = [
            "claude", "-p", f"/extract-vouches cleaned/{note.name}",
            "--tools", "Read,Write,Edit,Grep,Glob",
            "--disallowedTools", f"Read(/{Path.home()}/**)",
            "--permission-mode", "acceptEdits",
            "--setting-sources", "project",
            "--strict-mcp-config",
            "--no-session-persistence",
            "--output-format", "json",
        ]  # fmt: skip
        try:
            done = subprocess.run(
                command,
                cwd=folder,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=TIMEOUT_SECONDS,
            )
            report = json.loads(done.stdout)
        except subprocess.TimeoutExpired:
            return "took too long"
        except json.JSONDecodeError:
            return "gave no report"
        written = folder / "answers" / answer.name
        if report.get("is_error") or not written.exists():
            return "wrote no answer"
        # The skill asks for a model but can't be sure of it (D66). The report knows.
        usage = report["modelUsage"]
        model = max(usage, key=lambda name: usage[name]["outputTokens"])
        if f'"{model}@' not in written.read_text(encoding="utf-8"):
            return f"was answered by {model}, which isn't the version in the answer"
        answer.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(written, answer)
    return None


def main() -> int:
    test_set, output = map(Path, sys.argv[1:])
    notes = sorted((test_set / "notes").glob("*.txt"))
    if not notes:
        print("the test set has no notes; is the folder right?", file=sys.stderr)
        return 1
    jobs = [
        (note, output / f"run-{run}" / f"{note.stem}.json")
        for run in range(1, RUNS + 1)
        for note in notes
    ]
    waiting = [(note, answer) for note, answer in jobs if not answer.exists()]
    print(f"{len(jobs) - len(waiting)} answers already there, {len(waiting)} to go")
    failed = 0
    with ThreadPoolExecutor(AT_ONCE) as pool:
        for (_, answer), problem in zip(
            waiting, pool.map(lambda job: extract(*job), waiting), strict=True
        ):
            failed += problem is not None
            where = f"{answer.parent.name}/{answer.stem[:8]}"
            print(f"{where}: {problem or 'done'}", flush=True)
    print(f"{failed} failed. Run this again to retry them." if failed else "All answers are in.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
