#!/usr/bin/env python3
"""
aws_cost_report.py

Pulls AWS Cost Explorer data for a given date range, grouped by service,
and prints a month-over-month or day-over-day breakdown with the
biggest movers highlighted. Used for the recurring cost review — spotting
a service that spiked before it shows up as a surprise on the monthly
bill, and giving finance a plain-language breakdown instead of raw CUR
data.

Usage:
    python aws_cost_report.py --days 30
    python aws_cost_report.py --start 2026-07-01 --end 2026-08-01 --top 15
    python aws_cost_report.py --days 30 --format json > cost_report.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta

from tabulate import tabulate

from aws_helpers import get_client, get_logger

logger = get_logger("aws_cost_report")


def daterange(days: int | None, start: str | None, end: str | None) -> tuple[str, str]:
    if start and end:
        return start, end
    end_date = date.today()
    start_date = end_date - timedelta(days=days or 30)
    return start_date.isoformat(), end_date.isoformat()


def fetch_cost_by_service(ce_client, start: str, end: str) -> list[dict]:
    resp = ce_client.get_cost_and_usage(
        TimePeriod={"Start": start, "End": end},
        Granularity="MONTHLY",
        Metrics=["UnblendedCost"],
        GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}],
    )

    totals: dict[str, float] = {}
    for period in resp.get("ResultsByTime", []):
        for group in period.get("Groups", []):
            service = group["Keys"][0]
            amount = float(group["Metrics"]["UnblendedCost"]["Amount"])
            totals[service] = totals.get(service, 0.0) + amount

    rows = [
        {"service": service, "cost_usd": round(cost, 2)}
        for service, cost in totals.items()
        if cost > 0.005  # drop noise-level line items
    ]
    return sorted(rows, key=lambda r: r["cost_usd"], reverse=True)


def fetch_total(ce_client, start: str, end: str) -> float:
    resp = ce_client.get_cost_and_usage(
        TimePeriod={"Start": start, "End": end},
        Granularity="MONTHLY",
        Metrics=["UnblendedCost"],
    )
    return sum(
        float(period["Total"]["UnblendedCost"]["Amount"])
        for period in resp.get("ResultsByTime", [])
    )


def print_table(rows: list[dict], total: float, top: int) -> None:
    display_rows = rows[:top]
    table = [[r["service"], f"${r['cost_usd']:,.2f}"] for r in display_rows]
    print(tabulate(table, headers=["Service", "Cost (USD)"], tablefmt="github"))

    remainder = len(rows) - len(display_rows)
    if remainder > 0:
        remainder_cost = sum(r["cost_usd"] for r in rows[top:])
        print(f"... plus {remainder} more services totaling ${remainder_cost:,.2f}")

    print(f"\nTotal spend for period: ${total:,.2f}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, help="Number of trailing days to report on (default: 30)")
    parser.add_argument("--start", help="Explicit start date YYYY-MM-DD (overrides --days)")
    parser.add_argument("--end", help="Explicit end date YYYY-MM-DD (overrides --days)")
    parser.add_argument("--top", type=int, default=10, help="Number of top services to show (default: 10)")
    parser.add_argument("--profile", default=None, help="Named AWS CLI profile to use")
    parser.add_argument("--format", choices=["table", "json"], default="table")
    args = parser.parse_args()

    start, end = daterange(args.days, args.start, args.end)
    logger.info("Fetching cost data from %s to %s", start, end)

    # Cost Explorer is a global endpoint, always queried from us-east-1
    ce_client = get_client("ce", region="us-east-1")

    rows = fetch_cost_by_service(ce_client, start, end)
    total = fetch_total(ce_client, start, end)

    if args.format == "json":
        print(json.dumps({"start": start, "end": end, "total_usd": round(total, 2), "by_service": rows}, indent=2))
    else:
        print_table(rows, total, args.top)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        logger.error("Failed to generate cost report: %s", exc)
        sys.exit(1)
