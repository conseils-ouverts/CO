# Conseils ouverts — documentation technique

Fonctionnement détaillé du projet : flux de traitement, organisation du code, sources, base de
données. Pour installer, ajouter une séance ou déployer, voir d'abord le [README](../README.md).

Initiative citoyenne pour explorer facilement ce qui se dit et se décide dans les conseils de
huit collectivités (Métropole et Ville de Lyon, de Lille, de Nantes et de Toulouse) : vidéos des
séances, délibérations, procès-verbaux, votes de chaque élu. Voir « Plusieurs collectivités ».

Posture : **apolitique, factuelle, pédagogique, sourcée**. Tout contenu produit ou résumé
par la plateforme renvoie à sa source (page du PV, document Agora, instant de la vidéo).

## Le flux de traitement

### Trois niveaux de publication

Les documents d'une séance arrivent en trois temps. Le flux suit ce rythme : chaque niveau
complète le précédent, **sans rien effacer de ce qu'il a produit**.

| Niveau | Quand | Publié | Ce que la plateforme peut montrer |
|---|---|---|---|
| **1 · Ordre du jour et vidéo** | le jour de la séance | ordre du jour (PDF Agora), vidéo | liste des rapports (rubriques, commissions, services), vidéo ; repères dans la vidéo si elle a un texte horodaté |
| **2 · Délibérations et compte-rendu** | J+2 environ | délibérations (PDF), annexes, compte-rendu | textes définitifs, date de publication, commission, communes, rapporteur, liste d'appel, chapitres provisoires, moments crousti provisoires |
| **3 · Procès-verbal** | plusieurs mois après | PV | débats (qui a dit quoi), votes nominatifs, résultats, chapitres exacts, moments crousti |

Ce que « sans rien effacer » veut dire concrètement : un rapport de l'ordre du jour devient
une délibération publiée (même numéro, titre définitif) ; un champ renseigné au niveau 2
(commission, rapporteur…) est gardé au niveau 3 ; la liste d'appel des délibérations est
complétée par le PV (groupe, pouvoir) ; un élu connu par son initiale reçoit son prénom ; les
repères tirés de la transcription restent à côté des chapitres exacts. La vue SQL
`seance_niveau` donne le niveau atteint par chaque séance.

```bash
.venv/bin/python -m traitement niveau 1 2026-09-28     # jour de la séance
.venv/bin/python -m traitement niveau 2 2026-04-22     # délibérations publiées
.venv/bin/python -m traitement niveau 3 2025-12-15     # PV publié (équivaut à « tout »)
```

Relancer un niveau inférieur après un niveau supérieur est sans risque (il ne fait que
compléter). Cas réels au 28 septembre 2026 : 28/09/2026 au niveau 1 (ordre du jour, vidéo
privée), 22/04/2026 au niveau 2, 15/12/2025 au niveau 3.

### Les étapes

La veille continue (étape 0) enregistre les lives ; le flux de onze étapes numérotées est
lancé à la main, à l'un des trois niveaux. Chaque étape lit ce que produisent les précédentes
(fichiers de la séance, base SQLite), peut être relancée seule et est inscrite dans un
journal. Une étape réservée à un niveau supérieur est ignorée.

```mermaid
flowchart LR
    V["0 · Enregistrement<br/>des lives<br/><small>enregistrement/, en continu</small>"]
    A[(Agora)] & Y[(YouTube)] & V --> S1["1 · Sources"]
    S1 -- "fichiers de la séance" --> S2["2 · Import"]
    S2 --> S3["3 · Procès-verbal<br/><small>niveau 3</small>"]
    S2 --> S4["4 · Transcription"]
    S3 --> S4
    C[/"classements/*.csv"/] --> S5["5 · Classement"]
    S2 --> S5
    S4 --> S6["6 · Chapitrage"]
    S5 --> S6
    S4 --> S7["7 · Moments crousti<br/><small>niveau 2</small>"]
    N[(Presse<br/>Google Actualités)] & S2 & S4 --> S8["8 · Moments clés<br/><small>niveau 2</small>"]
    S3 & S4 & S2 --> S9["9 · Indexation"]
    M[(Modèle de langue)] & S4 --> S10["10 · Résumé"]
    S6 & S7 & S8 & S9 & S10 --> P["Plateforme<br/><small>api/ et front/</small>"]
    S3 & S2 --> S11["11 · Nettoyage<br/><small>PDF supprimés une fois lus</small>"]
```

| N° | Étape | Dès le niveau | Fichier | Produit |
|---|---|---|---|---|
| 0 | Enregistrement des lives | — | `enregistrement/` (programme autonome, serveur) | `donnees/enregistrements/*.mp4` |
| 1 | Sources | 1 | `etapes/etape_01_sources.py` | niveau 1 : ordre du jour, vidéo (enregistrement de la veille rangé dans la séance, sinon YouTube), sous-titres ; niveau 2 : + délibérations, annexes, CR ; niveau 3 : + PV |
| 2 | Import | 1 | `etapes/etape_02_import.py` | séance ; rapports de l'ordre du jour ; délibérations publiées, en-tête des PDF, liste d'appel ; documents (texte) ; vidéos |
| 3 | Procès-verbal | 3 | `etapes/etape_03_proces_verbal.py` | élus, groupes, sections, prises de parole, scrutins, votes nominatifs, rectifications |
| 4 | Transcription | 1 | `etapes/etape_04_transcription.py` | texte horodaté de la vidéo (`sous_titre`), repères (`repere`) ; niveau 3 : instant de chaque prise de parole (`intervention_video`) |
| 5 | Classement | 1 | `etapes/etape_05_classement.py` | `classement`, `deliberation_thematique` (depuis `classements/<instance>_<date>.csv`) |
| 6 | Chapitrage | 1 | `etapes/etape_06_chapitrage.py` | chapitres provisoires (repères) ou exacts (PV) ; `chapitres/*.txt` |
| 7 | Moments crousti | 2 | `etapes/etape_07_moments.py` | `moment`, `moment_elu` |
| 8 | Moments clés | 2 | `etapes/etape_08_moments_cles.py` | `article`, `impact`, `moment_cle` ; cache `presse/<numero>-<empreinte>.xml` |
| 9 | Indexation | 1 | `etapes/etape_09_indexation.py` | index de recherche plein texte (FTS5) |
| 10 | Résumé | 1 | `etapes/etape_10_resume.py` | `resume` (1 à 4 paragraphes) ; cache des faits `resume/<empreinte>.json` |
| 11 | Nettoyage | 1 | `etapes/etape_11_nettoyage.py` | PDF de la séance supprimés une fois lus (`supprime_le` dans le manifeste) |

**Les PDF ne restent sur le disque que le temps du traitement.** Une fois lus (importés par
l'étape 2, et pour le PV lus sans erreur par l'étape 3), l'étape 11 les supprime ; la base garde
leur texte, leur empreinte (sha256), leur taille et leur nombre de pages, et le site renvoie au
document sur le site de la collectivité (`document.url_source`, page du PV comprise :
`#page=N`). Un ancien lien `/fichiers/…pdf` est redirigé vers la source. L'étape 1 ne
retélécharge pas un PDF supprimé, et les étapes 2 et 3 gardent ce qu'elles en avaient tiré
(l'étape 3 est alors « ignorée : PV déjà lu »). Pour relire un PDF après une amélioration de
la lecture (harmonisation…), `--force` le retélécharge, aux étapes 1, 2 ou 3 :
`niveau 3 DATE --depuis 2 --force` ; l'étape 11 le supprime ensuite. `--garder-pdf` garde les
PDF (mise au point d'une lecture). Le cache de l'OCR (`pv.ocr.json`) est gardé : relire un PV
ne refait pas l'OCR. Limite : si la collectivité retire ou déplace un document, le lien
casse ; le texte reste en base, et l'empreinte permet de reconnaître une copie retrouvée.

Une étape qui n'a rien à faire est **ignorée** sans interrompre le flux, en le disant : pas
de texte pour la vidéo (étape 4), pas de fichier de classement (étape 5), ni PV ni repères
(étape 6), pas de transcription ou pas de modèle de langue configuré (étape 10). Une étape en
**erreur** arrête le flux.

### Résumé de la séance

Dès que la vidéo a un texte (étape 4), l'étape 10 fait écrire par le modèle de langue (le même
que pour le classement, `traitement/outils/llm.py` : variables `LLM_URL`, `LLM_CLE`, ou à défaut
le fichier `~/.config/conseils-ouverts/llm.env`) un résumé de 1 à 4 paragraphes : décisions,
points clés des débats, positions des groupes et de l'exécutif. En deux temps : la vidéo est
découpée en extraits de 30 min dont le modèle relève au plus 6 faits, puis il rédige à partir
de ces faits et, dès qu'elles sont publiées, des données officielles sur les dossiers marquants
(moments clés, votes partagés, dossiers débattus ou amendés, vœux : résultat, montant, auteurs et
sort des amendements, vote des groupes). Le nombre de paragraphes suit le nombre de délibérations
et de moments clés, et la durée de la séance (`nb_paragraphes`).
Le résumé est donc refait aux niveaux 2 et 3, quand ces données s'ajoutent.
Consignes : faits seulement, aucun adjectif qui qualifie, verbes neutres, positions attribuées à
l'exécutif ou à un groupe nommé (jamais au nom d'un élu, souvent mal reconnu par la
transcription), critique et réponse rapportées ensemble, rien d'inventé ; un lexique
(`INTERDITS`) fait réécrire un résumé qui contient « houleux », « la droite »…

Attribution des positions (le point faible d'une transcription sans orateurs) :
- les noms de groupes que Whisper déforme de façon connue sont rétablis avant le relevé (`DEFORMATIONS`,
  « Ronson » pour « Rhône et Saône » ; à compléter au fil des séances) ;
- le modèle reçoit les groupes et leurs élus à la date de la séance (table `appartenance`) pour
  reconnaître l'orateur que la présidence appelle, et note le dossier en discussion pour chaque fait ;
- un groupe hors de la liste officielle, ou un parti cité à sa place, fait réécrire le résumé ;
- une relecture par le modèle confronte chaque phrase aux faits et aux données officielles ; une phrase
  non étayée est réécrite, puis retirée en dernier recours ;
- avant le PV, une position de vote est toujours une annonce (« a annoncé son abstention »).

L'étape est numérotée 10 bien qu'elle serve dès le niveau 1 : le numéro est l'ordre d'exécution, et
le résumé lit les moments clés (8) et le score de division calculé à l'indexation (9).
Le résumé n'est refait que si ses entrées ou les consignes changent (empreinte ;
`VERSION_REDACTION` pour refaire la rédaction, `VERSION` pour refaire aussi le relevé des faits).
Mesure : ≈ 10 s par extrait de 30 min au premier passage, puis ≈ 10 à 60 s par rédaction (relecture comprise).
`python -m traitement resume <date>` l'affiche.

### Transcription de la vidéo

Le texte horodaté de la vidéo sert aux repères (niveaux 1 et 2) et à la synchronisation avec
le PV (niveau 3). Il vient, par ordre de préférence :

1. des **sous-titres automatiques de YouTube**, téléchargés à l'étape 1 ;
2. d'une **transcription Whisper** déjà faite : cache `video/<id>.whisper-small.json` (faite
   sur le serveur) ou `video/<id>.whisper-large-v3-turbo.json` (archives 2020-2026, voir
   « Archives » plus bas) ;
3. d'une transcription locale à faire, **seulement avec l'option `--transcrire`**, et si
   faster-whisper est installé (`pip install -r requirements-transcription.txt`, ≈ 450 Mo,
   plus le modèle « small », ≈ 480 Mo).

La transcription locale est indispensable quand la vidéo n'a plus de sous-titres : la
Métropole rend la vidéo privée **moins d'une minute** après la fin du live (constaté le 28
septembre 2026), et YouTube ne fournit pas de sous-titres pendant un live ni n'a le temps de
les générer ensuite. Mesures sur un VPS à 4 vCPU pour une séance de 7 h 30 : modèle « small »
≈ 1 h 20 (« base » ≈ 30 min) ; sur 10 min de séance, « small » retrouve 46 % des mots du PV
comme points d'ancrage (sous-titres YouTube : 49 %), avec les mêmes horodatages à 0,1 s près.
À lancer de préférence la nuit qui suit la séance, sur le serveur où se trouve
l'enregistrement : `niveau 1 <date> --transcrire`.

**Vidéos Vodalys** (Ville de Lille, Ville de Nantes : réglage `vodalys` de `collectivites.toml`,
`sources/vodalys.py`). La page d'archives du client Vodalys donne les séances ; l'étape 1 garde le
descripteur de la vidéo (`video/vodalys-<client>-<uid>.info.json` : flux HLS, durée, chapitres de
Vodalys) et l'étape 2 l'inscrit (`video.origine = 'vodalys'`, `video.flux`). La vidéo n'est pas
copiée : le site la lit depuis le flux de Vodalys (lecture HLS du navigateur, sinon hls.js de
`front/vendor/`), ce qu'autorise la politique de sécurité d'Apache (`connect-src` : hébergeurs
listés dans `vodalys.HOTES`, `media-src blob:`). Avec `--transcrire`, l'étape 4 télécharge la seule
piste audio (≈ 60 Mo par heure ; flux complet chez vod.streamakaci.tv), la transcrit avec Whisper
et l'efface ; le suivi automatique transcrit ainsi les nouvelles séances (≈ 0,3 fois la durée de la
séance sur le serveur à 2 vCPU). Les séances de Nantes d'avant octobre 2024 ne sont pas sur Vodalys.

### Quand lancer quoi

| Moment | Commande | Résultat |
|---|---|---|
| Le jour de la séance | rien : la veille (étape 0) enregistre le live | vidéo dans `donnees/enregistrements/` |
| Après la séance | `niveau 1 <date> [--transcrire]` | rapports de l'ordre du jour, vidéo, repères si texte |
| Délibérations publiées (J+2) | `niveau 2 <date>` | délibérations, CR, liste d'appel, chapitres, moments crousti et moments clés provisoires |
| Classement préparé ou corrigé | `niveau 2 <date> --depuis classement` (ou 3) | thématiques, chapitres par thème, index |
| PV publié (plusieurs mois après) | `niveau 3 <date>` | débats, votes nominatifs, chapitres exacts, moments (remplacent les provisoires) |
| Poids des moments ajustés | `etape moments <date>` | moments crousti recalculés |
| Seuils d'impact ajustés | `etape moments_cles <date>` | moments clés recalculés (presse en cache le jour même) |

Sur le serveur, le [suivi automatique](#suivi-automatique) lance ces commandes lui-même ; le
tableau sert pour un traitement à la main ou un nouvel essai.

`etat <date>` affiche le niveau atteint, la dernière exécution de chaque étape et signale
celles qui sont antérieures à une étape précédente relancée depuis.

## Organisation du dépôt

```
conseils-ouverts/
├── README.md               ce fichier : flux de traitement, sources, schéma de la base
├── requirements.txt        dépendances Python du flux de traitement
├── requirements-transcription.txt   transcription locale (facultatif)
├── alias.sh                alias du projet (veille, traitement, plateforme…), identiques partout
├── traitement/             le flux de traitement (python -m traitement …)
│   ├── __main__.py         ligne de commande
│   ├── flux.py             contexte, enchaînement des étapes, journal
│   ├── etapes/             une étape par fichier, exécutées dans l'ordre des numéros
│   │   ├── etape_01_sources.py
│   │   ├── etape_02_import.py
│   │   ├── etape_03_proces_verbal.py
│   │   ├── etape_04_transcription.py
│   │   ├── etape_05_classement.py
│   │   ├── etape_06_chapitrage.py
│   │   ├── etape_07_moments.py
│   │   ├── etape_08_moments_cles.py
│   │   ├── etape_09_indexation.py
│   │   ├── etape_10_resume.py
│   │   └── etape_11_nettoyage.py
│   ├── sources/            lecture des sources, sans base de données
│   │   ├── agora.py        portail Agora : index des séances, page de séance
│   │   ├── ordre_du_jour.py  ordre du jour : rubriques, commissions, rapports
│   │   ├── deliberation.py en-tête des PDF de délibération : commission, rapporteur, appel
│   │   ├── youtube.py      recherche et téléchargement des vidéos, sous-titres
│   │   └── pv/             procès-verbal
│   │       ├── lecture.py  repérage des parties du PV, identification des élus
│   │       ├── debats.py   verbatim : sections, dossiers, prises de parole, résultats
│   │       ├── votes.py    annexe des votes : tableaux par groupe, votes nominatifs
│   │       └── noms.py     rapprochement des graphies des noms d'élus
│   ├── outils/             utilitaires partagés
│   │   ├── config.py       chemins et réglages
│   │   ├── db.py           connexion SQLite, schéma, référentiels
│   │   ├── reseau.py       HTTP avec reprises, téléchargement avec cache
│   │   ├── pdf.py          lignes positionnées des PDF (PyMuPDF), pages tournées
│   │   ├── documents.py    PDF gardés le temps du traitement, retéléchargés pour être relus
│   │   ├── ocr.py          tesseract, en parallèle et avec cache
│   │   ├── whisper.py      transcription locale (faster-whisper, facultatif)
│   │   ├── elus.py         identification des élus d'une source à l'autre
│   │   └── textes.py       normalisation des noms et des dates
│   ├── schema.sql          schéma de la base (tables et vues)
│   └── thematiques.toml    référentiel des thématiques et des types d'acte
│   ├── archives.py         import des archives 2020-2026 (python -m traitement.archives)
│   ├── classement_llm.py   classement thématique par un modèle de langue (API compatible OpenAI)
│   ├── classement_auto.py  classement provisoire par lexique (secours, sans modèle de langue)
│   ├── groupes.py          mandats, groupes politiques et appartenance datée des élus
│   └── harmonisation.py    remise en cohérence des élus et des groupes déjà en base
├── api/                    API de la plateforme (FastAPI, lecture seule sur la base)
│   ├── app.py              application : routes, API v1, MCP, fichiers des séances, front
│   ├── requetes.py         requêtes de l'API publique et du MCP (une seule implémentation)
│   ├── v1.py               API publique /api/v1 (stable, documentée)
│   ├── mcp_serveur.py      serveur MCP /mcp (outils en lecture seule)
│   ├── limite.py           limite de débit par adresse IP
│   ├── swagger.py          références interactives /docs et /api/v1/docs (Swagger UI servi par le site)
│   ├── seances.py          routes du front : séances, chapitres, moments, transcription
│   ├── deliberations.py    routes du front : délibérations, recherche et filtres, votes
│   ├── recherche.py        moteur de la page d'accueil : trois sources, filtres, débats groupés
│   ├── moteur.py           lecture de la saisie (variantes, expressions, syntaxe) et paliers de classement
│   ├── elus.py, referentiels.py
│   └── base.py             connexion en lecture seule
├── front/                  site d'exploration (Vue 3 sans compilation) : index.html, app.js, style.css
│   ├── vendor/             bibliothèques servies par le site (Vue, marked), version dans le nom
│   ├── mentions-legales.html
│   └── documentation/      documentation publique : API.md, MCP.md (affichées par index.html)
├── docs/                   ce fichier
├── tests/                  tests lancés par la CI avant chaque déploiement : fumée, résumé, recherche
│                           (requêtes de référence sur la vraie base, ignorées sans elle)
├── .github/                CI (workflows/ci.yml) et mises à jour des dépendances (dependabot.yml)
├── deploy/                 serveur : services systemd, Apache, SSH, déploiement continu, sauvegardes
├── classements/            classement thématique par séance (CSV relus, versionnés)
│   ├── modele/             classement par le modèle de langue (généré sur le serveur, non versionné)
│   └── lexique/            classement provisoire par lexique (généré, secours, non versionné)
├── enregistrement/         étape 0 : veille et enregistrement des lives (voir son README)
└── donnees/                (non versionné) fichiers des séances et base SQLite
```

Pour ajouter une étape : créer `traitement/etapes/etape_NN_nom.py` avec une constante
`TITRE` et une fonction `executer(ctx)` qui renvoie un court bilan (ou lève `EtapeIgnoree`) ;
elle est découverte automatiquement et prend place selon son numéro.

## Installation et commandes

Le dépôt a son venv à sa racine. Les alias de
[`alias.sh`](../alias.sh) se règlent sur l'emplacement du dépôt : ce sont les mêmes partout. Prérequis : Python ≥ 3.11, ffmpeg, tesseract avec le français et catdoc (délibérations en Word de la Ville de Lyon, 2020-2022).

```bash
sudo apt install ffmpeg python3-venv tesseract-ocr tesseract-ocr-fra catdoc
cd conseils-ouverts                  # racine du dépôt
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt -r enregistrement/requirements.txt
echo "source $PWD/alias.sh" >> ~/.bash_aliases
```

| Alias | Commande |
|---|---|
| `traitement …` | flux de traitement (`python -m traitement`, depuis la racine du dépôt) |
| `plateforme` | API et site (`python -m api`) |
| `veille …` | veille des lives (`python -m veille_live`, depuis `enregistrement/`) |
| `veille-diag <date>` | diagnostic d'un enregistrement |
| `veille-journal` | serveur : journal du service de veille |

Sur un serveur, les fichiers de `deploy/` supposent le dépôt dans `/home/debian/Sources/conseils-ouverts`
et les services sous l'utilisateur `debian` (à adapter sinon). Mise en ligne : [plus bas](#mise-en-ligne-du-site) ;
installation de la veille : [`enregistrement/README.md`](../enregistrement/README.md).

```bash
traitement etapes                                              # niveaux et étapes (alias ; sinon .venv/bin/python -m traitement)
.venv/bin/python -m traitement niveau 2 2026-04-22             # flux à un niveau de publication
.venv/bin/python -m traitement tout 2025-12-15                 # flux complet (= niveau 3)
.venv/bin/python -m traitement niveau 3 2025-12-15 --depuis 3  # à partir d'une étape (numéro ou nom)
.venv/bin/python -m traitement etape transcription 2025-12-15  # une seule étape (--niveau, défaut 3)
.venv/bin/python -m traitement etat 2025-12-15                 # niveau atteint, journal de la séance

.venv/bin/python -m traitement seances --annee 2025            # séances d'Agora, PV/CR disponibles
.venv/bin/python -m traitement chapitres 2025-12-15            # chapitres, votes compris
.venv/bin/python -m traitement chapitres 2025-12-15 --youtube --sans-votes   # description YouTube
.venv/bin/python -m traitement chapitres 2025-12-15 --par thematique         # ou --par orateur
.venv/bin/python -m traitement moments 2025-12-15              # moments crousti et leurs indices
```

Options : `--instance commission_permanente` (défaut : `conseil`) ; pour l'étape 1,
`--sans-video` (métadonnées et sous-titres seuls : le site lit alors la vidéo depuis YouTube),
`--video ID` (imposer la vidéo), `--force` (retélécharger ; aux étapes 2 et 3, retélécharger
les PDF supprimés pour les relire) ; pour l'étape 11, `--garder-pdf` ; pour l'étape 4,
`--transcrire` (transcription locale, longue) ; pour l'étape 5, `--fichier` et `--source`. Options générales, avant la commande : `--cookies fichier.txt` si
YouTube bloque (voir `enregistrement/README.md`), `--tesseract chemin`, `-d dossier` pour un
autre dossier de données, `-v` pour le détail.

Durées constatées pour la séance du 15 décembre 2025 : PV 25 min au premier téléchargement
(870 Mo, Agora est lent : ~0,6 Mo/s), délibérations et compte-rendu 4 min, vidéo 35 min
(2,6 Go pour 7 h 42 en 720p) ; ensuite, le flux complet prend moins de 3 min, dont 1 min 20
pour lire le PV (l'OCR est en cache dans `pv.ocr.json`).

### Fichiers d'une séance

```
donnees/
├── conseils-ouverts.sqlite       base (reconstructible à partir des fichiers ci-dessous et des PDF des collectivités)
├── sauvegardes/                  sauvegardes quotidiennes (deploy/sauvegarde.sh)
├── enregistrements/              vidéos de la veille, en attente de rangement (étape 1)
└── seances/conseil/2025-12-15/
    ├── manifeste.json            URL source → fichier local, complété d'un niveau à l'autre
    │                             (les PDF ci-dessous : le temps du traitement, étape 11)
    ├── ordre_du_jour.pdf         niveau 1 (quand Agora le publie encore)
    ├── agora.html                page de la séance sur Agora (niveau 2)
    ├── deliberations/            2025-3257.pdf, 2025-3332_annexe.pdf… (niveau 2)
    ├── compte_rendu.pdf          (niveau 2)
    ├── pv.pdf, pv.ocr.json       procès-verbal, cache de l'OCR (niveau 3)
    ├── video/                    3u4UfqWT_aw.mp4, .info.json, .fr-orig.json3 (sous-titres YouTube)
    │                             ou .whisper-small.json (transcription locale)
    └── chapitres/                ordre.txt, youtube.txt, thematique.txt, orateur.txt
```

## Plateforme : API et site

```bash
plateforme                              # alias de python -m api : http://127.0.0.1:8042 (site) et /docs (API)
plateforme --port 8043 --recharger      # autre port, rechargement du code modifié
```

L'API lit la base produite par le flux (en lecture seule) et sert aussi les vidéos des séances
(requêtes partielles : on peut se déplacer dans une vidéo de plusieurs heures),
ainsi que le site (sur le serveur, Apache sert lui-même les vidéos de `/fichiers/`). Les
documents renvoient au PDF sur le site de la collectivité (`url`, encodée). Dossier de données : `donnees/`, ou la variable `CONSEILS_OUVERTS_DONNEES`.
Port par défaut 8042 (sur le serveur, 80/443 sont pris par Apache). Sur le serveur, l'API n'écoute que 127.0.0.1 :
pour la consulter depuis un poste, `ssh -L 8042:127.0.0.1:8042 serveur`, puis http://127.0.0.1:8042.

| Route | Contenu |
|---|---|
| `GET /api/seances` | séances, niveau de publication, nombre de délibérations, de votes, de moments |
| `GET /api/seances/{id}` | vidéos, chapitres (exacts ou provisoires), moments, délibérations (thématique, statut, division), documents, présences |
| `GET /api/seances/{id}/transcription` | texte aligné sur la vidéo : verbatim du PV avec les orateurs (niveau 3) ou texte de la vidéo |
| `GET /api/deliberations?q=&thematique=&type_acte=&commission=&division=&statut=&seance_id=` | recherche plein texte (voir « Moteur de recherche ») et filtres, avec extraits |
| `GET /api/deliberations/{numero}` | fiche : documents, débat placé dans la vidéo, scrutins (par groupe et par élu), rectifications |
| `GET /api/recherche?q=&type=&depuis=&jusqua=&elu=&tri=&section=` | recherche transversale : délibérations, débats (un résultat par point de l'ordre du jour, `section` pour tous ses passages), texte des vidéos (groupé de même d'après les repères de la vidéo, `video`, `de_ms`, `a_ms` pour tous ses passages) ; période, élu (débats seulement), tri `pertinence` ou `date` |
| `GET /api/elus`, `GET /api/elus/{id}` | élus, présences, prises de parole, votes |
| `GET /api/referentiels` | thématiques, types d'acte, commissions, groupes (filtres) |
| `GET /fichiers/seances/…` | vidéos des séances ; un PDF supprimé une fois lu : redirection (301) vers la source |

Le site (`front/`) est volontairement simple et sans étape de compilation (Vue 3 servi par
le site, `front/vendor/`, aucun script tiers hormis le lecteur YouTube) : liste des séances ; page séance avec la vidéo, les chapitres, les
moments crousti, les délibérations et la transcription qui suit la lecture ; fiche de
délibération (votes par groupe et par élu, score de division, débat, documents) ; recherche
avec filtres ; fiche d'élu. Chaque page dit ce qui manque encore selon le niveau de
publication de la séance.

Les routes `/api/…` ci-dessus servent le front et peuvent changer. Pour la réutilisation, deux
accès stables, documentés dans `front/documentation/` (et en ligne sur /documentation/) :

- **API publique v1** (`/api/v1`, référence interactive `/api/v1/docs`) : séances désignées par
  leur date, listes paginées, champ `sources` sur chaque objet ;
- **serveur MCP** (`/mcp`, transport HTTP « streamable » sans état, SDK `mcp` 2.x) : 16 outils en
  lecture seule pour les modèles de langue, avec des consignes (citer les sources, préférer le
  PV à la transcription, rester neutre).

Les deux partagent `api/requetes.py` et une limite de 60 requêtes par minute et par adresse IP ;
les routes du front (`/api/…`), 300 (`api/limite.py`, en mémoire : un seul processus uvicorn).

### Mise en ligne du site

Instance publique : **https://conseils-ouverts.org** (et www) ; pour une autre instance,
remplacer ce domaine dans `deploy/apache-conseils-ouverts.conf` et la variable
`CONSEILS_OUVERTS_SITE` (liens absolus de l'API ; `CONSEILS_OUVERTS_HOTES` pour le MCP).
Accès public sans mot de passe ; indexation par les moteurs de recherche autorisée, sauf
`/api/`, `/mcp` et `/fichiers/` (`front/robots.txt`).

Principe : l'API n'écoute que la machine elle-même (`127.0.0.1:8042`) et tourne en service
systemd confiné, sans droit d'écriture ; seul Apache est exposé, en HTTPS (Let's Encrypt), en
lecture seule (GET et HEAD, sauf POST sur `/mcp` pour le protocole MCP et sur `/audience` pour la
[mesure d'audience](#mesure-daudience)), et refuse les requêtes
qui ne nomment pas le site (adresse IP nue). Fichiers de [`deploy/`](../deploy/) :

| Fichier | Rôle | Emplacement sur le serveur |
|---|---|---|
| `conseils-ouverts.service` | service de l'API, confiné | `/etc/systemd/system/` |
| `apache-conseils-ouverts.conf` | site Apache : HTTPS, CSP, `/fichiers/` servis par Apache | `/etc/apache2/sites-available/conseils-ouverts.conf` |
| `apache-durcissement.conf` | version d'Apache masquée, TRACE refusé | `/etc/apache2/conf-available/zz-durcissement.conf` |
| `sshd-durcissement.conf` | SSH : clés seulement, `debian` seul autorisé | `/etc/ssh/sshd_config.d/00-durcissement.conf` |
| `conseils-ouverts-audience.service`, `liwan.toml` | [mesure d'audience](#mesure-daudience) | `/etc/systemd/system/` (`liwan.toml` reste dans le dépôt) |
| `conseils-ouverts-deploiement.{service,timer}`, `deployer.sh` | [déploiement continu](#déploiement-continu) | `/etc/systemd/system/` |
| `conseils-ouverts-sauvegarde.{service,timer}`, `sauvegarde.sh` | [sauvegardes](#sauvegardes) | `/etc/systemd/system/` |
| `conseils-ouverts-suivi{,-direct}.{service,timer}` | [suivi automatique](#suivi-automatique) | `/etc/systemd/system/` |

Installation d'un serveur neuf (Debian 13), une fois le DNS pointé (`A` du domaine et de `www`) :

```bash
sudo apt install -y git python3-venv apache2 certbot python3-certbot-apache ffmpeg tesseract-ocr tesseract-ocr-fra catdoc sqlite3 fail2ban unattended-upgrades
sudo ufw allow 22/tcp && sudo ufw allow 80/tcp && sudo ufw allow 443/tcp && sudo ufw enable
git clone <adresse du dépôt> ~/Sources/conseils-ouverts      # données : copier donnees/ depuis une sauvegarde
cd ~/Sources/conseils-ouverts && python3 -m venv .venv
.venv/bin/pip install -r requirements.txt -r enregistrement/requirements.txt -r requirements-transcription.txt
chmod 711 ~                                   # Apache doit traverser le dossier personnel pour /fichiers/
sudo cp deploy/*.service deploy/*.timer /etc/systemd/system/ && sudo systemctl daemon-reload
sudo systemctl enable --now conseils-ouverts conseils-ouverts-deploiement.timer conseils-ouverts-sauvegarde.timer \
    conseils-ouverts-suivi.timer conseils-ouverts-suivi-direct.timer
sudo a2enmod proxy proxy_http headers ssl http2 alias
sudo a2dissite 000-default && sudo systemctl reload apache2
sudo certbot certonly --apache -d conseils-ouverts.org -d www.conseils-ouverts.org
sudo cp deploy/apache-conseils-ouverts.conf /etc/apache2/sites-available/conseils-ouverts.conf
sudo cp deploy/apache-durcissement.conf /etc/apache2/conf-available/zz-durcissement.conf
sudo a2ensite conseils-ouverts && sudo a2enconf zz-durcissement && sudo apache2ctl configtest && sudo systemctl reload apache2
sudo cp deploy/sshd-durcissement.conf /etc/ssh/sshd_config.d/00-durcissement.conf && sudo sshd -t && sudo systemctl reload ssh
```

Vérifications : `curl -sI https://conseils-ouverts.org` (200, en-tête `content-security-policy`) ;
un `POST` sur `/api/seances` doit répondre 403, `https://<adresse IP>/` aussi ;
`sudo certbot renew --dry-run` doit réussir. Journaux : `/var/log/apache2/conseils-ouverts-*.log`,
`journalctl -u conseils-ouverts`.

### Déploiement continu

Le serveur suit la branche **`main`** du dépôt GitHub : tout ce qui y est poussé (ou fusionné
depuis une pull request) part en ligne.

1. GitHub lance la CI ([`.github/workflows/ci.yml`](../.github/workflows/ci.yml)) : installation
   des dépendances, compilation, test de fumée (`tests/`). Un job séparé signale les failles
   connues des dépendances (pip-audit) sans bloquer. Dependabot propose chaque semaine les
   mises à jour des dépendances et des actions.
2. Sur le serveur, `conseils-ouverts-deploiement.timer` lance
   [`deploy/deployer.sh`](../deploy/deployer.sh) toutes les 2 minutes. Si `main` a bougé et que
   le job `tests` a réussi sur ce commit, il met le code à jour (`git reset --hard`), installe les
   dépendances si elles ont changé, redémarre le site et vérifie qu'il répond, sinon revient au
   commit précédent. Si la veille a changé, elle est redémarrée dès qu'elle n'enregistre pas.
3. Les fichiers systemd, Apache et SSH ne sont pas installés automatiquement (droits root) : le
   journal le signale quand ils changent, les copier alors à la main (tableau ci-dessus).

Le serveur va chercher le code lui-même (dépôt public, sans clé) : GitHub ne détient aucun
accès au serveur et la CI aucun secret. En contrepartie, quiconque peut pousser sur `main`
déploie du code sur le serveur : double authentification obligatoire sur le compte GitHub,
branche `main` protégée (pas de suppression ni de réécriture d'historique).

Suivi : `deploiement-journal` (alias) ou `journalctl -u conseils-ouverts-deploiement`.
Déploiement immédiat : `sudo systemctl start conseils-ouverts-deploiement`.

Mise en place sur un serveur dont le dossier existe déjà sans git (une seule fois) :

```bash
cd ~/Sources/conseils-ouverts
git init -q -b main && git remote add origin <adresse du dépôt> && git fetch origin main
git reset -q origin/main && git status --short     # différences entre le serveur et le dépôt : à examiner
git reset -q --hard origin/main                    # puis aligner le serveur sur le dépôt
sudo systemctl enable --now conseils-ouverts-deploiement.timer
```

### Suivi automatique

Les séances des 8 collectivités passent en ligne sans intervention, niveau par niveau
([`traitement/suivi.py`](../traitement/suivi.py)) :

| Unité | Quand | Ce qu'elle fait |
|---|---|---|
| `conseils-ouverts-suivi.timer` | chaque nuit à 2 h | `suivi nuit` : séances publiées par chaque source depuis 12 mois ; celles qui ont changé (nouvelle séance, délibérations, CR, PV, vidéo) sont traitées |
| `conseils-ouverts-suivi-direct.timer` | toutes les 15 min | `suivi direct` : un live de la Métropole de Lyon enregistré par la veille est terminé (plus de yt-dlp en cours, fichier intact depuis 30 min, jour de conseil) → niveau 1 avec Whisper |

Une séance retenue suit l'enchaînement des traitements à la main : étapes 1 à 4, classement par
le modèle de langue (cette séance seulement ; refait si de nouvelles délibérations sont arrivées),
étapes 5 à 11, presse au ralenti. Métropole de Lyon : le niveau suit Agora (PV → 3,
délibérations → 2, sinon 1). Autres collectivités : niveau 3, tout ce qui est publié.

- **Ce qui a changé** : la table `suivi` garde une empreinte des sources de chaque séance
  (documents, délibérations et leur résultat, vidéo). Rien de neuf : la séance n'est pas
  retraitée. Une séance sans vidéo est recherchée sur YouTube chaque nuit pendant 3 semaines.
- **Fin du suivi** : séance au niveau 3, ou vieille de plus de 12 mois (MEL, sans PV lisible,
  reste suivie jusque-là).
- **Erreurs** : une séance en erreur est retentée chaque nuit, 5 fois au plus tant que sa source
  ne change pas. Une source illisible n'arrête pas les autres.
- **Verrou** `donnees/.suivi.lock` : un seul passage à la fois ; celui de nuit attend jusqu'à 6 h
  la fin d'une transcription lancée par le mode direct. Les traitements lancés à la main ne le
  prennent pas : éviter de les faire tourner pendant un passage.
- **Notifications ntfy** (facultatives) : une par séance mise en ligne ou passée au niveau
  supérieur (avec le lien), une au premier échec et une à l'abandon. Adresse dans
  `~/.config/conseils-ouverts/suivi.env` (droits 600) : `NTFY_URL=https://ntfy.sh/<sujet difficile à deviner>`.
  Avec `NTFY_EMAIL=<adresse>` en plus, ntfy envoie aussi chaque notification par e-mail. ntfy.sh
  le refuse sans compte : créer un compte, puis un jeton d'accès (Compte → Jetons d'accès),
  à mettre dans `NTFY_JETON=tk_…`. Le nombre d'e-mails par jour est limité selon l'offre.
- **Journal** : `donnees/journaux/suivi-AAAA-MM.log` (et `journalctl -u conseils-ouverts-suivi`).

```bash
python -m traitement.suivi nuit --simulation     # ce qui serait traité, sans rien traiter
python -m traitement.suivi etat                  # séances suivies : niveau, dernier passage, erreurs
python -m traitement.suivi initialiser           # mise en service : état actuel des sources pris comme point de départ
```

Mise en service sur le serveur (après un rattrapage en cours, pour ne pas écrire à deux dans la base) :

```bash
.venv/bin/python -m traitement.suivi initialiser
sudo cp deploy/conseils-ouverts-suivi*.{service,timer} /etc/systemd/system/ && sudo systemctl daemon-reload
sudo systemctl enable --now conseils-ouverts-suivi.timer conseils-ouverts-suivi-direct.timer
```

Le calendrier de la veille (`seances` de `enregistrement/config.toml`) reste à tenir à la main :
il règle la fréquence de surveillance du live et confirme au mode direct qu'un enregistrement
est bien celui d'un conseil (l'index d'Agora aussi).

### Sauvegardes

Ce qui n'existe que sur le serveur (la base, les classements produits par le modèle de langue
et le lexique, `enregistrement/config.toml`) est sauvegardé chaque nuit à 5 h 30 par
[`deploy/sauvegarde.sh`](../deploy/sauvegarde.sh) dans `donnees/sauvegardes/AAAA-MM-JJ/`
(7 jours gardés). Ces copies restent sur le serveur : les rapatrier régulièrement sur un poste,

```bash
rsync -av serveur:Sources/conseils-ouverts/donnees/sauvegardes/ donnees/sauvegardes/
```

Restauration : `gunzip -c conseils-ouverts.sqlite.gz > donnees/conseils-ouverts.sqlite` (service
arrêté), `tar -xzf fichiers.tar.gz -C <dépôt>`. Les PDF ne sont pas gardés (étape 11) : ils se
retéléchargent depuis la source avec `--force` ; les vidéos
de la veille ont une copie sur un poste.

### Mesure d'audience

[Liwan](https://liwan.dev) (libre, un seul binaire, base intégrée, sans cookie) compte les
visiteurs, les visites, les pages vues, les provenances, les navigateurs. Il n'écoute que
`127.0.0.1:9042` ; Apache n'ouvre au public que l'envoi des pages vues (`POST /audience`).

Le tableau de bord se consulte depuis un poste : `ssh -L 9042:127.0.0.1:9042 serveur`, puis
http://localhost:9042. Deux projets :

- **Pages vues** : visiteurs, pages les plus vues, provenances ; « time on site » y est le temps
  moyen **par page** ;
- **Visites (durée)** : « views » est le nombre de visites, « time on site » la durée moyenne d'une
  visite. Au-delà de 30 minutes, une visite compte pour 30 (limite de Liwan).

Un visiteur qui revient le lendemain compte pour un nouveau visiteur (l'empreinte change chaque
jour) : le total d'un mois additionne les visiteurs de chaque jour. Les navigateurs qui demandent à ne
pas être suivis et ceux qui bloquent les scripts ne sont pas comptés.

[`front/audience.js`](../front/audience.js) remplace le script de Liwan, qui ignore les adresses
en `#/…` ; il n'envoie ni les recherches ni les filtres. Réglages : pas de géolocalisation ni de
paramètres de campagne, 25 mois de conservation (760 jours), envois acceptés pour le seul domaine
du site. Liwan n'efface pas lui-même les données périmées : le service les purge à chaque
démarrage et redémarre chaque semaine. Les statistiques (`donnees/audience/`) ne sont pas dans les
sauvegardes.

Installation (version et empreinte à vérifier sur la page des versions de Liwan) :

```bash
curl -LO https://github.com/explodingcamera/liwan/releases/download/liwan-v1.8.2/liwan-x86_64-unknown-linux-musl.tar.gz
echo "69e630422ef2237e5813e532e372cb85fff6ae1833f152b4bb226764ff4f88f8  liwan-x86_64-unknown-linux-musl.tar.gz" | sha256sum -c
tar xzf liwan-x86_64-unknown-linux-musl.tar.gz && sudo install -o root -m 755 liwan /usr/local/bin/liwan
mkdir -m 700 -p donnees/audience
sudo cp deploy/conseils-ouverts-audience.service /etc/systemd/system/ && sudo systemctl daemon-reload
sudo systemctl enable --now conseils-ouverts-audience
sudo journalctl -u conseils-ouverts-audience | grep setup      # adresse de création du compte administrateur
```

Puis, dans le tableau de bord : créer les entités `site` (projet « Pages vues ») et `visites`
(projet « Visites (durée) »), et appliquer les réglages ci-dessus (Settings). Mot de passe perdu :
service arrêté, `liwan --config deploy/liwan.toml update-password admin <nouveau>`.

### Archives 2020-2026

Les séances d'avril 2020 à septembre 2026 viennent du dossier « Débats Métropole - sources »
(inventaire des séances et de leurs vidéos, transcriptions Whisper large-v3-turbo, texte des PV,
groupes politiques datés), décompressé dans `donnees/archives/debats-metropole/` :

```bash
.venv/bin/python -m traitement.archives preparer donnees/archives/debats-metropole   # transcriptions → cache de l'étape 4
.venv/bin/python -m traitement.archives --cookies enregistrement/cookies.txt traiter # flux niveau 3, vidéos lues sur YouTube
.venv/bin/python -m traitement.groupes donnees/archives/debats-metropole/donnees/groupes.json
.venv/bin/python -m traitement.harmonisation --appliquer                           # doublons d'élus et de groupes
.venv/bin/python -m traitement.classement_auto classer                              # thématiques provisoires
.venv/bin/python -m traitement.archives bilan                                       # état de chaque séance
```

Les vidéos des archives ne sont pas copiées : le site les lit depuis YouTube. Les PV d'avant
2024 diffèrent des récents, et l'étape 3 lit chaque format : avril, juillet et octobre 2020, pas
d'annexe des votes (le résultat reste dans le texte, `deliberation.resultat`) ; de juin 2020 à
mars 2021, un tableau « Résultats <n° du dossier> » par dossier (présents, pouvoirs, pour,
contre, abstention, NPPV), en pages tournées lues avec `pdftotext -layout` ; de juin 2021 à 2023,
tableaux « Groupe Résultat Pour… » (trois ou quatre colonnes, en-têtes coupés sur plusieurs
lignes, totaux parfois sans le mot « Totaux ») ; votes nominatifs à partir de 2024. Certains PV
de 2022 ont une annexe que PyMuPDF ne décode pas : repli sur pdftotext page par page. L'index
d'Agora omet quelques séances : `archives.json` garde l'adresse de leur page et de leur PV (le
manifeste de la séance aussi, pour les exécutions suivantes). Les deux commissions générales
(2022, 2023 : ni PV ni délibérations) ne sont pas importées.

D'autres écritures anciennes, reconnues par le code commun à toutes les séances (aucune n'est
traitée à part, selon la date) :

- **liste d'appel** (PV et en-tête des délibérations, `sources/pv/noms.entrees_appel`) : avant
  2024, nom sans initiale (« M. Bernard »), l'initiale ne servant qu'entre homonymes
  (« M. F. Camus ») ; jusqu'en 2021, civilités groupées (« Mmes Baume, Vessiller, MM. Azcué… ») ;
  intitulés au singulier (« Absent non excusé : ») ; point oublié (« M V. Lungenstrass ») ;
  pouvoir transmis en cours de séance (« pouvoir à M. V. Monot puis Mme V. Brunel » : le premier) ;
- **orateurs** : en capitales en 2020-2021 (« M. LE PRÉSIDENT », « M. le Conseiller COLLOMB »),
  accent parfois omis ; la fonction est toujours enregistrée sous la même forme
  (`intervention.fonction` = « Président », « Vice-Présidente »…) ;
- **rapporteur** des délibérations : désigné par sa fonction jusqu'en 2023 (« Monsieur le
  Vice-Président Kohlhaas ») ;
- **annexe des votes 2021-2023** : traits d'union typographiques (« N° 2021‐0772 », U+2010),
  ramenés à « - » dès la lecture des PDF (`outils/textes.tirets`) ; amendements écrits « N° … -
  Amendement n° 1… » comme « AMENDEMENT N°1 - N° … » (reconnus au mot, où qu'il soit) ;
- **rectifications de vote** : « Mme Fatiha Benahmed » avant 2022, « Mme Véronique DUBOIS
  BERTRAND » ensuite.

Ce que des lectures erronées (corrigées depuis) ont laissé en base, et que relancer le flux ne
corrige pas seul, est repris par `python -m traitement.harmonisation` (simulation par défaut,
`--appliquer` pour modifier) : fiches d'élus invalides (« le Président Bernard »), fiches en double
d'un même élu (nom d'usage qui change), groupes des PV écrits de plusieurs façons. À lancer après
`traitement.groupes`, puis relancer les séances (`niveau 3 <date> --depuis 2`).

## Plusieurs collectivités

Huit collectivités, décrites dans `traitement/collectivites.toml` : Métropole de Lyon (le flux
d'origine, depuis 2020), Ville de Lyon, Métropole européenne de Lille, Ville de Lille, Nantes
Métropole, Ville de Nantes, Toulouse Métropole et Ville de Toulouse (depuis mars 2026, début du
mandat : le disque du serveur ne permet pas encore de remonter à 2020). **Ajouter une
collectivité, c'est ajouter un bloc à ce fichier**, un adaptateur de sources si son portail
n'est pas déjà connu, et deux référentiels :

- ses **mandats et groupes politiques officiels** dans `traitement/groupes_officiels.toml`, chargés
  par `python -m traitement.groupes_officiels -c <slug>` (sans eux, le résumé de séance ne peut pas
  écarter les noms de groupe déformés par la transcription ; la commande signale les collectivités
  qui n'en ont pas). La Métropole de Lyon a son référentiel détaillé, membres datés compris
  (`python -m traitement.groupes`) ;
- ses **maires ou présidents successifs** dans `traitement/presidences.toml` (« M. le Maire » du PV
  rattaché à sa fiche d'élu ; `python -m traitement.presidences -c <slug>` pour les séances déjà lues).

| Collectivité | Adaptateur (`traitement/sources/adaptateurs/`) | Délibérations | PV (débats) | Vidéo |
|---|---|---|---|---|
| Métropole de Lyon | `agora` (flux historique, `sources/agora.py`) | Agora, PDF | lecture complète : débats, scrutins, votes nominatifs | YouTube @GrandLyonTV, lives enregistrés |
| Ville de Lyon | `webdelib` (Webdelib+ de Digitech) | portail, PDF | lecture générique | YouTube @villedelyon |
| Métropole européenne de Lille | `mel` (données ouvertes, API OGC) | données ouvertes ; PDF refusés au serveur (403) : lien seul | pas de PV publié | YouTube @metropoledelille (directs) |
| Ville de Lille | `lille` (pages de lille.fr) | listes en PDF (numéro, titre, résultat), pas de PDF par délibération | pas de PV récent | Vodalys (lue depuis son flux, transcrite par Whisper) |
| Nantes Métropole | `arcade` (API publique du portail) | portail, PDF | lecture générique (« M. Nom : « … » ») | YouTube non répertoriée, trouvée dans l'article « L'essentiel du conseil » |
| Ville de Nantes | `arcade` | portail, PDF | lecture générique (partie « Débats ») | Vodalys depuis octobre 2024 (lue depuis son flux, transcrite par Whisper) |
| Toulouse Métropole | `actes` (diffusion des actes) + données ouvertes (votes) | portail, PDF | lecture générique (« J-L. MOUDENC » seul sur sa ligne) | YouTube @Toulousefr |
| Ville de Toulouse | `actes` + données ouvertes | portail, PDF | lecture par blocs « 4.2 » (numéro en fin de titre, débat qui précède) | YouTube @Toulousefr |

Comment c'est câblé :

- **Base** : table `collectivite` (chargée depuis le TOML à chaque connexion) ; `seance`,
  `deliberation`, `elu`, `elu_variante`, `groupe`, `mandat` et `journal` portent
  `collectivite_id`. Numéros de délibération, élus et groupes sont propres à chaque collectivité
  (`UNIQUE (collectivite_id, numero)`…). La migration des bases existantes (tout à
  `collectivite_id = 1`) est faite par `outils/db.py` à la première connexion.
- **Flux** : `python -m traitement -c <slug> …` ; `Contexte.collectivite` fixe la collectivité
  courante (`outils/collectivites.courante()`), que lisent les fonctions des élus et des groupes.
  Les étapes 1 à 3 aiguillent vers `etapes/generique.py` et `etapes/pv_generique.py` pour les
  autres que la Métropole de Lyon ; les étapes 4 à 10 sont communes. Dossiers des séances :
  `donnees/seances/<slug>/<instance>/<date>/` (la Métropole de Lyon garde `donnees/seances/<instance>/<date>/`).
- **En lot** : `python -m traitement.lot liste` (séances de chaque collectivité depuis sa date
  `depuis`), `python -m traitement.lot traiter [-c SLUG …] [--date AAAA-MM-JJ …] [--sans-presse] [--force]
  [--depuis-etape N] [--jusqua-etape N]` (`--force` retélécharge et relit les documents, même supprimés
  par l'étape 11) ; le classement par le modèle de langue se lance entre les étapes 4 et 5 :
  `python -m traitement.classement_llm -c <slug> classer`. `--sans-presse` n'interroge pas Google
  Actualités : l'étape 8 refiltre les résultats déjà en cache (`presse/*.xml`) au lieu de les effacer.
- **Lecture générique des PV** (`etapes/pv_generique.py`) : points de l'ordre du jour reconnus au
  numéro de délibération en tête de ligne, sinon au rang et au titre (« 12 - TITRE », ou « 03 - Titre »
  ressemblant à celui de la délibération de ce rang), ou à « donne lecture du dossier no N » ; orateurs
  « M./Mme … : », « Mme la MAIRE – », « Monsieur NOM - » (si c'est la forme dominante du PV),
  « F. NOM : » ou initiale et nom seuls sur la ligne ; réactions de la salle ;
  en-têtes de page répétés retirés ; couverture, liste des présents et sommaire (points de conduite,
  numéro vu deux fois : on garde l'occurrence au titre le plus proche de la délibération, la dernière à
  égalité) écartés. Ville de Lille : délibérations lues dans le PV quand la liste manque (2020-2022) ;
  liste ou PV en image lus par OCR. Ville de Lyon 2020-2022 : délibérations en Word (`.doc`, catdoc). Une séance sans vidéo affiche le verbatim du PV seul, sans instants. Pas de scrutins ni de votes nominatifs (sauf la Métropole de
  Lyon) ; les votes publiés en données ouvertes (Toulouse) donnent un scrutin par délibération.
- **API** : paramètre `collectivite` (slug, défaut `metropole-lyon`) sur les routes du site et
  de l'API v1, outils MCP compris ; `/api/collectivites` et `/api/v1/collectivites`.
- **Site** : adresses `#/<slug>/…` (les anciennes, sans slug, mènent à la Métropole de Lyon) ;
  choix de la collectivité dans une fenêtre à la première visite, gardé dans le stockage local du
  navigateur ; logo de la collectivité dans l'en-tête, qui rouvre ce choix. Logos officiels dans
  `front/logos/` (sites des collectivités et Wikimedia Commons ; ceux de Nantes, blancs à
  l'origine, passés en noir).
- **Presse** (étape 8) : médias locaux propres à chaque ville ; pour les nouvelles collectivités,
  requêtes espacées de 3 s et arrêt propre au premier refus (403, 429, 503).

## Sources et particularités

| Source | Contenu | Accès |
|---|---|---|
| [Agora](https://agora.grandlyon.com/portail/seances?role=usager&format=html) | délibérations (PDF), procès-verbaux, comptes-rendus, depuis 2015 | pages HTML, pas d'API |
| [YouTube @GrandLyonTV](https://www.youtube.com/@GrandLyonTV/streams) | vidéos des séances depuis 2020, sous-titres automatiques | yt-dlp |
| Lives enregistrés par `enregistrement/` | vidéos des séances à venir | fichiers locaux, prioritaires sur YouTube |

- **Agora** sert de façon inégale son index des séances (d'une requête à l'autre, certaines
  versions omettent des PV) et le déclare en `text/plain` sans jeu de caractères : l'index est
  lu plusieurs fois et fusionné, et décodé en UTF-8. Des pages de séance arrivent tronquées :
  elles sont redemandées. Les liens vers les PDF sont des jetons opaques, stables mais
  impossibles à construire (le 28 décembre 2026, un échantillon de 93 liens relevés depuis 2020,
  toutes collectivités, répondait encore ; ceux de la Ville de Lyon contiennent des espaces et
  des caractères accentués, à encoder).
- Agora sert aussi des pages de séance **incomplètes en apparence entières** (9 délibérations
  sur 80) : l'étape 1 garde la page enregistrée si elle en liste davantage.
- **L'ordre du jour** n'est publié sur l'index d'Agora que pour la prochaine séance : le
  télécharger (niveau 1) avant qu'il ne soit remplacé par le suivant.
- **La vidéo** : la veille enregistre dans `donnees/enregistrements/` ; l'étape 1 y prend
  l'enregistrement de la séance (identifiant YouTube entre crochets dans le nom, ou seul
  fichier du jour) et le **déplace** dans le dossier de la séance ; sinon, la vidéo est
  téléchargée depuis YouTube. Si YouTube l'a retirée ou rendue privée, les enregistrements du
  jour la remplacent, et le texte vient de la transcription locale (voir plus haut). Les vidéos
  retenues à la première exécution sont gardées aux suivantes (`--video` pour en imposer d'autres).
- **Le PV** n'est publié que plusieurs mois après la séance (7 mois pour le 15 décembre 2025).
  Il contient le verbatim des débats, la liste d'appel et, en annexe, les votes : décompte par
  groupe et **vote nominatif de chaque élu** (depuis 2024), avec l'heure de chaque scrutin.
  Il inclut aussi les projets de délibération : le fichier peut dépasser 900 Mo.
- Dans l'annexe nominative, **les lignes « (Grand Cœur Lyonnais) … » ne sont pas du texte** :
  le générateur du PDF les a dessinées (caractère « Œ » absent de la police). Elles sont relues
  par OCR (tesseract), puis rapprochées de la liste d'appel ; les votes concernés sont marqués
  `source = 'ocr'`. Chaque scrutin est contrôlé : le détail nominatif doit redonner les
  décomptes par groupe du tableau, sinon un avertissement est émis.
- **Les sous-titres YouTube** sont bons mais sans nom d'orateur ; ils donnent l'instant de
  chaque mot. L'étape 4 leur **synchronise** le verbatim du PV : les suites de 4 mots
  présentes une seule fois de chaque côté servent de points d'ancrage (45 000 pour 68 000 mots
  le 15 décembre 2025), on garde la plus longue chaîne ordonnée et on interpole entre deux
  ancrages. Contrôle : l'annonce « le vote est ouvert » tombe à moins de 7 s de l'heure
  officielle du scrutin pour 27 votes sur 30 (médiane : 1 s). Les votes sont placés dans la
  vidéo grâce à l'heure de début de la diffusion (`video.debut`).
- **Le classement thématique** est un CSV par séance, importé par l'étape 5, qui prend le
  premier qui existe : `classements/conseil_<date>.csv` (relu à la main, `classement.source =
  'manuel'`), `classements/modele/` (modèle de langue, `'modele-de-langue'`), `classements/lexique/`
  (lexique, `'lexique-provisoire'`, secours). Le modèle de langue est appelé par une API
  compatible OpenAI (Qwen 27B) : `LLM_URL=… LLM_CLE=… python -m traitement.classement_llm classer [DATE]`
  (adresse et clé sur le serveur dans `~/.config/conseils-ouverts/llm.env`). Il reçoit le titre, la
  commission et le début de l'exposé des motifs, par lots de 8, une requête à la fois. Évalué
  le 28 octobre 2026 sur 233 délibérations relues (`… evaluer`) : thème principal juste 93 %,
  type d'acte 97 % (lexique : 52 % et 81 %). Les slugs autorisés sont ceux de
  `traitement/thematiques.toml`, et l'import refuse un fichier incohérent (slug inconnu, plus
  de deux thématiques secondaires, numéro absent). Ces fichiers serviront de jeu de référence
  pour évaluer un classement automatique.

## Base de données

SQLite (`donnees/conseils-ouverts.sqlite`), schéma dans [`traitement/schema.sql`](../traitement/schema.sql).

```mermaid
erDiagram
    seance ||--o{ deliberation : "examine"
    seance ||--o{ document : "sources"
    seance ||--o{ section : "découpage du PV"
    seance ||--o{ scrutin : "votes électroniques"
    seance ||--o{ presence : "liste d'appel"
    seance ||--o{ video : "vidéos"
    seance ||--o{ rectification_vote : ""
    section ||--o{ intervention : "prises de parole"
    section |o--o{ deliberation : "débattue dans"
    deliberation ||--o{ document : "PDF et annexes"
    deliberation |o--o{ scrutin : "votée par"
    scrutin ||--o{ scrutin_groupe : "décompte par groupe"
    scrutin ||--o{ vote : "vote de chaque élu"
    elu ||--o{ vote : ""
    elu ||--o{ presence : ""
    elu |o--o{ intervention : "orateur"
    elu |o--o{ deliberation : "rapporteur"
    groupe ||--o{ vote : ""
    groupe ||--o{ scrutin_groupe : ""
    groupe |o--o{ presence : ""
    video ||--o{ sous_titre : ""
    video ||--o{ repere : "repères (niveaux 1-2)"
    deliberation |o--o{ repere : ""
    intervention ||--o| intervention_video : "instant dans la vidéo"
    video ||--o{ intervention_video : ""
    seance ||--o{ moment : "moments crousti"
    moment ||--o{ moment_elu : ""
    elu ||--o{ moment_elu : ""
    deliberation ||--o{ article : "presse"
    deliberation ||--o| impact : "impact"
    seance ||--o{ moment_cle : "moments clés"
    deliberation ||--o| moment_cle : ""
    seance ||--o| resume : "résumé"
    deliberation ||--o| classement : "classée"
    deliberation ||--o{ deliberation_thematique : "thématiques"
    thematique ||--o{ deliberation_thematique : ""
    type_acte ||--o{ classement : ""
    mandat ||--o{ groupe_politique : "groupes du mandat"
    groupe_politique ||--o{ appartenance : "membres datés"
    elu ||--o{ appartenance : ""
    elu ||--o{ elu_variante : "autres noms"
    groupe ||--o{ groupe_correspondance : "nom écrit dans les PV"
    groupe_politique ||--o{ groupe_correspondance : ""

    seance {
        int id PK
        text instance "conseil | commission_permanente"
        text date
        text titre
        text url_agora
        text informations "bandeau Agora"
        text debut "ouverture (PV)"
        text fin "levée (PV)"
    }
    deliberation {
        int id PK
        int seance_id FK
        text numero UK "2025-3257"
        text titre
        text publication "ordre_du_jour | agora"
        text rubrique "programmation de l'ordre du jour"
        text communes
        text date_publication
        text commission "commission thématique"
        text delegation
        text direction
        text rapporteur
        int rapporteur_elu_id FK
        int debattue "0 | 1"
        text resultat "phrase du PV"
        text statut "adoptee | rejetee | retiree"
        int section_id FK
    }
    document {
        int id PK
        int seance_id FK
        int deliberation_id FK
        text type "ordre_du_jour | deliberation | annexe | pv | compte_rendu"
        text url_source
        text fichier UK
        text sha256
        text texte "texte extrait"
    }
    section {
        int id PK
        int seance_id FK
        int ordre
        text titre
        text partie
        int page_pv
    }
    intervention {
        int id PK
        int section_id FK
        int ordre
        text type "parole | didascalie | recit"
        text orateur "libellé du PV"
        text fonction
        int elu_id FK
        text texte
        int page_pv
    }
    scrutin {
        int id PK
        int seance_id FK
        int deliberation_id FK
        text objet
        text horodatage
        text resultat
        int votants
        int pour
        int contre
        int abstention
        int ne_prend_pas_part
        int non_votant
        int page_pv
    }
    scrutin_groupe {
        int scrutin_id FK
        int groupe_id FK
        text position "majoritaire"
        int pour
        int contre
        int abstention
        int ne_prend_pas_part
    }
    vote {
        int scrutin_id FK
        int elu_id FK
        int groupe_id FK
        text position "pour | contre | abstention | ne_prend_pas_part | non_votant"
        int voix
        int mandataire_id FK "procuration"
        text source "texte | ocr"
    }
    elu {
        int id PK
        text civilite
        text nom
        text prenom "vide tant que seul l'appel est connu"
        text initiale
    }
    elu_variante {
        int elu_id FK
        text nom "autre nom : « Brunel Vieira »"
        text prenom
    }
    groupe {
        int id PK
        text nom UK
    }
    presence {
        int seance_id FK
        int elu_id FK
        text statut "present | excuse | absent"
        int mandataire_id FK
        int groupe_id FK
        text source "deliberation | pv"
    }
    rectification_vote {
        int id PK
        int seance_id FK
        int deliberation_id FK
        int elu_id FK
        text position
        text texte
    }
    video {
        int id PK
        int seance_id FK
        text youtube_id UK
        int partie
        text debut "début réel de la diffusion"
        int duree_s
        text fichier
        text origine "enregistrement | youtube"
        text transcription "youtube | whisper-small"
    }
    repere {
        int id PK
        int seance_id FK
        int video_id FK
        int instant_ms
        text type "dossier | parole | vote"
        int deliberation_id FK
        text texte "extrait de la transcription"
    }
    sous_titre {
        int id PK
        int video_id FK
        int debut_ms
        int fin_ms
        text texte
    }
    intervention_video {
        int intervention_id PK
        int video_id FK
        int debut_ms
        int fin_ms
        int ancres "0 : position interpolée"
    }
    moment {
        int id PK
        int seance_id FK
        int video_id FK
        int section_id FK
        text type "echange_vif | reaction_salle | propos_virulents | mise_en_cause"
        text titre
        real score
        int debut_ms
        int fin_ms
        text indices "JSON : extraits, pages du PV, cible"
        text source "transcription (provisoire) | pv"
    }
    moment_elu {
        int moment_id FK
        int elu_id FK
    }
    article {
        int id PK
        int deliberation_id FK
        text titre
        text media
        text url
        text publie_le
        int debat "1 : vocabulaire de controverse"
    }
    impact {
        int deliberation_id PK
        real montant "plus gros montant engagé (dispositif)"
        text montant_extrait
        int nb_articles
        int debat_presse
        text symbolique "enjeu démocratique"
        text axes "JSON : communication, symbolique, budget"
    }
    moment_cle {
        int id PK
        int seance_id FK
        int deliberation_id FK
        int video_id FK
        int debut_ms
        int fin_ms
        text axes
        text source "transcription (provisoire) | pv"
    }
    resume {
        int seance_id PK
        text texte "1 à 4 paragraphes"
        text source "transcription, délibérations, votes"
        text modele
        text empreinte "entrées et consignes"
    }
    thematique {
        int id PK
        text slug UK
        text libelle
        text description
        int ordre
    }
    type_acte {
        int id PK
        text slug UK
        text libelle
        int ordre
    }
    classement {
        int deliberation_id PK
        int type_acte_id FK
        text source "manuel ou modèle"
        text justification
        text classe_le
    }
    deliberation_thematique {
        int deliberation_id FK
        int thematique_id FK
        int principale "1 : principale, 0 : secondaire"
    }
```

Quelques précisions :

- **Positions de vote** : *ne prend pas part au vote* est une déclaration explicite de l'élu
  (comptée dans les tableaux par groupe) ; *non votant* désigne un élu présent ou représenté
  qui n'a pas voté (liste nominative seulement).
- **Groupe politique** : donné par les votes nominatifs du PV (« (Groupe) Nom Prénom »).
  Les PV 2026 du 22 avril et du 26 mars ne le donnent pas (ni tableaux par groupe, ni groupe
  devant les noms), pas plus que les PV d'avant 2024 (sans vote nominatif) ni les listes d'appel
  des délibérations : on prend alors le groupe de l'élu à cette date d'après le référentiel
  (`appartenance`, sous le nom de groupe des PV qui lui correspond), à défaut celui de la séance
  la plus proche **du même mandat** qui le donne (`outils/elus.completer_groupes`, mandats de la
  table `mandat`). Les orateurs sont reconnus d'après la liste d'appel du PV, complétée de celle
  des délibérations (la séance d'installation n'a pas d'intitulé « Présents : »).
- **Identification des élus** (`outils/elus.elu_id`) : par le nom, puis le prénom ou l'initiale
  et la civilité ; un élu garde une seule fiche sous ses différents noms (`elu_variante`, tirée
  des `variantes_orthographe` du référentiel : « Brunel Vieira » devenue « Brunel ») ; entre
  homonymes, la date de la séance départage (membre d'un groupe ce jour-là). Reste ambigu
  « M. le Vice-Président Camus » entre 2023 et 2026 (deux élus de ce nom, même groupe) : sans
  élu rattaché.
- **Noms de groupe des PV** (table `groupe`) : un même groupe à la casse, aux accents ou aux
  tirets près, ou coupé en milieu de mot (« … et de la Société Civ »), n'a qu'une ligne
  (`outils/elus.groupe_id`) ; l'étape 3 rattache au référentiel les noms nouveaux.
- **Recherche plein texte** (insensible aux accents) : tables FTS5 `recherche_deliberation`
  (numéro, titre, commission, texte du PDF sans l'en-tête administratif ni la liste des présents,
  précédé des communes), `recherche_intervention`, `recherche_sous_titre`. Moteur
  (`api/moteur.py`) : tous les mots requis, chacun avec ses variantes de même racine (racinisation
  minimale de Savoy : pluriel, féminin) prises dans le vocabulaire des index (tables `fts5vocab`
  temporaires, créées sur la connexion en lecture seule : rien à stocker) ; expressions (tiret,
  guillemets, lettre isolée collée au mot précédent : « métro E »), `-mot`, `OR`. Classement par
  paliers : requête entière dans le titre, tous les mots dans le titre, requête entière dans le
  texte, puis BM25 (poids des colonnes : numéro 5, titre 10, commission 2, texte 1), puis la date.
  Après un changement des règles d'indexation : `python -m traitement reindexer` (≈ 40 s pour
  37 séances sur un poste). Qualité : `tests/test_recherche.py` (requêtes de référence ; base
  choisie par `CONSEILS_OUVERTS_BASE_RECHERCHE`).
- **Contrôle** : la vue `vote_par_groupe` recalcule les décomptes par groupe à partir des votes
  nominatifs, à comparer avec `scrutin_groupe`.
- **Deux regroupements thématiques** : la commission thématique du PV
  (`deliberation.commission`, donnée de la source) et les thématiques grand public, plus
  fines (`deliberation_thematique` : une principale, au plus deux secondaires), complétées
  par le type d'acte (`classement.type_acte_id`) qui sert de filtre (vœux, subventions,
  achats et ventes…). Le référentiel est dans [`traitement/thematiques.toml`](traitement/thematiques.toml),
  chargé en base à chaque ouverture. Le classement est une donnée produite par la
  plateforme : il est conservé quand les autres étapes sont relancées.
- **Score de division** (vues `scrutin_division` et `deliberation_division_calcul`, recopiée
  dans la table `deliberation_division` par l'étape 9 : la vue parcourt tous les scrutins et
  les débats, plus d'une seconde par requête du site) :
  `|2p − 1|`, où p est la part des « pour » parmi pour, contre, abstention et « ne prend pas
  part au vote » (les non votants sont exclus). 1 : tous les votants dans le même sens ;
  0 : autant de « pour » que d'« autres ». Libellés : *consensuel* (≥ 0,8), *majorité nette*
  (≥ 0,5), *clivé*. Pour une délibération, le score vient de son vote électronique (hors
  amendements) ; sans vote électronique, elle vaut 1 si elle est adoptée sans opposition
  (`base = 'sans_opposition'`), et n'a pas de score si une opposition a été déclarée à main
  levée sans décompte (`base = 'sans_decompte'`). À noter : l'« unanimité » du PV admet des
  abstentions (94 pour, 41 abstentions → « Unanimité », score 0,39).
- **Chapitres** : vues `chapitre_section` (début et fin de chaque point de l'ordre du jour
  dans la vidéo, d'après `intervention_video`) et `scrutin_video` (instant de chaque vote).
  Une délibération se retrouve par sa section (`deliberation.section_id`), une thématique par
  ses délibérations.
- **Moments crousti** (tables `moment`, `moment_elu`, étape 7) : passages animés de la
  séance, avec deux familles d'indices. Au niveau 2, ils sont *provisoires*
  (`moment.source = 'transcription'`) : repérés dans le texte de la vidéo (sous-titres YouTube
  ou Whisper), qui ne donne que le fond des propos et les recadrages (« laissez-moi
  terminer », « concluez »…), sans orateur ni réaction de la salle ; leur titre vient du dernier
  dossier annoncé (repères), donc approximatif. Dès que le PV est synchronisé (niveau 3),
  l'étape repart du PV (`source = 'pv'`) et remplace tous les moments provisoires de la séance.
  Sur la séance du 15/12/2025, la transcription seule retrouve 12 des 17 moments du PV : ceux
  qui manquent tiennent aux didascalies (brouhaha, rumeurs) et aux interruptions.
  - *Forme* (ce que le PV consigne) : réactions de la salle (brouhaha, rumeurs, rires, départ
    de la salle…), interruptions (« … »), recadrages par la présidence, répliques courtes qui
    s'enchaînent entre plusieurs élus.
  - *Fond* (ce qui est dit) : vocabulaire virulent (honte, mépris, hypocrisie, irresponsable…),
    accusations (mensonge, fake news, manipulation, propagande…), procès en électoralisme. Une
    phrase compte une fois ; si elle vise quelqu'un dans la salle (« vous », un élu de la séance
    nommé, l'opposition, la majorité), elle devient une *mise en cause* et pèse plus lourd. Les
    formules de politesse (« vous le savez », « si vous me permettez ») ne comptent pas comme
    cible. Le même lexique s'applique à tous : le ton est repéré, jamais les positions.

  Chaque indice a un poids (poids et lexiques réglables en tête de
  `traitement/etapes/etape_07_moments.py`), les indices distants de moins de 90 s forment un
  moment, retenu à partir d'un score de 2,5 et classé par score ; `moment.indices` garde, pour
  chaque indice, l'extrait, la page du PV et la cible éventuelle ; l'élu visé, s'il est nommé,
  rejoint `moment_elu`. Type du moment = famille d'indices la plus lourde : *échange vif*,
  *réactions dans la salle*, *propos virulents*, *mise en cause*.
  `python -m traitement etape moments DATE` applique de nouveaux poids sans relancer le reste.
- **Résumé** (table `resume`, étape 10) : voir « Résumé de la séance » plus haut.
- **Moments clés** (tables `article`, `impact`, `moment_cle`, étape 8) : décisions à impact,
  évaluées sur trois axes pour chaque délibération publiée. Une délibération devient un
  moment clé dès qu'un axe dépasse son seuil (seuils et lexiques en tête de
  `traitement/etapes/etape_08_moments_cles.py`).
  - *Communication* : articles de presse locale, cherchés automatiquement dans Google
    Actualités (flux RSS, sans clé), entre 45 jours avant et 30 jours après la séance. La
    requête reprend les mots du sujet du titre ; un article n'est retenu que s'il est local
    (Lyon, Métropole, une commune concernée ou un média lyonnais) et que son titre reprend au
    moins deux de ces mots, dont le nom propre du titre s'il y en a un (« Couzon »,
    « Perrache »). Les sites de la Métropole et de la Ville ne sont pas comptés, et les
    désignations de représentants ne sont pas cherchées (la presse y parle de l'organisme). Pour un vœu,
    la requête part de son objet dans le PV (le titre Agora ne dit que le groupe qui le présente). Seuil : 5 articles, ou 3 dont
    un dont le titre emploie le vocabulaire de la controverse (discorde, critique, dénonce…).
    La pertinence d'un article est jugée sur son titre seul : des articles sur le même lieu ou le
    même public peuvent passer, d'où ces seuils exigeants ; pour la même raison, le site n'affiche
    pas la liste des articles (seulement leur nombre, sur la fiche de la délibération).
    Les recherches sont gardées dans `presse/<numero>-<empreinte de la requête>.xml` et relues
    tant que la fenêtre de 30 jours n'est pas close.
  - *Symbolique* : enjeu de transparence et de fonctionnement démocratique, lu dans le titre
    (indemnités et moyens des élus, règlement intérieur, délégations à l'exécutif, cabinet,
    Chambre régionale des comptes, déontologie, participation des habitants).
  - *Budget* : plus gros montant engagé dans le dispositif (« DÉLIBÈRE… »), hors montants
    unitaires, recettes et rappels d'enveloppes déjà votées. Seuil : 10 M€, ou l'un des 3 plus
    gros montants de la séance s'il dépasse 1 M€.

  Au niveau 2, le moment est placé à la première annonce du dossier dans la transcription
  (`moment_cle.source = 'transcription'`) ; dès que le PV est importé, les moments deviennent
  définitifs (`source = 'pv'`) et remplacent les provisoires, placés au début exact du point de
  l'ordre du jour si le PV est synchronisé avec la vidéo.
  `python -m traitement moments-cles DATE` affiche les moments et ce qui les justifie.
- **Délibérations sans vote électronique** (« Pas d'opposition ? Adoptés à l'unanimité ») : pas
  de scrutin ; leur résultat est la phrase du PV (`deliberation.resultat`).

Exemples de requêtes :

```sql
-- Qui a voté quoi sur le budget primitif 2026 ?
SELECT e.nom, e.prenom, g.nom AS groupe, v.position
FROM vote v JOIN scrutin s ON s.id = v.scrutin_id JOIN deliberation d ON d.id = s.deliberation_id
JOIN elu e ON e.id = v.elu_id JOIN groupe g ON g.id = v.groupe_id
WHERE d.numero = '2025-3236' ORDER BY g.nom, e.nom;

-- Délibérations qui parlent de vélo
SELECT numero, titre FROM recherche_deliberation WHERE recherche_deliberation MATCH 'velo';

-- Délibérations les plus clivées
SELECT d.numero, d.titre, dd.division, dd.libelle
FROM deliberation_division dd JOIN deliberation d ON d.id = dd.deliberation_id
WHERE dd.division IS NOT NULL ORDER BY dd.division LIMIT 10;

-- Où en est la vidéo au moment du vote du budget ?
SELECT s.objet, CAST(strftime('%s', s.horodatage) - strftime('%s', v.debut) AS INTEGER) AS seconde
FROM scrutin s JOIN video v ON v.seance_id = s.seance_id WHERE s.objet LIKE 'N° 2025-3236%';
```

- **Mandats et groupes politiques** (tables `mandat`, `groupe_politique`, `appartenance`,
  `groupe_correspondance`, `elu_variante`, `python -m traitement.groupes`) : référentiel daté des
  groupes (majorité ou opposition, orientation, présidence) et de leurs membres (entrée incluse,
  sortie exclue, précision de la date, sources, autres noms), indépendant des noms de groupe tels
  qu'ils sont écrits dans les PV (table `groupe`) ; `groupe_correspondance` relie les deux, mandat
  par mandat. Pas de référentiel pour le mandat 2014-2020 (séances d'avril et juin 2020) : ces
  séances n'ont ni groupe pour leurs élus présents, ni correspondance pour leurs groupes.

À venir : score d'impact des délibérations.
