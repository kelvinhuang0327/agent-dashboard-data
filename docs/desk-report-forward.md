# Desk report forwarding

`tools/desk_report_forward.py` sends only the final message supplied by its caller to `tools/desk_report_entry.py`. It does not inspect conversation history or Claude's `transcript_path`.

## Usage

Set `DESK_SLOT` to `codex`, `claude1`, `claude2`, or `gemini`, `DESK_REPO_OWNER` to the repository owner, and `DESK_EXPORT_DIR` to that slot's private export directory. Then use one of:

```sh
python tools/desk_report_forward.py --hook
python tools/desk_report_forward.py --message-file /path/to/final-message.txt
```

The hook reads Claude's JSON event from stdin. It skips active Stop-hook reruns and events with background tasks. File mode accepts a message file, including one produced by `codex exec -o`. A missing report block exits successfully without invoking the entry point. An accepted duplicate is successful; the desk entry enforces no-overwrite idempotency. Hook mode always exits zero and writes diagnostics only to stderr. File mode exits nonzero on rejection or timeout.

The forwarded block must contain explicit `task_id`, `REPO`, `ATTEMPT`, `REVISION`, `SCOPE`, `OBSERVED_AT`, `STATE`, and `SUMMARY` values. A missing `source_ref` is pinned to the SHA-256 of the complete final message. No model, version, or timestamp is inferred.

The shared standard format can be sent as written:

- `null`, `none`, or `unknown` in `ACTOR`, `EXECUTOR`, `BLOCKER`, `NEXT_STEP`, or `SOURCE_REF` means the field is not filled.
- `REVISION: null` is refused; an exact commit is required.
- A `claude1` or `claude2` report with neither `ACTOR` nor `EXECUTOR` uses the slot alias (`Claude1` or `Claude2`) as executor. The other alias is still refused.
- A `SCOPE` that is not an identifier is replaced by `scope-` plus the first 16 hex characters of its SHA-256; the text is not sent.
- Only `sha256:` pins in `EVIDENCE` are sent. stderr reports how many other items were skipped.
- A local path or secret refuses the whole report, including in lines that are not sent.
- A refusal names the field on stderr without repeating report content.

Two converter rules still apply: Claude slots need a `task_id` of 2-80 letters, digits, `.`, `_`, or `-` (case is kept as written), and the Codex slot refuses `SUMMARY`, `BLOCKER`, `NEXT_STEP`, or `NOT_RUN` text containing `/`, `@`, `<`, `>`, or a backtick next to other public-text rules.

Claude Stop hook settings can point to `python /absolute/path/tools/desk_report_forward.py --hook` for one-run `claude --settings` use. Codex can write its last message with `codex exec -o <file>`, then invoke file mode. Keep the slot and private export directory specific to the intended consumer.
