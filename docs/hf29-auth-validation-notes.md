# HF29B auth input validation

## Rules added

- Envelope reads use `O_NOFOLLOW | O_NONBLOCK`, require a regular file, and
  stop at 64 KiB. UTF-8 BOMs and duplicate JSON keys are rejected.
- Actor input must already be a known lowercase value without surrounding
  whitespace. `duet` maps to canonical actor `claude`; `claude` maps to itself.
- `task_id`, `role`, and `version` reject controls, `/`, `\`, and `..`.
- TTL is an integer from 1 through 2,592,000 seconds (30 days).
- Keyfile parent paths reject symlink components (macOS `/var` and `/tmp`
  system aliases are canonicalized). Keyfiles must be private regular files;
  short, odd-length, invalid-hex, oversized, directory, and symlink inputs fail.
- Timestamp parsing requires a timezone. UTC `Z`, `+08:00`, pre-signing time,
  and exact expiry boundaries have direct coverage.

## Verification

- Python 3.14.4: requested unittest command, 11 tests, OK; ResourceWarning
  promoted to error and none were emitted.
- Python 3.9.6: requested unittest command, 11 tests, OK; ResourceWarning
  promoted to error and none were emitted.
