"""Étape 6 — Chapitrage : chapitres de la vidéo, au format des descriptions YouTube (« 1:23:45 Titre »).

Deux sources, selon le niveau de publication :
- niveau 3 (PV synchronisé) : chapitres exacts, d'après intervention_video (étape 4) et
  l'heure des scrutins (étape 3) ;
- niveaux 1 et 2 : chapitres provisoires, d'après les repères de la transcription (annonces
  de dossier, de prise de parole et de résultat, étape 4). Les repères sont conservés quand le
  PV arrive.

Entrées : intervention_video ou repere, classement (étape 5, facultatif).
Sorties : vues SQL chapitre_section et scrutin_video et, dans le dossier de la séance,
chapitres/ordre.txt, youtube.txt, thematique.txt, orateur.txt.

Trois découpages :
- ordre : les points de l'ordre du jour dans l'ordre de la séance, les votes et les suspensions ;
- thematique : les délibérations regroupées par thématique grand public ;
- orateur : les prises de parole de chaque élu.

Les instants viennent de la synchronisation PV ↔ vidéo (intervention_video) et de l'heure
des scrutins (scrutin_video).
"""

import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass

from ..flux import Contexte, EtapeIgnoree
from ..sources.pv.votes import est_amendement

TITRE = "Chapitrage de la vidéo"

# Une commune ou un arrondissement : mots commençant par une majuscule, un nombre
# ou un ordinal (« Lyon 7ème », « Tassin-la-Demi-Lune », « La Tour-de-Salvagny »).
COMMUNE = re.compile(r"^(?:[A-ZÀ-Ý][\w'’-]*|\d+(?:er|e|ème)?)(?: (?:[A-ZÀ-Ý][\w'’-]*|\d+(?:er|e|ème)?))*$")
TITLE_MAX = 90
YOUTUBE_MIN_MS = 10_000
BATCH = "dossiers votés ensemble"


@dataclass
class Chapter:
    ms: int
    title: str
    video_id: int
    rank: int = 1       # à instant égal : suspension/reprise (0), point de l'ordre du jour (1), vote (2)


def timecode(ms: int) -> str:
    s = max(ms, 0) // 1000
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def short_title(titre: str) -> str:
    """Titre de délibération sans la liste des communes en tête, raccourci."""
    parts = titre.split(" - ")
    places = [p.strip() for p in parts[0].split(",")]
    if len(parts) > 1 and all(COMMUNE.match(p) for p in places) and (
            len(places) > 1 or any(c.isdigit() or c == "-" for c in parts[0]) or parts[0].startswith("Lyon")):
        parts = parts[1:]
    text = " - ".join(parts)
    if len(text) > TITLE_MAX:
        text = text[:TITLE_MAX].rsplit(" ", 1)[0] + "…"
    return text


def _is_voeu(titre: str) -> bool:
    return titre.lower().startswith(("voeu", "vœu"))


def section_title(conn, section) -> str:
    """Titre lisible d'un point de l'ordre du jour (section du PV)."""
    dossiers = conn.execute("SELECT numero, titre, commission, debattue FROM deliberation WHERE section_id = ? "
                            "ORDER BY numero", (section["id"],)).fetchall()
    if not dossiers:
        return section["titre"]
    if len(dossiers) == 1:
        d = dossiers[0]
        # Agora intitule les vœux « Vœu présenté par le groupe … » : le titre du PV dit leur objet.
        return f"{d['numero']} · {section['titre'] if _is_voeu(d['titre']) else short_title(d['titre'])}"
    numeros = ", ".join(d["numero"][5:] for d in dossiers)
    if len(dossiers) <= 3 and any(d["debattue"] for d in dossiers):
        return f"Dossiers n° {dossiers[0]['numero'][:5]}{numeros} · {short_title(dossiers[0]['titre'])}"
    commission = dossiers[0]["commission"]
    label = f" ({commission})" if commission else ""
    return f"{len(dossiers)} {BATCH}{label} : n° {numeros}"


def _vote_title(row) -> str:
    counts = [f"{row['pour']} pour"]
    for key, label in (("contre", "contre"), ("abstention", "abst."), ("ne_prend_pas_part", "ne prennent pas part")):
        if row[key]:
            counts.append(f"{row[key]} {label}")
    objet = row["objet"]
    # Vote sur la délibération elle-même : son titre (plus lisible que l'objet de l'annexe).
    if row["numero"] and objet.startswith("N°") and not est_amendement(objet) and not _is_voeu(row["titre"]):
        objet = f"{row['numero']} · {short_title(row['titre'])}"
        if m := re.search(r"VOTE SUR (?:LE |LA )?(\w+)$", row["objet"]):
            objet += f" (vote sur {'le' if m.group(1) == 'RAPPORT' else 'la'} {m.group(1).lower()})"
    return f"Vote — {objet} : {row['resultat'] or ''} ({', '.join(counts)})".replace(" : (", " (")


def by_order(conn: sqlite3.Connection, seance_id: int, votes: bool = True) -> list[Chapter]:
    chapters = []
    sections = conn.execute("""
        SELECT s.id, s.titre, cs.video_id, cs.debut_ms FROM chapitre_section cs
        JOIN section s ON s.id = cs.section_id WHERE s.seance_id = ? ORDER BY cs.video_id, cs.debut_ms""",
                            (seance_id,)).fetchall()
    for s in sections:
        chapters.append(Chapter(s["debut_ms"], section_title(conn, s), s["video_id"]))
    if votes:
        for v in conn.execute("""
                SELECT sv.video_id, sv.instant_ms, s.objet, s.resultat, s.pour, s.contre, s.abstention,
                       s.ne_prend_pas_part, d.numero, d.titre
                FROM scrutin_video sv JOIN scrutin s ON s.id = sv.scrutin_id
                LEFT JOIN deliberation d ON d.id = s.deliberation_id
                WHERE s.seance_id = ? AND s.objet NOT LIKE '%quorum%'""", (seance_id,)):
            chapters.append(Chapter(v["instant_ms"], _vote_title(v), v["video_id"], rank=2))
    # Suspensions : entre la fin de la prise de parole qui précède et le début de la suivante.
    rows = conn.execute("""
        SELECT i.type, i.texte, iv.video_id, iv.debut_ms, iv.fin_ms FROM intervention i
        JOIN section s ON s.id = i.section_id LEFT JOIN intervention_video iv ON iv.intervention_id = i.id
        WHERE s.seance_id = ? ORDER BY i.ordre""", (seance_id,)).fetchall()
    for k, r in enumerate(rows):
        if r["type"] == "didascalie" and "suspendue" in r["texte"]:
            before = next((x for x in reversed(rows[:k]) if x["fin_ms"] is not None), None)
            after = next((x for x in rows[k + 1:] if x["debut_ms"] is not None), None)
            if before:
                chapters.append(Chapter(before["fin_ms"], "Suspension de séance", before["video_id"], rank=0))
            if after:
                chapters.append(Chapter(after["debut_ms"], "Reprise de la séance", after["video_id"], rank=0))
    chapters.sort(key=lambda c: (c.video_id, c.ms, c.rank))
    return chapters


def by_theme(conn: sqlite3.Connection, seance_id: int) -> dict[str, list[Chapter]]:
    out: dict[str, list[Chapter]] = defaultdict(list)
    for r in conn.execute("""
            SELECT t.libelle, d.numero, d.titre, s.titre AS section, cs.video_id, cs.debut_ms,
                   (SELECT MIN(sv.instant_ms) FROM scrutin s JOIN scrutin_video sv ON sv.scrutin_id = s.id
                    WHERE s.deliberation_id = d.id AND s.objet NOT LIKE '%amendement%') AS vote_ms
            FROM deliberation d
            JOIN deliberation_thematique dt ON dt.deliberation_id = d.id AND dt.principale = 1
            JOIN thematique t ON t.id = dt.thematique_id
            JOIN chapitre_section cs ON cs.section_id = d.section_id
            JOIN section s ON s.id = d.section_id
            WHERE d.seance_id = ? ORDER BY t.ordre, cs.debut_ms, d.numero""", (seance_id,)):
        title = f"{r['numero']} · {r['section'] if _is_voeu(r['titre']) else short_title(r['titre'])}"
        if r["vote_ms"] is not None:
            title += f" (vote à {timecode(r['vote_ms'])})"
        out[r["libelle"]].append(Chapter(r["debut_ms"], title, r["video_id"]))
    return out


def by_speaker(conn: sqlite3.Connection, seance_id: int) -> dict[str, list[Chapter]]:
    out: dict[str, list[Chapter]] = defaultdict(list)
    for r in conn.execute("""
            SELECT e.prenom || ' ' || e.nom AS elu, i.orateur, s.id, s.titre, iv.video_id, iv.debut_ms,
                   (SELECT g.nom FROM presence p JOIN groupe g ON g.id = p.groupe_id
                    WHERE p.elu_id = e.id AND p.seance_id = s.seance_id) AS groupe
            FROM intervention i JOIN section s ON s.id = i.section_id
            JOIN elu e ON e.id = i.elu_id JOIN intervention_video iv ON iv.intervention_id = i.id
            WHERE s.seance_id = ? AND i.type = 'parole' AND i.orateur NOT LIKE 'M. le Président%'
              AND i.orateur NOT LIKE 'Mme la Présidente%'
            ORDER BY e.nom, iv.debut_ms""", (seance_id,)):
        key = f"{r['elu']} ({r['groupe']})" if r["groupe"] else r["elu"]
        out[key].append(Chapter(r["debut_ms"], section_title(conn, r), r["video_id"]))
    return out


def youtube_compliant(chapters: list[Chapter]) -> list[Chapter]:
    """Règles de YouTube : chapitres d'au moins 10 s. Les points trop rapprochés (dossiers sans
    débat votés à la chaîne) sont fusionnés dans le chapitre qui précède."""
    kept: list[Chapter] = []
    for c in chapters:
        if kept and c.ms - kept[-1].ms < YOUTUBE_MIN_MS:
            prev = kept[-1]
            if prev.title == "Reprise de la séance" and c.rank == 1:
                prev.title += f" · {c.title}"
            elif c.rank == 1 and prev.rank == 1 and BATCH in c.title and BATCH in prev.title:
                prev.title = "Dossiers votés à la suite"
            continue
        kept.append(c)
    return kept


def format_list(chapters: list[Chapter], first_label: str | None = None) -> str:
    lines = []
    if first_label and chapters and chapters[0].ms > 0:
        lines.append(f"{timecode(0)} {first_label}")
    lines += [f"{timecode(c.ms)} {c.title}" for c in chapters]
    return "\n".join(lines)


def render(conn: sqlite3.Connection, seance_id: int, mode: str, votes: bool = True,
           youtube: bool = False) -> str:
    """Chapitres exacts si le PV est synchronisé, sinon provisoires."""
    if not is_exact(conn, seance_id):
        return render_provisional(conn, seance_id, mode, votes, youtube)
    videos = {r["id"]: r for r in conn.execute(
        "SELECT id, youtube_id, titre, partie FROM video WHERE seance_id = ? ORDER BY partie", (seance_id,))}
    blocks = []
    if mode == "ordre":
        chapters = by_order(conn, seance_id, votes)
        for video_id, video in videos.items():
            part = [c for c in chapters if c.video_id == video_id]
            if youtube:
                part = youtube_compliant(part)
            header = f"# {video['titre']} — https://www.youtube.com/watch?v={video['youtube_id']}"
            blocks.append(header + "\n" + format_list(part, "Avant l'ouverture de la séance"))
    else:
        groups = by_theme(conn, seance_id) if mode == "thematique" else by_speaker(conn, seance_id)
        for label, chapters in groups.items():
            blocks.append(f"## {label}\n" + format_list(chapters))
    return "\n\n".join(blocks)


def is_exact(conn: sqlite3.Connection, seance_id: int) -> bool:
    """Chapitres exacts (PV synchronisé) disponibles ?"""
    return conn.execute("SELECT 1 FROM chapitre_section WHERE seance_id = ? LIMIT 1", (seance_id,)).fetchone() is not None


def provisional(conn: sqlite3.Connection, seance_id: int, types: tuple[str, ...] = ("dossier", "vote")) -> list[Chapter]:
    """Chapitres provisoires d'après les repères : première annonce de chaque dossier, votes
    annoncés, prises de parole annoncées."""
    chapters, seen = [], set()
    for r in conn.execute("""
            SELECT r.video_id, r.instant_ms, r.type, r.texte, d.id AS delib, d.numero, d.titre
            FROM repere r LEFT JOIN deliberation d ON d.id = r.deliberation_id
            WHERE r.seance_id = ? ORDER BY r.video_id, r.instant_ms""", (seance_id,)):
        if r["type"] not in types:
            continue
        if r["type"] == "dossier":
            if r["delib"] in seen:
                continue
            seen.add(r["delib"])
            chapters.append(Chapter(r["instant_ms"], f"{r['numero']} · {short_title(r['titre'])}", r["video_id"]))
        elif r["type"] == "vote":
            chapters.append(Chapter(r["instant_ms"], f"Vote annoncé — « {r['texte']} »", r["video_id"], rank=2))
        else:
            chapters.append(Chapter(r["instant_ms"], f"« {r['texte']} »", r["video_id"]))
    return chapters


def render_provisional(conn: sqlite3.Connection, seance_id: int, mode: str, votes: bool = True,
                       youtube: bool = False) -> str:
    videos = conn.execute("SELECT id, youtube_id, titre FROM video WHERE seance_id = ? ORDER BY partie",
                          (seance_id,)).fetchall()
    note = "Chapitres provisoires, d'après la transcription de la vidéo (en attendant le procès-verbal)"
    if mode == "orateur":
        chapters = provisional(conn, seance_id, ("parole",))
    elif mode == "thematique":
        blocks = [note]
        for r in conn.execute("""
                SELECT COALESCE(t.libelle, d.rubrique, 'Sans thématique') AS theme, d.numero, d.titre,
                       MIN(re.instant_ms) AS ms, re.video_id
                FROM repere re JOIN deliberation d ON d.id = re.deliberation_id
                LEFT JOIN deliberation_thematique dt ON dt.deliberation_id = d.id AND dt.principale = 1
                LEFT JOIN thematique t ON t.id = dt.thematique_id
                WHERE re.seance_id = ? AND re.type = 'dossier'
                GROUP BY d.id ORDER BY theme, ms""", (seance_id,)):
            if not blocks[-1].startswith(f"## {r['theme']}"):
                blocks.append(f"## {r['theme']}")
            blocks[-1] += f"\n{timecode(r['ms'])} {r['numero']} · {short_title(r['titre'])}"
        return "\n\n".join(blocks)
    else:
        chapters = provisional(conn, seance_id, ("dossier", "vote") if votes else ("dossier",))
    blocks = [note]
    for v in videos:
        part = [c for c in chapters if c.video_id == v["id"]]
        if youtube:
            part = youtube_compliant(part)
        blocks.append(f"# {v['titre']} — https://www.youtube.com/watch?v={v['youtube_id']}\n"
                      + format_list(part, "Début de la vidéo" if mode == "ordre" else None))
    return "\n\n".join(blocks)


def executer(ctx: Contexte) -> str:
    seance_id = ctx.seance_id()
    exact = is_exact(ctx.conn, seance_id)
    has_cues = ctx.conn.execute("SELECT 1 FROM repere WHERE seance_id = ? LIMIT 1", (seance_id,)).fetchone()
    if not exact and not has_cues:
        raise EtapeIgnoree("ni PV synchronisé ni repères dans la transcription (étape 4)")
    folder = ctx.dossier / "chapitres"
    folder.mkdir(exist_ok=True)
    exports = {
        "ordre.txt": render(ctx.conn, seance_id, "ordre"),
        "youtube.txt": render(ctx.conn, seance_id, "ordre", votes=False, youtube=True),
        "thematique.txt": render(ctx.conn, seance_id, "thematique"),
        "orateur.txt": render(ctx.conn, seance_id, "orateur"),
    }
    for name, text in exports.items():
        (folder / name).write_text(text + "\n")
    n = len(by_order(ctx.conn, seance_id)) if exact else len(provisional(ctx.conn, seance_id))
    kind = "exacts (PV)" if exact else "provisoires (transcription)"
    return f"{n} chapitres {kind}, exportés dans {folder.relative_to(ctx.settings.data_dir)}/"
