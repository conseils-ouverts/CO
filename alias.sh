# Alias du projet, identiques sur les postes de travail et sur le serveur.
# À charger depuis ~/.bash_aliases :   source <dossier du dépôt>/alias.sh
CONSEILS_OUVERTS="${CONSEILS_OUVERTS:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"

alias veille="env -C $CONSEILS_OUVERTS/enregistrement $CONSEILS_OUVERTS/.venv/bin/python -m veille_live"
alias veille-diag="env -C $CONSEILS_OUVERTS/enregistrement $CONSEILS_OUVERTS/.venv/bin/python -m veille_live.diagnostic"
alias traitement="env -C $CONSEILS_OUVERTS $CONSEILS_OUVERTS/.venv/bin/python -m traitement"
alias plateforme="env -C $CONSEILS_OUVERTS $CONSEILS_OUVERTS/.venv/bin/python -m api"
# Serveur : journaux des services (veille en direct, déploiement).
alias veille-journal="journalctl -u veille-live -f"
alias deploiement-journal="journalctl -u conseils-ouverts-deploiement -n 50"
