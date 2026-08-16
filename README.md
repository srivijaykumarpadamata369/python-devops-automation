# python-devops-automation

Standalone Python/boto3 scripts for the recurring AWS operations work
that doesn't warrant a full pipeline — cost review, rightsizing,
alarm coverage, and cleaning up resources that quietly rack up spend.
These back the cost-analysis and EC2 rightsizing work behind ongoing
FinOps efforts, and the alarm tooling mirrors the burn-rate alerting
used to cut alert fatigue in production.

Every script is independent — no shared CLI framework beyond `argparse`
and the small `aws_helpers.py` module — so any one of them can be copied
into a Lambda, a cron job, or a CI pipeline step without dragging the
rest along.

## Scripts

| Script | What it does |
|---|---|
| `ec2_rightsizing_advisor.py` | Pulls CloudWatch CPU stats for running EC2 instances over a lookback window and flags idle/oversized/high-utilization candidates, with a suggested downsize instance type where one exists. Report-only. |
| `aws_cost_report.py` | Cost Explorer breakdown by service for a date range, sorted by spend, with a total. Useful as a weekly digest or piped to Slack/email. |
| `cloudwatch_alarm_setup.py` | Bulk-creates CPU/status-check/idle alarms across every running EC2 instance from a declarative YAML config — run it after provisioning so new instances never go unmonitored. |
| `stale_resource_cleanup.py` | Finds unattached EBS volumes, orphaned snapshots past a retention window, and unassociated Elastic IPs, with estimated monthly cost of each. Report-only unless `--delete` is passed. |

`aws_helpers.py` holds the shared boto3 session/client/pagination
helpers used across all four scripts.

## Usage

```bash
pip install -r requirements.txt

# Rightsizing report for a region, 14-day lookback
python scripts/ec2_rightsizing_advisor.py --region ap-south-1 --days 14

# Cost breakdown for the trailing 30 days
python scripts/aws_cost_report.py --days 30

# Alarm rollout, dry-run first
python scripts/cloudwatch_alarm_setup.py --config scripts/alarms.yaml.example --region ap-south-1 --dry-run
python scripts/cloudwatch_alarm_setup.py --config scripts/alarms.yaml.example --region ap-south-1

# Find (and optionally delete) stale EBS/EIP resources
python scripts/stale_resource_cleanup.py --region ap-south-1
python scripts/stale_resource_cleanup.py --region ap-south-1 --delete
```

Every script accepts `--profile` to target a named AWS CLI profile, and
`--region` where regional resources are involved. `aws_cost_report.py`
always queries Cost Explorer from `us-east-1` since that's a global
endpoint, regardless of the `--profile` region default.

## Design choices

- **Report-only by default.** `stale_resource_cleanup.py` requires an
  explicit `--delete` flag; nothing destructive happens on a bare run.
  This matches how these scripts get used in practice — first pass is
  always a report someone reviews before anything is removed.
- **Pagination is centralized.** `aws_helpers.paginate()` wraps boto3's
  built-in paginators so no script hand-rolls a `NextToken` loop.
- **Dataclasses over dicts** for structured results (see
  `ec2_rightsizing_advisor.InstanceReport`) — keeps the shape of a
  report explicit and makes `--format json` a one-line `asdict()` call.
- **Retry/backoff is set once**, in `aws_helpers.DEFAULT_RETRY_CONFIG`
  (adaptive mode, 5 attempts), rather than per-script.

## Tests

```bash
pytest tests/
```

`tests/test_ec2_rightsizing_advisor.py` covers the pure classification
logic (idle / oversized / high-utilization / healthy) without touching
AWS. `moto` is included in `requirements.txt` for mocking boto3 calls
in future tests that need to exercise the AWS-calling code paths.

## Requirements

- Python >= 3.10
- AWS credentials with read access to EC2/CloudWatch/Cost Explorer/STS
  (add EC2 write access only if using `stale_resource_cleanup.py --delete`)
