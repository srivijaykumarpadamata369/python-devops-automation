#!/usr/bin/env python3
"""
ec2_rightsizing_advisor.py

Scans running EC2 instances, pulls CloudWatch CPU/network utilization over
a lookback window, and flags instances that look oversized or idle —
the same pass used to drive Reserved Instance planning and EC2
rightsizing recommendations as part of ongoing FinOps work.

This does NOT resize or terminate anything. It only reports. Acting on
the recommendations is a deliberate separate step.

Usage:
    python ec2_rightsizing_advisor.py --region ap-south-1
    python ec2_rightsizing_advisor.py --region ap-south-1 --days 14 --cpu-threshold 10 --format json
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone

from tabulate import tabulate

from aws_helpers import get_client, get_logger, paginate

logger = get_logger("ec2_rightsizing_advisor")

# Naive "one size down" map — good enough for a first-pass recommendation;
# always confirm against workload requirements before acting.
DOWNSIZE_MAP = {
    "m5.2xlarge": "m5.xlarge",
    "m5.xlarge": "m5.large",
    "m5.large": "t3.large",  # cross to burstable once sustained CPU justifies it
    "c5.2xlarge": "c5.xlarge",
    "c5.xlarge": "c5.large",
    "r5.2xlarge": "r5.xlarge",
    "r5.xlarge": "r5.large",
    "t3.xlarge": "t3.large",
    "t3.large": "t3.medium",
    "t3.medium": "t3.small",
}


@dataclass
class InstanceReport:
    instance_id: str
    name: str
    instance_type: str
    avg_cpu_percent: float
    max_cpu_percent: float
    recommendation: str
    suggested_type: str | None


def get_instance_name(tags: list[dict] | None) -> str:
    if not tags:
        return "(unnamed)"
    for tag in tags:
        if tag.get("Key") == "Name":
            return tag.get("Value", "(unnamed)")
    return "(unnamed)"


def get_cpu_stats(cloudwatch, instance_id: str, days: int) -> tuple[float, float]:
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=days)

    resp = cloudwatch.get_metric_statistics(
        Namespace="AWS/EC2",
        MetricName="CPUUtilization",
        Dimensions=[{"Name": "InstanceId", "Value": instance_id}],
        StartTime=start,
        EndTime=end,
        Period=3600,
        Statistics=["Average", "Maximum"],
    )

    datapoints = resp.get("Datapoints", [])
    if not datapoints:
        return 0.0, 0.0

    avg_cpu = sum(dp["Average"] for dp in datapoints) / len(datapoints)
    max_cpu = max(dp["Maximum"] for dp in datapoints)
    return round(avg_cpu, 2), round(max_cpu, 2)


def classify(avg_cpu: float, max_cpu: float, instance_type: str, cpu_threshold: float) -> tuple[str, str | None]:
    if max_cpu < 5.0:
        return "IDLE — consider stopping or terminating", None
    if avg_cpu < cpu_threshold and max_cpu < (cpu_threshold * 3):
        suggested = DOWNSIZE_MAP.get(instance_type)
        if suggested:
            return f"OVERSIZED — downsize candidate", suggested
        return "OVERSIZED — low utilization, no mapped downsize target", None
    if avg_cpu > 80.0:
        return "HIGH UTILIZATION — review for upsizing before it becomes an incident", None
    return "OK", None


def run(region: str, days: int, cpu_threshold: float, profile: str | None) -> list[InstanceReport]:
    ec2 = get_client("ec2", region=region)
    cloudwatch = get_client("cloudwatch", region=region)

    reports: list[InstanceReport] = []

    reservations = paginate(
        ec2,
        "describe_instances",
        "Reservations",
        Filters=[{"Name": "instance-state-name", "Values": ["running"]}],
    )

    instances = [i for r in reservations for i in r["Instances"]]
    logger.info("Found %d running instances in %s", len(instances), region)

    for instance in instances:
        instance_id = instance["InstanceId"]
        instance_type = instance["InstanceType"]
        name = get_instance_name(instance.get("Tags"))

        avg_cpu, max_cpu = get_cpu_stats(cloudwatch, instance_id, days)
        recommendation, suggested_type = classify(avg_cpu, max_cpu, instance_type, cpu_threshold)

        reports.append(
            InstanceReport(
                instance_id=instance_id,
                name=name,
                instance_type=instance_type,
                avg_cpu_percent=avg_cpu,
                max_cpu_percent=max_cpu,
                recommendation=recommendation,
                suggested_type=suggested_type,
            )
        )

    return reports


def print_table(reports: list[InstanceReport]) -> None:
    rows = [
        [
            r.name,
            r.instance_id,
            r.instance_type,
            r.avg_cpu_percent,
            r.max_cpu_percent,
            r.suggested_type or "-",
            r.recommendation,
        ]
        for r in reports
    ]
    headers = ["Name", "Instance ID", "Type", "Avg CPU %", "Max CPU %", "Suggested Type", "Recommendation"]
    print(tabulate(rows, headers=headers, tablefmt="github"))

    flagged = [r for r in reports if r.recommendation != "OK"]
    print(f"\n{len(flagged)} of {len(reports)} instances flagged for review.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--region", required=True, help="AWS region to scan")
    parser.add_argument("--days", type=int, default=14, help="Lookback window in days (default: 14)")
    parser.add_argument("--cpu-threshold", type=float, default=15.0, help="Avg CPU%% below which an instance is flagged as oversized (default: 15)")
    parser.add_argument("--profile", default=None, help="Named AWS CLI profile to use")
    parser.add_argument("--format", choices=["table", "json"], default="table")
    args = parser.parse_args()

    reports = run(args.region, args.days, args.cpu_threshold, args.profile)

    if not reports:
        logger.info("No running instances found — nothing to report.")
        return

    if args.format == "json":
        print(json.dumps([asdict(r) for r in reports], indent=2))
    else:
        print_table(reports)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001 — top-level CLI error boundary
        logger.error("Failed to generate rightsizing report: %s", exc)
        sys.exit(1)
