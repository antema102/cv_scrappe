"""
whatsapp_script/channels.py
===========================
Publie les offres WipWork de chaque pays dans ses chaînes WhatsApp, une publication par offre avec son affiche
(spec : docs/superpowers/specs/2026-12-04-chaines-whatsapp-design.md). Indépendant du partage Facebook
(facebook_script/post_groups.py) : autre profil Chrome, autres fichiers, autre app PM2 (wa-share-channels).

    python whatsapp_script/channels.py --login               # fenêtre visible : scanner le QR code (5 min au plus)
    python whatsapp_script/channels.py --preview             # offres, légendes, affiches ; rien publié ni marqué
    python whatsapp_script/channels.py                       # publie dans toutes les chaînes (= PM2, toutes les 8 h)
    python whatsapp_script/channels.py --country madagascar --max-posts 3 --assisted

Déroulé : profils l'un après l'autre (ordre de channels.json) ; pour chacun, offres de ses pays (API WipWork),
sélection par chaîne (wa_select), puis un seul Chrome pour toutes ses chaînes. Une offre en échec n'arrête pas la
chaîne (3 échecs d'affilée l'arrêtent), une chaîne en échec n'arrête pas les autres, un profil arrêté (session
perdue, Chrome figé, restriction de WhatsApp = pause de 24 h) n'arrête pas les autres profils. Le suivi
(wa_state) est écrit après chaque offre ; « publishing » avant le clic sur « Envoyer ». Code de sortie 1 dès
qu'une chaîne, un pays ou un profil a échoué.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Protocol

import _paths
import scraper as fb
import share
import visuals
import wa_poster
import wa_select
import wa_state
import wa_web
from countries import find_country, parse_countries
from wa_errors import AccountRestricted, ChannelUnavailable, PostFailed, ProfileStop
from wa_settings import SETTINGS_FILE, Channel, CountryChannels, SettingsError, load_settings

ACCOUNT_BLOCK_HOURS = 24
MAX_OFFER_FAILURES = 3  # échecs d'affilée dans une chaîne : chaîne arrêtée pour ce passage
MAX_CDP_TIMEOUTS = 2  # Chrome qui ne répond plus deux fois de suite : profil arrêté
DEFAULT_DELAY_MIN = 60
DEFAULT_DELAY_MAX = 120


class Publisher(Protocol):
    def open_channel(self, channel: Channel) -> None: ...

    def publish(self, image: Path | None, caption: str, on_publishing: Callable[[], None]) -> str: ...  # None = texte seul


SessionFactory = Callable[[str, argparse.Namespace], AbstractContextManager[Publisher]]


@dataclass
class ChannelReport:
    country: str
    channel: str
    posted: int = 0
    failed: int = 0
    postponed: int = 0
    too_old: int = 0
    filled: int = 0  # offres plus anciennes prévues pour tenir le minimum du jour
    error: str = ""


@dataclass
class ChannelJob:
    settings: CountryChannels
    state_path: Path
    state: dict[str, Any]
    channel: Channel
    entry: dict[str, Any]
    offers: list[dict[str, Any]]
    report: ChannelReport


def _now() -> datetime:
    return datetime.now().astimezone()


# ---------------------------------------------------------------------------
# Pause d'un profil (restriction de WhatsApp) et verrou de lancement
# ---------------------------------------------------------------------------


def block_file() -> Path:
    return _paths.OUTPUT_DIR / "account_block.json"


def lock_file() -> Path:
    return _paths.OUTPUT_DIR / ".channels.lock"


def _load_blocks() -> dict[str, Any]:
    with suppress(OSError, ValueError):
        data = json.loads(block_file().read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    return {}


def blocked_until(profile: str, now: datetime) -> datetime | None:
    with suppress(KeyError, TypeError, ValueError, AttributeError):
        until = datetime.fromisoformat(_load_blocks()[profile]["until"])
        return until if until > now else None
    return None


def block_profile(profile: str, message: str, now: datetime) -> None:
    blocks = _load_blocks()
    blocks[profile] = {"until": (now + timedelta(hours=ACCOUNT_BLOCK_HOURS)).isoformat(timespec="seconds"),
                       "since": now.isoformat(timespec="seconds"), "message": message[:500]}
    share._write_json_atomic(block_file(), blocks)


# ---------------------------------------------------------------------------
# Un passage
# ---------------------------------------------------------------------------


class _Pass:
    def __init__(self, args: argparse.Namespace, open_session: SessionFactory, fetch: Callable[..., Any],
                 render: Callable[..., Path], sleep: Callable[[float], None], now: Callable[[], datetime]) -> None:
        self.args, self.open_session, self.fetch, self.render, self.sleep, self.now = args, open_session, fetch, render, sleep, now
        self.reports: list[ChannelReport] = []
        self.failed = False
        self.attempted = False  # une publication déjà tentée dans ce passage : pause avant la suivante
        self.excluded = share.load_excluded_owners(share.EXCLUDED_OWNERS_FILE)

    def run(self, selected: list[CountryChannels]) -> int:
        profiles: dict[str, list[CountryChannels]] = {}
        for item in selected:
            profiles.setdefault(item.profile, []).append(item)
        for profile, group in profiles.items():
            self.run_profile(profile, group)
        return 1 if self.failed else 0

    def _error(self, reports: list[ChannelReport], message: str) -> None:
        self.failed = True
        for report in reports:
            report.error = report.error or message

    def _reports_for(self, item: CountryChannels) -> list[ChannelReport]:
        reports = [ChannelReport(item.country.code, channel.name) for channel in item.channels]
        self.reports += reports
        return reports

    def prepare(self, item: CountryChannels) -> list[ChannelJob]:
        """Offres du pays et sélection par chaîne ; [] (erreur signalée) si l'API ou le suivi est illisible."""
        try:
            offers, announced = self.fetch(self.args.api_url, item.api_name)
        except share.ShareError as exc:
            print(f"[ERREUR] {item.country.code} : API des offres illisible (pays={item.api_name}) : {exc}")
            self._error(self._reports_for(item), "API des offres illisible")
            return []
        offers, foreign = share.offers_for_country(offers, [item.api_name, item.country.name, item.country.label])
        if foreign:
            print(f"[WARN] {item.country.code} : {foreign} offre(s) d'un autre pays écartée(s)")
        path = wa_state.state_path(item.country.code)
        try:
            state = wa_state.load_state(path)
        except wa_state.StateError as exc:
            print(f"[ERREUR] {item.country.code} : {exc}")
            self._error(self._reports_for(item), "suivi illisible")
            return []
        if not self.args.preview and (recovered := wa_state.recover_interrupted(state)):
            print(f"[WARN] {item.country.code} : {recovered} publication(s) interrompue(s) au passage précédent "
                  f"comptée(s) comme publiée(s) (statut « unknown ») : jamais refaites")
            wa_state.save_state(path, state)
        now = self.now()
        jobs = []
        for channel in item.channels:
            entry = wa_state.channel_entry(state, channel)
            today = wa_state.posted_today(entry, now)
            target = wa_select.fill_target(item.min_posts_per_day, item.passes_per_day, today)
            chosen, skipped = wa_select.select_for_channel(offers, entry["posted"], self.excluded, now.date(), now,
                                                           item.max_posts_per_run, item.max_age_days, target)
            filled = skipped.pop("complément", 0)
            report = ChannelReport(item.country.code, channel.name, postponed=skipped["reportée"],
                                   too_old=skipped["trop ancienne"], filled=filled)
            self.reports.append(report)
            minimum = (f" ; minimum {item.min_posts_per_day}/jour : {today} déjà publiée(s) aujourd'hui, "
                       f"{filled} plus ancienne(s) en complément" if item.min_posts_per_day else "")
            print(f"[INFO] {item.country.code} / {channel.name} : {len(chosen)} offre(s) à publier "
                  f"({len(chosen) - filled} nouvelle(s){minimum} ; {len(offers)} offre(s) du pays ; "
                  f"écartées : {dict(+skipped) or 'aucune'})")
            jobs.append(ChannelJob(item, path, state, channel, entry, chosen, report))
        return jobs

    def run_profile(self, profile: str, group: list[CountryChannels]) -> None:
        now = self.now()
        if not self.args.preview and not self.args.retry_blocked and (until := blocked_until(profile, now)):
            print(f"[WARN] Profil {profile} en pause jusqu'au {until:%d/%m/%Y %H:%M} (restriction de WhatsApp) : "
                  f"sauté (--retry-blocked pour passer outre)")
            for item in group:
                self._error(self._reports_for(item), f"profil en pause jusqu'au {until:%d/%m/%Y %H:%M}")
            return
        jobs = [job for item in group for job in self.prepare(item)]
        if self.args.preview:
            for job in jobs:
                self.preview(job)
            return
        todo = [job for job in jobs if job.offers]
        if not todo:
            return
        done: list[ChannelJob] = []
        try:
            with self.open_session(profile, self.args) as publisher:
                for job in todo:
                    self.publish_channel(publisher, job)
                    done.append(job)
        except ProfileStop as exc:
            restricted = isinstance(exc, AccountRestricted)
            if restricted:
                block_profile(profile, str(exc), self.now())
            print(f"[ERREUR] Profil {profile} arrêté : {exc}"
                  f"{f' ; pause de {ACCOUNT_BLOCK_HOURS} h' if restricted else ''} — ses chaînes restantes sont sautées")
            self._error([job.report for job in todo if job not in done], f"profil arrêté : {exc}")

    def preview(self, job: ChannelJob) -> None:
        print(f"\n===== {job.settings.country.code} / {job.channel.name} : {len(job.offers)} publication(s) =====")
        for offer in job.offers:
            try:
                image = "(sans affiche : --no-poster)" if self.args.no_poster else self.render(
                    offer, job.channel.key, job.settings.country.lang, self.args.site_url, self.now().date())
            except visuals.VisualError as exc:
                image = f"(affiche impossible : {exc})"
            print(f"\n--- affiche : {image}\n{wa_select.caption(offer, job.settings.country, self.args.site_url)}")

    def _fail(self, job: ChannelJob, offer: dict[str, Any], status: str, error: str) -> None:
        wa_state.record_failure(job.entry, offer, status, error, self.now())
        wa_state.save_state(job.state_path, job.state)
        job.report.failed += 1
        self.failed = True
        print(f"  [ERREUR] {offer['id']} « {share._clean(offer.get('name'))} » : {error}")

    def publish_channel(self, publisher: Publisher, job: ChannelJob) -> None:
        print(f"\n[INFO] Chaîne {job.channel.name} ({job.settings.country.code}) : {len(job.offers)} publication(s)")
        try:
            publisher.open_channel(job.channel)
        except ChannelUnavailable as exc:
            print(f"[ERREUR] Chaîne {job.channel.name} : {exc} — sautée")
            self._error([job.report], exc.reason)
            return
        streak = timeouts = 0
        for offer in job.offers:
            if streak >= MAX_OFFER_FAILURES:
                print(f"[ERREUR] Chaîne {job.channel.name} : {MAX_OFFER_FAILURES} échecs d'affilée — arrêtée pour ce passage")
                self._error([job.report], f"{MAX_OFFER_FAILURES} échecs d'affilée")
                return
            offer_id = str(offer["id"])
            try:
                image = None if self.args.no_poster else self.render(
                    offer, job.channel.key, job.settings.country.lang, self.args.site_url, self.now().date())
            except visuals.VisualError as exc:
                self._fail(job, offer, "poster_failed", f"affiche impossible : {exc}")
                streak += 1
                continue
            text = wa_select.caption(offer, job.settings.country, self.args.site_url)
            if self.attempted:
                self.sleep(random.uniform(self.args.delay_min, self.args.delay_max))
            self.attempted = True

            def on_publishing(offer: dict[str, Any] = offer) -> None:
                wa_state.mark(job.entry, offer, "publishing", self.now())
                wa_state.save_state(job.state_path, job.state)

            try:
                status = publisher.publish(image, text, on_publishing)
            except ProfileStop:
                raise  # « publishing » reste : « unknown » au passage suivant (jamais doublée)
            except PostFailed as exc:
                # l'éditeur a constaté qu'aucun message n'est parti : l'offre redevient publiable
                if job.entry["posted"].get(offer_id, {}).get("status") == "publishing":
                    del job.entry["posted"][offer_id]
                self._fail(job, offer, exc.reason, str(exc))
                streak, timeouts = streak + 1, 0
                continue
            except Exception as exc:  # Chrome figé, erreur inattendue : jamais d'arrêt des autres offres
                timeouts = timeouts + 1 if isinstance(exc, fb.CdpTimeout) else 0
                if job.entry["posted"].get(offer_id, {}).get("status") == "publishing":
                    wa_state.mark(job.entry, offer, "unknown", self.now())  # clic peut-être fait : jamais refaite
                self._fail(job, offer, "cdp_timeout" if isinstance(exc, fb.CdpTimeout) else "error",
                           f"{type(exc).__name__} : {exc}")
                streak += 1
                if timeouts >= MAX_CDP_TIMEOUTS:
                    raise ProfileStop(f"Chrome ne répond plus ({MAX_CDP_TIMEOUTS} fois de suite)") from exc
                continue
            finally:
                if image is not None and not wa_poster.delete_poster(image):
                    print(f"  [WARN] Affiche {image.name} encore utilisée : supprimée au premier passage du lendemain")
            wa_state.mark(job.entry, offer, status, self.now())
            wa_state.save_state(job.state_path, job.state)
            job.report.posted += 1
            streak = timeouts = 0
            print(f"  [OK] {offer_id} « {share._clean(offer.get('name'))} » : {status}")
        if streak >= MAX_OFFER_FAILURES:
            self._error([job.report], f"{MAX_OFFER_FAILURES} échecs d'affilée")


def run(selected: list[CountryChannels], args: argparse.Namespace, open_session: SessionFactory,
        fetch: Callable[..., Any] = share.fetch_offers, render: Callable[..., Path] = wa_poster.render_offer_poster,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = _now) -> tuple[int, list[ChannelReport]]:
    """Un passage sur les pays choisis ; (code de sortie, bilan par chaîne)."""
    if not args.preview and (removed := wa_web.remove_old_diagnostics(now())):
        print(f"[INFO] {removed} capture(s) d'échec de plus de {wa_web.DEBUG_KEEP_DAYS} jours supprimée(s) (debug/)")
    current = _Pass(args, open_session, fetch, render, sleep, now)
    code = current.run(selected)
    return code, current.reports


# ---------------------------------------------------------------------------
# Ligne de commande
# ---------------------------------------------------------------------------


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Offres WipWork -> chaînes WhatsApp de chaque pays (une publication par offre)")
    parser.add_argument("--login", action="store_true", help="connecter le compte WhatsApp (QR code, fenêtre visible), puis quitter")
    parser.add_argument("--preview", action="store_true", help="offres, légendes et affiches par chaîne ; rien publié ni marqué")
    parser.add_argument("--country", help="un seul pays (code, nom ou ISO3)")
    parser.add_argument("--countries", help="plusieurs pays : madagascar,cameroun")
    parser.add_argument("--max-posts", type=int, help="publications au plus par chaîne et par passage (défaut : channels.json, 20)")
    parser.add_argument("--max-age-days", type=int, help="offres créées depuis au plus N jours (défaut : channels.json, 2 ; 0 = sans limite)")
    parser.add_argument("--min-posts-per-day", type=int,
                        help="minimum de publications par chaîne et par jour, complété par des offres plus anciennes "
                             "(défaut : channels.json, 30 ; 0 = seulement les nouvelles offres)")
    parser.add_argument("--assisted", action="store_true", help="fenêtre visible, ENTRÉE avant chaque envoi")
    parser.add_argument("--visible", action="store_true", help="automatique, fenêtre Chrome visible")
    parser.add_argument("--no-poster", action="store_true",
                        help="texte seul (légende et lien), sans affiche ; l'offre compte comme publiée")
    parser.add_argument("--retry-blocked", action="store_true", help=f"ignore la pause de {ACCOUNT_BLOCK_HOURS} h d'un profil")
    parser.add_argument("--delay-min", type=float, default=DEFAULT_DELAY_MIN, help=f"pause minimale entre deux publications, s (défaut {DEFAULT_DELAY_MIN})")
    parser.add_argument("--delay-max", type=float, default=DEFAULT_DELAY_MAX, help=f"pause maximale entre deux publications, s (défaut {DEFAULT_DELAY_MAX})")
    parser.add_argument("--settings-file", default=str(SETTINGS_FILE), help="réglages des chaînes (défaut whatsapp_script/channels.json)")
    parser.add_argument("--api-url", default=os.getenv("WIPWORK_OFFERS_API_URL", share.DEFAULT_OFFERS_API))
    parser.add_argument("--site-url", default=os.getenv("WIPWORK_SITE_URL", share.DEFAULT_SITE_URL))
    args = parser.parse_args(argv)
    if args.delay_min < 0 or args.delay_max < args.delay_min:
        parser.error("--delay-min doit être positif et inférieur ou égal à --delay-max")
    return args


def _select_countries(selected: list[CountryChannels], args: argparse.Namespace) -> list[CountryChannels]:
    if not (args.country or args.countries):
        return selected
    wanted = [find_country(args.country)] if args.country else []
    wanted += parse_countries(args.countries) if args.countries else []
    codes = {country.code for country in wanted}
    for country in wanted:
        if country.code not in {item.country.code for item in selected}:
            print(f"[WARN] Aucune chaîne configurée pour {country.code} dans channels.json")
    return [item for item in selected if item.country.code in codes]


def print_summary(reports: list[ChannelReport]) -> None:
    for r in reports:
        print(f"[RÉCAP] {r.country} / {r.channel} : {r.posted} publiée(s) (dont {r.filled} plus ancienne(s) prévue(s) "
              f"en complément), {r.failed} échec(s), {r.postponed} reportée(s), {r.too_old} trop ancienne(s) non "
              f"publiée(s){f' — {r.error}' if r.error else ''}")


def _no_session(profile: str, args: argparse.Namespace) -> AbstractContextManager[Publisher]:
    raise ProfileStop("aperçu : aucune session WhatsApp n'est ouverte")


@contextmanager
def real_session(profile: str, args: argparse.Namespace) -> Iterator[Publisher]:
    """Chrome sur le profil (sans fenêtre, sauf --visible / --assisted), session vérifiée, publication par WhatsApp Web."""
    with wa_web.whatsapp_session(profile, headless=not (args.visible or args.assisted)) as sb:
        wa_web.ensure_logged_in(sb)
        yield wa_web.WaPublisher(sb, assisted=args.assisted)


def main(argv: list[str] | None = None, open_session: SessionFactory | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        with suppress(Exception):
            stream.reconfigure(errors="replace")  # emojis des légendes sur une console cp1252
    args = parse_args(argv)
    try:
        selected, errors = load_settings(Path(args.settings_file), args.max_posts, args.max_age_days,
                                         args.min_posts_per_day)
        selected = _select_countries(selected, args)
    except (SettingsError, ValueError) as exc:
        print(f"[ERREUR] {exc}")
        return 1
    for error in errors:
        print(f"[ERREUR] {error}")
    if not selected:
        print("[INFO] Aucune chaîne WhatsApp à servir (whatsapp_script/channels.json)")
        return 1 if errors else 0
    if args.login:
        profiles = list(dict.fromkeys(item.profile for item in selected))
        results = []
        for profile in profiles:
            try:
                results.append(wa_web.login(profile))
            except ProfileStop as exc:
                print(f"[ERREUR] {exc}")
                results.append(False)
        return 0 if all(results) and not errors else 1
    if args.preview:
        code, reports = run(selected, args, open_session or _no_session)
        print_summary(reports)
        return max(code, 1 if errors else 0)
    try:
        with fb.run_lock(lock_file()):
            code, reports = run(selected, args, open_session or real_session)
    except fb.RunAlreadyActive:
        print(f"[ERREUR] Un passage est déjà en cours ({lock_file().name}) : celui-ci s'arrête")
        return 1
    except KeyboardInterrupt:
        print("\n[INFO] Interrompu (Ctrl+C) : suivi déjà enregistré conservé")
        return 130
    print_summary(reports)
    return max(code, 1 if errors else 0)


if __name__ == "__main__":
    sys.exit(main())
