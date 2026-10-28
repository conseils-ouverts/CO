"""Lecture complète d'un PV : repérage des parties, découpage, identification des élus."""

import logging
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from ...outils.ocr import Ocr
from ...outils.pdf import horizontal_lines, open_pdf, rotated_lines
from . import debats, votes
from .noms import Person, Roster

log = logging.getLogger(__name__)


@dataclass
class ProcesVerbal:
    debats: debats.Debats
    scrutins: list[votes.Scrutin]
    rectifications: list[votes.Rectification]
    roster: Roster
    groupes: dict[int, str]        # id(Person) → groupe de l'élu d'après ses votes
    pages_imprimees: dict[int, int]


def _find_parts(doc) -> tuple[int, int, int | None, int | None]:
    """(début des débats, début de l'annexe des votes, page des rectifications, fin de l'annexe)."""
    body_start = None
    # Dès la première page : un PV court (21/11/2022) commence les débats sous le sommaire.
    for i in range(doc.page_count):
        if any(l.bold and l.x0 > 120 and l.text.strip().startswith("Présidence de")
               for l in horizontal_lines(doc[i])):
            body_start = i
            break
    if body_start is None:
        raise ValueError("Début des débats introuvable (« Présidence de … »)")
    annex_start = rectif = annex_end = None
    for i in range(body_start + 1, doc.page_count):
        text = doc[i].get_text()
        # « Résultats des votes » manque au texte de certains PV (2022) : l'en-tête des tableaux suffit.
        if annex_start is None and "Annexe 1" in text and ("Résultats des votes" in text
                                                           or re.search(r"Résultat\s+Pour\s|Annexe 1 \((\d+/\d+|pages)", text)):
            annex_start = i
        elif annex_start is not None:
            if "demandes de rectification" in text:
                rectif = i
            if "Annexe 2" in text or rectif is not None:
                annex_end = i if rectif is None else i + 1
                break
    if annex_start is None:
        # PV de 2020 (séances à distance, vote à main levée ou par appel) : pas de vote
        # électronique, donc pas d'annexe ; les résultats restent dans le texte des débats.
        log.warning("Annexe « Résultats des votes » introuvable : débats seuls, sans scrutin électronique")
        return body_start, doc.page_count, None, doc.page_count
    return body_start, annex_start, rectif, annex_end


def parse_pv(path: Path, ocr: Ocr, appel_connu: list[tuple] = ()) -> ProcesVerbal:
    """`appel_connu` : élus présents d'après une autre source, (civilité, initiale, nom, prénom),
    ajoutés à ceux de la liste d'appel du PV, qui peut manquer ou être incomplète (séance
    d'installation : liste sans intitulé « Présents : »)."""
    doc = open_pdf(path)
    body_start, annex_start, rectif_page, annex_end = _find_parts(doc)
    annex_end = annex_end or doc.page_count
    log.info("PV : débats p. %d-%d, annexe des votes p. %d-%d (index PDF + 1)",
             body_start + 1, annex_start, annex_start + 1, annex_end)

    deb = debats.parse(doc, body_start, annex_start)

    annex_pages = [i for i in range(annex_start, annex_end) if i != rectif_page]
    if votes.is_results_format(doc, annex_pages):
        # Juin 2020 - mars 2021 : décomptes par groupe seulement, un tableau par dossier.
        numeros = Counter(d.numero[:4] for s in deb.sections for d in s.dossiers)
        titres = {d.numero: re.sub(r"^N°\s*\d{4}-\d{4}\s*-\s*", "", d.texte) for s in deb.sections for d in s.dossiers}
        scrutins = votes.parse_results_tables(path, annex_start, annex_end, numeros.most_common(1)[0][0]
                                              if numeros else "", titres)
    else:
        rotated = {i for i in annex_pages if len(rotated_lines(doc[i])) > 20}
        tables = votes.parse_group_tables(doc, [i for i in annex_pages if i not in rotated])
        nominative = votes.parse_nominative(doc, sorted(rotated))
        scrutins = votes.merge(tables, nominative)
    groupes = sorted({g.groupe for s in scrutins for g in s.groupes})
    unreadable = votes.resolve_ocr(doc, scrutins, ocr, groupes)
    rectifications = votes.parse_rectifications(doc[rectif_page]) if rectif_page is not None else []

    roster, elu_groupes = _identify(deb, scrutins, rectifications, appel_connu)
    n_votes = sum(len(s.votes) for s in scrutins)
    unmatched = sum(1 for s in scrutins for v in s.votes if v.elu is None)
    log.info("PV : %d sections, %d prises de parole, %d scrutins, %d votes nominatifs "
             "(%d non attribués dont %d illisibles), %d rectifications, %d élus",
             len(deb.sections), sum(len(s.interventions) for s in deb.sections), len(scrutins),
             n_votes, unmatched, unreadable, len(rectifications), len(roster.people))
    for s in scrutins:
        if s.votes and (problems := votes.check_counts(s)):
            log.warning("Écarts avec le tableau par groupe pour « %s » : %s", s.objet[:60], "; ".join(problems))

    printed = {}    # numéros de page imprimés des pages de l'annexe (pour citer les scrutins)
    for i in range(annex_start, annex_end):
        for l in horizontal_lines(doc[i])[:3]:
            if l.size < 8.5 and l.text.strip().isdigit():
                printed[i] = int(l.text.strip())
                break
    return ProcesVerbal(deb, scrutins, rectifications, roster, elu_groupes, printed)


def _speaker(roster: Roster, label: str, president: str | None = None) -> Person | None:
    """« M. le Vice-Président F. Bagnon » → élu. `president` : nom du président de séance."""
    m = debats.SPEAKER.match(label.rstrip(" .:") + " :")
    if not m:
        return None
    nom, fonction = m.group("nom"), debats.fonction(m) or ""
    if not nom:
        return roster.match_prenom_nom(president) if president and fonction.startswith("Président") else None
    initiale = None
    if im := debats.INITIALE.match(nom):
        initiale, nom = im.group("init"), im.group("nom")
    civilite = m.group("civ") if m.group("civ") in ("M.", "Mme") else None
    return roster.match_nom(nom, initiale=initiale, civilite=civilite)


def _identify(deb: debats.Debats, scrutins: list[votes.Scrutin], rectifications: list[votes.Rectification],
              appel_connu: list[tuple] = ()) -> tuple[Roster, dict[int, str]]:
    roster = Roster()
    for civilite, initiale, nom, prenom in appel_connu:
        person = roster.add(civilite, initiale, nom)
        if prenom:
            person.add_prenom(prenom, 1)
    for a in deb.appel:
        a.elu = roster.by_entry(a.entree)
    for a in deb.appel:
        if a.mandataire:
            a.elu_mandataire = roster.by_entry(a.mandataire)

    # Votes lus dans la couche texte d'abord (orthographe sûre des prénoms), puis l'OCR.
    all_votes = [v for s in scrutins for v in s.votes]
    for source, weight in (("texte", 3), ("ocr", 1)):
        for v in all_votes:
            if v.source != source or not v.nom:
                continue
            found = roster.match_nom_prenom(v.nom) if source == "texte" else roster.match_fuzzy(v.nom)
            if found:
                v.elu = found[0]
                found[0].add_prenom(found[1], weight)
            elif source == "texte":
                tokens = v.nom.split()
                v.elu = roster.add(None, tokens[-1][0], " ".join(tokens[:-1]))
                v.elu.add_prenom(tokens[-1], weight)
                log.warning("Élu absent de la liste d'appel : %s", v.nom)
            else:
                log.warning("Vote lu par OCR non attribué : %r", v.nom)
    for v in all_votes:
        if v.mandataire:
            found = roster.match_nom_prenom(v.mandataire) or roster.match_fuzzy(v.mandataire)
            v.elu_mandataire = found[0] if found else None

    # Groupe de chaque élu : le plus fréquent dans ses votes.
    counts: dict[int, Counter] = {}
    for v in all_votes:
        if v.elu and v.groupe:
            counts.setdefault(id(v.elu), Counter())[v.groupe] += 1
    groupes = {k: c.most_common(1)[0][0] for k, c in counts.items()}

    for s in deb.sections:
        for i in s.interventions:
            if i.type == "parole" and i.orateur:
                i.elu = _speaker(roster, i.orateur, i.president)
        if s.rapporteur:
            s.rapporteur_elu = _speaker(roster, s.rapporteur)
    for r in rectifications:
        # « Mme Véronique DUBOIS BERTRAND » ; avant 2022, « Mme Fatiha Benahmed » (nom non distingué).
        r.elu = (roster.match_nom(r.nom, initiale=r.prenom[:1] or None, prenom=r.prenom) if r.nom
                 else roster.match_prenom_nom(r.prenom))
    return roster, groupes
