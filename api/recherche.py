"""Recherche transversale : délibérations, débats (PV) et texte des vidéos (moteur de la page d'accueil).

Le texte des vidéos n'est cherché que dans les séances sans procès-verbal (« transcriptions ») : pour
les autres, les débats du PV, placés dans la vidéo, le remplacent.

Lecture de la saisie et paliers de classement : voir moteur.py. Débats et transcriptions sont
groupés : un résultat par point de l'ordre du jour (son meilleur passage), avec le nombre de
passages trouvés ; `section` (débats) ou `video`, `de_ms`, `a_ms` (transcriptions) les donnent tous. Filtres : période (`depuis`, `jusqua`), élu (`elu` : ses
prises de parole seulement, les seules sources qui nomment l'orateur) ; tri par pertinence ou
par date."""

import sqlite3

from fastapi import APIRouter, Depends, Query

from . import moteur
from .base import collectivite, connexion, rows

router = APIRouter(prefix="/api/recherche", tags=["recherche"])

TYPES = ("deliberations", "debats", "transcriptions")
SANS_PV = "NOT EXISTS (SELECT 1 FROM section WHERE seance_id = v.seance_id)"
MARQUES = "'<mark>', '</mark>', ' … '"


@router.get("")
def recherche(q: str = Query(..., min_length=2), limite: int = Query(20, le=100), decalage: int = Query(0, ge=0),
              type: str | None = Query(None, pattern="^(deliberations|debats|transcriptions)$"),
              elu: int | None = None, depuis: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
              jusqua: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
              tri: str = Query("pertinence", pattern="^(pertinence|date)$"), section: int | None = None,
              video: int | None = None, de_ms: int | None = Query(None, ge=0), a_ms: int | None = Query(None, ge=0),
              cid: int = Depends(collectivite), conn: sqlite3.Connection = Depends(connexion)) -> dict:
    """Les trois sources (ou une seule avec `type`), et le nombre total de résultats de chacune."""
    return chercher(conn, q, type=type, limite=limite, decalage=decalage, elu=elu, depuis=depuis, jusqua=jusqua,
                    tri=tri, section=section, video=video, de_ms=de_ms, a_ms=a_ms, collectivite_id=cid)


def chercher(conn: sqlite3.Connection, q: str, type: str | None = None, limite: int = 20, decalage: int = 0,
             elu: int | None = None, depuis: str | None = None, jusqua: str | None = None,
             tri: str = "pertinence", section: int | None = None, video: int | None = None,
             de_ms: int | None = None, a_ms: int | None = None, collectivite_id: int | None = 1) -> dict:
    types = (type,) if type else TYPES
    out = {t: [] for t in types} | {"totaux": {t: 0 for t in types}}
    r = moteur.requete(q, conn)
    if r is None:
        return out
    periode = Periode(depuis, jusqua, collectivite_id)
    for t in types:
        if elu is not None and t != "debats":
            continue          # seuls les débats du PV nomment l'orateur
        out[t], out["totaux"][t] = SOURCES[t](conn, r, periode, tri, limite, decalage, elu=elu, section=section,
                                              video=video, de_ms=de_ms, a_ms=a_ms)
    return out


class Periode:
    """Filtre sur la séance : sa date (colonne SQL donnée) et sa collectivité (None : toutes)."""

    def __init__(self, depuis: str | None, jusqua: str | None, collectivite_id: int | None = None):
        self.bornes = [(">=", depuis), ("<=", jusqua)]
        self.collectivite_id = collectivite_id

    def sql(self, colonne: str) -> tuple[str, list]:
        conds = [(f"{colonne} {op} ?", v) for op, v in self.bornes if v]
        if self.collectivite_id is not None:
            conds.append((f"{colonne.split('.')[0]}.collectivite_id = ?", self.collectivite_id))
        return "".join(f" AND {c}" for c, _ in conds), [v for _, v in conds]


def _ordre(paliers: list[str], bm25: str, date: str, tri: str) -> str:
    """Pertinence : paliers, BM25, puis la plus récente. Date : la plus récente, puis la pertinence."""
    criteres = [*paliers, bm25]
    return ", ".join([f"{date} DESC", *criteres] if tri == "date" else [*criteres, f"{date} DESC"])


def deliberations(conn, r, periode, tri, limite, decalage, **_):
    filtre, params = periode.sql("s.date")
    base = f"""FROM recherche_deliberation f JOIN deliberation d ON d.id = f.rowid JOIN seance s ON s.id = d.seance_id
               WHERE recherche_deliberation MATCH ?{filtre}"""
    total = conn.execute(f"SELECT count(*) {base}", [r.match, *params]).fetchone()[0]
    paliers, p_params = moteur.paliers("recherche_deliberation", r, titre="titre")
    # Poids BM25 des colonnes : numéro, titre, commission, texte.
    ordre = _ordre(paliers, "bm25(recherche_deliberation, 5, 10, 2, 1)", "s.date", tri)
    res = rows(conn.execute(f"""
        SELECT d.numero, d.titre, d.statut, s.id AS seance_id, s.date, t.libelle AS thematique_libelle,
               snippet(recherche_deliberation, 3, {MARQUES}, 24) AS extrait
        {base.replace("WHERE", '''LEFT JOIN deliberation_thematique dt ON dt.deliberation_id = d.id AND dt.principale = 1
            LEFT JOIN thematique t ON t.id = dt.thematique_id WHERE''', 1)}
        ORDER BY {ordre} LIMIT ? OFFSET ?""", [r.match, *params, *p_params, limite, decalage]))
    return res, total


def debats(conn, r, periode, tri, limite, decalage, elu=None, section=None, **_):
    filtre, params = periode.sql("se.date")
    if elu is not None:
        filtre += " AND i.elu_id = ?"
        params.append(elu)
    if section is not None:
        filtre += " AND i.section_id = ?"
        params.append(section)
    paliers, p_params = moteur.paliers("recherche_intervention", r, rowid="m.id")
    palier = " + ".join(p.removesuffix(" DESC") for p in paliers) or "0"
    # Un débat = un point de l'ordre du jour ; son meilleur passage : palier, prise de parole
    # plutôt que didascalie, BM25.
    trouves = f"""
        WITH m AS (SELECT rowid AS id, bm25(recherche_intervention) AS score FROM recherche_intervention
                   WHERE recherche_intervention MATCH ?),
        p AS (SELECT m.id, m.score, {palier} AS palier, i.section_id, se.date, i.ordre,
                     row_number() OVER (PARTITION BY i.section_id
                                        ORDER BY {palier} DESC, (i.type = 'parole') DESC, m.score) AS rang,
                     count(*) OVER (PARTITION BY i.section_id) AS passages
              FROM m JOIN intervention i ON i.id = m.id JOIN section sec ON sec.id = i.section_id
              JOIN seance se ON se.id = sec.seance_id WHERE 1 = 1{filtre})"""
    args = [r.match, *p_params, *p_params, *params]
    if section is not None:   # tous les passages d'un débat, dans l'ordre de la séance
        choix, ordre = "", "ordre"
    else:
        choix, ordre = "WHERE rang = 1", _ordre(["palier DESC"], "score", "date", tri)
    ids = conn.execute(f"{trouves} SELECT id, passages FROM p {choix} ORDER BY {ordre} LIMIT ? OFFSET ?",
                       [*args, limite, decalage]).fetchall()
    total = conn.execute(f"{trouves} SELECT count(*) FROM p {choix}", args).fetchone()[0]
    if not ids:
        return [], total
    passages = {i: n for i, n in ids}
    detail = {x["id"]: x for x in rows(conn.execute(f"""
        SELECT i.id, i.orateur, e.prenom || ' ' || e.nom AS elu, i.elu_id, sec.id AS section_id, sec.seance_id,
               se.date, sec.titre AS section, i.page_pv, iv.video_id, iv.debut_ms,
               snippet(recherche_intervention, 0, {MARQUES}, 30) AS extrait
        FROM recherche_intervention f JOIN intervention i ON i.id = f.rowid
        JOIN section sec ON sec.id = i.section_id JOIN seance se ON se.id = sec.seance_id
        LEFT JOIN elu e ON e.id = i.elu_id LEFT JOIN intervention_video iv ON iv.intervention_id = i.id
        WHERE recherche_intervention MATCH ? AND f.rowid IN ({",".join("?" * len(ids))})""",
                                                 [r.match, *passages]))}
    return [detail[i] | {"passages": passages[i]} for i in passages if i in detail], total


COUPURE_MS = 10 * 60_000   # transcriptions : au-delà, deux occurrences font deux passages


def transcriptions(conn, r, periode, tri, limite, decalage, video=None, de_ms=None, a_ms=None, **_):
    """Groupées comme les débats : un résultat par point de l'ordre du jour (entre deux repères
    « dossier » de la vidéo, étape 4), coupé en plusieurs passages après COUPURE_MS sans
    occurrence. `video`, `de_ms`, `a_ms` donnent toutes les occurrences d'un passage."""
    filtre, params = periode.sql("se.date")
    if video is not None:
        filtre += " AND st.video_id = ? AND st.debut_ms BETWEEN ? AND ?"
        params += [video, de_ms or 0, a_ms if a_ms is not None else 1 << 62]
    paliers, p_params = moteur.paliers("recherche_sous_titre", r, rowid="m.id")
    palier = " + ".join(p.removesuffix(" DESC") for p in paliers) or "0"
    trouves = f"""
        WITH m AS (SELECT rowid AS id, bm25(recherche_sous_titre) AS score FROM recherche_sous_titre
                   WHERE recherche_sous_titre MATCH ?),
        h AS (SELECT m.id, m.score, {palier} AS palier, st.video_id, st.debut_ms, se.date,
                     (SELECT max(rp.instant_ms) FROM repere rp WHERE rp.video_id = st.video_id
                      AND rp.type = 'dossier' AND rp.instant_ms <= st.debut_ms) AS repere
              FROM m JOIN sous_titre st ON st.id = m.id JOIN video v ON v.id = st.video_id
              JOIN seance se ON se.id = v.seance_id WHERE {SANS_PV}{filtre}),
        c AS (SELECT h.*, CASE WHEN debut_ms - lag(debut_ms) OVER (PARTITION BY video_id, repere ORDER BY debut_ms)
                               <= {COUPURE_MS} THEN 0 ELSE 1 END AS coupure FROM h),
        g AS (SELECT c.*, sum(coupure) OVER (PARTITION BY video_id, repere ORDER BY debut_ms
                                             ROWS UNBOUNDED PRECEDING) AS groupe FROM c),
        p AS (SELECT g.*, row_number() OVER (PARTITION BY video_id, repere, groupe ORDER BY palier DESC, score) AS rang,
                     count(*) OVER (PARTITION BY video_id, repere, groupe) AS passages,
                     min(debut_ms) OVER (PARTITION BY video_id, repere, groupe) AS de_ms,
                     max(debut_ms) OVER (PARTITION BY video_id, repere, groupe) AS a_ms
              FROM g)"""
    args = [r.match, *p_params, *params]
    if video is not None:     # toutes les occurrences d'un passage, dans l'ordre de la vidéo
        choix, ordre = "", "debut_ms"
    else:
        choix, ordre = "WHERE rang = 1", _ordre(["palier DESC"], "score", "date", tri) + ", debut_ms"
    trouve = conn.execute(f"{trouves} SELECT id, passages, de_ms, a_ms, repere FROM p {choix} "
                          f"ORDER BY {ordre} LIMIT ? OFFSET ?", [*args, limite, decalage]).fetchall()
    total = conn.execute(f"{trouves} SELECT count(*) FROM p {choix}", args).fetchone()[0]
    if not trouve:
        return [], total
    detail = {x["id"]: x for x in rows(conn.execute(f"""
        SELECT st.id, st.video_id, st.debut_ms, v.seance_id, v.partie, se.date,
               snippet(recherche_sous_titre, 0, {MARQUES}, 20) AS extrait
        FROM recherche_sous_titre f JOIN sous_titre st ON st.id = f.rowid JOIN video v ON v.id = st.video_id
        JOIN seance se ON se.id = v.seance_id
        WHERE recherche_sous_titre MATCH ? AND f.rowid IN ({",".join("?" * len(trouve))})""",
                                                 [r.match, *(t[0] for t in trouve)]))}
    out = []
    for id_, passages, de, a, repere in trouve:
        if id_ not in detail:
            continue
        x = detail[id_] | {"passages": passages, "de_ms": de, "a_ms": a, "deliberation_numero": None,
                           "deliberation_titre": None}
        if repere is not None:    # le point de l'ordre du jour, d'après le repère de la vidéo
            d = conn.execute("""SELECT d.numero, d.titre FROM repere rp JOIN deliberation d ON d.id = rp.deliberation_id
                                WHERE rp.video_id = ? AND rp.instant_ms = ? AND rp.type = 'dossier'
                                ORDER BY d.numero LIMIT 1""", (x["video_id"], repere)).fetchone()
            if d:
                x["deliberation_numero"], x["deliberation_titre"] = d
        out.append(x)
    return out, total


SOURCES = {"deliberations": deliberations, "debats": debats, "transcriptions": transcriptions}
