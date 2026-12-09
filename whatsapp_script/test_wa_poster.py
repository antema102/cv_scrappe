"""Tests de l'affiche d'une offre (whatsapp_script/wa_poster.py)."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import _paths
import visuals
from wa_poster import delete_poster, poster_html, poster_path, remove_old_posters, render_offer_poster

TODAY = date(2026, 12, 8)
SITE = "https://www.wipwork.com"
OFFER = {
    "id": "o1", "name": "DRIVER MENTOR (H/F)", "slug": "driver-mentor", "proprietaire": {"name": "IOSTC"},
    "lieu": "Borosy à Talatamaty", "contrat": "CDD", "experience": "5 ans", "expiresAt": "2027-01-03T01:01:44.396Z",
    "taches": "• Former les chauffeurs\n• Superviser la sécurité",
}


def chrome_available() -> bool:
    try:
        visuals.find_chrome()
    except visuals.VisualError:
        return False
    return True


class PosterHtmlTest(unittest.TestCase):
    def test_html_contains_fields_escaped(self) -> None:
        page = poster_html({**OFFER, "name": "R&D <Lead>"}, "fr", SITE)
        for text in ("R&amp;D &lt;Lead&gt;", "IOSTC", "Borosy à Talatamaty", "CDD", "5 ans",
                     "Valable jusqu'au 03/01/2027", "Postulez sur", "wipwork.com", "Former les chauffeurs"):
            self.assertIn(text, page)
        self.assertNotIn("<Lead>", page)

    def test_html_urgent_badge(self) -> None:
        self.assertIn("URGENT", poster_html({**OFFER, "urgent": True}, "fr", SITE))
        self.assertNotIn("URGENT", poster_html(OFFER, "fr", SITE))

    def test_html_lang_en(self) -> None:
        page = poster_html(OFFER, "en", SITE)
        self.assertIn("JOB OFFER", page)
        self.assertIn("Valid until 03/01/2027", page)

    def test_html_at_most_4_missions(self) -> None:
        taches = "\n".join(f"• Mission numéro {n}" for n in range(1, 7))
        self.assertEqual(poster_html({**OFFER, "taches": taches}, "fr", SITE).count('class="mission"'), 4)


class PosterFilesTest(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.patch = mock.patch.object(_paths, "OUTPUT_DIR", Path(self._dir.name))
        self.patch.start()

    def tearDown(self) -> None:
        self.patch.stop()
        self._dir.cleanup()

    def test_poster_path_sanitized(self) -> None:
        path = poster_path("wipwork emploi/mada", "abc", TODAY)
        self.assertEqual(path.name, "wipwork_emploi_mada_abc.png")
        self.assertEqual(path.parent, Path(self._dir.name) / "posters" / "2026-12-08")

    def test_poster_dirs_of_previous_days_removed(self) -> None:
        old, yesterday, today = (Path(self._dir.name) / "posters" / name
                                 for name in ("2026-12-01", "2026-12-07", "2026-12-08"))
        for folder in (old, yesterday, today):
            folder.mkdir(parents=True)
            (folder / "a.png").write_bytes(b"x")
        remove_old_posters(TODAY)
        self.assertEqual((old.exists(), yesterday.exists(), today.exists()), (False, False, True))

    def test_delete_poster_removes_file_and_empty_date_folder(self) -> None:
        first, second = poster_path("chaine", "o1", TODAY), poster_path("chaine", "o2", TODAY)
        first.parent.mkdir(parents=True)
        first.write_bytes(b"x")
        second.write_bytes(b"x")
        self.assertTrue(delete_poster(first))
        self.assertEqual((first.exists(), second.parent.exists()), (False, True))  # dossier encore utilisé : gardé
        self.assertTrue(delete_poster(second))
        self.assertFalse(second.parent.exists())
        self.assertTrue((Path(self._dir.name) / "posters").exists())
        self.assertTrue(delete_poster(second))  # déjà absent : rien à faire

    def test_delete_poster_never_removes_a_folder_outside_posters(self) -> None:
        other = Path(self._dir.name) / "ailleurs" / "x.png"
        other.parent.mkdir()
        other.write_bytes(b"x")
        self.assertTrue(delete_poster(other))
        self.assertTrue(other.parent.exists())

    def test_delete_poster_locked_file_reports_false(self) -> None:
        path = poster_path("chaine", "o1", TODAY)
        path.parent.mkdir(parents=True)
        path.write_bytes(b"x")
        with mock.patch.object(Path, "unlink", side_effect=PermissionError("verrouillé")):
            self.assertFalse(delete_poster(path))

    @unittest.skipUnless(chrome_available(), "Chrome absent")
    def test_render_offer_poster_creates_png(self) -> None:
        path = render_offer_poster(OFFER, "0029VaABC", "fr", SITE, TODAY)
        self.assertTrue(path.read_bytes().startswith(b"\x89PNG"))
        self.assertFalse(path.with_suffix(".html").exists())


if __name__ == "__main__":
    unittest.main()
