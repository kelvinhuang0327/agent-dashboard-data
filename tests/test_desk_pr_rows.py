import json
import subprocess
import unittest

from tools.desk_pr_rows import _fetch_repo, collect, load_repos, serialize


def pull(number, state="OPEN", merged_at=None):
    return {
        "number": number,
        "title": f"Synthetic pull {number}",
        "state": state.lower(),
        "head": {"sha": f"{number:040x}"},
        "updated_at": "2026-12-22T10:11:12Z",
        "merged_at": merged_at,
    }


def completed(stdout):
    output = "\n".join(json.dumps(page) for page in stdout)
    return subprocess.CompletedProcess([], 0, stdout=output, stderr="")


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

    def test_paginates_and_keeps_duplicate_pull_once(self):
        commands = []
        first = pull(3)
        second = pull(4)

        def fake_run(command, **_kwargs):
            commands.append(command)
            return completed([[first], [first, second]])

        rows = _fetch_repo("SyntheticOne", fake_run, gh_binary="synthetic-gh")

        self.assertEqual([row["code"] for row in rows], ["pr-3", "pr-4"])
        self.assertIn("--paginate", commands[0])
        self.assertIn("--jq", commands[0])
        self.assertIn("state=all&per_page=100", commands[0][-1])

    def test_single_repo_failure_does_not_hide_other_repo(self):
        def fake_fetch(name):
            if name == "SyntheticOne":
                raise RuntimeError("synthetic read failure")
            return [row_for("SyntheticTwo", pull(5))]

        document = collect(("SyntheticOne", "SyntheticTwo"), fake_fetch)

        self.assertEqual(document["repos"], [
            {"repo": "SyntheticOne", "status": "failed", "count": None, "error": "read_failed"},
            {"repo": "SyntheticTwo", "status": "ok", "count": 1},
        ])
        self.assertEqual([row["code"] for row in document["rows"]], ["pr-5"])

    def test_closed_unmerged_is_unknown_and_not_in_acceptance_denominator(self):
        rows = collect(("SyntheticOne",), lambda _: [row_for("SyntheticOne", pull(9, "CLOSED"))])["rows"]

        self.assertEqual(rows[0]["state"], "unknown")
        self.assertEqual(rows[0]["kind"], "pr")
        self.assertFalse(rows[0]["acceptance_eligible"])
        self.assertIsNone(rows[0]["executor"])
        self.assertIsNone(rows[0]["platform"])
        self.assertIsNone(rows[0]["model"])

    def test_merged_is_reported_but_not_accepted(self):
        merged = "2026-12-22T11:00:00Z"
        rows = collect(("SyntheticOne",), lambda _: [row_for("SyntheticOne", pull(10, "CLOSED", merged))])["rows"]

        self.assertEqual(rows[0]["state"], "reported")
        self.assertEqual(rows[0]["observed"], merged)
        self.assertFalse(rows[0]["acceptance_eligible"])

    def test_serialization_is_byte_stable(self):
        document = collect(("SyntheticOne",), lambda _: [row_for("SyntheticOne", pull(1))])

        self.assertEqual(serialize(document), serialize(document))


def row_for(name, value):
    class OnePageRun:
        def __call__(self, _command, **_kwargs):
            return completed([[value]])

    return _fetch_repo(name, OnePageRun(), gh_binary="synthetic-gh")[0]


if __name__ == "__main__":
    unittest.main()
