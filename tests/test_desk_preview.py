import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from tools.desk_preview import validate_preview


class PreviewGuardTests(TestCase):
    def test_missing_or_changed_source_keeps_review_snapshot_from_replacement(self):
        with TemporaryDirectory() as temporary:
            folder = Path(temporary).resolve()
            file = folder / "repo-verdicts.json"
            file.write_text('{"example": true}')
            file.chmod(0o600)
            manifest = folder / "preview-sources.json"
            manifest.write_text(json.dumps({
                "format": 1,
                "sources": {file.name: hashlib.sha256(file.read_bytes()).hexdigest()},
                "protected": [{"repo": "Alpha", "code": "task-a", "state": "accepted"}],
            }))
            manifest.chmod(0o600)
            feed = {"rows": [{"repo": "Alpha", "code": "task-a", "state": "accepted"}]}
            validate_preview(folder, feed)
            with self.assertRaises(ValueError):
                validate_preview(folder, {"rows": [{"repo": "Alpha", "code": "task-a", "state": "registered"}]})
            file.write_text('{}')
            with self.assertRaises(ValueError):
                validate_preview(folder, feed)
            file.unlink()
            with self.assertRaises(OSError):
                validate_preview(folder, feed)

    def test_missing_guard_manifest_is_rejected_when_config_requires_it(self):
        with TemporaryDirectory() as temporary:
            folder = Path(temporary).resolve()
            config = folder / "repo-sources.json"
            config.write_text('{"preview_guard_required": true}')
            config.chmod(0o600)
            with self.assertRaises(ValueError):
                validate_preview(folder, {"rows": []})
