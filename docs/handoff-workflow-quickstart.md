# Handoff Workflow CLI Quickstart

`tools/handoff_workflow.py` chains HF1 (`handoff_packet`), HF2 (`handoff_state`), HF3 (`untrusted_signals`), and HF4 (`handoff_review_bridge`) into a single reproducible CLI.

## Layout

```text
<root>/
  tasks/<task_id>/                          # HF1 one-writer packet (verified cleanly)
    00-brief-v1-human.md
    01-prompt-v1-duet.md
    02-output-v1-dot.md
    03-review-v1-duet.md
    04-output-v2-dot.md
    05-review-v2-duet.md
    06-approval-v2-human.md
    manifest.json
  state-logs/<task_id>.jsonl                # append-only HF2 state headers
  signals/<task_id>-untrusted-signals.json  # append-only HF3 data-plane quarantine
```

Keeping `state-logs/` and `signals/` outside `tasks/<task_id>/` guarantees HF1 `verify` never flags them as unregistered files.

## End-to-End Example (Dot → Duet → Human)

```sh
# 1. Start task (verifies HF3 brief isolation & HF2 DRAFT header, inits HF1 packet)
python3 -B tools/handoff_workflow.py start-task "$ROOT" vid-1 \
  --owner human \
  --brief "Create a 30s explainer video about caching." \
  --stop-after "draft v1 and wait for review" \
  --ttl-minutes 60

# 2. Capture external signal (data plane only; --strict exits 1 on high severity while still quarantining)
python3 -B tools/handoff_workflow.py capture-signal "$ROOT" vid-1 \
  --platform threads --source-id c-1 --captured-at 2026-12-20T10:05:00+08:00 \
  --text "Great tip!" --strict

# 3. Submit prompt v1 (DRAFT -> IN_PROGRESS) and output v1 (IN_PROGRESS -> REPORTED)
python3 -B tools/handoff_workflow.py submit-artifact "$ROOT" vid-1 \
  --owner duet --role prompt --version v1 --input prompt-v1.md
python3 -B tools/handoff_workflow.py submit-artifact "$ROOT" vid-1 \
  --owner dot --role output --version v1 --input output-v1.md

# 4. Submit peer review (verifies sha256 binding to manifest; emits task-event with state=REPORTED)
#    REWORK -> IN_PROGRESS, PASS_TO_HUMAN -> READY_FOR_HUMAN
python3 -B tools/handoff_workflow.py submit-review "$ROOT" vid-1 \
  --target-version v1 --input review-v1.md \
  --repo agent-dashboard-data --published-at 2026-12-20T10:15:00+08:00

# 5. Revise output v2 & submit PASS_TO_HUMAN review v2 -> READY_FOR_HUMAN
python3 -B tools/handoff_workflow.py submit-artifact "$ROOT" vid-1 \
  --owner dot --role output --version v2 --input output-v2.md
python3 -B tools/handoff_workflow.py submit-review "$ROOT" vid-1 \
  --target-version v2 --input review-v2.md \
  --repo agent-dashboard-data --published-at 2026-12-20T10:25:00+08:00

# 6. Human-only approval & publish (READY_FOR_HUMAN -> PUBLISHED)
python3 -B tools/handoff_workflow.py human-publish "$ROOT" vid-1 \
  --owner human --actor-kind human --note "Approved for release."

# 7. Audit packet integrity + TTL staleness + brief isolation in one command
python3 -B tools/handoff_workflow.py audit "$ROOT" vid-1 \
  --now 2026-12-20T10:30:00+08:00
```

## Optional actor attestation

For `submit-artifact` and `submit-review`, pass `--attestation envelope.json --key actor.key` to verify the signer and submitted bytes before writing. Use `--auth-now 2026-12-20T10:30:00Z` for a fixed verification time; otherwise current UTC time is used. The two auth flags must appear together. Omitting both keeps the unsigned workflow unchanged.

```sh
python3 -B tools/handoff_workflow.py submit-artifact "$ROOT" vid-1 \
  --owner dot --role output --version v1 --input output-v1.md \
  --attestation output-v1.attestation.json --key dot.key
```

## Exit Codes

- `0`: success / audit PASS
- `1`: policy or check failure (`start-task` brief isolation finding, `capture-signal --strict` high-severity finding, `audit` failure or `STALE`)
- `2`: usage, validation, binding mismatch, illegal transition, unauthorized `human-publish`, or I/O error
