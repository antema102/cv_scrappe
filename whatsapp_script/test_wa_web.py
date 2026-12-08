"""Tests de whatsapp_script/wa_web.py sur une fausse page WhatsApp Web locale, dans un vrai Chrome headless."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _paths
import visuals

FAKE_PAGE = (Path(__file__).resolve().parent / "test_data" / "fake_whatsapp.html").as_uri()


def chrome_available() -> bool:
    try:
        visuals.find_chrome()
    except visuals.VisualError:
        return False
    return True


@unittest.skipUnless(chrome_available(), "Chrome absent")
class FakeWhatsAppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        import wa_web

        cls.wa_web = wa_web
        cls._dir = tempfile.TemporaryDirectory()
        cls.patches = [mock.patch.object(_paths, "OUTPUT_DIR", Path(cls._dir.name) / "out"),
                       mock.patch.object(_paths, "PROJECT_ROOT", Path(cls._dir.name))]
        for patch in cls.patches:
            patch.start()
        cls._session = wa_web.whatsapp_session("profil_test", headless=True, url=FAKE_PAGE)
        cls.sb = cls._session.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._session.__exit__(None, None, None)
        for patch in cls.patches:
            patch.stop()
        cls._dir.cleanup()

    def goto(self, query: str = "") -> None:
        self.sb.goto(FAKE_PAGE + query)
        self.sb.sleep(0.5)

    def test_session_state_ready_and_qr(self) -> None:
        self.goto()
        self.assertEqual(self.wa_web.session_state(self.sb), "ready")
        self.goto("?qr=1")
        self.assertEqual(self.wa_web.session_state(self.sb), "qr")

    def test_ensure_logged_in_raises_on_qr(self) -> None:
        from wa_errors import ProfileStop

        self.goto("?qr=1")
        with self.assertRaises(ProfileStop):
            self.wa_web.ensure_logged_in(self.sb, timeout=5)
        self.goto()
        self.wa_web.ensure_logged_in(self.sb, timeout=5)

    def test_profile_busy_raises_profile_stop(self) -> None:
        from wa_errors import ProfileStop

        with self.assertRaises(ProfileStop):
            with self.wa_web.whatsapp_session("profil_test", headless=True, url=FAKE_PAGE):
                pass


if __name__ == "__main__":
    unittest.main()
