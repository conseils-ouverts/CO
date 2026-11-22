"""Étape 10 — Résumé : quelques lignes neutres et factuelles sur la séance, chacune sourcée.

Entrées : texte horodaté de la vidéo (table sous_titre, étape 4 : sous-titres YouTube ou
transcription Whisper). Sorties : resume, resume_ligne (au plus 15 lignes, chacune rattachée à
l'instant de la vidéo d'où elle vient). Dès le niveau 1 : il suffit que la transcription existe.

Un modèle de langue (API compatible OpenAI, voir traitement/outils/llm.py) travaille en deux temps :
1. la vidéo est découpée en extraits de 30 min ; pour chacun, le modèle relève au plus
   6 faits datés (décisions, débats et positions exprimées, annonces) ;
2. à partir de tous ces faits, numérotés, il écrit le résumé : une phrase par ligne, chacune
   appuyée sur un fait, ce qui donne l'instant de la vidéo à citer comme source.
Consignes de neutralité aux deux temps (pas de jugement ni d'adjectif qui qualifie, positions
attribuées à qui les exprime, critique et réponse rapportées ensemble, rien d'inventé).

Les faits de chaque extrait sont gardés en cache (donnees/seances/<instance>/<date>/resume/),
et le résumé n'est refait que si le texte de la vidéo ou les consignes ont changé (empreinte).
Sans modèle configuré (LLM_URL, LLM_CLE), l'étape est ignorée.
"""

import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime

from ..flux import Contexte, EtapeIgnoree
from ..outils import llm

TITRE = "Résumé de la séance"
NIVEAU = 1
log = logging.getLogger(__name__)

VERSION = 1                    # à augmenter quand les consignes changent : tout est refait
EXTRAIT_MS = 30 * 60 * 1000
PARAGRAPHE_MS = 30 * 1000
FAITS_PAR_EXTRAIT = 6
MAX_LIGNES = 15
PAUSE_S = 1.0

CONSIGNES_EXTRAIT = f"""Tu prépares le résumé d'une séance du Conseil de la Métropole de Lyon pour un site citoyen neutre, apolitique et factuel.
Tu reçois un extrait de la transcription automatique de la vidéo (reconnaissance vocale : certains mots sont mal reconnus, et le nom des orateurs n'est pas indiqué). Chaque paragraphe commence par son instant [h:mm:ss].

Relève au plus {FAITS_PAR_EXTRAIT} faits importants de l'extrait, dans l'ordre :
- dossiers examinés et décisions prises (adoption, rejet, retrait, résultat d'un vote quand il est annoncé) ;
- sujets débattus, avec les positions exprimées, attribuées à qui les exprime : le président, un vice-président, un groupe politique nommé dans le texte ; ne nomme pas les élus (leurs noms sont souvent mal reconnus), désigne-les par leur fonction ou leur groupe ;
- annonces de l'exécutif, vœux et motions, incidents de séance (suspension, interruption).
Ignore l'appel, les procurations, les formules de politesse et les passages incompréhensibles.

Règles :
- Des faits seulement : aucun jugement, aucun adjectif qui qualifie (vif, houleux, polémique, ambitieux, historique…), aucune intention prêtée.
- Une critique rapportée s'accompagne de la réponse quand elle figure dans l'extrait.
- N'invente rien : aucun chiffre, nom ou résultat absent du texte ; dans le doute (mot mal reconnu), omets-le.
- Chaque fait : une phrase de 25 mots au plus, en français courant, avec l'instant [h:mm:ss] du paragraphe où il apparaît.
- Un extrait sans fait important (pause, procédure) donne une liste vide.

Réponds uniquement en JSON : {{"points": [{{"instant": "h:mm:ss", "fait": "..."}}]}}"""

CONSIGNES_RESUME = """Tu écris le résumé d'une séance du Conseil de la Métropole de Lyon pour un site citoyen neutre, apolitique et factuel, lu par le grand public.
Tu reçois les faits relevés dans la transcription de la vidéo, numérotés P1, P2…, dans l'ordre de la séance.

Écris le résumé en {min} à {max} lignes, dans l'ordre de la séance :
- une ligne = une phrase de 30 mots au plus, appuyée sur un seul fait dont tu donnes le numéro ;
- garde ce qui compte pour un habitant : principales décisions, sujets les plus débattus et positions exprimées, annonces ; laisse de côté la procédure et les dossiers secondaires ;
- neutralité : aucun jugement ni adjectif qui qualifie, aucune intention prêtée, chaque position attribuée à qui l'exprime (fonction ou groupe politique, jamais le nom d'un élu), équilibre entre les positions rapportées (une critique et sa réponse) ;
- n'ajoute rien qui ne figure pas dans les faits ; présent de narration, français courant, sans jargon administratif ni sigle non expliqué ;
- la reconnaissance vocale déforme certains noms : écris correctement une commune ou un lieu de la Métropole de Lyon seulement si tu es sûr de la correction, sinon ne le cite pas.

Réponds uniquement en JSON : {{"lignes": [{{"texte": "...", "point": "P1"}}]}}"""


@dataclass
class Extrait:
    video_id: int
    partie: int
    debut_ms: int
    fin_ms: int
    texte: str                  # paragraphes « [h:mm:ss] … »

    @property
    def empreinte(self) -> str:
        return _empreinte(VERSION, CONSIGNES_EXTRAIT, self.texte)


@dataclass
class Fait:
    video_id: int
    partie: int
    instant_ms: int
    texte: str


def _empreinte(*parts) -> str:
    return hashlib.sha1("\x1f".join(map(str, parts)).encode()).hexdigest()[:16]


def hms(ms: int) -> str:
    s = max(0, ms // 1000)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def lire_hms(texte: str) -> int | None:
    m = re.fullmatch(r"\[?\s*(?:(\d{1,2}):)?(\d{1,2}):(\d{2})\s*\]?", str(texte).strip())
    if not m:
        return None
    h, mi, s = int(m[1] or 0), int(m[2]), int(m[3])
    return ((h * 60 + mi) * 60 + s) * 1000


def extraits(conn, seance_id: int) -> list[Extrait]:
    """Texte de la vidéo en paragraphes d'environ 30 s, regroupés en extraits de 30 min par vidéo."""
    out: list[Extrait] = []
    videos = conn.execute("SELECT id, partie FROM video WHERE seance_id = ? ORDER BY partie", (seance_id,)).fetchall()
    for v in videos:
        paragraphes: list[list] = []          # [debut_ms, texte]
        for debut, texte in conn.execute("SELECT debut_ms, texte FROM sous_titre WHERE video_id = ? ORDER BY debut_ms",
                                         (v["id"],)):
            texte = " ".join(texte.split())
            if not texte:
                continue
            if paragraphes and debut - paragraphes[-1][0] < PARAGRAPHE_MS:
                paragraphes[-1][1] += " " + texte
            else:
                paragraphes.append([debut, texte])
        courant: list[list] = []
        for p in paragraphes + [None]:
            if courant and (p is None or p[0] - courant[0][0] >= EXTRAIT_MS):
                out.append(Extrait(v["id"], v["partie"], courant[0][0], courant[-1][0],
                                   "\n".join(f"[{hms(d)}] {t}" for d, t in courant)))
                courant = []
            if p is not None:
                courant.append(p)
    return out


def faits_extrait(ex: Extrait, cache_dir) -> list[Fait]:
    cache = cache_dir / f"{ex.empreinte}.json"
    if cache.exists():
        points = json.loads(cache.read_text())
    else:
        rep = llm.appeler([{"role": "system", "content": CONSIGNES_EXTRAIT},
                           {"role": "user", "content": f"Extrait (partie {ex.partie}, de {hms(ex.debut_ms)} à "
                                                       f"{hms(ex.fin_ms)}) :\n{ex.texte}"}])
        points = rep.get("points") if isinstance(rep, dict) else None
        points = [p for p in points or [] if isinstance(p, dict)][:FAITS_PAR_EXTRAIT]
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(points, ensure_ascii=False, indent=1))
        time.sleep(PAUSE_S)
    faits = []
    for p in points:
        texte = " ".join(str(p.get("fait", "")).split())
        if not texte:
            continue
        ms = lire_hms(p.get("instant", ""))
        if ms is None or not ex.debut_ms - 60_000 <= ms <= ex.fin_ms + PARAGRAPHE_MS:
            ms = ex.debut_ms             # instant absent ou hors de l'extrait : début de l'extrait
        faits.append(Fait(ex.video_id, ex.partie, ms, texte))
    return faits


def rediger(titre: str, duree_ms: int, faits: list[Fait], plusieurs_parties: bool) -> list[tuple[str, Fait]]:
    """Résumé (texte, fait qui le source) à partir des faits numérotés."""
    heures = duree_ms / 3_600_000
    maxi = max(5, min(MAX_LIGNES, round(heures * 2) + 4))
    consignes = CONSIGNES_RESUME.format(min=max(3, maxi // 2), max=maxi)
    liste = "\n".join(f"P{i} [{f'partie {f.partie}, ' if plusieurs_parties else ''}{hms(f.instant_ms)}] {f.texte}"
                      for i, f in enumerate(faits, 1))
    rep = llm.appeler([{"role": "system", "content": consignes},
                       {"role": "user", "content": f"{titre} (vidéo de {hms(duree_ms)}).\n\nFaits :\n{liste}"}])
    lignes = []
    for r in (rep.get("lignes") if isinstance(rep, dict) else None) or []:
        if not isinstance(r, dict):
            continue
        texte = " ".join(str(r.get("texte", "")).split())
        m = re.fullmatch(r"P?(\d+)", str(r.get("point", "")).strip())
        if texte and m and 1 <= int(m[1]) <= len(faits):
            lignes.append((texte[:400], faits[int(m[1]) - 1]))
    lignes = lignes[:MAX_LIGNES]
    return sorted(lignes, key=lambda x: (x[1].partie, x[1].instant_ms))   # ordre de la vidéo


def executer(ctx: Contexte) -> str:
    seance_id = ctx.seance_id()
    conn = ctx.conn
    exs = extraits(conn, seance_id)
    if not exs:
        raise EtapeIgnoree("pas encore de transcription de la vidéo (étape 4)")
    conf = llm.configuration()
    if conf is None:
        raise EtapeIgnoree("modèle de langue non configuré (LLM_URL, LLM_CLE : voir traitement/outils/llm.py)")
    modele = conf[2]
    empreinte = _empreinte(VERSION, CONSIGNES_RESUME, *(e.empreinte for e in exs))
    deja = conn.execute("SELECT empreinte FROM resume WHERE seance_id = ?", (seance_id,)).fetchone()
    if deja and deja["empreinte"] == empreinte:
        n = conn.execute("SELECT COUNT(*) FROM resume_ligne WHERE seance_id = ?", (seance_id,)).fetchone()[0]
        return f"résumé déjà à jour ({n} lignes)"

    cache_dir = ctx.dossier / "resume"
    faits: list[Fait] = []
    t0 = time.monotonic()
    for k, ex in enumerate(exs, 1):
        faits += faits_extrait(ex, cache_dir)
        log.info("   extrait %d/%d (partie %d, %s) : %d faits au total", k, len(exs), ex.partie, hms(ex.debut_ms),
                 len(faits))
    if not faits:
        raise EtapeIgnoree("aucun fait relevé dans la transcription")
    titre = conn.execute("SELECT titre FROM seance WHERE id = ?", (seance_id,)).fetchone()[0]
    fin_par_video: dict[int, int] = {}
    for e in exs:
        fin_par_video[e.video_id] = max(fin_par_video.get(e.video_id, 0), e.fin_ms)
    duree = sum(fin_par_video.values())
    lignes = rediger(titre, duree, faits, len({e.video_id for e in exs}) > 1)
    if not lignes:
        raise RuntimeError("le modèle n'a renvoyé aucune ligne de résumé exploitable")

    source = conn.execute("SELECT transcription FROM video WHERE seance_id = ? AND transcription IS NOT NULL "
                          "ORDER BY partie LIMIT 1", (seance_id,)).fetchone()
    with conn:
        conn.execute("DELETE FROM resume WHERE seance_id = ?", (seance_id,))
        conn.execute("INSERT INTO resume VALUES (?, ?, ?, ?, ?)", (
            seance_id, source[0] if source else "transcription", modele, empreinte,
            datetime.now().isoformat(timespec="seconds")))
        conn.executemany("INSERT INTO resume_ligne VALUES (?, ?, ?, ?, ?)",
                         [(seance_id, i, texte, f.video_id, f.instant_ms) for i, (texte, f) in enumerate(lignes, 1)])
    return (f"{len(lignes)} lignes d'après {len(faits)} faits relevés dans {len(exs)} extraits "
            f"({(time.monotonic() - t0) / 60:.0f} min)")


def render(conn, seance_id: int) -> str:
    rows = conn.execute("""SELECT r.texte, r.instant_ms, v.partie FROM resume_ligne r LEFT JOIN video v ON v.id = r.video_id
                           WHERE r.seance_id = ? ORDER BY r.ordre""", (seance_id,)).fetchall()
    if not rows:
        return "Pas encore de résumé (étape 10)."
    multi = len({r["partie"] for r in rows}) > 1
    return "\n".join(f"[{f'p{r['partie']} ' if multi else ''}{hms(r['instant_ms'] or 0)}] {r['texte']}" for r in rows)
