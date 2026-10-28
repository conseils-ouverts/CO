"""Petites fonctions de normalisation de texte (noms, dates, espaces)."""

import re
import unicodedata
from datetime import date

MOIS = {
    "janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
    "juillet": 7, "août": 8, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11,
    "décembre": 12, "decembre": 12,
}
NOMS_MOIS = (None, "janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
             "septembre", "octobre", "novembre", "décembre")

DATE_FR = re.compile(r"(\d{1,2})(?:er)?\s+(" + "|".join(MOIS) + r")\s+(\d{4})", re.IGNORECASE)


def sans_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def cle(s: str) -> str:
    """Clé de comparaison : minuscules, sans accents ni ponctuation."""
    s = sans_accents(s).lower().replace("œ", "oe")
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def espaces(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


# Traits d'union typographiques (U+2010 à U+2012) de certains PDF (annexes des votes 2021-2023,
# noms de groupe) : « N° 2021‐0772 » doit se lire comme « N° 2021-0772 ».
TIRETS = str.maketrans({"‐": "-", "‑": "-", "‒": "-"})


def tirets(s: str) -> str:
    return s.translate(TIRETS)


def parse_date_fr(s: str) -> date | None:
    """« 15 décembre 2025 », « 1er mars 2024 » → date."""
    m = DATE_FR.search(s)
    if not m:
        return None
    return date(int(m.group(3)), MOIS[m.group(2).lower()], int(m.group(1)))


def date_fr(d: date) -> str:
    """date → « 15 décembre 2025 » (« 1er » pour le premier du mois)."""
    jour = "1er" if d.day == 1 else str(d.day)
    return f"{jour} {NOMS_MOIS[d.month]} {d.year}"
