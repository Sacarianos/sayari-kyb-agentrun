"""Run a supplier CSV through one AgentRun agent, one company at a time.

One run starts only after the last one ended, so the agent's learning sees each run in
order (it compiles a workflow after `compile_after` completed runs, 20 by default). Each
run's full record goes to `<out>/NNN-<slug>.json`, and one line per run to `<out>/log.jsonl`:
seconds, model requests, tokens, cost, verdict and what learning did.

Stops at the first run that does not complete (rule 5: never retry blindly). The one
exception, with `--wait-on-limit`: a run the Claude plan's session limit ended names when the
limit resets, so the runner sleeps until then and tries that company again. Rerunning skips
companies with a completed run in the log, so it resumes where it stopped.

    uv run python scripts/run_sequential.py AGENT_ID ../sayati-takehome/data/input/list_3.csv
"""

import argparse
import csv
import json
import re
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

AGENTRUN = Path.home() / ".agentrun" / "bin" / "agentrun"
NODE_BIN = Path.home() / ".agentrun" / "node" / "v24.22.3" / "bin"
LIMIT = re.compile(
    r"hit your (?:session|usage|weekly) limit.*?resets (?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?"
    r"\s*(?P<ampm>am|pm)\s*\((?P<zone>[A-Za-z_/+-]+)\)",
    re.IGNORECASE,
)

# The template takes ISO 3166-1 alpha-2; sayari-kyb's CSVs carry alpha-3. Only the codes the
# lists use: an unknown one stops the run rather than guessing.
ALPHA2 = {
    "CAN": "CA",
    "CHN": "CN",
    "DEU": "DE",
    "ESP": "ES",
    "FRA": "FR",
    "GBR": "GB",
    "IND": "IN",
    "JPN": "JP",
    "KOR": "KR",
    "MEX": "MX",
    "USA": "US",
}


def agentrun(*args: str) -> dict:
    env = {"PATH": f"{NODE_BIN}:/usr/bin:/bin", "HOME": str(Path.home())}
    done = subprocess.run([str(AGENTRUN), *args], capture_output=True, text=True, env=env)
    try:
        return json.loads(done.stdout)
    except json.JSONDecodeError:
        sys.exit(
            f"agentrun {args[0]} {args[1]} gave no JSON (exit {done.returncode}): "
            f"{done.stderr.strip()[:500]}"
        )


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40]


def seconds(run: dict) -> float | None:
    if not (run.get("created_at") and run.get("ended_at")):
        return None
    start = datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))
    end = datetime.fromisoformat(run["ended_at"].replace("Z", "+00:00"))
    return round((end - start).total_seconds(), 1)


def limit_reset(error: str | None, now: datetime) -> datetime | None:
    """When a Claude plan's session limit ended the run, the moment it resets; else None.
    The error reads like "You've hit your session limit · resets 4:30pm (America/La_Paz)"."""
    found = LIMIT.search(error or "")
    if not found:
        return None
    hour, minute = int(found["hour"]) % 12, int(found["minute"] or 0)
    if found["ampm"].lower() == "pm":
        hour += 12
    zone = ZoneInfo(found["zone"])
    local = now.astimezone(zone)
    reset = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if reset <= local:
        reset += timedelta(days=1)
    return reset


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("agent_id")
    parser.add_argument("csv", type=Path)
    parser.add_argument("--out", type=Path, default=Path("data/runs"))
    parser.add_argument("--limit", type=int, help="stop after this many new runs")
    parser.add_argument("--until-completed", type=int, help="stop once the log holds this many")
    parser.add_argument(
        "--wait-on-limit",
        action="store_true",
        help="when a run fails on the Claude plan's session limit, sleep until it resets and "
        "try that company again; any other failure still stops",
    )
    parser.add_argument("--max-cost-usd", default="5")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    while True:
        error = run_batch(args)
        reset = limit_reset(error, datetime.now(UTC)) if args.wait_on_limit else None
        if reset is None:
            if error:
                sys.exit(error)
            return
        resume = reset + timedelta(minutes=3)
        print(
            f"   session limit: sleeping until {resume.isoformat(timespec='minutes')}", flush=True
        )
        time.sleep(max(0.0, (resume - datetime.now(UTC)).total_seconds()))


def run_batch(args: argparse.Namespace) -> str | None:
    """Runs rows until a limit is reached (None) or a run fails (its error line)."""
    log = args.out / "log.jsonl"
    logged = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    # Only a completed run is done. A failed one is tried again, under a new idempotency key:
    # the same key would hand back the failed run instead of starting another.
    done_names = {line["company"] for line in logged if line["status"] == "completed"}
    attempts: dict[str, int] = {}
    for line in logged:
        attempts[line["company"]] = attempts.get(line["company"], 0) + 1
    with args.csv.open(newline="", encoding="utf-8") as f:
        rows = [{k: (v or "").strip() for k, v in row.items()} for row in csv.DictReader(f)]

    started = 0
    for index, row in enumerate(rows, start=1):
        if row["name"] in done_names:
            continue
        if args.limit is not None and started >= args.limit:
            break
        if args.until_completed is not None and len(done_names) >= args.until_completed:
            break
        if row["country"] not in ALPHA2:
            sys.exit(f"row {index} {row['name']}: no alpha-2 code for {row['country']!r}")
        number = len(done_names) + 1
        body = {
            "input": {
                "company": row["name"],
                "country": ALPHA2[row["country"]],
                "address": row["address"],
                "reason": "vendor",
            }
        }
        attempt = attempts.get(row["name"], 0) + 1
        key = f"seq-{index:03d}-{slug(row['name'])}"
        if attempt > 1:
            key += f"-a{attempt}"
        start = agentrun(
            "runs",
            "start",
            args.agent_id,
            "--max-cost-usd",
            args.max_cost_usd,
            "--idempotency-key",
            key,
            "--body",
            json.dumps(body),
        )
        if "run_id" not in start:
            sys.exit(f"{row['name']}: run did not start: {json.dumps(start)[:500]}")
        print(f"#{number} {row['name']}: {start['run_id']}", flush=True)
        clock = time.monotonic()
        run = agentrun("runs", "wait", start["run_id"])
        record = args.out / f"{index:03d}-{slug(row['name'])}-a{attempt}.json"
        record.write_text(json.dumps(run, indent=1, ensure_ascii=False))
        started += 1

        output = (run.get("result") or {}).get("output") or {}
        plan = (run.get("cost") or {}).get("plan") or {}
        timeline = agentrun("runs", "timeline", start["run_id"])
        learning = [
            r.get("summary") for r in timeline.get("rows", []) if r.get("kind") == "learning"
        ]
        tools = [
            r.get("tool_name") for r in timeline.get("rows", []) if r.get("kind") == "tool_use"
        ]
        line = {
            "n": number,
            "row": index,
            "attempt": attempt,
            "company": row["name"],
            "run_id": start["run_id"],
            "status": run.get("status"),
            "seconds": seconds(run),
            "wall_seconds": round(time.monotonic() - clock, 1),
            "requests": plan.get("requests"),
            "tokens": plan.get("tokens"),
            "usd": (run.get("cost") or {}).get("all_in_usd"),
            "tool_calls": len(tools),
            "learned_workflow_calls": sum(1 for t in tools if t and t.startswith("workflow")),
            "verdict": (output.get("verdict") or {}).get("decision"),
            "flags": [f.get("code") for f in output.get("red_flags") or []],
            "learning": learning,
            "error": (run.get("error") or {}).get("message"),
        }
        with log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
        print(
            f"   {line['status']} in {line['seconds']}s, {line['tokens']} tokens, "
            f"{line['verdict']} {line['flags']}, learning: {learning}",
            flush=True,
        )
        if run.get("status") != "completed":
            return f"stopped: {row['name']} ended {run.get('status')}: {line['error']}"
        done_names.add(row["name"])
    return None


if __name__ == "__main__":
    main()
