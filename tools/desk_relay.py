"""Run inside a trusted local connector for one pre-paired conversation. No network."""
import argparse
import json
import sys
from pathlib import Path

if __package__:
    from .desk_queue import PLATFORMS, Rejected, transaction
    from .validate import _unique
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from tools.desk_queue import PLATFORMS, Rejected, transaction
    from tools.validate import _unique


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("provider", choices=PLATFORMS)
    p.add_argument("operation", choices=("pull", "ack", "reply"))
    p.add_argument("request", nargs="?")
    args = p.parse_args(argv)
    if (args.operation == "pull") != (args.request is None):
        p.error("ack/reply require a request ID, pull takes none")
    try:
        # Do not put thread IDs or replies on the process command line.
        fields = json.loads(sys.stdin.buffer.read(8193), object_pairs_hook=_unique)
        keys = {"thread", "choice", "reason"} if args.operation == "reply" else {"thread"}
        if not isinstance(fields, dict) or set(fields) != keys:
            raise Rejected("回傳欄位不符。")
        with transaction() as desk:
            out = desk.relay(args.provider, fields.pop("thread"), args.operation, args.request, **fields)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    except Rejected as exc:
        print(str(exc), file=sys.stderr)
    except (KeyError, TypeError, ValueError, OSError, OverflowError):
        print("請檢查本機快照、輸入及私人資料夾權限。", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
