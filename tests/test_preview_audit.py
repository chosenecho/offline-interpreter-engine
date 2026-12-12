import hashlib
import io
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from audit_preview import scan, verify_archive, verify_directory
from package_preview import verify_runtime_lock


def archive(name, payload):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(name, payload)
    return data.getvalue()


class PreviewAuditTest(unittest.TestCase):
    def test_gate_checks_nested_archives(self):
        for name, data in (("traces/sample.pcm", b"audio"), ("model.onnx", b"weights"),
                           ("key.p12", b"key"), ("nested.txt", b"-----BEGIN " + b"PRIVATE KEY-----"),
                           ("../outside", b"bad"), ("C:/outside", b"bad")):
            with self.subTest(name=name), self.assertRaises(ValueError):
                scan("sdk.aar", archive("classes.jar", archive(name, data)))
        content = io.BytesIO()
        with tarfile.open(mode="w:gz", fileobj=content) as t:
            entry = tarfile.TarInfo("package/secret.jks")
            t.addfile(entry)
        with self.assertRaises(ValueError):
            scan("sdk.har", content.getvalue())

    def test_unsigned_samples_only(self):
        sample = archive("classes.dex", b"unsigned")
        scan("sample.apk", sample)
        for extension, payload in ((".apk", sample + b"APK Sig Block 42"),
                                   (".hap", sample + b"<hap sign block>"),
                                   (".apk", archive("META-INF/CERT.RSA", b"cert"))):
            with self.assertRaises(ValueError):
                scan("app" + extension, payload)

    def test_no_local_build_paths(self):
        for path in (b"D:/build/llama.cpp/a.c", b"C:\\" + b"Users\\" + b"dev\\sample",
                     b"/home/dev/sample", b"/mnt/c/checkout/a.c"):
            with self.assertRaises(ValueError):
                scan("sdk.so", b"\x7fELF\0" + path)
        scan("sdk.so", b"\x7fELF\0llama.cpp/ggml/a.c\0https://example.org/x")

    def test_manifest_covers_exact_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "v0.1.0-alpha"
            root.mkdir()
            (root / "LICENSE").write_bytes(b"example")
            manifest = hashlib.sha256(b"example").hexdigest() + "  LICENSE\n"
            (root / "SHA256SUMS").write_text(manifest)
            self.assertEqual(verify_directory(root), 1)
            package = root.parent / "preview.zip"
            with zipfile.ZipFile(package, "w") as z:
                for f in root.iterdir():
                    z.write(f, root.name + "/" + f.name)
            self.assertEqual(verify_archive(package), 1)
            with zipfile.ZipFile(package, "a") as z:
                z.writestr(root.name + "/unexpected.txt", b"extra")
            with self.assertRaises(ValueError):
                verify_archive(package)
            (root / "LICENSE").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                verify_directory(root)
            (root / "SHA256SUMS").write_text(manifest * 2)
            with self.assertRaises(ValueError):
                verify_directory(root)

    def test_runtime_and_toolchain_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            notice = root / "notice"
            notice.write_bytes(b"original")
            lock = dict(llamaCommit="pin", ndk="ndk", ohosNative="ohos",
                        noticeSha256={"notice": hashlib.sha256(notice.read_bytes()).hexdigest()},
                        librarySha256={"lib.so": "hash"})
            sdk = {"lib.so": {"sha256": "hash"}}
            def check(platform="ohos"):
                verify_runtime_lock(lock, sdk, root, "pin", "ndk", platform)
            check()
            with self.assertRaises(ValueError):
                check("other")
            sdk["lib.so"]["sha256"] = "other"
            with self.assertRaises(ValueError):
                check()
            sdk["lib.so"]["sha256"] = "hash"
            notice.write_bytes(b"modified")
            with self.assertRaises(ValueError):
                check()
            notice.write_bytes(b"original")
            (root / "unreviewed").write_bytes(b"additional notice")
            with self.assertRaisesRegex(ValueError, "Notice set"):
                check()
            (root / "unreviewed").unlink()
            notice.unlink()
            with self.assertRaisesRegex(ValueError, "Notice set"):
                check()
