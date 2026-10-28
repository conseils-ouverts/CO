"""En-tête d'un PDF de délibération (publiée sur Agora deux jours environ après la séance).

    Délibération n° 2025-3257  Commission pour avis : proximité, environnement et agriculture
    Commission(s) consultée(s) pour information : …  Commune(s) : Lyon 7ème  Objet : …
    Service : Délégation … - Direction …  Rapporteur : Madame Anne Grosperrin
    Président : …  Présents : Mme L. Arthaud, …  Absents excusés : M. G. Corazzol, Mme É. Baume
    (pouvoir à Mme B. Vessiller)…  Absents non excusés : …

Sans attendre le PV, on en tire la commission, les communes, le service, le rapporteur et la
liste d'appel (identique dans toutes les délibérations de la séance).
"""

import re
from dataclasses import dataclass, field

from ..outils.textes import espaces
from .ordre_du_jour import split_service
from .pv.debats import FONCTION, Appel
from .pv.noms import entrees_appel

FIELDS = ["Commission pour avis", "Commission(s) consultée(s) pour information", "Commune(s)", "Objet",
          "Service", "Rapporteur", "Président", "Nombre de conseillers", "Date de convocation",
          "Secrétaire élu(e)", "Présents", "Absents excusés", "Absents non excusés"]
# Variantes des en-têtes 2026 (« Présidente », « Secrétaire de séance », « Présent s »).
VARIANTES = {"Rapporteur": r"Rapporteure?", "Président": r"Présidente?", "Secrétaire élu(e)": r"Secrétaire (?:élu\(e\)|de séance)",
             "Présents": r"Présent ?s"}
# Fin de la dernière liste : un mot en minuscules ou une parenthèse suivi d'un point
# (les initiales, « L. », ne comptent pas).
END_OF_LIST = re.compile(r"(?<=[a-zà-ÿ)])\.(?:\s|$)")
# « Madame Anne Grosperrin » ; jusqu'en 2023, « Monsieur le Vice-Président Kohlhaas ».
RAPPORTEUR = re.compile(rf"^(?P<civ>Monsieur|Madame)\s+(?P<texte>(?:le|la)\s+(?:{FONCTION})\s+(?P<nom>.+)|.+)$")


@dataclass
class EnTete:
    commission: str | None = None
    communes: str | None = None
    delegation: str | None = None
    direction: str | None = None
    rapporteur: str | None = None          # « Anne Grosperrin », « le Vice-Président Kohlhaas » (avant 2023)
    rapporteur_civilite: str | None = None
    rapporteur_prenom: str = ""            # absent quand le rapporteur est désigné par sa fonction
    rapporteur_nom: str | None = None
    appel: list[Appel] = field(default_factory=list)


def parse(text: str) -> EnTete:
    text = espaces(text)
    positions = sorted((m.start(), m.end(), name) for name in FIELDS
                       for m in [re.search(VARIANTES.get(name, re.escape(name)) + r"\s*:", text)] if m)
    values: dict[str, str] = {}
    for k, (_, end, name) in enumerate(positions):
        stop = positions[k + 1][0] if k + 1 < len(positions) else len(text)
        values[name] = text[end:stop].strip()

    head = EnTete()
    if v := values.get("Commission pour avis"):
        head.commission = v[:1].upper() + v[1:]
    head.communes = values.get("Commune(s)") or None
    if v := values.get("Service"):
        _, head.delegation, head.direction = split_service(" - " + v)
    if m := RAPPORTEUR.match(values.get("Rapporteur", "")):
        head.rapporteur_civilite = "M." if m.group("civ") == "Monsieur" else "Mme"
        head.rapporteur = m.group("texte").strip()
        if m.group("nom"):
            head.rapporteur_nom = m.group("nom").strip()
        else:
            head.rapporteur_prenom, _, head.rapporteur_nom = head.rapporteur.partition(" ")

    for name, statut in (("Présents", "present"), ("Absents excusés", "excuse"), ("Absents non excusés", "absent")):
        liste = values.get(name, "")
        if (m := END_OF_LIST.search(liste)) and name == positions[-1][2]:
            liste = liste[:m.start()]            # dernière liste : la suite est le corps du texte
        liste = liste.rstrip(". ")
        if not liste or liste.lower().startswith("néant"):
            continue
        head.appel += [Appel(statut, e, mandataire) for e, mandataire in entrees_appel(liste)]
    return head
