# HF1–HF4 adversarial findings

Scope: `feat/hf5-handoff-workflow-cli` at `f69ab0861a1aefdbdcac8764cc0f468d92d13057`. Tests use synthetic data and isolated temporary directories. Severity reflects impact if the stated attacker-controlled input reaches the boundary, not proof of deployment exposure. Seven independently grouped security weaknesses are reproduced below; the three additional validation gaps have no demonstrated end-to-end exploit here. The 14 expected-failure tests are variants, not 14 independent vulnerabilities. An expected failure means the safety assertion fails on this pin; an unexpected pass requires reclassifying the test after a fix.

## Resolution Status（已修補對照表）

Integrated on `feat/hf16-hardened-handoff-kit` (`fdb6c5f`). All 14 `@unittest.expectedFailure` markers in `tests/test_hf_adversarial_security.py` have been removed and promoted to active passing regression tests.

| # | Category | Finding | Regression Test(s) | Fix Commit | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | Security (High) | HF4: forged producer defeats independent review | `test_workflow_binds_claimed_producer_to_artifact_owner` | `e2874d1` (HF14C) | PASS |
| 2 | Security (High) | HF1: symlinked packet directory / trailing-slash symlink root | `test_task_directory_symlink_cannot_redirect_writes`, `test_symlink_root_with_trailing_slash_is_rejected` | `ae04938` (HF14A) | PASS |
| 3 | Security (High) | HF3: credential in findings leaks despite preview redaction | `test_secret_not_leaked_in_scan_findings` | `5f71ed8` (HF14B) | PASS |
| 4 | Security (High) | HF3: prompt-injection scan misses normalized/split instructions | `test_fullwidth_override_blocked_at_brief_boundary`, `test_single_zero_width_split_override_blocked`, `test_line_split_override_blocked` | `5f71ed8` (HF14B) | PASS |
| 5 | Security (High) | HF4: alias identity bypasses independence check | `test_aliases_cannot_self_review` | `e2874d1` (HF14C) | PASS |
| 6 | Security (Medium) | HF3: case-variant path is not masked | `test_case_variant_home_path_masked` | `5f71ed8` (HF14B) | PASS |
| 7 | Security (Medium) | HF2: invisible `stop_after` is accepted | `test_zero_width_only_stop_rejected` | `ae04938` (HF14A) | PASS |
| 8 | Validation Gap | HF1: newline ID accepted | `test_newline_id_is_rejected` | `ae04938` (HF14A) | PASS |
| 9 | Validation Gap | HF2/HF4: boolean accepted as integer `attempt` | `test_boolean_attempt_cannot_masquerade_as_int_in_transition`, `test_boolean_expected_attempt_rejected` | `ae04938` (HF14A), `e2874d1` (HF14C) | PASS |
| 10 | Validation Gap | HF4: duplicate `TARGET` keys silently overwrite | `test_duplicate_target_field_rejected` | `e2874d1` (HF14C) | PASS |

## Security weaknesses, ordered for HF9

1. **High — HF4: forged producer defeats independent review.** `test_workflow_binds_claimed_producer_to_artifact_owner` submits an output owned by `dot` and a review by `dot` that falsely declares `muse` as producer. The workflow accepts it and reaches `READY_FOR_HUMAN`; the emitted peer-review event still says `REPORTED`, not accepted. Preconditions: the attacker can submit a review and supply these actor strings. Minimal fix: in `submit_review`, compare the canonicalized `review["producer"]` to `target_entry["owner"]` before binding or any write; reject mismatch, and compare the reviewer to the verified owner. Identity authentication is a separate requirement; self-declared strings alone cannot establish independence.

2. **High — HF1: symlinked packet directory redirects artifact writes.** `test_task_directory_symlink_cannot_redirect_writes` redirects a task directory to another existing packet, where `record_artifact` writes the new artifact and updates that packet's manifest. `test_symlink_root_with_trailing_slash_is_rejected` also shows a root symlink evades `islink` with a trailing slash. Preconditions: attacker can place the symlink in the filesystem. Minimal fix: reject symlinks in every root/task path component, including the task directory, before reading or writing; avoid check/use races with directory descriptors and no-follow/exclusive opens. A simple `islink` precheck alone is insufficient against concurrent replacement.

3. **High — HF3: credential in findings leaks despite preview redaction.** `test_secret_not_leaked_in_scan_findings` shows `wrap_signal` returns the entire fake credential in `findings[].excerpt`, even though `sanitized_preview` masks it. The result can be stored and emitted by capture. Minimal fix: redact each excerpt before adding it to findings (and any other public diagnostic), e.g. `excerpt = redact(m.group(0))[:80]`; apply masking before truncation and never log original sensitive matches.

4. **High — HF3: prompt-injection scan misses normalized/split instructions.** `test_fullwidth_override_blocked_at_brief_boundary`, `test_single_zero_width_split_override_blocked`, and `test_line_split_override_blocked` each show `verify_brief_isolation` accepts a visibly equivalent override. The same scanner backs strict signal detection. This is a demonstrated detection bypass, not proof that a model executes it. Minimal fix: scan an additional NFKC-normalized, control/zero-width-stripped view with whitespace normalized, retain appropriate original-text checks, and treat detection as defense in depth rather than an execution boundary.

5. **High — HF4: alias identity bypasses independence check.** `test_aliases_cannot_self_review` accepts producer `claude` and reviewer `duet`, although the implementation maps `duet` to `claude`. Preconditions: aliases identify the same actor in the deployment; provider equality alone must not be assumed to mean identity equality for all users. Minimal fix: compare canonical, authenticated actor identifiers through an explicit identity/alias registry on both sides, in both binding and event conversion.

6. **Medium — HF3: case-variant path is not masked.** `test_case_variant_home_path_masked` returns `/users/alice/private.txt` verbatim in the preview. This matters on case-insensitive filesystems or when variants of the sensitive prefix occur. Minimal fix: use a case-insensitive path matcher for known prefixes, consistently in scan, preview and excerpts, and test filesystem-specific cases.

7. **Medium — HF2: invisible `stop_after` is accepted.** `test_zero_width_only_stop_rejected` passes a zero-width-only value through the nonempty check, leaving no visible stopping instruction. Minimal fix: reject values whose Unicode-normalized text contains no visible non-whitespace characters; apply the same validation to packet initialization and state parsing.

## Observed validation gaps; exploitation not established

- **HF1 newline ID:** `test_newline_id_is_rejected` shows `$` permits a terminal newline in `_check_id`. Use `ID_RE.fullmatch(value)` and equivalent full matches throughout; no path escape or downstream exploitation is established by this test.
- **HF2/HF4 boolean as integer:** `test_boolean_attempt_cannot_masquerade_as_int_in_transition` and `test_boolean_expected_attempt_rejected` show direct Python APIs accept `True` as attempt 1. The text parser rejects `True`; an untrusted typed caller is required for impact. Enforce `type(attempt) is int` and bounds on all relevant public APIs.
- **HF4 duplicate TARGET keys:** `test_duplicate_target_field_rejected` shows the last value silently wins. Actual binding still compares that selected value against expected values. Reject repeated/unknown TARGET keys while parsing; no binding bypass is established here.

## Blocked vectors and limits

The 21 ordinary passing tests cover traversal, slash/case/Unicode IDs, overwriting the same role/version, mixed-CRLF duplicate fields, numeric/whitespace header validation, DST-offset absolute-time comparison, agent publication, nested comments, role forgery, bidi controls, basic secret masking, and version/digest/self-review mismatches. They do not prove race safety, universal prompt-injection detection, or authenticated identity. All tests run locally; no real secrets or production paths are used.

## Minimal patch sketches for HF9

These show where to add checks, not a complete race-safe filesystem or identity implementation:

```diff
--- a/tools/handoff_workflow.py
+++ b/tools/handoff_workflow.py
@@
     target_entry = _find_manifest_entry(manifest, target_role, target_version)
+    if canonical_actor(review["producer"]) != canonical_actor(target_entry["owner"]):
+        raise WorkflowError("review producer differs from artifact owner")
+    if canonical_actor(review["reviewer"]) == canonical_actor(target_entry["owner"]):
+        raise WorkflowError("reviewer is the artifact owner")
```

`canonical_actor` must resolve authenticated identities using a maintained alias registry; the sketch does not provide authentication.

```diff
--- a/tools/untrusted_signals.py
+++ b/tools/untrusted_signals.py
@@
-            findings.append({"rule_id": rule_id, "severity": severity, "excerpt": m.group(0)[:80].replace("\\n", " ")})
+            findings.append({"rule_id": rule_id, "severity": severity, "excerpt": redact(m.group(0))[:80].replace("\\n", " ")})
```

Here `redact` must mask all sensitive values before truncating, including values appearing in different finding types. Scan a normalized view as described above as a separate change.
