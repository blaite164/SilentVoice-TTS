"""Unit tests for core.lazy_import.LazyModule and mock compatibility."""

from __future__ import annotations

import sys
import unittest
from unittest.mock import patch

try:
    import _test_env  # noqa: F401
except ImportError:
    import tests._test_env  # noqa: F401

from core.lazy_import import LazyModule, lazy_module


class LazyImportTests(unittest.TestCase):
    def test_lazy_module_defers_import_and_supports_mock_patch_object(self) -> None:
        target = "html.parser"
        was_loaded = target in sys.modules
        lazy_mod = LazyModule(target)

        if not was_loaded:
            self.assertNotIn(target, sys.modules)
        self.assertIn("unloaded", repr(lazy_mod))

        orig_unescape = lazy_mod.unescape
        self.assertIn(target, sys.modules)
        self.assertIn("loaded", repr(lazy_mod))

        with patch.object(lazy_mod, "unescape", return_value="MOCKED") as mock_fn:
            self.assertEqual(lazy_mod.unescape("&amp;"), "MOCKED")
            mock_fn.assert_called_once_with("&amp;")

        self.assertIs(lazy_mod.unescape, orig_unescape)
        self.assertEqual(lazy_mod.unescape("&amp;"), "&")

    def test_lazy_module_helper_caches_proxy_per_name(self) -> None:
        m1 = lazy_module("json")
        m2 = lazy_module("json")
        self.assertIs(m1, m2)
        self.assertEqual(m1.loads('{"a": 1}'), {"a": 1})


if __name__ == "__main__":
    unittest.main()
