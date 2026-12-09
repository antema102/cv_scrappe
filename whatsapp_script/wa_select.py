"""
whatsapp_script/wa_select.py
============================
Offres à publier dans une chaîne, et légende de chaque publication.

Sélection : share.select_offers (offres actives, publiques, approuvées, hors comptes de test, valides encore au
moins 1 jour, sans doublon, jamais publiées dans cette chaîne par id ou par share.offer_key), puis fenêtre d'âge
(createdAt), puis plafond par passage : les plus récentes, publiées de la plus ancienne à la plus récente pour
que la chaîne se lise dans l'ordre chronologique.

Minimum quotidien (min_posts_per_day, réparti sur passes_per_day passages) : quand les nouvelles offres ne
suffisent pas, le passage est complété par les offres plus anciennes encore valides (les plus récentes d'abord),
jamais au-delà du plafond par passage ; une offre n'est toujours publiée qu'une fois par chaîne.

Légende (5 lignes au plus, chaque partie absente omise) : dans WhatsApp, Entrée envoie le message, donc chaque
champ est mis sur une seule ligne avant d'être écrit.
"""

from __future__ import annotations

import math
from collections import Counter
from datetime import date, datetime, timezone
from typing import Any

import _paths  # noqa: F401  (facebook_script/ dans sys.path)
import share
from countries import CountryProfile

TEXTS = {
    "fr": {"urgent": "URGENT", "until": "jusqu'au"},
    "en": {"urgent": "URGENT", "until": "until"},
    "pt": {"urgent": "URGENTE", "until": "até"},
}


def _one_line(value: Any) -> str:
    return " ".join(str(value or "").split())


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def offer_age_days(offer: dict[str, Any], now: datetime) -> int | None:
    """Jours entiers depuis createdAt (UTC) ; un now sans fuseau est pris pour de l'UTC ; None si date illisible."""
    try:
        created = datetime.fromisoformat(str(offer.get("createdAt") or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return max(0, int((_utc(now) - _utc(created)).total_seconds() // 86400))


def fill_target(min_posts_per_day: int, passes_per_day: int, posted_today: int) -> int:
    """Publications visées par ce passage pour tenir le minimum du jour (0 = seulement les nouvelles offres)."""
    if min_posts_per_day <= 0:
        return 0
    per_pass = math.ceil(min_posts_per_day / max(1, passes_per_day))
    return max(0, min(per_pass, min_posts_per_day - posted_today))


def select_for_channel(offers: list[dict[str, Any]], posted: dict[str, Any], excluded_owners: set[str], today: date,
                       now: datetime, max_posts: int, max_age_days: int,
                       fill_to: int = 0) -> tuple[list[dict[str, Any]], Counter[str]]:
    """Offres dans l'ordre de publication, et décompte : raisons des offres écartées (« reportée » = au-delà du
    plafond) et « complément » = offres plus anciennes ajoutées pour atteindre fill_to publications."""
    selected, skipped = share.select_offers(offers, posted, excluded_owners, 1, today, False)
    skipped = Counter(skipped)
    in_window: list[dict[str, Any]] = []
    older: list[tuple[dict[str, Any], str]] = []
    for offer in selected:  # plus récentes d'abord
        if max_age_days > 0:
            age = offer_age_days(offer, now)
            if age is None or age > max_age_days:
                older.append((offer, "date illisible" if age is None else "trop ancienne"))
                continue
        in_window.append(offer)
    kept = in_window[:max_posts] if max_posts > 0 else in_window
    if len(in_window) > len(kept):
        skipped["reportée"] += len(in_window) - len(kept)
    room = fill_to - len(kept)
    if max_posts > 0:
        room = min(room, max_posts - len(kept))
    filler = [offer for offer, _ in older[:max(0, room)]]
    skipped["complément"] += len(filler)
    for _, reason in older[len(filler):]:
        skipped[reason] += 1
    return list(reversed(kept + filler)), skipped


def caption(offer: dict[str, Any], country: CountryProfile, site_url: str) -> str:
    texts = TEXTS.get(country.lang, TEXTS["fr"])
    title = _one_line(offer.get("name"))
    lines = [f"{'🚨 ' + texts['urgent'] + ' — ' if offer.get('urgent') else ''}📢 {title}"]
    owner, location = _one_line(share.owner_name(offer)), _one_line(share._location(offer))
    if parts := [part for part in (owner and f"🏢 {owner}", location and f"📍 {location}") if part]:
        lines.append(" — ".join(parts))
    contract, expires = _one_line(share._shown(offer, "contrat")), share.deadline(offer)
    if parts := [part for part in (contract and f"📄 {contract}", expires and f"⏳ {texts['until']} {expires:%d/%m/%Y}") if part]:
        lines.append(" · ".join(parts))
    lines.append(f"👉 {share.offer_url(offer, site_url)}")
    lines.append(share.hashtags(country.label, [offer], country.lang))
    return "\n".join(lines)
