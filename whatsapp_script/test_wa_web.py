"""Tests de whatsapp_script/wa_web.py sur une fausse page WhatsApp Web locale, dans un vrai Chrome headless."""

from __future__ import annotations

import base64
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _paths
import visuals
from wa_errors import AccountRestricted, ChannelUnavailable, PostFailed, ProfileStop
from wa_settings import Channel

FAKE_PAGE = (Path(__file__).resolve().parent / "test_data" / "fake_whatsapp.html").as_uri()
CHANNEL = Channel("WipWork Emploi Madagascar")  # la fausse page l'affiche avec le drapeau 🇲🇬
CAPTION = ("📢 Comptable\n🏢 ACME — 📍 Antananarivo\n📄 CDI · ⏳ jusqu'au 31/12/2026\n"
           "👉 https://www.wipwork.com/jobs/comptable-acme-123\n#Emploi #Madagascar")
PNG_1PX = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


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
        cls.patches.append(mock.patch.object(wa_web, "CONFIRM_TIMEOUT", 3))
        cls.patches.append(mock.patch.object(wa_web, "COMPOSER_TIMEOUT", 2))
        cls.patches.append(mock.patch.object(wa_web, "OPEN_TIMEOUT", 5))
        for patch in cls.patches[2:]:
            patch.start()
        cls.image = Path(cls._dir.name) / "wipwork_emploi_madagascar_123.png"
        cls.image.write_bytes(PNG_1PX)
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
        with self.assertRaises(ProfileStop):
            with self.wa_web.whatsapp_session("profil_test", headless=True, url=FAKE_PAGE):
                pass

    # --- ouverture d'une chaîne ---

    def js(self, expression: str):
        import scraper as fb

        return fb._run_js(self.sb, f"JSON.stringify({expression})")

    def open(self, query: str = "", channel: Channel = CHANNEL) -> None:
        self.goto(query)
        self.wa_web.open_channel(self.sb, channel)

    def test_open_channel_matches_folded_title_with_emoji(self) -> None:
        self.open()
        self.assertEqual(self.js("document.querySelector('#main header span').innerText"), "WipWork Emploi Madagascar 🇲🇬")

    def test_open_channel_dismisses_startup_dialog(self) -> None:
        self.open("?startup=1")
        self.assertTrue(self.js("!!document.querySelector('#composer')"))

    def test_open_channel_clears_composer_draft(self) -> None:
        self.open("?draft=brouillon%20https://www.wipwork.com/jobs/test-non-envoye")
        self.assertEqual(self.js("document.querySelector('#composer').innerText.trim()"), "")

    def test_open_channel_not_found(self) -> None:
        with self.assertRaises(ChannelUnavailable) as ctx:
            self.open(channel=Channel("Inconnue"))
        self.assertEqual(ctx.exception.reason, "channel_not_found")

    def test_open_channel_not_admin(self) -> None:
        with self.assertRaises(ChannelUnavailable) as ctx:
            self.open("?admin=0")
        self.assertEqual(ctx.exception.reason, "not_admin")

    def test_open_channel_never_accepts_channel_terms(self) -> None:
        with self.assertRaises(ProfileStop):
            self.open("?terms=1")
        self.assertFalse(self.js("window.__termsAccepted"))

    # --- publication d'une offre ---

    def sent(self) -> list:
        return self.js("window.__sent")

    def publish(self, query: str = "") -> tuple[str, list]:
        self.open(query)
        calls: list = []
        status = self.wa_web.publish_offer(self.sb, self.image, CAPTION, lambda: calls.append("publishing"))
        return status, calls

    def test_publish_offer_posts_image_and_multiline_caption(self) -> None:
        status, calls = self.publish()
        self.assertEqual((status, calls), ("posted", ["publishing"]))
        self.assertEqual(self.sent(), [{"image": True, "caption": CAPTION}])  # un seul message, jamais envoyé trop tôt
        self.assertFalse(self.js("window.__cameraAsked"))  # menu cliqué une fois immobile, jamais « Caméra »

    def test_sent_poster_can_be_deleted_right_after_publish(self) -> None:
        image = self.image.with_name("a_effacer_456.png")
        image.write_bytes(self.image.read_bytes())
        self.open()
        status = self.wa_web.publish_offer(self.sb, image, CAPTION, lambda: None)
        self.assertEqual(status, "posted")
        image.unlink()  # PermissionError si Chrome gardait le fichier ouvert
        self.assertFalse(image.exists())

    def test_publish_text_only_posts_caption_without_image(self) -> None:
        self.open()
        calls: list = []
        status = self.wa_web.publish_offer(self.sb, None, CAPTION, lambda: calls.append("publishing"))
        self.assertEqual((status, calls), ("posted", ["publishing"]))
        self.assertEqual(self.sent(), [{"image": False, "caption": CAPTION}])  # un seul message, jamais envoyé trop tôt
        self.assertFalse(self.js("window.__cameraAsked"))

    def test_publish_text_only_typed_with_shift_enter_when_paste_ignored(self) -> None:
        self.open("?paste=0")
        self.assertEqual(self.wa_web.publish_offer(self.sb, None, CAPTION, lambda: None), "posted")
        self.assertEqual(self.sent(), [{"image": False, "caption": CAPTION}])

    def test_publish_text_only_send_ignored_raises_and_clears_composer(self) -> None:
        self.open("?fail=send")
        with self.assertRaises(PostFailed) as ctx:
            self.wa_web.publish_offer(self.sb, None, CAPTION, lambda: None)
        self.assertEqual(ctx.exception.reason, "send_failed")
        self.assertEqual(self.sent(), [])
        self.assertEqual(self.js("document.querySelector('#composer').innerText.trim()"), "")

    def test_caption_left_in_draft_by_a_failure_is_not_reused(self) -> None:
        with self.assertRaises(PostFailed):
            self.publish("?fail=send")
        self.js("window.__failSend = false")
        status = self.wa_web.publish_offer(self.sb, self.image, CAPTION, lambda: None)
        self.assertEqual(status, "posted")
        self.assertEqual(self.sent(), [{"image": True, "caption": CAPTION}])
        self.assertEqual(self.js("document.querySelector('#composer').innerText.trim()"), "")

    def test_publish_offer_types_caption_with_shift_enter_when_paste_ignored(self) -> None:
        status, _ = self.publish("?paste=0")
        self.assertEqual(status, "posted")
        self.assertEqual(self.sent(), [{"image": True, "caption": CAPTION}])

    def test_publish_offer_clock_only_is_unknown(self) -> None:
        status, calls = self.publish("?status=clock")
        self.assertEqual((status, calls), ("unknown", ["publishing"]))

    def test_publish_offer_send_ignored_raises(self) -> None:
        with self.assertRaises(PostFailed) as ctx:
            self.publish("?fail=send")
        self.assertEqual(ctx.exception.reason, "send_failed")
        self.assertEqual(self.sent(), [])
        self.assertFalse(self.js("!!document.querySelector('#preview')"))  # aperçu abandonné, chaîne prête pour la suite

    def test_publish_offer_attach_failed_without_file_input(self) -> None:
        calls: list = []
        self.open("?photos=0")
        with self.assertRaises(PostFailed) as ctx:
            self.wa_web.publish_offer(self.sb, self.image, CAPTION, lambda: calls.append("publishing"))
        self.assertEqual((ctx.exception.reason, calls), ("attach_failed", []))

    def test_publish_offer_restriction_raises_account_restricted(self) -> None:
        with self.assertRaises(AccountRestricted):
            self.publish("?restrict=1")
        self.assertEqual(self.sent(), [])

    def test_publisher_saves_diagnostics_on_failure(self) -> None:
        self.goto("?fail=send")
        publisher = self.wa_web.WaPublisher(self.sb)
        publisher.open_channel(CHANNEL)
        with self.assertRaises(PostFailed):
            publisher.publish(self.image, CAPTION, lambda: None)
        self.assertTrue((_paths.OUTPUT_DIR / "debug" / f"{self.image.stem}.png").exists())


if __name__ == "__main__":
    unittest.main()
