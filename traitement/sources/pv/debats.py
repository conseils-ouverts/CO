"""Découpage du verbatim du PV : sections, dossiers, prises de parole, résultats.

Mise en forme exploitée (PV produits sous Word) :
- titres (présidence, parties, commissions, points de l'ordre du jour) : paragraphes en gras ;
- dossiers : paragraphe commençant en gras par « N° 2025-3257 - … » ;
- orateurs : libellé en gras en tête de paragraphe, « Mme la Vice-Présidente Grosperrin : » ;
- didascalies : paragraphes en italique entre parenthèses, « (Applaudissements). »
"""

import logging
import re
from dataclasses import dataclass, field
from datetime import time

import pymupdf

from ...outils.pdf import Line, horizontal_lines
from ...outils.textes import cle, espaces
from .noms import entrees_appel

log = logging.getLogger(__name__)

# Fonction de l'orateur, en minuscules (« M. le Vice-Président Kohlhaas ») ou en capitales (PV de
# 2020-2021 : « M. LE PRÉSIDENT », « M. LE VICE-PRESIDENT KOHLHAAS », accent parfois omis) ;
# l'article n'est pris qu'avec une fonction (« M. Le Faou » est un nom). « Conseille » : coquille
# d'un PV de 2026.
FONCTION = (r"(?:Vice-)?Présidente?|Conseill(?:er|ère|e)(?:\s+délégu[ée]e?)?|Secrétaire"
            r"|(?:VICE-)?PR[ÉE]SIDENTE?|CONSEILL(?:ER|ÈRE)(?:\s+D[ÉE]L[ÉE]GU[ÉE]E?)?|SECR[ÉE]TAIRE")
# Après le nom, un complément éventuel : « , rapporteure », « , en remplacement de M. le Président… ».
SPEAKER = re.compile(
    r"^(?P<civ>M\.|Mme|MM\.|Mmes)\s+(?:(?:(?:le|la|les|Le|La|Les|LE|LA|LES)\s+)?(?P<fonction>" + FONCTION + r")\s*)?"
    r"(?P<nom>[^:,]*?)\s*(?:,[^:]*)?:$"
)
PLAIN_SPEAKER = re.compile(
    r"^(?:M\.|Mme) (?:le|la) (?:(?:Vice-)?Présidente?|Conseill(?:er|ère))(?: [A-ZÀ-Ý][^:]{0,40})? :"
)
INITIALE = re.compile(r"^(?P<init>[A-ZÀ-Ý])(?:-[A-ZÀ-Ý])?\.\s+(?P<nom>.+)$")
DOSSIER = re.compile(r"^N°\s*(?P<numero>\d{4}-\d{4})\s*-\s*(?P<reste>.*)$", re.S)
NUMERO = re.compile(r"\b(\d{4}-\d{4})\b")
RESULTAT = re.compile(r"^(Adopt|Rejet|Retir)(é|ée|és|ées)\b")
RAPPORTEUR = re.compile(r"^Rapporteure?\s*:\s*(?P<nom>.+?)\.?$")
PARTIE = re.compile(r"^(PREMI[EÈ]RE|DEUXI[EÈ]ME|TROISI[EÈ]ME|QUATRI[EÈ]ME) PARTIE\b")
COMMISSION = re.compile(r"^[IVX]+\s*-\s*COMMISSION\s+(?P<nom>.+)$")
PRESIDENCE = re.compile(r"^Présidence de\s+(?:M\.|Mme)?\s*(?P<nom>.+)$")
APPEL = re.compile(r"^(?P<statut>Présents?|Absents? excusés?|Absents? non excusés?)\s*:\s*(?P<liste>.+)$", re.S)
HEURE = re.compile(r"(\d{1,2})\s*h\s*(\d{2})")
FIN_PHRASE = tuple(".!?:;)»")


@dataclass
class Paragraph:
    page: int
    lines: list[Line]
    text: str

    @property
    def first(self) -> Line:
        return self.lines[0]

    @property
    def bold(self) -> bool:
        return all(l.bold for l in self.lines)

    @property
    def italic(self) -> bool:
        return all(l.italic for l in self.lines)


@dataclass
class Dossier:
    numero: str
    texte: str
    commission: str | None = None
    delegation: str | None = None
    direction: str | None = None


@dataclass
class Intervention:
    type: str                      # parole | didascalie | recit
    texte: str
    page: int
    orateur: str | None = None     # libellé du PV
    civilite: str | None = None
    fonction: str | None = None
    nom: str | None = None         # nom tel qu'écrit dans le libellé (sans fonction)
    president: str | None = None   # « Bruno Bernard » si l'orateur est « M. le Président »
    elu: object | None = None      # Person, après identification


@dataclass
class Section:
    titre: str
    page: int
    partie: str | None = None
    dossiers: list[Dossier] = field(default_factory=list)
    interventions: list[Intervention] = field(default_factory=list)
    rapporteur: str | None = None
    resultats: dict[str, str] = field(default_factory=dict)   # numéro → phrase du PV
    rapporteur_elu: object | None = None


@dataclass
class Appel:
    statut: str                    # present | excuse | absent
    entree: str                    # « Mme É. Baume »
    mandataire: str | None = None  # « Mme B. Vessiller »
    elu: object | None = None
    elu_mandataire: object | None = None


@dataclass
class Debats:
    sections: list[Section]
    appel: list[Appel]
    debut: time | None
    fin: time | None


FONCTIONS = {cle(f): f for f in ("Président", "Présidente", "Vice-Président", "Vice-Présidente", "Conseiller",
                                  "Conseillère", "Conseiller délégué", "Conseillère déléguée", "Secrétaire")}
FONCTIONS |= {"conseille": "Conseiller", "conseille delegue": "Conseiller délégué"}


def fonction(m: re.Match) -> str | None:
    """Fonction d'un libellé d'orateur, toujours écrite « Vice-Présidente », « Conseiller délégué »."""
    if not (f := m.group("fonction")):
        return None
    return FONCTIONS.get(cle(f), espaces(f))


def _join(lines: list[Line]) -> str:
    out = ""
    for line in lines:
        text = line.text.strip()
        if not out:
            out = text
        elif out.endswith("-") and not out.endswith(" -") and text[:1].isalnum():
            out += text          # mot coupé en fin de ligne
        else:
            out += " " + text
    return espaces(out)


def paragraphs(doc: pymupdf.Document, first: int, last: int) -> tuple[list[Paragraph], dict[int, int]]:
    """Regroupe les lignes des pages [first, last[ en paragraphes. Renvoie aussi, pour chaque
    index de page, le numéro de page imprimé."""
    printed: dict[int, int] = {}
    paras: list[Paragraph] = []
    current: list[Line] = []

    def flush() -> None:
        if current:
            paras.append(Paragraph(current[0].page, list(current), _join(current)))
            current.clear()

    for index in range(first, last):
        page_lines = horizontal_lines(doc[index])
        body = []
        for line in page_lines:
            # En-tête, pied de page, numéro de page (parfois imprimé en grand sur la
            # première page des débats).
            if line.text.strip().isdigit():
                printed.setdefault(index, int(line.text.strip()))
                continue
            if line.size < 8.5:
                continue
            body.append(line)
        printed.setdefault(index, index + 1)
        for line in body:
            if current:
                prev = current[-1]
                new_page = line.page != prev.page
                gap = line.y0 - prev.y1
                starts_block = bool(line.bold_prefix.strip()) and not prev.bold
                if new_page:
                    # Un paragraphe coupé par un saut de page continue en minuscule, sans titre.
                    cont = (not line.bold_prefix.strip() and not line.italic and line.x0 < 120
                            and not _join(current).endswith(FIN_PHRASE))
                    if not cont:
                        flush()
                elif gap > 4 or starts_block or abs(line.x0 - prev.x0) > 40 and gap > 1:
                    flush()
            current.append(line)
    flush()
    return paras, printed


def _dossier(text: str) -> Dossier | None:
    m = DOSSIER.match(text)
    if not m:
        return None
    reste = m.group("reste")
    d = Dossier(m.group("numero"), text)
    first = reste.split(" - ", 1)[0]
    if first[:1].islower():
        d.commission = first[0].upper() + first[1:]
    if (i := reste.rfind(" - Délégation")) >= 0:
        tail = reste[i + 3:]
        if (j := tail.find(" - Direction")) >= 0:
            d.delegation, d.direction = tail[:j].strip(), tail[j + 3:].strip()
        else:
            d.delegation = tail.strip()
    return d


def _heure(text: str) -> time | None:
    if m := HEURE.search(text):
        return time(int(m.group(1)), int(m.group(2)))
    return None


def parse(doc: pymupdf.Document, first: int, last: int) -> Debats:
    paras, printed = paragraphs(doc, first, last)
    sections: list[Section] = []
    appel: list[Appel] = []
    debut = fin = None
    partie = commission = president = None
    speaker: Intervention | None = None    # dernier orateur de la section
    mentioned: list[str] = []               # dossiers cités depuis le dernier résultat
    amendement = False
    last_was_dossier = False

    def section(titre: str, page: int) -> Section:
        nonlocal speaker, mentioned, amendement
        s = Section(titre=titre, page=page, partie=partie)
        sections.append(s)
        speaker, mentioned, amendement = None, [], False
        return s

    current = section("Ouverture de la séance", printed[first])

    for p in paras:
        text, page = p.text, printed[p.page]
        first_line = p.first
        is_dossier = first_line.bold_prefix.strip().startswith("N°") and DOSSIER.match(text)

        if is_dossier:
            dossier = _dossier(text)
            if dossier.commission is None and commission:
                dossier.commission = commission
            if not last_was_dossier:
                current = section(f"Dossier n° {dossier.numero}", page)
            else:
                current.titre = "Dossiers n° " + ", ".join(d.numero for d in current.dossiers + [dossier])
            current.dossiers.append(dossier)
            last_was_dossier = True
            continue
        last_was_dossier = False

        label = espaces(first_line.bold_prefix)
        if label and not label.endswith(":") and text[len(label):].lstrip().startswith(":"):
            label = text[:text.index(":", len(label)) + 1]    # deux-points hors du gras
        speaker_match = SPEAKER.match(label) if label.endswith(":") else None
        if not speaker_match and (m := PLAIN_SPEAKER.match(text)):
            label, speaker_match = m.group(0), SPEAKER.match(m.group(0))  # libellé oublié hors du gras

        if p.bold and not speaker_match:
            first_text = first_line.text.strip()
            if m := PRESIDENCE.match(first_text):
                president = m.group("nom").strip()
            elif PARTIE.match(text):
                partie, commission = first_text, None
            elif m := COMMISSION.match(text):
                nom = m.group("nom").lower()
                commission = nom[0].upper() + nom[1:]
            elif current.dossiers and not current.interventions:
                current.titre += " : " + text    # sous-titre du dossier (« Désignation… »)
            else:
                current = section(text, page)
                commission = None   # nouveau point de l'ordre du jour, hors commission
            continue

        if p.italic and text.startswith("("):
            current.interventions.append(Intervention("didascalie", text, page))
            if "levée" in text and (h := _heure(text)):
                fin = h
            continue
        if p.italic and first_line.x0 > 120:
            continue    # sous-titre de partie

        if m := RAPPORTEUR.match(text):
            if current.dossiers:
                current.rapporteur = m.group("nom")
            continue

        if speaker_match:
            nom = speaker_match.group("nom") or None
            fonction_ = fonction(speaker_match)
            speaker = Intervention(
                "parole", text[len(label):].strip(), page, orateur=label.rstrip(": ").strip(),
                civilite=speaker_match.group("civ"), fonction=fonction_, nom=nom,
                president=president if fonction_ and fonction_.startswith("Président") and not nom else None,
            )
            current.interventions.append(speaker)
        elif m := APPEL.match(text):
            label = m.group("statut")
            statut = "present" if label.startswith("Présent") else "absent" if " non " in label else "excuse"
            appel += [Appel(statut, e, mandataire) for e, mandataire in entrees_appel(m.group("liste"))]
            current.interventions.append(Intervention("recit", text, page))
        else:
            if "se sont réunis" in text and debut is None:
                debut = _heure(text)
            last = current.interventions[-1] if current.interventions else None
            if speaker is None:
                current.interventions.append(Intervention("recit", text, page))
            elif last is speaker or (last and last.type == "parole" and last.orateur == speaker.orateur):
                last.texte += "\n\n" + text
            else:
                # L'orateur reprend après une didascalie.
                speaker = Intervention("parole", text, page, orateur=speaker.orateur,
                                       civilite=speaker.civilite, fonction=speaker.fonction,
                                       nom=speaker.nom, president=speaker.president)
                current.interventions.append(speaker)

        # Suivi des votes annoncés en séance, pour attribuer « Adopté. » au bon dossier.
        numeros = {d.numero for d in current.dossiers}
        for n in NUMERO.findall(text):
            if n in numeros and n not in mentioned:
                mentioned.append(n)
        if "amendement" in text.lower() and ("aux voix" in text or "vote" in text.lower()):
            amendement = True
        said = text[len(label):].strip() if speaker_match else text
        if m := RESULTAT.match(said):
            if amendement:
                amendement = False     # le résultat porte sur l'amendement, pas sur le dossier
            else:
                # « Adoptés » vaut pour tous les dossiers du groupe ; « Adopté » pour le dernier cité.
                plural = m.group(2) in ("és", "ées")
                pending = sorted(n for n in numeros if n not in current.resultats)
                for n in (pending if plural or not mentioned else mentioned):
                    current.resultats.setdefault(n, said)
            mentioned = []

    return Debats(sections=[s for s in sections if s.interventions or s.dossiers],
                  appel=appel, debut=debut, fin=fin)
