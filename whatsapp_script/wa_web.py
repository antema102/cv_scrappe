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
probe_<n>.json + .png, pendant que la chaîne de test est ouverte, le menu « Joindre » déplié, etc. Tout fichier de
debug/ (relevés, captures d'échec) est supprimé au bout de DEBUG_KEEP_DAYS jours, au début de chaque passage.
"""

from __future__ import annotations

import argparse
import base64
import json
import random
import re
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from datetime import datetime
from pathlib import Path
from typing import Any

import _paths
import scraper as fb
import share
from mycdp import dom as cdp_dom
from mycdp import input_ as cdp_input
from mycdp import page as cdp_page
from mycdp import runtime as cdp_runtime
from seleniumbase import SB
from wa_errors import AccountRestricted, ChannelUnavailable, PostFailed, ProfileStop
from wa_settings import Channel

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
#   chaîne reste dans la page dessous ; Échap ouvre « Abandonner la sélection ? » (« Abandonner » / « Annuler »), et la
#   légende abandonnée reste en BROUILLON dans la zone de saisie (reprise comme légende de l'image suivante) ;
# - message publié (1er vrai envoi, 09/12/2026) : [role="row"] de #main avec l'image et la légende, coche « Envoyé »
#   (aria-label « Envoyé », svg <title>wds-ic-delivered</title>) ; l'horloge d'un envoi en cours n'a pas été vue
#   (envoi immédiat) : reconnue par « time / clock / pending / en attente » ;
# - le menu « Joindre » se réarrange juste après son ouverture : un clic sur la position lue trop tôt est tombé sur
#   « Caméra » (« Autoriser la caméra »), d'où _steady.
CHANNELS_TAB_LABEL = "Chaînes"
CHANNEL_ITEM_PREFIX = "Chaîne "
COMPOSER_PREFIX = "Écrivez un message à"
ATTACH_LABEL = "Joindre"
PHOTOS_LABEL = "Photos et vidéos"
CAPTION_LABEL = "Ajouter une légende"
SEND_PREFIX = "Envoyer"
DISCARD_LABEL = "Abandonner"
# « OK » : « Autoriser la caméra », ouverte le 09/12/2026 par un clic tombé sur « Caméra » (menu pas encore immobile)
STARTUP_DIALOG_LABELS = ("Fermer", "Continuer", "OK")
CHANNEL_TERMS_PATTERN = r"accepter et continuer|centres d.interet sur les chaines"

OPEN_TIMEOUT = 20  # s : liste des chaînes, puis en-tête de la chaîne ouverte
COMPOSER_TIMEOUT = 8  # s : zone de saisie d'administrateur
MENU_TIMEOUT = 6  # s : menu « Joindre », puis champ fichier
PREVIEW_TIMEOUT = 30  # s : aperçu de l'image jointe
FILL_WAIT = 0.8  # s laissées à l'éditeur après le collage / la saisie
CONFIRM_TIMEOUT = 60  # s : message envoyé visible, horloge remplacée
SHIFT = 8  # modificateur CDP de Maj
DEBUG_KEEP_DAYS = 3  # captures d'échec (debug/) supprimées au-delà, au début de chaque passage

LOST_SESSION = "session WhatsApp perdue (QR code affiché) : reconnectez avec python whatsapp_script/channels.py --login"
TERMS_MESSAGE = ("WhatsApp demande d'accepter les conditions des chaînes : à faire à la main par le titulaire du compte "
                 "(python whatsapp_script/wa_web.py probe --profile <profil>, onglet « Chaînes »), jamais par le script")
# Message de WhatsApp qui interdit au compte de publier (texte plié par share._fold) : arrêt du profil, pause de 24 h.
# Libellés supposés (aucune restriction vue) : toute boîte inconnue apparue à l'envoi est de toute façon enregistrée.
RESTRICTION_RE = re.compile(
    r"compte (?:\w+ ){0,3}(?:restreint|banni|suspendu|bloque)"
    r"|(?:n est plus|n est pas) autorise a utiliser whatsapp"
    r"|ne pouvez (?:pas|plus) (?:\w+ ){0,3}(?:envoyer|publier)"
    r"|account (?:\w+ ){0,3}(?:restricted|banned|suspended)"
    r"|(?:can t|cannot) (?:send|post)")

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


def debug_dir() -> Path:
    return _paths.OUTPUT_DIR / "debug"


def remove_old_diagnostics(now: datetime) -> int:
    """Supprime les captures (et leurs .json) de plus de DEBUG_KEEP_DAYS jours ; nombre de fichiers supprimés."""
    folder, limit, removed = debug_dir(), now.timestamp() - DEBUG_KEEP_DAYS * 86400, 0
    if not folder.is_dir():
        return 0
    for path in folder.iterdir():
        with suppress(OSError):  # fichier ouvert ailleurs : au passage suivant
            if path.is_file() and path.stat().st_mtime < limit:
                path.unlink()
                removed += 1
    return removed


def save_diagnostics(sb: SB, name: str, reason: str) -> None:
    """Capture + éléments visibles d'une publication ou d'une chaîne en échec : de quoi ajuster les libellés."""
    folder = debug_dir()
    folder.mkdir(parents=True, exist_ok=True)
    slug = "".join(c if c.isalnum() or c in "-_." else "_" for c in name)[:80] or "diagnostic"
    info = _visible(sb)
    info["reason"] = reason
    share._write_json_atomic(folder / f"{slug}.json", info)
    _screenshot(sb, folder / f"{slug}.png")
    print(f"  [DIAG] {reason} : capture et éléments visibles dans {folder / slug}.png / .json")


# ---------------------------------------------------------------------------
# Publication dans une chaîne
# ---------------------------------------------------------------------------

# Boutons visibles (option : dans un conteneur) ; hit = le bouton est bien sous son centre (pas caché par une boîte)
CLICKABLES_JS = r"""
(() => {
  const ARGS = __ARGS__;
  const root = ARGS.scope ? document.querySelector(ARGS.scope) : document;
  if (!root) return JSON.stringify({items: []});
  const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const items = [...root.querySelectorAll('button, [role="button"], [role="menuitem"], [role="tab"]')].filter(shown).map((el) => {
    const r = el.getBoundingClientRect();
    const x = r.left + r.width / 2, y = r.top + r.height / 2;
    const top = document.elementFromPoint(x, y);
    return {label: el.getAttribute('aria-label') || '', text: (el.innerText || '').trim().slice(0, 120), x, y,
            hit: !!top && (top === el || el.contains(top))};
  });
  return JSON.stringify({items});
})()
"""

# Boîtes de dialogue et alertes visibles, avec leurs boutons
DIALOGS_JS = r"""
(() => {
  const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const dialogs = [...document.querySelectorAll('[role="dialog"], [role="alertdialog"], [role="alert"]')].filter(shown).map((el) => ({
    text: (el.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 600),
    buttons: [...el.querySelectorAll('button, [role="button"]')].filter(shown).map((b) => {
      const r = b.getBoundingClientRect();
      return {label: b.getAttribute('aria-label') || '', text: (b.innerText || '').trim().slice(0, 80),
              x: r.left + r.width / 2, y: r.top + r.height / 2};
    }),
  }));
  return JSON.stringify({dialogs});
})()
"""

# Chaîne ouverte : titre de l'en-tête et zone de saisie d'administrateur
CHANNEL_STATE_JS = r"""
(() => {
  const ARGS = __ARGS__;
  const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const header = document.querySelector('#main header');
  const name = header && (header.querySelector('[data-testid="conversation-info-header-chat-title-name"]') || header.querySelector('span[title]'));
  const title = name ? (name.innerText || name.getAttribute('title') || '') : (header ? (header.innerText || '').split('\n')[0] : '');
  const composer = [...document.querySelectorAll('[role="textbox"][aria-label]')]
    .some((el) => shown(el) && el.getAttribute('aria-label').startsWith(ARGS.composer));
  return JSON.stringify({title: title.trim(), composer});
})()
"""

# Légende de l'aperçu : position et texte ; paste = collage synthétique, select = tout sélectionner (avant effacement)
CAPTION_JS = r"""
(() => {
  const ARGS = __ARGS__;
  const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const box = [...document.querySelectorAll('[role="textbox"]')].find((el) => shown(el) &&
    (el.getAttribute('aria-label') === ARGS.label || el.getAttribute('data-testid') === 'media-caption-input-container'));
  if (!box) return JSON.stringify({ok: false});
  if (ARGS.paste) {
    box.focus();
    const data = new DataTransfer();
    data.setData('text/plain', ARGS.paste);
    box.dispatchEvent(new ClipboardEvent('paste', {clipboardData: data, bubbles: true, cancelable: true}));
  }
  if (ARGS.select) {
    box.focus();
    const range = document.createRange();
    range.selectNodeContents(box);
    const selection = getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
  }
  const r = box.getBoundingClientRect();
  return JSON.stringify({ok: true, x: r.left + Math.min(40, r.width / 2), y: r.top + r.height / 2, text: box.innerText || ''});
})()
"""

# Zone de saisie de la chaîne (brouillon) : position et texte ; select = tout sélectionner (avant effacement)
COMPOSER_JS = r"""
(() => {
  const ARGS = __ARGS__;
  const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const box = [...document.querySelectorAll('[role="textbox"][aria-label]')]
    .find((el) => shown(el) && el.getAttribute('aria-label').startsWith(ARGS.prefix));
  if (!box) return JSON.stringify({ok: false});
  if (ARGS.paste) {
    box.focus();
    const data = new DataTransfer();
    data.setData('text/plain', ARGS.paste);
    box.dispatchEvent(new ClipboardEvent('paste', {clipboardData: data, bubbles: true, cancelable: true}));
  }
  if (ARGS.select) {
    box.focus();
    const range = document.createRange();
    range.selectNodeContents(box);
    const selection = getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
  }
  const r = box.getBoundingClientRect();
  return JSON.stringify({ok: true, x: r.left + Math.min(40, r.width / 2), y: r.top + r.height / 2, text: box.innerText || ''});
})()
"""

# Champ fichier ouvert par « Photos et vidéos » : WhatsApp le crée au clic et appelle click() / showPicker() dessus
FILE_HOOK_JS = r"""
(() => {
  window.__waFileInput = null;
  if (!window.__waFileHook) {
    window.__waFileHook = true;
    const keep = (name) => {
      const original = HTMLInputElement.prototype[name];
      if (!original) return;
      HTMLInputElement.prototype[name] = function () {
        if (this.type === 'file') window.__waFileInput = this;
        return original.apply(this, arguments);
      };
    };
    keep('click');
    keep('showPicker');
  }
  return JSON.stringify({ok: true});
})()
"""

# Messages de la chaîne qui contiennent la marque de l'offre (lien), et horloge du dernier (envoi en cours)
MESSAGES_JS = r"""
(() => {
  const ARGS = __ARGS__;
  const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const fold = (s) => (s || '').normalize('NFKD').replace(/[^\x00-\x7f]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
  const main = document.querySelector('#main') || document.body;
  let rows = [...main.querySelectorAll('[role="row"]')];
  if (!rows.length) rows = [...main.querySelectorAll('[data-id]')];
  rows = rows.filter((r) => !r.closest('header, footer, [contenteditable="true"]') && !r.querySelector('[contenteditable="true"]'));
  const hits = rows.filter((r) => fold(r.innerText).includes(ARGS.marker));
  const last = hits[hits.length - 1];
  const clock = /msg-time|clock|pending|en attente|horloge/i;
  const pending = !!last && [...last.querySelectorAll('[data-icon], [aria-label], svg title')].some((n) =>
    clock.test(n.getAttribute('data-icon') || n.getAttribute('aria-label') || (n.tagName.toLowerCase() === 'title' ? n.textContent : '')));
  const preview = [...document.querySelectorAll('[role="textbox"]')].some((el) => shown(el) &&
    (el.getAttribute('aria-label') === ARGS.caption || el.getAttribute('data-testid') === 'media-caption-input-container'));
  // texte seul : la légende encore dans la zone de saisie de la chaîne = pas envoyée
  const draft = [...document.querySelectorAll('[role="textbox"][aria-label]')].some((el) => shown(el) &&
    el.getAttribute('aria-label').startsWith(ARGS.composer) && fold(el.innerText).includes(ARGS.marker));
  return JSON.stringify({count: hits.length, pending, preview, draft});
})()
"""


def _click(sb: SB, x: float, y: float) -> None:
    left = cdp_input.MouseButton.LEFT
    fb._cdp_send(sb, cdp_input.dispatch_mouse_event(type_="mouseMoved", x=x, y=y))
    sb.sleep(random.uniform(0.1, 0.3))
    fb._cdp_send(sb, cdp_input.dispatch_mouse_event(type_="mousePressed", x=x, y=y, button=left, buttons=1, click_count=1))
    sb.sleep(random.uniform(0.05, 0.15))
    fb._cdp_send(sb, cdp_input.dispatch_mouse_event(type_="mouseReleased", x=x, y=y, button=left, buttons=0, click_count=1))


def _press(sb: SB, key: str, code: str, key_code: int, text: str | None = None, modifiers: int = 0) -> None:
    for type_ in ("keyDown", "keyUp"):
        fb._cdp_send(sb, cdp_input.dispatch_key_event(
            type_=type_, modifiers=modifiers, key=key, code=code, windows_virtual_key_code=key_code,
            native_virtual_key_code=key_code, text=text if type_ == "keyDown" else None,
        ))


def _type_lines(sb: SB, text: str) -> None:
    """Saisie ligne à ligne, Maj+Entrée entre deux lignes : dans la légende, Entrée seule envoie l'image."""
    lines = text.split("\n")
    for index, line in enumerate(lines):
        if line:
            fb._cdp_send(sb, cdp_input.insert_text(text=line))
        if index < len(lines) - 1:
            _press(sb, "Enter", "Enter", 13, "\r", modifiers=SHIFT)
        sb.sleep(random.uniform(0.05, 0.2))


def _text_matches(actual: str, expected: str) -> bool:
    """Texte de l'éditeur = texte voulu, aux emojis, espaces et ponctuation près (comme post_groups._text_matches)."""
    got, want = share._fold(actual), share._fold(expected)
    return bool(want) and len(got) >= 0.9 * len(want) and want[:40] in got and want[-40:] in got


def _caption_matches(actual: str, expected: str) -> bool:
    """Même texte, et autant de lignes non vides : un collage qui réunit les lignes en une seule est refusé."""
    lines = lambda value: [line for line in value.splitlines() if line.strip()]  # noqa: E731
    return _text_matches(actual, expected) and len(lines(actual)) == len(lines(expected))


def _wait(sb: SB, check: Callable[[], Any], timeout: float, interval: float = 0.5) -> Any:
    """Première valeur vraie de check() avant timeout, sinon None."""
    deadline = time.monotonic() + timeout
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() >= deadline:
            return None
        sb.sleep(interval)


def _find(sb: SB, label: str | None = None, prefix: str | None = None, text: str | None = None) -> dict[str, Any] | None:
    """Bouton visible par aria-label exact, début d'aria-label ou texte exact ; ceux qui ne sont pas cachés d'abord."""
    items = list((fb._run_js(sb, CLICKABLES_JS, {}) or {}).get("items") or [])
    found = [item for item in items if (label and item["label"] == label) or (text and item["text"] == text)
             or (prefix and item["label"].startswith(prefix))]
    found.sort(key=lambda item: not item.get("hit"))
    return found[0] if found else None


def _dialogs(sb: SB) -> list[dict[str, Any]]:
    return list((fb._run_js(sb, DIALOGS_JS) or {}).get("dialogs") or [])


def _check_restriction(sb: SB) -> None:
    """AccountRestricted si une boîte de WhatsApp interdit au compte de publier."""
    for dialog in _dialogs(sb):
        if RESTRICTION_RE.search(share._fold(dialog["text"])):
            raise AccountRestricted(share._clean(dialog["text"])[:300])


def _settle_dialogs(sb: SB) -> None:
    """
    Ferme la boîte « Nouveautés sur WhatsApp Web » du démarrage (et toute boîte à « Fermer » / « Continuer » / « OK »,
    texte écrit dans le journal). Conditions des chaînes -> ProfileStop (jamais acceptées par le script) ; restriction
    du compte -> AccountRestricted ; boîte sans ces boutons : laissée telle quelle.
    """
    for _ in range(3):
        dialogs = _dialogs(sb)
        for dialog in dialogs:
            if re.search(CHANNEL_TERMS_PATTERN, share._fold(dialog["text"])):
                raise ProfileStop(TERMS_MESSAGE)
        _check_restriction(sb)
        found = next(((d, b) for name in STARTUP_DIALOG_LABELS for d in dialogs for b in d["buttons"]
                      if name in (b["label"], b["text"])), None)
        if found is None:
            return
        dialog, button = found
        print(f"  [INFO] Boîte de WhatsApp fermée : {share._clean(dialog['text'])[:200]}")
        _click(sb, button["x"], button["y"])
        sb.sleep(1)


def _steady(sb: SB, timeout: float, label: str | None = None, prefix: str | None = None) -> dict[str, Any] | None:
    """
    Bouton immobile (même position à deux lectures espacées) et non caché : le menu « Joindre » se réarrange juste
    après son ouverture, et un clic sur la position lue trop tôt est tombé sur « Caméra » (09/12/2026).
    """
    previous: dict[str, Any] | None = None
    deadline = time.monotonic() + timeout
    while True:
        item = _find(sb, label=label, prefix=prefix)
        if (item and previous and item.get("hit")
                and abs(item["x"] - previous["x"]) < 1 and abs(item["y"] - previous["y"]) < 1):
            return item
        if time.monotonic() >= deadline:
            return None
        previous = item
        sb.sleep(0.4)


def clear_composer(sb: SB) -> bool:
    """
    Vide la zone de saisie de la chaîne (True si elle est vide) : une légende abandonnée y reste en brouillon
    (09/12/2026), et WhatsApp reprend ce brouillon comme légende de l'image jointe ensuite. Effacé par Retour
    arrière, jamais envoyé.
    """
    for _ in range(4):
        box = _composer(sb)
        if not box.get("ok") or not (box.get("text") or "").strip():
            return True
        _click(sb, box["x"], box["y"])
        _composer(sb, select=True)
        _press(sb, "Backspace", "Backspace", 8)
        sb.sleep(0.5)
    return False


def _composer(sb: SB, **options: Any) -> dict[str, Any]:
    return fb._run_js(sb, COMPOSER_JS, {"prefix": COMPOSER_PREFIX, **options}) or {}


def _channel_state(sb: SB) -> dict[str, Any]:
    return fb._run_js(sb, CHANNEL_STATE_JS, {"composer": COMPOSER_PREFIX}) or {}


def _channel_item(sb: SB, wanted: str) -> dict[str, Any] | None:
    items = list((fb._run_js(sb, CLICKABLES_JS, {"scope": None}) or {}).get("items") or [])
    return next((item for item in items if item["label"].startswith(CHANNEL_ITEM_PREFIX)
                 and share._fold(item["label"][len(CHANNEL_ITEM_PREFIX):]) == wanted), None)


def open_channel(sb: SB, channel: Channel) -> None:
    """
    Ouvre la chaîne par l'onglet « Chaînes » et son nom (comparé plié : emojis, accents et casse ignorés), puis vérifie
    le titre affiché et la zone de saisie d'administrateur. ChannelUnavailable("channel_not_found" | "not_admin").
    """
    discard_preview(sb)
    wanted = share._fold(channel.name)
    deadline = time.monotonic() + OPEN_TIMEOUT
    next_tab_click = 0.0
    while (item := _channel_item(sb, wanted)) is None:
        _settle_dialogs(sb)
        if time.monotonic() >= deadline:
            raise ChannelUnavailable("channel_not_found", f"« {channel.name} » absente de l'onglet « {CHANNELS_TAB_LABEL} »")
        if time.monotonic() >= next_tab_click and (tab := _find(sb, label=CHANNELS_TAB_LABEL)):
            _click(sb, tab["x"], tab["y"])
            next_tab_click = time.monotonic() + 4
        sb.sleep(1)
    _click(sb, item["x"], item["y"])
    state = _wait(sb, lambda: (s := _channel_state(sb)) and share._fold(s.get("title")) == wanted and s, OPEN_TIMEOUT)
    if not state:
        raise ChannelUnavailable("channel_not_found", f"titre affiché « {_channel_state(sb).get('title', '')} »")
    if not _wait(sb, lambda: _channel_state(sb).get("composer"), COMPOSER_TIMEOUT):
        raise ChannelUnavailable("not_admin", "zone de saisie absente : le compte n'est pas administrateur de la chaîne")
    if not clear_composer(sb):
        raise ChannelUnavailable("draft_not_cleared", "brouillon impossible à effacer dans la zone de saisie")


def _caption(sb: SB, **options: Any) -> dict[str, Any]:
    return fb._run_js(sb, CAPTION_JS, {"label": CAPTION_LABEL, **options}) or {}


def discard_preview(sb: SB) -> None:
    """Aperçu d'image ouvert : Échap puis « Abandonner » (rien n'est envoyé)."""
    for _ in range(2):
        if not _caption(sb).get("ok"):
            return
        with suppress(Exception):
            _press(sb, "Escape", "Escape", 27)
            sb.sleep(1)
            if button := _find(sb, label=DISCARD_LABEL, text=DISCARD_LABEL):
                _click(sb, button["x"], button["y"])
                sb.sleep(1)


def _captured_input(sb: SB) -> str | None:
    try:
        remote, exception = fb._cdp_send(sb, cdp_runtime.evaluate(expression="window.__waFileInput || null",
                                                                   return_by_value=False))
    except Exception:
        return None
    return None if exception is not None else getattr(remote, "object_id", None)


def attach_image(sb: SB, image: Path) -> None:
    """« Joindre » > « Photos et vidéos », champ fichier rempli par CDP (sélecteur du système jamais affiché)."""
    fb._run_js(sb, FILE_HOOK_JS)
    with suppress(Exception):
        fb._cdp_send(sb, cdp_page.set_intercept_file_chooser_dialog(enabled=True))
    try:
        if not (attach := _steady(sb, MENU_TIMEOUT, label=ATTACH_LABEL)):
            raise PostFailed("attach_failed", f"bouton « {ATTACH_LABEL} » introuvable")
        _click(sb, attach["x"], attach["y"])
        if not (photos := _steady(sb, MENU_TIMEOUT, label=PHOTOS_LABEL)):
            raise PostFailed("attach_failed", f"menu « {PHOTOS_LABEL} » introuvable ou jamais immobile")
        _click(sb, photos["x"], photos["y"])
        object_id = _wait(sb, lambda: _captured_input(sb), MENU_TIMEOUT)
    finally:
        with suppress(Exception):
            fb._cdp_send(sb, cdp_page.set_intercept_file_chooser_dialog(enabled=False))
    if not object_id:
        raise PostFailed("attach_failed", f"aucun champ fichier ouvert par « {PHOTOS_LABEL} »")
    try:
        fb._cdp_send(sb, cdp_dom.set_file_input_files(files=[str(image.resolve())], object_id=object_id))
    except Exception as exc:
        raise PostFailed("attach_failed", f"affiche non jointe : {str(exc)[:150]}") from exc
    finally:
        with suppress(Exception):
            fb._cdp_send(sb, cdp_runtime.release_object(object_id))
    if not _wait(sb, lambda: _caption(sb).get("ok"), PREVIEW_TIMEOUT):
        raise PostFailed("attach_failed", "aperçu de l'affiche jamais affiché")


def _fill(sb: SB, read: Callable[..., dict[str, Any]], caption: str, where: str) -> None:
    """Texte collé d'un bloc, sinon tapé ligne à ligne avec Maj+Entrée ; jamais Entrée seule (elle enverrait)."""
    box = read(sb)
    if not box.get("ok"):
        raise PostFailed("caption_failed", f"zone « {where} » introuvable")
    _click(sb, box["x"], box["y"])
    read(sb, paste=caption)
    sb.sleep(FILL_WAIT)
    if _caption_matches(read(sb).get("text", ""), caption):
        return
    if read(sb, select=True).get("ok"):
        _press(sb, "Backspace", "Backspace", 8)
        sb.sleep(0.3)
    box = read(sb)
    if box.get("ok"):
        _click(sb, box["x"], box["y"])
        _type_lines(sb, caption)
        sb.sleep(FILL_WAIT)
    if not _caption_matches(read(sb).get("text", ""), caption):
        raise PostFailed("caption_failed", f"texte mal saisi dans « {where} »")


def fill_caption(sb: SB, caption: str) -> None:
    """Légende de l'image jointe."""
    _fill(sb, _caption, caption, CAPTION_LABEL)


def fill_composer(sb: SB, caption: str) -> None:
    """Texte seul (--no-poster), dans la zone de saisie de la chaîne."""
    _fill(sb, _composer, caption, COMPOSER_PREFIX)


def _marker(caption: str) -> str:
    """Repère du message envoyé : le lien de l'offre (unique), sinon la 1re ligne de la légende, pliés."""
    found = re.search(r"https?://\S+", caption)
    return share._fold(found.group(0) if found else caption.split("\n", 1)[0])


def _messages(sb: SB, marker: str) -> dict[str, Any]:
    return fb._run_js(sb, MESSAGES_JS, {"marker": marker, "caption": CAPTION_LABEL, "composer": COMPOSER_PREFIX}) or {}


def _ask(prompt: str) -> str:
    # Sous PM2, stdin n'est pas un terminal : input() attendrait indéfiniment
    if sys.stdin is None or not sys.stdin.isatty():
        raise ProfileStop("mode assisté sans terminal : relancez dans un terminal, ou sans --assisted")
    try:
        return input(prompt).strip().lower()
    except EOFError:
        raise ProfileStop("mode assisté sans terminal : relancez dans un terminal, ou sans --assisted") from None


def _confirm_send(sb: SB, marker: str, before: int, text_only: bool = False) -> str:
    """
    posted (message visible sans horloge), unknown (horloge à l'échéance, ou texte parti de l'éditeur sans message
    visible) ; send_failed si l'aperçu (texte seul : le texte dans la zone de saisie) est toujours là.
    """
    deadline = time.monotonic() + CONFIRM_TIMEOUT
    while True:
        _check_restriction(sb)
        state = _messages(sb, marker)
        if int(state.get("count") or 0) > before and not state.get("pending"):
            return "posted"
        if time.monotonic() >= deadline:
            break
        sb.sleep(1)
    if int(state.get("count") or 0) > before:
        return "unknown"
    if state.get("draft" if text_only else "preview"):
        where = "le texte est resté dans la zone de saisie" if text_only else "l'aperçu est resté ouvert"
        raise PostFailed("send_failed", f"« {SEND_PREFIX} » sans effet : {where} {CONFIRM_TIMEOUT} s")
    if session_state(sb) == "qr":
        raise ProfileStop(LOST_SESSION)
    return "unknown"  # aperçu parti mais message introuvable : peut-être publié, jamais refait


def publish_offer(sb: SB, image: Path | None, caption: str, on_publishing: Callable[[], None],
                  assisted: bool = False) -> str:
    """
    Une offre dans la chaîne ouverte : affiche et légende (image None = texte seul dans la zone de saisie),
    (ENTRÉE si assisted), on_publishing() juste avant le clic sur « Envoyer », puis confirmation. Échec : capture dans
    debug/<affiche>.png (texte seul : debug/texte_<lien>.png), aperçu abandonné, brouillon effacé, exception relancée.
    """
    if session_state(sb) == "qr":
        raise ProfileStop(LOST_SESSION)
    discard_preview(sb)
    marker = _marker(caption)
    try:
        _settle_dialogs(sb)
        if not clear_composer(sb):
            raise PostFailed("draft_not_cleared", "brouillon impossible à effacer dans la zone de saisie de la chaîne")
        if image is None:
            fill_composer(sb, caption)
        else:
            attach_image(sb, image)
            fill_caption(sb, caption)
        if assisted:
            answer = _ask(f"  [ASSISTÉ] {'Texte prêt' if image is None else 'Affiche et légende prêtes'} dans la fenêtre : "
                          "ENTRÉE = envoyer, s = passer cette offre, q = arrêter : ")
            if answer == "q":
                raise ProfileStop("arrêté en mode assisté")
            if answer == "s":
                raise PostFailed("skipped", "passée en mode assisté")
        send = _steady(sb, MENU_TIMEOUT, prefix=SEND_PREFIX)
        if send is None and image is not None:
            raise PostFailed("send_failed", f"bouton « {SEND_PREFIX} » introuvable")
        before = int(_messages(sb, marker).get("count") or 0)
        on_publishing()
        if send is not None:
            _click(sb, send["x"], send["y"])
        else:  # texte seul sans bouton reconnu : Entrée dans la zone de saisie (texte vérifié, envoi voulu)
            print(f"  [INFO] Bouton « {SEND_PREFIX} » introuvable : envoi du texte par Entrée")
            _press(sb, "Enter", "Enter", 13, "\r")
        return _confirm_send(sb, marker, before, text_only=image is None)
    except (PostFailed, AccountRestricted) as exc:
        if getattr(exc, "reason", "") != "skipped":
            name = image.stem if image is not None else f"texte_{marker[-60:]}"
            save_diagnostics(sb, name, getattr(exc, "reason", "account_restricted"))
        _abandon(sb)
        raise
    except ProfileStop:
        _abandon(sb)
        raise


def _abandon(sb: SB) -> None:
    """Après un échec : aperçu abandonné, puis brouillon qu'il laisse dans la zone de saisie effacé."""
    discard_preview(sb)
    with suppress(Exception):
        clear_composer(sb)


class WaPublisher:
    """Protocole Publisher de channels.py sur une session WhatsApp Web ouverte."""

    def __init__(self, sb: SB, assisted: bool = False) -> None:
        self.sb, self.assisted = sb, assisted

    def open_channel(self, channel: Channel) -> None:
        try:
            open_channel(self.sb, channel)
        except ChannelUnavailable as exc:
            save_diagnostics(self.sb, f"chaine_{channel.key}", exc.reason)
            raise

    def publish(self, image: Path | None, caption: str, on_publishing: Callable[[], None]) -> str:
        return publish_offer(self.sb, image, caption, on_publishing, self.assisted)


def probe(profile: str, minutes: float, interval: float, headless: bool) -> None:
    """Relevé de l'interface : enregistre la page à chaque changement, pendant que l'utilisateur navigue."""
    folder = debug_dir()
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
