#!/usr/bin/env python3
"""
stale_resource_cleanup.py

Finds cost-draining AWS resources that tend to accumulate silently:
  - Unattached (available) EBS volumes
  - EBS snapshots older than a retention window with no matching AMI
  - Unassociated Elastic IPs (billed hourly when not attached to a running instance)

Reports by default. Pass --delete to actually remove what's found — this
is the kind of resource-tagging-and-cleanup pass used to keep EC2 spend
in check between full Reserved Instance planning cycles.

Usage:
    python stale_resource_cleanup.py --region ap-south-1
    python stale_resource_cleanup.py --region ap-south-1 --snapshot-age-days 90 --delete
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone

from tabulate import tabulate

from aws_helpers import get_client, get_logger, paginate

logger = get_logger("stale_resource_cleanup")


def find_unattached_volumes(ec2) -> list[dict]:
    volumes = paginate(
        ec2, "describe_volumes", "Volumes",
        Filters=[{"Name": "status", "Values": ["available"]}],
    )
    results = []
    for vol in volumes:
        created = vol["CreateTime"]
        age_days = (datetime.now(timezone.utc) - created).days
        # $/month approximation for gp3 — good enough to prioritize cleanup
        est_monthly_cost = round(vol["Size"] * 0.08, 2)
        results.append({
            "resource_id": vol["VolumeId"],
            "type": "EBS volume (unattached)",
            "size_gb": vol["Size"],
            "age_days": age_days,
            "est_monthly_cost_usd": est_monthly_cost,
        })
    return results


def find_old_snapshots(ec2, account_id: str, min_age_days: int) -> list[dict]:
    # Only snapshots owned by this account, not public/shared ones
    snapshots = paginate(
        ec2, "describe_snapshots", "Snapshots",
        OwnerIds=[account_id],
    )

    # AMIs reference snapshots — never flag a snapshot backing a live AMI
    images = list(paginate(ec2, "describe_images", "Images", Owners=[account_id]))
    ami_snapshot_ids = {
        mapping["Ebs"]["SnapshotId"]
        for image in images
        for mapping in image.get("BlockDeviceMappings", [])
        if "Ebs" in mapping and "SnapshotId" in mapping["Ebs"]
    }

    results = []
    for snap in snapshots:
        if snap["SnapshotId"] in ami_snapshot_ids:
            continue
        age_days = (datetime.now(timezone.utc) - snap["StartTime"]).days
        if age_days < min_age_days:
            continue
        est_monthly_cost = round(snap["VolumeSize"] * 0.05, 2)
        results.append({
            "resource_id": snap["SnapshotId"],
            "type": "EBS snapshot (orphaned, aged out)",
            "size_gb": snap["VolumeSize"],
            "age_days": age_days,
            "est_monthly_cost_usd": est_monthly_cost,
        })
    return results


def find_unassociated_eips(ec2) -> list[dict]:
    addresses = ec2.describe_addresses().get("Addresses", [])
    results = []
    for addr in addresses:
        if "AssociationId" not in addr and "InstanceId" not in addr:
            results.append({
                "resource_id": addr.get("AllocationId", addr.get("PublicIp")),
                "type": "Elastic IP (unassociated)",
                "size_gb": "-",
                "age_days": "-",
                "est_monthly_cost_usd": 3.6,  # approx AWS rate for an idle EIP
            })
    return results


def delete_resource(ec2, resource: dict) -> None:
    if resource["type"].startswith("EBS volume"):
        ec2.delete_volume(VolumeId=resource["resource_id"])
    elif resource["type"].startswith("EBS snapshot"):
        ec2.delete_snapshot(SnapshotId=resource["resource_id"])
    elif resource["type"].startswith("Elastic IP"):
        ec2.release_address(AllocationId=resource["resource_id"])
    logger.info("Deleted %s: %s", resource["type"], resource["resource_id"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--region", required=True)
    parser.add_argument("--snapshot-age-days", type=int, default=90, help="Flag snapshots older than this (default: 90)")
    parser.add_argument("--profile", default=None)
    parser.add_argument("--delete", action="store_true", help="Actually delete flagged resources (default is report-only)")
    args = parser.parse_args()

    ec2 = get_client("ec2", region=args.region)
    sts = get_client("sts", region=args.region)
    account_id = sts.get_caller_identity()["Account"]

    logger.info("Scanning account %s in %s for stale resources", account_id, args.region)

    findings = []
    findings.extend(find_unattached_volumes(ec2))
    findings.extend(find_old_snapshots(ec2, account_id, args.snapshot_age_days))
    findings.extend(find_unassociated_eips(ec2))

    if not findings:
        logger.info("No stale resources found — clean bill of health.")
        return

    table = [
        [f["resource_id"], f["type"], f["size_gb"], f["age_days"], f"${f['est_monthly_cost_usd']}"]
        for f in findings
    ]
    print(tabulate(table, headers=["Resource ID", "Type", "Size (GB)", "Age (days)", "Est. $/month"], tablefmt="github"))

    total_savings = sum(f["est_monthly_cost_usd"] for f in findings)
    print(f"\n{len(findings)} stale resources found — est. ${total_savings:,.2f}/month in potential savings.")

    if args.delete:
        logger.warning("Deleting %d flagged resources...", len(findings))
        for resource in findings:
            delete_resource(ec2, resource)
    else:
        print("\nRun with --delete to remove these resources. This was a report-only pass.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        logger.error("Cleanup scan failed: %s", exc)
        sys.exit(1)
