"""aws.py error hints."""

from __future__ import annotations

import botocore.exceptions as be

from kiro_remote.aws import login_hint


def test_a_missing_region_gets_an_actionable_hint():
    hint = login_hint(be.NoRegionError(), None)
    assert hint and "region" in hint and "AWS_DEFAULT_REGION" in hint
