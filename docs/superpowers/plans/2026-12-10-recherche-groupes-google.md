# Recherche Google des groupes Facebook d'emploi — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal :** `facebook_script/search_groups.py` cherche sur Google les groupes Facebook d'offres d'emploi d'un pays, écrit un CSV et ajoute les nouveaux groupes dans `pays/<code>/groups.txt` (publics actifs, privés désactivés, commentaire « pas encore membre »).

**Architecture :** un seul script autonome dans `facebook_script/` (fonctions pures : lecture des résultats, classement, fichiers ; puis navigateur : alternance des profils contre le captcha ; puis CLI). Chrome piloté par SeleniumBase en mode CDP ; le navigateur est derrière une petite interface (`PageDriver`) pour tester l'alternance des profils avec un faux navigateur.

**Tech Stack :** Python 3.14, SeleniumBase 4.54 (UC + CDP), BeautifulSoup 4, unittest.

**Spec :** `docs/superpowers/specs/2026-12-10-recherche-groupes-google-design.md`

> **Après exécution (10/12/2026) :** le premier vrai lancement a montré des liens `/goto?url=<jeton>` (adresse du groupe absente du HTML), un bloc « Mode IA » qui répète les groupes, et aucun « Groupe public / privé ». Ajoutés hors plan : résolution des liens (HTTP puis Chrome, Facebook jamais contacté), liens-titres `h3` seulement, membres « abonnés » ; et, sur décision de l'utilisateur, **tout nouveau groupe ajouté désactivé** (le « mixte » des tâches ci-dessous — publics actifs — ne s'applique plus). Le code et la spec font foi.

## Global Constraints

- Jamais de profil `my_custom_profile_facebook*`, `my_custom_profile_whatsapp*` ni de profil de scraping (`scrape_profiles.is_scraping_profile`) pour Google.
- Profil Google connecté `my_custom_profile_google` jamais effacé ; profil anonyme `my_custom_profile_google_anonyme` supprimé puis recréé avant **chaque** ouverture, et aucun autre dossier n'est jamais supprimé.
- Toute évaluation JS passe par `fb._run_js` (donc `_cdp_wait`).
- `groups.txt` : ajout en fin de fichier seulement, écriture atomique, lu en `utf-8-sig`, aucune ligne existante modifiée ; commentaire sur sa propre ligne.
- CSV : séparateur `;`, encodage `utf-8-sig`.
- Valeurs par défaut : `--max-pages 5`, `--delay-min 8`, `--delay-max 20`, `--captcha-pause 15` (minutes), `--max-captchas 4`, `--refresh-days 7`, fenêtre visible (`--headless` pour s'en passer).
- Sorties dans `downloaded_files/facebook_group_search/` (`state_<code>.json`, `groupes_<code>.csv`, `.search_groups.lock`).
- Messages et commentaires en français, préfixes `[INFO]` / `[CAPTCHA]` / `[WARN]` / `[ERREUR]`.
- Pas de commit sans demande explicite de l'utilisateur.

## Review Focus

1. `groups.txt` sans saut de ligne final, ou avec BOM du Bloc-notes : le bloc ajouté ne doit ni se coller à la dernière ligne ni dupliquer le BOM → test `test_add_keeps_bom_and_adds_missing_newline` (Task 2).
2. Groupe retiré à la main de `groups.txt` puis retrouvé par Google : jamais ré-ajouté → test `test_removed_group_is_never_added_again` (Task 2).
3. Même groupe plusieurs fois sur une page (titre, fil d'Ariane, liens annexes) ou sous `m.` / `web.` / `/posts/…` : une seule entrée → test `test_same_group_once_per_page` (Task 1).
4. Ctrl+C pendant une recherche : état et CSV écrits, `groups.txt` inchangé → test `test_interrupt_writes_state_and_csv_not_groups_file` (Task 4).
5. Profil anonyme encore ouvert par un Chrome orphelin au moment de sa suppression : erreur claire, jamais de suppression partielle silencieuse → test `test_reset_anonymous_profile_refuses_other_dirs` + message `[ERREUR]` sur `OSError` (Task 3).

---

### Task 1 : Lecture d'une page de résultats Google

**Files :**
- Create : `facebook_script/search_groups.py`
- Create : `facebook_script/test_data/fake_google_results.html`
- Test : `facebook_script/test_search_groups.py`

**Interfaces :**
- Produces :
  - `@dataclass SearchHit(group_id: str, url: str, kind: str, name: str, snippet: str, visibility: str, members: str, members_count: int | None, rank: int)` — `kind` ∈ `"group"`, `"share"` ; `visibility` ∈ `"public"`, `"privé"`, `"inconnue"` ; `url` = `https://www.facebook.com/groups/<id>/` (ou le lien `share/g/` tel quel).
  - `hit_key(hit: SearchHit) -> str` — `group_id.lower()`, ou `"share:" + code.lower()`.
  - `parse_results(html: str) -> list[SearchHit]` — résultats dans l'ordre de la page, un seul par groupe, `rank` à partir de 1.
  - `result_count(html: str) -> int` — nombre de `h3` dans un lien (0 = page sans résultat).
  - `has_next_page(html: str) -> bool` — `a#pnnext`, ou lien `aria-label` « Page suivante » / « Next page » / « Próxima página ».
  - `parse_visibility(text: str) -> str`, `parse_members(text: str) -> tuple[str, int | None]`, `fold(text: str) -> str` (sans accents, minuscules, apostrophes typographiques ramenées à `'`).

- [ ] **Step 1 : Fausse page** `fake_google_results.html` : 6 résultats — (a) lien direct `https://www.facebook.com/groups/123456789/` avec `h3` « Offres d'emploi Côte d'Ivoire | Facebook » et extrait « Groupe public · 12 k membres · Offres… » ; (b) lien `/url?q=https://m.facebook.com/groups/emploiabidjan/posts/987/&sa=U` avec `h3` « Emploi Abidjan » et « Groupe privé · 3,4 k membres » ; (c) `https://web.facebook.com/groups/123456789/permalink/55/` (même groupe que a) ; (d) `https://www.facebook.com/share/g/1AbCdEf/` ; (e) `https://www.facebook.com/somepage/` (page, pas un groupe) et `https://www.facebook.com/groups/discover/` ; (f) `https://fr-fr.facebook.com/groups/Jobs.Nigeria/` « Public group · 3.4K members » ; plus un `a#pnnext`.

- [ ] **Step 2 : Tests (échouent)** dans `test_search_groups.py` (`sys.path` : dossier du test, comme les autres tests du dossier) :
  - `test_parse_results_groups_and_order` : `[h.group_id for h in hits] == ["123456789", "emploiabidjan", "1AbCdEf", "Jobs.Nigeria"]`, `kind` de `1AbCdEf` = `"share"`, rangs 1-4.
  - `test_same_group_once_per_page` : `123456789` présent une seule fois ; `url == "https://www.facebook.com/groups/123456789/"`.
  - `test_name_and_snippet` : nom « Offres d'emploi Côte d'Ivoire » (sans « | Facebook »), « Groupe public » dans l'extrait.
  - `test_visibility_and_members` : `public` / `12 k membres` / `12000` ; `privé` / `3400` ; `Jobs.Nigeria` → `public` / `3400` ; `parse_members("1 M membres")[1] == 1000000` ; `parse_members("12 mil membros")[1] == 12000` ; `parse_visibility("Grupo público") == "public"` ; `parse_visibility("") == "inconnue"`.
  - `test_next_page_and_count` : `has_next_page(fake) is True`, `has_next_page("<html></html>") is False`, `result_count("<html></html>") == 0`.

- [ ] **Step 3 : Lancer** `python -m unittest discover -s facebook_script -p "test_search_groups.py" -v` → échec (module absent).

- [ ] **Step 4 : Implémenter** dans `search_groups.py` (en-tête de module = résumé de la spec + commandes). Lien : `/url?q=` / `url=` décodé (`urllib.parse`), puis `fb.parse_group_url` ; ids écartés (minuscules) : `feed, discover, joins, search, create, notifications, your_posts, categories, browse, learning`. Lien de partage : regex `facebook\.com/share/g/([^/?#\s]+)`. Bloc du résultat : remonter les parents tant que le parent ne contient ni un autre `h3`, ni un lien vers un autre groupe (8 niveaux au plus) ; extrait = texte du bloc moins le titre, espaces normalisés, 300 caractères au plus. Visibilité et membres lus sur `fold(nom + " " + extrait)`.

- [ ] **Step 5 : Lancer** la même commande → tous verts.

### Task 2 : Classement, état, CSV et ajout dans `groups.txt`

**Files :**
- Modify : `facebook_script/search_groups.py`
- Test : `facebook_script/test_search_groups.py`

**Interfaces :**
- Consumes : `SearchHit`, `hit_key`, `fold` (Task 1).
- Produces :
  - `listed_ids(path: Path) -> set[str]` — ids (minuscules) des lignes actives **et** désactivées (`#` + espaces retirés, ligne qui commence alors par une adresse de groupe).
  - `other_countries_ids(country: CountryProfile, countries: Iterable[CountryProfile] = COUNTRIES.values()) -> dict[str, str]` — id → code, `groups.txt` + `share_groups.txt` des autres pays.
  - `mentioned_other_country(name: str, country: CountryProfile) -> CountryProfile | None` — mots entiers (`countries._key` en espaces) des noms / `label` / alias des autres pays, seulement si ceux du pays ne sont pas cités.
  - `is_job_group(text: str) -> bool` — mots : `emploi, offre, recrut, job, travail, stage, carriere, vacanc, hiring, career, emprego, vaga, trabalho, opportunit, embauche, employ` (sous-chaînes) et `cv` (mot entier).
  - `@dataclass Decision(status: str, action: str | None)` — `action` ∈ `"actif"`, `"désactivé"`, `None`.
  - `classify(hit: SearchHit, country: CountryProfile, own: set[str], others: dict[str, str], added_at: str | None, preview: bool) -> Decision` — statuts exacts de la spec §5.4, dans son ordre ; `"retiré de groups.txt (ajouté le JJ/MM/AAAA)"`.
  - `class SearchState` : `load(path) -> SearchState` (absent = vide), `save()` (atomique), `record(hit, query, now) -> bool` (True si nouveau ; met à jour `last_seen`, complète visibilité / membres / extrait s'ils manquaient), `query_fresh(query, refresh_days, now) -> bool`, `next_page(query) -> int`, `mark_page(query, pages_done, finished, now)`, `mark_added(key, action, now)`, `reset_query(query)` ; attributs `groups: dict[str, dict]`, `queries: dict[str, dict]` (format spec §5.6).
  - `add_to_groups_file(path: Path, country: CountryProfile, items: list[tuple[SearchHit, str]], profile_name: str, today: date) -> int` — bloc de la spec §5.8 exact (dates `JJ/MM/AAAA`), fichier créé avec `LIST_HEADERS["groups"]` s'il manque ; renvoie le nombre de liens ajoutés.
  - `write_csv(path: Path, country: CountryProfile, rows: list[dict]) -> None` — colonnes `pays;statut;nom;lien;visibilite;membres;membres_nombre;extrait;requete;rang;trouve_le;ajoute_le`, tri : `ajouté` / `à ajouter` d'abord, puis membres décroissants.

- [ ] **Step 1 : Tests (échouent)** :
  - `test_listed_ids_active_and_disabled` : fichier avec en-tête, `https://www.facebook.com/groups/111/`, `#  https://www.facebook.com/groups/Abc/`, `# Offres — groupe public` → `{"111", "abc"}`.
  - `test_classify_order` (un cas par statut, `COUNTRIES["cote_ivoire"]`) : share → `lien de partage` ; id dans `own` → `déjà dans groups.txt` ; `added_at="2026-12-01T…"` et absent de `own` → `retiré de groups.txt (ajouté le 01/12/2026)` ; dans `others` → `listé pour un autre pays (senegal)` ; nom « Emploi Sénégal » → `écarté : autre pays (Sénégal)` ; nom « Vente voitures Abidjan » → `écarté : pas un groupe d'emploi` ; public → `Decision("à ajouter (actif)", "actif")` en preview, `Decision("ajouté (actif)", "actif")` sinon ; `inconnue` → `ajouté (désactivé : pas encore membre)` / `"désactivé"`.
  - `test_other_country_word_boundaries` : pour `niger`, « Emploi Nigeria » → Nigeria ; pour `nigeria`, « Jobs Nigeria » → `None` ; pour `guinee_equatoriale`, « Emploi Guinée Conakry » → Guinée.
  - `test_add_block_format` : fichier temporaire, un public + un privé, profil `my_custom_profile_facebook`, date 10/12/2026 → lignes exactes de la spec §5.8 ; `countries.list_lines` ne renvoie que le lien actif.
  - `test_add_keeps_bom_and_adds_missing_newline` : fichier écrit en `utf-8-sig` sans `\n` final → un seul BOM, dernière ligne d'origine intacte, bloc précédé d'une ligne vide.
  - `test_add_creates_missing_file_with_header`.
  - `test_removed_group_is_never_added_again` : `mark_added` puis fichier sans le lien → `classify` donne `retiré…`, `action is None`.
  - `test_state_roundtrip_and_resume` : `record` deux fois le même hit → 2e renvoie False ; `mark_page(q, 3, False)` → `next_page(q) == 3`, `query_fresh` False ; `mark_page(q, 5, True)` → `query_fresh(q, 7, now)` True, `query_fresh(q, 7, now + 8 jours)` False ; save/load identiques.
  - `test_csv_excel_format` : premier octet BOM, séparateur `;`, en-tête exact, ligne `ajouté` avant `déjà dans groups.txt`.

- [ ] **Step 2 : Lancer** → échecs attendus (fonctions absentes).
- [ ] **Step 3 : Implémenter.** Écriture atomique : fichier `.tmp` dans le même dossier + `os.replace`. Bloc : ligne vide, `# --- search_groups.py, recherche Google du JJ/MM/AAAA : N groupe(s) ajouté(s) ---`, puis par groupe la ligne de commentaire (nom ramené à une ligne ; `groupe public` / `groupe privé` / `visibilité inconnue` ; membres si connus ; `pas encore membre (profil <profil>)` ; pour un désactivé, ` : rejoindre le groupe puis retirer le # de la ligne suivante`) et la ligne du lien (`# ` devant si désactivé).
- [ ] **Step 4 : Lancer** → tous verts.

### Task 3 : Captcha, consentement et alternance des profils

**Files :**
- Modify : `facebook_script/search_groups.py`
- Test : `facebook_script/test_search_groups.py`

**Interfaces :**
- Produces :
  - constantes `PROJECT_ROOT`, `GOOGLE_PROFILE = "my_custom_profile_google"`, `ANON_PROFILE = "my_custom_profile_google_anonyme"`.
  - `check_google_profile(name: str) -> Path` — `ValueError` si nom vide / avec séparateur, `my_custom_profile_facebook*`, `my_custom_profile_whatsapp*`, profil de scraping, ou `ANON_PROFILE`.
  - `reset_anonymous_profile(path: Path) -> None` — `ValueError` si `path != PROJECT_ROOT / ANON_PROFILE` ; sinon `shutil.rmtree` (si présent) puis `mkdir`.
  - `page_kind(url: str, html: str) -> str` — `"captcha"` (`/sorry/` dans l'adresse, `captcha-form`, `g-recaptcha` / cadre `recaptcha`, texte plié « trafic exceptionnel » / « unusual traffic »), `"consent"` (`consent.google.` dans l'adresse, `L2AGLb`, « avant d'acceder a google » / « before you continue to google »), sinon `"results"`.
  - `class GoogleBlocked(Exception)`, `class ProfileBusy(Exception)`.
  - `class Rotation(google: Path | None, anonymous: Path, captcha_pause_s: float, max_captchas: int, sleep: Callable[[float], None] = time.sleep)` : `current -> Path`, `on_blocked() -> Path`, `on_page_read() -> None`. Ordre : Google → anonyme → *pause* → Google → anonyme → *pause*… ; sans Google : anonyme → *pause* → anonyme… ; le `max_captchas`-ième blocage d'affilée lève `GoogleBlocked` (sans pause).
  - `class PageDriver(Protocol)` : `load(url: str) -> tuple[str, str]` (adresse finale, HTML), `solve_captcha() -> None`, `accept_consent() -> bool`, `wait(seconds: float) -> None`.
  - `class GoogleBrowser(rotation: Rotation, opener: Callable[[Path], ContextManager[PageDriver]])` : `fetch(url: str) -> str` (HTML de résultats), `close() -> None`. Chrome ouvert à la demande ; consentement → `accept_consent()` puis rechargement (2 fois au plus) ; captcha → `solve_captcha()`, `wait(15)`, rechargement ; toujours captcha → `[CAPTCHA]`, Chrome fermé, `rotation.on_blocked()`, Chrome rouvert sur le nouveau profil, même adresse refaite ; page lue → `rotation.on_page_read()`.

- [ ] **Step 1 : Tests (échouent)** :
  - `test_check_google_profile` : refus de `my_custom_profile_facebook`, `my_custom_profile_facebook_share_2`, `my_custom_profile_whatsapp`, `my_custom_profile_google_anonyme`, `a/b` ; accepte `my_custom_profile_google`.
  - `test_reset_anonymous_profile_refuses_other_dirs` : `ValueError` pour `PROJECT_ROOT / "my_custom_profile_google"` et pour un dossier temporaire ; avec `PROJECT_ROOT` patché vers un dossier temporaire, un fichier `Cookies` dans le profil anonyme disparaît et le dossier existe vide.
  - `test_page_kind` : fausses pages captcha (`/sorry/index`, texte « Nos systèmes ont détecté un trafic exceptionnel »), consentement, résultats.
  - `test_rotation_order_and_pauses` : `sleep` factice ; avec Google : `on_blocked()` ×3 → anonyme, Google (1 pause de 900 s), anonyme ; le 4e → `GoogleBlocked` ; `on_page_read()` remet le compteur à zéro.
  - `test_rotation_without_google_profile` : anonyme, pause, anonyme.
  - `test_browser_switches_profile_on_captcha` : faux opener (enregistre les profils ouverts / fermés) dont le 1er navigateur renvoie toujours un captcha et le 2e des résultats → `fetch` renvoie les résultats, `solve_captcha` appelé une fois, profils ouverts `[google, anonyme]`, le 1er fermé avant l'ouverture du 2e.
  - `test_browser_accepts_consent_then_reads`.
- [ ] **Step 2 : Lancer** → échecs attendus.
- [ ] **Step 3 : Implémenter**, plus le vrai navigateur (non testé hors Google) : `ChromeDriver(sb)` (`load` = `sb.open(url)` puis `fb._run_js(sb, "JSON.stringify({url: location.href, html: document.documentElement.outerHTML})")` ; `accept_consent` = clic JS sur `#L2AGLb` ou bouton « Tout accepter » / « Accept all » / « Aceitar tudo » ; `solve_captcha` = `sb.solve_captcha()` dans un `try`) et `open_chrome(profile: Path, headless: bool, locale: str = "fr") -> ContextManager[ChromeDriver]` : verrou `fb.run_lock(scrape_profiles.profile_lock_path(profile))` (`RunAlreadyActive` → `ProfileBusy`), `fb.close_orphan_chromes(profile)`, `reset_anonymous_profile` si profil anonyme (`OSError` → `[ERREUR] profil anonyme impossible à effacer (Chrome encore ouvert ?)` puis exception), `SB(uc=True, locale=locale, user_data_dir=str(profile), headless=headless)`, `fb._activate_cdp_mode(sb)`.
- [ ] **Step 4 : Lancer** → tous verts.

### Task 4 : Boucle de recherche, CLI et documentation

**Files :**
- Modify : `facebook_script/search_groups.py`
- Modify : `CLAUDE.md` (nouvelle section « Recherche Google de groupes (`facebook_script/search_groups.py`) » après « Script Facebook — groupes », et une ligne dans la vue d'ensemble du point 5)
- Test : `facebook_script/test_search_groups.py`

**Interfaces :**
- Consumes : tout ce qui précède.
- Produces :
  - `QUERY_TEMPLATES: dict[str, tuple[str, ...]]` (fr / en / pt, textes exacts de la spec §5.2) ; `queries_for(country: CountryProfile, extra: list[str]) -> list[str]` (`{pays}` → `country.label`, sans doublon).
  - `search_url(query: str, lang: str, start: int) -> str` — `https://www.google.com/search?q=…&hl=<lang>&filter=0&start=<start>`.
  - `search_country(country, queries, state, browser, *, max_pages, fresh, refresh_days, delay, now) -> None` — `delay: Callable[[], None]` entre deux pages ; arrêt d'une recherche : `max_pages`, `result_count == 0`, pas de page suivante, 2 pages d'affilée sans groupe ; `state.save()` après chaque page.
  - `run_country(country, args, browser, now) -> CountryReport` — recherche (exceptions `GoogleBlocked` / `KeyboardInterrupt` : CSV écrit puis relancées), classement, ajout dans `groups.txt` sauf `--preview` et sauf `KeyboardInterrupt`, `mark_added`, CSV, bilan imprimé, avertissement « sera scrapé chaque jour par run_daily.py dès le prochain cycle (profil …) » si le pays passait de 0 à ≥ 1 lien actif.
  - `main(argv: list[str] | None = None) -> int` — options de la spec §4 ; `--login` (fenêtre visible sur `https://accounts.google.com/`, `input()` ; sans terminal : message et code 1) ; verrou `.search_groups.lock` (`RunAlreadyActive` → message, code 1) ; code 1 si `GoogleBlocked`.

- [ ] **Step 1 : Tests (échouent)** avec un faux `GoogleBrowser` (objet avec `fetch(url)` qui renvoie des pages préparées) et `PROJECT_ROOT` / `COUNTRY_DIR` / dossier de sortie redirigés vers un dossier temporaire :
  - `test_queries_for_languages` : `cote_ivoire` → 5 recherches dont `groupe offre d'emploi Côte d'Ivoire facebook` ; `kenya` → `Kenya jobs facebook group` en tête ; `angola` → `grupo emprego Angola facebook` ; `extra=["emploi {pays} abidjan"]` ajouté en dernier.
  - `test_search_stops_without_next_page` : 1re page avec groupes et sans « Suivant » → une seule page lue, recherche `finished`.
  - `test_search_stops_after_two_pages_without_group`.
  - `test_search_resumes_and_skips_fresh` : état avec une recherche finie hier et une interrompue à la page 2 → seule la 2e est relancée, à `start=20`.
  - `test_run_country_adds_and_writes_csv` : 1 public + 1 privé + 1 hors emploi → `groups.txt` : 1 lien actif + 1 désactivé ; CSV 3 lignes ; 2e lancement (recherches récentes) → rien ajouté, statuts `déjà dans groups.txt`.
  - `test_preview_does_not_touch_groups_file`.
  - `test_interrupt_writes_state_and_csv_not_groups_file` : `fetch` lève `KeyboardInterrupt` à la 2e page → état et CSV contiennent la 1re page, `groups.txt` inchangé, `KeyboardInterrupt` relancée.
  - `test_blocked_country_still_adds_found_groups` : `GoogleBlocked` à la 2e page → groupes de la 1re ajoutés, exception relancée.
- [ ] **Step 2 : Lancer** → échecs attendus.
- [ ] **Step 3 : Implémenter**, puis la section de `CLAUDE.md` (commandes, profils, captcha, format des lignes ajoutées, statuts, limites : IP, `solve_captcha` sans garantie, groupe sous deux adresses, villes non reconnues).
- [ ] **Step 4 : Lancer** `python -m unittest discover -s facebook_script -p "test_search_groups.py" -v` → tous verts ; `python facebook_script/search_groups.py --help` sans erreur.

### Task 5 : Essai sur le vrai Google

- [ ] **Step 1 :** `python facebook_script/search_groups.py --country cote_ivoire --preview --max-pages 2` (fenêtre visible). Attendu : au moins un groupe trouvé par recherche, CSV `downloaded_files/facebook_group_search/groupes_cote_ivoire.csv` lisible (noms sans « | Facebook », visibilité et membres renseignés pour une partie), `groups.txt` inchangé (`git diff --stat` vide sur `facebook_script/pays`).
- [ ] **Step 2 :** si le repérage du bloc de résultat rate sur le vrai HTML (extraits vides, visibilité toujours `inconnue`), enregistrer une page réelle dans `test_data/`, ajuster `parse_results`, ajouter le cas au test de Task 1.
- [ ] **Step 3 :** montrer le CSV à l'utilisateur avant tout lancement sans `--preview` (qui modifie `groups.txt`, donc le scraping quotidien).
