"""Connexion à la base SQLite et petites fonctions d'écriture."""

import sqlite3
import tomllib
from pathlib import Path

SCHEMA = Path(__file__).resolve().parent.parent / "schema.sql"
REFERENTIEL = Path(__file__).resolve().parent.parent / "thematiques.toml"


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    _migrate(conn)
    conn.executescript(SCHEMA.read_text())
    with conn:
        from . import collectivites
        collectivites.charger(conn)
        load_referentiel(conn)
        if conn.execute("SELECT NOT EXISTS (SELECT 1 FROM deliberation_division) "
                        "AND EXISTS (SELECT 1 FROM deliberation)").fetchone()[0]:
            calculer_divisions(conn)
    return conn


def calculer_divisions(conn: sqlite3.Connection) -> int:
    """Recopie le score de division de toutes les délibérations (vue → table lue par le site)."""
    conn.execute("DELETE FROM deliberation_division")
    return conn.execute("INSERT INTO deliberation_division SELECT deliberation_id, scrutin_id, base, division, "
                        "libelle FROM deliberation_division_calcul").rowcount


def _definition(sql_schema: str, table: str) -> str:
    """Instruction CREATE TABLE d'une table, lue dans schema.sql."""
    debut = sql_schema.index(f"CREATE TABLE IF NOT EXISTS {table} (")
    fin = sql_schema.index("\n);", debut) + 3
    return sql_schema[debut:fin]


# Tables reconstruites lors du passage à plusieurs collectivités (contraintes d'unicité changées).
TABLES_COLLECTIVITE = ("seance", "deliberation", "elu", "elu_variante", "groupe", "mandat")


def _migrer_collectivites(conn: sqlite3.Connection) -> None:
    """Passage à plusieurs collectivités (décembre 2026) : tout ce qui existait appartient à la
    Métropole de Lyon (id 1). Les tables dont l'unicité change sont reconstruites à l'identique,
    identifiants compris (procédure de reconstruction de SQLite, clés étrangères suspendues)."""
    colonnes = {c[1] for c in conn.execute("PRAGMA table_info(seance)")}
    if not colonnes or "collectivite_id" in colonnes:
        return
    from . import collectivites
    schema = SCHEMA.read_text()
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("PRAGMA legacy_alter_table = ON")
    try:
        conn.execute("BEGIN")
        if True:
            conn.execute(_definition(schema, "collectivite"))
            collectivites.charger(conn)
            for table in TABLES_COLLECTIVITE:
                anciennes = [c[1] for c in conn.execute(f"PRAGMA table_info({table})")]
                conn.execute(_definition(schema, table).replace(
                    f"CREATE TABLE IF NOT EXISTS {table} (", f"CREATE TABLE {table}_nouvelle ("))
                cols = ", ".join(anciennes)
                conn.execute(f"INSERT INTO {table}_nouvelle ({cols}) SELECT {cols} FROM {table}")
                conn.execute(f"DROP TABLE {table}")
                conn.execute(f"ALTER TABLE {table}_nouvelle RENAME TO {table}")
            conn.execute("ALTER TABLE journal ADD COLUMN collectivite_id INTEGER NOT NULL DEFAULT 1")
            erreurs = conn.execute("PRAGMA foreign_key_check").fetchall()
            if erreurs:
                raise RuntimeError(f"migration des collectivités : clés étrangères rompues {erreurs[:5]}")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA legacy_alter_table = OFF")
        conn.execute("PRAGMA foreign_keys = ON")


def _migrate(conn: sqlite3.Connection) -> None:
    """Tables dont la définition a changé. Les moments se recalculent (étape 7) : on repart de zéro."""
    _migrer_collectivites(conn)
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'moment'").fetchone()
    if row and "solennel" in row[0]:
        conn.executescript("DROP TABLE moment_elu; DROP TABLE moment;")
    elif row and "source" not in row[0]:
        conn.execute("ALTER TABLE moment ADD COLUMN source TEXT NOT NULL DEFAULT 'pv' "
                     "CHECK (source IN ('transcription', 'pv'))")
    # Le score de division des délibérations, longtemps une vue, est devenu une table (copie de la vue).
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'view' AND name = 'deliberation_division'").fetchone():
        conn.execute("DROP VIEW deliberation_division")
    # Résumé : lignes horodatées (resume_ligne), puis paragraphes (resume.texte). Il se recalcule (étape 10).
    colonnes = {c[1] for c in conn.execute("PRAGMA table_info(resume)")}
    if colonnes and "texte" not in colonnes:
        conn.executescript("DROP TABLE IF EXISTS resume_ligne; DROP TABLE resume;")
    # Vidéos Vodalys (décembre 2026) : lues depuis leur flux HLS.
    colonnes = {c[1] for c in conn.execute("PRAGMA table_info(video)")}
    if colonnes and "flux" not in colonnes:
        conn.execute("ALTER TABLE video ADD COLUMN flux TEXT")
    # L'indexation est passée de l'étape 8 à l'étape 9 (moments clés en 8).
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'journal'").fetchone():
        with conn:
            conn.execute("UPDATE journal SET etape = 9 WHERE nom = 'indexation' AND etape = 8")


def load_referentiel(conn: sqlite3.Connection) -> None:
    """Thématiques et types d'acte, depuis thematiques.toml (identifiés par leur slug)."""
    data = tomllib.loads(REFERENTIEL.read_text())
    for ordre, t in enumerate(data["thematique"], 1):
        upsert(conn, "thematique", {"slug": t["slug"]},
               {"libelle": t["libelle"], "description": t.get("description"), "ordre": ordre})
    for ordre, t in enumerate(data["type_acte"], 1):
        upsert(conn, "type_acte", {"slug": t["slug"]}, {"libelle": t["libelle"], "ordre": ordre})


def upsert(conn: sqlite3.Connection, table: str, keys: dict, values: dict | None = None) -> int:
    """Insère ou met à jour la ligne identifiée par `keys`, renvoie son id."""
    values = values or {}
    where = " AND ".join(f"{k} = ?" for k in keys)
    row = conn.execute(f"SELECT id FROM {table} WHERE {where}", tuple(keys.values())).fetchone()
    if row:
        if values:
            sets = ", ".join(f"{k} = ?" for k in values)
            conn.execute(f"UPDATE {table} SET {sets} WHERE id = ?", (*values.values(), row[0]))
        return row[0]
    cols = {**keys, **values}
    marks = ", ".join("?" for _ in cols)
    cur = conn.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({marks})", tuple(cols.values()))
    return cur.lastrowid


def insert(conn: sqlite3.Connection, table: str, values: dict) -> int:
    marks = ", ".join("?" for _ in values)
    cur = conn.execute(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({marks})", tuple(values.values()))
    return cur.lastrowid
