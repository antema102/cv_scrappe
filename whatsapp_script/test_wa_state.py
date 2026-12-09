"""Tests du suivi des offres publiées par chaîne (downloaded_files/whatsapp_share/channel_posts_<pays>.json)."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import _paths  # noqa: F401  (facebook_script/ dans sys.path)
import share
from wa_settings import Channel
from wa_state import (StateError, channel_entry, load_state, mark, posted_today, record_failure,
                      recover_interrupted, save_state)

NOW = datetime(2026, 12, 8, 12, 0, 0)
OFFER = {"id": "o1", "name": "Poste 1", "proprietaire": {"name": "Société 1"}, "lieu": "Antananarivo"}
CHANNEL = Channel("WipWork Madagascar", "https://whatsapp.com/channel/0029VaABC")


class StateTest(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.path = Path(self._dir.name) / "channel_posts_madagascar.json"
        self.state: dict = {}
        self.entry = channel_entry(self.state, CHANNEL)

    def tearDown(self) -> None:
        self._dir.cleanup()

    def test_missing_file_is_empty(self) -> None:
        self.assertEqual(load_state(self.path), {})

    def test_corrupt_file_raises_and_is_not_rewritten(self) -> None:
        self.path.write_text("{oops", encoding="utf-8")
        with self.assertRaises(StateError):
            load_state(self.path)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{oops")

    def test_posted_today_counts_marked_offers_of_the_local_day(self) -> None:
        eat = timezone(timedelta(hours=3))
        now = datetime(2026, 12, 9, 1, 0, tzinfo=eat)
        self.entry["posted"] = {
            "a": {"status": "posted", "at": "2026-12-09T00:30:00+03:00"},
            "b": {"status": "unknown", "at": "2026-12-08T22:30:00+00:00"},  # 01:30 le 9 à Madagascar
            "c": {"status": "publishing", "at": "2026-12-09T00:45:00+03:00"},
            "d": {"status": "posted", "at": "2026-12-08T23:59:00+03:00"},  # la veille
            "e": {"status": "posted", "at": "pas une date"},
        }
        self.assertEqual(posted_today(self.entry, now), 3)
        self.assertEqual(posted_today({"posted": {"a": {"at": "2026-12-08T12:00:00"}}}, NOW), 1)  # sans fuseau

    def test_mark_posted_enters_posted_and_history(self) -> None:
        mark(self.entry, OFFER, "posted", NOW)
        self.assertEqual(self.entry["posted"]["o1"], {"key": share.offer_key(OFFER), "title": "Poste 1",
                                                      "status": "posted", "at": "2026-12-08T12:00:00"})
        self.assertEqual(self.entry["history"][-1]["status"], "posted")
        self.assertEqual(self.entry["last_post_at"], "2026-12-08T12:00:00")

    def test_publishing_not_in_history(self) -> None:
        mark(self.entry, OFFER, "publishing", NOW)
        self.assertEqual(self.entry["posted"]["o1"]["status"], "publishing")
        self.assertEqual(self.entry["history"], [])
        self.assertIsNone(self.entry["last_post_at"])

    def test_mark_refuses_failure_status(self) -> None:
        with self.assertRaises(ValueError):
            mark(self.entry, OFFER, "failed", NOW)

    def test_failure_not_in_posted(self) -> None:
        record_failure(self.entry, OFFER, "failed", "boom", NOW)
        self.assertNotIn("o1", self.entry["posted"])
        self.assertEqual(self.entry["history"][-1],
                         {"at": "2026-12-08T12:00:00", "offer_id": "o1", "status": "failed", "error": "boom"})

    def test_history_bounded(self) -> None:
        for n in range(310):
            record_failure(self.entry, OFFER, "failed", f"e{n}", NOW)
        self.assertEqual(len(self.entry["history"]), 300)
        self.assertEqual(self.entry["history"][-1]["error"], "e309")

    def test_recover_interrupted(self) -> None:
        mark(self.entry, OFFER, "publishing", NOW)
        self.assertEqual(recover_interrupted(self.state), 1)
        self.assertEqual(self.entry["posted"]["o1"]["status"], "unknown")

    def test_save_roundtrip(self) -> None:
        mark(self.entry, OFFER, "posted", NOW)
        save_state(self.path, self.state)
        self.assertEqual(load_state(self.path), self.state)

    def test_channel_entry_updates_name_keeps_posted(self) -> None:
        mark(self.entry, OFFER, "posted", NOW)
        renamed = channel_entry(self.state, Channel("WipWork Emploi Madagascar", CHANNEL.link))
        self.assertIs(renamed, self.entry)
        self.assertEqual(renamed["name"], "WipWork Emploi Madagascar")
        self.assertIn("o1", renamed["posted"])

    def test_link_added_later_keeps_posted_offers(self) -> None:
        """Chaîne suivie sous son nom, puis lien d'invitation ajouté : même suivi, sous la clé du lien."""
        state: dict = {}
        mark(channel_entry(state, Channel("Wipwork Cameroun")), OFFER, "posted", NOW)
        self.assertIn("wipwork cameroun", state)
        linked = Channel("Wipwork Cameroun", "https://whatsapp.com/channel/0029VbESw1CIHphFRSpVvm0x")
        entry = channel_entry(state, linked)
        self.assertEqual(list(state), ["0029VbESw1CIHphFRSpVvm0x"])
        self.assertIn("o1", entry["posted"])
        self.assertEqual(entry["link"], linked.link)

    def test_name_entry_with_another_link_is_not_taken(self) -> None:
        """Entrée du même nom mais avec un autre lien = une autre chaîne : jamais reprise."""
        state = {"wipwork cameroun": {"name": "Wipwork Cameroun", "link": "https://whatsapp.com/channel/AUTRE",
                                      "posted": {"o1": {}}, "history": [], "last_post_at": None}}
        entry = channel_entry(state, Channel("Wipwork Cameroun", "https://whatsapp.com/channel/0029Vb"))
        self.assertEqual(entry["posted"], {})
        self.assertIn("wipwork cameroun", state)


if __name__ == "__main__":
    unittest.main()
