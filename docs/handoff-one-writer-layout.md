# One-writer packet layout

One task = one folder, `tasks/<task_id>/`. Every agent only **adds** its own file; nothing is overwritten.

```text
tasks/<task_id>/
  00-brief-v1-<owner>.md        # human brief + stop_after (baseline)
  01-prompt-v1-duet.md
  02-output-v1-dot.md           # v2 is a new file, v1 stays
  03-review-v1-duet.md
  04-output-v2-dot.md
  05-approval-v2-human.md
  manifest.json                 # owner / role / version / sha256 per file
```

```sh
python3 -B tools/handoff_packet.py init <root> <task_id> --owner human --brief "..." --stop-after "draft v1 only"
python3 -B tools/handoff_packet.py record-artifact <root> <task_id> --owner dot --role output --version v1 --input out.md
python3 -B tools/handoff_packet.py verify <root> <task_id>   # 0 PASS, 1 problems, 2 usage error
```

`verify` fails on: sha256 mismatch, unregistered or missing files, cloud-sync conflict copies (`(1)`, `conflicted copy`), symlinks, and more than one writer for the same `(role, version)`.
