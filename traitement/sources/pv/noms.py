"""Identification des élus à partir des différentes façons dont le PV les nomme.

- Liste d'appel : « Mme V. Dubois Bertrand » (civilité, initiale, nom) — liste complète. Avant
  2024 : « M. Bernard, Mmes Baume, Vessiller, MM. Azcué, Badouard » (sans initiale, sauf entre
  homonymes, et avec des civilités groupées jusqu'en 2021).
- Votes nominatifs : « Dubois Bertrand Véronique » (nom puis prénom).
- Orateurs : « Mme la Conseillère Dubois Bertrand », parfois avec l'initiale.
- Rectifications de vote : « Mme Véronique DUBOIS BERTRAND ».
- Présidence : « Bruno Bernard » (prénom puis nom).

La liste d'appel sert de référence ; les votes complètent les prénoms.
"""

import re
from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from ...outils.textes import cle, espaces

# Initiale facultative ; « M V. Lungenstrass » : point de la civilité parfois oublié.
ENTRY = re.compile(r"^(?P<civ>Mme|M\.?)\s+(?:(?P<init>[A-ZÀ-Ý](?:[-\\][A-ZÀ-Ý])?)\.?\s+)?(?P<nom>\S.*)$")
CIVILITE = re.compile(r"^(?P<civ>MM\.?|Mmes|Mme|M\.?)\s+")
CIVILITES = {"MM": "M.", "M": "M.", "Mmes": "Mme", "Mme": "Mme"}
POUVOIR = re.compile(r"\(pouvoir à\s+(.+?)\)")


@dataclass
class Person:
    civilite: str | None
    initiale: str | None      # première lettre du prénom
    nom: str
    prenom: str = ""
    _prenoms: Counter = field(default_factory=Counter, repr=False)

    def add_prenom(self, prenom: str, weight: int = 1) -> None:
        """Retient l'orthographe du prénom la plus fréquente (l'OCR peut se tromper)."""
        if prenom:
            self._prenoms[prenom] += weight
            self.prenom = self._prenoms.most_common(1)[0][0]


def parse_entry(text: str) -> tuple[str, str | None, str] | None:
    """« Mme L. Arthaud » → ("Mme", "L", "Arthaud") ; « M. Bernard » → ("M.", None, "Bernard")."""
    text = text.strip().rstrip(".").replace("\\", "-")
    if m := ENTRY.match(text):
        init = m.group("init")
        return CIVILITES[m.group("civ").rstrip(".")], init[0] if init else None, m.group("nom").strip()
    return None


def entrees_appel(liste: str) -> list[tuple[str, str | None]]:
    """Une liste d'appel (« Présents : … », « Absents excusés : … » des PV et des délibérations)
    → [(entrée, mandataire)], chaque entrée avec sa civilité :
    « M. Bernard, Mmes Baume, Vessiller (pouvoir à M. Payre), M V. Lungenstrass » →
    [("M. Bernard", None), ("Mme Baume", None), ("Mme Vessiller", "M. Payre"), ("M. V. Lungenstrass", None)].
    Pouvoir transmis en cours de séance (« pouvoir à M. V. Monot puis Mme V. Brunel ») : le premier."""
    out, civ = [], None
    for part in re.split(r",\s*(?![^()]*\))", liste):      # virgules hors parenthèses
        part, mandataire = espaces(part).rstrip("."), None
        if pm := POUVOIR.search(part):
            mandataire = re.split(r"\s+puis\s+", pm.group(1))[0]
            part = part[:pm.start()].strip()
        if m := CIVILITE.match(part):
            civ, part = CIVILITES[m.group("civ").rstrip(".")], part[m.end():]
        if civ and part:
            out.append((f"{civ} {part}", mandataire))
    return out


def _ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


class Roster:
    def __init__(self) -> None:
        self.people: list[Person] = []

    def add(self, civilite: str | None, initiale: str | None, nom: str) -> Person:
        for p in self.people:
            if cle(p.nom) == cle(nom) and (not initiale or not p.initiale or cle(p.initiale) == cle(initiale)):
                return p
        person = Person(civilite, initiale, nom)
        self.people.append(person)
        return person

    def by_entry(self, text: str) -> Person | None:
        if parsed := parse_entry(text):
            return self.add(*parsed)
        return None

    def match_nom_prenom(self, text: str) -> tuple[Person, str] | None:
        """« Dubois Bertrand Véronique » → (personne, « Véronique ») par préfixe exact."""
        k = cle(text)
        best = None
        for p in self.people:
            pk = cle(p.nom)
            if k != pk and not k.startswith(pk + " "):
                continue
            rest_key = k[len(pk):].strip()
            if p.initiale and rest_key and cle(p.initiale) != rest_key[0]:
                continue
            if best is None or len(pk) > len(cle(best.nom)):
                best = p
        if best is None:
            return None
        n = len(best.nom.split())
        return best, " ".join(text.split()[n:])

    def match_fuzzy(self, text: str, cutoff: float = 0.8) -> tuple[Person, str] | None:
        """Comme match_nom_prenom, mais tolère les erreurs d'OCR (« Burllon Carole »)."""
        if found := self.match_nom_prenom(text):
            return found
        tokens = text.split()
        best, best_score, best_prenom = None, cutoff, ""
        for i in range(1, len(tokens)):
            nom, prenom = " ".join(tokens[:i]), " ".join(tokens[i:])
            for p in self.people:
                score = _ratio(cle(nom), cle(p.nom))
                if p.prenom:
                    score = (score + _ratio(cle(prenom), cle(p.prenom))) / 2
                if p.initiale and prenom and cle(prenom)[:1] != cle(p.initiale):
                    score -= 0.15
                if score > best_score:
                    best, best_score, best_prenom = p, score, prenom
        return (best, best_prenom) if best else None

    def match_nom(self, nom: str, initiale: str | None = None, civilite: str | None = None,
                  prenom: str | None = None) -> Person | None:
        """Nom seul (orateurs, rapporteurs), départagé si besoin par l'initiale, la civilité, le prénom."""
        candidates = [p for p in self.people if cle(p.nom) == cle(nom)]
        if not candidates:
            candidates = [p for p in self.people if _ratio(cle(p.nom), cle(nom)) >= 0.85]
        if len(candidates) > 1 and initiale:
            candidates = [p for p in candidates if cle(p.initiale or "") == cle(initiale)] or candidates
        if len(candidates) > 1 and civilite:
            candidates = [p for p in candidates if p.civilite == civilite] or candidates
        if len(candidates) > 1 and prenom:
            candidates = [p for p in candidates if cle(p.prenom) == cle(prenom)] or candidates
        return candidates[0] if len(candidates) == 1 else None

    def match_prenom_nom(self, text: str) -> Person | None:
        """« Bruno Bernard » (prénom puis nom)."""
        tokens = text.split()
        for i in range(1, len(tokens)):
            prenom, nom = " ".join(tokens[:i]), " ".join(tokens[i:])
            if p := self.match_nom(nom, initiale=prenom[0], prenom=prenom):
                return p
        return None
