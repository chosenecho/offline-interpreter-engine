import hashlib
import io
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from audit_preview import verify_archive, verify_directory
from package_preview import write_archive, write_delivery
from package_source import SOURCE
from prepare_samples import AAR, HAR, PREFIX, prepare


def make_preview(path, tamper=False):
    # Use the real consumer templates. Do not require a local SDK build.
    files = {name: b"fixture\n" for name in ("LICENSE", "REVISION", "native-dependencies.json")}
    for name in ("android/settings.gradle", "android/sample/build.gradle",
                 "android/sample/src/main/AndroidManifest.xml",
                 "android/sample/src/main/java/org/offlineinterpreter/demo/MainActivity.kt",
                 "harmony/sample/entry/src/main/ets/pages/Index.ets",
                 "harmony/sample/entry/oh-package.json5", "THIRD_PARTY_NOTICES.md",
                 "third_party/mobile-runtime-lock.json", "cmake/llama-revision.txt",
                 "models/README.md", "models/manifest.json", "tools/check_models.py",
                 "tools/prepare_models.py", "tools/export_qwen3_asr.py", "src/core_session.cpp"):
        files["source/" + name] = (ROOT / name).read_bytes()
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr("AndroidManifest.xml", b"test")
    files[AAR] = data.getvalue()
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.comment = files["REVISION"].strip()
        z.writestr("offline-interpreter-engine/LICENSE", files["LICENSE"])
    files["source.zip"] = data.getvalue()
    for variant in ("", "kleidiai/"):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w") as t:
            t.addfile(tarfile.TarInfo("package/" + variant + "Index.ets"))
        files[variant + HAR] = data.getvalue()
    checks = "".join(f"{hashlib.sha256(v).hexdigest()}  {k}\n" for k, v in files.items())
    if tamper:
        files["REVISION"] = b"changed\n"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(PREFIX + "SHA256SUMS", checks)
        for name, content in files.items():
            z.writestr(PREFIX + name, content)
    return files


class SampleProjectTest(unittest.TestCase):
    def test_delivery_archives_use_same_inputs_and_revision(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            inputs = make_preview(root / "in.zip")
            with zipfile.ZipFile(root / "in.zip") as src:
                src.extractall(root)
            stage, delivery = root / PREFIX, root / "delivery"
            write_delivery(stage, delivery)
            self.assertEqual(len(list(delivery.iterdir())), 6)
            self.assertEqual((delivery / SOURCE).read_bytes(), inputs["source.zip"])
            self.assertEqual((delivery / (SOURCE + ".sha256")).read_text(),
                             f"{hashlib.sha256(inputs['source.zip']).hexdigest()}  {SOURCE}\n")
            for samples, filename in ((False, "offline-interpreter-engine-v0.1.0-alpha.zip"),
                                      (True, "offline-interpreter-samples-v0.1.0-alpha.zip")):
                path = delivery / filename
                self.assertGreater(verify_archive(path, samples=samples), 10)
                with self.assertRaises(ValueError):
                    verify_archive(path, samples=not samples)
                self.assertEqual((delivery / (filename + ".sha256")).read_text(),
                                 f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {filename}\n")
                with zipfile.ZipFile(path) as z:
                    folder = "offline-interpreter-samples/" if samples else PREFIX
                    self.assertEqual(z.read(folder + "REVISION"), inputs["REVISION"])
                    self.assertEqual(z.read(folder + ("harmony/entry/libs/" if samples else "") + HAR),
                                     inputs[HAR])
            # A second write to a fresh path must not depend on filesystem timestamps.
            (stage / "REVISION").touch()
            write_archive(stage, root / "repeat.zip")
            self.assertEqual((root / "repeat.zip").read_bytes(),
                             (delivery / "offline-interpreter-engine-v0.1.0-alpha.zip").read_bytes())

    def test_archive_rejects_changed_staging_tree(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            make_preview(root / "in.zip", tamper=True)
            with zipfile.ZipFile(root / "in.zip") as src:
                src.extractall(root)
            with self.assertRaisesRegex(ValueError, "SHA256SUMS"):
                write_archive(root / PREFIX, root / "bad.zip")
            self.assertFalse((root / "bad.zip").exists())

    def test_consumer_inputs_and_both_abis(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            preview = base / "local.zip"
            inputs = make_preview(preview)
            for optimized in (False, True):
                out = base / ("arm64" if optimized else "portable")
                prepare(preview, out, optimized)
                self.assertGreater(verify_directory(out), 10)
                self.assertEqual((out / "android/sample/libs" / AAR).read_bytes(), inputs[AAR])
                self.assertEqual((out / "harmony/entry/libs" / HAR).read_bytes(),
                                 inputs[("kleidiai/" if optimized else "") + HAR])
                self.assertIn("libs/" + AAR, (out / "android/sample/build.gradle").read_text())
                self.assertNotIn('":sdk"', (out / "android/settings.gradle").read_text())
                self.assertFalse(any(out.rglob("*.cpp")))
                with self.assertRaises(FileExistsError):
                    prepare(preview, out)
                verify_directory(out)

    def test_bad_preview_never_creates_project(self):
        with tempfile.TemporaryDirectory() as temp:
            preview, out = Path(temp) / "local.zip", Path(temp) / "new"
            make_preview(preview, tamper=True)
            with self.assertRaisesRegex(ValueError, "SHA256SUMS"):
                prepare(preview, out)
            self.assertFalse(out.exists())
