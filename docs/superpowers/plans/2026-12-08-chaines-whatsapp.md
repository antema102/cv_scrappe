# Chaînes WhatsApp — plan d'implémentation

> **Pour les agents :** sous-skill OBLIGATOIRE : superpowers:subagent-driven-development (recommandé) ou
> superpowers:executing-plans pour exécuter ce plan tâche par tâche. Les étapes utilisent des cases (`- [ ]`).

**But :** publier toutes les 8 h, dans la ou les chaînes WhatsApp de chaque pays, les nouvelles offres WipWork
du pays, une publication par offre avec son affiche, sans toucher au partage Facebook.

**Architecture :** nouveau dossier `whatsapp_script/`. Le point d'entrée `channels.py` orchestre des petits
modules `wa_*.py` (réglages, suivi, sélection et légende, affiche, WhatsApp Web). Il réutilise en lecture
`share`, `visuals`, `countries` et `scraper` de `facebook_script/`. La publication pilote WhatsApp Web dans
Chrome (SeleniumBase, mode CDP). L'orchestration reçoit la session WhatsApp par injection : elle est testée
avec un faux éditeur, sans Chrome.

**Technique :** Python 3.14, `unittest`, SeleniumBase 4.54 (mode CDP, `mycdp`), Chrome headless pour les
affiches, PM2.

**Spec :** `docs/superpowers/specs/2026-12-04-chaines-whatsapp-design.md` (validée le 08/12/2026).

## Contraintes globales

- **Aucun fichier de `facebook_script/` n'est modifié**, ni les apps PM2 `daily-scraper` / `fb-share-groups`.
- Les imports de `facebook_script/` passent par `whatsapp_script/_paths.py`, importé en premier dans chaque
  module. Il ajoute `facebook_script/` en **fin** de `sys.path`.
- Sorties sous `downloaded_files/whatsapp_share/`. Le chemin est **toujours lu à l'appel**
  (`_paths.OUTPUT_DIR`, jamais `from _paths import OUTPUT_DIR`), pour que les tests le redirigent avec
  `mock.patch.object(_paths, "OUTPUT_DIR", tmp)`.
- Profil par défaut `my_custom_profile_whatsapp` (racine du projet). Tout profil qui commence par
  `my_custom_profile_facebook` est refusé.
- Valeurs par défaut : `max_posts_per_run` 20, `max_age_days` 2, pause entre publications 60 à 120 s,
  pause du compte 24 h, 3 échecs d'offre d'affilée = chaîne arrêtée, `history` limité à 300, affiches
  gardées 3 jours, confirmation d'envoi attendue 60 s.
- Code, commentaires et journaux en français ; lignes `[INFO]`, `[WARN]`, `[ERREUR]`, `[DIAG]`, `[RÉCAP]`
  comme le reste du projet.
- Chaque commande Chrome passe par `scraper._cdp_send` / `scraper._run_js` (délai `CDP_TIMEOUT`). Clics et
  touches par CDP `Input.dispatch*`.
- Tests : `python -m unittest discover -s whatsapp_script -p "test_*.py" -v`.
- Branche `feature/chaines-whatsapp`, un commit par tâche, avec les lignes d'attribution du projet.

## Points de vigilance

Cinq cas que la spec implique sans les nommer. Chacun a son test dans la tâche indiquée.

1. **Un intitulé ou un nom d'entreprise contient un retour à la ligne** (imports de l'API). Dans WhatsApp,
   Entrée envoie le message : la légende doit garder ses 5 lignes fixes, champs mis sur une seule ligne.
   → Tâche 3 `test_caption_flattens_newlines`.
2. **`createdAt` en UTC (`…Z`) comparé à une heure locale sans fuseau** : un `TypeError` ferait planter tout
   le passage. → Tâche 3 `test_offer_age_days_aware_and_naive`.
3. **Fichier de suivi abîmé** (édition à la main, disque plein) : il ne faut jamais l'écraser, sinon toutes
   les offres repartent. → Tâche 2 `test_corrupt_file_raises_and_is_not_rewritten`.
4. **Nom de chaîne écrit avec un drapeau, d'autres accents ou une autre casse** dans WhatsApp que dans
   `channels.json`. → Tâche 7 `test_open_channel_matches_folded_title_with_emoji`.
5. **Lien d'invitation mal copié** (pas `whatsapp.com/channel/…`) : la clé de suivi doit revenir au nom, pas
   planter ni rester vide. → Tâche 1 `test_malformed_link_key_falls_back_to_name`.

---

### Tâche 1 : squelette et réglages

**Fichiers :**
- Créer : `whatsapp_script/_paths.py`, `whatsapp_script/wa_settings.py`, `whatsapp_script/channels.json`
- Test : `whatsapp_script/test_wa_settings.py`

**Interfaces :**
- Produit :
  - `_paths.PROJECT_ROOT: Path`, `_paths.SCRIPT_DIR: Path`, `_paths.FB_DIR: Path`,
    `_paths.OUTPUT_DIR: Path` (= `PROJECT_ROOT / "downloaded_files" / "whatsapp_share"`).
  - `wa_settings.SettingsError(Exception)`.
  - `@dataclass(frozen=True) Channel(name: str, link: str)` avec la propriété `key: str` : code du lien
    `whatsapp.com/channel/<code>` (regex `whatsapp\.com/channel/([A-Za-z0-9]+)`), sinon `share._fold(name)`.
  - `@dataclass(frozen=True) CountryChannels(country: CountryProfile, channels: tuple[Channel, ...],
    profile: str, api_name: str, max_posts_per_run: int, max_age_days: int)`.
  - `wa_settings.load_settings(path: Path, max_posts: int | None = None, max_age_days: int | None = None)
    -> tuple[list[CountryChannels], list[str]]` : pays actifs dans l'ordre du fichier, puis messages
    d'erreur non bloquants (chaînes en double).
  - Constantes `DEFAULT_PROFILE = "my_custom_profile_whatsapp"`, `DEFAULT_MAX_POSTS = 20`,
    `DEFAULT_MAX_AGE_DAYS = 2`, `SETTINGS_FILE = _paths.SCRIPT_DIR / "channels.json"`.

- [ ] **Étape 1 : créer la branche**

Run : `git checkout -b feature/chaines-whatsapp`
Attendu : `Switched to a new branch 'feature/chaines-whatsapp'`

- [ ] **Étape 2 : écrire les tests qui échouent** (`test_wa_settings.py`, un `write(tmp, data)` qui écrit le
  JSON dans un dossier temporaire)

```python
MG = {"name": "WipWork Madagascar", "link": "https://whatsapp.com/channel/0029VaABC"}

def test_defaults_applied(self):
    settings, errors = load_settings(write(self.tmp, {"countries": {"madagascar": {"channels": [MG]}}}))
    s = settings[0]
    assert (s.country.code, s.profile, s.max_posts_per_run, s.max_age_days) == ("madagascar", "my_custom_profile_whatsapp", 20, 2)
    assert s.api_name == s.country.offers_api_name and s.channels[0].key == "0029VaABC" and errors == []

def test_country_value_overrides_defaults(self):   # defaults max_posts_per_run 20, cameroun 10 -> 10
def test_cli_overrides_file(self):                 # load_settings(p, max_posts=3, max_age_days=0) -> 3 et 0
def test_country_alias_accepted(self):             # clé "MDG" -> country.code == "madagascar"
def test_unknown_country_raises(self):             # clé "atlantide" -> SettingsError
def test_facebook_profile_refused(self):           # profile "my_custom_profile_facebook_share" -> SettingsError
def test_channel_without_name_raises(self):        # {"link": "..."} -> SettingsError
def test_country_without_channels_is_inactive(self):  # {"cameroun": {"channels": []}} -> absent du résultat
def test_unreadable_file_raises(self):             # "{" et fichier absent -> SettingsError

def test_same_channel_in_two_countries_dropped_from_both(self):
    other = {"name": "Autre", "link": "https://whatsapp.com/channel/0029VaXYZ"}
    settings, errors = load_settings(write(self.tmp, {"countries": {
        "madagascar": {"channels": [MG, other]}, "cameroun": {"channels": [MG]}}}))
    assert [(s.country.code, [c.key for c in s.channels]) for s in settings] == [("madagascar", ["0029VaXYZ"])]
    assert len(errors) == 1 and "0029VaABC" in errors[0]

def test_malformed_link_key_falls_back_to_name(self):   # point de vigilance 5
    assert Channel("WipWork Madagascar", "https://example.com/x").key == "wipwork madagascar"
    assert Channel("WipWork Madagascar", "").key == "wipwork madagascar"
```

- [ ] **Étape 3 : vérifier qu'ils échouent**

Run : `python -m unittest discover -s whatsapp_script -p "test_wa_settings.py" -v`
Attendu : ERREUR `ModuleNotFoundError: No module named 'wa_settings'`

- [ ] **Étape 4 : écrire `_paths.py` et `wa_settings.py`**

Clés de pays via `countries.find_country` (`ValueError` → `SettingsError`). Le pays est rangé sous
`country.code`. Ordre de priorité : ligne de commande, puis pays, puis `defaults`, puis constantes. JSON
illisible ou fichier absent → `SettingsError`, et le fichier n'est jamais réécrit.

- [ ] **Étape 5 : écrire `channels.json`**

Ce fichier contient un `_aide` (liste de lignes : clé de pays, `name` exact, `link` facultatif, `profile`,
`max_posts_per_run`, `max_age_days`, `api_name`, connexion par `--login`), des `defaults` vides et
`"countries": {}`. Les vraies chaînes seront ajoutées à la tâche 8.

- [ ] **Étape 6 : vérifier que les tests passent**

Run : même commande qu'à l'étape 3. Attendu : `OK` (11 tests).

- [ ] **Étape 7 : commit**

```bash
git add whatsapp_script/_paths.py whatsapp_script/wa_settings.py whatsapp_script/channels.json whatsapp_script/test_wa_settings.py
git commit -m "whatsapp_script : réglages des chaînes WhatsApp par pays"
```

### Tâche 2 : suivi des publications par chaîne

**Fichiers :**
- Créer : `whatsapp_script/wa_state.py`
- Test : `whatsapp_script/test_wa_state.py`

**Interfaces :**
- Consomme : `wa_settings.Channel` (`name`, `link`, `key`).
- Produit :
  - `StateError(Exception)`, `POSTED_STATUSES = ("posted", "unknown", "publishing")`, `HISTORY_MAX = 300`.
  - `state_path(country_code: str) -> Path` : `_paths.OUTPUT_DIR / f"channel_posts_{code}.json"`.
  - `load_state(path: Path) -> dict` : `{}` si le fichier est absent, `StateError` s'il est illisible.
  - `save_state(path: Path, state: dict) -> None` : écrit avec `share._write_json_atomic`.
  - `channel_entry(state: dict, channel: Channel) -> dict` : `setdefault(channel.key, {"name", "link",
    "last_post_at": None, "posted": {}, "history": []})`, puis met à jour `name` et `link`.
  - `mark(entry: dict, offer: dict, status: str, now: datetime) -> None` : `status` doit être dans
    `POSTED_STATUSES`. Écrit `posted[offer["id"]] = {"key": share.offer_key(offer), "title", "status",
    "at"}`. Ajoute à `history` sauf pour `publishing`. `last_post_at` vaut `now` pour `posted` et `unknown`.
  - `record_failure(entry: dict, offer: dict, status: str, error: str, now: datetime) -> None` : écrit dans
    `history` seulement.
  - `recover_interrupted(state: dict) -> int` : passe chaque `publishing` à `unknown` et renvoie le nombre
    d'entrées changées.
  - Les horodatages sont écrits avec `now.isoformat(timespec="seconds")`.

- [ ] **Étape 1 : écrire les tests qui échouent**

```python
def test_missing_file_is_empty(self):                       # load_state(tmp / "x.json") == {}
def test_corrupt_file_raises_and_is_not_rewritten(self):   # point de vigilance 3
    path.write_text("{oops", encoding="utf-8")
    with self.assertRaises(StateError): load_state(path)
    assert path.read_text(encoding="utf-8") == "{oops"
def test_mark_posted_enters_posted_and_history(self):
    mark(entry, OFFER, "posted", NOW)
    assert entry["posted"]["o1"] == {"key": share.offer_key(OFFER), "title": "Poste 1", "status": "posted", "at": "2026-12-08T12:00:00"}
    assert entry["history"][-1]["status"] == "posted" and entry["last_post_at"] == "2026-12-08T12:00:00"
def test_publishing_not_in_history(self):                  # mark(..., "publishing") -> history vide
def test_failure_not_in_posted(self):
    record_failure(entry, OFFER, "failed", "boom", NOW)
    assert "o1" not in entry["posted"]
    assert entry["history"][-1] == {"at": "2026-12-08T12:00:00", "offer_id": "o1", "status": "failed", "error": "boom"}
def test_history_bounded(self):                            # 310 échecs -> len == 300, dernier gardé
def test_recover_interrupted(self):                        # publishing -> unknown, renvoie 1
def test_save_roundtrip(self):                             # save_state puis load_state == état
def test_channel_entry_updates_name_keeps_posted(self):   # même lien, nouveau nom -> name mis à jour, posted gardé
```

- [ ] **Étape 2 : vérifier qu'ils échouent**

Run : `python -m unittest discover -s whatsapp_script -p "test_wa_state.py" -v` — Attendu : ERREUR
`No module named 'wa_state'`

- [ ] **Étape 3 : écrire `wa_state.py`**

- [ ] **Étape 4 : vérifier que les tests passent** — même commande, Attendu : `OK` (9 tests)

- [ ] **Étape 5 : commit** — `git commit -m "whatsapp_script : suivi des offres publiées par chaîne"`

### Tâche 3 : sélection des offres et légende

**Fichiers :**
- Créer : `whatsapp_script/wa_select.py`
- Test : `whatsapp_script/test_wa_select.py`

**Interfaces :**
- Consomme : `share.select_offers`, `share.offer_key`, `share.offer_url`, `share.owner_name`,
  `share._location`, `share._shown`, `share.deadline`, `share.hashtags`, `CountryProfile`.
- Produit :
  - `offer_age_days(offer: dict, now: datetime) -> int | None` : `createdAt` en UTC. Un `now` sans fuseau
    est traité comme UTC. Renvoie `None` si la date est illisible.
  - `select_for_channel(offers: list[dict], posted: dict, excluded_owners: set[str], today: date,
    now: datetime, max_posts: int, max_age_days: int) -> tuple[list[dict], Counter[str]]`. Le premier
    élément est la liste **dans l'ordre de publication**. Le compteur reprend les raisons de
    `share.select_offers` (`min_days_left=1`, `include_prepared=False`), plus `"trop ancienne"`,
    `"date illisible"` (seulement si `max_age_days > 0`) et `"reportée"` (au-delà du plafond).
  - `caption(offer: dict, country: CountryProfile, site_url: str) -> str`.
  - `TEXTS = {"fr": {"urgent": "URGENT", "until": "jusqu'au"}, "en": {"urgent": "URGENT", "until": "until"},
    "pt": {"urgent": "URGENTE", "until": "até"}}`.

Format de la légende (copie fixée par la spec ; chaque partie absente est omise, et une ligne vide aussi).
Chaque champ est d'abord mis sur une seule ligne (`" ".join(str(v).split())`) :

```
[🚨 {urgent} — ]📢 {intitulé}
🏢 {entreprise} — 📍 {lieu}
📄 {contrat} · ⏳ {until} {JJ/MM/AAAA}
👉 {share.offer_url(offer, site_url)}
{share.hashtags(country.label, [offer], country.lang)}
```

Le contrat vient de `share._shown(offer, "contrat")` (« CDI » est masqué), le lieu de `share._location(offer)`.

- [ ] **Étape 1 : écrire les tests qui échouent** (`NOW = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)`,
  `offer(i, **kw)` construit une offre active, publique, approuvée : `id` « o{i} », `name` « Poste {i} »,
  `slug`, entreprise « Société {i} », lieu « Antananarivo », contrat « CDD », `createdAt` à
  `2026-12-08T08:00:00.000Z`, `expiresAt` en 2027 ; `kw` remplace un champ)

```python
def test_age_window(self):                     # créées il y a 1 j et 3 j, max_age_days 2 -> la 1re ; skipped["trop ancienne"] == 1
def test_age_zero_disables_window(self):
def test_cap_keeps_newest_and_publishes_oldest_first(self):
    offers = [offer(i, createdAt=f"2026-12-08T0{i}:00:00.000Z") for i in range(1, 6)]
    kept, skipped = select_for_channel(offers, {}, set(), TODAY, NOW, 3, 2)
    assert [o["id"] for o in kept] == ["o3", "o4", "o5"] and skipped["reportée"] == 2
def test_already_posted_by_id_and_by_key(self):    # o2 = o1 republiée (même entreprise/intitulé/lieu, autre id) -> aucune des deux
def test_unreadable_created_at_skipped_when_window_active(self):  # "" -> skipped["date illisible"] == 1 ; gardée si max_age_days 0
def test_offer_age_days_aware_and_naive(self):    # point de vigilance 2
    assert offer_age_days(offer(1), NOW) == 0 and offer_age_days(offer(1), NOW.replace(tzinfo=None)) == 0
def test_caption_fr_full(self):
    o = offer(1, name="DRIVER MENTOR (H/F)", slug="driver-mentor-h-f-mamx8a38zu65", urgent=True,
              proprietaire={"name": "IOSTC"}, lieu="Borosy à Talatamaty", contrat="CDD",
              expiresAt="2027-01-03T01:01:44.396Z", type="Transport")
    assert caption(o, find_country("madagascar"), "https://www.wipwork.com") == (
        "🚨 URGENT — 📢 DRIVER MENTOR (H/F)\n🏢 IOSTC — 📍 Borosy à Talatamaty\n📄 CDD · ⏳ jusqu'au 03/01/2027\n"
        "👉 https://www.wipwork.com/jobs/driver-mentor-h-f-mamx8a38zu65\n#emploi #recrutement #Madagascar #Transport")
def test_caption_omits_missing_fields(self):   # sans entreprise/lieu, contrat "CDI", sans expiresAt -> 3 lignes : intitulé, lien, hashtags
def test_caption_en_pt(self):                  # pays lang "en" -> "until", "#jobs" ; lang "pt" -> "até", "#emprego"
def test_caption_flattens_newlines(self):      # point de vigilance 1 : name "Poste\nCaissier" -> 1re ligne "📢 Poste Caissier", 5 lignes au total
```

- [ ] **Étape 2 : vérifier qu'ils échouent** — `python -m unittest discover -s whatsapp_script -p "test_wa_select.py" -v`

- [ ] **Étape 3 : écrire `wa_select.py`**

Ordre : `share.select_offers` → fenêtre d'âge → les `max_posts` premières (les plus récentes) →
`reversed(...)`. Les offres qui restent comptent comme `"reportée"`.

- [ ] **Étape 4 : vérifier que les tests passent** — Attendu : `OK` (10 tests)

- [ ] **Étape 5 : commit** — `git commit -m "whatsapp_script : sélection des offres par chaîne et légende"`

### Tâche 4 : affiche d'une offre

**Fichiers :**
- Créer : `whatsapp_script/wa_poster.py`
- Test : `whatsapp_script/test_wa_poster.py`

**Interfaces :**
- Consomme : `visuals.find_chrome`, `visuals._render`, `visuals.LOGO_FILE`, `visuals.WIDTH`,
  `visuals.HEIGHT`, `visuals.VisualError`, `share.missions_and_profile`, `share._shown`, `share.deadline`,
  `share.MAX_EXPERIENCE_CHARS`.
- Produit :
  - `POSTER_KEEP_DAYS = 3`, `posters_dir() -> Path` (`_paths.OUTPUT_DIR / "posters"`).
  - `TEXTS = {"fr": {"title": "OFFRE D'EMPLOI", "urgent": "URGENT", "until": "Valable jusqu'au {date}",
    "cta": "Postulez sur"}, "en": {"title": "JOB OFFER", "urgent": "URGENT", "until": "Valid until {date}",
    "cta": "Apply on"}, "pt": {"title": "OFERTA DE EMPREGO", "urgent": "URGENTE",
    "until": "Válida até {date}", "cta": "Candidate-se em"}}`.
  - `poster_html(offer: dict, lang: str, site_url: str) -> str` : 1080x1350, couleurs de
    `visuals.POSTER_TEMPLATE` (`#0a1a6e`, `#f06000`, `#20a0f0`), intitulé limité à 3 lignes
    (`-webkit-line-clamp: 3`), missions en `<li class="mission">`, tout le texte échappé (`html.escape`).
  - `poster_path(channel_key: str, offer_id: str, today: date) -> Path` :
    `posters_dir() / today.isoformat() / f"{slug(channel_key)}_{offer_id}.png"`, où
    `slug = re.sub(r"[^\w-]+", "_", key).strip("_")[:60]`.
  - `remove_old_posters(today: date) -> None` : supprime les dossiers datés de plus de 3 jours.
  - `render_offer_poster(offer: dict, channel_key: str, lang: str, site_url: str, today: date) -> Path` :
    lève `visuals.VisualError` en cas d'échec.

- [ ] **Étape 1 : écrire les tests qui échouent**

```python
def test_html_contains_fields_escaped(self):   # name "R&D <Lead>" -> "R&amp;D &lt;Lead&gt;" ; entreprise, lieu, "Valable jusqu'au 03/01/2027", "Postulez sur", "wipwork.com"
def test_html_urgent_badge(self):              # urgent -> "URGENT" présent ; sinon absent
def test_html_lang_en(self):                   # "JOB OFFER", "Valid until"
def test_html_at_most_4_missions(self):        # taches avec 6 puces -> html.count('class="mission"') == 4
def test_poster_path_sanitized(self):          # poster_path("wipwork emploi/mada", "abc", TODAY).name == "wipwork_emploi_mada_abc.png", dossier "2026-12-08"
def test_old_poster_dirs_removed(self):        # dossiers 2026-12-01 et 2026-12-07, remove_old_posters(TODAY) -> 1er supprimé, 2e gardé
@skipUnless(chrome_available(), "Chrome absent")
def test_render_offer_poster_creates_png(self):   # fichier présent, commence par b"\x89PNG"
```

- [ ] **Étape 2 : vérifier qu'ils échouent** — `python -m unittest discover -s whatsapp_script -p "test_wa_poster.py" -v`

- [ ] **Étape 3 : écrire `wa_poster.py`**

`render_offer_poster` : `remove_old_posters`, écrit le HTML à côté du PNG, appelle
`visuals._render(visuals.find_chrome(), html_path, png_path)`, puis supprime le HTML.

- [ ] **Étape 4 : vérifier que les tests passent** — Attendu : `OK` (7 tests, ou 6 + 1 sauté sans Chrome)

- [ ] **Étape 5 : regarder une affiche** — générer celle de `test_caption_fr_full` et l'ouvrir. Vérifier
  qu'aucun texte ne déborde et que le logo est visible.

- [ ] **Étape 6 : commit** — `git commit -m "whatsapp_script : affiche d'une offre"`

### Tâche 5 : orchestration, erreurs et ligne de commande (sans Chrome)

**Fichiers :**
- Créer : `whatsapp_script/wa_errors.py`, `whatsapp_script/channels.py`
- Test : `whatsapp_script/test_channels.py`

**Interfaces :**
- Consomme : tâches 1 à 4, `share.fetch_offers`, `share.offers_for_country`, `share.load_excluded_owners`,
  `share.EXCLUDED_OWNERS_FILE`, `share.ShareError`, `scraper.run_lock`, `scraper.RunAlreadyActive`,
  `scraper.CdpTimeout`, `countries.parse_countries`.
- Produit :
  - `wa_errors.ProfileStop(Exception)` (portée profil), `wa_errors.AccountRestricted(ProfileStop)`,
    `wa_errors.ChannelUnavailable(Exception)` avec `.reason` (`"channel_not_found"` | `"not_admin"`),
    `wa_errors.PostFailed(Exception)` avec `.reason` (`"attach_failed"`, `"caption_failed"`,
    `"send_failed"`…).
  - Protocole `Publisher` : `open_channel(channel: Channel) -> None` ;
    `publish(image: Path, caption: str, on_publishing: Callable[[], None]) -> str` (`"posted"` ou
    `"unknown"`).
  - `SessionFactory = Callable[[str, argparse.Namespace], ContextManager[Publisher]]` (profil, options).
  - `@dataclass ChannelReport(country: str, channel: str, posted: int = 0, failed: int = 0,
    postponed: int = 0, too_old: int = 0, error: str = "")`.
  - `run(selected: list[CountryChannels], args: argparse.Namespace, open_session: SessionFactory,
    fetch=share.fetch_offers, render=wa_poster.render_offer_poster, sleep=time.sleep,
    now=lambda: datetime.now().astimezone()) -> tuple[int, list[ChannelReport]]` (code de sortie, bilan).
  - `ACCOUNT_BLOCK_HOURS = 24`, `block_file() -> Path` (`_paths.OUTPUT_DIR / "account_block.json"`),
    `blocked_until(profile: str, now: datetime) -> datetime | None`,
    `block_profile(profile: str, message: str, now: datetime) -> None`.
  - `lock_file() -> Path` (`_paths.OUTPUT_DIR / ".channels.lock"`).
  - `parse_args(argv: list[str] | None = None) -> argparse.Namespace` avec les options du §5.10 de la spec :
    `--login`, `--preview`, `--country`, `--countries`, `--max-posts`, `--max-age-days`, `--assisted`,
    `--visible`, `--retry-blocked`, `--delay-min` (60), `--delay-max` (120), `--settings-file`, `--api-url`
    (`WIPWORK_OFFERS_API_URL`, sinon `share.DEFAULT_OFFERS_API`), `--site-url` (`WIPWORK_SITE_URL`, sinon
    `share.DEFAULT_SITE_URL`).
  - `main(argv: list[str] | None = None, open_session: SessionFactory | None = None) -> int`.
    `--login` et la vraie session viennent de la tâche 6 ou 7 : ici, `open_session=None` en dehors de
    `--preview` donne `[ERREUR] publication WhatsApp pas encore disponible` et le code 1.

Déroulé de `run` (spec §5.3, §5.7) :
- Les profils sont pris dans l'ordre de première apparition. Pour chaque profil : un profil en pause (sans
  `--retry-blocked`) est sauté. On lit ensuite les offres de chacun de ses pays
  (`fetch(args.api_url, api_name)` puis `offers_for_country`) et on fait la sélection par chaîne. La session
  n'est ouverte que si au moins une offre est à publier.
- Au démarrage, on appelle `recover_interrupted` sur le suivi de chaque pays.
- Pour chaque chaîne : `open_channel` une seule fois, puis, pour chaque offre : rendu de l'affiche
  (`VisualError` donne un échec `"poster_failed"`), pause `sleep(uniform(delay_min, delay_max))` avant
  chaque envoi sauf le premier du passage, puis `publish` avec un `on_publishing` qui fait
  `mark(..., "publishing")` et `save_state`. Le suivi est enregistré après chaque offre.
- Échecs d'offre (`PostFailed`, `VisualError`, `CdpTimeout`) : `record_failure` et `save_state`.
  3 d'affilée arrêtent la chaîne. 2 `CdpTimeout` d'affilée lèvent `ProfileStop`.
- `ProfileStop` : les chaînes restantes du profil sont sautées, puis on passe au profil suivant.
  `AccountRestricted` appelle en plus `block_profile`.
- Code de sortie 1 si une chaîne, un pays ou un profil est en erreur, si `settings` a signalé une erreur, ou
  si un profil est en pause. Sinon 0.
- `--preview` : pas de session, pas de verrou, rien écrit dans le suivi. Les affiches sont générées, et
  chaque légende est imprimée avec le chemin de son affiche.
- `main` : si le verrou `lock_file()` est déjà pris, affiche `[ERREUR] un passage est déjà en cours` et
  renvoie 1 (sauf en `--preview`). Imprime une ligne `[RÉCAP]` par chaîne. `KeyboardInterrupt` donne 130.

- [ ] **Étape 1 : écrire les tests qui échouent**

`FakeSession` : un gestionnaire de contexte qui renvoie un `FakePublisher`. Ce faux éditeur enregistre ses
appels, et on peut lui demander de lever une exception par chaîne ou par numéro d'appel. Le faux `render`
écrit un PNG vide dans `tmp`. `sleep` est un `Mock`. `_paths.OUTPUT_DIR` est redirigé vers `tmp`.

```python
def test_publishes_in_order_and_marks_state(self):        # 2 offres -> 2 publish, légendes = wa_select.caption ; suivi : 2 "posted" ; code 0 ; sleep appelé 1 fois avec 60 <= v <= 120
def test_publishing_marker_written_before_publish(self):  # dans publish : on_publishing(), puis relire le fichier -> status "publishing"
def test_offer_failure_continues(self):                   # PostFailed sur la 1re -> 2e publiée ; 1re absente de posted, history "failed" ; code 1
def test_three_failures_stop_channel_next_channel_runs(self):  # chaîne A : 5 offres en échec -> 3 publish sur A ; chaîne B publiée
def test_channel_unavailable_skips_to_next(self):         # open_channel(A) lève ChannelUnavailable("not_admin") -> B publiée ; rapport A.error == "not_admin"
def test_session_lost_skips_profile_other_profile_runs(self):  # profil P1 (madagascar) lève ProfileStop -> ses autres chaînes non tentées ; P2 (cameroun) publie
def test_two_cdp_timeouts_stop_profile(self):             # publish lève scraper.CdpTimeout 2 fois -> 3e offre non tentée
def test_account_restricted_blocks_24h(self):
    # publish lève AccountRestricted -> block_file()[profil]["until"] == (NOW + 24 h).isoformat(timespec="seconds")
    # 2e run à NOW + 1 h -> open_session jamais appelé pour ce profil, code 1 ; avec --retry-blocked -> appelé
def test_api_error_skips_country(self):                   # fetch lève share.ShareError pour madagascar -> cameroun publié ; code 1
def test_no_offers_no_chrome(self):                       # fetch -> ([], 0) -> open_session jamais appelé ; code 0
def test_foreign_country_offers_excluded(self):           # offre targetCountries ["Cameroun"] renvoyée pour madagascar -> pas publiée
def test_render_failure_not_published(self):              # render lève visuals.VisualError -> publish non appelé pour elle ; history "poster_failed"
def test_recover_interrupted_at_start(self):              # suivi avec "publishing" -> devient "unknown", offre pas republiée
def test_preview_publishes_nothing(self):                 # --preview -> open_session jamais appelé, aucun channel_posts_*.json, render appelé
def test_second_run_refused_while_lock_held(self):        # with scraper.run_lock(lock_file()): main([...], open_session=fake) == 1
```

- [ ] **Étape 2 : vérifier qu'ils échouent** — `python -m unittest discover -s whatsapp_script -p "test_channels.py" -v`

- [ ] **Étape 3 : écrire `wa_errors.py` et `channels.py`**

- [ ] **Étape 4 : vérifier que tous les tests passent** — `python -m unittest discover -s whatsapp_script -p "test_*.py" -v`
  — Attendu : `OK`

- [ ] **Étape 5 : tester un aperçu réel**

Ajouter temporairement une chaîne fictive pour Madagascar dans `channels.json`, sans la commiter.

Run : `python whatsapp_script/channels.py --preview --country madagascar`
Attendu : au plus 20 légendes, les offres des 2 derniers jours, un chemin d'affiche par offre, aucun
`channel_posts_madagascar.json` créé. Retirer ensuite la chaîne fictive.

- [ ] **Étape 6 : commit** — `git commit -m "whatsapp_script : orchestration des publications, erreurs isolées, aperçu"`

### Tâche 6 : session WhatsApp Web et relevé de la vraie interface (avec l'utilisateur)

**À faire avec l'utilisateur :** il faut son téléphone avec le **numéro dédié** et une **chaîne de test**
dont ce numéro est administrateur. Sans eux, s'arrêter ici et le lui demander.

**Fichiers :**
- Créer : `whatsapp_script/wa_web.py` (session, connexion, relevé)
- Modifier : `whatsapp_script/channels.py` (`--login` → `wa_web.login`)
- Test : `whatsapp_script/test_wa_web.py` (pour l'instant seulement `test_session_state_*`, tâche 7)

**Interfaces :**
- Consomme : `scraper.run_lock`, `scraper.RunAlreadyActive`, `scraper.close_orphan_chromes`,
  `scraper._reset_profile_exit_state`, `scraper._activate_cdp_mode`, `scraper._run_js`,
  `scraper._cdp_send`, `wa_errors.ProfileStop`.
- Produit :
  - `WA_URL = "https://web.whatsapp.com"`, `APP_READY_TIMEOUT = 60`.
  - `profile_dir(profile: str) -> Path` (`_paths.PROJECT_ROOT / profile`) et
    `profile_lock_path(profile: str) -> Path` (`_paths.OUTPUT_DIR / f".profile_{profile}.lock"`).
  - `whatsapp_session(profile: str, headless: bool, url: str = WA_URL) -> ContextManager[SB]` : le verrou est
    pris en premier ; s'il est déjà tenu, `ProfileStop("profil … occupé")`. Ensuite
    `close_orphan_chromes`, `_reset_profile_exit_state`,
    `SB(uc=True, locale="fr", user_data_dir=..., headless=headless)`, `_activate_cdp_mode`, ouverture de
    `url`. Le verrou est relâché après la fermeture de Chrome.
  - `session_state(sb) -> str` : `"ready"`, `"qr"` ou `"loading"` (via `SESSION_JS`).
  - `ensure_logged_in(sb, timeout: float = APP_READY_TIMEOUT) -> None` : lève `ProfileStop` sur un QR code ou
    à l'expiration du délai, avec le message « reconnectez avec --login ».
  - `login(profile: str) -> bool` : fenêtre visible ; si la session n'est pas prête, demande de scanner le QR
    code puis d'appuyer sur ENTRÉE, et revérifie.
  - `save_diagnostics(sb, name: str, reason: str) -> None` : écrit
    `_paths.OUTPUT_DIR / "debug" / f"{name}.png"` et `.json` (libellés visibles).
  - Commande de relevé, réservée au développeur : `python whatsapp_script/wa_web.py probe --profile <p>`.

- [ ] **Étape 1 : écrire `whatsapp_session`, `session_state`, `ensure_logged_in`, `login`,
  `save_diagnostics` et `probe`**

`probe` (fenêtre visible) demande à l'utilisateur, étape par étape, d'ouvrir la chaîne de test, puis le
menu « Joindre », puis de choisir une image pour faire apparaître l'aperçu avec la légende, puis d'envoyer.
À chaque ENTRÉE, il enregistre dans `debug/probe_<n>.json` :
- les boutons visibles (`aria-label`, `title`, texte) ;
- les éléments `contenteditable` (`aria-label`, `aria-placeholder`, `data-tab`) ;
- les `input[type=file]` (`accept`) ;
- le titre de l'en-tête de la discussion ;
- la structure du dernier message (image, légende, icône de statut).

- [ ] **Étape 2 : connexion avec l'utilisateur**

Run : `python whatsapp_script/channels.py --login`
Attendu : l'utilisateur scanne le QR code, puis le message `[INFO] Session WhatsApp prête`. Fermer, relancer
`--login` : la session doit être prête sans QR code.

- [ ] **Étape 3 : sans fenêtre (spec §9, point 4)** — appeler `ensure_logged_in` dans une session
  `headless=True`. Résultat « ready » : le mode sans fenêtre est validé. QR code ou page « mettez Chrome à
  jour » : noter qu'il faudra `--visible` dans PM2 (tâche 8).

- [ ] **Étape 4 : relevé** — lancer `probe` avec l'utilisateur sur la chaîne de test, avec une vraie
  image envoyée. Noter les libellés retenus en tête de `wa_web.py` : `SESSION_JS`, `CHANNELS_TAB_LABELS`,
  `ATTACH_LABELS`, `PHOTOS_LABELS`, `SEND_LABELS`, le sélecteur de la zone de saisie et de la légende,
  l'icône de statut (horloge / coche), et la façon d'ouvrir une chaîne (lien ou onglet « Chaînes »).

- [ ] **Étape 5 : commit** — `git commit -m "whatsapp_script : session WhatsApp Web, --login et relevé de l'interface"`
  (sans les fichiers `debug/`, qui sont sous `downloaded_files/`, ignoré par git)

### Tâche 7 : publication dans une chaîne (fausse page WhatsApp Web)

**Fichiers :**
- Modifier : `whatsapp_script/wa_web.py`, `whatsapp_script/channels.py` (vraie session)
- Créer : `whatsapp_script/test_data/fake_whatsapp.html`
- Test : `whatsapp_script/test_wa_web.py`

**Interfaces :**
- Consomme : constantes relevées à la tâche 6, `wa_errors.*`, `wa_settings.Channel`, `share._fold`.
- Produit :
  - `CONFIRM_TIMEOUT = 60` (les tests le ramènent à 3).
  - `open_channel(sb, channel: Channel, base_url: str = WA_URL) -> None` : ouvre la chaîne, puis vérifie
    `share._fold(titre affiché) == share._fold(channel.name)` et la présence de la zone de saisie
    d'administrateur. Lève `ChannelUnavailable("channel_not_found" | "not_admin")`.
  - `attach_image(sb, image: Path) -> None` : bouton « Joindre », puis « Photos et vidéos », avec
    `Page.setInterceptFileChooserDialog` et `DOM.setFileInputFiles`, puis attente de l'aperçu. Sinon
    `PostFailed("attach_failed")`.
  - `fill_caption(sb, caption: str) -> None` : lignes séparées par **Maj+Entrée**, **jamais Entrée seule**.
    `wa_web` a ses propres `_click(sb, x, y)` et `_press(sb, key, code, key_code, text=None, modifiers=0)`,
    recopiés de `post_groups` avec en plus `modifiers` (8 = Maj). Le texte saisi est vérifié avec la même
    tolérance que `post_groups._text_matches` (fonction de 3 lignes recopiée : on n'importe pas
    `post_groups`). Sinon `PostFailed("caption_failed")`.
  - `publish_offer(sb, image: Path, caption: str, on_publishing: Callable[[], None],
    assisted: bool = False) -> str` : attache l'image, saisit la légende, attend ENTRÉE si `assisted`,
    appelle `on_publishing()`, clique « Envoyer », puis confirme. Coche → `"posted"` ; message visible avec
    l'horloge à `CONFIRM_TIMEOUT` → `"unknown"` ; aucun message → `PostFailed("send_failed")`. Un message
    de `RESTRICTION_RE` → `AccountRestricted` ; un QR code → `ProfileStop`.
  - `class WaPublisher(sb, assisted: bool)` : implémente le protocole `Publisher` de la tâche 5. Sur
    `ChannelUnavailable` ou `PostFailed`, il appelle `save_diagnostics(sb, f"{channel.key}_{offre}", reason)`
    avant de relancer l'exception.
  - Dans `channels.py` : `real_session(profile: str, args) -> ContextManager[Publisher]` =
    `whatsapp_session(profile, headless=not (args.visible or args.assisted))` + `ensure_logged_in` +
    `WaPublisher`. `main` l'utilise par défaut.

- [ ] **Étape 1 : écrire `fake_whatsapp.html`**

La fausse page reproduit **les sélecteurs relevés à la tâche 6** :
- un marqueur de session prête ;
- un onglet « Chaînes » avec deux chaînes, dont « WipWork Emploi Madagascar 🇲🇬 » ;
- l'en-tête de la discussion et la zone de saisie (absente si `?admin=0`) ;
- un bouton « Joindre », un menu « Photos et vidéos » et un `input[type=file]` créé au clic ;
- l'aperçu avec la légende `contenteditable`, où **Entrée seule envoie** et Maj+Entrée fait un saut de
  ligne ;
- un bouton « Envoyer » ;
- le message envoyé, avec une horloge puis une coche après 1 s (`?status=clock` : l'horloge reste ;
  `?fail=send` : l'envoi ne fait rien) ;
- `?qr=1` : affiche un QR code à la place.

- [ ] **Étape 2 : écrire les tests qui échouent** (`@skipUnless(chrome_available())`, une session headless
  par classe sur `fake_whatsapp.html` en `file://`, `CONFIRM_TIMEOUT` mis à 3)

```python
def test_session_state_ready_and_qr(self):                     # page normale -> "ready" ; ?qr=1 -> "qr"
def test_open_channel_matches_folded_title_with_emoji(self):   # point de vigilance 4 : Channel("WipWork Emploi Madagascar", "") -> pas d'erreur
def test_open_channel_not_found(self):                         # Channel("Inconnue", "") -> ChannelUnavailable, reason "channel_not_found"
def test_open_channel_not_admin(self):                         # ?admin=0 -> reason "not_admin"
def test_publish_offer_posts_image_and_multiline_caption(self):
    calls = []
    status = publish_offer(sb, PNG, CAPTION_5_LINES, lambda: calls.append("publishing"))
    assert status == "posted" and calls == ["publishing"]
    assert sent_messages(sb) == [{"image": True, "caption": CAPTION_5_LINES}]   # un seul message, jamais envoyé trop tôt
def test_publish_offer_clock_only_is_unknown(self):            # ?status=clock -> "unknown"
def test_publish_offer_send_ignored_raises(self):              # ?fail=send -> PostFailed, reason "send_failed"
```

- [ ] **Étape 3 : vérifier qu'ils échouent** — `python -m unittest discover -s whatsapp_script -p "test_wa_web.py" -v`

- [ ] **Étape 4 : écrire `open_channel`, `attach_image`, `fill_caption`, `publish_offer`, `WaPublisher` et
  `real_session`**

- [ ] **Étape 5 : vérifier que tous les tests passent** — `python -m unittest discover -s whatsapp_script -p "test_*.py" -v` — Attendu : `OK`

- [ ] **Étape 6 : commit** — `git commit -m "whatsapp_script : publication d'une offre dans une chaîne WhatsApp Web"`

### Tâche 8 : premier vrai passage, PM2 et documentation (avec l'utilisateur)

**Fichiers :**
- Modifier : `whatsapp_script/channels.json` (vraies chaînes données par l'utilisateur), `ecosystem.config.js`
  (app ajoutée **après** `fb-share-groups`, les deux autres apps inchangées), `CLAUDE.md` (section ajoutée)

- [ ] **Étape 1 : passage assisté sur la chaîne de test**

`channels.json` : Madagascar contient seulement la chaîne de test.
Run : `python whatsapp_script/channels.py --country madagascar --max-posts 3 --assisted`
Attendu : 3 publications, chacune avec son affiche et une légende de 5 lignes, vérifiées par l'utilisateur
sur son téléphone, et 3 `posted` dans `channel_posts_madagascar.json`. Relancer la même commande : 3
nouvelles offres, jamais les mêmes.

- [ ] **Étape 2 : passage automatique** — `python whatsapp_script/channels.py --country madagascar --max-posts 1`
  (ajouter `--visible` si la tâche 6 l'a exigé). Attendu : 1 publication, code de sortie 0.

- [ ] **Étape 3 : vraies chaînes** — remplacer la chaîne de test par les chaînes données par l'utilisateur
  (nom exact + lien). Run : `--preview`. Attendu : une section par chaîne, au plus 20 offres chacune.

- [ ] **Étape 4 : ajouter l'app PM2** dans `ecosystem.config.js`

```js
{
  name: "wa-share-channels",
  cwd: __dirname,
  script: "python",
  // toutes les 8 h : 7 h, 15 h, 23 h heure du serveur (UTC+4) = 6 h, 14 h, 22 h à Madagascar ; évite 19 h (daily-scraper)
  args: "whatsapp_script/channels.py",   // + " --visible" si WhatsApp Web refuse le mode sans fenêtre (tâche 6)
  interpreter: "none",
  autorestart: false,
  cron_restart: "0 7,15,23 * * *",
  watch: false,
  env: { PYTHONUNBUFFERED: "1", PYTHONIOENCODING: "utf-8" },
  out_file: "logs/wa-share-channels.out.log",
  error_file: "logs/wa-share-channels.err.log",
  time: true,
},
```

Run : `node -e "console.log(require('./ecosystem.config.js').apps.map(a => a.name))"`
Attendu : `[ 'daily-scraper', 'fb-share-groups', 'wa-share-channels' ]`

- [ ] **Étape 5 : ajouter à `CLAUDE.md` la section « Script WhatsApp — chaînes (`whatsapp_script/`) »**

La placer après « Publication automatique dans des groupes Facebook ». Elle contient : les commandes du §5.10,
`channels.json`, le suivi, les erreurs et leur portée, PM2, les libellés relevés, le résultat du mode sans
fenêtre et le piège « Entrée envoie ». Ajouter aussi `whatsapp_script/` à la liste des sous-systèmes de la
« Vue d'ensemble ».

- [ ] **Étape 6 : vérifier que le partage Facebook n'a pas bougé**

Run : `git diff main --stat -- facebook_script/` — Attendu : aucune ligne.
Run : `python -m unittest discover -s facebook_script -p "test_*pool*.py"` — Attendu : `OK`.

- [ ] **Étape 7 : commit** — `git commit -m "whatsapp_script : chaînes réelles, app PM2 wa-share-channels, documentation"`

- [ ] **Étape 8 : sur le serveur (fait par l'utilisateur)** — copier la branche, faire `--login` sur le
  serveur (QR code), puis `pm2 start ecosystem.config.js --only wa-share-channels && pm2 save`.
