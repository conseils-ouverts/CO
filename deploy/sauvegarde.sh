#!/bin/bash
# Sauvegarde quotidienne de ce qui n'existe que sur le serveur : la base, les classements
# produits ici (modèle de langue, lexique) et la configuration de la veille. Les PDF et vidéos
# se retéléchargent ou ont une copie sur un poste ; ils ne sont pas inclus.
#
# Résultat : donnees/sauvegardes/AAAA-MM-JJ/ (gardées SAUVEGARDES_JOURS jours). À copier
# ailleurs régulièrement, depuis un poste :
#   rsync -av serveur:Sources/conseils-ouverts/donnees/sauvegardes/ donnees/sauvegardes/
set -euo pipefail
umask 077     # config.toml (adresse ntfy) est dans l'archive : lisible par le seul propriétaire

DEPOT="$(cd "$(dirname "$0")/.." && pwd)"
CIBLE="$DEPOT/donnees/sauvegardes/$(date +%F)"
JOURS="${SAUVEGARDES_JOURS:-14}"

mkdir -p "$CIBLE"
# .backup : copie cohérente même si un traitement écrit dans la base au même moment.
sqlite3 "$DEPOT/donnees/conseils-ouverts.sqlite" ".backup '$CIBLE/conseils-ouverts.sqlite'"
gzip -f "$CIBLE/conseils-ouverts.sqlite"
tar -czf "$CIBLE/fichiers.tar.gz" -C "$DEPOT" --ignore-failed-read \
    classements/modele classements/lexique enregistrement/config.toml
find "$DEPOT/donnees/sauvegardes" -mindepth 1 -maxdepth 1 -type d -mtime +"$JOURS" -exec rm -rf {} +
echo "sauvegarde : $CIBLE ($(du -sh "$CIBLE" | cut -f1))"
