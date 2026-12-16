from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import replay


class ReplayTests(unittest.TestCase):
    def test_wrong_device(self):
        with patch.object(replay.subprocess, "check_output", return_value=b"other\nOI_EXIT=0") as call:
            with self.assertRaisesRegex(RuntimeError, "Unexpected device"):
                replay.run(SimpleNamespace(hdc="hdc", serial="selected"))
            self.assertEqual(call.call_count, 1)

    def test_failed_transfer_cleans_private_dir(self):
        commands = []

        def fake(argv, **kwargs):
            commands.append(argv)
            if argv[3] == "file":
                raise TimeoutError()
            if "marketname" in argv[-1]:
                return b"HUAWEI Mate 80 Pro\nOI_EXIT=0"
            return b"OI_EXIT=0"

        with tempfile.TemporaryDirectory() as temp, patch.object(replay.subprocess, "check_output", fake), \
                patch.object(replay, "check_elf"), patch.object(replay, "select_files", return_value=[]), \
                patch.object(replay, "sha", side_effect=lambda path: replay.FIXTURE_HASHES.get(path.name, "fake")):
            root = Path(temp)
            args = SimpleNamespace(hdc="hdc", serial="selected", out=root / "result",
                                   runtime=root / "libonnxruntime.so", models=root, probe=root / "probe")
            with self.assertRaises(TimeoutError):
                replay.run(args)
            remote = (args.out / "cleanup.ok").read_text()
            self.assertRegex(remote, r"^/data/local/tmp/oi-lab-[0-9a-f]{32}$")
            self.assertEqual(commands[-1][-1], f"rm -rf {remote} && test ! -e {remote}; echo OI_EXIT=$?")
