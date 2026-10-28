# Veille des lives YouTube

Surveille une chaîne YouTube et enregistre automatiquement ses lives (720p, MP4),
pour archiver les conseils métropolitains de la Métropole de Lyon.

C'est l'**étape 0** du flux de traitement (voir le [README principal](../README.md)) : elle
tourne en continu sur un serveur, indépendamment du reste. L'étape 1 du flux réutilise ensuite les
vidéos enregistrées ici plutôt que de les retélécharger depuis YouTube. Toutes les commandes
ci-dessous se lancent depuis ce dossier `enregistrement/`, sauf mention contraire.

Le flux est récupéré directement auprès de YouTube via [yt-dlp](https://github.com/yt-dlp/yt-dlp),
sans capture d'écran : qualité d'origine, aucun affichage nécessaire.

## Fonctionnement

- Vérifie la page `/live` de la chaîne toutes les 10 min, toutes les minutes autour des
  séances listées dans `config.toml`.
- Quand un live démarre, l'enregistre **depuis son début** (`--live-from-start`), même
  s'il a été détecté en retard ou si le service a redémarré en cours de séance.
- Si yt-dlp s'arrête alors que le live continue, il est relancé. Chaque tentative produit
  un nouveau fichier horodaté : rien n'est jamais écrasé.
- Chaque vidéo est accompagnée d'un `.info.json` (titre, description, dates, URL…).
- Notifications optionnelles via [ntfy](https://ntfy.sh) : live détecté, fin, échecs.

> ⚠️ Seuls les lives **publics** sont détectés : la page `/live` d'une chaîne ignore les
> lives non répertoriés ou privés. Pour ceux-là, utiliser `--record URL`.

Fichiers produits : `../donnees/enregistrements/2026-10-05_09h0112_<titre> [<id>].mp4`, dans le
dossier de données du projet (réglage `enregistrement.dossier` de `config.toml`). L'étape 1 du
flux de traitement range ensuite chaque vidéo dans le dossier de sa séance.
Une séance de 8 h en 720p pèse environ 5 à 8 Go.

## Installation

Le venv est à la racine du dépôt (partagé avec le reste du projet) ; les alias de
[`alias.sh`](../alias.sh) sont les mêmes sur un poste et sur un serveur.

Prérequis : Python ≥ 3.11 et ffmpeg (`sudo apt install ffmpeg python3-venv rsync`).

```bash
cd conseils-ouverts                  # racine du dépôt
python3 -m venv .venv
.venv/bin/pip install -r enregistrement/requirements.txt -r requirements.txt
echo "source $PWD/alias.sh" >> ~/.bash_aliases     # alias du projet
```

## Utilisation

Les alias (fichier [`alias.sh`](../alias.sh) du dépôt) sont les mêmes partout :

```bash
veille --check          # la chaîne est-elle en direct ?
veille                  # surveillance continue (sur le serveur : c'est le service systemd)
veille --record URL     # enregistre tout de suite un live donné
veille-diag 2026-09-28  # résumé de l'enregistrement d'un jour (voir plus bas)
veille-journal          # serveur : journal du service en direct
```

Options : `-c chemin/config.toml`, `-v` pour le détail des échanges avec yt-dlp.
Journal : `enregistrement/logs/veille.log`.

Pour tester sans attendre un vrai live, pointez `chaine.url` vers une chaîne en direct
24h/24 (ex. `https://www.youtube.com/@franceinfo`) avec `depuis_le_debut = false`.

## Déploiement sur un serveur

Les commandes sont à lancer **sur le poste** (💻) ou **sur le serveur** (🖥️) selon
l'indication. Les fichiers de `deploy/` supposent que le service tourne sous l'utilisateur
qui administre le serveur (`debian`, celui des images Debian), avec le dépôt dans
`~/Sources/conseils-ouverts` : adapter les chemins sinon.

### 1. 💻 Accès SSH : alias `serveur`

Ajouter dans `~/.ssh/config` (adapter l'IP, le port et l'utilisateur) :

```
Host serveur
  HostName <ip-du-serveur>
  Port <port-ssh>
  User debian
  IdentityFile ~/.ssh/id_ed25519
  # L'agent GNOME (gcr) peut se bloquer sans afficher la demande de passphrase :
  # on le contourne, la passphrase est demandée dans le terminal.
  IdentityAgent none
  # Une seule saisie de passphrase, connexion réutilisée pendant 10 min.
  ControlMaster auto
  ControlPath ~/.ssh/cm-%C
  ControlPersist 10m
```

Symptôme sans ce réglage : `ssh` ou `rsync` restent figés sans rien demander.
Dépannage : `ssh -v serveur` ; si le blocage survient juste après `Server accepts key`,
c'est l'agent SSH local qui ne parvient pas à signer.

Ouvrir une session avec `ssh serveur` et la garder ouverte : les commandes `rsync`/`scp`
lancées dans un autre terminal réutilisent la connexion sans redemander la passphrase.

### 2. 🖥️ Récupération du code

Cloner le dépôt sur le serveur ; il peut ensuite suivre la branche `main` tout seul
(déploiement continu, facultatif : voir [docs/TECHNIQUE.md](../docs/TECHNIQUE.md#déploiement-continu)) :

```bash
sudo apt install -y git
git clone <adresse du dépôt> ~/Sources/conseils-ouverts
```

Ce qui est propre à chaque machine n'est pas versionné : venv, données, configuration,
cookies et journaux de la veille. Pour envoyer aussi des données (séances déjà traitées) : `rsync -av donnees/ serveur:Sources/conseils-ouverts/donnees/`
(plusieurs Go : vérifier d'abord l'espace libre du serveur avec `ssh serveur df -h /`).

### 3. 🖥️ Installation

```bash
sudo apt update && sudo apt install -y ffmpeg python3-venv rsync
cd ~/Sources/conseils-ouverts
python3 -m venv .venv
.venv/bin/pip install -r enregistrement/requirements.txt -r requirements.txt
echo "source ~/Sources/conseils-ouverts/alias.sh" >> ~/.bash_aliases && source ~/.bash_aliases
cp enregistrement/config.toml.exemple enregistrement/config.toml     # puis l'adapter (étape 7)
```

Python ≥ 3.11 requis (Debian 13 fournit la 3.13).

### 4. 🖥️ Test de détection

```bash
veille --check
```

- `Aucun live en cours.` → passer à l'étape 6.
- `Sign in to confirm you're not a bot` (ou autre erreur) → YouTube bloque l'IP du
  serveur, fréquent chez les hébergeurs : fournir des cookies (étape 5).

### 5. Cookies YouTube (si l'étape 4 échoue)

Les cookies d'une session YouTube connectée font passer le serveur pour un navigateur
ordinaire. **Aucune extension n'est nécessaire** : yt-dlp les extrait lui-même du navigateur.

Piège à connaître : YouTube **renouvelle les cookies** tant que la session reste active
dans le navigateur, ce qui invalide rapidement une copie exportée. D'où un profil de
navigateur dédié, qu'on n'ouvre plus après l'export.

**5.1 💻 Préparer un profil dédié**

1. Créer un **compte Google dédié**, pas un compte personnel : YouTube peut restreindre
   un compte utilisé par un robot.
2. Lancer `firefox -P`, cliquer sur « Créer un profil » et le nommer `veille`.
3. Dans ce profil, se connecter sur youtube.com avec le compte dédié et ouvrir une vidéo.
4. **Fermer complètement Firefox** (yt-dlp ne lit pas les cookies d'un Firefox ouvert).

**5.2 💻 Exporter les cookies**

yt-dlp attend le **chemin complet** du dossier du profil : Firefox le nomme avec un préfixe
aléatoire (ex. `abcd1234.veille`), et son emplacement dépend de l'installation (snap sous
Ubuntu, paquet classique, flatpak). Pour le trouver :

```bash
find ~/snap/firefox ~/.mozilla ~/.var/app/org.mozilla.firefox -maxdepth 4 -type d -name "*.veille" 2>/dev/null
```

Puis, en remplaçant le chemin par celui obtenu :

```bash
cd enregistrement                    # depuis la racine du dépôt
PATH="$PWD/../.venv/bin:$PATH" ../.venv/bin/yt-dlp \
  --cookies-from-browser "firefox:$HOME/snap/firefox/common/.mozilla/firefox/abcd1234.veille" \
  --cookies cookies.txt --skip-download "https://www.youtube.com/@franceinfo/live"
chmod 600 cookies.txt
grep -c LOGIN_INFO cookies.txt    # doit afficher 1 : la session est bien connectée
```

Le `PATH` donne accès au runtime JavaScript (deno) installé dans le venv.

Chrome/Chromium : même principe avec un profil dédié, `--cookies-from-browser "chrome:Profile 2"`.

**Ne plus ouvrir le profil `veille`** ensuite.

**5.3 💻 → 🖥️ Installer les cookies sur le serveur**

```bash
scp cookies.txt serveur:Sources/conseils-ouverts/enregistrement/cookies.txt        # 💻
```

```bash
# 🖥️ Les cookies donnent accès au compte Google : lisibles par leur propriétaire seulement.
chmod 600 ~/Sources/conseils-ouverts/enregistrement/cookies.txt
sed -i 's|^cookies = ""|cookies = "cookies.txt"|' ~/Sources/conseils-ouverts/enregistrement/config.toml
veille --check
sudo systemctl restart veille-live   # si le service tourne déjà : il ne relit sa config qu'au démarrage
```

Tant que la chaîne n'est pas en direct, YouTube répond « pas de live » sans contrôle
anti-robot : un blocage peut donc ne se révéler qu'au premier vrai live. Pour valider
les cookies, tester sur une chaîne en direct (étape 6) plutôt que se fier à `--check`.

**5.4 Renouvellement**

Les cookies expirent au bout de quelques semaines à quelques mois, ou plus tôt si le
profil a été rouvert. Symptôme : le `Sign in to confirm you're not a bot` revient, et une
alerte ntfy est envoyée après 3 échecs consécutifs. Refaire alors 5.1 (étape 3) à 5.3.

### 6. 🖥️ Test d'enregistrement réel

`--check` ne teste que la détection ; le téléchargement du flux peut être bloqué
séparément. Enregistrer une minute d'une chaîne en direct 24h/24 :

```bash
veille --record https://www.youtube.com/@franceinfo/live
```

Couper avec Ctrl+C après une minute : yt-dlp remonte au début du tampon du live, le
fichier peut donc durer plusieurs minutes. Vérifier que la vidéo (`.mp4`) et ses
métadonnées (`.info.json`) sont présentes, puis **supprimer ces fichiers de test** (sinon
l'étape 1 du flux pourrait les prendre pour la vidéo d'une séance du même jour) :

```bash
ls -la ~/Sources/conseils-ouverts/donnees/enregistrements/
rm ~/Sources/conseils-ouverts/donnees/enregistrements/*"[<id>]"*   # <id> : identifiant entre crochets dans le nom
```

### 7. 🖥️ Configuration

`enregistrement/config.toml` est propre à chaque machine (non versionné, pas envoyé par
l'étape 2 ; modèle : `config.toml.exemple`) :

```bash
nano ~/Sources/conseils-ouverts/enregistrement/config.toml
```

- `chaine.url` : chaîne à surveiller (`https://www.youtube.com/@GrandLyonTV`).
- `enregistrement.dossier` : `"../donnees/enregistrements"` (dossier de données du projet).
- `enregistrement.cookies` : `"cookies.txt"` si des cookies sont nécessaires (étape 5).
- `surveillance.seances` : dates des prochains conseils, ex. `"2026-10-05 09:00"`.
- `notifications.ntfy_url` : fortement conseillé, pour être prévenu d'un live, d'une fin
  d'enregistrement ou d'un blocage. Installer l'application ntfy sur son téléphone et
  s'abonner au même sujet (choisir un nom difficile à deviner : les sujets de ntfy.sh
  sont publics).

### 8. 🖥️ Service systemd

Les fichiers de `deploy/` supposent l'utilisateur `debian` et le dépôt dans
`/home/debian/Sources/conseils-ouverts` (à adapter sinon, comme plus haut).

```bash
cd ~/Sources/conseils-ouverts/enregistrement
sudo cp deploy/*.service deploy/*.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now veille-live.service veille-live-restart.timer
veille-journal                     # suivi en direct (Ctrl+C pour quitter)
```

Le service démarre avec le serveur, redémarre en cas de plantage, met yt-dlp à jour à
chaque démarrage et redémarre chaque dimanche à 4h : YouTube change régulièrement et une
version obsolète de yt-dlp finit par échouer.

Après une modification de `config.toml` : `sudo systemctl restart veille-live`.

### Mettre à jour le code

Avec le déploiement continu, pousser sur la branche `main` suffit : le serveur installe le
nouveau code et redémarre la veille dès qu'elle n'enregistre plus. Sans lui : `git pull` sur
le serveur. Dans les deux cas, les fichiers systemd sont à recopier à la main s'ils changent :

```bash
cd ~/Sources/conseils-ouverts
sudo cp enregistrement/deploy/*.service enregistrement/deploy/*.timer /etc/systemd/system/ && sudo systemctl daemon-reload
sudo systemctl restart veille-live     # en dehors d'une séance
```

Le service est confiné : il n'écrit que dans `donnees/enregistrements/`, son journal, le
fichier de cookies et le venv (mise à jour de yt-dlp). Ses caches (yt-dlp, deno) sont
dans `/var/cache/veille-live/`.

## Après une séance : vérifier l'enregistrement

```bash
veille-diag 2026-09-28
```

Résume le live du jour d'après le journal et les fichiers : formats choisis, progression des
fragments (≈ 5 000 par piste pour 7 h), fragments sautés, refus de YouTube (HTTP 403,
anti-robot), taille et durée réelle des fichiers. Un fichier de quelques dizaines de Mo pour
une séance de plusieurs heures signalerait des fragments manqués. Référence : le Conseil du
28 septembre 2026 (7 h 13) a donné 1,9 Go, identique sur le serveur et sur un poste personnel.

## Avant chaque séance

1. `veille --check` sur le serveur : doit répondre sans erreur.
2. `systemctl status veille-live` : le service doit être `active (running)`.
3. Vérifier que la date de la séance figure dans `config.toml` (surveillance toutes les
   minutes autour de la séance, au lieu de toutes les heures).
4. Vérifier l'espace disque (`df -h /`) : prévoir ~1 Go par heure de séance.
