"""Identification des élus en base, d'une séance et d'une source à l'autre.

La liste d'appel des délibérations (niveau 2) ne donne que l'initiale du prénom
(« Mme L. Arthaud »), et avant 2024 le nom seul (« Mme Arthaud ») ; le PV (niveau 3) donne le
prénom complet. Un même élu doit garder la même fiche : on complète le prénom d'une fiche
existante plutôt que d'en créer une autre. Deux sources aident à départager :
- les autres noms d'un élu (nom d'usage qui change, orthographe), table elu_variante, remplie
  depuis le référentiel des groupes (python -m traitement.groupes) ;
- la date de la séance : entre homonymes, l'élu membre d'un groupe ce jour-là (appartenance).
"""

import sqlite3

from .collectivites import courante
from .textes import cle


def elu_id(conn: sqlite3.Connection, nom: str, prenom: str = "", initiale: str | None = None,
           civilite: str | None = None, jour: str | None = None, creer: bool = True) -> int | None:
    """Fiche de l'élu ainsi nommé, créée s'il le faut (sinon None avec creer=False).
    `jour` (AAAA-MM-JJ) : date de la séance."""
    initiale = (initiale or prenom[:1] or None)
    rows = conn.execute("""
        SELECT id, nom, prenom, initiale, civilite, 0 AS variante FROM elu WHERE collectivite_id = :c
        UNION ALL
        SELECT e.id, v.nom, CASE WHEN v.prenom != '' THEN v.prenom ELSE e.prenom END, e.initiale, e.civilite, 1
        FROM elu_variante v JOIN elu e ON e.id = v.elu_id WHERE e.collectivite_id = :c
        ORDER BY variante""", {"c": courante()}).fetchall()
    same_name = []          # une ligne par fiche : son nom, sinon la variante qui correspond
    for r in rows:
        if cle(r["nom"]) == cle(nom) and all(r["id"] != x["id"] for x in same_name):
            same_name.append(r)

    def compatible(r) -> bool:
        if prenom and r["prenom"]:
            # « Patrick Jean » (groupes.json) et « Patrick » (PV) : même premier prénom, même élu.
            return cle(r["prenom"]) == cle(prenom) or cle(r["prenom"]).split()[0] == cle(prenom).split()[0]
        known = (r["prenom"][:1] or r["initiale"] or "")
        return not initiale or not known or cle(known) == cle(initiale)

    candidates = [r for r in same_name if compatible(r)]
    if len(candidates) > 1 and jour:
        actifs = membres(conn, jour)
        candidates = [r for r in candidates if r["id"] in actifs] or candidates
    if len(candidates) > 1 and civilite:
        candidates = [r for r in candidates if r["civilite"] in (civilite, None)] or candidates
    if len(candidates) > 1 and prenom:
        candidates = [r for r in candidates if cle(r["prenom"]) == cle(prenom)] or candidates
    if len(candidates) > 1 and not prenom:
        # Initiale seule (liste d'appel) : la fiche au prénom complet plutôt qu'une nouvelle.
        candidates = [r for r in candidates if r["prenom"]] or candidates
    if len(candidates) == 1:
        r = candidates[0]
        updates = {k: v for k, v in (("prenom", prenom), ("initiale", initiale), ("civilite", civilite))
                   if v and not r[k] and not (k == "prenom" and r["variante"])}
        if updates:
            conn.execute(f"UPDATE elu SET {', '.join(f'{k} = ?' for k in updates)} WHERE id = ?",
                         (*updates.values(), r["id"]))
        return r["id"]
    # Plusieurs fiches possibles et aucune ne se détache : une fiche au même nom et au même
    # prénom (souvent vide) existe peut-être déjà, la créer à nouveau violerait l'unicité.
    if (meme := next((r for r in candidates if r["nom"] == nom and (r["prenom"] or "") == prenom), None)):
        return meme["id"]
    if not creer:
        return None
    cur = conn.execute("INSERT INTO elu (collectivite_id, civilite, nom, prenom, initiale) VALUES (?, ?, ?, ?, ?)",
                       (courante(), civilite, nom, prenom, initiale))
    return cur.lastrowid


def meme_groupe(a: str, b: str) -> bool:
    """Deux noms de groupe des PV désignent-ils le même groupe ? À la casse, aux accents et à la
    ponctuation près (« Synergies‐Métropole », « La métropole pour tous »), ou l'un coupé en milieu
    de mot (« … et de la Société Civ ») ; « Les écologistes et apparentés » reste un autre groupe
    que « Les écologistes »."""
    x, y = sorted((cle(a), cle(b)), key=len)
    return x == y or (len(x) >= 10 and y.startswith(x) and y[len(x)] != " ")


def groupe_id(conn: sqlite3.Connection, nom: str) -> int:
    """Groupe des PV (table groupe) ainsi nommé, créé s'il le faut ; un nom coupé est complété."""
    for r in conn.execute("SELECT id, nom FROM groupe WHERE collectivite_id = ?", (courante(),)).fetchall():
        if meme_groupe(r["nom"], nom):
            if len(cle(nom)) > len(cle(r["nom"])):
                conn.execute("UPDATE groupe SET nom = ? WHERE id = ?", (nom, r["id"]))
            return r["id"]
    return conn.execute("INSERT INTO groupe (collectivite_id, nom) VALUES (?, ?)", (courante(), nom)).lastrowid


def membres(conn: sqlite3.Connection, jour: str) -> set[int]:
    """Élus membres d'un groupe politique (ou non inscrits) à cette date, d'après le référentiel."""
    return {r[0] for r in conn.execute("""
        SELECT a.elu_id FROM appartenance a JOIN groupe_politique gp ON gp.id = a.groupe_politique_id
        JOIN mandat m ON m.id = gp.mandat_id
        WHERE COALESCE(a.de, m.installation) <= :j AND (a.a IS NULL OR a.a > :j)      -- sortie exclue
          AND m.installation <= :j AND (m.fin IS NULL OR m.fin > :j)
          AND m.collectivite_id = :c""", {"j": jour, "c": courante()})}


# Séances d'installation du conseil, à défaut du référentiel des mandats (table mandat) : un
# groupe politique n'a de sens qu'au sein d'un mandat.
DEBUTS_MANDAT = ("2020-07-02", "2026-03-26")
# Conseils municipaux et métropolitains élus en mars 2020 (installés de mai à juillet, Covid) et
# en mars 2026 : à défaut de référentiel, le mandat commence au premier tour.
DEBUTS_MANDAT_AUTRES = ("2020-03-15", "2026-03-15")


def _mandat(conn: sqlite3.Connection, day: str) -> tuple[str, str]:
    c = courante()
    debuts = ([r[0] for r in conn.execute("SELECT installation FROM mandat WHERE collectivite_id = ?", (c,))]
              or (DEBUTS_MANDAT if c == 1 else DEBUTS_MANDAT_AUTRES))
    debut = max((d for d in debuts if d <= day), default="0000-00-00")
    fin = min((d for d in debuts if d > day), default="9999-99-99")
    return debut, fin


def completer_groupes(conn: sqlite3.Connection, day: str) -> int:
    """Groupe politique des élus là où la séance ne le donne pas (PV d'avant 2024 sans vote
    nominatif, PV 2026 sans groupe devant les noms, listes d'appel des délibérations) :
    1. d'après le référentiel (appartenance datée, python -m traitement.groupes), sous le nom
       de groupe des PV qui lui correspond, employé à la date la plus proche ;
    2. à défaut, celui de la séance la plus proche du même mandat qui le donne.
    Appliqué à toutes les séances du mandat, pour ne pas dépendre de l'ordre de traitement.
    Renvoie le nombre de présences complétées."""
    debut, fin = _mandat(conn, str(day))
    rows = conn.execute("""
        SELECT p.seance_id, p.elu_id, p.groupe_id, julianday(s.date) AS jour
        FROM presence p JOIN seance s ON s.id = p.seance_id
        WHERE s.date >= ? AND s.date < ? AND s.collectivite_id = ?""", (debut, fin, courante())).fetchall()
    known: dict[int, list[tuple[float, int]]] = {}
    for r in rows:
        if r["groupe_id"] is not None:
            known.setdefault(r["elu_id"], []).append((r["jour"], r["groupe_id"]))
    usages: dict[int, set[float]] = {}         # groupe des PV → jours où un PV l'écrit
    for g, jour in conn.execute("""
            SELECT sg.groupe_id, julianday(se.date) FROM scrutin_groupe sg JOIN scrutin s ON s.id = sg.scrutin_id
            JOIN seance se ON se.id = s.seance_id
            UNION SELECT v.groupe_id, julianday(se.date) FROM vote v JOIN scrutin s ON s.id = v.scrutin_id
            JOIN seance se ON se.id = s.seance_id WHERE v.groupe_id IS NOT NULL"""):
        usages.setdefault(g, set()).add(jour)
    referentiel: dict[int, list[tuple[float, float, int]]] = {}
    for r in conn.execute("""
            SELECT a.elu_id, c.groupe_id, julianday(COALESCE(a.de, m.installation)) AS de,
                   julianday(COALESCE(a.a, m.fin, '9999-12-31')) AS a
            FROM appartenance a JOIN groupe_politique gp ON gp.id = a.groupe_politique_id
            JOIN mandat m ON m.id = gp.mandat_id
            JOIN groupe_correspondance c ON c.groupe_politique_id = a.groupe_politique_id
            WHERE m.collectivite_id = ?""", (courante(),)):
        referentiel.setdefault(r["elu_id"], []).append((r["de"], r["a"], r["groupe_id"]))

    def du_referentiel(elu: int, jour: float) -> int | None:
        options = [g for de, a, g in referentiel.get(elu, []) if de <= jour < a]
        return min(options, key=lambda g: min((abs(d - jour) for d in usages.get(g, ())), default=1e9),
                   default=None)

    n = 0
    for r in rows:
        if r["groupe_id"] is not None:
            continue
        groupe = du_referentiel(r["elu_id"], r["jour"])
        if groupe is None and (options := known.get(r["elu_id"])):
            groupe = min(options, key=lambda o: abs(o[0] - r["jour"]))[1]
        if groupe is not None:
            conn.execute("UPDATE presence SET groupe_id = ? WHERE seance_id = ? AND elu_id = ?",
                         (groupe, r["seance_id"], r["elu_id"]))
            n += 1
    conn.execute("""
        UPDATE vote SET groupe_id = (
            SELECT p.groupe_id FROM presence p JOIN scrutin s ON s.seance_id = p.seance_id
            WHERE s.id = vote.scrutin_id AND p.elu_id = vote.elu_id)
        WHERE groupe_id IS NULL AND scrutin_id IN (
            SELECT s.id FROM scrutin s JOIN seance se ON se.id = s.seance_id
            WHERE se.date >= :debut AND se.date < :fin AND se.collectivite_id = :c)""",
        {"debut": debut, "fin": fin, "c": courante()})
    return n
