import hashlib
import importlib
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch


def _build_test_wheel(version: str, marker_value: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "edge_tts/__init__.py",
            f'from .version import __version__\nMARKER = {marker_value!r}\n',
        )
        zf.writestr(
            "edge_tts/version.py",
            f'__version__ = {version!r}\n',
        )
        zf.writestr(
            f"edge_tts-{version}.dist-info/METADATA",
            f"Metadata-Version: 2.4\nName: edge-tts\nVersion: {version}\n",
        )
    return buf.getvalue()


class EdgeUpdaterTests(unittest.TestCase):
    def test_wheel_auto_update_installs_newer_override_and_verifies_sha256(self) -> None:
        import core.edge_updater as eu

        with tempfile.TemporaryDirectory() as tmp:
            libs_dir = Path(tmp) / "py_libs"
            wheel_bytes = _build_test_wheel("99.1.0", "fresh_wheel_99")
            wheel_sha = hashlib.sha256(wheel_bytes).hexdigest()

            pypi_json = {
                "info": {"version": "99.1.0"},
                "urls": [
                    {
                        "packagetype": "sdist",
                        "filename": "edge_tts-99.1.0.tar.gz",
                        "url": "https://example.invalid/edge_tts-99.1.0.tar.gz",
                    },
                    {
                        "packagetype": "bdist_wheel",
                        "filename": "edge_tts-99.1.0-py3-none-any.whl",
                        "url": "https://example.invalid/edge_tts-99.1.0-py3-none-any.whl",
                        "digests": {"sha256": wheel_sha},
                    },
                ],
            }

            def _fake_get(url: str, **_kw):
                resp = MagicMock()
                resp.raise_for_status = MagicMock()
                if url == eu.PYPI_EDGE_TTS_JSON_URL:
                    resp.json.return_value = pypi_json
                elif url.endswith(".whl"):
                    resp.content = wheel_bytes
                else:
                    raise AssertionError(f"Unexpected URL: {url}")
                return resp

            orig_sys_path = list(sys.path)
            orig_modules = {
                k: sys.modules[k]
                for k in list(sys.modules)
                if k == "edge_tts" or k.startswith("edge_tts.")
            }
            fake_cfg = {"edge_tts_last_check_ts": 0.0}

            try:
                with (
                    patch.object(eu, "EDGE_LIBS_DIR", libs_dir),
                    patch.object(eu, "_LAST_ATTEMPT_MONO", 0.0),
                    patch.object(eu.requests, "get", side_effect=_fake_get),
                    patch.object(eu.config, "get", side_effect=lambda k, d=None: fake_cfg.get(k, d)),
                    patch.object(eu.config, "set", side_effect=lambda k, v, **_kw: fake_cfg.__setitem__(k, v)),
                    patch("core.proxy_helper.get_active_api_proxies", return_value=None),
                ):
                    updated, new_ver = eu.check_and_update_edge_tts(force=False, min_interval_sec=86400.0)
                    self.assertTrue(updated)
                    self.assertEqual(new_ver, "99.1.0")
                    self.assertTrue((libs_dir / "v_99.1.0" / "edge_tts" / "__init__.py").is_file())
                    self.assertGreater(fake_cfg["edge_tts_last_check_ts"], 0.0)
                    self.assertEqual(sys.path[0], str(libs_dir / "v_99.1.0"))
                    loaded = importlib.import_module("edge_tts")
                    self.assertEqual(getattr(loaded, "__version__", ""), "99.1.0")
                    self.assertEqual(getattr(loaded, "MARKER", ""), "fresh_wheel_99")

                    # Subsequent check within 24h skips network requests
                    updated2, ver2 = eu.check_and_update_edge_tts(force=False, min_interval_sec=86400.0)
                    self.assertFalse(updated2)
                    self.assertEqual(ver2, "99.1.0")

                    # Tampered SHA-256 must fail loudly without overwriting good override
                    bad_pypi = json.loads(json.dumps(pypi_json))
                    bad_pypi["info"]["version"] = "99.2.0"
                    bad_pypi["urls"][1]["digests"]["sha256"] = "0" * 64
                    bad_pypi["urls"][1]["filename"] = "edge_tts-99.2.0-py3-none-any.whl"
                    pypi_json.clear()
                    pypi_json.update(bad_pypi)
                    with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
                        eu.check_and_update_edge_tts(force=True, min_interval_sec=0.0)
                    self.assertFalse((libs_dir / "v_99.2.0").exists())

                    # Obsolete override <= base installed version is ignored and pruned
                    old_dir = libs_dir / "v_0.0.1"
                    old_dir.mkdir(parents=True, exist_ok=True)
                    (old_dir / "edge_tts").mkdir(exist_ok=True)
                    (old_dir / "edge_tts" / "__init__.py").write_text("__version__ = '0.0.1'\n", encoding="utf-8")
                    (old_dir / "edge_tts" / "version.py").write_text("__version__ = '0.0.1'\n", encoding="utf-8")
                    with patch.object(eu, "_get_base_installed_version", return_value="7.4.2"):
                        shutil_rm = libs_dir / "v_99.1.0"
                        import shutil
                        shutil.rmtree(shutil_rm, ignore_errors=True)
                        chosen = eu.activate_local_edge_tts_override()
                        self.assertIsNone(chosen)
                        self.assertFalse(old_dir.exists())
            finally:
                sys.path[:] = orig_sys_path
                for k in [m for m in list(sys.modules) if m == "edge_tts" or m.startswith("edge_tts.")]:
                    sys.modules.pop(k, None)
                sys.modules.update(orig_modules)
                importlib.invalidate_caches()
