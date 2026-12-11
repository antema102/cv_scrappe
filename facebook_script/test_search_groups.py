"""
Recherche Google des groupes Facebook d'emploi (search_groups.py).

Aucun accès réseau, ni Google ni Facebook : pages de résultats factices (test_data/), faux navigateur, fichiers dans
un dossier temporaire. ChromeResolveTest lance un vrai Chrome sans fenêtre sur un serveur local (~15 s) : les
redirections vers facebook.com y sont interceptées avant de partir, et Chrome ne résout de toute façon pas ce nom.

    python -m unittest discover -s facebook_script -p "test_search_groups.py" -v
"""
from __future__ import annotations

import codecs
import csv
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import countries
import search_groups as sg
from countries import COUNTRIES

TEST_DATA = Path(__file__).resolve().parent / "test_data"
FAKE_RESULTS = (TEST_DATA / "fake_google_results.html").read_text(encoding="utf-8")
CIV = COUNTRIES["cote_ivoire"]
NOW = datetime(2026, 12, 10, 14, 30)


def make_hit(group_id: str, name: str = "Offres d'emploi Abidjan", visibility: str = "public",
             members: str = "12 k membres", members_count: int | None = 12000, kind: str = "group",
             snippet: str = "Offres d'emploi et recrutements") -> sg.SearchHit:
    url = (f"https://www.facebook.com/share/g/{group_id}/" if kind == "share"
           else f"https://www.facebook.com/groups/{group_id}/")
    return sg.SearchHit(group_id, url, kind, name, snippet, visibility, members, members_count, 1)


class Quiet(unittest.TestCase):
    """Messages du script masqués pendant les tests."""

    def setUp(self) -> None:
        patcher = mock.patch("builtins.print")
        patcher.start()
        self.addCleanup(patcher.stop)


class TempCountryDir(Quiet):
    """pays/<code>/ redirigé vers un dossier temporaire."""

    def setUp(self) -> None:
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        patcher = mock.patch.object(countries, "COUNTRY_DIR", self.root / "pays")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def write_list(self, code: str, kind: str, text: str) -> Path:
        path = self.root / "pays" / code / f"{kind}.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path


class ParseResultsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.hits = sg.parse_results(FAKE_RESULTS)
        self.by_id = {hit.group_id: hit for hit in self.hits}

    def test_parse_results_groups_and_order(self) -> None:
        self.assertEqual([h.group_id for h in self.hits], ["123456789", "emploiabidjan", "1AbCdEf", "Jobs.Nigeria"])
        self.assertEqual(self.by_id["1AbCdEf"].kind, "share")
        self.assertEqual(self.by_id["123456789"].kind, "group")
        self.assertEqual([h.rank for h in self.hits], [1, 2, 3, 4])

    def test_same_group_once_per_page(self) -> None:
        self.assertEqual(sum(1 for h in self.hits if h.group_id == "123456789"), 1)
        self.assertEqual(self.by_id["123456789"].url, "https://www.facebook.com/groups/123456789/")
        self.assertEqual(self.by_id["emploiabidjan"].url, "https://www.facebook.com/groups/emploiabidjan/")
        self.assertEqual(self.by_id["1AbCdEf"].url, "https://www.facebook.com/share/g/1AbCdEf/")

    def test_name_and_snippet(self) -> None:
        first = self.by_id["123456789"]
        self.assertEqual(first.name, "Offres d'emploi Côte d'Ivoire")
        self.assertIn("Groupe public", first.snippet)
        self.assertNotIn("Offres d'emploi Côte d'Ivoire | Facebook", first.snippet)
        self.assertEqual(self.by_id["1AbCdEf"].name, "Jobs CI")

    def test_visibility_and_members(self) -> None:
        first = self.by_id["123456789"]
        self.assertEqual((first.visibility, first.members, first.members_count), ("public", "12 k membres", 12000))
        private = self.by_id["emploiabidjan"]
        self.assertEqual((private.visibility, private.members_count), ("privé", 3400))
        nigeria = self.by_id["Jobs.Nigeria"]
        self.assertEqual((nigeria.visibility, nigeria.members_count), ("public", 3400))
        self.assertEqual(sg.parse_members("1 M membres")[1], 1000000)
        self.assertEqual(sg.parse_members("12 mil membros")[1], 12000)
        self.assertEqual(sg.parse_members("245 membres"), ("245 membres", 245))
        self.assertEqual(sg.parse_members("aucun chiffre"), ("", None))
        self.assertEqual(sg.parse_visibility("Grupo público"), "public")
        self.assertEqual(sg.parse_visibility("Private group · 10K members"), "privé")
        self.assertEqual(sg.parse_visibility(""), "inconnue")

    def test_next_page_and_count(self) -> None:
        self.assertTrue(sg.has_next_page(FAKE_RESULTS))
        self.assertFalse(sg.has_next_page("<html></html>"))
        self.assertTrue(sg.has_next_page('<a href="/search?start=10" aria-label="Next page">Next</a>'))
        self.assertEqual(sg.result_count("<html></html>"), 0)
        self.assertEqual(sg.result_count(FAKE_RESULTS), 7)

    def test_hit_key(self) -> None:
        self.assertEqual(sg.hit_key(self.by_id["Jobs.Nigeria"]), "jobs.nigeria")
        self.assertEqual(sg.hit_key(self.by_id["1AbCdEf"]), "share:1abcdef")

    def test_fold(self) -> None:
        self.assertEqual(sg.fold("Côte d’Ivoire PRIVÉ"), "cote d'ivoire prive")



REAL_GOTO = (TEST_DATA / "google_results_goto.html").read_text(encoding="utf-8")
REAL_TARGETS = [  # adresses rendues par Google (302) pour les 5 liens de l'extrait réel, dans l'ordre
    "https://www.facebook.com/groups/905014944150480/",
    "https://www.facebook.com/groups/508560393653811/",
    "https://www.facebook.com/groups/789448381073117/",
    "https://www.facebook.com/groups/OffreEmploiRecherche/",
    "https://www.facebook.com/CarriereProPlus/",  # page, pas un groupe
]


class GotoLinksTest(unittest.TestCase):
    """Vraie page du 10/12/2026 : adresse du groupe absente du HTML, seulement /goto?url=<jeton>."""

    def resolver(self):
        calls: list[str] = []
        targets = iter(REAL_TARGETS)

        def resolve(url: str) -> str | None:
            calls.append(url)
            return next(targets, None)
        return resolve, calls

    def test_goto_links_resolved(self) -> None:
        resolve, calls = self.resolver()
        hits = sg.parse_results(REAL_GOTO, resolve)
        self.assertEqual([h.group_id for h in hits],
                         ["905014944150480", "508560393653811", "789448381073117", "OffreEmploiRecherche"])
        self.assertEqual(len(calls), 5)
        self.assertTrue(all(url.startswith("https://www.google.com/goto?url=CAES") for url in calls))
        self.assertEqual(hits[0].name, "OFFRES D'EMPLOI ET OPPORTUNITÉS – CÔTE D'IVOIRE")
        self.assertEqual(hits[0].url, "https://www.facebook.com/groups/905014944150480/")
        self.assertEqual([h.members_count for h in hits], [60700, 2100, 322300, 738000])
        self.assertEqual(hits[0].members, "60,7 k abonnés")
        self.assertIn("partage d", hits[0].snippet)

    def test_goto_links_without_resolver_give_nothing(self) -> None:
        self.assertEqual(sg.parse_results(REAL_GOTO), [])
        self.assertEqual(sg.result_count(REAL_GOTO), 5)
        self.assertTrue(sg.has_next_page(REAL_GOTO))

    def test_only_facebook_results_are_resolved(self) -> None:
        resolve, calls = self.resolver()
        page = ('<div class="g"><a href="/goto?url=XYZ"><h3>Emploi.ci</h3><span>emploi.ci · Offres</span></a></div>'
                '<div class="g"><a href="/goto?url=ABC"><h3>Emplois CI</h3><span>Facebook · Emplois CI</span></a></div>')
        hits = sg.parse_results(page, resolve)
        self.assertEqual(calls, ["https://www.google.com/goto?url=ABC"])
        self.assertEqual([h.group_id for h in hits], ["905014944150480"])

    def test_ai_overview_links_ignored(self) -> None:
        """Bloc « Mode IA » : liens sans titre h3 vers les mêmes groupes, texte de l'IA autour (vu le 10/12/2026)."""
        resolve, calls = self.resolver()
        ai_block = ('<div><h3>Réponse du Mode IA pour groupe offre d’emploi</h3><div>Voici quelques groupes Facebook : '
                    '<a href="/goto?url=AI1">PRO JOB EMPLOI</a> Facebook · Plus de 88,6 k abonnés ; '
                    '<a href="/goto?url=AI2"><span>Facebook</span></a></div></div>')
        hits = sg.parse_results(ai_block + REAL_GOTO, resolve)
        self.assertFalse(any("AI" in url for url in calls))
        self.assertEqual(len(calls), 5)
        self.assertEqual(hits[0].members_count, 60700)

    def test_members_from_followers(self) -> None:
        self.assertEqual(sg.parse_members("Plus de 60,7\xa0k\xa0abonnés"), ("60,7 k abonnés", 60700))
        self.assertEqual(sg.parse_members("12K followers")[1], 12000)
        self.assertEqual(sg.parse_members("3 mil seguidores")[1], 3000)

    def test_resolve_redirect(self) -> None:
        class Response:
            def __init__(self, status: int, location: str = "") -> None:
                self.status_code, self.headers = status, {"Location": location} if location else {}
                self.text = ""

        class Session:
            def __init__(self, result) -> None:
                self.result, self.calls = result, []

            def get(self, url, **kwargs):
                self.calls.append((url, kwargs))
                if isinstance(self.result, Exception):
                    raise self.result
                return self.result

        session = Session(Response(302, "https://www.facebook.com/groups/1/"))
        self.assertEqual(sg.resolve_redirect("https://www.google.com/goto?url=A", session),
                         "https://www.facebook.com/groups/1/")
        self.assertIs(session.calls[0][1]["allow_redirects"], False)
        self.assertIsNone(sg.resolve_redirect("u", Session(Response(200))))
        notice = Response(200)
        notice.text = ('<html><body>Redirection : <a href="https://www.facebook.com/groups/42/">'
                       'https://www.facebook.com/groups/42/</a></body></html>')
        self.assertEqual(sg.resolve_redirect("u", Session(notice)), "https://www.facebook.com/groups/42/")
        self.assertIsNone(sg.resolve_redirect("u", Session(OSError("réseau"))))


class LinkResolverTest(Quiet):
    """Lien /goto : HTTP d'abord (rapide), Chrome quand Google répond par sa page « Validation de votre demande… »."""

    class Browser:
        def __init__(self, target: str | None) -> None:
            self.target, self.calls = target, []

        def resolve(self, url: str) -> str | None:
            self.calls.append(url)
            return self.target

    def make(self, http_targets: list[str | None], browser_target: str | None):
        self.http_calls: list[str] = []
        answers = iter(http_targets)

        def http(url: str) -> str | None:
            self.http_calls.append(url)
            return next(answers, None)
        self.clock = [1000.0]
        browser = self.Browser(browser_target)
        return sg.LinkResolver(browser, http=http, clock=lambda: self.clock[0], http_pause_s=600), browser

    def test_http_answer_used_without_chrome(self) -> None:
        resolver, browser = self.make(["https://www.facebook.com/groups/1/"], "unused")
        self.assertEqual(resolver("g1"), "https://www.facebook.com/groups/1/")
        self.assertEqual(browser.calls, [])

    def test_chrome_after_http_failure_then_http_paused(self) -> None:
        resolver, browser = self.make([None, "https://www.facebook.com/groups/3/"], "https://www.facebook.com/groups/2/")
        self.assertEqual(resolver("g1"), "https://www.facebook.com/groups/2/")
        self.assertEqual(resolver("g2"), "https://www.facebook.com/groups/2/")
        self.assertEqual((self.http_calls, browser.calls), (["g1"], ["g1", "g2"]))  # HTTP en pause : Chrome directement
        self.clock[0] += 601
        self.assertEqual(resolver("g3"), "https://www.facebook.com/groups/3/")  # pause finie : HTTP réessayé
        self.assertEqual(self.http_calls, ["g1", "g3"])

    def test_none_when_http_and_chrome_fail(self) -> None:
        resolver, browser = self.make([None], None)
        with mock.patch("builtins.print") as printed:
            self.assertIsNone(resolver("g1"))
        self.assertEqual(browser.calls, ["g1"])
        self.assertEqual(resolver.unresolved, 1)
        output = "\n".join(str(call.args[0]) for call in printed.call_args_list if call.args)
        self.assertIn("non résolu", output)


class ClassifyTest(TempCountryDir):
    def test_listed_ids_active_and_disabled(self) -> None:
        path = self.write_list("cote_ivoire", "groups", (
            "# Côte d'Ivoire — groupes Facebook à SCRAPER\n\n"
            "https://www.facebook.com/groups/111/\n"
            "#  https://www.facebook.com/groups/Abc/\n"
            "# Offres — groupe public — pas encore membre\n"
        ))
        self.assertEqual(sg.listed_ids(path), {"111", "abc"})
        self.assertEqual(sg.listed_ids(self.root / "absent.txt"), set())

    def test_other_countries_ids(self) -> None:
        self.write_list("senegal", "groups", "https://www.facebook.com/groups/222/\n")
        self.write_list("senegal", "share_groups", "# https://www.facebook.com/groups/Dakar.Jobs/\n")
        self.write_list("cote_ivoire", "groups", "https://www.facebook.com/groups/333/\n")
        others = sg.other_countries_ids(CIV, [CIV, COUNTRIES["senegal"]])
        self.assertEqual(others, {"222": "senegal", "dakar.jobs": "senegal"})

    def test_classify_order(self) -> None:
        def status(hit, own=frozenset(), others=None, added_at=None, preview=False):
            return sg.classify(hit, CIV, set(own), others or {}, added_at, preview)

        self.assertEqual(status(make_hit("AbC", kind="share")), sg.Decision("lien de partage", None))
        self.assertEqual(status(make_hit("111"), own={"111"}), sg.Decision("déjà dans groups.txt", None))
        self.assertEqual(status(make_hit("111"), added_at="2026-12-01T09:00:00"),
                         sg.Decision("retiré de groups.txt (ajouté le 01/12/2026)", None))
        self.assertEqual(status(make_hit("Dakar.Jobs"), others={"dakar.jobs": "senegal"}),
                         sg.Decision("listé pour un autre pays (senegal)", None))
        self.assertEqual(status(make_hit("1", name="Emploi Sénégal")),
                         sg.Decision("écarté : autre pays (Sénégal)", None))
        self.assertEqual(status(make_hit("2", name="Vente voitures Abidjan", snippet="Achat et vente")),
                         sg.Decision("écarté : pas un groupe d'emploi", None))
        # Décision du 10/12/2026 : tout groupe ajouté l'est désactivé, public compris (Google n'affiche plus public / privé)
        self.assertEqual(status(make_hit("3"), preview=True), sg.Decision("à ajouter (désactivé)", "désactivé"))
        self.assertEqual(status(make_hit("3")), sg.Decision("ajouté (désactivé : pas encore membre)", "désactivé"))
        self.assertEqual(status(make_hit("4", visibility="inconnue"), preview=True),
                         sg.Decision("à ajouter (désactivé)", "désactivé"))
        self.assertEqual(status(make_hit("4", visibility="privé")),
                         sg.Decision("ajouté (désactivé : pas encore membre)", "désactivé"))

    def test_other_country_word_boundaries(self) -> None:
        self.assertEqual(sg.mentioned_other_country("Emploi Nigeria", COUNTRIES["niger"]), COUNTRIES["nigeria"])
        self.assertIsNone(sg.mentioned_other_country("Jobs Nigeria", COUNTRIES["nigeria"]))
        self.assertEqual(sg.mentioned_other_country("Emploi Guinée Conakry", COUNTRIES["guinee_equatoriale"]),
                         COUNTRIES["guinee"])
        self.assertEqual(sg.mentioned_other_country("Emploi Guinée Équatoriale", COUNTRIES["guinee"]),
                         COUNTRIES["guinee_equatoriale"])
        self.assertEqual(sg.mentioned_other_country("Offres d'emploi RD Congo", COUNTRIES["congo"]),
                         COUNTRIES["congo_rdc"])
        self.assertIsNone(sg.mentioned_other_country("Emploi Côte d’Ivoire et Sénégal", CIV))
        self.assertIsNone(sg.mentioned_other_country("Recrutement Abidjan", CIV))

    def test_is_job_group(self) -> None:
        for text in ("Offres d'emploi", "RECRUTEMENT Abidjan", "Jobs in Lagos", "Vagas de emprego", "Dépôt de CV",
                     "Carrière et opportunités", "Hiring now"):
            self.assertTrue(sg.is_job_group(text), text)
        for text in ("Vente voitures", "Cvitkovic fans", "Musique ivoirienne"):
            self.assertFalse(sg.is_job_group(text), text)


class StateTest(TempCountryDir):
    def test_state_roundtrip_and_resume(self) -> None:
        path = self.root / "state_cote_ivoire.json"
        state = sg.SearchState.load(path)
        self.assertEqual((state.groups, state.queries), ({}, {}))
        hit = make_hit("123")
        self.assertTrue(state.record(hit, "q1", NOW))
        self.assertFalse(state.record(hit, "q2", NOW + timedelta(hours=1)))
        entry = state.groups["123"]
        self.assertEqual((entry["query"], entry["first_seen"], entry["last_seen"]),
                         ("q1", "2026-12-10T14:30:00", "2026-12-10T15:30:00"))
        state.mark_page("q1", 3, False, NOW)
        self.assertEqual(state.next_page("q1"), 3)
        self.assertFalse(state.query_fresh("q1", 7, NOW))
        state.mark_page("q1", 5, True, NOW)
        self.assertTrue(state.query_fresh("q1", 7, NOW + timedelta(days=6)))
        self.assertFalse(state.query_fresh("q1", 7, NOW + timedelta(days=8)))
        self.assertEqual(state.next_page("q1"), 0)
        self.assertEqual(state.next_page("inconnue"), 0)
        state.mark_added("123", "actif", NOW)
        state.save()
        again = sg.SearchState.load(path)
        self.assertEqual((again.groups, again.queries), (state.groups, state.queries))
        self.assertEqual(again.groups["123"]["added_as"], "actif")
        again.reset_query("q1")
        self.assertNotIn("q1", again.queries)

    def test_record_completes_missing_details(self) -> None:
        state = sg.SearchState.load(self.root / "s.json")
        state.record(make_hit("9", visibility="inconnue", members="", members_count=None), "q", NOW)
        state.record(make_hit("9", visibility="privé", members="3 k membres", members_count=3000), "q", NOW)
        self.assertEqual((state.groups["9"]["visibility"], state.groups["9"]["members_count"]), ("privé", 3000))

    def test_removed_group_is_never_added_again(self) -> None:
        path = self.write_list("cote_ivoire", "groups", "# en-tête\n")
        state = sg.SearchState.load(self.root / "s.json")
        hit = make_hit("777")
        state.record(hit, "q", NOW)
        state.mark_added("777", "actif", NOW)
        decision = sg.classify(hit, CIV, sg.listed_ids(path), {}, state.groups["777"]["added_at"], False)
        self.assertEqual(decision, sg.Decision("retiré de groups.txt (ajouté le 10/12/2026)", None))


class GroupsFileTest(TempCountryDir):
    PROFILE = "my_custom_profile_facebook"

    def items(self) -> list[tuple[sg.SearchHit, str]]:
        public = make_hit("123456789", name="Offres d'emploi Côte d'Ivoire")
        private = make_hit("emploiabidjan", name="Emploi Abidjan", visibility="privé", members="3,4 k membres",
                           members_count=3400)
        return [(public, "actif"), (private, "désactivé")]

    def test_add_block_format(self) -> None:
        path = self.write_list("cote_ivoire", "groups", "# en-tête\n\nhttps://www.facebook.com/groups/1/\n")
        added = sg.add_to_groups_file(path, CIV, self.items(), self.PROFILE, date(2026, 12, 10))
        self.assertEqual(added, 2)
        self.assertEqual(path.read_text(encoding="utf-8"), (
            "# en-tête\n\nhttps://www.facebook.com/groups/1/\n"
            "\n"
            "# --- search_groups.py, recherche Google du 10/12/2026 : 2 groupe(s) ajouté(s) ---\n"
            "# Offres d'emploi Côte d'Ivoire — groupe public · 12 k membres — pas encore membre "
            "(profil my_custom_profile_facebook)\n"
            "https://www.facebook.com/groups/123456789/\n"
            "# Emploi Abidjan — groupe privé · 3,4 k membres — pas encore membre (profil my_custom_profile_facebook)"
            " : rejoindre le groupe puis retirer le # de la ligne suivante\n"
            "# https://www.facebook.com/groups/emploiabidjan/\n"
        ))
        self.assertEqual(countries.list_lines(path), [
            "https://www.facebook.com/groups/1/", "https://www.facebook.com/groups/123456789/"])
        self.assertEqual(sg.listed_ids(path), {"1", "123456789", "emploiabidjan"})

    def test_add_keeps_bom_and_adds_missing_newline(self) -> None:
        path = self.root / "pays" / "cote_ivoire" / "groups.txt"
        path.parent.mkdir(parents=True)
        path.write_bytes(codecs.BOM_UTF8 + b"# en-t\xc3\xaate\r\nhttps://www.facebook.com/groups/1/")
        sg.add_to_groups_file(path, CIV, self.items()[:1], self.PROFILE, date(2026, 12, 10))
        raw = path.read_bytes()
        self.assertTrue(raw.startswith(codecs.BOM_UTF8))
        self.assertFalse(raw[3:].startswith(codecs.BOM_UTF8))
        text = raw[3:].decode("utf-8")
        self.assertTrue(text.startswith("# en-tête\r\nhttps://www.facebook.com/groups/1/\r\n\r\n# --- search_groups.py"))
        self.assertNotIn("\n", text.replace("\r\n", ""))  # fins de ligne Windows gardées partout
        self.assertTrue(text.endswith("https://www.facebook.com/groups/123456789/\r\n"))

    def test_add_creates_missing_file_with_header(self) -> None:
        path = self.root / "pays" / "cote_ivoire" / "groups.txt"
        sg.add_to_groups_file(path, CIV, self.items()[:1], self.PROFILE, date(2026, 12, 10))
        text = path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# Côte d'Ivoire — groupes Facebook à SCRAPER (pages.py)"))
        self.assertEqual(countries.list_lines(path), ["https://www.facebook.com/groups/123456789/"])

    def test_add_nothing_leaves_file_untouched(self) -> None:
        path = self.write_list("cote_ivoire", "groups", "https://www.facebook.com/groups/1/")
        self.assertEqual(sg.add_to_groups_file(path, CIV, [], self.PROFILE, date(2026, 12, 10)), 0)
        self.assertEqual(path.read_text(encoding="utf-8"), "https://www.facebook.com/groups/1/")


class CsvTest(TempCountryDir):
    def test_csv_excel_format(self) -> None:
        path = self.root / "out" / "groupes_cote_ivoire.csv"
        rows = [
            {"statut": "déjà dans groups.txt", "nom": "A", "lien": "l1", "visibilite": "public", "membres": "",
             "membres_nombre": 50000, "extrait": "", "requete": "q", "rang": 1, "trouve_le": "t", "ajoute_le": ""},
            {"statut": "ajouté (actif)", "nom": "B", "lien": "l2", "visibilite": "public", "membres": "1 k membres",
             "membres_nombre": 1000, "extrait": "x;y", "requete": "q", "rang": 2, "trouve_le": "t", "ajoute_le": "t"},
            {"statut": "ajouté (désactivé : pas encore membre)", "nom": "C", "lien": "l3", "visibilite": "privé",
             "membres": "", "membres_nombre": None, "extrait": "", "requete": "q", "rang": 3, "trouve_le": "t",
             "ajoute_le": "t"},
        ]
        sg.write_csv(path, CIV, rows)
        raw = path.read_bytes()
        self.assertTrue(raw.startswith(codecs.BOM_UTF8))
        lines = list(csv.reader(raw[3:].decode("utf-8").splitlines(), delimiter=";"))
        self.assertEqual(lines[0], ["pays", "statut", "nom", "lien", "visibilite", "membres", "membres_nombre",
                                    "extrait", "requete", "rang", "trouve_le", "ajoute_le"])
        self.assertEqual([line[2] for line in lines[1:]], ["B", "C", "A"])
        self.assertEqual(lines[1][0], "Côte d'Ivoire")
        self.assertEqual(lines[1][7], "x;y")



CAPTCHA_PAGE = ('<html><body><form id="captcha-form" action="index"><div class="g-recaptcha"></div></form>'
                "<p>Nos systèmes ont détecté un trafic exceptionnel en provenance de votre réseau.</p></body></html>")
CONSENT_PAGE = ('<html><body><h1>Avant d’accéder à Google</h1><button id="L2AGLb">Tout accepter</button>'
                "</body></html>")
SORRY_URL = "https://www.google.com/sorry/index?continue=https://www.google.com/search"


class ProfilesTest(Quiet):
    def test_check_google_profile(self) -> None:
        for name in ("my_custom_profile_facebook", "my_custom_profile_facebook_share_2", "My_Custom_Profile_WhatsApp",
                     "my_custom_profile_google_anonyme", "a/b", "..\\x", "", "  "):
            with self.assertRaises(ValueError, msg=name):
                sg.check_google_profile(name)
        self.assertEqual(sg.check_google_profile("my_custom_profile_google"),
                         sg.PROJECT_ROOT / "my_custom_profile_google")

    def test_reset_anonymous_profile_refuses_other_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            google = root / sg.GOOGLE_PROFILE
            google.mkdir()
            (google / "Cookies").write_text("x")
            with mock.patch.object(sg, "PROJECT_ROOT", root):
                for path in (google, root / "autre", root.parent / sg.ANON_PROFILE):
                    with self.assertRaises(ValueError, msg=str(path)):
                        sg.reset_anonymous_profile(path)
                self.assertTrue((google / "Cookies").exists())
                anon = root / sg.ANON_PROFILE
                (anon / "Default").mkdir(parents=True)
                (anon / "Default" / "Cookies").write_text("session")
                sg.reset_anonymous_profile(anon)
                self.assertTrue(anon.is_dir())
                self.assertEqual(list(anon.iterdir()), [])
                sg.reset_anonymous_profile(anon)  # dossier vide ou absent : sans erreur
                self.assertTrue(anon.is_dir())

    def test_page_kind(self) -> None:
        self.assertEqual(sg.page_kind(SORRY_URL, "<html></html>"), "captcha")
        self.assertEqual(sg.page_kind("https://www.google.com/search?q=x", CAPTCHA_PAGE), "captcha")
        self.assertEqual(sg.page_kind("https://www.google.com/search?q=x",
                                      "<p>Our systems have detected unusual traffic from your computer</p>"), "captcha")
        self.assertEqual(sg.page_kind("https://consent.google.com/m?continue=x", "<html></html>"), "consent")
        self.assertEqual(sg.page_kind("https://www.google.com/search?q=x", CONSENT_PAGE), "consent")
        self.assertEqual(sg.page_kind("https://www.google.com/search?q=x", FAKE_RESULTS), "results")


class RotationTest(Quiet):
    GOOGLE, ANON = Path("g"), Path("a")

    def test_rotation_order_and_pauses(self) -> None:
        pauses: list[float] = []
        rotation = sg.Rotation(self.GOOGLE, self.ANON, 900, 4, sleep=pauses.append)
        self.assertEqual(rotation.current, self.GOOGLE)
        self.assertEqual([rotation.on_blocked() for _ in range(3)], [self.ANON, self.GOOGLE, self.ANON])
        self.assertEqual(pauses, [900])
        with self.assertRaises(sg.GoogleBlocked):
            rotation.on_blocked()
        self.assertEqual(pauses, [900])

    def test_page_read_resets_the_count(self) -> None:
        rotation = sg.Rotation(self.GOOGLE, self.ANON, 900, 2, sleep=lambda s: None)
        rotation.on_blocked()
        rotation.on_page_read()
        rotation.on_blocked()  # 1 seul blocage d'affilée : pas d'arrêt
        with self.assertRaises(sg.GoogleBlocked):
            rotation.on_blocked()

    def test_rotation_without_google_profile(self) -> None:
        pauses: list[float] = []
        rotation = sg.Rotation(None, self.ANON, 60, 4, sleep=pauses.append)
        self.assertEqual(rotation.current, self.ANON)
        self.assertEqual(rotation.on_blocked(), self.ANON)
        self.assertEqual(pauses, [60])


class FakeDriver:
    def __init__(self, pages: list[tuple[str, str]], links: dict[str, tuple[str | None, str]] | None = None) -> None:
        self.pages, self.loads, self.solved, self.consents, self.waits = list(pages), [], 0, 0, []
        self.links, self.resolves = links or {}, []

    def resolve(self, url: str) -> tuple[str | None, str]:
        self.resolves.append(url)
        return self.links.get(url, (None, "results"))

    def load(self, url: str) -> tuple[str, str]:
        self.loads.append(url)
        return self.pages.pop(0) if len(self.pages) > 1 else self.pages[0]

    def solve_captcha(self) -> None:
        self.solved += 1

    def accept_consent(self) -> bool:
        self.consents += 1
        return True

    def wait(self, seconds: float) -> None:
        self.waits.append(seconds)


class FakeOpener:
    """Un faux navigateur par ouverture, dans l'ordre ; journal des ouvertures / fermetures."""

    def __init__(self, drivers: list[FakeDriver]) -> None:
        self.drivers, self.events = list(drivers), []

    def __call__(self, profile: Path):
        from contextlib import contextmanager

        @contextmanager
        def session():
            driver = self.drivers.pop(0)
            self.events.append(("open", profile))
            try:
                yield driver
            finally:
                self.events.append(("close", profile))
        return session()


RESULTS_URL = "https://www.google.com/search?q=x"


class BrowserTest(Quiet):
    def test_browser_switches_profile_on_captcha(self) -> None:
        blocked, fine = FakeDriver([(SORRY_URL, CAPTCHA_PAGE)]), FakeDriver([(RESULTS_URL, FAKE_RESULTS)])
        opener = FakeOpener([blocked, fine])
        rotation = sg.Rotation(Path("g"), Path("a"), 900, 4, sleep=lambda s: None)
        browser = sg.GoogleBrowser(rotation, opener)
        self.assertEqual(browser.fetch(RESULTS_URL), FAKE_RESULTS)
        self.assertEqual(blocked.solved, 1)
        self.assertEqual(blocked.waits, [15])
        self.assertEqual(opener.events, [("open", Path("g")), ("close", Path("g")), ("open", Path("a"))])
        self.assertEqual(rotation.blocked_in_a_row, 0)
        browser.close()
        self.assertEqual(opener.events[-1], ("close", Path("a")))

    def test_captcha_solved_on_first_profile(self) -> None:
        driver = FakeDriver([(SORRY_URL, CAPTCHA_PAGE), (RESULTS_URL, FAKE_RESULTS)])
        opener = FakeOpener([driver])
        browser = sg.GoogleBrowser(sg.Rotation(Path("g"), Path("a"), 900, 4, sleep=lambda s: None), opener)
        self.assertEqual(browser.fetch(RESULTS_URL), FAKE_RESULTS)
        self.assertEqual((driver.solved, opener.events), (1, [("open", Path("g"))]))

    def test_browser_accepts_consent_then_reads(self) -> None:
        driver = FakeDriver([("https://consent.google.com/m", CONSENT_PAGE), (RESULTS_URL, FAKE_RESULTS)])
        browser = sg.GoogleBrowser(sg.Rotation(Path("g"), Path("a"), 900, 4), FakeOpener([driver]))
        self.assertEqual(browser.fetch(RESULTS_URL), FAKE_RESULTS)
        self.assertEqual((driver.consents, driver.loads), (1, [RESULTS_URL, RESULTS_URL]))

    def test_browser_gives_up_after_max_captchas(self) -> None:
        drivers = [FakeDriver([(SORRY_URL, CAPTCHA_PAGE)]) for _ in range(2)]
        opener = FakeOpener(drivers)
        browser = sg.GoogleBrowser(sg.Rotation(Path("g"), Path("a"), 900, 2, sleep=lambda s: None), opener)
        with self.assertRaises(sg.GoogleBlocked):
            browser.fetch(RESULTS_URL)
        self.assertEqual(opener.events[-1][0], "close")  # Chrome fermé avant l'arrêt

    def test_browser_resolves_link_in_chrome(self) -> None:
        driver = FakeDriver([(RESULTS_URL, FAKE_RESULTS)], {"g1": ("https://www.facebook.com/groups/1/", "results")})
        browser = sg.GoogleBrowser(sg.Rotation(Path("g"), Path("a"), 900, 4), FakeOpener([driver]))
        self.assertEqual(browser.resolve("g1"), "https://www.facebook.com/groups/1/")
        self.assertIsNone(browser.resolve("g2"))
        self.assertEqual(driver.resolves, ["g1", "g2"])

    def test_captcha_while_resolving_skips_links_until_next_page(self) -> None:
        driver = FakeDriver([(RESULTS_URL, FAKE_RESULTS)], {"g1": (None, "captcha")})
        browser = sg.GoogleBrowser(sg.Rotation(Path("g"), Path("a"), 900, 4), FakeOpener([driver]))
        self.assertIsNone(browser.resolve("g1"))
        self.assertIsNone(browser.resolve("g2"))  # captcha : pas un lien de plus sur cette page
        self.assertEqual(driver.resolves, ["g1"])
        browser.fetch(RESULTS_URL)  # page suivante lue : les liens sont de nouveau ouverts
        browser.resolve("g3")
        self.assertEqual(driver.resolves, ["g1", "g3"])

    def test_google_hosts(self) -> None:
        for host in ("www.google.com", "www.google.ci", "consent.google.com", "google.co.ke", "www.google.com.ng"):
            self.assertTrue(sg.is_google_host(host), host)
        for host in ("www.facebook.com", "google.evil.com", "www.emploi.ci", "notgoogle.com", "127.0.0.1", ""):
            self.assertFalse(sg.is_google_host(host), host)

    def test_chrome_options_never_resolve_facebook(self) -> None:
        """Filet de sécurité : Chrome ne peut pas joindre facebook.com, même si l'interception d'un lien échouait."""
        options = sg.chrome_options(Path("p"), headless=True)
        self.assertIn("facebook.com", options["host_resolver_rules"])
        self.assertIn("~NOTFOUND", options["host_resolver_rules"])
        self.assertEqual((options["uc"], options["headless"], options["user_data_dir"]), (True, True, "p"))



def results_page(groups: list[tuple[str, str, str]], next_page: bool = True, other_results: int = 0) -> str:
    blocks = "".join(
        f'<div class="g"><a href="https://www.facebook.com/groups/{gid}/"><h3>{name} | Facebook</h3></a>'
        f"<div><span>{snippet}</span></div></div>" for gid, name, snippet in groups)
    blocks += "".join(f'<div class="g"><a href="https://example.com/{n}"><h3>Autre site {n}</h3></a></div>'
                      for n in range(other_results))
    nav = '<a id="pnnext" href="/search?start=10">Suivant</a>' if next_page else ""
    return f"<html><body><div id='search'>{blocks}</div>{nav}</body></html>"


EMPTY_PAGE = results_page([], next_page=False)
PUBLIC_JOB = ("1001", "Offres d'emploi Abidjan", "Groupe public · 12 k membres")
PRIVATE_JOB = ("emploi.ci", "Recrutement Côte d'Ivoire", "Groupe privé · 3 k membres")
NOT_JOB = ("2002", "Vente voitures Abidjan", "Groupe public · 40 k membres")


class FakeSearchBrowser:
    """fetch(url) -> page préparée pour (recherche, start) ; une exception préparée est levée ; sinon page vide."""

    def __init__(self, pages: dict[tuple[str, int], object] | None = None,
                 links: dict[str, str] | None = None) -> None:
        self.pages, self.urls, self.links, self.resolved = pages or {}, [], links or {}, []

    def resolve(self, url: str) -> str | None:
        self.resolved.append(url)
        return self.links.get(url)

    def fetch(self, url: str) -> str:
        from urllib.parse import parse_qs, urlparse
        self.urls.append(url)
        query = parse_qs(urlparse(url).query)
        page = self.pages.get((query["q"][0], int(query["start"][0])), EMPTY_PAGE)
        if isinstance(page, BaseException):
            raise page
        return page


def search(state: "sg.SearchState", browser: FakeSearchBrowser, queries: list[str], **options) -> None:
    settings = {"max_pages": 5, "fresh": False, "refresh_days": 7, "delay": lambda: None, "now": lambda: NOW}
    sg.search_country(CIV, queries, state, browser, **(settings | options))


class SearchTest(TempCountryDir):
    def test_queries_for_languages(self) -> None:
        civ = sg.queries_for(CIV, [])
        self.assertEqual(len(civ), 5)
        self.assertEqual(civ[0], "groupe offre d'emploi Côte d'Ivoire facebook")
        self.assertIn("site:facebook.com/groups recrutement Côte d'Ivoire", civ)
        self.assertEqual(sg.queries_for(COUNTRIES["kenya"], [])[0], "Kenya jobs facebook group")
        self.assertEqual(sg.queries_for(COUNTRIES["angola"], [])[0], "grupo emprego Angola facebook")
        extra = sg.queries_for(CIV, ["emploi {pays} abidjan", "groupe offre d'emploi {pays} facebook"])
        self.assertEqual((len(extra), extra[-1]), (6, "emploi Côte d'Ivoire abidjan"))

    def test_search_url(self) -> None:
        url = sg.search_url("groupe offre d'emploi Côte d'Ivoire", "fr", 20)
        self.assertTrue(url.startswith("https://www.google.com/search?q=groupe+offre+d%27emploi+C%C3%B4te"))
        for part in ("hl=fr", "filter=0", "start=20"):
            self.assertIn(part, url)

    def test_search_stops_without_next_page(self) -> None:
        state = sg.SearchState.load(self.root / "s.json")
        browser = FakeSearchBrowser({("q", 0): results_page([PUBLIC_JOB], next_page=False)})
        search(state, browser, ["q"])
        self.assertEqual(len(browser.urls), 1)
        self.assertEqual(state.queries["q"]["finished"], True)
        self.assertIn("1001", state.groups)
        self.assertTrue((self.root / "s.json").exists())

    def test_search_stops_after_two_pages_without_group(self) -> None:
        state = sg.SearchState.load(self.root / "s.json")
        browser = FakeSearchBrowser({
            ("q", 0): results_page([PUBLIC_JOB]),
            ("q", 10): results_page([], other_results=3),
            ("q", 20): results_page([], other_results=3),
            ("q", 30): results_page([PRIVATE_JOB]),
        })
        search(state, browser, ["q"])
        self.assertEqual(len(browser.urls), 3)
        self.assertEqual(state.queries["q"], {"pages_done": 3, "finished": True, "at": "2026-12-10T14:30:00"})

    def test_search_stops_at_max_pages(self) -> None:
        state = sg.SearchState.load(self.root / "s.json")
        browser = FakeSearchBrowser({("q", start): results_page([(f"g{start}", "Emploi", "")]) for start in (0, 10, 20)})
        search(state, browser, ["q"], max_pages=2)
        self.assertEqual(len(browser.urls), 2)
        self.assertTrue(state.queries["q"]["finished"])

    def test_search_resolves_goto_links(self) -> None:
        state = sg.SearchState.load(self.root / "s.json")
        browser = FakeSearchBrowser({("q", 0): REAL_GOTO})
        targets = iter(REAL_TARGETS)
        search(state, browser, ["q"], max_pages=1, resolve=lambda url: next(targets, None))
        self.assertEqual(sorted(state.groups), ["508560393653811", "789448381073117", "905014944150480",
                                                "offreemploirecherche"])

    def test_search_resumes_and_skips_fresh(self) -> None:
        state = sg.SearchState.load(self.root / "s.json")
        state.mark_page("q1", 5, True, NOW - timedelta(days=1))
        state.mark_page("q2", 2, False, NOW - timedelta(hours=1))
        browser = FakeSearchBrowser({("q2", 20): results_page([PUBLIC_JOB], next_page=False)})
        search(state, browser, ["q1", "q2"])
        self.assertEqual([u.split("start=")[1] for u in browser.urls], ["20"])
        self.assertEqual(state.queries["q2"]["pages_done"], 3)
        browser = FakeSearchBrowser()
        search(state, browser, ["q1"], fresh=True)
        self.assertEqual(len(browser.urls), 1)
        self.assertIn("start=0", browser.urls[0])


class RunCountryTest(TempCountryDir):
    HEADER = "# Côte d'Ivoire — groupes Facebook à SCRAPER (pages.py) : un lien par ligne.\n\n"
    EXISTING = "https://www.facebook.com/groups/1126100688187856/\n"

    def setUp(self) -> None:
        super().setUp()
        self.out = self.root / "out"
        patcher = mock.patch.object(sg, "OUTPUT_DIR", self.out)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(sg.scrape_profiles, "load_mapping", return_value={})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.groups_file = self.write_list("cote_ivoire", "groups", self.HEADER + self.EXISTING)
        self.first_query = sg.queries_for(CIV, [])[0]

    def args(self, *extra: str):
        return sg.build_parser().parse_args(["--country", "cote_ivoire", "--delay-min", "0", "--delay-max", "0", *extra])

    def csv_rows(self) -> list[dict[str, str]]:
        with open(self.out / "groupes_cote_ivoire.csv", encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle, delimiter=";"))

    def test_run_country_adds_and_writes_csv(self) -> None:
        browser = FakeSearchBrowser({(self.first_query, 0):
                                     results_page([PUBLIC_JOB, PRIVATE_JOB, NOT_JOB], next_page=False)})
        report = sg.run_country(CIV, self.args(), browser, lambda: NOW)
        self.assertEqual((report.added_disabled, report.new), (2, 3))
        self.assertEqual((report.active_before, report.active_after), (1, 1))
        self.assertEqual(countries.list_lines(self.groups_file), ["https://www.facebook.com/groups/1126100688187856/"])
        text = self.groups_file.read_text(encoding="utf-8")
        self.assertIn("# https://www.facebook.com/groups/emploi.ci/", text)
        self.assertIn("# https://www.facebook.com/groups/1001/", text)
        statuses = {row["lien"]: row["statut"] for row in self.csv_rows()}
        self.assertEqual(statuses, {
            "https://www.facebook.com/groups/1001/": "ajouté (désactivé : pas encore membre)",
            "https://www.facebook.com/groups/emploi.ci/": "ajouté (désactivé : pas encore membre)",
            "https://www.facebook.com/groups/2002/": "écarté : pas un groupe d'emploi",
        })
        self.assertEqual(self.csv_rows()[0]["ajoute_le"], "10/12/2026")

        again = FakeSearchBrowser()
        report = sg.run_country(CIV, self.args(), again, lambda: NOW + timedelta(days=1))
        self.assertEqual(again.urls, [])
        self.assertEqual((report.added_disabled, report.new), (0, 0))
        self.assertEqual(sorted(row["statut"] for row in self.csv_rows()),
                         ["déjà dans groups.txt", "déjà dans groups.txt", "écarté : pas un groupe d'emploi"])

    def test_preview_does_not_touch_groups_file(self) -> None:
        before = self.groups_file.read_bytes()
        browser = FakeSearchBrowser({(self.first_query, 0): results_page([PUBLIC_JOB], next_page=False)})
        report = sg.run_country(CIV, self.args("--preview"), browser, lambda: NOW)
        self.assertEqual(self.groups_file.read_bytes(), before)
        self.assertEqual(report.added_disabled, 0)
        self.assertEqual([row["statut"] for row in self.csv_rows()], ["à ajouter (désactivé)"])
        state = sg.SearchState.load(self.out / "state_cote_ivoire.json")
        self.assertIsNone(state.groups["1001"]["added_at"])
        self.assertTrue(state.queries[self.first_query]["finished"])

    def test_interrupt_writes_state_and_csv_not_groups_file(self) -> None:
        before = self.groups_file.read_bytes()
        browser = FakeSearchBrowser({(self.first_query, 0): results_page([PUBLIC_JOB]),
                                     (self.first_query, 10): KeyboardInterrupt()})
        with self.assertRaises(KeyboardInterrupt):
            sg.run_country(CIV, self.args(), browser, lambda: NOW)
        self.assertEqual(self.groups_file.read_bytes(), before)
        self.assertIn("1001", sg.SearchState.load(self.out / "state_cote_ivoire.json").groups)
        self.assertEqual([row["statut"] for row in self.csv_rows()], ["à ajouter (désactivé)"])

    def test_blocked_country_still_adds_found_groups(self) -> None:
        browser = FakeSearchBrowser({(self.first_query, 0): results_page([PUBLIC_JOB]),
                                     (self.first_query, 10): sg.GoogleBlocked("bloqué")})
        with self.assertRaises(sg.GoogleBlocked):
            sg.run_country(CIV, self.args(), browser, lambda: NOW)
        self.assertIn("# https://www.facebook.com/groups/1001/", self.groups_file.read_text(encoding="utf-8"))
        self.assertEqual([row["statut"] for row in self.csv_rows()], ["ajouté (désactivé : pas encore membre)"])

    def test_goto_links_resolved_in_chrome_when_http_fails(self) -> None:
        """Google répond par sa page « Validation de votre demande… » au lieu d'une redirection : Chrome prend le relais."""
        import re
        gotos = ["https://www.google.com/goto?url=" + token.replace("&amp;", "&")
                 for token in re.findall(r'href="/goto\?url=([^"]+)"', REAL_GOTO)]
        browser = FakeSearchBrowser({(self.first_query, 0): REAL_GOTO}, links=dict(zip(gotos, REAL_TARGETS)))
        with mock.patch.object(sg, "resolve_redirect", return_value=None) as http:
            sg.run_country(CIV, self.args("--preview", "--max-pages", "1"), browser, lambda: NOW)
        self.assertEqual(http.call_count, 1)  # premier échec HTTP : les liens suivants passent directement par Chrome
        self.assertEqual(len(browser.resolved), 5)
        self.assertEqual(sorted(sg.SearchState.load(self.out / "state_cote_ivoire.json").groups),
                         ["508560393653811", "789448381073117", "905014944150480", "offreemploirecherche"])

    def test_new_country_stays_inactive(self) -> None:
        """Pays sans lien actif : les groupes ajoutés (désactivés) ne le font pas scraper par run_daily.py."""
        self.write_list("kenya", "groups", "# Kenya\n")
        browser = FakeSearchBrowser({(sg.queries_for(COUNTRIES["kenya"], [])[0], 0):
                                     results_page([("3003", "Kenya Jobs", "Public group · 5K members")], False)})
        args = sg.build_parser().parse_args(["--country", "kenya", "--delay-min", "0", "--delay-max", "0"])
        report = sg.run_country(COUNTRIES["kenya"], args, browser, lambda: NOW)
        self.assertEqual((report.active_before, report.active_after, report.added_disabled), (0, 0, 1))
        self.assertNotIn(COUNTRIES["kenya"], countries.active_countries("pages", "groups"))


class ChromeResolveTest(unittest.TestCase):
    """
    Vrai Chrome sans fenêtre, serveur local qui imite les liens /goto de Google (302, ou page en JavaScript), joint
    sous le nom www.google.co.zz (règle ajoutée pour le test : jamais un vrai site).
    """

    FB_302 = "https://www.facebook.com/groups/123/"
    FB_JS = "https://www.facebook.com/groups/456/"
    ELSEWHERE = "https://www.offres.invalid/emploi"  # autre site : noté puis refusé, jamais chargé

    @classmethod
    def setUpClass(cls) -> None:
        import http.server
        import threading
        seen = cls.seen = []
        redirects = {"/redirect": cls.FB_302, "/hop": "/redirect", "/elsewhere": cls.ELSEWHERE}
        pages = {
            "/js": ("<html><head><title>Google</title></head><body>Validation de votre demande… Vous pourrez continuer "
                    "dans quelques secondes.<script>setTimeout(() => { location.href = \"%s\"; }, 1000)</script>"
                    "</body></html>" % cls.FB_JS),
            "/plain": "<html><body><h3>Résultats ordinaires</h3></body></html>",
        }

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                seen.append(self.path)
                path = self.path.split("?")[0]
                if path in redirects:
                    self.send_response(302)
                    self.send_header("Location", redirects[path])
                    self.end_headers()
                    return
                body = pages.get(path, pages["/plain"]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:
                pass

        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://www.google.co.zz:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def test_links_caught_before_reaching_facebook(self) -> None:
        import scraper as fb
        from seleniumbase import SB
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, mock.patch("builtins.print"):
            options = sg.chrome_options(Path(tmp) / "profil", headless=True)
            options["host_resolver_rules"] += ", MAP www.google.co.zz 127.0.0.1"
            with SB(**options) as sb:
                fb._activate_cdp_mode(sb)
                driver = sg.ChromeDriver(sb)
                self.assertEqual(driver.resolve(self.base + "/redirect"), (self.FB_302, "results"))
                # adresse intermédiaire qui contient « facebook.com » sans être Facebook : laissée passer
                self.assertEqual(driver.resolve(self.base + "/hop?q=site%3Afacebook.com%2Fgroups"),
                                 (self.FB_302, "results"))
                self.assertEqual(driver.resolve(self.base + "/js"), (self.FB_JS, "results"))
                started = time.monotonic()
                self.assertEqual(driver.resolve(self.base + "/elsewhere"), (self.ELSEWHERE, "results"))
                self.assertLess(time.monotonic() - started, 5)  # sans attendre la fin du délai
                self.assertEqual(driver.resolve(self.base + "/plain", timeout=3), (None, "results"))
                # interception levée après chaque lien : une page de résultats ordinaire se lit normalement
                _, html = driver.load(self.base + "/plain?q=site%3Afacebook.com")
                self.assertIn("Résultats ordinaires", html)
                # filet de sécurité bien transmis à Chrome (vérifié sans jamais tenter de joindre Facebook)
                sb.goto("chrome://version")
                command_line = fb._run_js(sb, "JSON.stringify(document.body.innerText)") or ""
                # Windows affiche la valeur entre guillemets (« --host-resolver-rules="MAP …" ») : affichage seulement,
                # la règle s'applique (vérifié le 10/12/2026 avec un nom envoyé vers le serveur local)
                self.assertRegex(command_line, r'--host-resolver-rules="?MAP \*facebook\.com ~NOTFOUND')
        self.assertIn("/hop?q=site%3Afacebook.com%2Fgroups", self.seen)


class MainTest(Quiet):
    def test_main_refuses_facebook_profile(self) -> None:
        with mock.patch.object(sg, "open_chrome") as chrome:
            code = sg.main(["--country", "cote_ivoire", "--google-profile", "my_custom_profile_facebook"])
        self.assertEqual(code, 2)
        chrome.assert_not_called()

    def test_main_requires_a_country(self) -> None:
        from contextlib import redirect_stderr
        from io import StringIO
        with self.assertRaises(SystemExit), redirect_stderr(StringIO()) as err:
            sg.main([])
        self.assertIn("précisez --country", err.getvalue())


if __name__ == "__main__":
    unittest.main()
