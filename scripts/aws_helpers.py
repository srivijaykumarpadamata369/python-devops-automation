"""
Shared helpers for building boto3 clients/sessions and doing common
lookups (account id, region, paginated calls) across the automation
scripts in this repo. Centralizing this keeps retry/region config
consistent instead of every script rolling its own.
"""

from __future__ import annotations

import logging
import sys
from typing import Iterator

import boto3
from botocore.config import Config

DEFAULT_RETRY_CONFIG = Config(
    retries={"max_attempts": 5, "mode": "adaptive"}
)


def get_logger(name: str) -> logging.Logger:
    """Return a logger configured for consistent console output across scripts."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    return logger


def get_session(profile: str | None = None, region: str | None = None) -> boto3.Session:
    """Build a boto3 session, optionally scoped to a named profile/region."""
    return boto3.Session(profile_name=profile, region_name=region)


def get_client(service: str, session: boto3.Session | None = None, region: str | None = None):
    session = session or get_session(region=region)
    return session.client(service, config=DEFAULT_RETRY_CONFIG)


def get_account_id(session: boto3.Session | None = None) -> str:
    sts = get_client("sts", session=session)
    return sts.get_caller_identity()["Account"]


def paginate(client, operation_name: str, result_key: str, **kwargs) -> Iterator[dict]:
    """
    Generic paginator wrapper — yields individual items from result_key
    across all pages instead of making every script re-implement the
    NextToken/Marker loop by hand.

    Example:
        for instance in paginate(ec2, "describe_instances", "Reservations"):
            ...
    """
    paginator = client.get_paginator(operation_name)
    for page in paginator.paginate(**kwargs):
        for item in page.get(result_key, []):
            yield item


def all_regions(session: boto3.Session | None = None) -> list[str]:
    """Return all opted-in AWS regions for the account, for fleet-wide scans."""
    ec2 = get_client("ec2", session=session, region="us-east-1")
    resp = ec2.describe_regions(AllRegions=False)
    return sorted(r["RegionName"] for r in resp["Regions"])
