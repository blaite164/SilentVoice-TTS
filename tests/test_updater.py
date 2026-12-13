import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    import _test_env  # noqa: F401
except ImportError:
    import tests._test_env  # noqa: F401

import core.updater as updater


class UpdaterUxTests(unittest.TestCase):
    def test_build_installer_args_uses_visible_silent_mode_and_language(self) -> None:
        args = updater.build_installer_args(silent=True, ui_lang="uk")
        self.assertIn("/SILENT", args)
        self.assertNotIn("/VERYSILENT", args)
        self.assertIn("/SP-", args)
        self.assertIn("/AUTORELAUNCH=1", args)
        self.assertIn("/LANG=uk", args)

        fallback_args = updater.build_installer_args(silent=True, ui_lang="jp")
        self.assertIn("/LANG=en", fallback_args)

    def test_download_update_installer_reuses_verified_cached_exe(self) -> None:
        payload = b"MZ" + b"\x00" * 1024
        sha = hashlib.sha256(payload).hexdigest()
        release = updater.UpdateReleaseInfo(
            version="1.0.2",
            tag_name="v1.0.2",
            title="v1.0.2",
            notes="",
            installer_url="https://example.invalid/SilentVoice_Setup_1.0.2.exe",
            installer_name="SilentVoice_Setup_1.0.2.exe",
            installer_size=len(payload),
            sha256=sha,
        )
        with tempfile.TemporaryDirectory() as tmp:
            updates_dir = Path(tmp)
            cached = updates_dir / "SilentVoice_Setup_1.0.2.exe"
            cached.write_bytes(payload)

            progress_calls: list[tuple[int, float, float]] = []
            with (
                mock.patch.object(updater, "UPDATES_DIR", updates_dir),
                mock.patch.object(updater.requests, "get", side_effect=AssertionError("Should not re-download")),
            ):
                result = updater.download_update_installer(
                    release,
                    progress_cb=lambda p, dl, tot: progress_calls.append((p, dl, tot)),
                )

            self.assertEqual(result, cached)
            self.assertTrue(progress_calls)
            self.assertEqual(progress_calls[-1][0], 100)

    def test_extract_and_localize_bilingual_release_notes(self) -> None:
        bilingual = (
            "## 🇺🇦 Що нового у v1.0.2\n"
            "- Виправлено курсор OBS\n\n"
            "---\n\n"
            "## 🇬🇧 What's New in v1.0.2\n"
            "- Fixed OBS cursor\n"
        )
        uk_txt, uk_done = updater.extract_release_notes_section(bilingual, "uk")
        self.assertTrue(uk_done)
        self.assertIn("Виправлено курсор OBS", uk_txt)
        self.assertNotIn("Fixed OBS cursor", uk_txt)

        en_txt, en_done = updater.extract_release_notes_section(bilingual, "en")
        self.assertTrue(en_done)
        self.assertIn("Fixed OBS cursor", en_txt)
        self.assertNotIn("Виправлено курсор OBS", en_txt)

        de_src, de_done = updater.extract_release_notes_section(bilingual, "de")
        self.assertFalse(de_done)
        self.assertIn("Fixed OBS cursor", de_src)

        with mock.patch("core.i18n._standard_translate_text", side_effect=AssertionError("Should not translate")):
            self.assertEqual(updater.localize_release_notes(bilingual, target_lang="uk"), uk_txt)

        with mock.patch("core.i18n._standard_translate_text", return_value="## 🇩🇪 Was ist neu\n- OBS-Cursor behoben") as m_tr:
            de_out = updater.localize_release_notes(bilingual, target_lang="de")
            self.assertIn("OBS-Cursor behoben", de_out)
            m_tr.assert_called_once()
            self.assertEqual(m_tr.call_args.kwargs["target_lang"], "de")
            self.assertEqual(m_tr.call_args.kwargs["source_lang"], "auto")

    def test_update_dialog_opens_wide_and_toggles_original_notes(self) -> None:
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from core.i18n import set_ui_language
        from ui.dialogs import AppUpdateDialog

        _app = QApplication.instance() or QApplication([])
        set_ui_language("uk")
        bilingual = "## 🇺🇦 Що нового\n- Тест\n\n## 🇬🇧 What's New\n- Test"
        rel = updater.UpdateReleaseInfo(
            version="9.9.9",
            tag_name="v9.9.9",
            title="v9.9.9",
            notes=bilingual,
            installer_url="https://example.invalid/setup.exe",
            installer_name="setup.exe",
        )
        dlg = AppUpdateDialog(initial_release=rel)
        try:
            self.assertGreaterEqual(dlg.minimumWidth(), 720)
            self.assertGreaterEqual(dlg.width(), 720)
            self.assertFalse(dlg.toggle_notes_lang_btn.isHidden())
            self.assertIn("Показати оригінал", dlg.toggle_notes_lang_btn.text())
            self.assertNotIn("What's New", dlg.notes_edit.toPlainText())

            dlg._toggle_notes_original()
            self.assertIn("Перекласти", dlg.toggle_notes_lang_btn.text())
            self.assertIn("What's New", dlg.notes_edit.toPlainText())

            dlg._toggle_notes_original()
            self.assertIn("Показати оригінал", dlg.toggle_notes_lang_btn.text())
            self.assertNotIn("What's New", dlg.notes_edit.toPlainText())
        finally:
            dlg.close()

    def test_launch_downloaded_installer_runs_in_background_without_blocking_ui(self) -> None:
        import os
        import threading
        import time

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QCoreApplication
        from PySide6.QtWidgets import QApplication
        from ui.dialogs import AppUpdateDialog

        _app = QApplication.instance() or QApplication([])
        rel = updater.UpdateReleaseInfo(
            version="9.9.9",
            tag_name="v9.9.9",
            title="v9.9.9",
            notes="",
            installer_url="https://example.invalid/setup.exe",
            installer_name="setup.exe",
        )
        gate = threading.Event()
        launch_thread_id: list[int] = []
        quit_called = threading.Event()

        def slow_launch(_path: Path, silent: bool = True) -> bool:
            launch_thread_id.append(threading.get_ident())
            gate.wait(timeout=2.0)
            return True

        dlg = AppUpdateDialog(initial_release=rel, on_quit_for_install=quit_called.set)
        try:
            with (
                mock.patch.object(updater, "launch_update_installer", side_effect=slow_launch),
                mock.patch("ui.dialogs.config.set"),
            ):
                t0 = time.monotonic()
                dlg._launch_downloaded_installer(Path("C:/fake/setup.exe"))
                elapsed = time.monotonic() - t0
                # Must return immediately without blocking the GUI thread
                self.assertLess(elapsed, 0.2)
                self.assertTrue(dlg._launching)
                self.assertEqual(dlg.progress_bar.maximum(), 0)

                gate.set()
                deadline = time.monotonic() + 3.0
                while not quit_called.is_set() and time.monotonic() < deadline:
                    QCoreApplication.processEvents()
                    time.sleep(0.01)

                self.assertTrue(quit_called.is_set())
                self.assertFalse(dlg._launching)
                self.assertEqual(len(launch_thread_id), 1)
                self.assertNotEqual(launch_thread_id[0], threading.get_ident())
        finally:
            dlg.close()

    def test_installer_kills_app_unconditionally_without_mutex_gate(self) -> None:
        iss_path = Path(__file__).resolve().parent.parent / "installer" / "SilentVoice.iss"
        iss_text = iss_path.read_text(encoding="utf-8")
        self.assertIn("procedure ForceKillProcessByName(", iss_text)
        self.assertIn("ForceKillProcessByName('{#AppExeName}', KilledAny);", iss_text)
        self.assertIn("ForceKillProcessByName('tts-server.exe', KilledAny);", iss_text)
        self.assertNotIn("/T /IM", iss_text)
        close_block = iss_text.split("procedure CloseRunningApp();", 1)[1].split("function InitializeSetup()", 1)[0]
        self.assertNotIn("if CheckForMutexes('{#AppMutexName}') then\n  begin\n    Exec('taskkill.exe'", close_block)
        self.assertNotIn("if CheckForMutexes('{#AppMutexName}') then\r\n  begin\r\n    Exec('taskkill.exe'", close_block)

    def test_installer_enables_language_picker_with_autodetect_and_all_languages(self) -> None:
        import re

        iss_path = Path(__file__).resolve().parent.parent / "installer" / "SilentVoice.iss"
        iss_text = iss_path.read_text(encoding="utf-8")
        self.assertIn("ShowLanguageDialog=yes", iss_text)
        self.assertIn("LanguageDetectionMethod=uilanguage", iss_text)

        langs_section = iss_text.split("[Languages]", 1)[1].split("[CustomMessages]", 1)[0]
        lang_codes = re.findall(r'^Name:\s*"([^"]+)"', langs_section, flags=re.MULTILINE)
        self.assertGreaterEqual(len(lang_codes), 30)
        self.assertEqual(set(lang_codes), updater._INNO_SUPPORTED_LANGS)

        cm_section = iss_text.split("[CustomMessages]", 1)[1].split("[Tasks]", 1)[0]
        required_keys = ("DesktopIconDesc", "AutostartDesc", "LaunchApp", "RemoveUserDataPrompt")
        for code in lang_codes:
            for key in required_keys:
                self.assertRegex(
                    cm_section,
                    rf"(?m)^{re.escape(code)}\.{key}=",
                    f"Missing {code}.{key} in SilentVoice.iss [CustomMessages]",
                )

        self.assertIn("/LANG=ja", updater.build_installer_args(silent=True, ui_lang="ja"))
        self.assertIn("/LANG=pt_br", updater.build_installer_args(silent=True, ui_lang="pt-BR"))

    def test_check_github_release_skips_sha256sums_download_when_digest_or_same_version(self) -> None:
        digest = "b" * 64
        sums_url = "https://example.invalid/SHA256SUMS.txt"

        class _FakeApiResp:
            def __init__(self, payload: dict) -> None:
                self.status_code = 200
                self._payload = payload

            def json(self) -> dict:
                return self._payload

        # 1) Новіша версія з asset.digest -> SHA256SUMS.txt не завантажується
        payload_with_digest = {
            "tag_name": "v99.0.0",
            "name": "v99.0.0",
            "body": "",
            "html_url": "https://example.invalid/releases/v99.0.0",
            "assets": [
                {
                    "name": "SilentVoice_Setup_99.0.0.exe",
                    "browser_download_url": "https://example.invalid/SilentVoice_Setup_99.0.0.exe",
                    "size": 12345,
                    "digest": f"sha256:{digest}",
                },
                {"name": "SHA256SUMS.txt", "browser_download_url": sums_url},
            ],
        }
        with (
            mock.patch.object(updater.requests, "get", return_value=_FakeApiResp(payload_with_digest)),
            mock.patch.object(updater, "_fetch_text_quiet", side_effect=AssertionError("Should not download SHA256SUMS.txt")) as m_fetch,
        ):
            info = updater._check_github_release("owner/repo", proxies=None, timeout=5.0)
        self.assertEqual(info.sha256, digest)
        m_fetch.assert_not_called()

        # 2) Та сама версія без digest -> SHA256SUMS.txt не завантажується
        payload_same_ver = {
            "tag_name": f"v{updater.APP_VERSION}",
            "name": f"v{updater.APP_VERSION}",
            "body": "",
            "html_url": "https://example.invalid/releases/same",
            "assets": [
                {
                    "name": f"SilentVoice_Setup_{updater.APP_VERSION}.exe",
                    "browser_download_url": "https://example.invalid/same.exe",
                    "size": 12345,
                },
                {"name": "SHA256SUMS.txt", "browser_download_url": sums_url},
            ],
        }
        with (
            mock.patch.object(updater.requests, "get", return_value=_FakeApiResp(payload_same_ver)),
            mock.patch.object(updater, "_fetch_text_quiet", side_effect=AssertionError("Should not download SHA256SUMS.txt")) as m_fetch,
        ):
            info_same = updater._check_github_release("owner/repo", proxies=None, timeout=5.0)
        self.assertEqual(info_same.sha256, "")
        m_fetch.assert_not_called()

        # 3) Новіша версія без digest і без хешу в описі -> запасне завантаження SHA256SUMS.txt 1 раз
        fallback_digest = "c" * 64
        payload_fallback = {
            "tag_name": "v99.0.1",
            "name": "v99.0.1",
            "body": "",
            "html_url": "https://example.invalid/releases/v99.0.1",
            "assets": [
                {
                    "name": "SilentVoice_Setup_99.0.1.exe",
                    "browser_download_url": "https://example.invalid/SilentVoice_Setup_99.0.1.exe",
                    "size": 12345,
                },
                {"name": "SHA256SUMS.txt", "browser_download_url": sums_url},
            ],
        }
        with (
            mock.patch.object(updater.requests, "get", return_value=_FakeApiResp(payload_fallback)),
            mock.patch.object(
                updater,
                "_fetch_text_quiet",
                return_value=f"{fallback_digest}  SilentVoice_Setup_99.0.1.exe\n",
            ) as m_fetch,
        ):
            info_fb = updater._check_github_release("owner/repo", proxies=None, timeout=5.0)
        self.assertEqual(info_fb.sha256, fallback_digest)
        m_fetch.assert_called_once_with(sums_url, None)

    def test_release_workflow_does_not_attach_sha256sums_to_github_release(self) -> None:
        wf_path = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "release.yml"
        wf_text = wf_path.read_text(encoding="utf-8")
        pub_block = wf_text.split("- name: Publish GitHub Release", 1)[1].split("- name: Mirror Release to GitLab", 1)[0]
        self.assertIn("dist/installer/SilentVoice_Setup_*.exe", pub_block)
        self.assertNotIn("SHA256SUMS.txt", pub_block)

    def test_render_release_notes_html_collapses_and_expands_details_cleanly(self) -> None:
        notes = (
            "# SilentVoice TTS 1.3.0\n"
            "## Features\n"
            "- Added `Alt+Shift+Q` shortcut.\n"
            "- \n"
            "<details>\n"
            "<summary>Other fixes and minor improvements</summary>\n\n"
            "- Faster startup.\n"
            "- Fixed **audio** clicks.\n\n"
            "**Full Changelog**: https://github.com/blaite164/SilentVoice-TTS/compare/v1.2.0...v1.3.0\n"
            "</details>\n"
        )
        collapsed_html = updater.render_release_notes_html(notes, expanded_details=set())
        self.assertIn("toggle-details:0", collapsed_html)
        self.assertIn("▸ Other fixes and minor improvements", collapsed_html)
        self.assertNotIn("Faster startup.", collapsed_html)
        self.assertNotIn("<li></li>", collapsed_html)
        self.assertIn("Alt+Shift+Q", collapsed_html)

        expanded_html = updater.render_release_notes_html(notes, expanded_details={0})
        self.assertIn("▾ Other fixes and minor improvements", expanded_html)
        self.assertIn("Faster startup.</li>", expanded_html)
        self.assertIn("<b>audio</b>", expanded_html)
        self.assertIn('href="https://github.com/blaite164/SilentVoice-TTS/compare/v1.2.0...v1.3.0"', expanded_html)
        self.assertIn(">v1.2.0...v1.3.0</a>", expanded_html)

    def test_render_release_notes_html_replaces_images_with_clickable_links(self) -> None:
        notes = (
            "## Screenshots\n"
            '<img width="600" alt="image" src="https://example.invalid/a.png" />\n'
            '<img alt="image" src="https://example.invalid/b.png">\n'
            "![Main preview](https://example.invalid/c.png)\n"
            "[![thumb](https://example.invalid/d-small.png)](https://example.invalid/d-full.png)\n"
        )
        rendered = updater.render_release_notes_html(
            notes,
            image_link_label="Відкрити зображення",
        )
        self.assertNotIn("<img", rendered.lower())
        self.assertIn('href="https://example.invalid/a.png"', rendered)
        self.assertIn("🖼️ Відкрити зображення #1", rendered)
        self.assertIn('href="https://example.invalid/b.png"', rendered)
        self.assertIn("🖼️ Відкрити зображення #2", rendered)
        self.assertIn('href="https://example.invalid/c.png"', rendered)
        self.assertIn("🖼️ Main preview", rendered)
        self.assertIn('href="https://example.invalid/d-full.png"', rendered)
        self.assertIn("🖼️ thumb", rendered)

    def test_update_dialog_toggles_details_card_and_opens_external_links(self) -> None:
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QUrl
        from PySide6.QtWidgets import QApplication
        from core.i18n import set_ui_language
        from ui.dialogs import AppUpdateDialog

        _app = QApplication.instance() or QApplication([])
        set_ui_language("uk")
        rel = updater.UpdateReleaseInfo(
            version="9.9.9",
            tag_name="v9.9.9",
            title="v9.9.9",
            notes=(
                "## Що нового\n"
                "- Основне покращення\n\n"
                '<img width="600" alt="image" src="https://example.invalid/shot.png" />\n\n'
                "<details>\n"
                "<summary>Інші виправлення</summary>\n\n"
                "- Детальний пункт\n"
                "</details>\n"
            ),
            installer_url="https://example.invalid/setup.exe",
            installer_name="setup.exe",
        )
        dlg = AppUpdateDialog(initial_release=rel)
        try:
            plain_collapsed = dlg.notes_edit.toPlainText()
            self.assertIn("Основне покращення", plain_collapsed)
            self.assertIn("Відкрити зображення", plain_collapsed)
            self.assertIn("Інші виправлення", plain_collapsed)
            self.assertNotIn("Детальний пункт", plain_collapsed)
            self.assertNotIn("<img", dlg.notes_edit.toHtml().lower())

            dlg._on_notes_link_clicked(QUrl("toggle-details:0"))
            self.assertIn("Детальний пункт", dlg.notes_edit.toPlainText())

            dlg._on_notes_link_clicked(QUrl("toggle-details:0"))
            self.assertNotIn("Детальний пункт", dlg.notes_edit.toPlainText())

            with mock.patch("ui.dialogs.system_dialogs.confirm_and_open_external_url") as m_open:
                dlg._on_notes_link_clicked(QUrl("https://example.invalid/shot.png"))
                m_open.assert_called_once_with(dlg, "https://example.invalid/shot.png")
        finally:
            dlg.close()

    def test_localize_release_notes_parallel_chunks_preserves_tokens_and_caches(self) -> None:
        updater.clear_release_notes_cache()
        long_bullets = "\n".join(f"- Improvement number {i} for voice synthesis engine." for i in range(40))
        notes = (
            "## Features\n"
            f"{long_bullets}\n"
            "- Trigger via `Alt+Shift+Q`.\n"
            '<img width="600" alt="image" src="https://example.invalid/pic.png" />\n'
            "<details>\n"
            "<summary>Other fixes</summary>\n\n"
            "- Fixed issue\n\n"
            "**Full Changelog**: https://github.com/blaite164/SilentVoice-TTS/compare/v1.2.0...v1.3.0\n"
            "</details>"
        )

        def _fake_tr(chunk: str, target_lang: str, source_lang: str = "auto", timeout: float = 3.5) -> str:
            return chunk.replace("Features", "Можливості").replace("Other fixes", "Інші виправлення").replace("Fixed issue", "Виправлено")

        try:
            with mock.patch("core.i18n._standard_translate_text", side_effect=_fake_tr) as m_tr:
                first = updater.localize_release_notes(notes, target_lang="uk")
                self.assertGreater(m_tr.call_count, 1)
                self.assertIn("Можливості", first)
                self.assertIn("`Alt+Shift+Q`", first)
                self.assertIn('<img width="600" alt="image" src="https://example.invalid/pic.png" />', first)
                self.assertIn("<details>", first)
                self.assertIn("<summary>Інші виправлення</summary>", first)
                self.assertIn("https://github.com/blaite164/SilentVoice-TTS/compare/v1.2.0...v1.3.0", first)

            with mock.patch("core.i18n._standard_translate_text", side_effect=AssertionError("Expected cache hit")):
                second = updater.localize_release_notes(notes, target_lang="uk")
                self.assertEqual(second, first)
        finally:
            updater.clear_release_notes_cache()

    def test_installer_skips_exit_prompt_and_update_btn_has_no_click_suffix(self) -> None:
        import json

        iss_path = Path(__file__).resolve().parent.parent / "installer" / "SilentVoice.iss"
        iss_text = iss_path.read_text(encoding="utf-8")
        self.assertIn("procedure CancelButtonClick(CurPageID: Integer; var Cancel, Confirm: Boolean);", iss_text)
        cancel_block = iss_text.split("procedure CancelButtonClick", 1)[1].split("procedure SignalGracefulQuit", 1)[0]
        self.assertIn("Confirm := False;", cancel_block)

        locales_dir = Path(__file__).resolve().parent.parent / "locales"
        for code in ("uk", "en", "ru", "de", "es", "fr", "pl"):
            data = json.loads((locales_dir / f"{code}.json").read_text(encoding="utf-8"))
            label = data["update.dlg.install_btn"]
            self.assertNotIn("(1 ", label, f"Unexpected click suffix in {code}.json: {label!r}")


if __name__ == "__main__":
    unittest.main()
