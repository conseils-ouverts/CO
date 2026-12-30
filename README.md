# Conseils ouverts — le moteur de recherche des conseils de Lyon, Lille, Nantes et Toulouse

Initiative citoyenne pour explorer ce qui se dit et se décide dans les conseils de huit
collectivités : la Métropole de Lyon (depuis 2020), la Ville de Lyon, la Métropole européenne de
Lille, la Ville de Lille, Nantes Métropole, la Ville de Nantes, Toulouse Métropole et la Ville de
Toulouse (depuis le début du mandat 2026-2032). Vidéos des séances, délibérations,
procès-verbaux, votes. Ajouter une collectivité : un bloc dans `traitement/collectivites.toml`
(voir [docs/TECHNIQUE.md](docs/TECHNIQUE.md#plusieurs-collectivités)).
Posture : **apolitique, factuelle, pédagogique, sourcée** ; tout ce que la plateforme affiche
renvoie à sa source (page du PV, document Agora, instant de la vidéo).

| En ligne | Adresse |
|---|---|
| Site | https://conseils-ouverts.org |
| API publique (lecture seule, sans clé) | https://conseils-ouverts.org/api/v1 — [documentation](front/documentation/API.md) |
| Serveur MCP (pour les assistants IA) | https://conseils-ouverts.org/mcp — [documentation](front/documentation/MCP.md) |

Pour réutiliser les données, l'API et le MCP suffisent. Ce dépôt sert à faire tourner sa
propre instance : tout le code, du recueil des sources jusqu'au site.

## Comment ça marche

1. **La veille** (`enregistrement/`, facultative) enregistre chaque live du Conseil : la
   Métropole rend la vidéo privée quelques secondes après la fin.
2. **Le flux de traitement** (`traitement/`) rassemble, pour une séance, les documents d'Agora,
   la vidéo et son texte, puis en tire la base SQLite : délibérations, débats, votes, chapitres
   de la vidéo, moments clés. Il passe par **trois niveaux** qui suivent le rythme de
   publication de la Métropole :

   | Niveau | Quand | Ce qui arrive |
   |---|---|---|
   | 1 | jour de la séance | ordre du jour, vidéo |
   | 2 | 2 jours après environ | délibérations, compte-rendu |
   | 3 | plusieurs mois après | procès-verbal : débats, votes nominatifs |

   Chaque niveau complète le précédent sans rien effacer. Sur le serveur, **le suivi
   automatique** (`python -m traitement.suivi`) lance chaque niveau dès que la source publie,
   pour les 8 collectivités ; les commandes à la main restent possibles.
3. **La plateforme** (`api/`, `front/`) lit la base : site, API publique, serveur MCP.

## Installer

Debian ou Ubuntu, Python ≥ 3.11 :

```bash
sudo apt install git ffmpeg python3-venv tesseract-ocr tesseract-ocr-fra sqlite3
git clone <adresse du dépôt> conseils-ouverts && cd conseils-ouverts
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt -r enregistrement/requirements.txt
echo "source $PWD/alias.sh" >> ~/.bash_aliases && source ~/.bash_aliases
```

Facultatif, pour transcrire une vidéo sans sous-titres (≈ 1 Go) :
`.venv/bin/pip install -r requirements-transcription.txt`.

| Alias | Rôle |
|---|---|
| `traitement …` | flux de traitement (`python -m traitement`) |
| `plateforme` | site et API en local : http://127.0.0.1:8042 |
| `veille …`, `veille-diag <date>`, `veille-journal` | veille des lives, diagnostic, journal du service |

## Premiers pas

Traiter une séance passée, puis l'afficher :

```bash
traitement niveau 3 2024-06-24 --sans-video
plateforme                                  # puis http://127.0.0.1:8042
```

`--sans-video` ne télécharge pas la vidéo (le site la lit depuis YouTube) ; `--video ID`
(répétable) impose les vidéos YouTube si la recherche automatique se trompe. Si YouTube
demande de « confirmer que vous n'êtes pas un robot », lui fournir des cookies avant la commande :
`traitement --cookies enregistrement/cookies.txt niveau 3 …` (voir [enregistrement/README.md](enregistrement/README.md)).
`traitement etat <date>` dit où en est une séance ; `traitement seances --annee 2024` liste les
séances publiées sur Agora.

Pour reprendre tout l'historique 2020-2026 d'un coup : [docs/TECHNIQUE.md](docs/TECHNIQUE.md#archives-2020-2026).

### Classement thématique

Chaque délibération reçoit un thème et un type d'acte. Trois sources, par ordre de priorité :

1. un CSV relu à la main, `classements/conseil_<date>.csv` ;
2. un modèle de langue, par n'importe quelle API compatible OpenAI :

   ```bash
   export LLM_URL=https://…/v1 LLM_CLE=…    # adresse et clé de l'API ; LLM_MODELE si besoin
   .venv/bin/python -m traitement.classement_llm classer 2024-06-24
   ```

3. à défaut, un lexique (moins juste) : `.venv/bin/python -m traitement.classement_auto classer`.

Puis réimporter : `traitement niveau 3 2024-06-24 --depuis classement`.

## Suivre une séance en direct

1. **Avant la séance** : installer la veille ([enregistrement/README.md](enregistrement/README.md)),
   ajouter la date et l'heure dans `enregistrement/config.toml` (liste `seances`), redémarrer
   la veille et vérifier `veille --check`. Prévoir 1 Go de disque par heure de séance.
2. **Ensuite, rien à faire** si le suivi automatique est en service
   ([docs/TECHNIQUE.md](docs/TECHNIQUE.md#suivi-automatique)) : une demi-heure après la fin du
   live, la séance passe au niveau 1 avec la transcription (environ 2 h sur le serveur) et son
   résumé ; chaque nuit, le suivi regarde si les délibérations (niveau 2) ou le procès-verbal
   (niveau 3) sont publiés. `python -m traitement.suivi etat` montre où en est chaque séance.

À la main, sans le suivi :

```bash
veille-diag 2026-10-28
mkdir -p donnees/journaux
nohup .venv/bin/python -m traitement niveau 1 2026-10-28 --transcrire > donnees/journaux/2026-10-28.log 2>&1 &
```

puis `traitement niveau 2 2026-10-28` quand les délibérations sont publiées (Agora, quelques
jours après), précédé du classement thématique, et `traitement niveau 3 2026-10-28` quand le
procès-verbal l'est (plusieurs mois après).

## Mettre en ligne

[docs/TECHNIQUE.md](docs/TECHNIQUE.md#mise-en-ligne-du-site) décrit l'installation sur un
serveur Debian : API en service systemd confiné, Apache en HTTPS (Let's Encrypt), en-têtes de
sécurité, sauvegardes quotidiennes, et en option le déploiement continu (le serveur suit la
branche `main` du dépôt et ne déploie que les commits validés par la CI). Les fichiers de
[`deploy/`](deploy/) supposent l'utilisateur `debian`, le dépôt dans
`~/Sources/conseils-ouverts` et le domaine conseils-ouverts.org : à adapter.

### Consulter l'audience

La mesure d'audience ([Liwan](docs/TECHNIQUE.md#mesure-daudience), sans cookie) n'est pas
publique : son tableau de bord se consulte par un tunnel SSH depuis un poste.

```bash
ssh -L 9042:127.0.0.1:9042 serveur          # laisser la session ouverte
```

`serveur` est à remplacer par le nom d'hôte du serveur (ou son alias dans `~/.ssh/config`).
Puis ouvrir http://localhost:9042 et se connecter avec le compte administrateur de Liwan.

## En cas de problème

| Symptôme | Piste |
|---|---|
| YouTube refuse (« not a bot ») | fournir des cookies : voir [enregistrement/README.md](enregistrement/README.md) |
| Une étape s'arrête en erreur | `traitement etat <date>`, puis relancer depuis l'étape : `--depuis N` |
| Le site n'affiche pas la séance | redémarrer le site, puis `journalctl -u conseils-ouverts` |
| La veille n'a rien enregistré | `veille-diag <date>`, `veille-journal` |

## Pour aller plus loin

- [docs/TECHNIQUE.md](docs/TECHNIQUE.md) : les étapes du flux une à une, l'organisation du code,
  les particularités des sources, le schéma de la base et des exemples de requêtes SQL.
- [enregistrement/README.md](enregistrement/README.md) : la veille des lives (installation,
  cookies YouTube, service).
- [front/documentation/](front/documentation/) : API publique et serveur MCP.
