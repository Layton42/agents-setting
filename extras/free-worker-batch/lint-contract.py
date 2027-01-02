#!/usr/bin/env python3
"""Check a worker spec (file or stdin) against the contract grammar.

Prints {"errors": [...]}. Exit 0 when clean, 1 when there are errors.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from orca_batch.contract import lint_contract_text  # noqa: E402


def main() -> int:
    raw = Path(sys.argv[1]).read_bytes() if len(sys.argv) > 1 else sys.stdin.buffer.read()
    errors = lint_contract_text(raw.decode("utf-8-sig", errors="replace"))
    print(json.dumps({"errors": errors}))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
