import hashlib
import tempfile
import unittest
from pathlib import Path

try:
    import _test_env  # noqa: F401
except ImportError:
    import tests._test_env  # noqa: F401

from core.checksums import (
    get_registered_url_sha256,
    parse_sha256sums_text,
    register_release_asset_hashes,
    register_url_sha256,
    verify_file_sha256,
)


class ChecksumVerificationTests(unittest.TestCase):
    def test_parse_sha256sums_and_verify_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "runtime.zip"
            payload = b"silentvoice-runtime-binary"
            p.write_bytes(payload)
            digest = hashlib.sha256(payload).hexdigest()

            parsed = parse_sha256sums_text(
                f"{digest} *release_assets/omnivoice-runtime-win-vulkan-x64.zip\n"
            )
            self.assertEqual(parsed.get("omnivoice-runtime-win-vulkan-x64.zip"), digest)

            verify_file_sha256(p, f"sha256:{digest}")
            with self.assertRaises(RuntimeError):
                verify_file_sha256(p, "0" * 64)

    def test_register_release_asset_hashes_from_github_digest(self) -> None:
        digest = "a" * 64
        url = "https://example.invalid/runtime.zip"
        register_release_asset_hashes(
            {
                "assets": [
                    {
                        "name": "runtime.zip",
                        "browser_download_url": url,
                        "digest": f"sha256:{digest}",
                    }
                ]
            }
        )
        self.assertEqual(get_registered_url_sha256(url), digest)
        register_url_sha256("https://example.invalid/manual.zip", digest.upper())
        self.assertEqual(get_registered_url_sha256("https://example.invalid/manual.zip"), digest)


if __name__ == "__main__":
    unittest.main()
