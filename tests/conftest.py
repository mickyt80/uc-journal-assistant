"""Shared test setup.

Tracing to Phoenix stays off in tests, even when .env turns it on for the app: config.settings loads
.env without overriding variables that are already set, and an empty endpoint means off.
tests/test_tracing.py turns it on itself, with an in-memory exporter.
"""

import os

os.environ["PHOENIX_COLLECTOR_ENDPOINT"] = ""
