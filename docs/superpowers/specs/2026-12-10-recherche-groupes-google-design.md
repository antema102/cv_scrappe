# Recherche Google des groupes Facebook d'offres d'emploi par pays

Date : 10/12/2026 — statut : **à valider par l'utilisateur**.

## 1. Intention

Trouver de **nouveaux groupes Facebook d'offres d'emploi** pour chaque pays, afin de les **scraper** ensuite avec
`pages.py` (pipeline existant : scraping, IA, base). Aujourd'hui, les groupes de `facebook_script/pays/<code>/groups.txt`
sont trouvés et recopiés à la main (9 pour la Côte d'Ivoire, 46 pour le Cameroun, aucun pour la plupart des pays).

Demande de l'utilisateur (10/12/2026) : un script qui fait une recherche Google du type « groupe Offre d'emplois
côte d'ivoire facebook », liste tous les groupes Facebook trouvés, les écrit dans un **CSV**, puis les **ajoute
dans `groups.txt`** avec un **commentaire « pas encore membre »** destiné aux personnes qui gèrent les profils
(il faut rejoindre ces groupes). Si Google affiche son captcha : effacer le cache et les cookies et relancer, ou
passer par un profil Chrome connecté à un compte Google.

## 2. Objectifs, non-objectifs, anti-objectifs

**Objectifs**
- Pour un ou plusieurs pays : plusieurs recherches Google, plusieurs pages de résultats par recherche, tous les
  liens `facebook.com/groups/…` gardés, dédoublonnés, avec nom, public / privé et nombre de membres quand Google
  les affiche.
- Un CSV par pays, lisible dans Excel, avec le statut de chaque groupe.
- Ajout dans `pays/<code>/groups.txt` : **tout nouveau groupe en lien désactivé** (`# https://…`), à activer à
  la main une fois le groupe vérifié ou rejoint, avec une ligne de commentaire au-dessus : nom, public / privé
  (quand Google l'affiche), membres, « pas encore membre » et le profil de scraping du pays.
  **Modifié le 10/12/2026** par l'utilisateur (« tout ajouter désactivé »), après le premier vrai lancement :
  Google n'affiche plus « Groupe public / privé » dans ses résultats, le choix initial **mixte** (public →
  lien actif scrapé dès le prochain cycle de `run_daily.py`, privé ou inconnu → désactivé) n'avait donc plus
  de sens.
- Captcha géré sans intervention : case cochée une fois, puis alternance entre le profil Google connecté et un
  profil anonyme recréé à neuf (cache + cookies effacés), avec pauses ; arrêt propre après plusieurs blocages.
- Reprise : une recherche déjà faite récemment n'est pas refaite ; un arrêt (captcha, Ctrl+C) ne perd rien.

**Non-objectifs**
- Vérifier sur Facebook si le profil est membre, ou rejoindre les groupes : jamais de Facebook dans ce script.
  « Pas encore membre » est écrit pour **tous** les nouveaux groupes (Google ne peut pas le savoir).
- Lancement automatique (PM2, `run_daily.py`) : outil lancé à la main, de temps en temps.
- Ajout dans `share_groups.txt` (groupes où l'on publie) : seulement `groups.txt`.
- Autres moteurs (Bing, DuckDuckGo) : écartés pour l'instant, possibles plus tard en secours.

**Anti-objectifs** (échec même si « ça marche »)
- Utiliser un profil Chrome Facebook ou WhatsApp du projet pour Google (risque pour ces comptes, et profil
  verrouillé = scraping ou publication cassés).
- Effacer les cookies du profil Google connecté (il serait déconnecté).
- Casser un `groups.txt` : écraser des lignes, perdre le BOM / les commentaires de l'utilisateur, écrire un
  lien que les scripts ne savent pas lire.
- Ajouter un groupe déjà listé pour un **autre pays** (il serait ignoré dans les deux, `_drop_listed_elsewhere`).
- **Ré-ajouter** un groupe que l'utilisateur a retiré à la main de `groups.txt`.

## 3. Approches envisagées

| Approche | Verdict |
|---|---|
| **Chrome piloté sur google.com** (SeleniumBase, mode CDP, comme le reste du projet) | **Retenue** (validée le 10/12/2026). |
| Requêtes HTTP sans navigateur (`requests` + HTML) | Écartée : Google exige JavaScript pour afficher les résultats et bloque presque aussitôt. |
| API officielle Google Custom Search JSON | Écartée : fermée aux nouveaux clients, arrêt annoncé début 2027, 100 requêtes / jour. |
| Bing / DuckDuckGo | Écartée pour l'instant (l'utilisateur a demandé Google) ; secours possible plus tard. |

Choix de l'utilisateur, en plus : le CSV sert à alimenter `groups.txt` ; ajout **mixte** (publics actifs,
privés désactivés, commentaire « pas encore membre » sur tous — remplacé le 10/12/2026 par « tout ajouté
désactivé », voir §2) ; contre le captcha, effacer cache + cookies ou
passer par un profil Google connecté (organisé en deux profils distincts, §5.5).

## 4. Commandes

```bash
python facebook_script/search_groups.py --login                          # connecter le profil Google (fenêtre, ENTRÉE)
python facebook_script/search_groups.py --country cote_ivoire --preview  # recherche + CSV, groups.txt inchangé
python facebook_script/search_groups.py --country cote_ivoire            # recherche + CSV + ajout dans groups.txt
python facebook_script/search_groups.py --countries kenya,nigeria
python facebook_script/search_groups.py --all-countries                  # les 55 pays, à la suite (plusieurs heures)
python facebook_script/search_groups.py --country cameroun --query "emploi douala groupe facebook"   # recherche en plus
python facebook_script/search_groups.py --country cameroun --fresh       # refait aussi les recherches récentes
python -m unittest discover -s facebook_script -p "test_search_groups.py" -v
```

Options : `--country` / `--countries` / `--all-countries` (codes, noms ou ISO3 via `countries.find_country` /
`parse_countries` ; sans option de pays → message d'erreur), `--query` (répétable, `{pays}` remplacé par le nom
du pays ; s'ajoute aux recherches par défaut), `--max-pages` (5 pages de résultats par recherche),
`--delay-min` / `--delay-max` (8-20 s entre deux pages Google), `--captcha-pause` (15 min), `--max-captchas`
(4 blocages d'affilée), `--refresh-days` (7), `--fresh`, `--preview`, `--headless` (défaut : fenêtre visible,
Google se méfie davantage d'un Chrome sans fenêtre), `--login`, `--google-profile` (défaut
`my_custom_profile_google`).

## 5. Fonctionnement

### 5.1 Fichier et dépendances

`facebook_script/search_groups.py`, nouveau. Importe `countries` (pays, `list_file`, `LIST_HEADERS`),
`scrape_profiles` (`profile_for` / `load_mapping` : profil de scraping du pays, pour le commentaire ;
`profile_lock_path`), `scraper` (`GROUP_URL_RE`, `run_lock`, `_activate_cdp_mode`, `_run_js` / `_cdp_wait` : toute
commande Chrome passe par `_cdp_wait`, règle du projet). Aucun fichier existant n'est modifié en dehors de
`CLAUDE.md` (section de documentation). Sorties : `downloaded_files/facebook_group_search/`.

### 5.2 Recherches par pays

Nom du pays = `CountryProfile.label` (« Côte d'Ivoire », « United Arab Emirates »), recherches dans la langue
du pays (`lang`) ; paramètre Google `hl=<lang>` :

- **fr** : `groupe offre d'emploi {pays} facebook` · `groupe recrutement {pays} facebook` ·
  `site:facebook.com/groups offre d'emploi {pays}` · `site:facebook.com/groups recrutement {pays}` ·
  `site:facebook.com/groups emploi {pays}`
- **en** : `{pays} jobs facebook group` · `{pays} vacancies facebook group` ·
  `site:facebook.com/groups jobs {pays}` · `site:facebook.com/groups vacancies {pays}` ·
  `site:facebook.com/groups recruitment {pays}`
- **pt** : `grupo emprego {pays} facebook` · `grupo vagas {pays} facebook` ·
  `site:facebook.com/groups emprego {pays}` · `site:facebook.com/groups vagas {pays}`

Plus les `--query` de la ligne de commande. URL : `https://www.google.com/search?q=…&hl=<lang>&filter=0&start=N`
(10 résultats par page, `start` = 0, 10, 20…). Une recherche s'arrête à `--max-pages`, ou plus tôt : page sans
aucun résultat, pas de lien « Suivant », ou 2 pages d'affilée sans aucun lien de groupe.

### 5.3 Lecture d'une page de résultats

HTML lu par `sb.get_page_source()`, analysé avec BeautifulSoup, sans dépendre des classes CSS de Google (elles
changent) : chaque lien dont l'adresse (directe, ou `/url?q=…` décodée) contient `facebook.com/groups/` est un
résultat. Nom = texte du `h3` du lien (sinon texte du lien), sans « | Facebook » final. Extrait = texte du bloc
de résultat qui l'entoure (ancêtre le plus proche qui contient plus que le titre ; détail laissé au
constructeur, validé sur une fausse page puis sur le vrai Google).

- **Normalisation** : `scraper.GROUP_URL_RE` (gère `m.`, `web.`, `fr-fr.facebook.com`, `/groups/<id>/posts/…`,
  `/groups/<id>/permalink/…`) → `https://www.facebook.com/groups/<id>/`. Ids qui ne sont pas des groupes
  écartés (`feed`, `discover`, `joins`, `search`, `create`…). Comparaison sans casse (comme `pages.py`).
- **Liens de partage** `facebook.com/share/g/<code>` : écrits dans le CSV (statut « lien de partage »), jamais
  dans `groups.txt` (les scripts ne lisent que `/groups/<id>/` ; `resolve_share_links.py` peut les résoudre).

**Constaté au premier vrai lancement (10/12/2026)**, ajouté au constructeur :

- Les liens des résultats sont `/goto?url=<jeton>` : l'adresse du groupe n'est nulle part dans le HTML. Pour un
  résultat dont le bloc contient « Facebook », le lien est résolu d'abord par HTTP (réponse 302 de Google, adresse
  lue dans `Location` sans suivre la redirection) ; après quelques liens Google répond par une page « Validation de
  votre demande… » en JavaScript : le lien est alors ouvert dans le Chrome de la recherche, et toute page hors de
  Google (le groupe Facebook ou un autre site) est **notée puis refusée avant de partir** (CDP `Fetch`), et Chrome est lancé avec
  `--host-resolver-rules=MAP *facebook.com ~NOTFOUND` : Facebook n'est jamais contacté.
- Seuls les liens-titres (lien qui contient un `h3`) sont des résultats : le bloc « Réponse du Mode IA » répète
  les mêmes groupes par d'autres liens, au milieu du texte de l'IA.
- Le résultat affiche « Facebook · <nom> | Plus de 60,7 k abonnés » (membres lus aussi dans le `<cite>`), jamais
  « Groupe public / privé » : visibilité presque toujours `inconnue`.
- **Visibilité** (texte plié, sans accents) : « groupe public / public group / grupo publico » → `public` ;
  « groupe prive / private group / grupo privado » → `privé` ; sinon `inconnue`.
- **Membres** : « 12 k membres », « 1,2 k membres », « 3.4K members », « 1 M membres », « 12 mil membros » →
  texte brut + nombre estimé (12 000…).
- Un même groupe vu sous son nom personnalisé et sous son id numérique n'est pas reconnaissable sans ouvrir
  Facebook : il peut apparaître deux fois (`pages.py` ne compte ses publications qu'une fois à la consolidation).

### 5.4 Classement de chaque groupe

Dans l'ordre (premier qui s'applique) :

| Statut CSV | Règle | `groups.txt` |
|---|---|---|
| `lien de partage` | lien `share/g/` | rien |
| `déjà dans groups.txt` | id présent dans `groups.txt` de ce pays, **ligne active ou désactivée** (`# https://…`) | rien |
| `retiré de groups.txt (ajouté le …)` | ajouté par un lancement précédent, absent du fichier aujourd'hui | rien (jamais ré-ajouté) |
| `listé pour un autre pays (<code>)` | id dans `groups.txt`, `share_groups.txt` d'un autre pays (actif ou désactivé) | rien |
| `écarté : autre pays (<nom>)` | le **nom** du groupe cite un autre pays (mots entiers, noms + alias de `countries.py`) et pas ce pays | rien |
| `écarté : pas un groupe d'emploi` | ni le nom ni l'extrait ne contiennent un mot d'emploi (emploi, offre, recrut, job, travail, stage, carrière, vacancy, hiring, career, emprego, vaga, trabalho, opportunit…) | rien |
| `ajouté (désactivé : pas encore membre)` | tous les autres (public, privé ou inconnu — décision du 10/12/2026 ; avant : `ajouté (actif)` pour un public) | lien désactivé |

En `--preview` : « à ajouter (désactivé) », fichier non touché (l'état des recherches est
quand même enregistré : un lancement normal juste après ajoute sans refaire les recherches). Avec plusieurs pays,
un groupe trouvé pour deux pays va au premier traité ; le second le voit « listé pour un autre pays ». Le filtre « autre pays »
ne connaît pas les villes : un groupe « Emploi Dakar » trouvé pour la Côte d'Ivoire passe ; le CSV permet de le
repérer.

### 5.5 Captcha et profils

- **Deux profils Chrome distincts**, à la racine du projet :
  - `my_custom_profile_google` : connecté une fois à un compte Google avec `--login` (fenêtre visible,
    accounts.google.com, ENTRÉE dans le terminal). **Jamais effacé.** Utilisé en premier.
  - `my_custom_profile_google_anonyme` : **supprimé puis recréé vide** avant chaque ouverture (= cache et cookies
    effacés). Le script ne supprime jamais un autre dossier (nom exact vérifié, dossier sous la racine du projet).
- Tout profil dont le nom commence par `my_custom_profile_facebook` ou `my_custom_profile_whatsapp`, ou qui est
  un profil de scraping (`scrape_profiles.is_scraping_profile`), est **refusé** pour `--google-profile`.
- **Page de consentement** Google (« Avant d'accéder à Google… ») : « Tout accepter » cliqué ; ce n'est pas un
  captcha.
- **Captcha détecté** : adresse `google.com/sorry/`, formulaire `#captcha-form`, cadre reCAPTCHA, ou texte
  « trafic exceptionnel » / « unusual traffic ». Cycle :
  1. une tentative de case cochée (`sb.solve_captcha()`), 15 s, nouvelle vérification ; si la page de
     résultats est là, on continue ;
  2. sinon Chrome fermé, profil suivant : Google connecté → anonyme neuf → **pause `--captcha-pause`** →
     Google connecté → anonyme neuf → … ; la page en cours est refaite ;
  3. `--max-captchas` (4) blocages d'affilée **sans aucune page lue entre eux** → arrêt du pays et des suivants
     (Google bloque l'adresse IP), état, CSV et `groups.txt` écrits avec ce qui a été trouvé, code de sortie 1.
     Le compteur repart à zéro après chaque page lue.
- Profil Google absent (jamais connecté) : avertissement « connectez-le avec --login », alternance réduite au
  profil anonyme (recréé à chaque blocage, pause entre deux).
- Verrous : un seul `search_groups.py` à la fois (`fb.run_lock` sur
  `downloaded_files/facebook_group_search/.search_groups.lock`) ; verrou du profil Google ouvert
  (`profile_lock_path`), jamais deux Chrome sur un profil.
- Limite connue : le blocage de Google dépend surtout de l'**adresse IP** ; changer de profil aide parfois, pas
  toujours. `solve_captcha` est une tentative, sans garantie sur le reCAPTCHA de Google.

### 5.6 État et reprise

`downloaded_files/facebook_group_search/state_<code>.json` (écriture atomique, après chaque page) :

```json
{
  "groups": {"<id en minuscules>": {"group_id": "…", "url": "…", "name": "…", "visibility": "public",
             "members": "12 k membres", "members_count": 12000, "snippet": "…", "query": "…", "rank": 3,
             "first_seen": "…", "last_seen": "…", "added_at": "…", "added_as": "actif"}},
  "queries": {"<recherche>": {"pages_done": 3, "finished": true, "at": "…"}}
}
```

Une recherche terminée depuis moins de `--refresh-days` jours n'est pas refaite (`--fresh` pour la refaire) ;
une recherche interrompue reprend à sa page suivante. `added_at` est la mémoire de « déjà ajouté » : un groupe
retiré à la main n'est jamais ré-ajouté.

### 5.7 CSV

`downloaded_files/facebook_group_search/groupes_<code>.csv`, réécrit à la fin de chaque pays et à l'arrêt
(Ctrl+C compris), à partir de l'état. Séparateur `;`, encodage UTF-8 avec BOM (ouverture directe dans Excel en
français). Colonnes : `pays ; statut ; nom ; lien ; visibilite ; membres ; membres_nombre ; extrait ; requete ;
rang ; trouve_le ; ajoute_le`. Tri : à ajouter / ajoutés d'abord, puis par nombre de membres décroissant.

### 5.8 Ajout dans `groups.txt`

À la fin de chaque pays (et après un arrêt sur captcha ; pas sur Ctrl+C — le lancement suivant ajoute ce qui
manque, sans recherche si les recherches sont récentes). Fichier absent : créé avec l'en-tête de
`countries.LIST_HEADERS["groups"]`. Écriture : lecture (`utf-8-sig`), ajout en fin de fichier d'un bloc, saut de
ligne final garanti, écriture atomique (fichier temporaire + remplacement) ; aucune ligne existante modifiée.

```
# --- search_groups.py, recherche Google du 10/12/2026 : 2 groupe(s) ajouté(s) ---
# Offres d'emploi Côte d'Ivoire — groupe public · 12 k membres — pas encore membre (profil my_custom_profile_facebook)
https://www.facebook.com/groups/123456789/
# Emploi Abidjan — groupe privé · 3,4 k membres — pas encore membre (profil my_custom_profile_facebook) : rejoindre le groupe puis retirer le # de la ligne suivante
# https://www.facebook.com/groups/emploiabidjan/
```

Commentaire sur sa propre ligne (format lu correctement par `scraper.load_targets`, `countries.list_lines` et
`pages._listed_elsewhere`) ; nom ramené à une ligne. Profil = celui du pays dans `scrape_profiles.json`, sinon
`my_custom_profile_facebook`. Lien désactivé reconnu aux lancements suivants : ligne qui, une fois le `#` et les
espaces retirés, commence par une adresse de groupe.

Bilan imprimé : nombre de liens ajoutés (tous désactivés) et nombre de liens actifs, inchangé. (Avant le
10/12/2026 : avertissement quand des liens actifs étaient ajoutés à un pays qui n'en avait aucun — sans objet
depuis que rien n'est ajouté actif.)

### 5.9 Sortie terminal

Lignes `[INFO]` / `[CAPTCHA]` / `[WARN]` / `[ERREUR]` comme les autres scripts : recherche et page en cours,
groupes nouveaux par page, chaque blocage et bascule de profil, bilan par pays (trouvés, nouveaux, ajoutés
— désactivés —, écartés par raison, chemin du CSV) et récapitulatif final.

## 6. Validation

- Tests `facebook_script/test_search_groups.py` (unittest, sans réseau, sauf une fausse page dans Chrome
  headless) : lecture d'une fausse page de résultats (`test_data/fake_google_results.html` : liens directs et
  `/url?q=`, sous-domaines, `/posts/…`, `share/g/`, liens Facebook non-groupes, « | Facebook », membres et
  visibilité fr / en / pt) ; classement (§5.4) ; ajout dans un `groups.txt` temporaire (format, BOM, saut de
  ligne final, liens désactivés reconnus, autre pays, jamais de ré-ajout, `--preview` sans écriture) ; détection
  du captcha et du consentement sur de fausses pages ; alternance des profils avec un faux navigateur
  (ordre, profil anonyme supprimé et recréé, pause, arrêt après `--max-captchas`, remise à zéro du compteur) ;
  refus des profils Facebook / WhatsApp / de scraping.
- Sur le vrai Google : `--country cote_ivoire --preview`, lecture du CSV (noms, visibilité, membres, statuts) ;
  puis sans `--preview`, relecture de `groups.txt`, et `python facebook_script/countries.py` (le nombre de liens
  actifs du pays n'a pas changé : tout est ajouté désactivé).
- Résolution des liens `/goto` (ajouté le 10/12/2026) : vrai Chrome sans fenêtre sur un serveur local qui imite
  Google (302 vers facebook.com, page qui redirige en JavaScript, adresse intermédiaire contenant
  « facebook.com ») ; la règle `--host-resolver-rules` vérifiée sans jamais contacter Facebook.

## 7. Choix du concepteur (à corriger si besoin)

- Nom du script, dossier de sortie, nom des deux profils Google.
- Recherches par défaut (§5.2), 5 pages par recherche, 8-20 s entre deux pages, 15 min de pause après un
  blocage, arrêt après 4 blocages d'affilée, recherches refaites après 7 jours.
- Fenêtre visible par défaut (`--headless` pour s'en passer).
- Visibilité inconnue = traitée comme privée (lien désactivé).
- Filtres « pas un groupe d'emploi » et « autre pays » (CSV seulement, jamais dans `groups.txt`).
- Groupe d'un autre pays (même dans `share_groups.txt`, même désactivé) jamais ajouté.
- CSV `;` + UTF-8 avec BOM pour Excel.

## 8. Laissé au constructeur

- Repérage exact du bloc de résultat et de son extrait dans le HTML de Google (§5.3), à ajuster sur le vrai site.
- Liste exacte des ids Facebook qui ne sont pas des groupes, des mots d'emploi et des libellés de consentement.
- Documentation dans `CLAUDE.md` (nouvelle section « Recherche Google de groupes »).
