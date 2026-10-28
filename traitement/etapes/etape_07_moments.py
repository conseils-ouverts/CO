"""Étape 7 — Moments crousti : passages animés de la séance.

Entrées : au niveau 3, prises de parole du PV (étape 3) placées dans la vidéo (étape 4) ; au
niveau 2, en attendant le PV, texte horodaté de la vidéo (sous_titre, étape 4 : sous-titres
YouTube ou transcription Whisper) et repères de dossier.
Sorties : moment (source « pv » ou « transcription »), moment_elu. Après un changement des
poids ci-dessous, relancer l'étape seule.

Moments provisoires (niveau 2) : seuls les indices de fond et les recadrages (« laissez-le
parler », « concluez »…) sont lisibles dans la transcription, qui ne dit ni qui parle ni comment
la salle réagit. Dès que le PV est synchronisé avec la vidéo, l'étape repart du PV et remplace
tous les moments provisoires de la séance.

Deux familles d'indices :
- la forme, consignée par le PV : réactions de la salle, interruptions, recadrages par le
  président, suite de répliques courtes ;
- le fond, lu dans les propos : vocabulaire virulent, accusations (mensonge, manipulation…),
  procès en électoralisme, et mise en cause quand une phrase virulente vise quelqu'un dans la
  salle (« vous », un élu nommé, l'opposition, la majorité).
Le même lexique s'applique à tous les orateurs ; il juge le ton, jamais les positions. Chaque
indice a un poids ; les indices proches dans le temps forment un moment, classé par score.
Chaque moment garde ses indices (texte du PV, page, cible) pour que la plateforme puisse
montrer pourquoi il a été retenu.

Les poids, lexiques et seuils sont réunis ici pour être discutés et ajustés.
"""

import bisect
import json
import logging
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field

from ..flux import Contexte, EtapeIgnoree
from .etape_06_chapitrage import section_title, short_title, timecode

TITRE = "Moments crousti"
NIVEAU = 2

log = logging.getLogger(__name__)

# Didascalies (texte entre parenthèses du PV) → (type d'indice, poids).
REACTIONS = [
    (re.compile(r"quitte(?:nt)? (?:la salle|l['’]hémicycle|la séance)", re.I), "depart", 3.0),
    (re.compile(r"brouhaha|protestations|tumulte|huées|invectives", re.I), "agitation", 3.0),
    (re.compile(r"rumeurs|réactions|exclamations|murmures", re.I), "reaction", 2.0),
    (re.compile(r"rires", re.I), "rires", 1.5),
    (re.compile(r"applaudissements dans les rangs", re.I), "applaudissements", 1.0),
    (re.compile(r"applaudissements", re.I), "applaudissements", 0.5),
]
# Recadrages par la présidence.
RAPPELS = re.compile(
    r"respecter l['’]orateur|laissez(?:-le|-la|-moi)? (?:parler|terminer|finir|s['’]exprimer)"
    r"|un peu de (?:silence|calme)|du calme|n['’]avez pas (?:la parole|de temps)"
    r"|vous avez dépassé|votre temps de parole|concluez|je vous coupe|seul[e]? à avoir la parole",
    re.I)
INTERRUPTION = "…"
SHORT_TURN_MS = 30_000     # réplique courte

# Fond des propos : lexique → (type d'indice, poids). Une phrase ne compte qu'une fois (son
# indice le plus fort) ; si elle vise quelqu'un dans la salle, elle devient une mise en cause.
LEXIQUE = [
    (re.compile(r"\b(?:mensong\w*|ment(?:ez|ent|ir|eurs?|euses?)\b|contre-vérités?|fake news|mauvaise foi"
                r"|propagande|manipul\w*|tromp(?:er|ez|ent|erie)\b)", re.I), "accusation", 1.5),
    (re.compile(r"\b(?:hont(?:e|eux|euse|eusement)\b|scandal\w*|indignes?\b|inadmissible|inacceptable"
                r"|intolérable|irrespons\w*|démagog\w*|hypocri\w*|mépris\w*|arrogan\w*|cyni\w*|sectari\w*"
                r"|dogmati\w*|populis\w*|caricatur\w*|grotesque|ridicule|lamentable|pitoyable|indécen\w*"
                r"|mascarade|outranc\w*|n.importe quoi|insult\w*|calomni\w*|diffam\w*|amateuris\w*"
                r"|incompéten\w*|gabegie|fiasco|naufrage|irrespect\w*|nauséabond\w*)", re.I), "virulence", 1.0),
    (re.compile(r"\b(?:électoralis\w*|raisons électorales|visées électorales|posture politicienne"
                r"|donneurs? de leçons?|leçons? de morale)", re.I), "electoralisme", 0.75),
]
# Cible dans la salle, cherchée dans la même phrase : la plus proche du mot virulent. Les élus de
# la séance sont reconnus par leur nom, à moins de CIBLE_NOM_CHARS caractères du mot.
CIBLE = re.compile(r"\b(?:vous|votre|vos|l['’]opposition|la majorité|l['’]exécutif)\b", re.I)
POLITESSE = re.compile(r"(?:comme )?vous (?:le )?savez|si vous (?:me )?(?:le )?permettez|vous me (?:le )?permettrez"
                       r"|je vous remercie|merci à vous|vous l['’]aurez compris", re.I)
CIBLE_NOM_CHARS = 150
BONUS_CIBLE = 1.0

WINDOW_MS = 90_000         # indices plus rapprochés : même moment
MIN_SCORE = 2.5            # en dessous, pas de moment (des applaudissements seuls, par exemple)
CONTEXT_BEFORE_MS = 20_000

# Familles d'indices : la plus lourde d'un moment en donne le type.
FAMILLES = {
    "reaction_salle": {"depart", "agitation", "reaction", "rires", "applaudissements"},
    "echange_vif": {"echange", "interruption", "recadrage"},
    "propos_virulents": {"accusation", "virulence", "electoralisme"},
}
STRUCTURELS = FAMILLES["echange_vif"]


@dataclass
class Clue:
    ms: int
    kind: str
    weight: float
    text: str
    page: int | None
    video_id: int
    section_id: int
    elu_id: int | None = None
    intervention_id: int | None = None     # prise de parole porteuse de l'indice (None : didascalie)
    target: str | None = None              # qui la phrase vise : élu nommé, « vous », « l'opposition »…
    target_id: int | None = None           # élu visé, s'il est nommé


@dataclass
class Moment:
    clues: list[Clue] = field(default_factory=list)

    @property
    def score(self) -> float:
        return sum(c.weight for c in self.clues)


SENTENCE = re.compile(r"[^.!?…]+[.!?…]*")


def _targets(conn: sqlite3.Connection, seance_id: int) -> list[tuple[re.Pattern, int, str]]:
    """Élus de la séance, reconnus dans les propos : « monsieur Nom », « madame Prénom Nom », « Prénom Nom »."""
    targets = []
    for e in conn.execute("""SELECT e.id, e.prenom, e.nom FROM presence p JOIN elu e ON e.id = p.elu_id
                             WHERE p.seance_id = ?""", (seance_id,)):
        nom, prenom = re.escape(e["nom"]), re.escape(e["prenom"])
        forms = [rf"(?:monsieur|madame|M\.|Mme)\s+{nom}"]
        if prenom:
            forms += [rf"(?:monsieur|madame|M\.|Mme)\s+{prenom}\s+{nom}", rf"{prenom}\s+{nom}"]
        targets.append((re.compile(rf"(?<!\w)(?:{'|'.join(forms)})(?!\w)", re.I), e["id"],
                        f"{e['prenom']} {e['nom']}".strip()))
    return targets


def _sentence_clues(text: str, targets: list[tuple[re.Pattern, int, str]], speaker_id: int | None
                    ) -> list[tuple[int, str, float, str, str | None, int | None]]:
    """Indices de fond d'un texte : une phrase au plus un indice. Renvoie (position dans le
    texte, type, poids, extrait, cible, élu visé)."""
    found_clues = []
    for s in SENTENCE.finditer(text):
        sentence = s.group(0)
        hits = [(weight, kind, m) for pattern, kind, weight in LEXIQUE for m in pattern.finditer(sentence)]
        if not hits:
            continue
        weight, kind, m = max(hits, key=lambda h: h[0])

        def distance(found: re.Match) -> int:
            return max(found.start() - m.end(), m.start() - found.end(), 0)

        candidates = [(distance(f), name, eid) for pattern, eid, name in targets if eid != speaker_id
                      for f in pattern.finditer(sentence) if distance(f) <= CIBLE_NOM_CHARS]
        polite = POLITESSE.sub(lambda f: " " * len(f.group(0)), sentence)
        candidates += [(distance(f), f.group(0).lower(), None) for f in CIBLE.finditer(polite)]
        _, target, target_id = min(candidates, key=lambda c: c[0], default=(None, None, None))
        if len(sentence) > 260:
            sentence = "…" + sentence[max(0, m.start() - 120):m.end() + 120].strip() + "…"
        found_clues.append((s.start() + m.start(), kind, weight + (BONUS_CIBLE if target else 0),
                            sentence.replace("\n", " ").strip(), target, target_id))
    return found_clues


def _content_clues(r: sqlite3.Row, targets: list[tuple[re.Pattern, int, str]]) -> list[Clue]:
    """Indices de fond d'une prise de parole du PV, placés dans la vidéo au prorata de leur
    position dans le texte."""
    span, length = r["fin_ms"] - r["debut_ms"], len(r["texte"])
    return [Clue(r["debut_ms"] + span * pos // length, kind, weight, excerpt, r["page_pv"], r["video_id"],
                 r["section_id"], r["elu_id"], r["id"], target, target_id)
            for pos, kind, weight, excerpt, target, target_id in _sentence_clues(r["texte"], targets, r["elu_id"])]


def _transcription_clues(conn: sqlite3.Connection, seance_id: int,
                         targets: list[tuple[re.Pattern, int, str]]) -> list[Clue]:
    """Indices lisibles dans le texte horodaté de la vidéo (niveau 2) : fond des propos et
    recadrages. Les segments sont mis bout à bout ; un indice prend l'instant de son segment."""
    clues = []
    for v in conn.execute("SELECT id FROM video WHERE seance_id = ? ORDER BY partie", (seance_id,)).fetchall():
        segments = conn.execute("SELECT debut_ms, texte FROM sous_titre WHERE video_id = ? ORDER BY debut_ms",
                                (v["id"],)).fetchall()
        starts, parts, offset = [], [], 0
        for seg in segments:
            starts.append(offset)
            parts.append(seg["texte"])
            offset += len(seg["texte"]) + 1
        text = " ".join(parts)

        def at(pos: int) -> int:
            return segments[bisect.bisect_right(starts, pos) - 1]["debut_ms"]

        clues += [Clue(at(pos), kind, weight, excerpt, None, v["id"], None, None, None, target, target_id)
                  for pos, kind, weight, excerpt, target, target_id in _sentence_clues(text, targets, None)]
        for m in RAPPELS.finditer(text):
            excerpt = "…" + text[max(0, m.start() - 60):m.end() + 60].strip() + "…"
            clues.append(Clue(at(m.start()), "recadrage", 2.0, excerpt, None, v["id"], None))
    return sorted(clues, key=lambda c: (c.video_id, c.ms))


def _clues(rows: list[sqlite3.Row], targets: list[tuple[re.Pattern, int, str]]) -> list[Clue]:
    clues: list[Clue] = []

    def locate(k: int) -> tuple[int, int] | None:
        """Instant d'une didascalie : fin de la prise de parole qui précède."""
        for r in reversed(rows[:k]):
            if r["fin_ms"] is not None:
                return r["fin_ms"], r["video_id"]
        return None

    def speaker_before(k: int) -> int | None:
        """Élu (hors présidence) qui parlait juste avant la réaction, dans le même point."""
        for r in reversed(rows[:k]):
            if r["section_id"] != rows[k]["section_id"]:
                return None
            if r["type"] == "parole":
                return None if (r["fonction"] or "").startswith("Président") else r["elu_id"]
        return None

    for k, r in enumerate(rows):
        text = r["texte"]
        if r["type"] == "didascalie":
            where = locate(k)
            if where is None:
                continue
            for pattern, kind, weight in REACTIONS:
                if pattern.search(text):
                    clues.append(Clue(where[0], kind, weight, text, r["page_pv"], where[1], r["section_id"],
                                      speaker_before(k)))
                    break
            continue
        if r["type"] != "parole" or r["debut_ms"] is None:
            continue
        clues += _content_clues(r, targets)
        president = (r["fonction"] or "").startswith("Président")
        if president:
            for m in RAPPELS.finditer(text):
                excerpt = text[max(0, m.start() - 60):m.end() + 60].replace("\n", " ").strip()
                clues.append(Clue(r["debut_ms"], "recadrage", 2.0, excerpt, r["page_pv"], r["video_id"],
                                  r["section_id"], None, r["id"]))
        if INTERRUPTION in text and (text.startswith(INTERRUPTION) or len(text) < 400):
            clues.append(Clue(r["debut_ms"], "interruption", 1.0, text[:200].replace("\n", " "),
                              r["page_pv"], r["video_id"], r["section_id"], None if president else r["elu_id"],
                              r["id"]))
    # Répliques courtes qui s'enchaînent dans un même point de l'ordre du jour, en alternant
    # les orateurs, avec au moins deux répliques d'élus autres que le président.
    paroles = [r for r in rows if r["type"] == "parole" and r["debut_ms"] is not None]
    run: list[sqlite3.Row] = []
    for r in paroles + [None]:
        if (r is not None and r["fin_ms"] - r["debut_ms"] < SHORT_TURN_MS
                and (not run or (r["section_id"] == run[-1]["section_id"] and r["orateur"] != run[-1]["orateur"]))):
            run.append(r)
            continue
        others = [x for x in run if not (x["fonction"] or "").startswith("Président")]
        if len(run) >= 3 and len(others) >= 2:
            for x in run[2:]:
                chair = (x["fonction"] or "").startswith("Président")
                clues.append(Clue(x["debut_ms"], "echange", 1.0, x["texte"][:200].replace("\n", " "),
                                  x["page_pv"], x["video_id"], x["section_id"], None if chair else x["elu_id"],
                                  x["id"]))
        run = [r] if r is not None and r["fin_ms"] - r["debut_ms"] < SHORT_TURN_MS else []
    # Une même prise de parole ne compte qu'une fois comme interruption, recadrage ou réplique
    # (l'indice le plus fort) ; ses indices de fond, phrase par phrase, s'y ajoutent.
    best: dict[int, Clue] = {}
    for c in clues:
        if c.kind not in STRUCTURELS:
            continue
        if c.intervention_id not in best or c.weight > best[c.intervention_id].weight:
            best[c.intervention_id] = c
    clues = [c for c in clues if c.kind not in STRUCTURELS or best[c.intervention_id] is c]
    return sorted(clues, key=lambda c: (c.video_id, c.ms))


def pv_synchronised(conn: sqlite3.Connection, seance_id: int) -> bool:
    return conn.execute("""SELECT 1 FROM intervention_video iv JOIN intervention i ON i.id = iv.intervention_id
                           JOIN section s ON s.id = i.section_id WHERE s.seance_id = ? LIMIT 1""",
                        (seance_id,)).fetchone() is not None


def has_transcription(conn: sqlite3.Connection, seance_id: int) -> bool:
    return conn.execute("""SELECT 1 FROM sous_titre st JOIN video v ON v.id = st.video_id
                           WHERE v.seance_id = ? LIMIT 1""", (seance_id,)).fetchone() is not None


def detect(conn: sqlite3.Connection, seance_id: int, source: str = "pv") -> list[Moment]:
    """Moments de la séance, d'après le PV (« pv ») ou le texte de la vidéo (« transcription »)."""
    targets = _targets(conn, seance_id)
    if source == "pv":
        rows = conn.execute("""
            SELECT i.id, i.type, i.texte, i.orateur, i.fonction, i.elu_id, i.page_pv, i.section_id,
                   iv.video_id, iv.debut_ms, iv.fin_ms
            FROM intervention i JOIN section s ON s.id = i.section_id
            LEFT JOIN intervention_video iv ON iv.intervention_id = i.id
            WHERE s.seance_id = ? ORDER BY i.ordre""", (seance_id,)).fetchall()
        clues = _clues(rows, targets)
    else:
        clues = _transcription_clues(conn, seance_id, targets)
    moments: list[Moment] = []
    for clue in clues:
        last = moments[-1].clues[-1] if moments else None
        if last and last.video_id == clue.video_id and clue.ms - last.ms <= WINDOW_MS:
            moments[-1].clues.append(clue)
        else:
            moments.append(Moment([clue]))
    return [m for m in moments if m.score >= MIN_SCORE]


def _family(c: Clue) -> str:
    if c.target:
        return "mise_en_cause"
    return next(f for f, kinds in FAMILLES.items() if c.kind in kinds)


def _kind(m: Moment) -> str:
    """Type du moment : la famille d'indices la plus lourde."""
    weights: dict[str, float] = defaultdict(float)
    for c in m.clues:
        weights[_family(c)] += c.weight
    return max(weights, key=weights.get)


LABELS = {"echange_vif": "Échange vif", "reaction_salle": "Réactions dans la salle",
          "propos_virulents": "Propos virulents", "mise_en_cause": "Mise en cause"}


def executer(ctx: Contexte) -> str:
    seance_id = ctx.seance_id()
    if pv_synchronised(ctx.conn, seance_id):
        source = "pv"
    elif has_transcription(ctx.conn, seance_id):
        source = "transcription"
    else:
        raise EtapeIgnoree("ni PV synchronisé avec la vidéo ni transcription (étapes 3 et 4)")
    with ctx.conn:
        n = store(ctx.conn, seance_id, source)
    return f"{n} moments crousti" + (" provisoires (transcription)" if source == "transcription" else " (PV)")


def _deliberation_title(conn: sqlite3.Connection, video_id: int, ms: int) -> str | None:
    """Dossier en cours à cet instant de la vidéo, d'après la dernière annonce repérée."""
    d = conn.execute("""SELECT d.numero, d.titre FROM repere r JOIN deliberation d ON d.id = r.deliberation_id
                        WHERE r.video_id = ? AND r.type = 'dossier' AND r.instant_ms <= ?
                        ORDER BY r.instant_ms DESC LIMIT 1""", (video_id, ms)).fetchone()
    return f"{d['numero']} · {short_title(d['titre'])}" if d else None


def store(conn: sqlite3.Connection, seance_id: int, source: str = "pv") -> int:
    """Recalcule les moments de la séance en base, d'après le PV ou la transcription. Les
    moments d'une source remplacent tous ceux de la séance (les provisoires disparaissent à
    l'arrivée du PV). Renvoie leur nombre."""
    conn.execute("DELETE FROM moment WHERE seance_id = ?", (seance_id,))
    moments = detect(conn, seance_id, source)
    for m in moments:
        kind = _kind(m)
        first, last = m.clues[0], m.clues[-1]
        elus = [e for c in m.clues for e in (c.elu_id, c.target_id) if e]
        # Élus qui prennent la parole pendant le moment (hors présidence).
        elus += [r[0] for r in conn.execute("""
            SELECT DISTINCT i.elu_id FROM intervention i JOIN intervention_video iv ON iv.intervention_id = i.id
            WHERE iv.video_id = ? AND iv.debut_ms BETWEEN ? AND ? AND i.elu_id IS NOT NULL
              AND COALESCE(i.fonction, '') NOT LIKE 'Président%'""",
            (first.video_id, first.ms - CONTEXT_BEFORE_MS, last.ms))]
        section = conn.execute("SELECT id, titre FROM section WHERE id = ?", (first.section_id,)).fetchone()
        where = section_title(conn, section) if section else _deliberation_title(conn, first.video_id, first.ms)
        moment_id = conn.execute("""
            INSERT INTO moment (seance_id, video_id, section_id, type, titre, score, debut_ms, fin_ms,
                                page_pv, indices, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
            seance_id, first.video_id, first.section_id, kind,
            LABELS[kind] + (f" · {where}" if where else ""), round(m.score, 1),
            max(first.ms - CONTEXT_BEFORE_MS, 0), last.ms + 10_000, first.page,
            json.dumps([{"type": c.kind, "texte": c.text, "page_pv": c.page, "instant_ms": c.ms}
                        | ({"cible": c.target} if c.target else {}) for c in m.clues], ensure_ascii=False),
            source)).lastrowid
        conn.executemany("INSERT OR IGNORE INTO moment_elu VALUES (?, ?)",
                         [(moment_id, e) for e in dict.fromkeys(elus)])
    return len(moments)


def render(conn: sqlite3.Connection, seance_id: int) -> str:
    """Moments de la séance, du plus croustillant au moins croustillant, avec leurs indices."""
    videos = dict(conn.execute("SELECT id, youtube_id FROM video WHERE seance_id = ?", (seance_id,)).fetchall())
    moments = conn.execute("SELECT * FROM moment WHERE seance_id = ? ORDER BY score DESC, debut_ms",
                           (seance_id,)).fetchall()
    blocks = []
    if any(m["source"] == "transcription" for m in moments):
        blocks.append("Moments provisoires, d'après la transcription de la vidéo (en attendant le procès-verbal)")
    for m in moments:
        elus = [r[0] for r in conn.execute("""
            SELECT e.prenom || ' ' || e.nom || COALESCE(' (' || g.nom || ')', '')
            FROM moment_elu me JOIN elu e ON e.id = me.elu_id
            LEFT JOIN presence p ON p.elu_id = e.id AND p.seance_id = ? LEFT JOIN groupe g ON g.id = p.groupe_id
            WHERE me.moment_id = ? ORDER BY e.nom""", (seance_id, m["id"]))]
        lines = [f"{timecode(m['debut_ms'])} {m['titre']}  [score {m['score']:g}]"]
        if elus:
            lines.append("  Élus : " + ", ".join(elus))
        if m["video_id"] in videos:
            lines.append(f"  Vidéo : https://www.youtube.com/watch?v={videos[m['video_id']]}&t={m['debut_ms'] // 1000}s")
        for i in json.loads(m["indices"]):
            cible = f" → {i['cible']}" if i.get("cible") else ""
            where = f"PV p. {i['page_pv']}" if i["page_pv"] else f"vidéo {timecode(i['instant_ms'])}"
            lines.append(f"  - {where} ({i['type']}{cible}) : {i['texte'][:140]}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)
