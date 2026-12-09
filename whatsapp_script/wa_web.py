"""
whatsapp_script/wa_web.py
=========================
Pilotage de WhatsApp Web dans Chrome (SeleniumBase, mode CDP), comme facebook_script/post_groups.py pour Facebook.

Session : profil Chrome persistant (défaut my_custom_profile_whatsapp, racine du projet), connecté une fois par QR
code (python whatsapp_script/channels.py --login). Verrou du profil downloaded_files/whatsapp_share/
.profile_<nom>.lock tenu de l'ouverture à la fermeture de Chrome : jamais deux Chrome sur un profil.

Relevé de l'interface réelle (développeur) :
    python whatsapp_script/wa_web.py probe --profile my_custom_profile_whatsapp --minutes 10
ouvre WhatsApp Web (fenêtre visible) et enregistre toutes les 3 s, si la page a changé, les éléments visibles
(boutons, zones de saisie, champs fichier, en-tête, dernier message) dans downloaded_files/whatsapp_share/debug/
probe_<n>.json + .png, pendant que la chaîne de test est ouverte, le menu « Joindre » déplié, etc.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path
from typing import Any

import _paths
import scraper as fb
import share
from mycdp import page as cdp_page
from seleniumbase import SB
from wa_errors import ProfileStop

WA_URL = "https://web.whatsapp.com"
APP_READY_TIMEOUT = 120  # 49 s mesurés au premier chargement après connexion (09/12/2026)
LOGIN_TIMEOUT = 300  # s pour scanner le QR code
LOGIN_SYNC_WAIT = 15  # s laissées à WhatsApp après la connexion (clés enregistrées dans le profil)
QR_CONFIRMATIONS = 2  # QR code vu deux fois de suite (2 s d'écart) = session perdue, pas un affichage furtif

# Libellés relevés sur le vrai WhatsApp Web le 09/12/2026 (Chrome en français, compte administrateur de la chaîne
# « Wipwork MDG ») ; la session est toujours ouverte avec locale="fr" :
# - au démarrage, boîte « Nouveautés sur WhatsApp Web » (boutons « Fermer » / « Continuer ») par-dessus tout ;
# - barre de gauche : bouton « Chaînes » ; liste : élément role=button, aria-label « Chaîne <nom> » (les chaînes
#   suggérées, « Suivre », n'ont pas cet aria-label) ;
# - 1re ouverture de l'onglet sur un nouveau compte : « Suivez vos centres d'intérêt sur les chaînes WhatsApp »,
#   « Fermer » / « Accepter et continuer » — conditions acceptées par l'utilisateur lui-même, jamais par le script ;
# - en-tête de la chaîne : [data-testid="conversation-info-header-chat-title-name"] (« Wipwork MDG »), puis
#   « 1 follower » ; zone de saisie d'administrateur : role=textbox, aria-label « Écrivez un message à <nom> »,
#   aria-placeholder « Entrez une actu » (absente pour un simple abonné) ;
# - « Joindre » (à gauche de la zone de saisie) ouvre un menu : « Photos et vidéos », « Caméra », « Question »,
#   « Sondage », « Quiz », « Nouveau sticker » (button role=menuitem) ; le champ fichier
#   (accept "image/*,video/mp4,…") est créé au clic sur « Photos et vidéos ». Le champ accept="image/*" déjà présent
#   dans la zone de saisie n'est pas celui-là : jamais utilisé ;
# - aperçu de l'image : légende role=textbox aria-label « Ajouter une légende »
#   (data-testid media-caption-input-container), bouton « Envoyer 1 élément sélectionné » ; la zone de saisie de la
#   chaîne reste dans la page dessous ; Échap ouvre « Abandonner la sélection ? » (« Abandonner » / « Annuler »).
CHANNELS_TAB_LABEL = "Chaînes"
CHANNEL_ITEM_PREFIX = "Chaîne "
COMPOSER_PREFIX = "Écrivez un message à"
ATTACH_LABEL = "Joindre"
PHOTOS_LABEL = "Photos et vidéos"
CAPTION_LABEL = "Ajouter une légende"
SEND_PREFIX = "Envoyer"
DISCARD_LABEL = "Abandonner"
STARTUP_DIALOG_LABELS = ("Fermer", "Continuer")
CHANNEL_TERMS_PATTERN = r"accepter et continuer|centres d.interet sur les chaines"

# État de la page : application chargée (liste des discussions), QR code (non connecté) ou chargement
SESSION_JS = r"""
(() => {
  const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const ready = document.querySelector('#pane-side, [aria-label="Liste des discussions"], [aria-label="Chat list"]');
  if (ready) return JSON.stringify({state: "ready"});
  const qr = [...document.querySelectorAll('[data-ref] canvas, canvas[aria-label]')].some(shown);
  return JSON.stringify({state: qr ? "qr" : "loading"});
})()
"""

# Éléments visibles de la page : diagnostics d'échec et relevé de l'interface (probe)
VISIBLE_JS = r"""
(() => {
  const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const text = (el) => (el.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 80);
  const describe = (el) => {
    const r = el.getBoundingClientRect();
    return {tag: el.tagName.toLowerCase(), role: el.getAttribute('role') || '', label: el.getAttribute('aria-label') || '',
            title: el.getAttribute('title') || '', placeholder: el.getAttribute('aria-placeholder') || el.getAttribute('placeholder') || '',
            icon: (el.querySelector('[data-icon]') || el).getAttribute('data-icon') || '', tab: el.getAttribute('data-tab') || '',
            text: text(el), x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2)};
  };
  const pick = (selector, max) => [...document.querySelectorAll(selector)].filter(shown).slice(0, max).map(describe);
  const header = document.querySelector('#main header');
  const messages = [...document.querySelectorAll('#main [role="row"], #main [data-id]')].filter(shown);
  const last = messages[messages.length - 1];
  return JSON.stringify({
    url: location.href, title: document.title,
    buttons: pick('button, [role="button"], [role="tab"], [role="menuitem"], [role="listitem"], [data-icon]', 400),
    editables: pick('[contenteditable="true"], textarea, input:not([type="file"])', 20),
    files: [...document.querySelectorAll('input[type="file"]')].map((el) => ({accept: el.accept, multiple: el.multiple})),
    dialogs: pick('[role="dialog"], [role="alert"], [data-animate-modal-popup]', 10),
    header: header ? text(header) : '',
    last_message: last ? {html: last.outerHTML.slice(0, 4000), text: text(last)} : null,
  });
})()
"""


def profile_dir(profile: str) -> Path:
    return _paths.PROJECT_ROOT / profile


def profile_lock_path(profile: str) -> Path:
    return _paths.OUTPUT_DIR / f".profile_{profile}.lock"


@contextmanager
def whatsapp_session(profile: str, headless: bool, url: str = WA_URL) -> Iterator[SB]:
    """
    Chrome sur le profil WhatsApp, sous verrou : verrou pris AVANT toute action sur le profil (fermeture des Chrome
    orphelins comprise), relâché APRÈS la fermeture de Chrome, aussi sur exception. Profil déjà tenu -> ProfileStop
    (jamais d'attente).
    """
    path = profile_dir(profile)
    with ExitStack() as stack:
        try:
            stack.enter_context(fb.run_lock(profile_lock_path(profile)))
        except fb.RunAlreadyActive:
            raise ProfileStop(f"profil {profile} occupé (autre passage ou --login en cours)") from None
        path.mkdir(parents=True, exist_ok=True)
        fb.close_orphan_chromes(path)
        fb._reset_profile_exit_state(path)
        sb = stack.enter_context(SB(uc=True, locale="fr", user_data_dir=str(path), headless=headless))
        fb._activate_cdp_mode(sb)
        sb.goto(url)
        yield sb


def session_state(sb: SB) -> str:
    return str((fb._run_js(sb, SESSION_JS) or {}).get("state") or "loading")


def ensure_logged_in(sb: SB, timeout: float = APP_READY_TIMEOUT) -> None:
    """Application chargée, sinon ProfileStop (QR code = session perdue, ou chargement trop long)."""
    deadline = time.monotonic() + timeout
    qr_seen = 0
    while True:
        state = session_state(sb)
        if state == "ready":
            return
        qr_seen = qr_seen + 1 if state == "qr" else 0
        if qr_seen >= QR_CONFIRMATIONS:
            raise ProfileStop("session WhatsApp perdue (QR code affiché) : reconnectez avec "
                              "python whatsapp_script/channels.py --login")
        if time.monotonic() >= deadline:
            raise ProfileStop(f"WhatsApp Web ne s'est pas chargé en {timeout:.0f} s")
        sb.sleep(2)


def login(profile: str, timeout: float = LOGIN_TIMEOUT) -> bool:
    """Fenêtre visible sur WhatsApp Web ; attend que le QR code soit scanné (sans ENTRÉE : utilisable partout)."""
    with whatsapp_session(profile, headless=False) as sb:
        deadline = time.monotonic() + timeout
        asked = False
        while time.monotonic() < deadline:
            state = session_state(sb)
            if state == "ready":
                print(f"[INFO] Session WhatsApp prête sur {profile} ; synchronisation ({LOGIN_SYNC_WAIT} s)…")
                sb.sleep(LOGIN_SYNC_WAIT)
                print(f"[INFO] Session WhatsApp prête : {profile}")
                return True
            if state == "qr" and not asked:
                print(f"[INFO] Scannez le QR code affiché dans Chrome avec le téléphone du compte WhatsApp : "
                      f"WhatsApp > Appareils connectés > Connecter un appareil ({timeout / 60:.0f} min au plus)")
                asked = True
            sb.sleep(2)
        print(f"[ERREUR] Session WhatsApp non connectée après {timeout / 60:.0f} min sur {profile}")
        return False


def _visible(sb: SB) -> dict[str, Any]:
    return fb._run_js(sb, VISIBLE_JS) or {}


def _screenshot(sb: SB, path: Path) -> None:
    with suppress(Exception):
        path.write_bytes(base64.b64decode(fb._cdp_send(sb, cdp_page.capture_screenshot(format_="png"))))


def save_diagnostics(sb: SB, name: str, reason: str) -> None:
    """Capture + éléments visibles d'une publication ou d'une chaîne en échec : de quoi ajuster les libellés."""
    folder = _paths.OUTPUT_DIR / "debug"
    folder.mkdir(parents=True, exist_ok=True)
    slug = "".join(c if c.isalnum() or c in "-_." else "_" for c in name)[:80] or "diagnostic"
    info = _visible(sb)
    info["reason"] = reason
    share._write_json_atomic(folder / f"{slug}.json", info)
    _screenshot(sb, folder / f"{slug}.png")
    print(f"  [DIAG] {reason} : capture et éléments visibles dans {folder / slug}.png / .json")


def probe(profile: str, minutes: float, interval: float, headless: bool) -> None:
    """Relevé de l'interface : enregistre la page à chaque changement, pendant que l'utilisateur navigue."""
    folder = _paths.OUTPUT_DIR / "debug"
    folder.mkdir(parents=True, exist_ok=True)
    with whatsapp_session(profile, headless=headless) as sb:
        ensure_logged_in(sb)
        deadline, last, count = time.monotonic() + minutes * 60, "", 0
        print(f"[INFO] Relevé pendant {minutes:g} min : ouvrez la chaîne de test, le menu « Joindre », etc.")
        while time.monotonic() < deadline:
            info = _visible(sb)
            signature = json.dumps({k: info.get(k) for k in ("url", "buttons", "editables", "files", "dialogs", "header")},
                                   sort_keys=True, ensure_ascii=False)
            if signature != last:
                count += 1
                share._write_json_atomic(folder / f"probe_{count:03d}.json", info)
                _screenshot(sb, folder / f"probe_{count:03d}.png")
                print(f"[INFO] probe_{count:03d} : {info.get('header') or info.get('title')!s:.80}")
                last = signature
            sb.sleep(interval)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        with suppress(Exception):
            stream.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(description="Outils WhatsApp Web (développeur)")
    sub = parser.add_subparsers(dest="command", required=True)
    probe_parser = sub.add_parser("probe", help="relevé de l'interface réelle de WhatsApp Web")
    probe_parser.add_argument("--profile", default="my_custom_profile_whatsapp")
    probe_parser.add_argument("--minutes", type=float, default=10)
    probe_parser.add_argument("--interval", type=float, default=3)
    probe_parser.add_argument("--headless", action="store_true")
    args = parser.parse_args(argv)
    try:
        probe(args.profile, args.minutes, args.interval, args.headless)
    except ProfileStop as exc:
        print(f"[ERREUR] {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
