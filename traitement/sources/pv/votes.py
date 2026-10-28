"""Annexe « Résultats des votes » du PV : décomptes par groupe, votes nominatifs, rectifications.

Structure de l'annexe (PV 2025) :
1. pages en portrait : pour chaque scrutin électronique, un tableau par groupe
   (position majoritaire, pour, contre, abstention, ne prend pas part au vote) ;
2. pages en paysage (texte tourné) : pour chaque scrutin, un en-tête (objet, date et heure,
   votants…) puis la liste des élus par position, sur deux colonnes, qui déborde d'une
   colonne et d'une page à l'autre ;
3. une page « Liste des demandes de rectification de votes ».

Les deux premières parties listent les mêmes scrutins, dans le même ordre (chronologique).

PV 2026 (nouveau mandat) : pas de tableaux par groupe, et les noms de la liste nominative
sont écrits seuls, sans « (Groupe) » devant ; le groupe vient alors de l'appel.
"""

import logging
import re
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from difflib import get_close_matches

import pymupdf

from ...outils.ocr import Ocr
from ...outils.pdf import Line, fix_ligatures, horizontal_lines, page_bbox, render_rotated, rotated_lines
from ...outils.textes import cle, espaces, tirets

log = logging.getLogger(__name__)

# « Ne prend pas part au vote » : déclaration explicite de l'élu (compté dans les tableaux par
# groupe). « Non votants » : élus présents ou représentés qui n'ont pas voté (liste nominative seule).
POSITIONS = {"pour": "pour", "contre": "contre", "abstention": "abstention",
             "ne prend pas part au vote": "ne_prend_pas_part",
             "non votants": "non_votant", "non votant": "non_votant"}
RESULTATS = {"adoptée", "adopté", "adoptés", "adoptées", "unanimité", "rejetée", "rejeté", "rejetés",
             "rejetées", "retirée", "retiré"}
NUMERO = re.compile(r"^N°\s*(\d{4}-\d{4})")
# Dossier visé par un scrutin, où que soit son numéro dans l'objet : « N° 2025-2954 - … »,
# « AMENDEMENT N°1 - N° 2024-2246 - … », « 2020-2026 N° 2022-1147 - … » (fin d'une ligne précédente).
NUMERO_OBJET = re.compile(r"N°\s*(\d{4}-\d{4})")
VOIX = re.compile(r"^(\d+)\s+voix$")   # « 1 voix » ; les en-têtes disent « 4 Voix »
# « (Groupe) Nom Prénom par procuration à Nom Prénom » ; groupe absent des PV 2026.
VOTER = re.compile(r"^\W*(?:\(?(?P<groupe>[^()]+?)\)\s*)?(?P<nom>.+?)(?:\s+par procuration à\s+(?P<mandataire>.+))?$")
# Colonne gauche / droite des pages en paysage (repère de lecture, largeur ≈ 842).
COLUMN_SPLIT = 400


@dataclass
class GroupCount:
    groupe: str
    position: str
    pour: int
    contre: int
    abstention: int
    ne_prend_pas_part: int


@dataclass
class VoteRow:
    position: str
    voix: int
    source: str                    # texte | ocr
    groupe: str | None = None
    nom: str | None = None         # « Dubois Bertrand Véronique »
    mandataire: str | None = None
    raw: str = ""
    # Pour les lignes à relire par OCR : page et zone dans le repère de lecture.
    page: int | None = None
    zone: tuple[float, float, float, float] | None = None
    elu: object | None = None      # Person, après identification
    elu_mandataire: object | None = None


@dataclass
class Scrutin:
    objet: str = ""
    page: int | None = None
    horodatage: datetime | None = None
    resultat: str | None = None
    mode: str | None = None
    majorite: str | None = None
    votants: int | None = None
    voix_exprimees: int | None = None
    totaux: dict[str, int] = field(default_factory=dict)       # position → voix
    groupes: list[GroupCount] = field(default_factory=list)
    votes: list[VoteRow] = field(default_factory=list)

    @property
    def numero(self) -> str | None:
        m = NUMERO_OBJET.search(self.objet)
        return m.group(1) if m else None

    @property
    def amendement(self) -> bool:
        """Vote sur un amendement (« AMENDEMENT N°1 - N° … », « N° … - Amendement n° 1 … ») et
        non sur la délibération elle-même ; aucun titre de délibération ne contient ce mot."""
        return est_amendement(self.objet)


def est_amendement(objet: str) -> bool:
    return "amendement" in cle(objet)


@dataclass
class Rectification:
    numero: str | None
    objet: str | None              # « Vote sur le rapport »…
    civilite: str
    prenom: str
    nom: str
    groupe: str
    position: str | None
    texte: str
    elu: object | None = None


# --- Tableaux par groupe --------------------------------------------------------------------

GROUP_ROW = re.compile(r"^(?P<groupe>.*?)\s*(?P<position>Pour|Contre|Abstention|(?:Ne )?prend pas part au v(?:o(?:te?)?)?|Non défini|Partagé)?"
                       r"\s+(?P<n>\d+ \d+ \d+(?: \d+)?)$")   # PV jusqu'en 2023 : sans colonne « ne prend pas part »


# Morceaux de l'en-tête « Ne prend pas part au vote » écrits sur une ou deux lignes à part,
# avant ou après la ligne « Groupe Résultat Pour… » selon les PV.
EN_TETE_COUPE = re.compile(r"^(Ne( prend( pas( part( au( vote)?)?)?)?)?|part au vote|au vote|vote)$")
# Ligne de totaux, avec ou sans le mot « Totaux » (absent de certains PV de 2024).
TOTAUX = re.compile(r"^(?:Totaux\s+)?(\d+) (\d+) (\d+)(?: (\d+))?$")


def parse_group_tables(doc: pymupdf.Document, pages: list[int]) -> list[Scrutin]:
    """Tableaux par groupe. Lecture séquentielle : titre du scrutin, ligne d'en-tête
    (« Groupe Résultat Pour… »), lignes de groupe, ligne « Totaux »."""
    scrutins: list[Scrutin] = []
    current: Scrutin | None = None
    in_table = False
    pending_name = ""       # nom de groupe écrit sur une ligne à part
    for index in pages:
        for text in _text_rows(doc[index]) or _pdftotext_rows(doc, index):
            if EN_TETE_COUPE.match(text):
                continue
            if text.startswith("Groupe"):
                in_table = True
                continue
            if not in_table:
                if current is None or current.totaux or current.groupes:
                    current = Scrutin(page=index)
                    scrutins.append(current)
                current.objet = espaces(f"{current.objet} {text}")
                continue
            if m := TOTAUX.match(text):
                current.totaux = dict(zip(("pour", "contre", "abstention", "ne_prend_pas_part"),
                                          (int(n or 0) for n in m.groups())))
                in_table = False
                continue
            m = GROUP_ROW.match(text)
            if not m:
                pending_name = espaces(f"{pending_name} {text}")
                continue
            seul = fix_ligatures(espaces(m.group("groupe")))
            groupe = fix_ligatures(espaces(f"{pending_name} {seul}"))
            if (not seul and not pending_name) or "Totaux" in seul:
                continue        # ligne vide, ou dernier groupe et totaux confondus sur une ligne
            if any(g.groupe in (seul, groupe) for g in current.groupes):
                # Groupe déjà compté : le tableau précédent s'est terminé sans ligne de totaux lisible,
                # et les lignes lues entre-temps sont le titre du scrutin suivant.
                log.warning("Annexe des votes p. %d : tableau sans fin repérée après « %s »", index + 1,
                            current.objet[:60])
                current = Scrutin(page=index, objet=pending_name or "(objet non lu)")
                scrutins.append(current)
                groupe = seul
            pending_name = ""
            pour, contre, abst, nppv = [*map(int, m.group("n").split()), 0][:4]
            current.groupes.append(GroupCount(groupe, m.group("position") or "", pour, contre, abst, nppv))
    for s in scrutins:
        s.objet = fix_ligatures(s.objet)
    return scrutins


def is_results_format(doc: pymupdf.Document, pages: list[int]) -> bool:
    """PV de juin 2020 à mars 2021 : un tableau « Résultats 4248 » par dossier (pages en paysage)."""
    return any("Pouvoirs reçus" in doc[i].get_text() for i in pages[:4])


RESULTATS_DOSSIER = re.compile(r"^\s*Résultats\s+(\d{4})\b")
LIGNE_RESULTATS = re.compile(r"^\s*(?P<groupe>\S.*?)\s{2,}(?P<n>\d+(?:\s+\d+){6})\s*$")
LIBELLES_POSITION = ("Pour", "Contre", "Abstention", "Ne prend pas part au vote")


def parse_results_tables(path, first: int, last: int, annee: str, titres: dict[str, str]) -> list[Scrutin]:
    """Tableaux « Résultats <n° du dossier> » : par groupe, présents, pouvoirs reçus, pour, contre,
    abstention, NPPV, total, puis une ligne TOTAL. Pages tournées : lues avec pdftotext -layout,
    qui rend les colonnes alignées. `titres` : numéro → titre du dossier (débats du PV)."""
    text = tirets(subprocess.run(["pdftotext", "-layout", "-f", str(first + 1), "-l", str(last), str(path), "-"],
                                 capture_output=True, text=True, check=True).stdout)
    scrutins: list[Scrutin] = []
    for line in text.splitlines():
        if m := RESULTATS_DOSSIER.search(line):
            numero = f"{annee}-{m.group(1)}"
            titre = titres.get(numero)
            scrutins.append(Scrutin(objet=f"N° {numero}" + (f" - {titre}" if titre else "")))
            continue
        if not scrutins or not (m := LIGNE_RESULTATS.match(line)):
            continue
        presents, pouvoirs, pour, contre, abst, nppv, total = map(int, m.group("n").split())
        if m.group("groupe").strip().upper() == "TOTAL":
            scrutins[-1].totaux = {"pour": pour, "contre": contre, "abstention": abst, "ne_prend_pas_part": nppv}
            continue
        voix = (pour, contre, abst, nppv)
        position = LIBELLES_POSITION[voix.index(max(voix))] if any(voix) else ""
        if any(g.groupe == espaces(m.group("groupe")) for g in scrutins[-1].groupes):
            # En-tête « Résultats NNNN » du tableau suivant non lu : nouveau scrutin, objet inconnu.
            scrutins.append(Scrutin(objet="(objet non lu)"))
        scrutins[-1].groupes.append(GroupCount(espaces(m.group("groupe")), position, pour, contre, abst, nppv))
    return [s for s in scrutins if s.groupes or s.totaux]


def _pdftotext_rows(doc: pymupdf.Document, index: int) -> list[str]:
    """Repli quand PyMuPDF ne lit aucun texte sur la page (polices de certains PV de 2022) :
    pdftotext, qui les décode, ligne par ligne."""
    if not doc.name:
        return []
    text = subprocess.run(["pdftotext", "-layout", "-f", str(index + 1), "-l", str(index + 1), doc.name, "-"],
                          capture_output=True, text=True).stdout
    rows = [espaces(tirets(l)) for l in text.splitlines()]
    return [r for r in rows if r and not re.match(r"^(Annexe (\d|\()|Résultats des votes|Séance publique|\d+$)", r)]


def _text_rows(page: pymupdf.Page) -> list[str]:
    """Texte de la page ligne par ligne (mots de même hauteur), sans l'en-tête."""
    words = sorted(page.get_text("words"), key=lambda w: (w[1], w[0]))
    rows: list[tuple[float, list]] = []
    for w in words:
        if w[1] < 50:
            continue
        if rows and abs(rows[-1][0] - w[1]) < 2.5:
            rows[-1][1].append(w)
        else:
            rows.append((w[1], [w]))
    out = []
    for _, ws in rows:
        text = tirets(" ".join(w[4] for w in sorted(ws, key=lambda w: w[0])))
        text = re.sub(r"^Annexe \(\d+/\d+\)\s*", "", text)      # en-tête de page « Annexe (26/35) »
        if not text:
            continue
        if not re.match(r"^(Annexe \d|Résultats des votes|Séance publique)", text):
            out.append(text)
    return out


# --- Votes nominatifs ------------------------------------------------------------------------

def parse_nominative(doc: pymupdf.Document, pages: list[int]) -> list[Scrutin]:
    scrutins: list[Scrutin] = []
    current: Scrutin | None = None
    position: str | None = None
    in_header = False
    last_vote: VoteRow | None = None
    last_vote_y = 0.0

    def new_scrutin(index: int) -> Scrutin:
        nonlocal current, in_header, position, last_vote
        current = Scrutin(page=index)
        scrutins.append(current)
        in_header, position, last_vote = True, None, None
        return current

    for index in pages:
        page = doc[index]
        lines = rotated_lines(page)
        for column in (0, 1):
            col_lines = [l for l in lines if (l.x0 >= COLUMN_SPLIT) == bool(column)]
            voter_x = [l.x0 for l in col_lines if l.text.lstrip().startswith("(")] or \
                      [l.x0 for l in col_lines if not l.bold and not VOIX.match(l.text.strip())]
            col_start = min(voter_x) if voter_x else (80 if column == 0 else 436)
            for row in _rows(col_lines):
                texts = [l.text.strip() for l in row]
                voix = next((l for l in reversed(row) if VOIX.match(l.text.strip())), None)
                named = next((l for l in row if l.text.lstrip().startswith("(")), None)
                if voix and named is None:
                    # PV 2026 : nom seul, sans « (Groupe) » devant.
                    named = next((l for l in row if l is not voix and not l.bold and l.x0 < voix.x0
                                  and not VOIX.match(l.text.strip())), None)

                if voix and position and current:
                    in_header = False
                    count = int(VOIX.match(voix.text.strip()).group(1))
                    if named:
                        vote = _voter(named.text, position, count, "texte")
                    else:
                        vote = VoteRow(position, count, "ocr", page=index,
                                       zone=(col_start - 3, voix.y0 - 1.5, voix.x0 - 2, voix.y1 + 1.5))
                    current.votes.append(vote)
                    last_vote, last_vote_y = vote, row[0].y0
                    continue

                first = row[0]
                heading = POSITIONS.get(first.text.strip().lower()) if first.bold else None
                if heading and any(re.match(r"^\d+\s+Voix$", t) for t in texts):
                    if current:
                        position = heading
                        current.totaux[heading] = int(next(t for t in texts if re.match(r"^\d+\s+Voix$", t)).split()[0])
                    in_header = False
                    continue

                joined = " ".join(texts)
                if m := re.search(r"Date du vote\s*:\s*(\d{2}/\d{2}/\d{4} \d{2}:\d{2}:\d{2})", joined):
                    if current is None or current.horodatage is not None:
                        new_scrutin(index)      # objet absent de la couche texte
                    current.horodatage = datetime.strptime(m.group(1), "%d/%m/%Y %H:%M:%S")
                    if "Mode de scrutin" in joined:
                        current.mode = texts[-1] if texts[-1] != "Mode de scrutin :" else None
                    continue
                if current and in_header:
                    if m := re.search(r"Votants\s*:\s*(\d+)", joined):
                        current.votants = int(m.group(1))
                        continue
                    if m := re.search(r"Voix Exprimées\s*:\s*(\d+)", joined):
                        current.voix_exprimees = int(m.group(1))
                        continue
                    if re.search(r"Voix totales|Non votés|Taux d'abstention", joined):
                        continue
                    if joined.startswith("Majorité"):
                        current.majorite = joined
                        continue

                # Objet du scrutin (gras, en début de colonne) et résultat (gras, décalé à droite).
                bold = [l for l in row if l.bold]
                if bold:
                    for l in bold:
                        text = l.text.strip()
                        if text.lower() in RESULTATS and l.x0 - col_start > 150:
                            if not in_header:
                                new_scrutin(index)
                            current.resultat = text
                        elif l.x0 - col_start < 30:
                            if not in_header:
                                new_scrutin(index)
                            current.objet = espaces(f"{current.objet} {text}")
                    continue

                # Suite d'un nom trop long pour la ligne (« … par procuration à Reveyrand » / « Anne »).
                if last_vote and last_vote.source == "texte" and row[0].y0 - last_vote_y < 9:
                    last_vote.raw = f"{last_vote.raw} {joined}"
                    tail = _voter(last_vote.raw, last_vote.position, last_vote.voix, "texte")
                    last_vote.nom, last_vote.mandataire = tail.nom, tail.mandataire
                    continue
                log.debug("Ligne non reconnue p.%d : %s", index + 1, joined)
    return scrutins


def _rows(lines: list[Line]) -> list[list[Line]]:
    rows: list[list[Line]] = []
    for line in sorted(lines, key=lambda l: (l.y0, l.x0)):
        if rows and abs(rows[-1][0].y0 - line.y0) < 2:
            rows[-1].append(line)
        else:
            rows.append([line])
    return [sorted(r, key=lambda l: l.x0) for r in rows]


def _voter(text: str, position: str, voix: int, source: str) -> VoteRow:
    text = espaces(text)
    row = VoteRow(position, voix, source, raw=text)
    if m := VOTER.match(text):
        row.groupe, row.nom = (m.group("groupe") or "").strip() or None, m.group("nom").strip()
        row.mandataire = m.group("mandataire")
    else:
        row.nom = text
    return row


def resolve_ocr(doc: pymupdf.Document, scrutins: list[Scrutin], ocr: Ocr, groupes: list[str]) -> int:
    """Relit par OCR les lignes de vote absentes de la couche texte. Renvoie le nombre de lignes
    restées illisibles."""
    pending = [(s, v) for s in scrutins for v in s.votes if v.source == "ocr" and v.nom is None]
    if not pending:
        return 0
    images = {}
    for _, v in pending:
        key = f"{v.page}:{','.join(f'{c:.1f}' for c in v.zone)}"
        page = doc[v.page]
        images[key] = render_rotated(page, page_bbox(page, *v.zone))
        v.raw = key
    try:
        texts = ocr.read_lines(images)
    except RuntimeError as e:
        log.warning("%s : %d votes ne pourront pas être attribués.", e, len(pending))
        return len(pending)
    unreadable = 0
    for _, v in pending:
        parsed = _voter(texts[v.raw].replace("|", "").strip(), v.position, v.voix, "ocr")
        v.nom, v.mandataire = parsed.nom, parsed.mandataire
        if parsed.groupe:
            match = get_close_matches(parsed.groupe, groupes, n=1, cutoff=0.6)
            v.groupe = match[0] if match else parsed.groupe
        if not v.nom:
            unreadable += 1
    return unreadable


# --- Rectifications --------------------------------------------------------------------------

RECTIF_POSITIONS = {"POUR": "pour", "CONTRE": "contre", "S'ABSTIENT": "abstention",
                    "S’ABSTIENT": "abstention", "NE PREND PAS PART AU VOTE": "ne_prend_pas_part"}


def parse_rectifications(page: pymupdf.Page) -> list[Rectification]:
    out: list[Rectification] = []
    numero = objet = None
    items: list[str] = []

    def flush_items() -> None:
        for item in items:
            if r := _rectification(item, numero, objet):
                out.append(r)
        items.clear()

    for line in horizontal_lines(page):
        text = line.text.strip()
        if m := NUMERO.match(text):
            flush_items()
            numero, objet = m.group(1), None
        elif text.startswith("*"):
            flush_items()
            objet = text.strip("*: ").strip()
        elif text.startswith("- ") and re.match(r"^- (M\.|Mme) ", text):
            flush_items()
            items.append(text)
        elif items:
            items[-1] += " " + text
    flush_items()
    return out


def _rectification(item: str, numero: str | None, objet: str | None) -> Rectification | None:
    m = re.match(r"^- (?P<civ>M\.|Mme) (?P<noms>[^(]+?) \((?:groupe )?(?P<groupe>[^)]*)\)(?P<reste>.*)$", item)
    if not m:
        return None
    tokens = m.group("noms").split()
    nom_tokens = []
    while tokens and tokens[-1].replace("-", "").replace("'", "").isupper():
        nom_tokens.insert(0, tokens.pop())
    position = None
    for label, value in RECTIF_POSITIONS.items():
        if label in m.group("reste"):
            position = value
            break
    return Rectification(numero, objet, m.group("civ"), " ".join(tokens), " ".join(nom_tokens),
                         m.group("groupe"), position, espaces(item.lstrip("- ")))


# --- Assemblage ------------------------------------------------------------------------------

def merge(tables: list[Scrutin], nominative: list[Scrutin]) -> list[Scrutin]:
    """Réunit les deux listes (mêmes scrutins, même ordre) : objet et groupes des tableaux,
    le reste du détail nominatif."""
    if nominative and len(tables) != len(nominative):      # pas de liste nominative avant 2024
        log.warning("Annexe des votes : %d tableaux par groupe mais %d scrutins nominatifs ; "
                    "rapprochement par ordre sur la partie commune.", len(tables), len(nominative))
    merged = []
    for i in range(max(len(tables), len(nominative))):
        t = tables[i] if i < len(tables) else None
        n = nominative[i] if i < len(nominative) else None
        if t and n:
            if n.numero and t.numero and n.numero != t.numero:
                log.warning("Scrutin %d : %s (tableau) ≠ %s (nominatif)", i + 1, t.numero, n.numero)
            n.objet, n.groupes = t.objet, t.groupes
            n.totaux = {**t.totaux, **n.totaux}
            merged.append(n)
        else:
            merged.append(t or n)
    return merged


def check_counts(s: Scrutin) -> list[str]:
    """Compare le détail nominatif aux tableaux par groupe."""
    problems = []
    counted: dict[tuple[str, str], int] = {}
    for v in s.votes:
        key = (cle(v.groupe or "?"), v.position)
        counted[key] = counted.get(key, 0) + v.voix
    for g in s.groupes:
        for pos in ("pour", "contre", "abstention", "ne_prend_pas_part"):
            expected, got = getattr(g, pos), counted.get((cle(g.groupe), pos), 0)
            if expected != got:
                problems.append(f"{g.groupe} / {pos} : {got} au lieu de {expected}")
    return problems
