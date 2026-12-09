"""
whatsapp_script/wa_state.py
===========================
Suivi des offres publiées dans chaque chaîne : downloaded_files/whatsapp_share/channel_posts_<pays>.json

    {"<clé de chaîne>": {"name", "link", "last_post_at",
                         "posted": {"<offer id>": {"key", "title", "status", "at"}},
                         "history": [{"at", "offer_id", "status", "error"}]}}

« posted » ne contient que les offres publiées ou peut-être publiées (POSTED_STATUSES) : c'est ce qui les exclut
des passages suivants (même format que l'état de share.select_offers : id -> {"key": share.offer_key}). Un échec
ne marque rien (offre retentée). « publishing » est écrit avant le clic sur « Envoyer » ; un passage interrompu
le laisse en place et recover_interrupted le change en « unknown » au démarrage suivant : mieux vaut rater une
publication que la doubler. Fichier illisible = StateError, jamais écrasé.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import _paths
import share
from wa_settings import Channel

POSTED_STATUSES = ("posted", "unknown", "publishing")
HISTORY_MAX = 300


class StateError(Exception):
    pass


def state_path(country_code: str) -> Path:
    return _paths.OUTPUT_DIR / f"channel_posts_{country_code}.json"


def load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StateError(f"suivi {path.name} illisible ({exc}) : réparez-le ou déplacez-le, il n'est jamais écrasé") from None
    if not isinstance(data, dict):
        raise StateError(f"suivi {path.name} : objet JSON attendu")
    return data


def save_state(path: Path, state: dict[str, Any]) -> None:
    share._write_json_atomic(path, state)


def _stamp(now: datetime) -> str:
    return now.isoformat(timespec="seconds")


def channel_entry(state: dict[str, Any], channel: Channel) -> dict[str, Any]:
    """
    Entrée de la chaîne. Lien d'invitation ajouté à une chaîne suivie jusque-là sous son nom plié (09/12/2026 :
    liens collés dans channels.json après les premières publications) : l'entrée du nom, sans lien, est reprise
    sous la nouvelle clé — sinon toutes ses offres déjà publiées repartiraient.
    """
    old_key = share._fold(channel.name)
    if channel.key not in state and old_key != channel.key and not (state.get(old_key) or {}).get("link"):
        if old_key in state:
            state[channel.key] = state.pop(old_key)
    entry = state.setdefault(channel.key, {"name": channel.name, "link": channel.link, "last_post_at": None,
                                           "posted": {}, "history": []})
    entry["name"], entry["link"] = channel.name, channel.link
    entry.setdefault("posted", {})
    entry.setdefault("history", [])
    entry.setdefault("last_post_at", None)
    return entry


def _add_history(entry: dict[str, Any], item: dict[str, Any]) -> None:
    entry["history"].append(item)
    del entry["history"][:-HISTORY_MAX]


def mark(entry: dict[str, Any], offer: dict[str, Any], status: str, now: datetime) -> None:
    if status not in POSTED_STATUSES:
        raise ValueError(f"statut {status!r} : seuls {POSTED_STATUSES} marquent une offre")
    entry["posted"][str(offer["id"])] = {"key": share.offer_key(offer), "title": share._clean(offer.get("name")),
                                         "status": status, "at": _stamp(now)}
    if status == "publishing":
        return
    entry["last_post_at"] = _stamp(now)
    _add_history(entry, {"at": _stamp(now), "offer_id": str(offer["id"]), "status": status})


def posted_today(entry: dict[str, Any], now: datetime) -> int:
    """Offres marquées dans la chaîne le jour de now (fuseau de now ; un now sans fuseau compare les dates écrites)."""
    count = 0
    for item in (entry.get("posted") or {}).values():
        try:
            at = datetime.fromisoformat(str(item.get("at") or ""))
        except ValueError:
            continue
        if now.tzinfo is not None and at.tzinfo is not None:
            at = at.astimezone(now.tzinfo)
        count += at.date() == now.date()
    return count


def record_failure(entry: dict[str, Any], offer: dict[str, Any], status: str, error: str, now: datetime) -> None:
    _add_history(entry, {"at": _stamp(now), "offer_id": str(offer["id"]), "status": status, "error": error})


def recover_interrupted(state: dict[str, Any]) -> int:
    changed = 0
    for entry in state.values():
        for item in (entry.get("posted") or {}).values():
            if item.get("status") == "publishing":
                item["status"] = "unknown"
                changed += 1
    return changed
