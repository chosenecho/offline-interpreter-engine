"""Opt-in clean HAR integration test. Requires DevEco and built arm64 SDK libraries."""
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest


@unittest.skipUnless(os.environ.get("OI_TEST_HAR") == "1", "set OI_TEST_HAR=1 for DevEco builds")
class HarBuildTest(unittest.TestCase):
    def test_clean_adaptive_and_portable_switch(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            for name in ("harmony", "third_party/notices"):
                shutil.copytree(root / name, stage / name,
                                ignore=shutil.ignore_patterns("build", "sample", "validation", "oh_modules",
                                                              ".hvigor", ".idea", ".cxx", "x86_64"))
            for name in ("LICENSE", "cmake/llama-revision.txt", "tools/mobile_notices.py"):
                dest = stage / name
                dest.parent.mkdir(exist_ok=True)
                shutil.copyfile(root / name, dest)
            for index, adaptive in enumerate((True, False, True, True, False)):
                if index == 4:
                    # Also exercise a portable build without a previous staging directory.
                    (stage / "harmony/build").rename(stage / "adaptive-build")
                cmd = ["pwsh", "-NoProfile", "-File", str(stage / "harmony/build_har.ps1"),
                       "-Targets", "arm64-v8a"]
                if adaptive:
                    cmd.append("-AdaptiveArm")
                subprocess.run(cmd, check=True)
                with tarfile.open(stage / "harmony/build/offline-interpreter.har") as har:
                    self.assertEqual("package/libs/arm64-v8a/liboffline_ai_kleidi.so" in har.getnames(), adaptive)
            (stage / "harmony/sdk/libs/arm64-v8a/liboffline_ai_kleidi.so").unlink()
            missing = subprocess.run([*cmd, "-AdaptiveArm"], capture_output=True)
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn(b"liboffline_ai_kleidi.so", missing.stderr)
