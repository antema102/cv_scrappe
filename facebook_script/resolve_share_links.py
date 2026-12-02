"""
Résout les liens « facebook.com/share/g/<code>/ » des fichiers pays/<code>/share_groups.txt et groups.txt en
« https://www.facebook.com/groups/<id>/ » (le seul format que les scripts lisent), puis enregistre le compte
comme MEMBRE de ces groupes dans share_membership.json (déclaration de l'utilisateur : aucune vérification).

Chrome s'ouvre sur le profil du compte (connecté d'avance), ouvre chaque lien et lit l'adresse où Facebook redirige.
Aucun clic ; une ligne non résolue reste inchangée.

    python facebook_script/resolve_share_links.py --preview                      # ne modifie rien
    python facebook_script/resolve_share_links.py                                # les 3 pays ci-dessous
    python facebook_script/resolve_share_links.py --only algerie --visible
"""

from __future__ import annotations

import argparse
import random
import re
from datetime import datetime
from pathlib import Path

import account_pool
import post_groups as pg
import scraper as fb
import share
from countries import COUNTRIES, list_file

# pays -> profil du compte qui est membre de ses groupes
ACCOUNTS = {
    "cote_ivoire": "my_custom_profile_facebook_share_14",
    "burkina": "my_custom_profile_facebook_share_15",
    "algerie": "my_custom_profile_facebook_share_16",
    "ethiopia": "my_custom_profile_facebook_share_17",
}
SHARE_RE = re.compile(r"facebook\.com/share/g/[^/?#\s]+", re.I)
ROOT = Path(__file__).resolve().parent.parent


def _files(code: str) -> list[Path]:
    return [list_file(COUNTRIES[code], "share_groups"), list_file(COUNTRIES[code], "groups")]


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8-sig").splitlines() if path.exists() else []


def _resolve(sb, url: str) -> str:
    """Id ou nom du groupe lu dans l'adresse finale, "" si la redirection n'a pas abouti."""
    sb.goto(url)
    sb.sleep(8 + random.uniform(0, 3))
    for _ in range(5):
        state = fb._page_state(sb)
        if fb._is_auth_wall(state):
            raise pg.StopRun("page de connexion : reconnectez le compte avec --login --account <profil>")
        target = fb.parse_group_url(state.get("url", ""))
        if target:
            return target.group_id
        sb.sleep(2)
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", action="append", choices=sorted(ACCOUNTS), help="un pays seulement (répétable)")
    parser.add_argument("--preview", action="store_true", help="liste les liens à résoudre, sans Chrome ni écriture")
    parser.add_argument("--visible", action="store_true", help="fenêtre Chrome visible (défaut : sans fenêtre)")
    parser.add_argument("--delay-min", type=float, default=6)
    parser.add_argument("--delay-max", type=float, default=12)
    args = parser.parse_args()

    status = 0
    for code in args.only or list(ACCOUNTS):
        profile = ACCOUNTS[code]
        links = []
        for path in _files(code):
            links += [SHARE_RE.search(ln).group(0) for ln in _lines(path) if SHARE_RE.search(ln)]
        links = list(dict.fromkeys(links))
        print(f"\n[{code}] {len(links)} lien(s) à résoudre, compte {profile}")
        if args.preview or not links:
            continue
        resolved: dict[str, str] = {}
        try:
            with pg.profile_session(ROOT / profile, not args.visible) as sb:
                if not fb.is_logged_in(sb):
                    print(f"[STOP] {profile} non connecté : python facebook_script/post_groups.py --login --account {profile}")
                    status = 1
                    continue
                pg.check_account_identity(profile, sb)
                for index, link in enumerate(links, 1):
                    if index > 1:
                        sb.sleep(random.uniform(args.delay_min, args.delay_max))
                    group_id = _resolve(sb, f"https://www.{link}/")
                    print(f"  [{index}/{len(links)}] {link} -> {group_id or 'NON RÉSOLU'}")
                    if group_id:
                        resolved[link] = group_id
        except pg.StopRun as exc:
            print(f"[STOP] {exc}")
            status = 1
        if not resolved:
            continue
        # Réécriture des deux fichiers : lien de partage -> adresse du groupe (sans doublon)
        for path in _files(code):
            out, seen = [], set()
            for line in _lines(path):
                match = SHARE_RE.search(line)
                new = f"https://www.facebook.com/groups/{resolved[match.group(0)]}/" if match and \
                    match.group(0) in {k.split('//www.')[-1] for k in resolved} | set(resolved) else line
                key = new.strip()
                if key and not key.startswith("#"):
                    if key in seen:
                        continue
                    seen.add(key)
                out.append(new)
            path.write_text("\n".join(out) + "\n", encoding="utf-8")
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        entries = {account_pool.group_key(code, gid): {
            "status": account_pool.MEMBER, "detail": "declared_by_user",
            "url": f"https://www.facebook.com/groups/{gid}/", "checked_at": now}
            for gid in resolved.values()}
        pg.save_membership(profile, entries)
        print(f"[OK] {code} : {len(resolved)} groupe(s) réécrits, {profile} enregistré membre")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
