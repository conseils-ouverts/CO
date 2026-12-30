"""Étape 4 — Transcription : texte horodaté de la vidéo, repères, synchronisation avec le PV.

Entrées : vidéos en base (étape 2) ; sous-titres YouTube (video/<id>.fr-orig.json3, étape 1) ou
transcription locale Whisper (video/<id>.whisper-small.json) ; prises de parole du PV (étape 3).
Sorties : sous_titre (texte horodaté, quelle qu'en soit l'origine), video.transcription,
repere (annonces de dossier, de prise de parole et de résultat, tous niveaux) et, au niveau 3,
intervention_video (instant de chaque prise de parole du PV).

Origine du texte, par ordre de préférence :
1. sous-titres automatiques de YouTube (téléchargés à l'étape 1) ;
2. transcription Whisper déjà faite (cache) ;
3. transcription Whisper à faire : seulement avec l'option --transcrire (longue : ≈ 1 h 20 pour
   une séance sur le serveur), et si faster-whisper est installé.
Sans aucune des trois, l'étape est ignorée : la vidéo reste consultable, sans repères.

Repères (niveaux 1 et 2, en attendant le PV) : dans le texte, les annonces du président
« nous passons au rapport 3257 », « la parole est au groupe … », « adopté avec 90 voix
pour… ». Ils servent de chapitres provisoires (étape 6).

Synchronisation (niveau 3) :
1. On découpe en mots, normalisés, le texte du PV (dans l'ordre de la séance) et le texte
   horodaté de la vidéo.
2. Points d'ancrage : les suites de N mots qui n'apparaissent qu'une fois dans le PV et qu'une
   fois dans la vidéo.
3. On garde la plus longue chaîne d'ancrages dans le même ordre des deux côtés (les autres
   sont des coïncidences), puis on interpole l'instant des mots situés entre deux ancrages.

Le PV est une retranscription réécrite (hésitations supprimées, phrases corrigées) et le texte
de la vidéo une reconnaissance vocale imparfaite, mais des suites de quelques mots identiques
subsistent à peu près toutes les phrases : cela suffit pour caler chaque prise de parole à
quelques secondes près. La qualité est vérifiable avec l'heure de chaque scrutin.
"""

import bisect
import json
import logging
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from ..flux import Contexte, EtapeIgnoree
from ..outils import whisper
from ..outils.textes import cle
from ..sources import vodalys, youtube

TITRE = "Transcription (texte de la vidéo, repères, synchronisation)"
log = logging.getLogger(__name__)

NGRAM = 4
DOSSIER_WORDS = {"rapport", "rapports", "dossier", "dossiers", "deliberation", "deliberations"}
LIAISONS = {"numero", "numeros", "n", "et", "a", "au", "le", "la", "les"}
YEAR = re.compile(r"20\d\d")


@dataclass
class Word:
    key: str                     # mot normalisé (comparaisons)
    video_id: int | None = None
    ms: int | None = None
    raw: str = ""                # mot tel que transcrit (affichage des repères)


def caption_words(path: Path, video_id: int) -> list[Word]:
    """Mots des sous-titres json3, avec leur instant (début de l'évènement + décalage du mot)."""
    words = []
    for event in json.loads(path.read_text())["events"]:
        start = int(event.get("tStartMs", 0))
        for seg in event.get("segs") or []:
            raw = seg.get("utf8", "")
            for token in cle(raw).split():
                words.append(Word(token, video_id, start + int(seg.get("tOffsetMs", 0)), raw.strip()))
    return words


def whisper_words(segments: list[dict], video_id: int) -> list[Word]:
    words = []
    for s in segments:
        for debut, _, raw in s["mots"]:
            for token in cle(raw).split():
                words.append(Word(token, video_id, int(debut * 1000), raw))
    return words


def _unique_ngrams(keys: list[str]) -> dict[tuple, int]:
    grams = [tuple(keys[i:i + NGRAM]) for i in range(len(keys) - NGRAM + 1)]
    counts = Counter(grams)
    return {g: i for i, g in enumerate(grams) if counts[g] == 1}


def _longest_chain(pairs: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Plus longue sous-suite croissante des deux côtés (pairs triées par le premier indice)."""
    tails: list[int] = []        # dernier indice de sous-titre de chaque longueur de chaîne
    tails_idx: list[int] = []
    prev = [-1] * len(pairs)
    for k, (_, j) in enumerate(pairs):
        pos = bisect.bisect_left(tails, j)
        if pos == len(tails):
            tails.append(j)
            tails_idx.append(k)
        else:
            tails[pos] = j
            tails_idx[pos] = k
        prev[k] = tails_idx[pos - 1] if pos else -1
    chain, k = [], tails_idx[-1] if tails_idx else -1
    while k >= 0:
        chain.append(pairs[k])
        k = prev[k]
    return chain[::-1]


def anchors(pv: list[str], captions: list[Word]) -> list[tuple[int, int]]:
    """Couples (indice de mot du PV, indice de mot des sous-titres) sûrs et ordonnés."""
    pv_grams = _unique_ngrams(pv)
    cap_grams = _unique_ngrams([w.key for w in captions])
    pairs = sorted((i, cap_grams[g]) for g, i in pv_grams.items() if g in cap_grams)
    return _longest_chain(pairs)


def synchronise(conn: sqlite3.Connection, seance_id: int, captions: list[Word]) -> int:
    """Calcule intervention_video pour la séance à partir des mots horodatés de ses vidéos
    (dans l'ordre des parties). Renvoie le nombre de prises de parole placées."""
    conn.execute("DELETE FROM intervention_video WHERE intervention_id IN (SELECT i.id FROM intervention i "
                 "JOIN section s ON s.id = i.section_id WHERE s.seance_id = ?)", (seance_id,))
    interventions = conn.execute("""
        SELECT i.id, i.texte FROM intervention i JOIN section s ON s.id = i.section_id
        WHERE s.seance_id = ? AND i.type != 'didascalie' ORDER BY i.ordre""", (seance_id,)).fetchall()
    if not captions or not interventions:
        return 0

    pv: list[str] = []
    starts = []                                  # premier mot de chaque prise de parole
    for _, texte in interventions:
        starts.append(len(pv))
        pv += cle(texte).split()
    chain = anchors(pv, captions)
    if len(chain) < 2:
        log.warning("Synchronisation impossible : %d point d'ancrage", len(chain))
        return 0
    anchor_pv = [i for i, _ in chain]

    def locate(i: int) -> Word:
        """Mot des sous-titres correspondant au mot i du PV (interpolation entre ancrages)."""
        k = bisect.bisect_right(anchor_pv, i) - 1
        if k < 0:
            return captions[chain[0][1]]
        if k == len(chain) - 1 or chain[k][0] == i:
            return captions[chain[k][1]]
        (i0, j0), (i1, j1) = chain[k], chain[k + 1]
        j = j0 + round((i - i0) * (j1 - j0) / (i1 - i0))
        return captions[j]

    rows = []
    for n, (intervention_id, _) in enumerate(interventions):
        first, last = starts[n], (starts[n + 1] if n + 1 < len(starts) else len(pv)) - 1
        if last < first:
            continue
        begin, end = locate(first), locate(last)
        inside = bisect.bisect_right(anchor_pv, last) - bisect.bisect_left(anchor_pv, first)
        if begin.video_id != end.video_id:
            end = begin
        rows.append((intervention_id, begin.video_id, begin.ms, max(end.ms, begin.ms), inside))
    conn.executemany("INSERT INTO intervention_video VALUES (?, ?, ?, ?, ?)", rows)
    log.info("Vidéo synchronisée : %d points d'ancrage pour %d mots du PV, %d prises de parole placées "
             "(%d sans ancrage propre)", len(chain), len(pv), len(rows), sum(1 for r in rows if r[4] == 0))
    return len(rows)



def reperes(conn: sqlite3.Connection, seance_id: int, words: list[Word]) -> int:
    """Repères tirés de la transcription : annonce d'un dossier de la séance, d'une prise de
    parole, d'un résultat de vote. Renvoie leur nombre."""
    conn.execute("DELETE FROM repere WHERE seance_id = ?", (seance_id,))
    # Numéros de la séance, reconnus sans l'année et sans les zéros de tête (« 216 », « 0216 ») :
    # les derniers chiffres du numéro, quelle que soit sa forme (2026-0216, D_26_0216, DEL-26-0216, 26/216).
    numeros = {int(m.group(1)): (n, i) for n, i in conn.execute(
        "SELECT numero, id FROM deliberation WHERE seance_id = ?", (seance_id,))
        if (m := re.search(r"(\d+)\D*$", n))}
    keys = [w.key for w in words]
    rows = []

    def excerpt(i: int, n: int = 14) -> str:
        return " ".join(w.raw or w.key for w in words[i:i + n])

    for i, key in enumerate(keys):
        window = keys[i + 1:i + 9]
        if key in DOSSIER_WORDS:
            for tok in window:
                if tok.isdigit():
                    if YEAR.fullmatch(tok):
                        continue                              # « 2026 » dans « 2026-0216 »
                    if (n := int(tok)) in numeros:
                        rows.append((words[i].video_id, words[i].ms, "dossier", numeros[n][1], excerpt(i)))
                elif tok not in LIAISONS:
                    break
        elif key == "parole" and i >= 1 and keys[i - 1] == "la" and keys[i + 1:i + 2] == ["est"]:
            rows.append((words[i].video_id, words[i - 1].ms, "parole", None, excerpt(i - 1, 12)))
        elif key in ("adopte", "adoptee", "adoptes", "adoptees", "rejete", "rejetee") and (
                "voix" in window or "unanimite" in window):
            rows.append((words[i].video_id, words[i].ms, "vote", None, excerpt(i, 12)))
    # Une même annonce répétée à quelques secondes d'intervalle ne compte qu'une fois.
    kept, last = [], {}
    for r in sorted(rows, key=lambda r: (r[0], r[1])):
        key = (r[2], r[3])
        if key in last and r[1] - last[key] < 60_000:
            continue
        last[key] = r[1]
        kept.append(r)
    conn.executemany("INSERT INTO repere (seance_id, video_id, instant_ms, type, deliberation_id, texte) "
                     "VALUES (?, ?, ?, ?, ?, ?)", [(seance_id, *r) for r in kept])
    return len(kept)


def _video_words(ctx: Contexte, video_id: int, youtube_id: str, fichier: str | None,
                 flux: str | None = None) -> tuple[list[Word], list, str | None]:
    """(mots horodatés, lignes de sous-titres, origine) d'une vidéo, selon la meilleure source."""
    video_dir = ctx.dossier / "video"
    if subs := youtube.subtitles_file(video_dir, youtube_id):
        return caption_words(subs, video_id), youtube.read_subtitles(subs), "youtube"
    cache = whisper.cache_path(video_dir, youtube_id)
    if not cache.exists():
        # Transcription faite ailleurs avec un autre modèle (archives 2020-2026 : large-v3-turbo).
        cache = next(iter(sorted(video_dir.glob(f"{youtube_id}.whisper-*.json"))), cache)
    if not cache.exists() and ctx.options.get("transcrire") and fichier:
        if not whisper.available():
            log.warning("Transcription locale impossible : faster-whisper non installé (%s)", whisper.INSTALL_HINT)
        else:
            whisper.transcribe(ctx.settings.data_dir / fichier, cache)
    if not cache.exists() and ctx.options.get("transcrire") and flux and vodalys.est_vodalys(youtube_id):
        if not whisper.available():
            log.warning("Transcription locale impossible : faster-whisper non installé (%s)", whisper.INSTALL_HINT)
        else:
            vodalys.transcrire(video_dir, youtube_id, flux)     # piste audio téléchargée puis effacée
    if cache.exists():
        segments = whisper.read(cache)
        lines = [(int(s["debut"] * 1000), int(s["fin"] * 1000), s["texte"]) for s in segments]
        return whisper_words(segments, video_id), lines, cache.stem.split(".", 1)[1]
    return [], [], None


def executer(ctx: Contexte) -> str:
    seance_id = ctx.seance_id()
    conn = ctx.conn
    videos = conn.execute("SELECT id, youtube_id, fichier, flux FROM video WHERE seance_id = ? ORDER BY partie",
                          (seance_id,)).fetchall()
    if not videos:
        raise EtapeIgnoree("aucune vidéo pour cette séance")
    words: list[Word] = []
    n_lines, origins = 0, []
    # Transcriptions (parfois des heures de Whisper) avant d'écrire : la base n'est pas verrouillée pendant ce temps.
    textes = [(v, *_video_words(ctx, v["id"], v["youtube_id"], v["fichier"], v["flux"])) for v in videos]
    with conn:
        for v, w, lines, origin in textes:
            conn.execute("DELETE FROM sous_titre WHERE video_id = ?", (v["id"],))
            conn.executemany("INSERT INTO sous_titre (video_id, debut_ms, fin_ms, texte) VALUES (?, ?, ?, ?)",
                             [(v["id"], *line) for line in lines])
            conn.execute("UPDATE video SET transcription = ? WHERE id = ?", (origin, v["id"]))
            words += w
            n_lines += len(lines)
            origins.append(origin or "aucune")
        if not words:
            hint = "" if ctx.options.get("transcrire") else " (option --transcrire pour la transcription locale)"
            raise EtapeIgnoree(f"pas de texte pour la vidéo : ni sous-titres YouTube, ni transcription{hint}")
        n_reperes = reperes(conn, seance_id, words)
        has_pv = conn.execute("SELECT 1 FROM section WHERE seance_id = ? LIMIT 1", (seance_id,)).fetchone()
        placed = synchronise(conn, seance_id, words) if has_pv and ctx.niveau >= 3 else 0
    bilan = f"texte : {', '.join(origins)} ({n_lines} lignes), {n_reperes} repères"
    return bilan + (f", {placed} prises de parole du PV placées dans la vidéo" if has_pv and ctx.niveau >= 3
                    else " ; synchronisation avec le PV au niveau 3")
