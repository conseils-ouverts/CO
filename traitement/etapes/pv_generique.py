"""Étape 3 pour les autres collectivités : lecture générique d'un procès-verbal.

La Métropole de Lyon a sa lecture complète (sources/pv/ : présences, scrutins, votes nominatifs).
Ailleurs, les PV n'ont pas la même forme ; on en tire ce qui est commun à tous :

- les points de l'ordre du jour : une ligne qui commence par le numéro complet d'une délibération
  de la séance (« DEL-26-0291 - … » à Toulouse, « D_26_0579 … » à la Ville de Lyon), sinon par son
  rang (« 12 - PLAN DE PROTECTION… » à Nantes, rang = derniers chiffres du numéro) ;
- les prises de parole : « M. Prénom NOM : … », « Mme NOM Prénom, Adjointe : … », « Mme la Maire : … »
  (Nantes, Ville de Lyon), ou une ligne faite des seuls initiale et nom de l'orateur, le texte
  suivant à la ligne (« J-L. MOUDENC », Toulouse) ;
- les réactions de la salle (« Applaudissements. ») ;
- les en-têtes et pieds de page, lignes répétées de page en page, sont retirés.

Un point sans prise de parole (texte des délibérations, sommaire) n'est pas gardé. Un orateur
désigné par sa fonction (« la Maire », « le Président ») n'est pas rattaché à un élu. Les élus
nommés sont créés s'il le faut (outils/elus.py), propres à la collectivité.

Écrit : section, intervention, et pour les délibérations débattues section_id, debattue.
Relancer ensuite les étapes 4 (synchronisation avec la vidéo) et suivantes.
"""

import logging
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field

import pymupdf

from ..flux import Contexte, EtapeIgnoree
from ..outils import db
from ..outils.elus import elu_id as find_elu
from ..outils.textes import cle

log = logging.getLogger(__name__)

CIVILITE = r"(?P<civ>M\.|Mme|MM\.|Monsieur|Madame)"
# « M. Prénom NOM : texte », « Mme NOM Prénom, Adjointe : texte », « Mme la Maire : texte »
PAROLE = re.compile(rf"^{CIVILITE}\s+(?P<qui>[^:]{{2,90}}?)\s*:\s*(?P<texte>.*)$")
# « J-L. MOUDENC » ou « J. CARLES » seuls sur la ligne (Toulouse)
ORATEUR_SEUL = re.compile(r"^(?P<ini>[A-Z][a-zé]?(?:-[A-Z][a-zé]?)?\.)\s+(?P<nom>[A-ZÀ-Ý][A-ZÀ-Ý'’ -]*[A-ZÀ-Ý])\s*$")
FONCTIONS = re.compile(r"(?i)\b(maire|pr[ée]sidente?|vice-pr[ée]sidente?|adjointe?|conseill[eè]re?|rapporteu[rs]e?|"
                       r"secr[ée]taire|d[ée]l[ée]gu[ée]e?)\b")
SALLE = re.compile(r"(?i)^\(?\s*(applaudissements|brouhaha|rires|hu[ée]es|protestations|exclamations|murmures|"
                   r"interruptions?|vives? r[ée]actions?|suspension de s[ée]ance)\b[^.]{0,80}\.?\)?\.?$")
RANG = re.compile(r"^(?P<rang>\d{1,3})\s*[-–]\s+(?P<titre>[A-ZÀ-ÝŒ0-9\"«' ][^a-z]{8,})$")
PARTICULES = {"de", "du", "des", "d'", "d’", "la", "le", "van", "von", "di", "da"}


@dataclass
class Prise:
    type: str
    texte: str
    page: int
    orateur: str | None = None
    fonction: str | None = None
    nom: str | None = None
    prenom: str = ""
    initiale: str | None = None
    civilite: str | None = None


@dataclass
class Point:
    titre: str
    page: int
    numero: str | None = None
    prises: list[Prise] = field(default_factory=list)

    @property
    def paroles(self) -> int:
        return sum(p.type == "parole" for p in self.prises)


def _lignes(pdf) -> list[tuple[int, str]]:
    """Lignes du PV (page, texte), sans les en-têtes et pieds de page répétés."""
    doc = pymupdf.open(pdf)
    pages = [[l.strip() for l in p.get_text().split("\n")] for p in doc]
    gabarit = lambda l: re.sub(r"\d+", "#", l)  # noqa: E731  « Page 30 », « 177/221 »
    frequence = Counter(g for p in pages for g in {gabarit(l) for l in p if l})
    # Un orateur qui parle sur presque chaque page (le président) n'est pas un en-tête.
    repetees = {g for g, n in frequence.items() if n >= max(3, len(pages) * 0.3)
                and not ORATEUR_SEUL.match(g) and not PAROLE.match(g)}
    return [(i, l) for i, p in enumerate(pages, 1) for l in p
            if l and gabarit(l) not in repetees and not re.fullmatch(r"[\d\s/]+|Page \d+( sur \d+)?", l)]


def _civilite(c: str) -> str:
    return "Mme" if c in ("Mme", "Madame") else "M."


def _orateur(m: re.Match) -> Prise | None:
    """« Prénom NOM, Adjointe » → nom, prénom, fonction ; None si ce n'est pas un nom."""
    qui = m.group("qui").strip()
    nom_part, _, fonction = qui.partition(",")
    mots = nom_part.split()
    if not mots or len(mots) > 7 or any(c.isdigit() for c in nom_part):
        return None
    civ = _civilite(m.group("civ"))
    if FONCTIONS.search(nom_part):          # « la Maire », « le Président », « LE MAIRE »
        if mots[0].lower() not in ("le", "la", "l'", "l’"):
            return None
        return Prise("parole", m.group("texte"), 0, orateur=f"{m.group('civ')} {nom_part}",
                     fonction=nom_part.split(maxsplit=1)[-1].capitalize(), civilite=civ)
    nom = [w for w in mots if w.isupper() and len(w.strip("-'’")) > 1 or w.lower() in PARTICULES and w.isupper()]
    prenom = [w for w in mots if w not in nom]
    if not nom or any(w[:1].islower() and w.lower() not in PARTICULES for w in prenom):
        return None                          # « M. le rapporteur a dit » : pas un orateur
    return Prise("parole", m.group("texte"), 0, orateur=f"{m.group('civ')} {qui}",
                 fonction=fonction.strip() or None, nom=" ".join(nom), prenom=" ".join(prenom), civilite=civ)


def lire(pdf, numeros: list[str]) -> list[Point]:
    """Points de l'ordre du jour du PV et leurs prises de parole."""
    complets = sorted(numeros, key=len, reverse=True)
    par_rang = {}
    for n in numeros:
        if m := re.search(r"(\d+)\D*$", n):
            par_rang.setdefault(int(m.group(1)), n)
    lignes = _lignes(pdf)
    # Les numéros complets en tête de ligne suffisent-ils (Toulouse, Ville de Lyon) ? Sinon, les rangs (Nantes).
    par_numero = sum(1 for _, l in lignes if any(l.startswith(n) for n in complets)) >= 2

    points = [Point("Ouverture de la séance", 1)]
    courante: Prise | None = None
    for page, l in lignes:
        numero = None
        if par_numero:
            # Un numéro seul sur sa ligne est une entrée du sommaire, pas un point de l'ordre du jour.
            numero = next((n for n in complets if l.startswith(n) and not l[len(n):len(n) + 1].isalnum()
                           and len(l[len(n):].strip(" -–:")) >= 8), None)
        elif (m := RANG.match(l)) and int(m.group("rang")) in par_rang:
            numero = par_rang[int(m.group("rang"))]
        if numero:
            titre = re.sub(r"^[\s\-–:]+", "", l[len(numero):] if l.startswith(numero) else RANG.match(l).group("titre"))
            points.append(Point(titre.strip() or numero, page, numero))
            courante = None
            continue
        if (m := PAROLE.match(l)) and (p := _orateur(m)):
            p.page = page
            points[-1].prises.append(p)
            courante = p
            continue
        if m := ORATEUR_SEUL.match(l):
            ini, nom = m.group("ini"), m.group("nom").strip()
            courante = Prise("parole", "", page, orateur=f"{ini} {nom}", nom=nom, initiale=ini[0])
            points[-1].prises.append(courante)
            continue
        if len(l) < 90 and SALLE.match(l):
            points[-1].prises.append(Prise("didascalie", l.strip("()"), page))
            courante = None
            continue
        if courante is not None:
            courante.texte = f"{courante.texte} {l}".strip()
        elif points[-1].prises and points[-1].prises[-1].type == "recit":
            points[-1].prises[-1].texte += " " + l
        else:
            points[-1].prises.append(Prise("recit", l, page))
    for pt in points:   # coupures de fin de ligne
        for p in pt.prises:
            p.texte = re.sub(r"(\w)- (\w)", r"\1\2", re.sub(r"\s+", " ", p.texte)).strip()
        pt.prises = [p for p in pt.prises if p.texte]
    return [pt for pt in points if pt.paroles]


def executer(ctx: Contexte) -> str:
    pdf = ctx.dossier / "pv.pdf"
    if not pdf.exists():
        raise EtapeIgnoree("PV pas encore publié")
    conn = ctx.conn
    seance_id = ctx.seance_id()
    delibs = dict(conn.execute("SELECT numero, id FROM deliberation WHERE seance_id = ?", (seance_id,)))
    points = lire(pdf, list(delibs))
    if not points or sum(pt.paroles for pt in points) < 5:
        raise EtapeIgnoree("PV sans prises de parole repérables (forme non reconnue ou PV succinct)")
    jour = ctx.date.isoformat()
    with conn:
        conn.execute("DELETE FROM section WHERE seance_id = ?", (seance_id,))
        conn.execute("UPDATE deliberation SET section_id = NULL WHERE seance_id = ?", (seance_id,))
        elus: dict[tuple, int | None] = {}
        meilleur: dict[str, tuple[int, int]] = {}     # numéro → (prises de parole, section)
        ordre = 0
        for n, pt in enumerate(points, 1):
            section_id = db.insert(conn, "section", {"seance_id": seance_id, "ordre": n, "titre": pt.titre[:300],
                                                     "partie": None, "page_pv": pt.page})
            for p in pt.prises:
                ordre += 1
                elu = None
                if p.nom:
                    k = (cle(p.nom), cle(p.prenom), p.initiale)
                    if k not in elus:
                        try:
                            elus[k] = find_elu(conn, p.nom.title(), p.prenom, initiale=p.initiale,
                                               civilite=p.civilite, jour=jour)
                        except sqlite3.IntegrityError:
                            # Homonymes connus par leur seule initiale (« C. ANDRÉ », « G. ANDRÉ ») : la
                            # fiche (nom, prénom vide) existe déjà pour l'autre ; l'orateur reste sans fiche.
                            elus[k] = None
                    elu = elus[k]
                db.insert(conn, "intervention", {
                    "section_id": section_id, "ordre": ordre, "type": p.type, "orateur": p.orateur,
                    "fonction": p.fonction, "elu_id": elu, "texte": p.texte, "page_pv": p.page})
            if pt.numero and pt.numero in delibs and pt.paroles > meilleur.get(pt.numero, (0, 0))[0]:
                meilleur[pt.numero] = (pt.paroles, section_id)
        for numero, (paroles, section_id) in meilleur.items():
            conn.execute("UPDATE deliberation SET section_id = ?, debattue = ? WHERE id = ?",
                         (section_id, int(paroles > 1), delibs[numero]))
    n_paroles = sum(pt.paroles for pt in points)
    return (f"{len(points)} points, {n_paroles} prises de parole, {len(meilleur)} délibérations rattachées, "
            f"{sum(1 for v in elus.values() if v)} orateurs reconnus")
