# Desk report forwarding

`tools/desk_report_forward.py` sends only the final message supplied by its caller to `tools/desk_report_entry.py`. It does not inspect conversation history or Claude's `transcript_path`.

## Usage

Set `DESK_SLOT` to `codex`, `claude1`, `claude2`, or `gemini`, `DESK_REPO_OWNER` to the repository owner, and `DESK_EXPORT_DIR` to that slot's private export directory. Then use one of:

```sh
python tools/desk_report_forward.py --hook
python tools/desk_report_forward.py --message-file /path/to/final-message.txt
```

The hook reads Claude's JSON event from stdin. It skips active Stop-hook reruns and events with background tasks. File mode accepts a message file, including one produced by `codex exec -o`. A missing report block exits successfully without invoking the entry point. An accepted duplicate is successful; the desk entry enforces no-overwrite idempotency. Hook mode always exits zero and writes diagnostics only to stderr. File mode exits nonzero on rejection or timeout.

The forwarded block must contain explicit `task_id`, `REPO`, `ATTEMPT`, `REVISION`, `SCOPE`, `OBSERVED_AT`, `STATE`, and `SUMMARY` values. A missing `source_ref` is pinned to the SHA-256 of the complete final message. No actor, executor, model, version, or timestamp is inferred.

Claude Stop hook settings can point to `python /absolute/path/tools/desk_report_forward.py --hook` for one-run `claude --settings` use. Codex can write its last message with `codex exec -o <file>`, then invoke file mode. Keep the slot and private export directory specific to the intended consumer.
