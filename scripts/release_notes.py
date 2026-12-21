#!/usr/bin/env python3
"""Print one version's CHANGELOG section as GitHub release notes.

python scripts/release_notes.py 2.2.1
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

CHANGELOG = Path(__file__).resolve().parent.parent / "CHANGELOG.md"


def release_notes(version: str) -> str:
    text = CHANGELOG.read_text(encoding="utf-8")
    match = re.search(rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|\Z)", text, re.M | re.S)
    if match is None:
        raise SystemExit(f"CHANGELOG.md has no section for {version}")
    changes = match.group(1).strip().removesuffix("---").strip()
    return (
        f"{changes}\n\n### Install\n\n```bash\npip install --upgrade qa-mcp=={version}\n"
        f"docker pull atakanemree/qa-mcp:{version}\n```\n"
    )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    sys.stdout.write(release_notes(sys.argv[1]))
