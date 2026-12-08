"""Tests de la sélection des offres d'une chaîne et de la légende d'une offre."""

from __future__ import annotations

import unittest
from datetime import date, datetime, timezone

import _paths  # noqa: F401  (facebook_script/ dans sys.path)
import share
from countries import find_country
from wa_select import caption, offer_age_days, select_for_channel

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
TODAY = date(2026, 12, 8)
SITE = "https://www.wipwork.com"


def offer(i: int, **kw: object) -> dict:
    base = {
        "id": f"o{i}", "name": f"Poste {i}", "slug": f"poste-{i}", "status": "active", "isPublic": True,
        "moderationStatus": "approve", "proprietaire": {"name": f"Société {i}"}, "lieu": "Antananarivo",
        "contrat": "CDD", "createdAt": "2026-12-08T08:00:00.000Z", "expiresAt": "2027-01-08T00:00:00.000Z",
    }
    base.update(kw)
    return base


class SelectTest(unittest.TestCase):
    def test_age_window(self) -> None:
        recent, old = offer(1, createdAt="2026-12-07T10:00:00.000Z"), offer(2, createdAt="2026-12-05T10:00:00.000Z")
        kept, skipped = select_for_channel([recent, old], {}, set(), TODAY, NOW, 20, 2)
        self.assertEqual([o["id"] for o in kept], ["o1"])
        self.assertEqual(skipped["trop ancienne"], 1)

    def test_age_zero_disables_window(self) -> None:
        old = offer(2, createdAt="2026-10-01T10:00:00.000Z")
        kept, _ = select_for_channel([old], {}, set(), TODAY, NOW, 20, 0)
        self.assertEqual([o["id"] for o in kept], ["o2"])

    def test_cap_keeps_newest_and_publishes_oldest_first(self) -> None:
        offers = [offer(i, createdAt=f"2026-12-08T0{i}:00:00.000Z") for i in range(1, 6)]
        kept, skipped = select_for_channel(offers, {}, set(), TODAY, NOW, 3, 2)
        self.assertEqual([o["id"] for o in kept], ["o3", "o4", "o5"])
        self.assertEqual(skipped["reportée"], 2)

    def test_already_posted_by_id_and_by_key(self) -> None:
        first = offer(1)
        republished = offer(2, name="Poste 1", proprietaire={"name": "Société 1"})
        posted = {"o1": {"key": share.offer_key(first)}}
        kept, _ = select_for_channel([first, republished], posted, set(), TODAY, NOW, 20, 2)
        self.assertEqual(kept, [])

    def test_unreadable_created_at_skipped_when_window_active(self) -> None:
        kept, skipped = select_for_channel([offer(1, createdAt="")], {}, set(), TODAY, NOW, 20, 2)
        self.assertEqual((kept, skipped["date illisible"]), ([], 1))
        kept, _ = select_for_channel([offer(1, createdAt="")], {}, set(), TODAY, NOW, 20, 0)
        self.assertEqual(len(kept), 1)

    def test_offer_age_days_aware_and_naive(self) -> None:
        self.assertEqual(offer_age_days(offer(1), NOW), 0)
        self.assertEqual(offer_age_days(offer(1), NOW.replace(tzinfo=None)), 0)
        self.assertEqual(offer_age_days(offer(1, createdAt="2026-12-05T13:00:00.000Z"), NOW), 2)
        self.assertIsNone(offer_age_days(offer(1, createdAt="pas une date"), NOW))


class CaptionTest(unittest.TestCase):
    def test_caption_fr_full(self) -> None:
        o = offer(1, name="DRIVER MENTOR (H/F)", slug="driver-mentor-h-f-mamx8a38zu65", urgent=True,
                  proprietaire={"name": "IOSTC"}, lieu="Borosy à Talatamaty", contrat="CDD",
                  expiresAt="2027-01-03T01:01:44.396Z", type="Transport")
        self.assertEqual(caption(o, find_country("madagascar"), SITE), (
            "🚨 URGENT — 📢 DRIVER MENTOR (H/F)\n🏢 IOSTC — 📍 Borosy à Talatamaty\n📄 CDD · ⏳ jusqu'au 03/01/2027\n"
            "👉 https://www.wipwork.com/jobs/driver-mentor-h-f-mamx8a38zu65\n#emploi #recrutement #Madagascar #Transport"))

    def test_caption_omits_missing_fields(self) -> None:
        o = offer(1, proprietaire={}, lieu="", contrat="CDI", expiresAt=None)
        self.assertEqual(caption(o, find_country("madagascar"), SITE),
                         "📢 Poste 1\n👉 https://www.wipwork.com/jobs/poste-1\n#emploi #recrutement #Madagascar")

    def test_caption_en_pt(self) -> None:
        en = caption(offer(1, expiresAt="2027-01-08T12:00:00.000Z"), find_country("nigeria"), SITE)
        self.assertIn("⏳ until 08/01/2027", en)
        self.assertTrue(en.endswith("#jobs #hiring #Nigeria"))
        pt = caption(offer(1, expiresAt="2027-01-08T12:00:00.000Z", urgent=True), find_country("angola"), SITE)
        self.assertIn("⏳ até 08/01/2027", pt)
        self.assertTrue(pt.startswith("🚨 URGENTE — "))
        self.assertTrue(pt.endswith("#emprego #recrutamento #Angola"))

    def test_caption_flattens_newlines(self) -> None:
        text = caption(offer(1, name="Poste\nCaissier", proprietaire={"name": "Super\r\nMarché"}), find_country("madagascar"), SITE)
        lines = text.split("\n")
        self.assertEqual(lines[0], "📢 Poste Caissier")
        self.assertEqual(lines[1], "🏢 Super Marché — 📍 Antananarivo")
        self.assertEqual(len(lines), 5)


if __name__ == "__main__":
    unittest.main()
