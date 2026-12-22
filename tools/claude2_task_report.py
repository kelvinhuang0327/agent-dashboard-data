from __future__ import annotations

import argparse
import json
import sys
import types
from pathlib import Path
from typing import Any


def request(fields: Any, *, owner: str, export_dir: str) -> dict[str, Any]:
    return {
        "slot": "claude2",
        "source_provider": "claude",
        "repo_owner": owner,
        "export_dir": export_dir,
        "fields": fields,
    }


def load_submit(candidate: Path):
    if not (candidate / "tools" / "desk_report_entry.py").is_file():
        raise ValueError("candidate unavailable")
    package = types.ModuleType("tools")
    package.__path__ = [str(candidate / "tools")]
    package.__package__ = "tools"
    sys.modules["tools"] = package
    from tools.desk_report_entry import submit
    return submit


def main() -> int:
    parser = argparse.ArgumentParser(description="Export one structured Claude2 task report.")
    parser.add_argument("--repo-owner", required=True)
    parser.add_argument("--export-dir", required=True)
    parser.add_argument("--candidate-root", required=True)
    args = parser.parse_args()
    try:
        submit = load_submit(Path(args.candidate_root).resolve(strict=True))
        raw = sys.stdin.buffer.read(8193)
        if len(raw) > 8192:
            raise ValueError("input too large")
        try:
            fields = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("invalid JSON") from exc
        result = submit(
            request(fields, owner=args.repo_owner, export_dir=args.export_dir),
            candidate_root=args.candidate_root,
        )
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        reason = str(exc)
        if reason not in {"candidate unavailable", "input too large", "invalid JSON"}:
            reason = "source validation failed"
        result = {"result": "rejected", "reason": reason}
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["result"] in {"created", "duplicate"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
