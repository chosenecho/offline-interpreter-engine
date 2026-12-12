import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
import zipfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import mobile_notices as notices
import prepare_ohos_runtime as ort


class NoticesTest(unittest.TestCase):
    def test_complete_notices_match_the_lock(self):
        lock = json.loads((ROOT / "third_party/mobile-runtime-lock.json").read_text())
        usage = set(notices.COMMON + notices.EXTRAS["android"] + notices.EXTRAS["ohos"])
        self.assertEqual(usage, set(lock["noticeSha256"]) - {"ndk.txt", "ndk-toolchain.txt", "ohos-native.txt"})
        for name in usage:
            normalized = (ROOT / "third_party/notices" / name).read_bytes().replace(b"\r\n", b"\n")
            self.assertEqual(hashlib.sha256(normalized).hexdigest(), lock["noticeSha256"][name])

    def test_platform_scope_and_packaged_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdk = Path(tmp)
            for filename in ("NOTICE", "NOTICE.toolchain", "NOTICE.txt"):
                (sdk / filename).write_bytes(b"Test toolchain " + filename.encode() + b"\r\n")
            for platform in ("android", "ohos"):
                data = notices.render(platform, sdk)
                self.assertIn((ROOT / "LICENSE").read_bytes().replace(b"\r\n", b"\n"), data)
                for name in notices.TOOLCHAIN[platform]:
                    self.assertIn((sdk / name).read_bytes(), data)
                self.assertEqual(b"ort-ohos-1.16.3.txt" in data, platform == "ohos")
                self.assertEqual(b"ort-android-1.22.0.txt" in data, platform == "android")
                for ext, (target, member) in notices.MEMBERS.items():
                    if platform != target:
                        continue
                    package = sdk / ("sample" + ext)
                    if ext == ".har":
                        with tarfile.open(package, "w:gz") as har:
                            info = tarfile.TarInfo(member)
                            info.size = len(data)
                            har.addfile(info, io.BytesIO(data))
                    else:
                        with zipfile.ZipFile(package, "w") as z:
                            z.writestr(member, data)
                    notices.verify(platform, data, package)
                    for changed in (data[:-1], data[:-1] + b"!"):
                        with self.assertRaisesRegex(ValueError, "[Nn]otice"):
                            notices.verify(platform, changed, package)

    def test_archive_pin_and_ort_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            files = {"LICENSE": "notices/onnxruntime.txt", "ThirdPartyNotices.txt": "notices/ort-ohos-1.16.3.txt",
                     "include/onnxruntime_c_api.h": "onnxruntime_c_api.h"}
            stem = f"onnxruntime-ohos-arm64-v8a-{ort.VERSION}"
            url = f"{ort.BASE}/{stem}.zip"
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr(stem + "/VERSION_NUMBER", ort.VERSION)
                z.writestr(stem + "/GIT_COMMIT_ID", "commit")
                z.writestr(stem + "/lib/libonnxruntime.so", b"runtime")
                for src, local in files.items():
                    z.writestr(stem + "/" + src, src + "\n")
                    (base / local).parent.mkdir(parents=True, exist_ok=True)
                    (base / local).write_bytes(src.encode() + b"\r\n")
            raw = buf.getvalue()
            lock = {"upstreamSha256": {url: hashlib.sha256(raw).hexdigest()}, "ohosOrtCommit": "commit",
                    "librarySha256": {"ohos/arm64-v8a/libonnxruntime.so": hashlib.sha256(b"runtime").hexdigest()}}
            self.assertEqual(ort.checked_library(raw, "arm64-v8a", lock, base), b"runtime")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                ort.checked_library(raw + b"changed", "arm64-v8a", lock, base)
            with self.assertRaisesRegex(ValueError, "commit"):
                ort.checked_library(raw, "arm64-v8a", dict(lock, ohosOrtCommit="other"), base)
            (base / "onnxruntime_c_api.h").write_bytes(b"wrong header")
            with self.assertRaisesRegex(ValueError, "onnxruntime_c_api.h"):
                ort.checked_library(raw, "arm64-v8a", lock, base)

    def test_corrupt_cache_never_overwrites_output_or_fetches(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(ort, "urlopen") as fetch:
            base = Path(tmp)
            cached = base / f"onnxruntime-ohos-x86_64-{ort.VERSION}.zip"
            cached.write_bytes(b"bad")
            artifact = base / "library.so"
            artifact.write_bytes(b"old")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                ort.stage(base, "x86_64", artifact)
            self.assertEqual(artifact.read_bytes(), b"old")
            fetch.assert_not_called()
