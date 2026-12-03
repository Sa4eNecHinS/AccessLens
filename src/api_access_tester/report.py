"""Render safe, status-only terminal and JSON reports."""

import json
from dataclasses import asdict

from rich.console import Console
from rich.table import Table
from rich.text import Text

from .analyzer import Result

OUTCOMES = ("PASS", "FAIL", "INCONCLUSIVE", "ERROR")


def build_report(source: str, auth: dict, results: tuple[Result, ...], seconds: float) -> dict:
    summary = dict.fromkeys(OUTCOMES, 0)
    items = []
    for result in results:
        summary[result.outcome] += 1
        row = asdict(result)
        row.update(row.pop("case"))
        items.append(row)
    return {
        "schema_version": 1,
        "mode": "offline",
        "source": source,
        "authentication": auth,
        "case_count": len(items),
        "analysis_seconds": seconds,
        "summary": summary,
        "results": items,
    }


def to_json(report: dict) -> str:
    return json.dumps(report, indent=2, allow_nan=False) + "\n"


def render(report: dict, console: Console) -> None:
    if report["mode"] == "local_demo":
        heading = f"Local FastAPI demo: {report['scenario']} ({report['source']}); "
        heading += "no network connections."
    else:
        heading = f"Offline analysis ({report['source']}); no HTTP requests sent."
    console.print(heading, markup=False)
    authentication = Table("Subject", "Recorded authentication")
    for subject, state in report["authentication"].items():
        authentication.add_row(Text(subject), Text(state))
    console.print(authentication)
    console.print(f"Generated review cases: {report['case_count']}", markup=False)
    table = Table()
    table.add_column("Case / operation", overflow="fold", ratio=2)
    table.add_column("Expected → actual", min_width=17, overflow="fold", ratio=1)
    table.add_column("Result", overflow="fold")
    table.add_column("Details", min_width=16, overflow="fold", ratio=2)
    for row in report["results"]:
        status = row["status"] if row["status"] is not None else "-"
        table.add_row(*(Text(value) for value in (
            f"{row['case_id']}\n{row['method']} {row['operation_path']}",
            f"{row['expected']} → {row['actual'] or '-'}\nHTTP {status}",
            row["outcome"], "\n".join(filter(None, (row["classification"], row["reason"]))),
        )))
    console.print(table)
    console.print("  ".join(f"{key}: {value}" for key, value in report["summary"].items()),
                  markup=False)
    console.print(f"Local analysis time: {report['analysis_seconds']:.6f} s", markup=False)
