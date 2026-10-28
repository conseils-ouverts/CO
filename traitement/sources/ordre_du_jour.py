"""Ordre du jour d'une séance (PDF publié sur Agora avant la séance).

Deux parties utiles :
- la « programmation » : rubriques et plages de rapports,
  « - Voirie et mobilités (rapports N° 2026-0216 à N° 2026-0221). » ;
- les « rapports à l'ordre du jour » : numéro puis titre, terminé par la délégation et la
  direction de l'administration qui portent le dossier.
"""

import re
from dataclasses import dataclass
from pathlib import Path

from ..outils.pdf import open_pdf, page_text
from ..outils.textes import espaces

NUMERO = re.compile(r"N°\s*(\d{4}-\d{4})")


@dataclass
class Rapport:
    numero: str
    titre: str
    delegation: str | None
    direction: str | None
    rubrique: str | None = None
    commission: str | None = None   # intertitre « COMMISSION … » qui précède le rapport


def _plage(texte: str) -> list[str]:
    """« N° 2026-0216 à N° 2026-0221 » → tous les numéros de la plage ; les numéros isolés aussi."""
    numeros = NUMERO.findall(texte)
    out: list[str] = []
    for m in re.finditer(r"N°\s*(\d{4})-(\d{4})\s*à\s*N°\s*\d{4}-(\d{4})", texte):
        annee, debut, fin = m.group(1), int(m.group(2)), int(m.group(3))
        out += [f"{annee}-{n:04d}" for n in range(debut, fin + 1)]
    return list(dict.fromkeys(out + numeros))


def split_service(titre: str) -> tuple[str, str | None, str | None]:
    """Titre « … - Délégation X - Direction Y » → (titre, délégation, direction)."""
    delegation = direction = None
    if (i := titre.rfind(" - Délégation")) >= 0:
        tail = titre[i + 3:]
        titre = titre[:i]
        if (j := tail.find(" - Direction")) >= 0:
            delegation, direction = tail[:j].strip(), tail[j + 3:].strip()
        else:
            delegation = tail.strip()
    return titre.strip(), delegation, direction


def parse(path: Path) -> list[Rapport]:
    text = page_text(open_pdf(path))
    rubriques: dict[str, str] = {}
    head, _, body = text.partition("RAPPORTS A L")
    if "PROGRAMMATION" in head:
        programmation = head.split("PROGRAMMATION", 1)[1].split("****", 1)[0]
        for item in re.split(r"\n\s*-\s+", "\n" + programmation):
            item = espaces(item)
            if m := re.match(r"^(?P<nom>[^(]+?)\s*\(rapports?\s+(?P<plage>.+)\)", item):
                for numero in _plage(m.group("plage")):
                    rubriques[numero] = m.group("nom").strip()

    rapports = []
    commission = None
    blocks = re.split(r"(?=^\s*N°\s*\d{4}-\d{4}\s*$)", body, flags=re.M)
    for block in blocks:
        m = re.match(r"^\s*N°\s*(\d{4}-\d{4})\s*\n(.*)$", block, flags=re.S)
        lines, heading = [], None
        for line in (m.group(2) if m else block).splitlines():
            line = line.strip()
            if not line or line.isdigit():         # pied de page : numéro de page seul
                continue
            if line.isupper() and (line.startswith("COMMISSION") or heading is not None):
                heading = espaces(f"{heading or ''} {line.removeprefix('COMMISSION')}")
                continue
            lines.append(line)
        next_commission = None
        if heading:
            name = heading.lower()
            next_commission = name[:1].upper() + name[1:]
        if m:
            titre, delegation, direction = split_service(espaces(" ".join(lines)))
            rapports.append(Rapport(m.group(1), titre, delegation, direction, rubriques.get(m.group(1)),
                                    commission))
        if next_commission:
            commission = next_commission            # vaut pour les rapports suivants
    return rapports
