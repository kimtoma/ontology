# SPDX-License-Identifier: MIT
"""Hypothesis profiles for the property tests.

``HYPOTHESIS_PROFILE=default`` (the default) keeps the run fast; ``thorough`` searches
much harder (``HYPOTHESIS_PROFILE=thorough uv run pytest tests/property -q``).

The autouse ``_isolated_home`` fixture in ``tests/conftest.py`` is function-scoped, so it
runs once per test function, not once per Hypothesis example: properties that need a
fresh directory per example create one with ``tempfile`` inside the test body.
"""

import os

from hypothesis import HealthCheck, settings

_SUPPRESS = [HealthCheck.function_scoped_fixture, HealthCheck.too_slow]

settings.register_profile(
    "default", max_examples=100, deadline=None, suppress_health_check=_SUPPRESS
)
settings.register_profile(
    "thorough", max_examples=2000, deadline=None, suppress_health_check=_SUPPRESS
)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "default"))
