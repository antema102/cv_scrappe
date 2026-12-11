"""
facebook_script/search_groups.py
================================
Cherche sur Google les groupes Facebook d'offres d'emploi d'un pays, les écrit dans un CSV et ajoute les nouveaux
dans pays/<code>/groups.txt pour que pages.py les scrape (spec docs/superpowers/specs/2026-12-10-recherche-groupes-
google-design.md, validée le 10/12/2026).

    python facebook_script/search_groups.py --login                          # connecter le profil Google (fenêtre, ENTRÉE)
    python facebook_script/search_groups.py --country cote_ivoire --preview  # recherche + CSV, groups.txt inchangé
    python facebook_script/search_groups.py --country cote_ivoire            # recherche + CSV + ajout dans groups.txt
    python facebook_script/search_groups.py --countries kenya,nigeria
    python facebook_script/search_groups.py --all-countries                  # les 55 pays, à la suite (plusieurs heures)
    python facebook_script/search_groups.py --country cameroun --query "emploi douala groupe facebook"
    python facebook_script/search_groups.py --country cameroun --fresh       # refait aussi les recherches récentes

Ajout dans groups.txt (décision de l'utilisateur du 10/12/2026 : Google n'affiche plus si un groupe est public ou
privé) : tout nouveau groupe est ajouté DÉSACTIVÉ (« # https://… », à activer une fois le groupe rejoint), sous un
commentaire « pas encore membre (profil …) » ; aucun pays ne se met donc à être scrapé tout seul. Jamais ajouté :
groupe déjà listé (même désactivé), listé pour un autre pays, retiré à la main après un ajout, nom citant un autre
pays, sans mot d'emploi.

Captcha : profil Google connecté (my_custom_profile_google, jamais effacé) puis profil anonyme recréé à neuf (cache et
cookies effacés), en alternance avec des pauses ; arrêt après plusieurs blocages d'affilée. Jamais un profil Facebook
ou WhatsApp du projet.
"""

from __future__ import annotations

import argparse
import asyncio
import codecs
import csv
import json
import os
import random
import re
import shutil
import sys
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager, suppress
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qs, urlencode, urljoin, urlparse

import requests
from bs4 import BeautifulSoup, Tag
from mycdp import fetch as cdp_fetch  # installé avec seleniumbase (pilote du mode CDP)
from mycdp import network as cdp_network
from mycdp import page as cdp_page
from seleniumbase import SB

import countries
import scrape_profiles

import scraper as fb
from countries import COUNTRIES, LIST_HEADERS, CountryProfile, find_country, list_file, parse_countries

PROJECT_ROOT = Path(__file__).resolve().parent.parent
GOOGLE_PROFILE = "my_custom_profile_google"  # connecté à un compte Google (--login), jamais effacé
ANON_PROFILE = "my_custom_profile_google_anonyme"  # recréé vide à chaque ouverture (cache et cookies effacés)
FORBIDDEN_PROFILE_PREFIXES = ("my_custom_profile_facebook", "my_custom_profile_whatsapp")
OUTPUT_DIR = PROJECT_ROOT / "downloaded_files" / "facebook_group_search"

GOOGLE_URL = "https://www.google.com"
SHARE_URL_RE = re.compile(r"facebook\.com/share/g/([^/?#&\s]+)", re.I)
# Adresses /groups/<x>/ de Facebook qui ne sont pas des groupes
NOT_GROUP_IDS = frozenset({
    "feed", "discover", "joins", "search", "create", "notifications", "your_posts", "categories", "browse", "learning",
})
TITLE_SUFFIX_RE = re.compile(r"\s*[|\-–—·]\s*facebook\s*$", re.I)
NEXT_PAGE_LABELS = ("page suivante", "next page", "proxima pagina")
SNIPPET_MAX_CHARS = 300
CLIMB_MAX_LEVELS = 8
# Google écrit « 12 k membres », ou depuis décembre 2026 « Plus de 60,7 k abonnés » sous le titre
MEMBERS_RE = re.compile(
    r"(?P<num>\d+(?:[.,\s]\d+)*)\s*(?P<unit>k|m|mil|millions?)?\s*\+?\s*"
    r"(?:membres?|members?|membros?|abonn[eé]e?s?|followers?|seguidores?)(?!\w)", re.I
)
UNIT_FACTORS = {"k": 1000, "m": 1_000_000, "mil": 1000, "million": 1_000_000, "millions": 1_000_000}
VISIBILITY_RES = (
    ("public", re.compile(r"\b(?:groupe public|public group|grupo publico)\b")),
    ("privé", re.compile(r"\b(?:groupe prive|private group|grupo privado)\b")),
)


@dataclass(slots=True)
class SearchHit:
    group_id: str  # id tel qu'écrit dans l'adresse (casse gardée) ; code du lien pour un lien de partage
    url: str  # https://www.facebook.com/groups/<id>/ ou https://www.facebook.com/share/g/<code>/
    kind: str  # "group" ou "share"
    name: str
    snippet: str
    visibility: str  # "public", "privé", "inconnue"
    members: str  # texte brut (« 12 k membres »), "" si absent
    members_count: int | None
    rank: int  # position parmi les groupes de la page, à partir de 1


def fold(text: str) -> str:
    """Minuscules, sans accents, apostrophes typographiques ramenées à « ' »."""
    decomposed = unicodedata.normalize("NFKD", (text or "").replace("’", "'").replace("‘", "'"))
    return "".join(char for char in decomposed if not unicodedata.combining(char)).lower()


def hit_key(hit: SearchHit) -> str:
    return f"share:{hit.group_id.lower()}" if hit.kind == "share" else hit.group_id.lower()


def parse_visibility(text: str) -> str:
    folded = fold(text)
    found = [(match.start(), label) for label, regex in VISIBILITY_RES if (match := regex.search(folded))]
    return min(found)[1] if found else "inconnue"


def parse_members(text: str) -> tuple[str, int | None]:
    """« 12 k membres » -> ("12 k membres", 12000) ; ("", None) si aucun nombre de membres."""
    match = MEMBERS_RE.search(text or "")
    if not match:
        return "", None
    raw = re.sub(r"\s+", " ", match.group(0)).strip()
    number, unit = match.group("num"), (match.group("unit") or "").lower()
    try:
        if unit:
            value = float(re.sub(r"\s", "", number).replace(",", "."))
            return raw, int(round(value * UNIT_FACTORS[unit]))
        return raw, int(re.sub(r"[.,\s]", "", number))
    except ValueError:
        return raw, None


def _unwrap(href: str) -> str:
    """Lien de redirection Google (/url?q=… ou /url?url=…) -> adresse cible."""
    href = (href or "").strip()
    parsed = urlparse(urljoin(GOOGLE_URL, href))
    if parsed.path == "/url" and "google." in parsed.netloc:
        query = parse_qs(parsed.query)
        for key in ("q", "url"):
            if query.get(key):
                return query[key][0]
    return href


def _link_target(href: str) -> tuple[str, str, str] | None:
    """(kind, id, adresse normalisée) d'un lien vers un groupe Facebook, sinon None."""
    href = _unwrap(href)
    share = SHARE_URL_RE.search(href)
    if share:
        code = share.group(1)
        return "share", code, f"https://www.facebook.com/share/g/{code}/"
    target = fb.parse_group_url(href)
    if target is None or target.group_id.lower() in NOT_GROUP_IDS:
        return None
    return "group", target.group_id, target.group_url


def _google_redirect(href: str) -> str | None:
    """Adresse absolue d'un lien de redirection Google dont la cible n'est pas lisible (/goto?url=<jeton>), sinon None."""
    absolute = urljoin(GOOGLE_URL, (href or "").strip())
    parsed = urlparse(absolute)
    if "google." not in parsed.netloc or parsed.path not in ("/goto", "/url"):
        return None
    return absolute if _unwrap(href) == (href or "").strip() or not _unwrap(href).startswith("http") else None


HTTP_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                              "Chrome/143.0 Safari/537.36", "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8"}
_http_session: requests.Session | None = None


def resolve_redirect(url: str, session: Any = None) -> str | None:
    """
    Cible d'un lien /goto de Google, lue dans l'en-tête Location de sa réponse 302 sans suivre la redirection :
    jamais de requête vers Facebook. None si Google ne redirige pas — après quelques liens il répond 200 avec une page
    « Validation de votre demande… » en JavaScript (vu le 10/12/2026, cookies ou non) — ou en cas d'erreur réseau.
    """
    global _http_session
    if session is None:
        _http_session = _http_session or requests.Session()
        session = _http_session
    try:
        response = session.get(url, headers=HTTP_HEADERS, allow_redirects=False, timeout=20)
    except Exception:  # requests.RequestException, OSError : LinkResolver passe alors par Chrome
        return None
    if 300 <= response.status_code < 400 and response.headers.get("Location"):
        return response.headers["Location"]
    if response.status_code == 200:  # page « Redirection » de Google : le lien de destination est dans la page
        for href in re.findall(r'href="(https?://[^"]+)"', getattr(response, "text", "") or ""):
            if _link_target(href.replace("&amp;", "&")) is not None:
                return href.replace("&amp;", "&")
    return None


HTTP_RESOLVE_PAUSE = 600.0  # s sans essai HTTP après un échec : Google continue de répondre par sa page de validation


class LinkResolver:
    """
    Cible d'un lien /goto : par HTTP d'abord (≈ 0,3 s, réponse 302), sinon dans Chrome (page de validation en
    JavaScript, quelques secondes), qui ne contacte jamais Facebook (GoogleBrowser.resolve). Après un échec HTTP, les
    liens passent directement par Chrome pendant http_pause_s.
    """

    def __init__(self, browser: Any, http: Callable[[str], str | None] | None = None,
                 clock: Callable[[], float] = time.monotonic, http_pause_s: float = HTTP_RESOLVE_PAUSE) -> None:
        self.browser, self.http = browser, http if http is not None else resolve_redirect
        self.clock, self.http_pause_s = clock, http_pause_s
        self._http_after = 0.0
        self.unresolved = 0

    def __call__(self, url: str) -> str | None:
        if self.clock() >= self._http_after:
            target = self.http(url)
            if target:
                return target
            self._http_after = self.clock() + self.http_pause_s
            print(f"    [INFO] Google ne redirige plus les liens par HTTP : ouverture dans Chrome pendant "
                  f"{self.http_pause_s / 60:.0f} min (Facebook jamais contacté)")
        target = self.browser.resolve(url)
        if not target:
            self.unresolved += 1
            print("    [WARN] Lien Google non résolu (ni par HTTP ni dans Chrome)")
        return target


def _clean_title(text: str) -> str:
    title = re.sub(r"\s+", " ", text or "").strip()
    return TITLE_SUFFIX_RE.sub("", title).strip()


def _target_key(kind: str, ident: str) -> str:
    return f"{kind}:{ident.lower()}"


def _result_block(anchor: Tag, key: str) -> Tag:
    """Plus grand ancêtre du lien qui ne contient aucun autre résultat (autre titre h3, lien vers un autre groupe)."""
    node = anchor
    own_titles = set(map(id, anchor.find_all("h3")))
    for _ in range(CLIMB_MAX_LEVELS):
        parent = node.parent
        if not isinstance(parent, Tag) or parent.name in ("body", "html", "[document]"):
            break
        if any(id(h3) not in own_titles for h3 in parent.find_all("h3")):
            break
        others = (_link_target(a.get("href", "")) for a in parent.find_all("a", href=True))
        if any(target and _target_key(target[0], target[1]) != key for target in others):
            break
        node = parent
    return node


def _snippet(block: Tag, title: str) -> str:
    parts = [
        text for text in block.find_all(string=True)
        if text.parent is not None and text.parent.name not in ("h3", "cite", "script", "style")
        and not text.find_parent(["h3", "cite"])
    ]
    snippet = re.sub(r"\s+", " ", " ".join(parts)).strip()
    if title and snippet.startswith(title):
        snippet = snippet[len(title):].strip()
    return snippet[:SNIPPET_MAX_CHARS]


def parse_results(html: str, resolve: Callable[[str], str | None] | None = None) -> list[SearchHit]:
    """
    Groupes Facebook d'une page de résultats Google, dans l'ordre, un seul par groupe. Lien direct (ou /url?q=)
    lu tel quel ; lien /goto?url=<jeton> (adresse absente du HTML, vu le 10/12/2026) résolu par `resolve`, seulement
    pour un résultat marqué « Facebook ».
    """
    soup = BeautifulSoup(html or "", "html.parser")
    hits: dict[str, SearchHit] = {}
    resolved: dict[str, str | None] = {}
    for anchor in soup.find_all("a", href=True):
        if anchor.find("h3") is None:
            # Un résultat = un lien-titre (h3). Les autres liens (bloc « Mode IA », fil d'Ariane…) répètent les mêmes
            # groupes au milieu d'un texte qui n'est pas le leur, et chacun coûterait une requête de plus à Google
            continue
        target = _link_target(anchor["href"])
        redirect = _google_redirect(anchor["href"]) if target is None and resolve is not None else None
        if redirect and "facebook" in fold(_result_block(anchor, "").get_text(" ")):
            if redirect not in resolved:
                resolved[redirect] = resolve(redirect)
            target = _link_target(resolved[redirect] or "")
        if target is None:
            continue
        kind, ident, url = target
        key = _target_key(kind, ident)
        h3 = anchor.find("h3")
        name = _clean_title(h3.get_text(" ") if h3 else anchor.get_text(" "))
        block = _result_block(anchor, key)
        snippet = _snippet(block, name)
        text = f"{name} {block.get_text(' ')}"  # « abonnés » de Google : dans un <cite>, hors de l'extrait
        visibility = parse_visibility(text)
        members, members_count = parse_members(text)
        known = hits.get(key)
        if known is None:
            hits[key] = SearchHit(ident, url, kind, name, snippet, visibility, members, members_count, len(hits) + 1)
            continue
        # Même groupe plus bas (fil d'Ariane, liens annexes) : seulement ce qui manquait
        known.name = known.name or name
        known.snippet = known.snippet or snippet
        if known.visibility == "inconnue":
            known.visibility = visibility
        if known.members_count is None and members_count is not None:
            known.members, known.members_count = members, members_count
    return list(hits.values())


def result_count(html: str) -> int:
    """Titres de résultats (h3 dans un lien) : 0 = page sans aucun résultat."""
    soup = BeautifulSoup(html or "", "html.parser")
    return sum(1 for h3 in soup.find_all("h3") if h3.find_parent("a") is not None)


def has_next_page(html: str) -> bool:
    soup = BeautifulSoup(html or "", "html.parser")
    if soup.select_one("a#pnnext"):
        return True
    return any(fold(a.get("aria-label", "")).strip() in NEXT_PAGE_LABELS for a in soup.find_all("a"))


# ---------------------------------------------------------------------------
# Classement des groupes trouvés
# ---------------------------------------------------------------------------

# Sous-chaînes du texte plié (nom + extrait) qui font un groupe d'emploi ; « cv » seulement en mot entier
JOB_STEMS = (
    "emploi", "offre", "recrut", "job", "travail", "stage", "carriere", "vacanc", "hiring", "career", "emprego",
    "vaga", "trabalho", "opportunit", "embauche", "employ",
)
JOB_WORD_RE = re.compile(r"\bcv\b")
VISIBILITY_LABELS = {"public": "groupe public", "privé": "groupe privé"}
DISABLED_HINT = " : rejoindre le groupe puis retirer le # de la ligne suivante"


@dataclass(frozen=True, slots=True)
class Decision:
    status: str  # colonne « statut » du CSV
    action: str | None  # "actif", "désactivé" (ajout dans groups.txt) ou None


def listed_ids(path: Path) -> set[str]:
    """Ids (minuscules) des groupes d'un fichier de liens : lignes actives ET désactivées (« # https://… »)."""
    if not path.exists():
        return set()
    found: set[str] = set()
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        text = line.strip()
        if text.startswith("#"):
            text = text.lstrip("#").strip()
            if not text.lower().startswith("http"):
                continue  # commentaire ordinaire
        target = fb.parse_group_url(text) if text else None
        if target is not None:
            found.add(target.group_id.lower())
    return found


def other_countries_ids(country: CountryProfile, all_countries: Iterable[CountryProfile] | None = None) -> dict[str, str]:
    """{id: code pays} des groupes listés (actifs ou désactivés) dans groups.txt / share_groups.txt des AUTRES pays."""
    owners: dict[str, str] = {}
    for other in COUNTRIES.values() if all_countries is None else all_countries:
        if other.code == country.code:
            continue
        for kind in ("groups", "share_groups"):
            for group_id in listed_ids(list_file(other, kind)):
                owners.setdefault(group_id, other.code)
    return owners


def _words(text: str) -> str:
    return f" {countries._key(text).replace('_', ' ')} "


def _country_phrases(country: CountryProfile) -> set[str]:
    return {_words(value).strip() for value in (country.name, country.label, *country.aliases) if _words(value).strip()}


def mentioned_other_country(name: str, country: CountryProfile) -> CountryProfile | None:
    """Autre pays cité en mots entiers dans le nom du groupe, si ce pays-ci n'y est pas cité ; sinon None."""
    text = _words(name)
    own = _country_phrases(country)
    matches: list[tuple[int, str, CountryProfile]] = []
    masked = text
    for other in COUNTRIES.values():
        if other.code == country.code:
            continue
        for phrase in _country_phrases(other):
            if f" {phrase} " in text:
                matches.append((len(phrase), other.code, other))
                # « RD Congo » cite « Congo » : ce n'est pas une mention du Congo
                if any(f" {mine} " in f" {phrase} " for mine in own):
                    masked = masked.replace(f" {phrase} ", " ")
    if not matches or any(f" {mine} " in masked for mine in own):
        return None
    return max(matches, key=lambda match: (match[0], match[1]))[2]


def is_job_group(text: str) -> bool:
    folded = fold(text)
    return any(stem in folded for stem in JOB_STEMS) or bool(JOB_WORD_RE.search(folded))


def _day(stamp: str) -> str:
    try:
        return datetime.fromisoformat(stamp).strftime("%d/%m/%Y")
    except (TypeError, ValueError):
        return str(stamp)


def classify(hit: SearchHit, country: CountryProfile, own: set[str], others: dict[str, str],
             added_at: str | None, preview: bool) -> Decision:
    """Statut du CSV et ajout éventuel dans groups.txt (spec §5.4, premier cas qui s'applique)."""
    key = hit_key(hit)
    if hit.kind == "share":
        return Decision("lien de partage", None)
    if key in own:
        return Decision("déjà dans groups.txt", None)
    if added_at:
        return Decision(f"retiré de groups.txt (ajouté le {_day(added_at)})", None)
    if key in others:
        return Decision(f"listé pour un autre pays ({others[key]})", None)
    other = mentioned_other_country(hit.name, country)
    if other is not None:
        return Decision(f"écarté : autre pays ({other.name})", None)
    if not is_job_group(f"{hit.name} {hit.snippet}"):
        return Decision("écarté : pas un groupe d'emploi", None)
    # Toujours désactivé (décision du 10/12/2026) : Google ne dit plus si le groupe est public, et un lien actif ferait
    # scraper le groupe (et le pays) par run_daily.py avant que quelqu'un l'ait vérifié ou rejoint.
    if preview:
        return Decision("à ajouter (désactivé)", "désactivé")
    return Decision("ajouté (désactivé : pas encore membre)", "désactivé")


# ---------------------------------------------------------------------------
# État (reprise), CSV et groups.txt
# ---------------------------------------------------------------------------


def _stamp(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


class SearchState:
    """downloaded_files/facebook_group_search/state_<code>.json : groupes trouvés et avancement des recherches."""

    def __init__(self, path: Path, groups: dict[str, dict[str, Any]] | None = None,
                 queries: dict[str, dict[str, Any]] | None = None) -> None:
        self.path = path
        self.groups: dict[str, dict[str, Any]] = groups or {}
        self.queries: dict[str, dict[str, Any]] = queries or {}

    @classmethod
    def load(cls, path: Path) -> SearchState:
        if not path.exists():
            return cls(path)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return cls(path, dict(data["groups"]), dict(data["queries"]))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ValueError(f"{path} illisible ({exc}) : corrigez-le ou supprimez-le, il n'est jamais écrasé") from None

    def save(self) -> None:
        data = {"groups": self.groups, "queries": self.queries}
        _write_atomic(self.path, json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8"))

    def record(self, hit: SearchHit, query: str, now: datetime) -> bool:
        """Enregistre un groupe vu ; True s'il est nouveau. Un groupe connu reçoit seulement ce qui lui manquait."""
        key, stamp = hit_key(hit), _stamp(now)
        entry = self.groups.get(key)
        if entry is None:
            self.groups[key] = {
                "group_id": hit.group_id, "url": hit.url, "kind": hit.kind, "name": hit.name,
                "visibility": hit.visibility, "members": hit.members, "members_count": hit.members_count,
                "snippet": hit.snippet, "query": query, "rank": hit.rank, "first_seen": stamp, "last_seen": stamp,
                "added_at": None, "added_as": None,
            }
            return True
        entry["last_seen"] = stamp
        entry["name"] = entry.get("name") or hit.name
        entry["snippet"] = entry.get("snippet") or hit.snippet
        if entry.get("visibility", "inconnue") == "inconnue":
            entry["visibility"] = hit.visibility
        if entry.get("members_count") is None and hit.members_count is not None:
            entry["members"], entry["members_count"] = hit.members, hit.members_count
        return False

    def hits(self) -> dict[str, SearchHit]:
        return {
            key: SearchHit(entry["group_id"], entry["url"], entry.get("kind", "group"), entry.get("name") or "",
                           entry.get("snippet") or "", entry.get("visibility") or "inconnue",
                           entry.get("members") or "", entry.get("members_count"), int(entry.get("rank") or 0))
            for key, entry in self.groups.items()
        }

    def query_fresh(self, query: str, refresh_days: int, now: datetime) -> bool:
        entry = self.queries.get(query)
        if not entry or not entry.get("finished"):
            return False
        try:
            return now - datetime.fromisoformat(entry["at"]) < timedelta(days=refresh_days)
        except (KeyError, TypeError, ValueError):
            return False

    def next_page(self, query: str) -> int:
        """Page où reprendre une recherche interrompue (0 = depuis le début)."""
        entry = self.queries.get(query)
        return int(entry.get("pages_done") or 0) if entry and not entry.get("finished") else 0

    def mark_page(self, query: str, pages_done: int, finished: bool, now: datetime) -> None:
        self.queries[query] = {"pages_done": pages_done, "finished": finished, "at": _stamp(now)}

    def mark_added(self, key: str, action: str, now: datetime) -> None:
        self.groups[key]["added_at"] = _stamp(now)
        self.groups[key]["added_as"] = action

    def reset_query(self, query: str) -> None:
        self.queries.pop(query, None)


def _comment_line(hit: SearchHit, action: str, profile_name: str) -> str:
    name = re.sub(r"\s+", " ", hit.name).strip() or hit.group_id
    visibility = VISIBILITY_LABELS.get(hit.visibility, "visibilité inconnue")
    if hit.members:
        visibility += f" · {hit.members}"
    line = f"# {name} — {visibility} — pas encore membre (profil {profile_name})"
    return line + DISABLED_HINT if action == "désactivé" else line


def add_to_groups_file(path: Path, country: CountryProfile, items: list[tuple[SearchHit, str]],
                       profile_name: str, today: date) -> int:
    """
    Ajoute en fin de fichier un bloc de liens (actifs ou « # » désactivés), chacun sous son commentaire ; aucune ligne
    existante n'est modifiée (BOM et fins de ligne d'origine gardés). Fichier absent : créé avec l'en-tête habituel.
    """
    if not items:
        return 0
    bom = False
    if path.exists():
        raw = path.read_bytes()
        bom = raw.startswith(codecs.BOM_UTF8)
        text = raw[len(codecs.BOM_UTF8):].decode("utf-8") if bom else raw.decode("utf-8")
    else:
        text = "\n".join(line.format(name=country.name) for line in LIST_HEADERS["groups"]) + "\n\n"
    eol = "\r\n" if "\r\n" in text else "\n"
    if text and not text.endswith("\n"):
        text += eol
    if text and not text.endswith(("\n\n", "\r\n\r\n")):
        text += eol  # une ligne vide avant le bloc
    lines = [f"# --- search_groups.py, recherche Google du {today:%d/%m/%Y} : {len(items)} groupe(s) ajouté(s) ---"]
    for hit, action in items:
        lines.append(_comment_line(hit, action, profile_name))
        lines.append(hit.url if action == "actif" else f"# {hit.url}")
    text += eol.join(lines) + eol
    _write_atomic(path, (codecs.BOM_UTF8 if bom else b"") + text.encode("utf-8"))
    return len(items)


CSV_COLUMNS = ("pays", "statut", "nom", "lien", "visibilite", "membres", "membres_nombre", "extrait", "requete",
               "rang", "trouve_le", "ajoute_le")


def _csv_order(row: dict[str, Any]) -> tuple[int, int]:
    added = str(row.get("statut", "")).startswith(("ajouté", "à ajouter"))
    count = row.get("membres_nombre")
    return (0 if added else 1, -(count if isinstance(count, int) else -1))


def write_csv(path: Path, country: CountryProfile, rows: list[dict[str, Any]]) -> Path:
    """CSV « ; » en UTF-8 avec BOM (Excel en français) ; fichier ouvert ailleurs : écrit sous un autre nom."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS, delimiter=";", extrasaction="ignore")
        writer.writeheader()
        for row in sorted(rows, key=_csv_order):
            writer.writerow({column: "" if row.get(column) is None else row.get(column)
                             for column in CSV_COLUMNS} | {"pays": country.name})
    try:
        os.replace(tmp, path)
        return path
    except OSError:
        other = path.with_name(f"{path.stem}_{datetime.now():%H%M%S}{path.suffix}")
        os.replace(tmp, other)
        print(f"[WARN] {path.name} est ouvert ailleurs (Excel ?) : CSV écrit dans {other}")
        return other


# ---------------------------------------------------------------------------
# Profils Chrome, captcha et consentement
# ---------------------------------------------------------------------------

CAPTCHA_MARKERS = ("captcha-form", "g-recaptcha")
CAPTCHA_TEXTS = ("trafic exceptionnel", "unusual traffic", "trafego incomum")
CONSENT_TEXTS = ("avant d'acceder a google", "before you continue to google", "antes de continuar para a google")
CAPTCHA_SOLVE_WAIT = 15  # secondes laissées à la case cochée avant de relire la page
MAX_CONSENT_CLICKS = 2
PAGE_LOAD_WAIT = (2.0, 3.5)
PAGE_JS = "JSON.stringify({url: location.href, html: document.documentElement.outerHTML})"
# Chrome ne résout jamais facebook.com (filet de sécurité : un lien /goto ouvert dans Chrome n'atteint pas Facebook
# même si l'interception de ChromeDriver.resolve échouait)
FACEBOOK_HOST_RULES = "MAP *facebook.com ~NOTFOUND"
# Hôtes de Google (www.google.com, www.google.ci, consent.google.com, google.co.ke…), pas google.evil.com
GOOGLE_HOST_RE = re.compile(r"(?:^|\.)google\.(?:com|[a-z]{2}|co\.[a-z]{2}|com\.[a-z]{2})$")
RESOLVE_TIMEOUT = 20.0  # s pour qu'un lien /goto quitte Google (page de validation de Google : quelques secondes)
RESOLVE_POLL = 0.25
RESOLVE_CHECK_EVERY = 2.0  # s entre deux lectures de la page (captcha : inutile d'attendre la fin du délai)
CONSENT_JS = """(() => {
  const labels = ["tout accepter", "accept all", "aceitar tudo"];
  const buttons = [document.querySelector("#L2AGLb"), ...document.querySelectorAll("button, [role=button]")];
  for (const button of buttons) {
    if (!button) continue;
    const text = (button.innerText || button.textContent || "").trim().toLowerCase();
    if (button.id === "L2AGLb" || labels.includes(text)) { button.click(); return JSON.stringify(true); }
  }
  return JSON.stringify(false);
})()"""


class GoogleBlocked(Exception):
    """Google bloque toujours après plusieurs changements de profil (adresse IP repérée) : arrêt du lancement."""


class ProfileBusy(Exception):
    """Le profil est déjà ouvert par un autre lancement."""


def check_google_profile(name: str) -> Path:
    """Dossier du profil Google (racine du projet) ; ValueError pour un profil Facebook / WhatsApp / de scraping."""
    name = (name or "").strip()
    if not name or name in (".", "..") or any(char in name for char in "/\\:"):
        raise ValueError(f"profil « {name} » : nom de dossier seul attendu (à la racine du projet)")
    folded = name.casefold()
    if folded.startswith(FORBIDDEN_PROFILE_PREFIXES) or scrape_profiles.is_scraping_profile(name):
        raise ValueError(f"profil « {name} » : profil Facebook / WhatsApp du projet, jamais utilisé pour Google")
    if folded == ANON_PROFILE:
        raise ValueError(f"profil « {name} » : réservé au profil anonyme, effacé à chaque ouverture")
    return PROJECT_ROOT / name


def reset_anonymous_profile(path: Path) -> None:
    """Supprime puis recrée vide le profil anonyme (= cache et cookies effacés) ; jamais un autre dossier."""
    if path.resolve() != (PROJECT_ROOT / ANON_PROFILE).resolve():
        raise ValueError(f"{path} n'est pas le profil anonyme {ANON_PROFILE} : jamais effacé")
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)


def page_kind(url: str, html: str) -> str:
    """"captcha", "consent" (page « Avant d'accéder à Google ») ou "results"."""
    folded = fold(html)
    if "/sorry/" in (url or "") or any(marker in (html or "") for marker in CAPTCHA_MARKERS) \
            or any(text in folded for text in CAPTCHA_TEXTS):
        return "captcha"
    if "consent.google." in (url or "") or "L2AGLb" in (html or "") or any(text in folded for text in CONSENT_TEXTS):
        return "consent"
    return "results"


class Rotation:
    """
    Alternance des profils contre le captcha : Google connecté -> anonyme neuf -> pause -> Google connecté -> …
    (sans profil Google : anonyme -> pause -> anonyme…). Le max_captchas-ième blocage d'affilée, sans aucune page
    lue entre eux, lève GoogleBlocked.
    """

    def __init__(self, google: Path | None, anonymous: Path, captcha_pause_s: float, max_captchas: int,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.google, self.anonymous = google, anonymous
        self.captcha_pause_s, self.max_captchas, self.sleep = captcha_pause_s, max_captchas, sleep
        self.current: Path = google or anonymous
        self.blocked_in_a_row = 0

    def on_blocked(self) -> Path:
        self.blocked_in_a_row += 1
        if self.blocked_in_a_row >= self.max_captchas:
            raise GoogleBlocked(f"Google bloque toujours après {self.blocked_in_a_row} essai(s) d'affilée")
        if self.google is not None and self.current == self.google:
            self.current = self.anonymous
        else:
            minutes = self.captcha_pause_s / 60
            print(f"[CAPTCHA] Pause de {minutes:.0f} min avant de réessayer ({self.blocked_in_a_row} blocage(s) "
                  f"d'affilée sur {self.max_captchas})")
            self.sleep(self.captcha_pause_s)
            self.current = self.google or self.anonymous
        print(f"[CAPTCHA] Nouvel essai avec le profil {self.current.name}"
              + (" (recréé vide : cache et cookies effacés)" if self.current == self.anonymous else ""))
        return self.current

    def on_page_read(self) -> None:
        self.blocked_in_a_row = 0


class PageDriver(Protocol):
    def load(self, url: str) -> tuple[str, str]: ...

    def solve_captcha(self) -> None: ...

    def accept_consent(self) -> bool: ...

    def wait(self, seconds: float) -> None: ...

    def resolve(self, url: str) -> tuple[str | None, str]: ...


class GoogleBrowser:
    """Pages Google lues dans Chrome, ouvert à la demande sur le profil courant de la rotation."""

    def __init__(self, rotation: Rotation, opener: Callable[[Path], AbstractContextManager[PageDriver]]) -> None:
        self.rotation, self.opener = rotation, opener
        self._stack: ExitStack | None = None
        self._driver: PageDriver | None = None
        self._links_blocked = False  # captcha à l'ouverture d'un lien : plus de lien jusqu'à la prochaine page lue

    def _ensure_open(self) -> PageDriver:
        if self._driver is None:
            stack = ExitStack()
            try:
                self._driver = stack.enter_context(self.opener(self.rotation.current))
            except BaseException:
                stack.close()
                raise
            self._stack = stack
        return self._driver

    def close(self) -> None:
        stack, self._stack, self._driver = self._stack, None, None
        self._links_blocked = False
        if stack is not None:
            stack.close()

    def resolve(self, url: str) -> str | None:
        """Adresse Facebook d'un lien /goto, ouvert dans Chrome sans jamais contacter Facebook ; None sinon."""
        if self._links_blocked:
            return None
        target, kind = self._ensure_open().resolve(url)
        if target is None and kind == "captcha":
            print("[CAPTCHA] Captcha à l'ouverture d'un lien : liens suivants de cette page non résolus")
            self._links_blocked = True
        return target

    def fetch(self, url: str) -> str:
        """HTML d'une page de résultats ; GoogleBlocked si Google bloque malgré l'alternance des profils."""
        consent_clicks = 0
        while True:
            driver = self._ensure_open()
            final_url, html = driver.load(url)
            kind = page_kind(final_url, html)
            if kind == "consent" and consent_clicks < MAX_CONSENT_CLICKS:
                consent_clicks += 1
                print("[INFO] Page de consentement de Google : « Tout accepter »")
                driver.accept_consent()
                continue
            if kind == "captcha":
                print(f"[CAPTCHA] Captcha de Google (profil {self.rotation.current.name}) : case cochée une fois")
                driver.solve_captcha()
                driver.wait(CAPTCHA_SOLVE_WAIT)
                final_url, html = driver.load(url)
                kind = page_kind(final_url, html)
                if kind == "consent":
                    continue
                if kind == "captcha":
                    print("[CAPTCHA] Google bloque toujours : Chrome fermé")
                    self.close()
                    self.rotation.on_blocked()
                    continue
            self.rotation.on_page_read()
            self._links_blocked = False
            return html


class ChromeDriver:
    """PageDriver réel : Chrome piloté par SeleniumBase en mode CDP."""

    def __init__(self, sb: SB) -> None:
        self.sb = sb
        self._caught: list[str] | None = None

    def load(self, url: str) -> tuple[str, str]:
        self.sb.goto(url)
        self.sb.sleep(random.uniform(*PAGE_LOAD_WAIT))
        return self._page()

    def _page(self) -> tuple[str, str]:
        state = fb._run_js(self.sb, PAGE_JS) or {}
        return str(state.get("url") or ""), str(state.get("html") or "")

    def _watch_navigations(self) -> list[str]:
        """
        Écouteur Fetch.requestPaused (installé une fois) : une page de Google continue ; toute autre (Facebook, ou
        site quelconque) est notée puis refusée avant de partir (BLOCKED_BY_CLIENT) — ni Facebook ni un site tiers
        n'est jamais chargé.
        """
        if self._caught is None:
            caught: list[str] = []

            async def paused(event: Any, connection: Any) -> None:
                url = event.request.url
                if is_google_host(urlparse(url).hostname or ""):
                    command = cdp_fetch.continue_request(event.request_id)
                else:
                    caught.append(url)
                    command = cdp_fetch.fail_request(event.request_id, cdp_network.ErrorReason.BLOCKED_BY_CLIENT)
                with suppress(Exception):
                    await connection.send(command)

            self.sb.cdp.add_handler(cdp_fetch.RequestPaused, paused)
            self._caught = caught
        return self._caught

    def resolve(self, url: str, timeout: float = RESOLVE_TIMEOUT) -> tuple[str | None, str]:
        """
        Ouvre un lien /goto et attend que Google redirige hors de Google (302 ou page de validation en JavaScript) :
        (adresse de destination, notée sans être chargée, "results") — un groupe Facebook ou un autre site, que
        parse_results écarte —, ou (None, type de la page atteinte : "captcha", "consent", "results"). Interception
        des pages active seulement pendant cet appel : les pages de résultats n'y passent jamais.
        """
        caught = self._watch_navigations()
        caught.clear()
        pattern = cdp_fetch.RequestPattern(url_pattern="*", resource_type=cdp_network.ResourceType.DOCUMENT,
                                           request_stage=cdp_fetch.RequestStage.REQUEST)
        fb._cdp_send(self.sb, cdp_fetch.enable(patterns=[pattern]))
        try:
            fb._cdp_send(self.sb, cdp_page.navigate(url=url))  # page refusée : errorText, pas d'exception
            start = time.monotonic()
            next_check = start + RESOLVE_CHECK_EVERY
            while not caught and time.monotonic() - start < timeout:
                fb._cdp_wait(self.sb, asyncio.sleep(RESOLVE_POLL))  # la boucle tourne : l'écouteur reçoit les pauses
                if not caught and time.monotonic() >= next_check:
                    next_check += RESOLVE_CHECK_EVERY
                    if page_kind(*self._page()) != "results":
                        break
            if caught:
                return caught[0], "results"
            return None, page_kind(*self._page())
        finally:
            with suppress(Exception):
                fb._cdp_send(self.sb, cdp_fetch.disable())

    def solve_captcha(self) -> None:
        try:
            self.sb.solve_captcha()
        except Exception as exc:  # case introuvable, défi en images…
            print(f"[CAPTCHA] Case non cochée ({str(exc)[:120]})")

    def accept_consent(self) -> bool:
        clicked = bool(fb._run_js(self.sb, CONSENT_JS))
        self.sb.sleep(2)
        return clicked

    def wait(self, seconds: float) -> None:
        self.sb.sleep(seconds)


def is_google_host(host: str) -> bool:
    return bool(GOOGLE_HOST_RE.search((host or "").lower()))


def chrome_options(profile: Path, headless: bool, locale: str = "fr") -> dict[str, Any]:
    """Réglages de SB(...) : mode UC, profil, et facebook.com jamais résolu (FACEBOOK_HOST_RULES)."""
    return {"uc": True, "locale": locale, "user_data_dir": str(profile), "headless": headless,
            "host_resolver_rules": FACEBOOK_HOST_RULES}


@contextmanager
def open_chrome(profile: Path, headless: bool, locale: str = "fr") -> Iterator[ChromeDriver]:
    """Chrome sur un profil Google, sous verrou ; profil anonyme recréé vide avant l'ouverture."""
    with ExitStack() as stack:
        try:
            stack.enter_context(fb.run_lock(scrape_profiles.profile_lock_path(profile)))
        except fb.RunAlreadyActive:
            raise ProfileBusy(f"profil {profile.name} déjà ouvert par un autre lancement") from None
        fb.close_orphan_chromes(profile)
        if profile.name == ANON_PROFILE:
            try:
                reset_anonymous_profile(profile)
            except OSError as exc:
                print(f"[ERREUR] Profil anonyme {profile.name} impossible à effacer (Chrome encore ouvert ?) : {exc}")
                raise
        else:
            fb._reset_profile_exit_state(profile)
        sb = stack.enter_context(SB(**chrome_options(profile, headless, locale)))
        fb._activate_cdp_mode(sb)
        yield ChromeDriver(sb)


# ---------------------------------------------------------------------------
# Recherches, pays et ligne de commande
# ---------------------------------------------------------------------------

# Recherches par défaut, dans la langue du pays ({pays} = CountryProfile.label)
QUERY_TEMPLATES: dict[str, tuple[str, ...]] = {
    "fr": (
        "groupe offre d'emploi {pays} facebook",
        "groupe recrutement {pays} facebook",
        "site:facebook.com/groups offre d'emploi {pays}",
        "site:facebook.com/groups recrutement {pays}",
        "site:facebook.com/groups emploi {pays}",
    ),
    "en": (
        "{pays} jobs facebook group",
        "{pays} vacancies facebook group",
        "site:facebook.com/groups jobs {pays}",
        "site:facebook.com/groups vacancies {pays}",
        "site:facebook.com/groups recruitment {pays}",
    ),
    "pt": (
        "grupo emprego {pays} facebook",
        "grupo vagas {pays} facebook",
        "site:facebook.com/groups emprego {pays}",
        "site:facebook.com/groups vagas {pays}",
    ),
}
EMPTY_PAGES_STOP = 2  # pages d'affilée sans aucun groupe : fin de la recherche
LOGIN_URL = "https://accounts.google.com/"


def queries_for(country: CountryProfile, extra: list[str]) -> list[str]:
    """Recherches par défaut de la langue du pays, puis celles de --query ; sans doublon."""
    templates = [*QUERY_TEMPLATES.get(country.lang, QUERY_TEMPLATES["fr"]), *(extra or [])]
    queries: list[str] = []
    for template in templates:
        query = template.replace("{pays}", country.label).strip()
        if query and query not in queries:
            queries.append(query)
    return queries


def search_url(query: str, lang: str, start: int) -> str:
    return f"{GOOGLE_URL}/search?" + urlencode({"q": query, "hl": lang, "filter": "0", "start": start})


def search_country(country: CountryProfile, queries: list[str], state: SearchState, browser: Any, *,
                   max_pages: int, fresh: bool, refresh_days: int, delay: Callable[[], None],
                   now: Callable[[], datetime], resolve: Callable[[str], str | None] | None = None) -> None:
    """Toutes les recherches d'un pays ; état enregistré après chaque page (reprise après un arrêt)."""
    first_fetch = True
    for number, query in enumerate(queries, 1):
        if fresh:
            state.reset_query(query)
        elif state.query_fresh(query, refresh_days, now()):
            print(f"[INFO] ({number}/{len(queries)}) « {query} » : déjà faite il y a moins de {refresh_days} jour(s)")
            continue
        page = state.next_page(query)
        if page >= max_pages:
            state.mark_page(query, page, True, now())
            state.save()
            continue
        print(f"[INFO] ({number}/{len(queries)}) « {query} »" + (f" : reprise à la page {page + 1}" if page else ""))
        empty_in_a_row = 0
        while True:
            if not first_fetch:
                delay()
            first_fetch = False
            html = browser.fetch(search_url(query, country.lang, page * 10))
            hits = parse_results(html, resolve)
            new = sum(state.record(hit, query, now()) for hit in hits)
            empty_in_a_row = 0 if hits else empty_in_a_row + 1
            page += 1
            finished = (page >= max_pages or result_count(html) == 0 or not has_next_page(html)
                        or empty_in_a_row >= EMPTY_PAGES_STOP)
            state.mark_page(query, page, finished, now())
            state.save()
            print(f"    page {page} : {len(hits)} groupe(s), {new} nouveau(x)")
            if finished:
                break


@dataclass(slots=True)
class CountryReport:
    code: str
    name: str
    known: int  # groupes connus de l'état (tous lancements)
    new: int  # trouvés pour la première fois pendant ce lancement
    added_disabled: int
    statuses: dict[str, int]
    csv_path: Path
    active_before: int
    active_after: int


def _scrape_profile_name(country: CountryProfile) -> str:
    """Profil de scraping du pays (scrape_profiles.json), pour le commentaire « pas encore membre »."""
    try:
        mapping = scrape_profiles.load_mapping()
    except scrape_profiles.ProfileConfigError as exc:
        print(f"[WARN] {exc} : profil par défaut {scrape_profiles.DEFAULT_PROFILE} écrit dans le commentaire")
        mapping = {}
    return scrape_profiles.profile_for(country, mapping).name


def _csv_row(entry: dict[str, Any], decision: Decision) -> dict[str, Any]:
    return {
        "statut": decision.status, "nom": entry.get("name"), "lien": entry.get("url"),
        "visibilite": entry.get("visibility"), "membres": entry.get("members"),
        "membres_nombre": entry.get("members_count"), "extrait": entry.get("snippet"), "requete": entry.get("query"),
        "rang": entry.get("rank"), "trouve_le": _day(entry.get("first_seen")),
        "ajoute_le": _day(entry["added_at"]) if entry.get("added_at") else "",
    }


def _status_family(status: str) -> str:
    return status.split(" (")[0]


def run_country(country: CountryProfile, args: argparse.Namespace, browser: Any,
                now: Callable[[], datetime]) -> CountryReport:
    """
    Recherches, classement, ajout dans groups.txt (sauf --preview et Ctrl+C), CSV et bilan d'un pays. Un arrêt
    (Google qui bloque, profil occupé, Chrome planté) écrit quand même l'ajout et le CSV, puis l'exception remonte.
    """
    state = SearchState.load(OUTPUT_DIR / f"state_{country.code}.json")
    started = _stamp(now())
    groups_path = list_file(country, "groups")
    active_before = len(countries.list_lines(groups_path))
    print(f"\n[INFO] === {country.name} ({country.code}) ===")
    stop: BaseException | None = None
    try:
        search_country(country, queries_for(country, args.query), state, browser, max_pages=args.max_pages,
                       fresh=args.fresh, refresh_days=args.refresh_days,
                       delay=lambda: time.sleep(random.uniform(args.delay_min, args.delay_max)), now=now,
                       resolve=LinkResolver(browser))
    except BaseException as exc:  # Ctrl+C compris : état déjà enregistré, CSV écrit ci-dessous
        stop = exc
    interrupted = isinstance(stop, KeyboardInterrupt)
    preview = args.preview or interrupted
    own, others = listed_ids(groups_path), other_countries_ids(country)
    hits = state.hits()
    decisions = {key: classify(hit, country, own, others, state.groups[key].get("added_at"), preview)
                 for key, hit in hits.items()}
    to_add = sorted(((key, hits[key], decision.action) for key, decision in decisions.items() if decision.action),
                    key=lambda item: (-(item[1].members_count or -1), item[1].name.lower()))
    if to_add and not preview:
        add_to_groups_file(groups_path, country, [(hit, action) for _, hit, action in to_add],
                           _scrape_profile_name(country), now().date())
        for key, _, action in to_add:
            state.mark_added(key, action, now())
        state.save()
    csv_path = write_csv(OUTPUT_DIR / f"groupes_{country.code}.csv", country,
                         [_csv_row(state.groups[key], decision) for key, decision in decisions.items()])
    added = Counter(action for _, _, action in to_add) if not preview else Counter()
    report = CountryReport(
        code=country.code, name=country.name, known=len(state.groups),
        new=sum(1 for entry in state.groups.values() if str(entry.get("first_seen") or "") >= started),
        added_disabled=added["désactivé"],
        statuses=dict(Counter(_status_family(decision.status) for decision in decisions.values())),
        csv_path=csv_path, active_before=active_before, active_after=len(countries.list_lines(groups_path)),
    )
    _print_report(report, preview)
    if stop is not None:
        raise stop
    return report


def _print_report(report: CountryReport, preview: bool) -> None:
    print(f"[INFO] {report.name} : {report.known} groupe(s) connu(s), {report.new} nouveau(x) pendant ce lancement")
    for status, count in sorted(report.statuses.items(), key=lambda item: -item[1]):
        print(f"    {count:4d}  {status}")
    if preview:
        print("[INFO] Aperçu (ou lancement interrompu) : groups.txt n'a pas été modifié")
    else:
        print(f"[INFO] groups.txt : {report.added_disabled} lien(s) ajouté(s), désactivé(s) (« # ») : rejoindre "
              f"chaque groupe puis retirer son # ; liens actifs inchangés ({report.active_after})")
    print(f"[INFO] CSV : {report.csv_path}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Cherche sur Google les groupes Facebook d'offres d'emploi d'un pays : CSV + ajout dans groups.txt")
    chosen = parser.add_mutually_exclusive_group()
    chosen.add_argument("--country", help="un pays (code, nom ou ISO3 : cote_ivoire, « Côte d'Ivoire », CIV)")
    chosen.add_argument("--countries", help="plusieurs pays séparés par des virgules (kenya,nigeria)")
    chosen.add_argument("--all-countries", action="store_true", help="tous les pays, à la suite (plusieurs heures)")
    parser.add_argument("--query", action="append", default=[],
                        help="recherche en plus des recherches par défaut, répétable ; {pays} = nom du pays")
    parser.add_argument("--max-pages", type=int, default=5, help="pages de résultats par recherche (défaut 5)")
    parser.add_argument("--delay-min", type=float, default=8, help="pause minimale entre deux pages Google, en s")
    parser.add_argument("--delay-max", type=float, default=20, help="pause maximale entre deux pages Google, en s")
    parser.add_argument("--captcha-pause", type=float, default=15,
                        help="pause après un blocage, avant de revenir au profil Google, en minutes (défaut 15)")
    parser.add_argument("--max-captchas", type=int, default=4,
                        help="blocages d'affilée avant l'arrêt du lancement (défaut 4)")
    parser.add_argument("--refresh-days", type=int, default=7,
                        help="une recherche faite depuis moins de N jours n'est pas refaite (défaut 7)")
    parser.add_argument("--fresh", action="store_true", help="refait aussi les recherches récentes")
    parser.add_argument("--preview", action="store_true", help="recherche + CSV seulement : groups.txt inchangé")
    parser.add_argument("--headless", action="store_true",
                        help="Chrome sans fenêtre (défaut : fenêtre visible, Google s'en méfie moins)")
    parser.add_argument("--login", action="store_true",
                        help="ouvre le profil Google (fenêtre visible) pour s'y connecter, puis quitte")
    parser.add_argument("--google-profile", default=GOOGLE_PROFILE,
                        help=f"dossier du profil Google connecté, à la racine du projet (défaut {GOOGLE_PROFILE})")
    return parser


def _selected_countries(args: argparse.Namespace, parser: argparse.ArgumentParser) -> list[CountryProfile]:
    try:
        if args.country:
            return [find_country(args.country)]
        if args.countries:
            return parse_countries(args.countries)
    except ValueError as exc:
        parser.error(str(exc))
    if args.all_countries:
        return sorted(COUNTRIES.values(), key=lambda country: country.code)
    parser.error("précisez --country, --countries ou --all-countries (ou --login)")
    return []


def login(profile: Path) -> int:
    """Fenêtre visible sur le profil Google : connexion manuelle, ENTRÉE dans le terminal."""
    if sys.stdin is None or not sys.stdin.isatty():
        print("[ERREUR] --login demande un terminal (connexion manuelle puis ENTRÉE)")
        return 1
    profile.mkdir(exist_ok=True)
    try:
        with open_chrome(profile, headless=False) as driver:
            driver.sb.goto(LOGIN_URL)
            print(f"[INFO] Connectez un compte Google dans la fenêtre Chrome (profil {profile.name}).")
            print("       Un compte secondaire est préférable à un compte personnel.")
            input("       Puis appuyez sur ENTRÉE ici pour fermer Chrome et garder la session... ")
    except ProfileBusy as exc:
        print(f"[ERREUR] {exc}")
        return 1
    print(f"[INFO] Profil {profile.name} enregistré")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # console cp1252 de Windows
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        google = check_google_profile(args.google_profile)
    except ValueError as exc:
        print(f"[ERREUR] {exc}")
        return 2
    if args.login:
        return login(google)
    selected = _selected_countries(args, parser)
    if args.max_pages < 1 or args.max_captchas < 1 or args.refresh_days < 0 or not 0 <= args.delay_min <= args.delay_max:
        parser.error("valeurs attendues : --max-pages ≥ 1, --max-captchas ≥ 1, --refresh-days ≥ 0, "
                     "0 ≤ --delay-min ≤ --delay-max")
    if not google.exists():
        print(f"[WARN] Profil Google {google.name} absent : connectez-le avec --login. Recherche avec le profil "
              f"anonyme seul (recréé à chaque blocage).")
    rotation = Rotation(google if google.exists() else None, PROJECT_ROOT / ANON_PROFILE,
                        args.captcha_pause * 60, args.max_captchas)
    browser = GoogleBrowser(rotation, lambda profile: open_chrome(profile, args.headless))
    reports: list[CountryReport] = []
    code = 0
    try:
        with fb.run_lock(OUTPUT_DIR / ".search_groups.lock"):
            for country in selected:
                try:
                    reports.append(run_country(country, args, browser, datetime.now))
                except (GoogleBlocked, ProfileBusy) as exc:
                    print(f"[ERREUR] {exc} : arrêt ({country.name} et pays suivants). Ce qui a été trouvé est "
                          f"enregistré ; relancez plus tard, les recherches reprendront où elles se sont arrêtées.")
                    code = 1
                    break
                except ValueError as exc:  # état illisible
                    print(f"[ERREUR] {country.name} : {exc}")
                    code = 1
                except Exception as exc:  # Chrome planté, onglet figé… : pays suivant avec un Chrome neuf
                    print(f"[ERREUR] {country.name} : {type(exc).__name__} : {str(exc)[:300]}")
                    browser.close()
                    code = 1
    except fb.RunAlreadyActive:
        print("[ERREUR] Un autre search_groups.py tourne déjà : un seul lancement à la fois")
        return 1
    except KeyboardInterrupt:
        print("\n[INFO] Interrompu : état et CSV enregistrés, groups.txt inchangé pour le pays en cours")
        return 130
    finally:
        browser.close()
    if len(reports) > 1:
        print("\n[RÉCAP]")
        for report in reports:
            print(f"    {report.code:<22} {report.known:4d} connu(s)  +{report.added_disabled} ajouté(s), désactivé(s)")
    return code


if __name__ == "__main__":
    sys.exit(main())
