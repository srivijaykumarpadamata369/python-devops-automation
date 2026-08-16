"""
Unit tests for the classification logic in ec2_rightsizing_advisor.py.

Uses moto to mock EC2/CloudWatch where an AWS call is involved, and plain
pytest for the pure classification function. Run with:

    pytest tests/
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from ec2_rightsizing_advisor import classify, get_instance_name  # noqa: E402


def test_classify_idle_instance():
    recommendation, suggested = classify(avg_cpu=1.2, max_cpu=3.0, instance_type="m5.xlarge", cpu_threshold=15)
    assert "IDLE" in recommendation
    assert suggested is None


def test_classify_oversized_with_downsize_target():
    recommendation, suggested = classify(avg_cpu=8.0, max_cpu=20.0, instance_type="m5.2xlarge", cpu_threshold=15)
    assert "OVERSIZED" in recommendation
    assert suggested == "m5.xlarge"


def test_classify_oversized_no_mapping():
    recommendation, suggested = classify(avg_cpu=8.0, max_cpu=20.0, instance_type="x1e.32xlarge", cpu_threshold=15)
    assert "OVERSIZED" in recommendation
    assert suggested is None


def test_classify_high_utilization():
    recommendation, suggested = classify(avg_cpu=85.0, max_cpu=98.0, instance_type="m5.large", cpu_threshold=15)
    assert "HIGH UTILIZATION" in recommendation
    assert suggested is None


def test_classify_healthy_instance():
    recommendation, suggested = classify(avg_cpu=45.0, max_cpu=70.0, instance_type="m5.large", cpu_threshold=15)
    assert recommendation == "OK"
    assert suggested is None


def test_get_instance_name_with_name_tag():
    tags = [{"Key": "Environment", "Value": "prod"}, {"Key": "Name", "Value": "web-01"}]
    assert get_instance_name(tags) == "web-01"


def test_get_instance_name_missing_tags():
    assert get_instance_name(None) == "(unnamed)"
    assert get_instance_name([]) == "(unnamed)"
