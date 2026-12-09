"""
whatsapp_script/wa_settings.py
==============================
Réglages des chaînes WhatsApp par pays (whatsapp_script/channels.json) :

    {"defaults": {"profile": ..., "max_posts_per_run": 20, "max_age_days": 2, "min_posts_per_day": 30,
                  "passes_per_day": 3},
     "countries": {"madagascar": {"channels": [{"name": "...", "link": "https://whatsapp.com/channel/..."}]}}}

Clé de pays = code, nom ou ISO3 (countries.find_country). Un pays est actif dès qu'il a une chaîne. Priorité :
ligne de commande > pays > defaults > constantes. Fichier illisible, pays inconnu, chaîne sans nom ou profil
Facebook = SettingsError (rien n'est publié, le fichier n'est jamais réécrit). Une même chaîne listée pour deux
pays est retirée des deux et signalée (erreur non bloquante, renvoyée avec les réglages).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import _paths
import share
from countries import CountryProfile, find_country

DEFAULT_PROFILE = "my_custom_profile_whatsapp"
DEFAULT_MAX_POSTS = 20
DEFAULT_MAX_AGE_DAYS = 2
DEFAULT_MIN_POSTS_PER_DAY = 30  # par chaîne ; complété par des offres plus anciennes si les nouvelles manquent
DEFAULT_PASSES_PER_DAY = 3  # passages PM2 par jour (7 h, 15 h, 23 h) : 30 / 3 = 10 publications par passage
SETTINGS_FILE = _paths.SCRIPT_DIR / "channels.json"
FACEBOOK_PROFILE_PREFIX = "my_custom_profile_facebook"  # profils de post_groups.py / pages.py : jamais ouverts ici
LINK_RE = re.compile(r"whatsapp\.com/channel/([A-Za-z0-9]+)")


class SettingsError(Exception):
    pass


@dataclass(frozen=True)
class Channel:
    name: str  # nom exact de la chaîne dans WhatsApp (vérifié avant chaque publication)
    link: str = ""  # lien d'invitation https://whatsapp.com/channel/<code>, facultatif

    @property
    def key(self) -> str:
        """Clé du suivi : code du lien d'invitation, sinon nom plié (renommer la chaîne garde son suivi si lien)."""
        match = LINK_RE.search(self.link or "")
        return match.group(1) if match else share._fold(self.name)


@dataclass(frozen=True)
class CountryChannels:
    country: CountryProfile
    channels: tuple[Channel, ...]
    profile: str
    api_name: str
    max_posts_per_run: int
    max_age_days: int
    min_posts_per_day: int = 0  # 0 = seulement les nouvelles offres
    passes_per_day: int = DEFAULT_PASSES_PER_DAY


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SettingsError(f"{path.name} illisible : {exc}") from None
    if not isinstance(data, dict) or not isinstance(data.get("countries", {}), dict):
        raise SettingsError(f"{path.name} : objet JSON avec une clé « countries » attendu")
    return data


def _int(value: Any, field: str, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise SettingsError(f"{where} : « {field} » doit être un entier positif ou nul ({value!r})")
    return value


def _channels(raw: Any, where: str) -> list[Channel]:
    if not isinstance(raw, list):
        raise SettingsError(f"{where} : « channels » doit être une liste")
    channels = []
    for item in raw:
        name = str((item or {}).get("name") or "").strip() if isinstance(item, dict) else ""
        if not name:
            raise SettingsError(f"{where} : chaîne sans « name » ({item!r})")
        channels.append(Channel(name=name, link=str(item.get("link") or "").strip()))
    return channels


def load_settings(path: Path, max_posts: int | None = None, max_age_days: int | None = None,
                  min_posts_per_day: int | None = None) -> tuple[list[CountryChannels], list[str]]:
    """Pays actifs dans l'ordre du fichier, et erreurs non bloquantes (chaînes listées pour deux pays)."""
    data = _read(path)
    defaults = data.get("defaults") or {}
    found: list[tuple[CountryProfile, dict[str, Any], list[Channel]]] = []
    for key, raw in data.get("countries", {}).items():
        try:
            country = find_country(key)
        except ValueError:
            raise SettingsError(f"{path.name} : pays inconnu « {key} » (python facebook_script/countries.py)") from None
        raw = raw or {}
        found.append((country, raw, _channels(raw.get("channels", []), f"{path.name} / {key}")))

    owners: dict[str, set[str]] = {}
    for country, _, channels in found:
        for channel in channels:
            owners.setdefault(channel.key, set()).add(country.code)
    shared = {key for key, codes in owners.items() if len(codes) > 1}
    errors = [f"chaîne « {key} » listée pour plusieurs pays ({', '.join(sorted(owners[key]))}) : ignorée dans tous"
              for key in sorted(shared)]

    settings = []
    for country, raw, channels in found:
        kept = tuple(channel for channel in channels if channel.key not in shared)
        if not kept:
            continue
        where = f"{path.name} / {country.code}"
        profile = str(raw.get("profile") or defaults.get("profile") or DEFAULT_PROFILE).strip()
        if profile.lower().startswith(FACEBOOK_PROFILE_PREFIX):
            raise SettingsError(f"{where} : profil « {profile} » réservé à Facebook, jamais ouvert pour WhatsApp")
        posts = max_posts if max_posts is not None else raw.get("max_posts_per_run", defaults.get("max_posts_per_run", DEFAULT_MAX_POSTS))
        age = max_age_days if max_age_days is not None else raw.get("max_age_days", defaults.get("max_age_days", DEFAULT_MAX_AGE_DAYS))
        minimum = min_posts_per_day if min_posts_per_day is not None else raw.get(
            "min_posts_per_day", defaults.get("min_posts_per_day", DEFAULT_MIN_POSTS_PER_DAY))
        passes = _int(raw.get("passes_per_day", defaults.get("passes_per_day", DEFAULT_PASSES_PER_DAY)), "passes_per_day", where)
        if passes < 1:
            raise SettingsError(f"{where} : « passes_per_day » doit valoir au moins 1")
        settings.append(CountryChannels(
            country=country,
            channels=kept,
            profile=profile,
            api_name=str(raw.get("api_name") or country.offers_api_name),
            max_posts_per_run=_int(posts, "max_posts_per_run", where),
            max_age_days=_int(age, "max_age_days", where),
            min_posts_per_day=_int(minimum, "min_posts_per_day", where),
            passes_per_day=passes,
        ))
    return settings, errors
