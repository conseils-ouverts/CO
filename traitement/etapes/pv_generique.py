"""Étape 3 pour les autres collectivités : lecture générique d'un procès-verbal.

La Métropole de Lyon a sa lecture complète (sources/pv/ : présences, scrutins, votes nominatifs).
Ailleurs, les PV n'ont pas la même forme ; on en tire ce qui est commun à tous :

- les points de l'ordre du jour : une ligne qui commence par le numéro complet d'une délibération
  de la séance (« DEL-26-0291 - … » à Toulouse, « D_26_0579 … » à la Ville de Lyon), sinon par son
  rang (« 12 - PLAN DE PROTECTION… » à Nantes, rang = derniers chiffres du numéro ; en 2020-2022,
  « 03 - Charte de déontologie… », titre en minuscules reconnu à sa ressemblance avec celui d'une délibération) ;
- les points annoncés « Mme la MAIRE donne lecture du dossier no 2, intitulé : » (Ville de Nantes, 2020-2022) ;
- les délibérations votées après le débat de leur chapitre (Ville de Toulouse) : « 4.2 », le titre,
  « …-(Jeunesses - - 26-0396) », le vote des groupes, « Adopté » ; le débat qui précède un ou plusieurs
  de ces blocs consécutifs leur est rattaché ;
- les prises de parole : « M. Prénom NOM : … », « Mme NOM Prénom, Adjointe : … », « Mme la Maire : … »
  (Nantes, Ville de Lyon), « Mme la MAIRE – … », « Monsieur NOM - … » (Ville de Nantes 2020-2022,
  Ville de Lille), ou une ligne faite des seuls initiale et nom de l'orateur, le texte
  suivant à la ligne (« J-L. MOUDENC », Toulouse) ;
- les réactions de la salle (« Applaudissements. ») ;
- les en-têtes et pieds de page, lignes répétées de page en page, sont retirés.

Un point sans prise de parole (texte des délibérations, sommaire) n'est pas gardé. Un orateur
désigné par sa seule fonction (« la Maire », « le Président ») est rattaché au maire ou au président
en fonction ce jour-là (traitement/presidences.toml). Les élus
nommés sont créés s'il le faut (outils/elus.py), propres à la collectivité.

Écrit : section, intervention, et pour les délibérations débattues section_id, debattue.
Relancer ensuite les étapes 4 (synchronisation avec la vidéo) et suivantes.
"""

import logging
import os
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field

import pymupdf

from .. import presidences
from ..flux import Contexte, EtapeIgnoree
from ..outils import db
from ..outils.elus import elu_id as find_elu
from ..outils.textes import cle

log = logging.getLogger(__name__)

CIVILITE = r"(?P<civ>(?i:M\.|Mme|MM\.|Monsieur|Madame))"
# « M. Prénom NOM : texte », « Mme NOM Prénom, Adjointe : texte », « Mme la Maire : texte »
PAROLE = re.compile(rf"^{CIVILITE}\s+(?P<qui>[^:]{{2,90}}?)\s*:\s*(?P<texte>.*)$")
# « Mme la MAIRE – texte », « Monsieur DESLANDES - texte » (Ville de Nantes 2020-2022, Ville de Lille) :
# seulement si c'est la forme du PV (plus fréquente que celle à deux-points)
PAROLE_TIRET = re.compile(rf"^{CIVILITE}\s+(?P<qui>[^:]{{2,90}}?)\s+[–-]\s+(?P<texte>.*)$")
# « Mme la MAIRE donne lecture du dossier no 2, intitulé : » (Ville de Nantes 2020-2022)
DOSSIER = re.compile(r"donne lecture d(?:u|es) dossiers? n[o°]s?\s*(?P<rang>\d{1,3})\b")
# « J-L. MOUDENC » ou « J. CARLES » seuls sur la ligne (Toulouse)
# « F. BRIANÇON : texte » (Ville de Toulouse)
INITIALE_PAROLE = re.compile(r"^(?P<ini>[A-Z][a-zé]?(?:-[A-Z][a-zé]?)?\.)\s+(?P<nom>[A-ZÀ-Ý][A-ZÀ-Ý'’ -]*[A-ZÀ-Ý])\s*:\s*(?P<texte>.*)$")
ORATEUR_SEUL = re.compile(r"^(?P<ini>[A-Z][a-zé]?(?:-[A-Z][a-zé]?)?\.)\s+(?P<nom>[A-ZÀ-Ý][A-ZÀ-Ý'’ -]*[A-ZÀ-Ý])\s*$")
FONCTIONS = re.compile(r"(?i)\b(maire|pr[ée]sidente?|vice-pr[ée]sidente?|adjointe?|conseill[eè]re?|rapporteu[rs]e?|"
                       r"secr[ée]taire|d[ée]l[ée]gu[ée]e?)\b")
SALLE = re.compile(r"(?i)^\(?\s*(applaudissements|brouhaha|rires|hu[ée]es|protestations|exclamations|murmures|"
                   r"interruptions?|vives? r[ée]actions?|suspension de s[ée]ance)\b[^.]{0,80}\.?\)?\.?$")
RANG = re.compile(r"^(?P<rang>\d{1,3})\s*[-–]\s+(?P<titre>[A-ZÀ-ÝŒ0-9\"«' ][^a-z]{8,})$")
# « 03 - Charte de déontologie – … » (Nantes, 2020-2022) : titre en minuscules, reconnu seulement s'il
# est celui d'une délibération de la séance (sinon « 1 - approuve … », ligne du dispositif, passerait).
RANG_LIBRE = re.compile(r"^(?P<rang>\d{1,3})\s*[-–]\s*(?P<titre>[A-ZÀ-ÝŒ\"«'].{8,})$")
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
    autres: list[str] = field(default_factory=list)     # délibérations votées après le même débat

    @property
    def numeros(self) -> list[str]:
        return [self.numero, *self.autres] if self.numero else []

    @property
    def paroles(self) -> int:
        return sum(p.type == "parole" for p in self.prises)


# Ville de Toulouse : « 4.2 » seul sur sa ligne, puis le titre, fermé par « -(Service - - 26-0396) » (le
# numéro parfois coupé : « - 23- » / « 0261) »), le vote des groupes et le résultat. Au sommaire, le numéro
# suit le service sans tiret (« (Jeunesses    26-0396) ») : ce n'est pas un bloc.
BLOC = re.compile(r"^\d{1,2}\.\d{1,2}$")
FIN_BLOC = re.compile(r"-\s+(\d{2})-\s*(\d{4})\)\s*$")
VOEU = re.compile(r"^V(œ|oe)u du Conseil Municipal\b")
RESULTAT_BLOC = re.compile(r"^(Adopt|Rejet|Retir|Pris acte|Prend acte|Le Conseil (Municipal )?(prend|a pris) acte)", re.I)
PRESENCES = re.compile(r"(Présents?|Absents?|Excusés?|Pouvoirs?|Secrétaire de séance)\s*:")
SOMMAIRE = re.compile(r"(\.\s?){5,}|…{3,}|_{5,}")


def _lignes(pdf) -> list[tuple[int, str]]:
    """Lignes du PV (page, texte), sans les en-têtes et pieds de page répétés."""
    doc = pymupdf.open(pdf)
    pages = [[l.replace("\xa0", " ").strip() for l in p.get_text().split("\n")] for p in doc]
    gabarit = lambda l: re.sub(r"\d+", "#", l)  # noqa: E731  « Page 30 », « 177/221 »
    frequence = Counter(g for p in pages for g in {gabarit(l) for l in p if l})
    # Un orateur qui parle sur presque chaque page (le président) n'est pas un en-tête.
    repetees = {g for g, n in frequence.items() if n >= max(3, len(pages) * 0.3)
                and not ORATEUR_SEUL.match(g) and not PAROLE.match(g) and g != "#.#"}   # « 4.2 » : bloc (Toulouse)
    return [(i, l) for i, p in enumerate(pages, 1) for l in p
            if l and gabarit(l) not in repetees and not re.fullmatch(r"[\d\s/]+|Page \d+( sur \d+)?", l)]


def _blocs(lignes: list[tuple[int, str]], numeros: set[str]) -> dict[int, tuple[str, int]]:
    """Blocs de délibération (Ville de Toulouse) : indice de la ligne « 4.2 » (ou « Vœu du Conseil… », les
    vœux n'ont pas de rang) → (numéro, indice de la dernière ligne du bloc, celle du résultat). Le vote
    des groupes et des élus qui ne participent pas peut tenir des dizaines de lignes avant le résultat."""
    def debut(l: str) -> bool:
        return bool(BLOC.match(l) or VOEU.match(l))

    out: dict[int, tuple[str, int]] = {}
    i = 0
    while i < len(lignes):
        if debut(lignes[i][1]):
            texte = lignes[i][1] if VOEU.match(lignes[i][1]) else ""
            for j in range(i + 1, min(i + 20, len(lignes))):
                if debut(lignes[j][1]):
                    break
                texte += " " + lignes[j][1]
                if (m := FIN_BLOC.search(texte)) and (n := f"{m[1]}-{m[2]}") in numeros:
                    fin = j
                    for k in range(j + 1, min(j + 80, len(lignes))):
                        l = lignes[k][1]
                        if debut(l) or PAROLE.match(l) or INITIALE_PAROLE.match(l):
                            break
                        if RESULTAT_BLOC.match(l):
                            fin = k
                            break
                    out[i] = (n, fin)
                    i = fin
                    break
        i += 1
    return out


def _civilite(c: str) -> str:
    return "Mme" if c.lower() in ("mme", "madame") else "M."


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
    if not nom and len(mots) <= 4 and mots[0][:1].isupper() and all(w[:1].isupper() or w.lower() in PARTICULES
                                                                     for w in mots):
        nom, prenom = mots, []               # « M. Chombart de Lauwe : » (Nantes Métropole) : le nom seul
    if not nom or any(w[:1].islower() and w.lower() not in PARTICULES for w in prenom):
        return None                          # « M. le rapporteur a dit » : pas un orateur
    return Prise("parole", m.group("texte"), 0, orateur=f"{m.group('civ')} {qui}",
                 fonction=fonction.strip() or None, nom=" ".join(nom), prenom=" ".join(prenom), civilite=civ)


def lire(pdf, delibs: dict[str, str]) -> list[Point]:
    """Points de l'ordre du jour du PV et leurs prises de parole (delibs : numéro → titre)."""
    numeros = list(delibs)
    complets = sorted(numeros, key=len, reverse=True)
    # Rang dans la séance = derniers chiffres du numéro, quand le numéro est fait ainsi (Ville de Nantes :
    # 2026-10-09-012) ; sinon (Nantes Métropole : 2026-104) le point est reconnu à son titre.
    par_rang = {int(n.rsplit("-", 1)[1]): n for n in numeros if re.fullmatch(r"\d{4}-\d\d-\d\d-\d+", n)}
    titres = [(cle(t or ""), n) for n, t in delibs.items()]

    def par_titre(titre: str) -> str | None:
        k = cle(titre)
        meilleur, score = None, 0
        for kt, n in titres:
            p = len(os.path.commonprefix([k, kt]))
            if p > score:
                meilleur, score = n, p
        return meilleur if score >= min(25, len(k) - 3) else None

    def mots_communs(a: str, b: str) -> int:
        """Mots d'au moins 5 lettres communs aux deux titres (« Charte de déontologie – … » / « Charte locale de déontologie »)."""
        mots = lambda s: {w for w in re.findall(r"\w+", cle(s)) if len(w) >= 5}
        return len(mots(a) & mots(b or ""))

    lignes = _lignes(pdf)
    blocs = _blocs(lignes, set(numeros))
    en_blocs = len(blocs) >= 3
    # Les numéros complets en tête de ligne suffisent-ils (Toulouse, Ville de Lyon) ? Sinon, les rangs (Nantes).
    par_numero = not en_blocs and sum(1 for _, l in lignes if any(l.startswith(n) for n in complets)) >= 2

    # Orateur seul sur sa ligne (Toulouse Métropole) : seulement si c'est la forme du PV ; ailleurs, une
    # telle ligne est un rapporteur en tête de délibération (« M. AFFILE », Nantes Métropole).
    seuls = sum(1 for _, l in lignes if ORATEUR_SEUL.match(l))
    paroles = sum(1 for _, l in lignes if (m := PAROLE.match(l)) and _orateur(m) or INITIALE_PAROLE.match(l))
    orateur_seul = seuls > paroles
    tiret = sum(1 for _, l in lignes if (m := PAROLE_TIRET.match(l)) and _orateur(m)) > paroles

    def parole(l: str) -> Prise | None:
        if (m := PAROLE.match(l)) and (p := _orateur(m)):
            return p
        if tiret and (m := PAROLE_TIRET.match(l)) and (p := _orateur(m)):
            return p
        return None

    points = [Point("Ouverture de la séance", 1)]
    courante: Prise | None = None
    sauter, apres_bloc = -1, False
    for idx, (page, l) in enumerate(lignes):
        if idx <= sauter:
            continue
        if idx in blocs and en_blocs:
            numero, sauter = blocs[idx]
            if apres_bloc and points[-1].numero:        # blocs consécutifs : votés après le même débat
                points[-1].autres.append(numero)
            else:
                points[-1].numero, points[-1].titre = numero, delibs[numero] or numero
            apres_bloc, courante = True, None
            continue
        if apres_bloc:
            points.append(Point("Suite des débats", page))
            apres_bloc = False
        if SOMMAIRE.search(l):      # ligne de sommaire à points de conduite
            continue
        numero = None
        if par_numero:
            # Un numéro seul sur sa ligne est une entrée du sommaire, pas un point de l'ordre du jour.
            numero = next((n for n in complets if l.startswith(n) and not l[len(n):len(n) + 1].isalnum()
                           and len(l[len(n):].strip(" -–:")) >= 8), None)
        elif m := RANG.match(l):
            numero = par_titre(m.group("titre")) or par_rang.get(int(m.group("rang")))
        elif m := RANG_LIBRE.match(l):
            numero = par_titre(m.group("titre"))
            if numero is None and (n := par_rang.get(int(m.group("rang")))) and mots_communs(m.group("titre"), delibs[n]) >= 2:
                numero = n
        elif (m := DOSSIER.search(l)) and (numero := par_rang.get(int(m.group("rang")))):
            points.append(Point(delibs[numero] or numero, page, numero))
            courante = None
            continue
        if numero:
            titre = re.sub(r"^[\s\-–:]+", "", l[len(numero):] if l.startswith(numero) else m.group("titre"))
            points.append(Point(titre.strip() or numero, page, numero))
            courante = None
            continue
        if p := parole(l):
            p.page = page
            points[-1].prises.append(p)
            courante = p
            continue
        if m := INITIALE_PAROLE.match(l):
            ini, nom = m.group("ini"), m.group("nom").strip()
            courante = Prise("parole", m.group("texte"), page, orateur=f"{ini} {nom}", nom=nom, initiale=ini[0])
            points[-1].prises.append(courante)
            continue
        if orateur_seul and (m := ORATEUR_SEUL.match(l)):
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
    for pt in points:   # coupures de fin de ligne, guillemets autour des propos (Nantes Métropole)
        for p in pt.prises:
            p.texte = re.sub(r"(\w)- (\w)", r"\1\2", re.sub(r"\s+", " ", p.texte)).strip()
            if p.type == "parole" and p.texte.startswith("«") and p.texte.endswith("»"):
                p.texte = p.texte[1:-1].strip()
        pt.prises = [p for p in pt.prises if p.texte and not (p.type == "recit" and PRESENCES.match(p.texte))]
    # Un numéro vu deux fois : on garde l'occurrence dont le titre ressemble le plus à celui de la délibération,
    # la dernière à égalité (la première est alors une entrée du sommaire) ; le contenu de l'autre va au point
    # précédent. Le rang seul peut tomber sur une liste numérotée d'une annexe (« 1 - DÉLÉGATAIRES… », Nantes).
    # Plafond : deux titres ressemblants (l'un peut être coupé en fin de ligne) sont à égalité.
    def ressemblance(pt: Point) -> int:
        return min(20, len(os.path.commonprefix([cle(pt.titre), cle(delibs.get(pt.numero) or "")])))

    derniers: dict[str, int] = {}
    for i, pt in enumerate(points):
        if pt.numero and (pt.numero not in derniers or ressemblance(pt) >= ressemblance(points[derniers[pt.numero]])):
            derniers[pt.numero] = i
    for i in range(len(points) - 1, 0, -1):
        if points[i].numero and derniers[points[i].numero] != i:
            points[i - 1].prises += points.pop(i).prises
    for pt in points[1:]:   # suite du titre coupée à la ligne (capitales), avant la première prise de parole
        while (pt.titre == pt.titre.upper() and pt.prises and pt.prises[0].type == "recit"
               and pt.prises[0].texte == pt.prises[0].texte.upper() and "ADOPT" not in pt.prises[0].texte):
            pt.titre = f"{pt.titre} {pt.prises.pop(0).texte.strip(' -–')}".strip()
    # Avant la première prise de parole : couverture, liste des présents, sommaire.
    debut = next((i for i, p in enumerate(points[0].prises) if p.type == "parole"), len(points[0].prises))
    points[0].prises = points[0].prises[debut:]
    if len(points) == 1:
        points[0].titre = "Débats de la séance"      # aucun point de l'ordre du jour reconnu
    elif en_blocs and not points[-1].numero:
        points[-1].titre = "Fin de la séance"
    for pt in points:
        if pt.autres:
            pt.titre = f"{pt.titre} (et {len(pt.autres)} autre{'s' if len(pt.autres) > 1 else ''} délibération" \
                       f"{'s' if len(pt.autres) > 1 else ''})"
    return [pt for pt in points if pt.paroles]


def executer(ctx: Contexte) -> str:
    pdf = ctx.dossier / "pv.pdf"
    if not pdf.exists():
        raise EtapeIgnoree("PV pas encore publié")
    conn = ctx.conn
    seance_id = ctx.seance_id()
    rows = conn.execute("SELECT numero, id, titre FROM deliberation WHERE seance_id = ?", (seance_id,)).fetchall()
    delibs = {r[0]: r[1] for r in rows}
    points = lire(pdf, {r[0]: r[2] for r in rows})
    if not points or sum(pt.paroles for pt in points) < 5:
        raise EtapeIgnoree("PV sans prises de parole repérables (forme non reconnue ou PV succinct)")
    jour = ctx.date.isoformat()
    with conn:
        conn.execute("DELETE FROM section WHERE seance_id = ?", (seance_id,))
        conn.execute("UPDATE deliberation SET section_id = NULL WHERE seance_id = ?", (seance_id,))
        elus: dict[tuple, int | None] = {}
        titulaire = presidences.president_id(conn, ctx.collectivite.slug, jour)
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
                elif p.type == "parole" and p.fonction in presidences.FONCTIONS:
                    elu = titulaire
                db.insert(conn, "intervention", {
                    "section_id": section_id, "ordre": ordre, "type": p.type, "orateur": p.orateur,
                    "fonction": p.fonction, "elu_id": elu, "texte": p.texte, "page_pv": p.page})
            for numero in pt.numeros:
                if numero in delibs and pt.paroles > meilleur.get(numero, (0, 0))[0]:
                    meilleur[numero] = (pt.paroles, section_id)
        for numero, (paroles, section_id) in meilleur.items():
            conn.execute("UPDATE deliberation SET section_id = ?, debattue = ? WHERE id = ?",
                         (section_id, int(paroles > 1), delibs[numero]))
    n_paroles = sum(pt.paroles for pt in points)
    return (f"{len(points)} points, {n_paroles} prises de parole, {len(meilleur)} délibérations rattachées, "
            f"{sum(1 for v in elus.values() if v)} orateurs reconnus")
