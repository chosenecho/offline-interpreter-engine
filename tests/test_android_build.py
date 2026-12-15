import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import build


class AndroidBuildTest(unittest.TestCase):
    def configure(self, root, *options, platform="android"):
        argv = ["build.py", platform, "--sdk", root, "--llama", root, "--out", root, *options]
        with patch.object(sys, "argv", argv), patch.object(build.subprocess, "run") as run, \
                patch.object(build, "check_elf"), contextlib.redirect_stdout(io.StringIO()):
            build.main()
        return run.call_args_list[0].args[0]

    def test_separate_generic_and_optimized_caches(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "kai").mkdir()
            fast = self.configure(root, "--kleidi", "--kleidi-source", root)
            base = self.configure(root)
            self.assertEqual(fast[fast.index("-B") + 1].name, "Release-kleidi")
            self.assertEqual(base[base.index("-B") + 1].name, "Release")
            self.assertIn("-DGGML_CPU_KLEIDIAI=ON", fast)
            self.assertFalse(any("KLEIDIAI" in str(arg) or "-march=" in str(arg) for arg in base))

    def test_invalid_options(self):
        with tempfile.TemporaryDirectory() as root:
            both = ["--kleidi", "--kleidi-source", root]
            for platform, args in [("ohos", both), ("android", [*both, "--abi", "x86_64"]),
                                   ("android", both[:1]), ("android", both[1:]), ("android", both)]:
                with self.subTest(platform=platform, args=args), contextlib.redirect_stderr(io.StringIO()), \
                        self.assertRaises(SystemExit) as error:
                    self.configure(root, *args, platform=platform)
                self.assertEqual(error.exception.code, 2)
