# Publication automatique des offres dans les chaînes WhatsApp

Date : 04/12/2026 — statut : **validée par l'utilisateur le 08/12/2026** (choix du §7 acceptés tels quels).

## 1. Intention

Publier automatiquement, **toutes les 8 heures**, les nouvelles offres WipWork de chaque pays dans la ou les
**chaînes WhatsApp** (WhatsApp Channels) de ce pays, **une publication par offre**, chacune avec **son
affiche**. Le but : toucher les abonnés WhatsApp en plus des groupes Facebook, sans travail manuel.

Le partage actuel (`facebook_script/post_groups.py`, groupes **Facebook**, PM2 `fb-share-groups` une fois par
jour à 8 h) reste **intact** : ni son code, ni son horaire, ni ses profils ne changent. Le texte de départ
parlait de « groupes WhatsApp toutes les 8 h » : il n'existe aucun partage WhatsApp dans le projet. C'est le
partage Facebook que l'utilisateur désignait, et il a confirmé (04/12/2026) : un **script séparé** pour les
chaînes WhatsApp.

## 2. Objectifs, non-objectifs, anti-objectifs

**Objectifs**
- Toutes les 8 h, pour chaque pays qui a au moins une chaîne configurée : récupérer les offres du pays,
  garder celles jamais publiées dans **cette** chaîne, publier chacune avec son affiche.
- Choix de l'utilisateur : **une publication par offre**, une affiche et un texte court avec le lien de l'offre.
- Jamais deux fois la même offre dans une même chaîne : ni la même offre (`id`), ni une republication (même
  `share.offer_key` : entreprise + intitulé + lieu).
- Une chaîne en échec n'empêche pas les autres de publier. Une offre en échec n'empêche pas les offres
  suivantes de la même chaîne de partir.
- Totalement indépendant du partage Facebook : autre script, autre tâche PM2, autre profil Chrome, autres
  fichiers de suivi.

**Non-objectifs**
- Publier dans des **groupes** WhatsApp (pas demandé).
- Changer le partage Facebook, en particulier sa fréquence. Le passer à toutes les 8 h triplerait les
  publications, alors que Facebook a déjà limité un compte à environ 56 publications par jour (03/11/2026).
- Créer les chaînes, gérer leurs abonnés ou leurs administrateurs : c'est fait à la main dans WhatsApp.

**Anti-objectifs** (ce qui serait un échec même si « ça marche »)
- Toucher au partage Facebook ou le ralentir : profil partagé, verrou commun, fichier de suivi commun.
- Inonder une chaîne : au premier lancement, publier les ~700 offres actives d'un coup.
- Publier une offre en double, par exemple après un plantage entre l'envoi et l'écriture du suivi.
- Publier dans la mauvaise chaîne : une offre d'un pays dans la chaîne d'un autre, ou une chaîne homonyme.
- Publier une offre sans son visuel.

## 3. Faisabilité (vérifiée le 04/12/2026)

- L'**API officielle** de Meta (WhatsApp Business Cloud API) ne permet pas de publier dans une chaîne.
- Il existe deux autres voies non officielles : les bibliothèques qui parlent le protocole WhatsApp (Baileys,
  Node.js : envoi à `<id>@newsletter`, envoi d'images vers une chaîne documenté seulement dans des versions
  modifiées par des tiers) et les passerelles payantes (Whapi.Cloud).
- **WhatsApp Web** permet à un administrateur de publier dans sa chaîne (texte + photo). Le piloter dans Chrome
  avec SeleniumBase en mode CDP, comme `post_groups.py` pour Facebook, est **faisable**. Deux points restent à
  confirmer sur le vrai WhatsApp Web, en tout premier (voir §9) :
  1. l'envoi d'une photo avec légende dans une chaîne depuis WhatsApp Web ;
  2. le fonctionnement sans fenêtre (headless) : WhatsApp Web peut refuser un Chrome headless (agent
     utilisateur `HeadlessChrome`).
- Toute automatisation est contraire aux conditions de WhatsApp. Risque de blocage du numéro : utiliser un
  **numéro dédié**, pas un numéro personnel.

## 4. Approches envisagées

| | Approche | Pour | Contre |
|---|---|---|---|
| **A** | **WhatsApp Web piloté dans Chrome (SeleniumBase, mode CDP)** | méthode déjà utilisée par le projet, gratuit, Python seul, réutilise affiches / clics CDP / envoi de fichiers / verrous | dépend de l'interface de WhatsApp Web (libellés à ajuster quand elle change) ; Chrome ~500 Mo pendant le passage |
| B | Baileys (Node.js) | sans navigateur, léger | nouveau langage et nouvelle bibliothèque ; images vers une chaîne non documentées en amont ; cassé à chaque changement de protocole ; client non officiel plus souvent bloqué |
| C | Passerelle payante (Whapi.Cloud…) | code simple, envoi d'images vers une chaîne documenté | abonnement ; session et numéro confiés à un tiers ; tout aussi non officiel |

**Choix de l'utilisateur (04/12/2026) : A.**

## 5. Conception

### 5.1 Fichiers

- `whatsapp_script/channels.py` : nouveau script (point d'entrée). Les modules `wa_*.py` à côté (réglages,
  suivi, sélection, affiche, WhatsApp Web) : découpage fixé par le plan
  `docs/superpowers/plans/2026-12-08-chaines-whatsapp.md`.
- `whatsapp_script/channels.json` : réglages (§5.2).
- `whatsapp_script/test_*.py` : tests (§8).
- Sorties dans `downloaded_files/whatsapp_share/` : suivi, affiches, captures d'échec, verrou, pause du compte.
- `ecosystem.config.js` : nouvelle app PM2 `wa-share-channels` (§5.9). Les deux apps existantes ne changent pas.
- `CLAUDE.md` : nouvelle section « Script WhatsApp — chaînes ».

**Aucun fichier de `facebook_script/` n'est modifié.** Le script ajoute `facebook_script/` à `sys.path` et
**réutilise en lecture** :
- `share` : `fetch_offers`, `offers_for_country`, `select_offers`, `offer_key`, `offer_url`, `owner_name`,
  `_location`, `_shown`, `deadline`, `missions_and_profile`, `hashtags`, `load_excluded_owners`,
  `EXCLUDED_OWNERS_FILE`, `_write_json_atomic`, `_fold` ;
- `visuals` : `find_chrome`, `_render`, `LOGO_FILE`, `WIDTH`/`HEIGHT` (même rendu par Chrome headless,
  profil temporaire) ;
- `countries` : `find_country`, `CountryProfile` (`lang`, `label`, `offers_api_name`, `name`) ;
- `scraper` : `run_lock`, `RunAlreadyActive`, `close_orphan_chromes`, `_reset_profile_exit_state`,
  `_activate_cdp_mode` (avec `_answer_js_dialogs`), `_cdp_send`, `_run_js`, `CdpTimeout`.

Les petites fonctions de clic et de frappe CDP (`post_groups._click`, `_press`) : les importer de
`post_groups` ou les recopier (une quinzaine de lignes). C'est au choix du développeur, tant que
`post_groups.py` n'est pas modifié.

### 5.2 Réglages : `whatsapp_script/channels.json`

```json
{
  "_aide": ["..."],
  "defaults": {
    "profile": "my_custom_profile_whatsapp",
    "max_posts_per_run": 20,
    "max_age_days": 2
  },
  "countries": {
    "madagascar": {
      "channels": [
        {"name": "WipWork Emploi Madagascar", "link": "https://whatsapp.com/channel/0029Va..."}
      ]
    },
    "cameroun": {
      "channels": [{"name": "WipWork Emploi Cameroun", "link": ""}],
      "max_posts_per_run": 10
    }
  }
}
```

- Clé de pays = code accepté par `countries.find_country` (code, nom, ISO3). Un pays inconnu arrête le script
  avec un message, avant toute publication.
- Un pays est actif dès qu'il a au moins une chaîne. Il peut en avoir plusieurs.
- `name` est obligatoire : c'est le nom exact de la chaîne dans WhatsApp, et il est vérifié avant chaque
  publication. `link` (lien d'invitation) est facultatif et sert à ouvrir la chaîne si WhatsApp Web le permet
  (§5.5).
- Une même chaîne (même `link`, ou même nom plié) listée pour deux pays : ignorée dans les deux, `[ERREUR]` à
  chaque lancement. C'est la règle déjà appliquée aux groupes Facebook.
- `profile` : par défaut **un seul compte WhatsApp**, administrateur de toutes les chaînes. Un pays peut avoir
  son propre profil (chaînes d'un autre numéro). Un nom de profil qui commence par
  `my_custom_profile_facebook` est **refusé** : un profil Facebook n'est jamais ouvert par ce script.
- `api_name` (facultatif) : paramètre pays de l'API WipWork. Par défaut `CountryProfile.offers_api_name`.
- La ligne de commande l'emporte sur le fichier. Fichier illisible = arrêt avec message, jamais réécrit.

### 5.3 Sélection des offres d'une chaîne

1. Offres du pays : `share.fetch_offers(api_url, api_name)` puis `share.offers_for_country` (lues une fois par
   pays et par passage, pour toutes ses chaînes). API illisible = pays sauté (`[ERREUR]`), les autres
   continuent.
2. `share.select_offers(offers, state_de_la_chaîne, excluded_owners, min_days_left=1, today,
   include_prepared=False)` : offres actives, publiques, approuvées, hors comptes de test et
   `share_excluded_owners.txt`, valides encore au moins 1 jour, sans doublon, jamais publiées dans cette chaîne
   (`id` ou `offer_key`), les plus récentes d'abord.
3. **Fenêtre d'âge** : seulement les offres créées (`createdAt`) depuis au plus `max_age_days` jours (défaut 2,
   `0` = sans limite). C'est ce qui empêche d'envoyer tout le stock au premier lancement.
4. **Plafond** : au plus `max_posts_per_run` offres (défaut 20) par chaîne et par passage. Le reste attend le
   passage suivant tant qu'il est dans la fenêtre d'âge. Une offre sortie de la fenêtre sans avoir été publiée
   est comptée dans le récapitulatif (« trop ancienne »).
5. **Ordre de publication** : on prend les N plus récentes, puis on les publie de la plus ancienne à la plus
   récente, pour que la chaîne se lise dans l'ordre chronologique.

### 5.4 Affiche et texte d'une offre

**Affiche** : 1080x1350, aux couleurs des affiches Facebook (bleu marine, orange, bleu clair, logo
`assets/wipwork_logo.png`), **une offre par affiche** :
- en-tête : logo, « OFFRE D'EMPLOI » (« URGENT » si `urgent`) ;
- intitulé en grand (sur 3 lignes au plus, puis « … ») ;
- entreprise, lieu, contrat, expérience (champs à valeur par défaut non affichés, comme `share._shown`),
  « Valable jusqu'au JJ/MM/AAAA » ;
- jusqu'à 4 missions (`share.missions_and_profile`) ;
- pied : « Postulez sur wipwork.com ».

La page HTML est rendue en PNG par `visuals._render` (Chrome headless, profil temporaire) dans
`downloaded_files/whatsapp_share/posters/<date>/<chaîne>_<offer id>.png`. Les dossiers de plus de 3 jours sont
supprimés. Textes en fr / en / pt selon `CountryProfile.lang`.

**Pas d'affiche = pas de publication.** Si le rendu échoue, l'offre n'est pas publiée ni marquée : elle est
retentée au passage suivant. Exigence de l'utilisateur : chaque offre part avec son visuel.

**Légende** (texte sous l'image), dans la langue du pays :

```
📢 DRIVER MENTOR (H/F)
🏢 IOSTC — 📍 Borosy à Talatamaty
📄 CDI · ⏳ jusqu'au 03/01/2027
👉 https://www.wipwork.com/jobs/driver-mentor-h-f-mamx8a38zu65
#emploi #recrutement #Madagascar #Transport
```

Le lien vient de `share.offer_url`, les hashtags de `share.hashtags(country, [offer], lang)`, et « 🚨 URGENT — »
est ajouté devant l'intitulé si `urgent`. Les lignes absentes sont omises.

### 5.5 Publication dans WhatsApp Web

Un Chrome par profil pour toutes ses chaînes, pays après pays. Les libellés et sélecteurs exacts sont à relever
sur le vrai WhatsApp Web (§9). Ce qui suit fixe le comportement attendu, pas les sélecteurs.

1. **Session** : ouvrir `https://web.whatsapp.com`, attendre la liste des discussions. QR code affiché = session
   perdue → arrêt des chaînes de ce profil (« reconnectez avec `--login` »).
2. **Ouvrir la chaîne** : par son lien si WhatsApp Web l'ouvre, sinon par l'onglet « Chaînes » et le nom.
   **Vérifier** que le titre affiché correspond exactement à `name` (texte plié) et qu'une zone de saisie
   d'administrateur est présente. Chaîne introuvable → `channel_not_found` ; pas de zone de saisie →
   `not_admin`. Dans les deux cas, capture d'écran, chaîne sautée, les autres continuent.
3. **Joindre l'affiche** : bouton « Joindre » puis « Photos et vidéos ». Le champ `input[type=file]` est
   rempli par CDP (`DOM.setFileInputFiles`), avec le sélecteur de fichiers du système intercepté
   (`Page.setInterceptFileChooserDialog`), comme `post_groups.attach_images`. Attendre l'aperçu de l'image.
4. **Légende** : saisie dans le champ de légende de l'aperçu. **Piège** : dans WhatsApp, Entrée **envoie** ;
   un saut de ligne se fait avec **Maj+Entrée**. Coller (événement `paste`) ou taper ligne par ligne avec
   Maj+Entrée. Vérifier le texte saisi (même tolérance que `post_groups._text_matches`) **avant** d'envoyer.
5. **Marqueur** : écrire `publishing` dans le suivi (§5.6) **avant** le clic sur « Envoyer ».
6. **Envoyer**, puis confirmer : l'aperçu se ferme et le dernier message de la chaîne contient une image et le
   début de la légende. Statut « envoyé » (coche) attendu jusqu'à 60 s → `posted`. Message visible mais
   toujours en attente (horloge) → `unknown`, l'offre est marquée publiée quand même (mieux vaut rater une
   publication que la doubler). Aucun message visible → échec, rien marqué.
7. **Pause** aléatoire de 60 à 120 s entre deux publications (`--delay-min` / `--delay-max`), y compris d'une
   chaîne à l'autre.

Tous les clics et toutes les touches passent par CDP `Input.dispatch*` (événements `isTrusted`), et toute
commande Chrome par `scraper._cdp_send` / `_run_js` (délai `CDP_TIMEOUT`).

### 5.6 Suivi : `downloaded_files/whatsapp_share/channel_posts_<code pays>.json`

```json
{
  "<clé de chaîne>": {
    "name": "WipWork Emploi Madagascar",
    "link": "https://whatsapp.com/channel/0029Va...",
    "last_post_at": "2026-12-04T14:21:07",
    "posted": {
      "<offer id>": {"key": "<offer_key>", "title": "DRIVER MENTOR (H/F)", "status": "posted", "at": "..."}
    },
    "history": [{"at": "...", "offer_id": "...", "status": "posted|unknown|failed|...", "error": "..."}]
  }
}
```

- Clé de chaîne : code du lien d'invitation s'il existe, sinon nom plié. Renommer la chaîne dans
  `channels.json` sans changer le lien garde donc son suivi.
- `posted` : seules les offres `posted` / `unknown` / `publishing` y entrent, et ce sont elles qui sont exclues
  de la sélection. Un échec ne marque rien.
- `history` : les 300 dernières tentatives.
- Écriture atomique (`share._write_json_atomic`) **après chaque offre**.
- **Reprise après plantage** : au démarrage, toute entrée `publishing` devient `unknown` (offre considérée
  publiée), avec une ligne `[WARN]`.

### 5.7 Erreurs : ce qui arrête quoi

| Situation | Portée | Effet |
|---|---|---|
| Rendu de l'affiche, pièce jointe, légende, envoi non confirmé | **l'offre** | `failed` dans `history`, capture `debug/<chaîne>_<offer>.png` + `.json`, offre non marquée (retentée au passage suivant) ; offre suivante |
| 3 échecs d'offre d'affilée dans une chaîne | **la chaîne** | chaîne arrêtée pour ce passage ; chaîne suivante |
| Chaîne introuvable / pas administrateur | **la chaîne** | `channel_not_found` / `not_admin`, capture, chaîne suivante |
| API des offres illisible pour un pays | **le pays** | pays sauté ; pays suivant |
| Session perdue (QR code), Chrome qui ne répond plus deux fois de suite, profil occupé | **le profil** | ses chaînes restantes sautées ; les chaînes d'un autre profil continuent |
| Message de restriction ou de blocage de WhatsApp (libellés à relever, §9) | **le profil** | arrêt + **pause de 24 h** du profil dans `account_block.json` (passages suivants sautés avant d'ouvrir Chrome ; `--retry-blocked` pour passer outre) |
| Ctrl+C | tout | arrêt propre, Chrome fermé, suivi déjà écrit conservé |

En fin de passage, un récapitulatif par chaîne (publiées, échecs, restantes, trop anciennes). Code de sortie
**0** si tout s'est bien passé, **1** dès qu'une chaîne, un pays ou un profil a échoué (visible dans PM2).

### 5.8 Profil, verrous et cohabitation

- Profil Chrome `my_custom_profile_whatsapp` (racine du projet, comme les autres), créé au premier `--login`.
  Jamais un profil Facebook (§5.2).
- Verrou de lancement `downloaded_files/whatsapp_share/.channels.lock` (`scraper.run_lock`) : deux passages
  simultanés refusés, le second s'arrête aussitôt avec un message (pas d'attente).
- Verrou du profil `downloaded_files/whatsapp_share/.profile_<nom>.lock`, tenu de l'ouverture à la fermeture
  de Chrome. Au démarrage, `scraper.close_orphan_chromes` + `_reset_profile_exit_state` comme pour Facebook.
- Rien n'est partagé avec `post_groups.py` ni `pages.py` (fichiers, verrous, profils). Les deux peuvent tourner
  en même temps : ~500 Mo de plus, à surveiller sur le serveur de 8 Go pendant `daily-scraper` (§5.9).

### 5.9 Planification (PM2)

Nouvelle app `wa-share-channels` dans `ecosystem.config.js` :
`whatsapp_script/channels.py`, `autorestart: false`, `cron_restart: "0 7,15,23 * * *"` (heure du serveur,
UTC+4), soit **6 h, 14 h et 22 h à Madagascar**. Journaux `logs/wa-share-channels.{out,err}.log`.

Ces horaires évitent le démarrage de `daily-scraper` (19 h serveur, Chrome de 5 à 7 Go). Avec ~13 offres par
chaîne et 60 à 120 s de pause, une chaîne prend environ 25 min. Au-delà de 6 à 8 chaînes, le passage de 15 h
pourrait chevaucher `daily-scraper` : il faudra alors décaler les horaires.

### 5.10 Ligne de commande

```bash
python whatsapp_script/channels.py --login               # fenêtre visible : scanner le QR code, puis ENTRÉE
python whatsapp_script/channels.py --preview             # par chaîne : offres retenues, légendes, affiches générées ; rien publié ni marqué
python whatsapp_script/channels.py                       # publie dans toutes les chaînes configurées (= PM2)
python whatsapp_script/channels.py --country madagascar  # un pays (--countries a,b aussi)
python whatsapp_script/channels.py --max-posts 3 --assisted   # fenêtre visible, ENTRÉE avant chaque envoi (1er essai)
python whatsapp_script/channels.py --visible             # automatique, fenêtre visible
python whatsapp_script/channels.py --max-age-days 0      # sans fenêtre d'âge
python whatsapp_script/channels.py --retry-blocked       # ignore la pause de 24 h d'un profil
python -m unittest discover -s whatsapp_script -v        # tests
```

Par défaut, le script tourne sans fenêtre (comme `post_groups.py`), sous réserve du point 4 du §9. Les profils
passent l'un après l'autre ; pour chaque profil, ses pays, puis leurs chaînes, dans l'ordre du fichier.

Autres options : `--delay-min`, `--delay-max`, `--settings-file`, `--api-url` (`WIPWORK_OFFERS_API_URL`),
`--site-url` (`WIPWORK_SITE_URL`). Sans terminal (PM2), aucune question n'est jamais posée : ce qui en
demanderait une (session perdue) arrête le profil avec un message.

Âge d'une offre : `createdAt` (UTC) comparé à l'heure actuelle, en jours entiers.

## 6. Décisions de l'utilisateur

- 04/12/2026 : script **séparé** pour les chaînes WhatsApp ; le partage Facebook n'est pas touché.
- 04/12/2026 : **une publication par offre**, chacune avec son affiche, plafonnée par passage (le surplus part
  au passage suivant).
- 04/12/2026 : approche **A**, WhatsApp Web piloté dans Chrome.
- 08/12/2026 : chaque chaîne est écrite sous **son pays** et ne reçoit que les offres de ce pays ; seulement les **nouvelles** offres (fenêtre de 2 jours), jamais le stock déjà en ligne.

## 7. Choix laissés au développeur, ou faits par l'auteur de ce document

Choix de l'auteur, à confirmer en relisant :
- fenêtre d'âge de 2 jours, plafond de 20 publications par chaîne et par passage, pause de 60 à 120 s ;
- horaires 6 h / 14 h / 22 h (heure de Madagascar) ;
- un seul compte WhatsApp pour toutes les chaînes par défaut ;
- affiche obligatoire (pas de repli texte seul) ;
- publication dans l'ordre chronologique ;
- `unknown` (horloge) compté comme publié ;
- pause de 24 h du profil sur un message de blocage.

Laissés au développeur : sélecteurs et libellés de WhatsApp Web, mise en page fine de l'affiche, import ou
copie des petites fonctions CDP de `post_groups.py`.

## 8. Tests

Sans réseau ni WhatsApp (`unittest`, comme `facebook_script/test_*.py`) :
- sélection : dédoublonnage par chaîne (`id` et `offer_key`), fenêtre d'âge, plafond, ordre de publication,
  offres d'un autre pays écartées ;
- suivi : `publishing` → `unknown` au démarrage, écriture après chaque offre, `history` borné ;
- isolation des erreurs avec un faux `publish_offer` : échec d'une offre → offre suivante ; 3 échecs → chaîne
  suivante ; session perdue → chaînes du profil sautées, celles d'un autre profil publiées ; code de sortie 1 ;
- réglages : pays inconnu, profil Facebook refusé, chaîne listée pour deux pays ;
- légendes fr / en / pt, champs absents omis, « URGENT » ;
- HTML de l'affiche : intitulé long tronqué, caractères spéciaux échappés.

Puis une **fausse page WhatsApp Web locale** (liste de chaînes, titre, zone de saisie, bouton « Joindre »,
champ fichier, aperçu avec légende où Entrée envoie, message envoyé avec horloge puis coche), pilotée en
headless par le vrai code de publication.

## 9. À vérifier sur le vrai WhatsApp Web, avant tout le reste

Première tâche du plan, avec un numéro dédié et une chaîne de test :
1. `--login` : connexion par QR code, session gardée après fermeture et réouverture de Chrome ;
2. ouverture d'une chaîne par son lien, sinon par l'onglet « Chaînes » ;
3. envoi d'une photo + légende sur plusieurs lignes, en mode `--assisted` ;
4. fonctionnement **sans fenêtre** ; sinon, faire tourner PM2 avec `--visible` (le serveur Windows a une
   session de bureau) ;
5. relever les libellés réels (« Joindre », « Envoyer », titre de la chaîne, horloge / coche, messages de
   restriction) et les écrire dans le script.

Mise en service : un passage `--assisted --max-posts 3` sur une chaîne, puis `--preview` sur tous les pays,
puis activation de l'app PM2.
