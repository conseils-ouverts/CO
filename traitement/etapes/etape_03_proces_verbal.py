"""Étape 3 — Procès-verbal : débats, votes et présences, d'après le PV de la séance.

Entrées : pv.pdf (étape 1), délibérations en base (étape 2), tesseract pour l'OCR.
Sorties : élus, groupes, presence, section, intervention, scrutin, scrutin_groupe, vote,
rectification_vote, et pour chaque délibération : commission, délégation, direction,
rapporteur, résultat, statut, débat. Cache de l'OCR : pv.ocr.json.

Niveau 3. N'écrase rien de ce qu'ont produit les niveaux 1 et 2 : les champs déjà renseignés
d'une délibération (commission, rapporteur…) sont gardés, les présences issues de la liste
d'appel des délibérations sont complétées (groupe, pouvoir), les élus déjà connus reçoivent
leur prénom. Seul ce qui vient du PV (sections, prises de parole, scrutins, votes,
rectifications) est recréé quand l'étape est relancée ; relancer alors les étapes 4 et
suivantes. Ignorée tant que le PV n'est pas publié (plusieurs mois après la séance), et une
fois son PDF supprimé par l'étape 11 : ce qui en a été tiré est alors gardé tel quel ; --force
le retélécharge pour le relire.
"""

import logging
import re

from ..flux import Contexte, EtapeIgnoree
from ..groupes import correspondances
from ..outils import db, documents
from ..outils.elus import completer_groupes, elu_id as find_elu, groupe_id as find_groupe
from ..outils.ocr import Ocr
from ..outils.textes import cle
from ..sources import agora
from ..sources.pv.lecture import ProcesVerbal, parse_pv

TITRE = "Procès-verbal (débats, votes, présences)"
NIVEAU = 3
log = logging.getLogger(__name__)

STATUTS = {"adopt": "adoptee", "unanim": "adoptee", "rejet": "rejetee", "retir": "retiree"}


def _statut(resultat: str | None) -> str | None:
    if resultat:
        low = resultat.lower()
        for prefix, statut in STATUTS.items():
            if low.startswith(prefix):
                return statut
    return None


def executer(ctx: Contexte) -> str:
    pdf = documents.obtenir(ctx, "pv.pdf")
    if pdf is None:
        if documents.supprime(ctx.dossier, "pv.pdf"):
            raise EtapeIgnoree("PV déjà lu, PDF supprimé après traitement (--force pour le relire)")
        raise EtapeIgnoree("PV pas encore publié")
    if not ctx.collectivite.historique:
        from . import pv_generique
        return pv_generique.executer(ctx)
    seance_id = ctx.seance_id()
    # Élus de la liste d'appel des délibérations (niveau 2), si le PV n'en a pas.
    appel = [tuple(r) for r in ctx.conn.execute("""
        SELECT e.civilite, COALESCE(NULLIF(substr(e.prenom, 1, 1), ''), e.initiale), e.nom, e.prenom
        FROM presence p JOIN elu e ON e.id = p.elu_id WHERE p.seance_id = ?""", (seance_id,))]
    pv = parse_pv(pdf, Ocr(ctx.settings.tesseract, ctx.dossier / "pv.ocr.json"), appel)
    html = ctx.dossier / "agora.html"     # absente si Agora n'a pas servi la liste des délibérations
    page = agora.parse_seance_page(html.read_text() if html.exists() else "<section></section>",
                                   agora.seance_url(ctx.instance, ctx.date))
    conn = ctx.conn
    with conn:
        # Contenus propres au PV, recréés (les présences et les champs des délibérations,
        # partagés avec le niveau 2, sont complétés sans être effacés).
        for table in ("section", "scrutin", "rectification_vote"):
            conn.execute(f"DELETE FROM {table} WHERE seance_id = ?", (seance_id,))
        delib_ids = dict(conn.execute("SELECT numero, id FROM deliberation WHERE seance_id = ?", (seance_id,)))
        groupes = _write(conn, seance_id, ctx.date, pv, delib_ids, page)
        completer_groupes(conn, ctx.date)
        # Noms de groupe propres à cette séance : rattachés au référentiel (python -m traitement.groupes).
        correspondances(conn, groupes=groupes)
    n_votes = sum(len(s.votes) for s in pv.scrutins)
    return (f"{len(pv.debats.sections)} sections, {sum(len(s.interventions) for s in pv.debats.sections)} "
            f"prises de parole, {len(pv.scrutins)} scrutins, {n_votes} votes nominatifs")


def _write(conn, seance_id: int, day, pv: ProcesVerbal, delib_ids: dict[str, int],
           page: agora.SeancePage) -> list[int]:
    """Écrit le contenu du PV ; renvoie les groupes (table groupe) cités."""
    elu_ids = {}
    for p in pv.roster.people:
        elu_ids[id(p)] = find_elu(conn, p.nom, p.prenom, initiale=p.initiale, civilite=p.civilite,
                                  jour=day.isoformat())
    table_groups = {cle(g.groupe): g.groupe for s in pv.scrutins for g in s.groupes}
    groupe_ids: dict[str, int] = {}

    def groupe_id(nom: str | None) -> int | None:
        if not nom:
            return None
        nom = table_groups.get(cle(nom), nom)
        if nom not in groupe_ids:
            groupe_ids[nom] = find_groupe(conn, nom)
        return groupe_ids[nom]

    def elu(person) -> int | None:
        return elu_ids.get(id(person)) if person is not None else None

    deb = pv.debats
    conn.execute("UPDATE seance SET debut = ?, fin = ? WHERE id = ?", (
        f"{day.isoformat()}T{deb.debut:%H:%M}" if deb.debut else None,
        f"{day.isoformat()}T{deb.fin:%H:%M}" if deb.fin else None, seance_id))

    for a in deb.appel:
        if a.elu is not None:
            conn.execute("""
                INSERT INTO presence (seance_id, elu_id, statut, mandataire_id, groupe_id, source)
                VALUES (?, ?, ?, ?, ?, 'pv')
                ON CONFLICT (seance_id, elu_id) DO UPDATE SET
                    mandataire_id = COALESCE(presence.mandataire_id, excluded.mandataire_id),
                    groupe_id = COALESCE(excluded.groupe_id, presence.groupe_id)""", (
                seance_id, elu(a.elu), a.statut, elu(a.elu_mandataire), groupe_id(pv.groupes.get(id(a.elu)))))

    # Les vœux n'ont pas de numéro dans le PV : on les rapproche, dans l'ordre, des
    # délibérations d'Agora intitulées « Vœu … ».
    voeux = [d.numero for d in page.deliberations if cle(d.titre).startswith("voeu")]
    voeu_sections = iter(voeux)

    # Statuts recalculés à chaque passage (résultat du PV, sinon vote final hors amendements) : sans
    # cette remise à zéro, un statut faux posé par un passage précédent resterait figé (COALESCE).
    # « Retirée » vient d'Agora (étape 2) et reste.
    conn.execute("UPDATE deliberation SET statut = NULL WHERE seance_id = ? AND statut IS NOT 'retiree'", (seance_id,))

    ordre = 0
    for n, s in enumerate(deb.sections, 1):
        section_id = db.insert(conn, "section", {"seance_id": seance_id, "ordre": n, "titre": s.titre,
                                                 "partie": s.partie, "page_pv": s.page})
        for i in s.interventions:
            ordre += 1
            db.insert(conn, "intervention", {
                "section_id": section_id, "ordre": ordre, "type": i.type, "orateur": i.orateur,
                "fonction": i.fonction, "elu_id": elu(i.elu), "texte": i.texte, "page_pv": i.page})
        debattue = int(any(i.type == "parole" and not (i.fonction or "").startswith("Président")
                           for i in s.interventions))
        numeros = [d.numero for d in s.dossiers]
        if not numeros and cle(s.titre).startswith("voeu"):
            numeros = [v] if (v := next(voeu_sections, None)) else []
        for num in numeros:
            if num not in delib_ids:
                log.warning("Dossier %s du PV absent de la page Agora", num)
                continue
            dossier = next((d for d in s.dossiers if d.numero == num), None)
            resultat = s.resultats.get(num)
            conn.execute("""
                UPDATE deliberation SET section_id = ?, commission = COALESCE(commission, ?),
                    delegation = COALESCE(delegation, ?), direction = COALESCE(direction, ?),
                    rapporteur = COALESCE(rapporteur, ?), rapporteur_elu_id = COALESCE(rapporteur_elu_id, ?),
                    debattue = ?, resultat = ?, statut = COALESCE(?, statut)
                WHERE id = ?""", (
                section_id, dossier and dossier.commission, dossier and dossier.delegation,
                dossier and dossier.direction, s.rapporteur, elu(s.rapporteur_elu), debattue,
                resultat, _statut(resultat), delib_ids[num]))

    for n, s in enumerate(pv.scrutins, 1):
        numero = s.numero
        if numero is None and (m := re.search(r"vœu n°\s*(\d+)", s.objet)):
            k = int(m.group(1)) - 1
            numero = voeux[k] if k < len(voeux) else None
        delib_id = delib_ids.get(numero) if numero else None
        t = s.totaux
        scrutin_id = db.insert(conn, "scrutin", {
            "seance_id": seance_id, "deliberation_id": delib_id, "ordre": n, "objet": s.objet,
            "horodatage": s.horodatage.isoformat() if s.horodatage else None,
            "resultat": s.resultat, "mode": s.mode, "majorite": s.majorite, "votants": s.votants,
            "voix_exprimees": s.voix_exprimees, "pour": t.get("pour"), "contre": t.get("contre"),
            "abstention": t.get("abstention"), "ne_prend_pas_part": t.get("ne_prend_pas_part"),
            "non_votant": t.get("non_votant"), "page_pv": pv.pages_imprimees.get(s.page),
        })
        if delib_id and s.resultat and not s.amendement:
            conn.execute("UPDATE deliberation SET statut = COALESCE(statut, ?) WHERE id = ?",
                         (_statut(s.resultat), delib_id))
        for g in s.groupes:
            conn.execute("INSERT INTO scrutin_groupe VALUES (?, ?, ?, ?, ?, ?, ?)", (
                scrutin_id, groupe_id(g.groupe), g.position, g.pour, g.contre, g.abstention,
                g.ne_prend_pas_part))
        for v in s.votes:
            if v.elu is not None:
                conn.execute("INSERT OR IGNORE INTO vote VALUES (?, ?, ?, ?, ?, ?, ?)", (
                    scrutin_id, elu(v.elu), groupe_id(v.groupe), v.position, v.voix,
                    elu(v.elu_mandataire), v.source))

    for r in pv.rectifications:
        db.insert(conn, "rectification_vote", {
            "seance_id": seance_id, "deliberation_id": delib_ids.get(r.numero),
            "elu_id": elu(r.elu), "position": r.position, "texte": r.texte})
    return list(groupe_ids.values())
