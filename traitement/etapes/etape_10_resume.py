"""Étape 10 — Résumé : un à quatre paragraphes neutres et factuels sur la séance.

Entrées : texte horodaté de la vidéo (table sous_titre, étape 4 : sous-titres YouTube ou
transcription Whisper) ; dès qu'elles sont publiées, les délibérations (étape 2), leur classement
(5), leurs votes par groupe (PV, étape 3) et les moments clés (8). Sortie : table resume.
Dès le niveau 1 : il suffit que la transcription existe ; le résumé est refait aux niveaux
suivants, quand les délibérations puis les votes s'ajoutent.

Un modèle de langue (API compatible OpenAI, voir traitement/outils/llm.py) travaille en deux temps :
1. la vidéo est découpée en extraits de 30 min ; pour chacun, le modèle relève au plus
   6 faits (décisions, débats et positions exprimées, annonces) ;
2. à partir de ces faits et des dossiers marquants de la séance (moments clés, votes partagés,
   dossiers débattus), il écrit le résumé : les décisions, les points clés, les positions des
   groupes. Nombre de paragraphes selon le nombre de délibérations et de dossiers marquants
   (voir nb_paragraphes).
Consignes de neutralité aux deux temps (pas de jugement ni d'adjectif qui qualifie, positions
attribuées à une fonction ou à un groupe, critique et réponse rapportées ensemble, rien d'inventé).

Les faits de chaque extrait sont gardés en cache (donnees/seances/<instance>/<date>/resume/),
et le résumé n'est refait que si ses entrées ou les consignes ont changé (empreinte).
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

VERSION = 1                    # consignes des extraits : l'augmenter refait aussi le relevé des faits
VERSION_REDACTION = 4          # consignes du résumé : l'augmenter refait seulement la rédaction
EXTRAIT_MS = 30 * 60 * 1000
PARAGRAPHE_MS = 30 * 1000
FAITS_PAR_EXTRAIT = 6
MAX_DOSSIERS = 15              # dossiers marquants transmis au modèle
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
Tu reçois les faits relevés dans la transcription de la vidéo, dans l'ordre de la séance, et, quand elles sont publiées, des données officielles sur les délibérations (nombre, dossiers marquants, résultats des votes par groupe).

Écris {consigne_paragraphes}, en prose, sans titre ni liste :
- les décisions prises, en commençant par les plus importantes pour les habitants (montants, effets concrets) ;
- les points clés des débats et les positions des groupes politiques ou de l'exécutif sur ces dossiers (pour, contre, abstention, arguments principaux) ;
- les annonces et faits de séance notables, s'il y en a.
Chaque paragraphe : 3 à 5 phrases, 110 mots au plus.

Règles :
- Neutralité : aucun jugement ni adjectif qui qualifie un débat, une décision ou une position (houleux, vif, tendu, polémique, ambitieux, historique, salué…), aucune intention prêtée ; verbes neutres pour rapporter une position (dit, estime, critique, demande, soutient, s'oppose, vote pour ou contre) ; équilibre entre les positions rapportées (une critique et sa réponse).
- Chaque position est attribuée à qui l'exprime : l'exécutif (le président, un vice-président) ou un groupe politique désigné par son nom officiel (liste fournie), jamais « la droite », « la gauche » ni le nom d'un élu. La transcription déforme parfois le nom des groupes : si tu ne peux pas rattacher avec certitude un groupe cité à un nom officiel, ne cite pas ce groupe. N'attribue une position, une proposition ou un vote à un groupe que si les faits ou les données officielles le disent explicitement.
- Les décisions sont prises par le Conseil (le président ne fait qu'annoncer le résultat). Les données officielles (résultats, votes par groupe) priment sur la transcription en cas de désaccord.
- N'ajoute rien qui ne figure pas dans ce que tu reçois ; passé composé, français courant, sans jargon administratif ni sigle non expliqué.
- La reconnaissance vocale déforme certains noms : écris correctement une commune ou un lieu de la Métropole de Lyon seulement si tu es sûr de la correction, sinon ne le cite pas.

Réponds uniquement en JSON : {{"paragraphes": ["...", "..."]}}"""

# Mots qui qualifient au lieu de rapporter : leur présence fait réécrire le résumé (une fois).
INTERDITS = re.compile(r"\b(houleu\w*|vif|vive|vifs|vives|vivement|tendu\w*|polémique\w*|ambitieu\w*|historique\w*|"
                       r"salu\w*|dénon\w*|fustig\w*|s'indign\w*|regrettabl\w*|courageu\w*|brillant\w*|"
                       r"majeur\w*|déplor\w*|(?<!de )la droite|(?<!de )la gauche|l'extrême[ -](?:droite|gauche))\b", re.I)

# Verbes chargés remplacés par un équivalent neutre, quand la réécriture ne les a pas ôtés.
REMPLACEMENTS = [(re.compile(r"\bdénon(?:c|ç)(e|ent|é|ée|és|ées|er|ant|ait|aient)\b"), r"critiqu\1"),
                 (re.compile(r"\bdénonciations?\b"), "critique")]

POSITIONS = {"contre": "contre", "abstention": "abstention", "ne_prend_pas_part": "ne prend pas part"}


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


def dossiers(conn, seance_id: int) -> tuple[int, int, list[str]]:
    """(nombre de délibérations, nombre de moments clés, description des dossiers marquants) :
    moments clés, votes partagés et dossiers débattus, avec le résultat et le vote des groupes."""
    nb = conn.execute("SELECT COUNT(*) FROM deliberation WHERE seance_id = ?", (seance_id,)).fetchone()[0]
    rows = conn.execute("""
        SELECT d.id, d.numero, d.titre, d.statut, d.resultat, d.debattue, dd.libelle AS division,
               t.libelle AS theme, i.montant,
               EXISTS (SELECT 1 FROM moment_cle mc WHERE mc.deliberation_id = d.id) AS cle
        FROM deliberation d
        LEFT JOIN deliberation_division dd ON dd.deliberation_id = d.id
        LEFT JOIN deliberation_thematique dt ON dt.deliberation_id = d.id AND dt.principale = 1
        LEFT JOIN thematique t ON t.id = dt.thematique_id
        LEFT JOIN impact i ON i.deliberation_id = d.id
        WHERE d.seance_id = ?
          AND (EXISTS (SELECT 1 FROM moment_cle mc WHERE mc.deliberation_id = d.id)
               OR dd.libelle IN ('clive', 'majorite_nette') OR d.debattue = 1)
        ORDER BY cle DESC, dd.libelle = 'clive' DESC, dd.libelle = 'majorite_nette' DESC, i.montant DESC, d.numero
        LIMIT ?""", (seance_id, MAX_DOSSIERS)).fetchall()
    nb_cles = conn.execute("SELECT COUNT(*) FROM moment_cle WHERE seance_id = ?", (seance_id,)).fetchone()[0]
    out = []
    for r in rows:
        titre = r["titre"] if len(r["titre"]) <= 220 else r["titre"][:217] + "…"
        infos = [f"thème : {r['theme']}"] if r["theme"] else []
        if r["montant"]:
            infos.append(f"montant engagé : {r['montant'] / 1e6:.1f} M€".replace(".", ","))
        resultat = r["resultat"] or {"adoptee": "adoptée", "rejetee": "rejetée", "retiree": "retirée"}.get(r["statut"])
        if resultat:
            infos.append(f"résultat : {resultat.rstrip('.')}")
        groupes: dict[str, list[str]] = {}
        for g in conn.execute("""
                SELECT g.nom, sg.pour, sg.contre, sg.abstention, sg.ne_prend_pas_part
                FROM scrutin s JOIN scrutin_groupe sg ON sg.scrutin_id = s.id JOIN groupe g ON g.id = sg.groupe_id
                WHERE s.deliberation_id = ? AND s.objet NOT LIKE '%mendement%'
                ORDER BY s.ordre DESC""", (r["id"],)):
            for pos in POSITIONS:
                if g[pos] and g[pos] >= max(g["pour"], g["contre"], g["abstention"], g["ne_prend_pas_part"]):
                    groupes.setdefault(POSITIONS[pos], [])
                    if g["nom"] not in groupes[POSITIONS[pos]]:
                        groupes[POSITIONS[pos]].append(g["nom"])
        if groupes:
            infos.append("vote des groupes (les autres pour) : " + " ; ".join(f"{p} : {', '.join(n)}" for p, n in groupes.items()))
        out.append(f"- {r['numero']} « {titre} » ({' ; '.join(infos)})" if infos else f"- {r['numero']} « {titre} »")
    return nb, nb_cles, out


def groupes(conn, seance_id: int) -> list[str]:
    """Noms officiels des groupes politiques : ceux du PV de la séance (votes, présences), sinon ceux
    du mandat en cours à la date de la séance."""
    noms = [n for (n,) in conn.execute("""
        SELECT DISTINCT g.nom FROM groupe g WHERE g.id IN (
            SELECT groupe_id FROM presence WHERE seance_id = ?1
            UNION SELECT sg.groupe_id FROM scrutin_groupe sg JOIN scrutin s ON s.id = sg.scrutin_id WHERE s.seance_id = ?1)
        ORDER BY g.nom""", (seance_id,))]
    if not noms:
        noms = [n for (n,) in conn.execute("""
            SELECT gp.nom FROM groupe_politique gp JOIN mandat m ON m.id = gp.mandat_id
            JOIN seance s ON s.id = ? AND s.date >= m.installation AND (m.fin IS NULL OR s.date < m.fin)
            ORDER BY gp.nom""", (seance_id,))]
    return [n for n in noms if n and n.lower() != "non-inscrits"]


def mots_qui_qualifient(paragraphes: list[str], noms_groupes: list[str]) -> list[str]:
    """Mots du lexique INTERDITS, hors des noms officiels de groupes (« Socialistes, la gauche sociale… »)."""
    out = set()
    for p in paragraphes:
        for nom in sorted(noms_groupes, key=len, reverse=True):
            p = re.sub(re.escape(nom), " ", p, flags=re.I)
        out |= {m.group(0).lower() for m in INTERDITS.finditer(p)}
    return sorted(out)


def nb_paragraphes(nb_deliberations: int, nb_cles: int, duree_ms: int) -> int:
    """1 à 4 paragraphes selon le nombre de délibérations et de dossiers marquants (moments clés) ;
    avant leur publication (niveau 1), selon la durée de la séance."""
    if nb_deliberations == 0:
        n = 1 if duree_ms < 90 * 60_000 else 2 if duree_ms < 4 * 3_600_000 else 3
    else:
        n = 1 if nb_deliberations <= 5 else 2 if nb_deliberations <= 40 else 3 if nb_deliberations <= 150 else 4
        n += nb_cles >= 10
        n = max(n, 2 if duree_ms >= 90 * 60_000 else 1)
    return min(n, 4)


def rediger(titre: str, duree_ms: int, faits: list[Fait], nb: int, nb_cles: int, marquants: list[str],
            noms_groupes: list[str]) -> list[str]:
    n = nb_paragraphes(nb, nb_cles, duree_ms)
    consigne = "un paragraphe" if n == 1 else f"de 1 à {n} paragraphes (moins si la séance a peu de contenu)"
    entree = [f"{titre} (vidéo de {hms(duree_ms)}).",
              "Faits relevés dans la transcription :\n" + "\n".join(f"- {f.texte}" for f in faits)]
    if nb:
        entree.append(f"Délibérations de la séance : {nb}, dont {nb_cles} repérées comme décisions à impact.")
    if marquants:
        entree.append("Dossiers marquants (données officielles) :\n" + "\n".join(marquants))
    if noms_groupes:
        entree.append("Groupes politiques (noms officiels) : " + " ; ".join(noms_groupes) + ".")
    messages = [{"role": "system", "content": CONSIGNES_RESUME.format(consigne_paragraphes=consigne)},
                {"role": "user", "content": "\n\n".join(entree)}]
    meilleur: tuple[int, list[str]] | None = None          # (nombre de mots qui qualifient, paragraphes)
    for essai in range(3):
        rep = llm.appeler(messages)
        paragraphes = [p[:1500] for p in (" ".join(x.split()) for x in _lire_paragraphes(rep)) if p][:n]
        for motif, remplacement in REMPLACEMENTS:
            paragraphes = [motif.sub(remplacement, p) for p in paragraphes]
        mots = mots_qui_qualifient(paragraphes, noms_groupes)
        if paragraphes and (meilleur is None or len(mots) < meilleur[0]):
            meilleur = (len(mots), paragraphes)
        if paragraphes and not mots:
            break
        if essai == 2:
            break
        log.info("   réécriture demandée (%s)", ", ".join(mots) if mots else "réponse sans paragraphe")
        time.sleep(PAUSE_S)
        relance = (f"Réécris le résumé sans ces mots ni leurs équivalents, qui qualifient ou désignent mal les groupes : "
                    f"{', '.join(mots)}." if mots else "Ta réponse ne contient pas de paragraphe exploitable.")
        messages += [{"role": "assistant", "content": json.dumps(rep, ensure_ascii=False)},
                     {"role": "user", "content": relance + ' Réponds uniquement en JSON : {"paragraphes": ["...", "..."]}'}]
    if meilleur and meilleur[0]:
        log.warning("   mots qui qualifient encore présents : %d", meilleur[0])
    return meilleur[1] if meilleur else []


def _lire_paragraphes(rep) -> list[str]:
    """Paragraphes de la réponse : clé « paragraphes », sinon la première liste de textes, sinon un texte."""
    if not isinstance(rep, dict):
        return []
    valeurs = [rep.get("paragraphes"), *rep.values()]
    for v in valeurs:
        if isinstance(v, list) and any(isinstance(x, str) and x.strip() for x in v):
            return [x for x in v if isinstance(x, str)]
    for v in valeurs:
        if isinstance(v, str) and v.strip():
            return v.split("\n\n")
    return []


def executer(ctx: Contexte) -> str:
    seance_id = ctx.seance_id()
    conn = ctx.conn
    exs = extraits(conn, seance_id)
    if not exs:
        raise EtapeIgnoree("pas encore de transcription de la vidéo (étape 4)")
    conf = llm.configuration()
    if conf is None:
        raise EtapeIgnoree("modèle de langue non configuré (LLM_URL, LLM_CLE : voir traitement/outils/llm.py)")
    nb, nb_cles, marquants = dossiers(conn, seance_id)
    noms_groupes = groupes(conn, seance_id)
    empreinte = _empreinte(VERSION_REDACTION, CONSIGNES_RESUME, nb, nb_cles, *marquants, *noms_groupes,
                           *(e.empreinte for e in exs))
    deja = conn.execute("SELECT empreinte FROM resume WHERE seance_id = ?", (seance_id,)).fetchone()
    if deja and deja["empreinte"] == empreinte:
        raise EtapeIgnoree("résumé déjà à jour")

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
    paragraphes = rediger(titre, sum(fin_par_video.values()), faits, nb, nb_cles, marquants, noms_groupes)
    if not paragraphes:
        raise RuntimeError("le modèle n'a renvoyé aucun paragraphe de résumé exploitable")

    votes = conn.execute("SELECT 1 FROM scrutin WHERE seance_id = ? LIMIT 1", (seance_id,)).fetchone()
    source = "transcription" + (", délibérations" if nb else "") + (", votes" if votes else "")
    with conn:
        conn.execute("INSERT OR REPLACE INTO resume VALUES (?, ?, ?, ?, ?, ?)", (
            seance_id, "\n\n".join(paragraphes), source, conf[2], empreinte,
            datetime.now().isoformat(timespec="seconds")))
    return (f"{len(paragraphes)} paragraphe(s) d'après {len(faits)} faits ({len(exs)} extraits) et "
            f"{len(marquants)} dossiers marquants ({(time.monotonic() - t0) / 60:.0f} min)")


def render(conn, seance_id: int) -> str:
    row = conn.execute("SELECT texte, source FROM resume WHERE seance_id = ?", (seance_id,)).fetchone()
    return f"{row['texte']}\n\n(d'après : {row['source']})" if row else "Pas encore de résumé (étape 10)."
