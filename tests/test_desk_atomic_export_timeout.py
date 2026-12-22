from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import subprocess
import unittest

from tools.desk_atomic_export import _converted_event


class ConverterTimeoutTests(unittest.TestCase):
    def test_converter_timeout_returns_stable_error(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "tools").mkdir()
            (root / "tools" / "desk_auto_reports.py").write_text("# candidate stub\n")
            with patch(
                "tools.desk_atomic_export.subprocess.run",
                side_effect=subprocess.TimeoutExpired(["python"], 60),
            ):
                with self.assertRaisesRegex(ValueError, "candidate converter timed out"):
                    _converted_event(root, "codex", {"source_provider": "codex"}, "owner")


if __name__ == "__main__":
    unittest.main()
