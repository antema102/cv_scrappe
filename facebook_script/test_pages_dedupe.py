"""
Doublons d'offres : une même publication (même post_id) lue dans deux sources — même groupe listé sous deux adresses
(nom personnalisé et id numérique), profil qui publie dans un groupe — ne compte qu'une fois à la consolidation.

Aucun accès réseau ni Facebook : registre et caches dans un dossier temporaire.

    python -m unittest discover -s facebook_script -p "test_pages_dedupe.py" -v
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pages
import scraper as fb
from countries import COUNTRIES

MDG = COUNTRIES["madagascar"]


def post(post_id: str, text: str, scraped_at: str = "2026-11-24T18:00:00+03:00") -> dict:
    return {"post_id": post_id, "text": text, "scraped_at": scraped_at, "images": [],
            "analysis": {"result": {"companies": [{"name": "Kentia-RH SA", "is_page_owner": True}], "job_offers": []}}}


class AnalyzedPostsTest(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.root = Path(self._dir.name)
        self.patch = mock.patch.object(fb, "OUTPUT_DIR", self.root)
        self.patch.start()
        (self.root / "facebook_pages").mkdir()

    def tearDown(self) -> None:
        self.patch.stop()
        self._dir.cleanup()

    def source(self, page_id: str, kind: str, posts: list[dict]) -> dict:
        name = f"facebook_posts_{page_id}.json" if kind == "group" else f"facebook_pages/posts_{page_id}.json"
        (self.root / name).write_text(json.dumps({p["post_id"]: p for p in posts}), encoding="utf-8")
        entry = {"page_id": page_id, "kind": kind, "country": MDG.code, "page_url": f"https://www.facebook.com/{page_id}"}
        return {**entry, "posts_file": name} if kind == "group" else entry

    def registry(self, **entries: dict) -> None:
        (self.root / "facebook_pages" / f"pages_{MDG.code}.json").write_text(json.dumps(entries), encoding="utf-8")

    def test_same_post_in_two_sources_counted_once_first_source_kept(self) -> None:
        shared = post("1489955876398355", "ASSISTANT ADMINISTRATIF H/F")
        self.registry(**{
            "group-recrutement.emploi.madagascar": self.source(
                "group-recrutement.emploi.madagascar", "group", [shared, post("111", "Comptable")]),
            "group-414326263961327": self.source(
                "group-414326263961327", "group", [{**shared, "scraped_at": "2026-11-24T18:02:00+03:00"}, post("222", "Chauffeur")]),
        })
        posts, duplicates, repeated = pages.analyzed_posts(MDG)
        self.assertEqual(sorted(p["post_id"] for p, _ in posts), ["111", "1489955876398355", "222"])
        kept = next(entry for p, entry in posts if p["post_id"] == "1489955876398355")
        self.assertEqual(kept["page_id"], "group-recrutement.emploi.madagascar")  # 1re source du registre
        self.assertEqual((duplicates, repeated), ({}, 1))

    def test_page_post_also_seen_in_group_keeps_page_owner(self) -> None:
        shared = post("1489620189765257", "SECRÉTAIRE DE LA DIRECTION GÉNÉRALE")
        self.registry(
            SolofoharimananaNantenainaJuvence=self.source("SolofoharimananaNantenainaJuvence", "page", [shared]),
            **{"group-recrutement.emploi.madagascar": self.source("group-recrutement.emploi.madagascar", "group", [shared])},
        )
        posts, _, repeated = pages.analyzed_posts(MDG)
        self.assertEqual((len(posts), repeated), (1, 1))
        self.assertTrue(posts[0][0]["analysis"]["result"]["companies"][0]["is_page_owner"])  # pas réécrit comme un groupe

    def test_unanalyzed_posts_ignored_and_pfbid_duplicates_still_reported(self) -> None:
        first = {**post("pfbidA", "Offre longue " * 10), "images": [{"fbid": "9001"}, {"fbid": "9002"}]}
        same_photos = {**first, "post_id": "pfbidB", "scraped_at": "2026-11-25T08:00:00+03:00"}
        pending = {k: v for k, v in post("333", "pas encore analysée").items() if k != "analysis"}
        self.registry(konatoni=self.source("konatoni", "page", [first, same_photos, pending]))
        posts, duplicates, repeated = pages.analyzed_posts(MDG)
        self.assertEqual([p["post_id"] for p, _ in posts], ["pfbidA"])
        self.assertEqual((duplicates, repeated), ({"pfbidB": "pfbidA"}, 0))


if __name__ == "__main__":
    unittest.main()
