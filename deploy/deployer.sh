#!/bin/bash
# Déploiement continu : le serveur suit la branche main du dépôt GitHub. Lancé toutes les
# 2 minutes par conseils-ouverts-deploiement.timer ; ne fait rien tant que main n'a pas bougé.
#
# Le serveur va chercher le code lui-même : GitHub ne détient aucun accès au serveur. Un
# commit n'est déployé que si le job « tests » de la CI (.github/workflows/ci.yml) a réussi
# dessus ; si le site ne répond plus après le redémarrage, retour au commit précédent.
#
# Ce qui n'est pas automatique (droits root, à faire à la main, voir docs/TECHNIQUE.md) :
# fichiers systemd, Apache et SSH de deploy/. Le journal le signale quand ils changent.
set -euo pipefail

DEPOT="$(cd "$(dirname "$0")/.." && pwd)"
BRANCHE="${DEPLOIEMENT_BRANCHE:-main}"
VEILLE_A_REDEMARRER="$DEPOT/donnees/.veille-a-redemarrer"
# Dernier commit qui a cassé le site : pas retenté (sinon le site redémarrerait toutes les 2 min).
COMMIT_REFUSE="$DEPOT/donnees/.deploiement-refuse"
cd "$DEPOT"

[ -d .git ] || { echo "pas de dépôt git dans $DEPOT : rien à déployer"; exit 0; }

# Veille à redémarrer (code modifié lors d'un déploiement précédent) : seulement quand elle
# n'enregistre pas (pas de processus yt_dlp en cours), pour ne jamais couper une séance.
redemarrer_veille_si_libre() {
    [ -e "$VEILLE_A_REDEMARRER" ] || return 0
    if pgrep -f "[y]t_dlp" > /dev/null; then
        echo "veille : enregistrement en cours, redémarrage reporté"
        return 0
    fi
    sudo systemctl restart veille-live && rm -f "$VEILLE_A_REDEMARRER" && echo "veille redémarrée"
}

# État du job « tests » de la CI sur un commit : success, failure…, ou vide s'il n'a pas fini.
etat_ci() {
    local depot
    depot="$(git remote get-url origin | sed -E 's#^(https://github.com/|git@github.com:)##; s#\.git$##')"
    curl -sf --max-time 20 -H "Accept: application/vnd.github+json" \
        "https://api.github.com/repos/$depot/commits/$1/check-runs?check_name=tests" |
        python3 -c 'import json, sys
runs = [r for r in json.load(sys.stdin)["check_runs"] if r["status"] == "completed"]
print(runs[0]["conclusion"] if runs else "")'
}

site_repond() {
    for _ in $(seq 1 15); do
        curl -sf --max-time 5 -o /dev/null http://127.0.0.1:8042/api/referentiels && return 0
        sleep 2
    done
    return 1
}

installer_dependances() {
    .venv/bin/python -m pip install -q -r requirements.txt -r enregistrement/requirements.txt
}

# Corps du script dans une fonction : bash le lit en entier avant de commencer, alors que
# git reset remplace ce fichier en cours de route.
main() {
    git fetch --quiet origin "$BRANCHE"
    avant="$(git rev-parse HEAD)"
    apres="$(git rev-parse "origin/$BRANCHE")"
    if [ "$avant" = "$apres" ]; then
        redemarrer_veille_si_libre
        return 0
    fi

    if [ "$(cat "$COMMIT_REFUSE" 2>/dev/null)" = "$apres" ]; then
        redemarrer_veille_si_libre
        exit 0
    fi

    etat="$(etat_ci "$apres" || true)"
    case "$etat" in
        success) ;;
        "") echo "${apres:0:7} : CI pas encore terminée, nouvel essai au prochain passage"; exit 0 ;;
        *) echo "${apres:0:7} : CI en échec ($etat), commit non déployé"; exit 0 ;;
    esac

    echo "déploiement ${avant:0:7} → ${apres:0:7}"
    modifies="$(git diff --name-only "$avant" "$apres")"
    git reset --quiet --hard "$apres"
    if grep -q "requirements" <<< "$modifies"; then
        installer_dependances
    fi
    sudo systemctl restart conseils-ouverts
    if ! site_repond; then
        echo "le site ne répond plus après le déploiement : retour à ${avant:0:7}"
        git reset --quiet --hard "$avant"
        grep -q "requirements" <<< "$modifies" && installer_dependances
        sudo systemctl restart conseils-ouverts
        echo "$apres" > "$COMMIT_REFUSE"
        exit 1
    fi
    echo "site à jour (${apres:0:7})"

    if grep -E "^enregistrement/" <<< "$modifies" | grep -qvE "README|deploy/"; then
        touch "$VEILLE_A_REDEMARRER"
    fi
    redemarrer_veille_si_libre

    systeme="$(grep -E "(^|/)deploy/.*\.(service|timer|conf)$" <<< "$modifies" || true)"
    if [ -n "$systeme" ]; then
        echo "fichiers système modifiés, à installer à la main : $(tr '\n' ' ' <<< "$systeme")"
    fi
}

main "$@"
exit
