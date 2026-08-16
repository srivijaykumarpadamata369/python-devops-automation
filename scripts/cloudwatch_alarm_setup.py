#!/usr/bin/env python3
"""
cloudwatch_alarm_setup.py

Bulk-creates CloudWatch alarms for every running EC2 instance (CPU, status
check) from a declarative YAML config, instead of clicking through the
console per instance. This is the kind of tooling that backed
burn-rate/error-budget alerting across services in production — new
instances get baseline alarms automatically instead of alerting gaps
showing up mid-incident.

Usage:
    python cloudwatch_alarm_setup.py --config alarms.yaml --region ap-south-1
    python cloudwatch_alarm_setup.py --config alarms.yaml --region ap-south-1 --dry-run

Example alarms.yaml:
    sns_topic_arn: arn:aws:sns:ap-south-1:123456789012:ops-alerts
    alarms:
      - name_suffix: high-cpu
        metric: CPUUtilization
        namespace: AWS/EC2
        statistic: Average
        comparison: GreaterThanThreshold
        threshold: 80
        evaluation_periods: 3
        period_seconds: 300
      - name_suffix: status-check-failed
        metric: StatusCheckFailed
        namespace: AWS/EC2
        statistic: Maximum
        comparison: GreaterThanThreshold
        threshold: 0
        evaluation_periods: 2
        period_seconds: 60
"""

from __future__ import annotations

import argparse
import sys

import yaml

from aws_helpers import get_client, get_logger, paginate

logger = get_logger("cloudwatch_alarm_setup")


def load_config(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    if "alarms" not in config or not config["alarms"]:
        raise ValueError("Config must define a non-empty 'alarms' list")
    return config


def get_running_instance_ids(ec2) -> list[tuple[str, str]]:
    """Return list of (instance_id, name) for running instances."""
    reservations = paginate(
        ec2,
        "describe_instances",
        "Reservations",
        Filters=[{"Name": "instance-state-name", "Values": ["running"]}],
    )
    results = []
    for reservation in reservations:
        for instance in reservation["Instances"]:
            name = next(
                (t["Value"] for t in instance.get("Tags", []) if t["Key"] == "Name"),
                instance["InstanceId"],
            )
            results.append((instance["InstanceId"], name))
    return results


def build_alarm_name(instance_name: str, instance_id: str, suffix: str) -> str:
    safe_name = instance_name.replace(" ", "-").lower()
    return f"{safe_name}-{instance_id}-{suffix}"


def create_alarm(cloudwatch, instance_id: str, instance_name: str, alarm_def: dict, sns_topic_arn: str | None, dry_run: bool) -> str:
    alarm_name = build_alarm_name(instance_name, instance_id, alarm_def["name_suffix"])

    kwargs = dict(
        AlarmName=alarm_name,
        AlarmDescription=f"{alarm_def['metric']} alarm for {instance_name} ({instance_id})",
        Namespace=alarm_def["namespace"],
        MetricName=alarm_def["metric"],
        Statistic=alarm_def["statistic"],
        Dimensions=[{"Name": "InstanceId", "Value": instance_id}],
        Period=alarm_def.get("period_seconds", 300),
        EvaluationPeriods=alarm_def.get("evaluation_periods", 3),
        Threshold=alarm_def["threshold"],
        ComparisonOperator=alarm_def["comparison"],
        TreatMissingData=alarm_def.get("treat_missing_data", "missing"),
    )

    if sns_topic_arn:
        kwargs["AlarmActions"] = [sns_topic_arn]
        kwargs["OKActions"] = [sns_topic_arn]

    if dry_run:
        logger.info("[DRY RUN] Would create alarm: %s", alarm_name)
        return alarm_name

    cloudwatch.put_metric_alarm(**kwargs)
    logger.info("Created/updated alarm: %s", alarm_name)
    return alarm_name


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", required=True, help="Path to alarms YAML config")
    parser.add_argument("--region", required=True, help="AWS region")
    parser.add_argument("--profile", default=None, help="Named AWS CLI profile")
    parser.add_argument("--dry-run", action="store_true", help="Print what would be created without calling the API")
    args = parser.parse_args()

    config = load_config(args.config)
    sns_topic_arn = config.get("sns_topic_arn")

    if not sns_topic_arn:
        logger.warning("No sns_topic_arn set in config — alarms will be created without notification actions")

    ec2 = get_client("ec2", region=args.region)
    cloudwatch = get_client("cloudwatch", region=args.region)

    instances = get_running_instance_ids(ec2)
    logger.info("Found %d running instances", len(instances))

    created = 0
    for instance_id, instance_name in instances:
        for alarm_def in config["alarms"]:
            create_alarm(cloudwatch, instance_id, instance_name, alarm_def, sns_topic_arn, args.dry_run)
            created += 1

    action = "Would create" if args.dry_run else "Created/updated"
    logger.info("%s %d alarms across %d instances", action, created, len(instances))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        logger.error("Failed to set up alarms: %s", exc)
        sys.exit(1)
