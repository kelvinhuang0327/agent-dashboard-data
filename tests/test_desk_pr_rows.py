import json
import unittest

from tools.desk_pr_rows import _pull_row, collect, load_previous, load_repos, serialize


def pull(number, state="OPEN", *, updated="2026-12-22T10:11:12Z", merged_at=None,
         draft=False, mergeable="MERGEABLE", check_state=None):
    rollup = None if check_state is None else {"state": check_state, "contexts": {"totalCount": 1}}
    return {
        "number": number,
        "title": f"Synthetic pull {number}",
        "state": state,
        "isDraft": draft,
        "headRefOid": f"{number:040x}",
        "updatedAt": updated,
        "mergedAt": merged_at,
        "mergeable": mergeable,
        "statusCheckRollup": rollup,
    }


def document(rows, repos=None):
    repo_rows = rows
    return {
        "format": 1,
        "source": "GitHub PR",
        "repos": repos or [{"repo": "SyntheticOne", "status": "ok", "count": len(repo_rows),
                            "read_at": "2026-12-25T10:00:00Z"}],
        "rows": repo_rows,
    }


def row_for(name, value):
    return _pull_row(name, value)


def page(rows, total_count, *, has_next=False, cursor=None):
    return {"rows": rows, "has_next": has_next, "cursor": cursor, "total_count": total_count}


class DeskPullRequestRowsTests(unittest.TestCase):
    def test_repository_names_come_from_private_source_file(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path

        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            source = folder / "pr-sources.json"
            source.write_text('{"format": 1, "repos": ["SyntheticRepo"]}')
            source.chmod(0o600)
            self.assertEqual(load_repos(folder), ("SyntheticRepo",))
            source.chmod(0o644)
            with self.assertRaises(ValueError):
                load_repos(folder)

    def test_invalid_repository_source_format_is_rejected(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path

        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            source = folder / "pr-sources.json"
            source.write_text('{"format": 2, "repos": ["SyntheticRepo"]}')
            source.chmod(0o600)
            with self.assertRaises(ValueError):
                load_repos(folder)

    def test_indented_previous_json_remains_readable(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path

        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            previous = document([])
            source = folder / "pr-rows.json"
            source.write_text(json.dumps(previous, indent=2), encoding="utf-8")
            source.chmod(0o600)

            self.assertEqual(load_previous(folder), previous)

    def test_incremental_pages_only_the_repo_without_an_existing_overlap(self):
        old_one = row_for("SyntheticOne", pull(1, check_state="SUCCESS"))
        old_two = row_for("SyntheticTwo", pull(2, check_state="SUCCESS"))
        previous = document([old_one, old_two], [
            {"repo": "SyntheticOne", "status": "ok", "count": 1, "read_at": "2026-12-25T10:00:00Z"},
            {"repo": "SyntheticTwo", "status": "ok", "count": 1, "read_at": "2026-12-25T10:00:00Z"},
        ])
        calls = []

        def page_fetch(names, cursors, firsts, mode):
            calls.append((tuple(names), dict(cursors), dict(firsts), mode))
            if mode == "all" and cursors["SyntheticOne"] is None:
                return {
                    "SyntheticOne": page([pull(3)], 2, has_next=True, cursor="one-next"),
                    "SyntheticTwo": page([pull(2)], 1),
                }
            if mode == "all":
                return {"SyntheticOne": page([pull(1)], 2, has_next=True, cursor="one-next-2")}
            return {"SyntheticOne": page([pull(1), pull(3)], 2),
                    "SyntheticTwo": page([pull(2)], 1)}

        result = collect(("SyntheticOne", "SyntheticTwo"), previous, page_fetch_fn=page_fetch,
                         now_fn=lambda: "2026-12-26T10:00:00Z")

        self.assertEqual(calls[0][0], ("SyntheticOne", "SyntheticTwo"))
        self.assertEqual(calls[1][0], ("SyntheticOne",))
        self.assertEqual(calls[0][2], {"SyntheticOne": 25, "SyntheticTwo": 25})
        self.assertEqual(calls[-1][3], "open")
        self.assertEqual({row["code"] for row in result["rows"] if row["repo"] == "SyntheticOne"},
                         {"pr-1", "pr-3"})
        self.assertEqual([repo["read_at"] for repo in result["repos"]],
                         ["2026-12-26T10:00:00Z"] * 2)

    def test_full_read_paginates_all_pull_requests(self):
        calls = []

        def page_fetch(names, cursors, firsts, mode):
            calls.append((mode, cursors["SyntheticOne"], firsts["SyntheticOne"]))
            if mode == "all" and cursors["SyntheticOne"] is None:
                return {"SyntheticOne": page([pull(1)], 2, has_next=True, cursor="next")}
            if mode == "all":
                return {"SyntheticOne": page([pull(2, "MERGED", merged_at="2026-12-23T00:00:00Z")], 2)}
            return {"SyntheticOne": page([pull(1, check_state="SUCCESS")], 1)}

        result = collect(("SyntheticOne",), full=True, page_fetch_fn=page_fetch,
                         now_fn=lambda: "2026-12-26T10:00:00Z")

        self.assertEqual(calls[:2], [("all", None, 100), ("all", "next", 100)])
        merged = next(row for row in result["rows"] if row["code"] == "pr-2")
        self.assertEqual((merged["pr_state"], merged["state"], merged["acceptance_eligible"]),
                         ("merged", "unknown", False))

    def test_open_to_merged_transition_replaces_the_old_row(self):
        old = row_for("SyntheticOne", pull(4, check_state="SUCCESS"))
        previous = document([old])

        def page_fetch(names, cursors, firsts, mode):
            if mode == "all":
                return {"SyntheticOne": page([pull(4, "MERGED", merged_at="2026-12-26T09:00:00Z")], 1)}
            return {"SyntheticOne": page([], 0)}

        result = collect(("SyntheticOne",), previous, page_fetch_fn=page_fetch,
                         now_fn=lambda: "2026-12-26T10:00:00Z")
        merged = result["rows"][0]
        self.assertEqual((merged["pr_state"], merged["state"], merged["observed"]),
                         ("merged", "unknown", "2026-12-26T09:00:00Z"))

    def test_one_repo_failure_keeps_its_old_rows_and_success_time(self):
        old_one = row_for("SyntheticOne", pull(1, check_state="SUCCESS"))
        old_two = row_for("SyntheticTwo", pull(2, check_state="SUCCESS"))
        previous = document([old_one, old_two], [
            {"repo": "SyntheticOne", "status": "ok", "count": 1, "read_at": "2026-12-25T10:00:00Z"},
            {"repo": "SyntheticTwo", "status": "ok", "count": 1, "read_at": "2026-12-25T11:00:00Z"},
        ])

        def page_fetch(names, cursors, firsts, mode):
            if mode == "all":
                return {
                    "SyntheticOne": page([pull(1, updated="2026-12-26T09:00:00Z")], 1),
                    "SyntheticTwo": None,
                }
            return {"SyntheticOne": page([pull(1, updated="2026-12-26T09:00:00Z")], 1)}

        result = collect(("SyntheticOne", "SyntheticTwo"), previous, page_fetch_fn=page_fetch,
                         now_fn=lambda: "2026-12-26T10:00:00Z")
        failed = next(repo for repo in result["repos"] if repo["repo"] == "SyntheticTwo")
        preserved = next(row for row in result["rows"] if row["repo"] == "SyntheticTwo")
        self.assertEqual((failed["status"], failed["read_at"]), ("failed", "2026-12-25T11:00:00Z"))
        self.assertEqual(preserved, old_two)

    def test_live_check_change_is_seen_even_when_updated_at_is_unchanged(self):
        old = row_for("SyntheticOne", pull(7, check_state="SUCCESS"))
        previous = document([old])

        def page_fetch(names, cursors, firsts, mode):
            if mode == "all":
                return {"SyntheticOne": page([pull(7, check_state="SUCCESS")], 1)}
            return {"SyntheticOne": page([pull(7, check_state="FAILURE")], 1)}

        result = collect(("SyntheticOne",), previous, page_fetch_fn=page_fetch,
                         now_fn=lambda: "2026-12-26T10:00:00Z")
        current = result["rows"][0]
        self.assertEqual(current["updated_at"], old["updated_at"])
        self.assertEqual((current["checks"], current["owner_action_required"]), ("fail", False))

    def test_live_status_fields_and_action_rule(self):
        ready = row_for("SyntheticOne", pull(8, check_state="SUCCESS"))
        no_checks = row_for("SyntheticOne", pull(9, mergeable="MERGEABLE"))
        draft = row_for("SyntheticOne", pull(10, draft=True, check_state="SUCCESS"))
        conflict = row_for("SyntheticOne", pull(11, mergeable="CONFLICTING", check_state="SUCCESS"))
        self.assertEqual((ready["pr_state"], ready["checks"], ready["mergeable"], ready["owner_action_required"]),
                         ("open", "pass", "yes", True))
        self.assertEqual((no_checks["checks"], no_checks["owner_action_required"]), ("none", True))
        self.assertEqual((draft["pr_state"], draft["owner_action_required"]), ("draft", False))
        self.assertEqual((conflict["mergeable"], conflict["owner_action_required"]), ("conflict", False))

    def test_serialization_is_byte_stable(self):
        value = row_for("SyntheticOne", pull(1, check_state="SUCCESS"))
        value_doc = document([value])
        serialized = serialize(value_doc)
        self.assertEqual(serialized, serialize(json.loads(serialized)))
        self.assertTrue(serialized.endswith(b"\n"))
        self.assertNotIn(b"\n ", serialized)

    def test_incremental_continues_past_changed_known_row_and_refreshes_later_merge(self):
        previous_rows = [row_for("SyntheticOne", pull(number)) for number in (1, 2)]
        previous = document(previous_rows)
        calls = []

        def page_fetch(names, cursors, firsts, mode):
            calls.append((mode, cursors["SyntheticOne"]))
            if mode == "all" and cursors["SyntheticOne"] is None:
                return {"SyntheticOne": page([
                    pull(3, updated="2026-12-26T09:00:00Z"),
                    pull(1, updated="2026-12-26T09:00:00Z"),
                ], 3, has_next=True, cursor="next")}
            if mode == "all":
                return {"SyntheticOne": page([
                    pull(2, "MERGED", updated="2026-12-26T09:00:00Z",
                         merged_at="2026-12-26T09:00:00Z"),
                ], 3)}
            return {"SyntheticOne": page([
                pull(1, updated="2026-12-26T09:00:00Z"),
                pull(3, updated="2026-12-26T09:00:00Z"),
            ], 2)}

        result = collect(("SyntheticOne",), previous, page_fetch_fn=page_fetch,
                         now_fn=lambda: "2026-12-26T10:00:00Z")

        self.assertEqual(calls[:2], [("all", None), ("all", "next")])
        merged = next(row for row in result["rows"] if row["code"] == "pr-2")
        self.assertEqual((merged["pr_state"], merged["merged_at"]),
                         ("merged", "2026-12-26T09:00:00Z"))
        self.assertEqual(result["repos"][0]["status"], "ok")

    def test_count_and_open_state_mismatch_triggers_full_recovery(self):
        actual = [pull(number, updated="2026-12-26T09:00:00Z",
                       state="MERGED" if number <= 3 or number > 20 else "OPEN",
                       merged_at="2026-12-26T09:00:00Z" if number <= 3 or number > 20 else None)
                  for number in range(1, 26)]
        cached = [row_for("SyntheticOne", pull(number)) for number in range(1, 21)]
        previous = document(cached)
        calls = []

        def page_fetch(names, cursors, firsts, mode):
            calls.append((mode, firsts["SyntheticOne"], cursors["SyntheticOne"]))
            if mode == "all" and firsts["SyntheticOne"] == 25 and cursors["SyntheticOne"] is None:
                # Five rows are absent from cache. Three cached rows have stale open state.
                return {"SyntheticOne": page([actual[0], actual[1], actual[2], pull(20)], 25,
                                              has_next=True, cursor="incremental-next")}
            if mode == "all" and firsts["SyntheticOne"] == 25:
                return {"SyntheticOne": page([], 25)}
            if mode == "all":
                return {"SyntheticOne": page(actual, 25)}
            return {"SyntheticOne": page([row for row in actual if row["state"] == "OPEN"], 17)}

        recovered = collect(("SyntheticOne",), previous, page_fetch_fn=page_fetch,
                            now_fn=lambda: "2026-12-26T10:00:00Z")
        full = collect(("SyntheticOne",), previous, full=True, page_fetch_fn=page_fetch,
                       now_fn=lambda: "2026-12-26T10:00:00Z")

        self.assertEqual(len(cached), previous["repos"][0]["count"])
        self.assertEqual(calls.count(("all", 100, None)), 2)
        self.assertEqual(recovered, full)
        self.assertEqual(len(recovered["rows"]), 25)
        self.assertTrue(all(row["pr_state"] == "merged" for row in recovered["rows"][:3]))

    def test_persisting_full_read_mismatch_fails_and_keeps_cached_rows(self):
        old = row_for("SyntheticOne", pull(1, check_state="SUCCESS"))
        previous = document([old])

        def page_fetch(names, cursors, firsts, mode):
            if mode == "all":
                return {"SyntheticOne": page([], 2)}
            return {"SyntheticOne": page([pull(1, check_state="FAILURE")], 1)}

        result = collect(("SyntheticOne",), previous, page_fetch_fn=page_fetch,
                         now_fn=lambda: "2026-12-26T10:00:00Z")

        self.assertEqual(result["repos"][0]["status"], "failed")
        self.assertEqual(result["repos"][0]["read_at"], previous["repos"][0]["read_at"])
        self.assertEqual(result["rows"], [old])


if __name__ == "__main__":
    unittest.main()
