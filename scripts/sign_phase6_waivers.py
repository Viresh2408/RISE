"""Refuse automated waiver sign-off.

Waiver approval must be recorded by an authorized human reviewer; repository
identity, timestamps, and commit references are not approval evidence.
"""

from __future__ import annotations

import sys


def main() -> int:
    print(
        "Automated waiver signing is disabled. Obtain an authorized human "
        "review and record it through the approved review process.",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
