"""tools/cloud.py's AWS side: every call is the `aws` CLI (the lab's one configured profile) in the region of deploy/cloud/region (one line;
SP2_CLOUD_REGION overrides it). Nothing here decides anything; it runs the command and parses the answer."""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
from pathlib import Path
from typing import Any

REGION = os.environ.get("SP2_CLOUD_REGION") or (Path(__file__).resolve().parent.parent / "deploy" / "cloud" / "region").read_text().strip()
STACK = os.environ.get("SP2_CLOUD_STACK", "max-physical-lab-cloud")
LOG_GROUP = "/aws/batch/max-physical-lab"
LAB_TAG = {"lab": "max-physical-lab"}
INSTANCE_TYPES = ("c8g.8xlarge", "c7g.8xlarge")


class AwsError(RuntimeError):
    pass


def run(*args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["aws", "--region", REGION, *args], input=stdin, capture_output=True)


def call_json(*args: str) -> Any:  # the CLI's JSON, untyped
    r = run(*args, "--output", "json")
    if r.returncode:
        raise AwsError(r.stderr.decode(errors="replace").strip() or f"aws {args[0]} {args[1]} failed")
    return json.loads(r.stdout or b"null")


def stack_outputs() -> dict[str, str]:
    rows = call_json("cloudformation", "describe-stacks", "--stack-name", STACK, "--query", "Stacks[0].Outputs")
    if not rows:
        raise AwsError(f"stack {STACK} has no outputs: run deploy/cloud/up.sh first")
    return {r["OutputKey"]: r["OutputValue"] for r in rows}


def object_exists(bucket: str, key: str) -> bool:
    return run("s3api", "head-object", "--bucket", bucket, "--key", key).returncode == 0


def upload(local: Path, uri: str) -> None:
    r = run("s3", "cp", str(local), uri, "--only-show-errors")
    if r.returncode:
        raise AwsError(r.stderr.decode(errors="replace").strip())


def month_window(today: dt.date) -> tuple[str, str]:
    """Cost Explorer's [Start, End): this UTC month so far."""
    end = today + dt.timedelta(days=1)
    return today.replace(day=1).isoformat(), end.isoformat()


def _total(resp: object) -> float:
    rows = resp.get("ResultsByTime", []) if isinstance(resp, dict) else []
    return sum(float(r["Total"]["UnblendedCost"]["Amount"]) for r in rows)


def month_to_date(today: dt.date) -> dict[str, float]:
    """net: UnblendedCost with credits applied (Credit records are negative lines); gross: the same without Credit records."""
    start, end = month_window(today)
    base = ("ce", "get-cost-and-usage", "--time-period", f"Start={start},End={end}", "--granularity", "MONTHLY", "--metrics", "UnblendedCost")
    no_credit = '{"Not":{"Dimensions":{"Key":"RECORD_TYPE","Values":["Credit","Refund"]}}}'
    return {"net_usd": round(_total(call_json(*base)), 4), "gross_usd": round(_total(call_json(*base, "--filter", no_credit)), 4)}


def describe_ce(name: str) -> dict:
    rows = call_json("batch", "describe-compute-environments", "--compute-environments", name)
    return rows["computeEnvironments"][0]


def running_instances() -> list[dict]:
    res = call_json(
        "ec2",
        "describe-instances",
        "--filters",
        "Name=tag:lab,Values=max-physical-lab",
        "Name=instance-state-name,Values=pending,running",
        "--query",
        "Reservations[].Instances[]",
    )
    return [{"id": i["InstanceId"], "type": i["InstanceType"], "state": i["State"]["Name"]} for i in res or []]


def spot_prices(now: dt.datetime) -> dict[str, float]:
    """The cheapest current Linux spot price per instance type, over the zones."""
    rows = call_json(
        "ec2",
        "describe-spot-price-history",
        "--instance-types",
        *INSTANCE_TYPES,
        "--product-descriptions",
        "Linux/UNIX",
        "--start-time",
        now.isoformat(timespec="seconds"),
    )
    out: dict[str, float] = {}
    for r in rows["SpotPriceHistory"]:
        p = float(r["SpotPrice"])
        out[r["InstanceType"]] = min(p, out.get(r["InstanceType"], p))
    return out
