"""Loaded by pytest before all tests."""

from __future__ import annotations

import os

# These switch colors on. Tests that want colors set them themselves, all others
# must see the same output in GitHub Actions as on our machines.
for name in ("FORCE_COLOR", "GITHUB_ACTIONS"):
    os.environ.pop(name, None)
