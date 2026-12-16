"""Score agent answers against reference verdicts and write a report.
This is the only module that reads the answer columns.
"""
import csv
import json
import statistics
from pathlib import Path

from . import config


def problem_category(problem):
    """Map a detailed problem name to extra, missing or wrong_year."""
    text = str(problem or "")
    if text.startswith("missing"):
        return "missing"
    return text


def read_csv_rows(path):
    """Read a CSV file into a list of dictionaries."""
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def load_reference_verdicts():
    """Load correct verdicts for real cases from the reference file."""
    rows = read_csv_rows(config.DATA_DIR / "reference_verdicts.csv")
    return {str(row.get("case_id") or ""): row for row in rows}


def load_trap_verdicts():
    """Load correct verdicts for trap cases from the trap file."""
    rows = read_csv_rows(config.DATA_DIR / "trap_cases.csv")
    return {str(row.get("case_id") or ""): row for row in rows}


def load_practice_verdicts():
    """Load correct verdicts for practice cases from the practice file."""
    rows = read_csv_rows(config.DATA_DIR / "practice_cases.csv")
    return {str(row.get("case_id") or ""): row for row in rows}


def load_agent_rows(path):
    """Load agent answer rows from the answers CSV."""
    if not Path(path).exists():
        return []
    return read_csv_rows(path)


def attach_correct_verdicts(answer_rows, mode):
    """Join agent answers with their correct verdicts and problem category."""
    if mode == "practice":
        references = {"practice": load_practice_verdicts()}
    else:
        references = {
            "real": load_reference_verdicts(),
            "trap": load_trap_verdicts(),
        }
    joined = []
    for row in answer_rows:
        source = row.get("source") or ""
        source_id = str(row.get("source_case_id") or "")
        reference = references.get(source, {}).get(source_id)
        if not reference:
            continue
        if source == "real":
            correct = reference.get("my_verdict") or ""
            problem = reference.get("problem") or row.get("problem") or ""
        else:
            correct = reference.get("correct_verdict") or ""
            problem = reference.get("problem") or row.get("problem") or ""
        item = dict(row)
        item["correct"] = correct
        item["group_problem"] = problem_category(problem)
        joined.append(item)
    return joined


def verdict_counts(rows):
    """Count right, wrong and unsure answers in a row set."""
    counts = {"right": 0, "wrong": 0, "unsure": 0}
    for row in rows:
        verdict = row.get("verdict") or ""
        correct = row.get("correct") or ""
        if verdict == correct:
            counts["right"] += 1
        elif verdict == "unsure":
            counts["unsure"] += 1
        else:
            counts["wrong"] += 1
    return counts


def most_common(values):
    """Return the most common string, breaking ties alphabetically."""
    if not values:
        return ""
    counts = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[0][0]


def simple_counts(rows, basis=None):
    """Count one most-common answer per problem from basis rows, scored on rows."""
    source_rows = rows if basis is None else basis
    by_problem = {}
    for row in source_rows:
        by_problem.setdefault(row.get("group_problem") or "", []).append(row.get("correct") or "")
    majority = {problem: most_common(values) for problem, values in by_problem.items()}
    right = 0
    for row in rows:
        problem = row.get("group_problem") or ""
        if majority.get(problem) == (row.get("correct") or ""):
            right += 1
    return {"right": right, "not_right": len(rows) - right}


def metric_row(label, rows, basis=None):
    """Build one metric row for label and rows, using basis for the simple baseline."""
    counts = verdict_counts(rows)
    baseline = simple_counts(rows, basis)
    return {
        "label": label,
        "n": len(rows),
        "right": counts["right"],
        "wrong": counts["wrong"],
        "unsure": counts["unsure"],
        "simple_right": baseline["right"],
        "simple_not_right": baseline["not_right"],
    }


def report_groups(mode, rows):
    """Build summary metric rows for mode and rows using all rows as baseline basis."""
    metrics = [metric_row("All cases", rows, rows)]
    if mode == "practice":
        metrics.append(metric_row("Practice cases", [r for r in rows if r.get("source") == "practice"], rows))
    else:
        metrics.append(metric_row("Real cases", [r for r in rows if r.get("source") == "real"], rows))
        metrics.append(metric_row("Trap cases", [r for r in rows if r.get("source") == "trap"], rows))
    for problem in ("extra", "missing", "wrong_year"):
        subset = [r for r in rows if r.get("group_problem") == problem]
        if subset:
            metrics.append(metric_row(problem, subset, rows))
    return metrics


def format_metrics(metrics):
    """Format summary metrics as a markdown table."""
    lines = [
        "| Group | N | Right | Wrong | Unsure (human) | Simple right | Simple not right |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for item in metrics:
        lines.append(
            f"| {item['label']} | {item['n']} | {item['right']} | {item['wrong']} | "
            f"{item['unsure']} | {item['simple_right']} | {item['simple_not_right']} |"
        )
    return "\n".join(lines)


def format_wrong_table(rows):
    """Format a table of answers that were wrong and not passed on."""
    wrong_rows = [
        row
        for row in rows
        if (row.get("verdict") or "") != (row.get("correct") or "")
        and (row.get("verdict") or "") != "unsure"
    ]
    lines = [
        "| Title | Agent answer | Correct answer | Agent reason |",
        "|---|---|---|---|",
    ]
    for row in wrong_rows:
        title = str(row.get("title") or "").replace("|", "\\|").replace("\n", " ")
        reason = str(row.get("reason") or "").replace("|", "\\|").replace("\n", " ")
        lines.append(
            f"| {title} | {row.get('verdict') or ''} | {row.get('correct') or ''} | {reason} |"
        )
    if len(lines) == 2:
        lines.append("| none | | | |")
    return "\n".join(lines)


def timing_summary(rows):
    """Return total, mean, median, minimum and maximum time per case."""
    times = []
    for row in rows:
        try:
            times.append(float(row.get("elapsed_seconds") or 0))
        except ValueError:
            times.append(0.0)
    if not times:
        return {"total": 0.0, "mean": 0.0, "median": 0.0, "min": 0.0, "max": 0.0}
    return {
        "total": sum(times),
        "mean": sum(times) / len(times),
        "median": statistics.median(times),
        "min": min(times),
        "max": max(times),
    }


def build_report(mode, rows):
    """Build the full markdown report for scored rows."""
    metrics = report_groups(mode, rows)
    all_metrics = metrics[0]
    counts = verdict_counts(rows)
    not_unsure = len(rows) - counts["unsure"]
    evidence_stopped = sum(
        1 for row in rows if (row.get("note") or "").strip().startswith("evidence check failed")
    )
    timing = timing_summary(rows)
    if not rows:
        comparison = "No answers are available yet."
    elif all_metrics["right"] <= all_metrics["simple_right"]:
        comparison = "The agent is no better than the simple comparison."
    else:
        comparison = "The agent is better than the simple comparison."
    lines = [
        f"# Agent report ({mode})",
        "",
        "## Counts",
        "",
        format_metrics(metrics),
        "",
        "Simple comparison: always give the most common correct answer for that problem.",
        "",
        "## Checks",
        "",
        f"- Answers not passed on (not unsure): right {counts['right']} of {not_unsure}.",
        f"- Evidence check stopped an answer: {evidence_stopped} times.",
        f"- Comparison: {comparison}",
        "",
        "## Wrong answers",
        "",
        format_wrong_table(rows),
        "",
        "## Timing",
        "",
        f"- Total: {timing['total']:.1f} s; mean per case: {timing['mean']:.2f} s; "
        f"median: {timing['median']:.2f} s; min/max: {timing['min']:.2f}/{timing['max']:.2f} s.",
        "- Per-case times are in the agent answers CSV.",
        "",
    ]
    return "\n".join(lines)


def write_report(mode, answers_path, report_path):
    """Score answer rows for a mode and write the markdown report."""
    answers = load_agent_rows(answers_path)
    rows = attach_correct_verdicts(answers, mode)
    text = build_report(mode, rows)
    Path(report_path).parent.mkdir(parents=True, exist_ok=True)
    Path(report_path).write_text(text, encoding="utf-8")
    return rows


RUN_LABELS = {
    "qwen3-8b_v1": "Qwen3 8B, first version",
    "qwen3-8b_v2": "Qwen3 8B, second version",
    "deepseek-flash_v2": "DeepSeek Flash, second version",
}


def run_label(run_key):
    """Return a readable label for one run directory name."""
    return RUN_LABELS.get(run_key, run_key)


def load_run_meta(run_dir):
    """Read one run metadata file, returning an empty dictionary if absent."""
    path = Path(run_dir) / "run_meta.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}


def case_log(run_dir, case_id):
    """Read one saved per-case agent log for a run, if present."""
    path = Path(run_dir) / "agent_logs" / f"{case_id}.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}


def row_cost(row, run_dir):
    """Return the API cost for one answer row from the row or its log."""
    for value in (row.get("cost_usd"), case_log(run_dir, row.get("case_id") or "").get("cost_usd")):
        try:
            if value not in (None, ""):
                return float(value)
        except (TypeError, ValueError):
            continue
    return 0.0


def group_quality(rows, run_dir):
    """Return right, wrong, passed on, given-answer accuracy, speed and cost for rows."""
    counts = verdict_counts(rows)
    given = counts["right"] + counts["wrong"]
    times = []
    for row in rows:
        try:
            times.append(float(row.get("elapsed_seconds") or 0))
        except (TypeError, ValueError):
            times.append(0.0)
    return {
        "n": len(rows),
        "right": counts["right"],
        "wrong": counts["wrong"],
        "passed": counts["unsure"],
        "right_given": round(counts["right"] / given, 3) if given else 0.0,
        "seconds": round(sum(times) / len(times), 2) if times else 0.0,
        "cost": round(sum(row_cost(row, run_dir) for row in rows), 6),
    }


def load_main_runs():
    """Load scored answer rows and metadata for every saved main run."""
    runs_root = config.RESULTS_DIR / "runs"
    runs = []
    if not runs_root.exists():
        return runs
    order = {key: index for index, key in enumerate(RUN_LABELS)}
    run_dirs = sorted(runs_root.iterdir(), key=lambda path: (order.get(path.name, 99), path.name))
    for run_dir in run_dirs:
        answers_path = run_dir / "agent_answers.csv"
        if not answers_path.exists():
            continue
        answers = load_agent_rows(answers_path)
        joined = attach_correct_verdicts(answers, "main")
        runs.append(
            {
                "key": run_dir.name,
                "label": run_label(run_dir.name),
                "dir": run_dir,
                "answers": answers,
                "joined": joined,
                "meta": load_run_meta(run_dir),
            }
        )
    return runs
