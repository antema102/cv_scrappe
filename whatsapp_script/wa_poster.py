"""
whatsapp_script/wa_poster.py
============================
Affiche d'UNE offre, jointe à sa publication dans la chaîne WhatsApp : 1080x1350, couleurs des affiches Facebook
(facebook_script/visuals.py : bleu marine, orange, bleu clair, logo WipWork). Dessinée par le script (texte exact),
convertie en PNG par Chrome headless via visuals._render (profil temporaire à chaque rendu).

Sortie : downloaded_files/whatsapp_share/posters/<date>/<chaîne>_<offer id>.png, supprimée juste après la
tentative de publication (delete_poster, appelé par channels.py : réussite ou échec, une affiche se redessine en
~1 s) ; dossiers des jours précédents (POSTER_KEEP_DAYS) supprimés à chaque rendu : affiches de --preview, fichier
encore verrouillé, passage interrompu. Échec du rendu = visuals.VisualError (l'offre n'est alors pas
publiée : chaque offre part avec son visuel).
"""

from __future__ import annotations

import html
import re
import shutil
from contextlib import suppress
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import _paths
import share
import visuals

POSTER_KEEP_DAYS = 0  # 0 = seulement les affiches du jour (aperçu à regarder)

TEXTS = {
    "fr": {"title": "OFFRE D'EMPLOI", "urgent": "URGENT", "until": "Valable jusqu'au {date}", "cta": "Postulez sur"},
    "en": {"title": "JOB OFFER", "urgent": "URGENT", "until": "Valid until {date}", "cta": "Apply on"},
    "pt": {"title": "OFERTA DE EMPREGO", "urgent": "URGENTE", "until": "Válida até {date}", "cta": "Candidate-se em"},
}

POSTER_TEMPLATE = """<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ width: {width}px; height: {height}px; font-family: "Segoe UI", Arial, sans-serif; background: #f3f6fb;
         color: #0b1b4d; overflow: hidden; display: flex; flex-direction: column; }}
  header {{ background: #0a1a6e; color: #fff; padding: 40px 64px 36px; position: relative; overflow: hidden; }}
  header::after {{ content: ""; position: absolute; right: -120px; top: -120px; width: 380px; height: 380px;
                  border-radius: 50%; background: #f06000; opacity: .9; }}
  header::before {{ content: ""; position: absolute; right: 30px; bottom: -190px; width: 240px; height: 240px;
                   border-radius: 50%; background: #20a0f0; opacity: .55; }}
  .logo {{ background: #fff; border-radius: 14px; padding: 10px 18px; display: inline-block; position: relative; z-index: 1; }}
  .logo img {{ height: 64px; display: block; }}
  .logo b {{ display: block; font-size: 40px; color: #0a1a6e; line-height: 64px; }}
  .kind {{ margin-top: 26px; position: relative; z-index: 1; display: flex; gap: 16px; align-items: center; }}
  .kind span {{ font-size: 34px; font-weight: 800; letter-spacing: 2px; }}
  .kind .urgent {{ background: #f06000; border-radius: 30px; padding: 6px 22px; font-size: 28px; letter-spacing: 1px; }}
  main {{ flex: 1; padding: 36px 64px; display: flex; flex-direction: column; justify-content: center; min-height: 0; }}
  h1 {{ font-size: 66px; line-height: 1.12; font-weight: 800; letter-spacing: -1px; display: -webkit-box;
        -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }}
  .owner {{ font-size: 40px; font-weight: 700; color: #f06000; margin-top: 18px; white-space: nowrap; overflow: hidden;
           text-overflow: ellipsis; }}
  .facts {{ margin-top: 26px; display: flex; flex-wrap: wrap; gap: 14px; max-height: 150px; overflow: hidden; }}
  .facts p {{ background: #fff; border-radius: 40px; padding: 10px 26px; font-size: 28px; color: #22336b;
             box-shadow: 0 2px 6px rgba(10, 26, 110, .08); max-width: 952px; white-space: nowrap; overflow: hidden;
             text-overflow: ellipsis; }}
  ul {{ list-style: none; margin-top: 30px; background: #fff; border-radius: 20px; padding: 22px 30px;
        box-shadow: 0 2px 6px rgba(10, 26, 110, .08); }}
  li {{ font-size: 27px; line-height: 1.3; padding: 8px 0 8px 34px; position: relative; display: -webkit-box;
        -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }}
  li::before {{ content: ""; position: absolute; left: 0; top: 20px; width: 14px; height: 14px; border-radius: 50%;
               background: #20a0f0; }}
  footer {{ flex: 0 0 130px; background: #0a1a6e; color: #fff;
            display: flex; align-items: center; justify-content: center; }}
  footer p {{ font-size: 42px; font-weight: 700; }}
  footer span {{ color: #20a0f0; }}
</style></head><body>
<header>
  <div class="logo">{logo}</div>
  <div class="kind"><span>{kind}</span>{urgent}</div>
</header>
<main>
  <h1>{title}</h1>
  {owner}
  <div class="facts">{facts}</div>
  {missions}
</main>
<footer><p>{cta} <span>{site}</span></p></footer>
</body></html>"""


def _text(value: Any) -> str:
    """Texte d'un nœud HTML (les apostrophes restent lisibles : « Valable jusqu'au »)."""
    return html.escape(" ".join(str(value or "").split()), quote=False)


def poster_html(offer: dict[str, Any], lang: str, site_url: str) -> str:
    lang = lang if lang in TEXTS else "fr"
    texts = TEXTS[lang]
    facts = [f"📍 {share._location(offer)}" if share._location(offer) else "",
             f"📄 {share._shown(offer, 'contrat')}" if share._shown(offer, "contrat") else ""]
    experience = share._shown(offer, "experience")
    if experience and len(experience) <= share.MAX_EXPERIENCE_CHARS:
        facts.append(f"🎓 {experience}")
    if expires := share.deadline(offer):
        facts.append("⏳ " + texts["until"].format(date=f"{expires:%d/%m/%Y}"))
    missions, _ = share.missions_and_profile(offer)
    owner = share.owner_name(offer)
    logo = f'<img src="{visuals.LOGO_FILE.as_uri()}" alt="">' if visuals.LOGO_FILE.exists() else "<b>WipWork</b>"
    return POSTER_TEMPLATE.format(
        lang=lang, width=visuals.WIDTH, height=visuals.HEIGHT, logo=logo, kind=_text(texts["title"]),
        urgent=f'<span class="urgent">{_text(texts["urgent"])}</span>' if offer.get("urgent") else "",
        title=_text(offer.get("name")),
        owner=f'<p class="owner">{_text(owner)}</p>' if owner else "",
        facts="".join(f"<p>{_text(fact)}</p>" for fact in facts if fact),
        missions=("<ul>" + "".join(f'<li class="mission">{_text(m)}</li>' for m in missions[:4]) + "</ul>") if missions else "",
        cta=_text(texts["cta"]), site=_text(site_url.split("://", 1)[-1].removeprefix("www.").rstrip("/")),
    )


def posters_dir() -> Path:
    return _paths.OUTPUT_DIR / "posters"


def poster_path(channel_key: str, offer_id: str, today: date) -> Path:
    slug = re.sub(r"[^\w-]+", "_", channel_key).strip("_")[:60] or "chaine"
    return posters_dir() / today.isoformat() / f"{slug}_{offer_id}.png"


def remove_old_posters(today: date) -> None:
    folder = posters_dir()
    if not folder.is_dir():
        return
    limit = today - timedelta(days=POSTER_KEEP_DAYS)
    for item in folder.iterdir():
        with suppress(ValueError, OSError):
            if item.is_dir() and date.fromisoformat(item.name) < limit:
                shutil.rmtree(item, ignore_errors=True)


def delete_poster(path: Path) -> bool:
    """Supprime l'affiche, et son dossier du jour s'il est vide ; False si le fichier est verrouillé (Windows) :
    il partira avec son dossier au premier rendu d'un jour suivant."""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        return False
    if path.parent.parent == posters_dir():
        with suppress(OSError):  # dossier pas vide : d'autres affiches du jour
            path.parent.rmdir()
    return True


def render_offer_poster(offer: dict[str, Any], channel_key: str, lang: str, site_url: str, today: date) -> Path:
    """PNG de l'affiche de l'offre ; visuals.VisualError si Chrome est introuvable ou si le rendu échoue."""
    chrome = visuals.find_chrome()
    remove_old_posters(today)
    png_path = poster_path(channel_key, str(offer["id"]), today)
    png_path.parent.mkdir(parents=True, exist_ok=True)
    html_path = png_path.with_suffix(".html")
    html_path.write_text(poster_html(offer, lang, site_url), encoding="utf-8")
    try:
        visuals._render(chrome, html_path, png_path)
    finally:
        html_path.unlink(missing_ok=True)
    return png_path
