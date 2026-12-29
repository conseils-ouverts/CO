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
   groupes. Nombre de paragraphes selon le nombre de délibérations, de dossiers marquants et la durée
   (voir nb_paragraphes).
   Les données officielles comprennent le sort des amendements (auteurs, résultat) et l'objet des
   vœux, lus dans les délibérations publiées.
Les noms de groupes que la transcription déforme de façon connue (DEFORMATIONS, « Ronson » pour
« Rhône et Saône ») sont rétablis avant le relevé des faits.
Consignes de neutralité aux deux temps (pas de jugement ni d'adjectif qui qualifie, positions
attribuées à une fonction ou à un groupe, critique et réponse rapportées ensemble, rien d'inventé).
Contrôles après rédaction : mots qui qualifient (INTERDITS) et groupes cités hors de la liste
officielle (« groupe Ronson », nom déformé par la transcription, ou parti cité à la place d'un groupe,
« Renaissance ») font réécrire le résumé ; un groupe inconnu encore cité après deux réécritures voit
sa phrase retirée. Une relecture par le modèle confronte ensuite chaque phrase aux faits et aux données
officielles : une position ou un vote non étayé fait réécrire la phrase, puis, en dernier recours, la retire.

Les faits de chaque extrait sont gardés en cache (donnees/seances/<instance>/<date>/resume/),
et le résumé n'est refait que si ses entrées ou les consignes ont changé (empreinte).
Sans modèle configuré (LLM_URL, LLM_CLE), l'étape est ignorée.
"""

import hashlib
import json
import logging
import re
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime

from ..flux import Contexte, EtapeIgnoree
from ..outils import collectivites, llm

TITRE = "Résumé de la séance"
NIVEAU = 1
log = logging.getLogger(__name__)

VERSION = 2                    # consignes des extraits : l'augmenter refait aussi le relevé des faits
VERSION_REDACTION = 6          # consignes du résumé : l'augmenter refait seulement la rédaction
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
- Attribution : quand la présidence donne la parole à un groupe (« trois minutes pour le groupe… »), ce qui suit est dit par ce groupe jusqu'à ce que la parole change. N'attribue à l'exécutif que ce que dit le président ou un vice-président qui présente ou répond. Si l'auteur d'un propos n'est pas certain, omets le propos. Désigne un groupe par son nom officiel (liste fournie), jamais par un parti ; un parti cité dans un débat n'est pas un groupe.
- La liste des élus par groupe sert seulement à reconnaître le groupe de l'orateur que la présidence appelle par son nom (souvent déformé : « Artaud » pour Arthaud) ; n'écris pas ces noms. Un élu non inscrit est « un élu non inscrit » ou « une élue non inscrite », jamais un groupe. Orateur non reconnu : ne l'attribue à aucun groupe.
- Distingue un vote annoncé par un groupe dans son explication de vote du résultat annoncé par la présidence.
- N'invente rien : aucun chiffre, nom ou résultat absent du texte ; dans le doute (mot mal reconnu), omets-le.
- Chaque fait : une phrase de 25 mots au plus, en français courant, avec l'instant [h:mm:ss] du paragraphe où il apparaît et le dossier en discussion (2 à 6 mots, ex. « stratégie économique », « vœu sur les finances ») ; si l'extrait ne permet pas de savoir quel dossier est en discussion, laisse le dossier vide.
- Un extrait sans fait important (pause, procédure) donne une liste vide.

Réponds uniquement en JSON : {{"points": [{{"instant": "h:mm:ss", "dossier": "...", "fait": "..."}}]}}"""

CONSIGNES_RESUME = """Tu écris le résumé d'une séance du Conseil de la Métropole de Lyon pour un site citoyen neutre, apolitique et factuel, lu par le grand public.
Tu reçois les faits relevés dans la transcription de la vidéo, dans l'ordre de la séance, et, quand elles sont publiées, des données officielles sur les délibérations (nombre, dossiers marquants, sort des amendements, vœux, résultats des votes par groupe).

Écris {consigne_paragraphes}, en prose, sans titre ni liste :
- les décisions prises, en commençant par les plus importantes pour les habitants (montants, effets concrets) ;
- les points clés des débats et les positions des groupes politiques ou de l'exécutif sur ces dossiers (pour, contre, abstention, arguments principaux) ;
- les annonces et faits de séance notables, s'il y en a.
Chaque paragraphe : 3 à 5 phrases, 110 mots au plus.

Règles :
- Neutralité : aucun jugement ni adjectif qui qualifie un débat, une décision ou une position (houleux, vif, tendu, polémique, ambitieux, historique, salué…), aucune intention prêtée ; verbes neutres pour rapporter une position (dit, estime, critique, demande, soutient, s'oppose, vote pour ou contre) ; équilibre entre les positions rapportées (une critique et sa réponse).
- Chaque position est attribuée à qui l'exprime : l'exécutif (le président, un vice-président) ou un groupe politique désigné par son nom officiel (liste fournie), jamais « la droite », « la gauche » ni le nom d'un élu. La transcription déforme parfois le nom des groupes : si tu ne peux pas rattacher avec certitude un groupe cité à un nom officiel, ne cite pas ce groupe. N'attribue une position, une proposition ou un vote à un groupe que si les faits ou les données officielles le disent explicitement.
- Les décisions sont prises par le Conseil (le président ne fait qu'annoncer le résultat). Les données officielles (résultats, auteurs et sort des amendements, votes par groupe) priment sur la transcription en cas de désaccord.
- Amendements : leurs auteurs et leur sort viennent des données officielles quand elles sont fournies ; ne dis pas que tous les amendements d'un groupe ont été rejetés si l'un a été adopté. Un vœu adopté est cité avec son objet.
- Un vote annoncé par un groupe (abstention, vote contre) n'est pas un vote constaté : écris que le groupe « a annoncé » son abstention. S'il coexiste avec une unanimité annoncée par la présidence, rapporte les deux sans les relier par « malgré » ni « mais ».
- Rattache chaque position, vote ou abstention au dossier sur lequel il a été exprimé : ne réunis pas dans une même phrase les positions prises sur des dossiers différents. Commenter un texte, le nuancer ou défendre une idée voisine n'est pas le soutenir ; « ne pas voter » ou « ne pas prendre part au vote » n'est pas s'abstenir. Les élus non inscrits ne forment pas un groupe.
- Un montant qui ne figure que dans l'intitulé d'un dossier ou dans une annonce est « annoncé » : ce n'est pas un budget voté.
- N'ajoute rien qui ne figure pas dans ce que tu reçois ; passé composé, français courant, sans jargon administratif ni sigle non expliqué.
- La reconnaissance vocale déforme certains noms : écris correctement une commune ou un lieu de la Métropole de Lyon seulement si tu es sûr de la correction, sinon ne le cite pas.

Réponds uniquement en JSON : {{"paragraphes": ["...", "..."]}}"""

CONSIGNES_RELECTURE = """Tu vérifies le résumé d'une séance du Conseil de la Métropole de Lyon. Tu reçois les faits et les données officielles dont il est tiré, puis le résumé, phrase par phrase.

Procède groupe par groupe et dossier par dossier : pour chaque groupe cité dans une phrase, cherche le fait qui porte le même groupe et le même dossier (entre crochets). Une abstention annoncée sur un dossier ne vaut pas pour un autre dossier.

Pour chaque phrase, contrôle chaque attribution : position, vote, abstention, amendement, annonce ou argument prêté à un groupe ou à l'exécutif, et le dossier concerné. Signale la phrase si une attribution n'est écrite dans aucun fait ni donnée officielle, concerne un autre dossier, ou va au-delà (une critique n'est pas une abstention, une annonce de vote n'est pas un résultat, l'abstention d'un groupe ne vaut pas pour un autre groupe cité dans la même phrase).
Signale aussi un montant présenté comme voté, prévu ou investi alors que seul l'intitulé d'un dossier ou une annonce le mentionne (il doit être dit « annoncé »).
Ne signale ni le style, ni une omission, ni une simple reformulation fidèle, ni un chiffre ou une décision confirmé par les données.

Réponds uniquement en JSON : {"erreurs": [{"phrase": <numéro>, "probleme": "ce qui n'est pas étayé, en une phrase"}]} (liste vide si tout est étayé)."""

# Mots qui qualifient au lieu de rapporter : leur présence fait réécrire le résumé (une fois).
INTERDITS = re.compile(r"\b(houleu\w*|vif|vive|vifs|vives|vivement|tendu\w*|polémique\w*|ambitieu\w*|historique\w*|"
                       r"salu\w*|dénon\w*|fustig\w*|s'indign\w*|regrettabl\w*|courageu\w*|brillant\w*|"
                       r"majeur\w*|déplor\w*|offensi(?:f|fs|ve|ves)|(?<!de )la droite|(?<!de )la gauche|l'extrême[ -](?:droite|gauche))\b", re.I)

# Verbes chargés remplacés par un équivalent neutre, quand la réécriture ne les a pas ôtés.
REMPLACEMENTS = [(re.compile(r"\bdénon(?:c|ç)(e|ent|é|ée|és|ées|er|ant|ait|aient)\b"), r"critiqu\1"),
                 (re.compile(r"\bdénonciations?\b"), "critique"),
                 # Abstentions annoncées puis unanimité prononcée : deux faits, sans « malgré ».
                 (re.compile(r"(à l['’]unanimité),? (?:malgré|en dépit d)(?:e)?s? ?(?:les )?abstentions annoncées par"),
                  r"\1 ; des abstentions avaient été annoncées par")]

# Noms de groupes que la reconnaissance vocale déforme de façon connue : {nom officiel: motifs}. Appliqué
# seulement aux séances où ce groupe existe. Un motif ambigu (« Renaissance », parti cité dans les débats)
# n'est reconnu qu'après « groupe ». À compléter au fil des séances.
def _c(consignes: str) -> str:
    """Consignes adaptées à la collectivité en cours (inchangées pour la Métropole de Lyon, dont les
    résumés gardent ainsi leur empreinte)."""
    c = collectivites.par_id(collectivites.courante())
    if c.historique:
        return consignes
    assemblee = f"du {c.assemblee} de {c.nom}"
    consignes = consignes.replace("du Conseil de la Métropole de Lyon", assemblee)
    consignes = consignes.replace("de la Métropole de Lyon", f"de {c.nom}")
    if c.nature == "ville":
        for a, b in (("le président, un vice-président", "le maire, un adjoint"),
                     ("le président ou un vice-président", "le maire ou un adjoint"),
                     ("l'exécutif (le président, un vice-président)", "l'exécutif (le maire, un adjoint)"),
                     ("(le président ne fait qu'annoncer le résultat)", "(le maire ne fait qu'annoncer le résultat)")):
            consignes = consignes.replace(a, b)
    return consignes


DEFORMATIONS = {
    "Rhône et Saône": [re.compile(r"\bRonsone?\b", re.I),
                       re.compile(r"(?<=\bgroupe )(?:Roussone|Ranson|Rohnsown|Rosson|Rondtsone|Renaissance|Hauts-de-Saône|"
                                  r"Rh?[oô]nn?e(?:-| et |-et-)Sa\w+)\b", re.I)],
}

# Partis cités à la place d'un groupe (sans le mot « groupe ») : contrôlés s'ils ne figurent dans aucun nom officiel.
PARTIS = re.compile(r"(?<![Ll]a )\b(Renaissance|LREM|La République en marche|Horizons|MoDem|LFI|La France insoumise|"
                    r"Les Républicains|Ronsone?)\b")

# Position de vote d'un groupe rédigée comme un constat → annonce (appliqué tant que le PV n'est pas publié).
VOTES_ANNONCES = [(re.compile(r"\bs['’]est abstenu(?:e)?\b"), "a annoncé son abstention"),
                  (re.compile(r"\bse sont abstenue?s\b"), "ont annoncé leur abstention"),
                  (re.compile(r"(?<!Conseil )(?<!métropolitain )\b(a|ont) voté (pour|contre)\b"), r"\1 annoncé un vote \2"),
                  (re.compile(r"(?<!Conseil )(?<!métropolitain )\b(a|ont) voté favorablement\b"), r"\1 annoncé un vote favorable")]

POSITIONS = {"contre": "contre", "abstention": "abstention", "ne_prend_pas_part": "ne prend pas part"}


@dataclass
class Extrait:
    video_id: int
    partie: int
    debut_ms: int
    fin_ms: int
    texte: str                  # paragraphes « [h:mm:ss] … »
    reperes: str = ""           # noms officiels des groupes et leurs élus, rappelés au modèle

    @property
    def empreinte(self) -> str:
        return _empreinte(VERSION, _c(CONSIGNES_EXTRAIT), self.reperes, self.texte)


@dataclass
class Fait:
    video_id: int
    partie: int
    instant_ms: int
    texte: str
    dossier: str = ""           # dossier en discussion, d'après l'extrait

    def __str__(self) -> str:
        return f"[{self.dossier}] {self.texte}" if self.dossier else self.texte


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


def retablir_groupes(texte: str, noms_groupes: list[str]) -> str:
    """Rétablit les noms de groupes déformés par la reconnaissance vocale (DEFORMATIONS)."""
    for nom, motifs in DEFORMATIONS.items():
        if nom in noms_groupes:
            for motif in motifs:
                texte = motif.sub(nom, texte)
    return texte


def extraits(conn, seance_id: int, noms_groupes: list[str], reperes: str = "") -> list[Extrait]:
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
        paragraphes = [[d, retablir_groupes(t, noms_groupes)] for d, t in paragraphes]
        courant: list[list] = []
        for p in paragraphes + [None]:
            if courant and (p is None or p[0] - courant[0][0] >= EXTRAIT_MS):
                out.append(Extrait(v["id"], v["partie"], courant[0][0], courant[-1][0],
                                   "\n".join(f"[{hms(d)}] {t}" for d, t in courant), reperes))
                courant = []
            if p is not None:
                courant.append(p)
    return out


def _points(ex: Extrait, texte: str, debut_ms: int, fin_ms: int, profondeur: int = 0) -> list[dict]:
    """Faits relevés par le modèle dans un extrait. Certains extraits font échouer le serveur à coup sûr
    (HTTP 502 à chaque essai, Toulouse Métropole 07/12/2023, extrait 3) : l'extrait est alors coupé en
    deux, deux fois au plus ; si un quart d'extrait échoue encore, l'erreur remonte (panne du serveur)."""
    noms = f"{ex.reperes}\n\n" if ex.reperes else ""
    try:
        rep = llm.appeler([{"role": "system", "content": _c(CONSIGNES_EXTRAIT)},
                           {"role": "user", "content": f"{noms}Extrait (partie {ex.partie}, de {hms(debut_ms)} à "
                                                       f"{hms(fin_ms)}) :\n{texte}"}],
                          essais=2 if profondeur < 2 else 4)
    except RuntimeError:
        lignes = texte.split("\n")
        if profondeur >= 2 or len(lignes) < 2:
            raise
        m = len(lignes) // 2
        milieu = lire_hms(lignes[m].split("]", 1)[0] + "]") or debut_ms
        log.info("   extrait de %s en échec : coupé en deux", hms(debut_ms))
        return (_points(ex, "\n".join(lignes[:m]), debut_ms, milieu, profondeur + 1)
                + _points(ex, "\n".join(lignes[m:]), milieu, fin_ms, profondeur + 1))
    points = rep.get("points") if isinstance(rep, dict) else None
    return [p for p in points or [] if isinstance(p, dict)][:FAITS_PAR_EXTRAIT]


def faits_extrait(ex: Extrait, cache_dir) -> list[Fait]:
    cache = cache_dir / f"{ex.empreinte}.json"
    if cache.exists():
        points = json.loads(cache.read_text())
    else:
        points = _points(ex, ex.texte, ex.debut_ms, ex.fin_ms)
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
        faits.append(Fait(ex.video_id, ex.partie, ms, texte, " ".join(str(p.get("dossier") or "").split())))
    return faits


SORT = re.compile(r"^(adopt|rejet|retir|irrecevable|sans objet|satisfait)", re.I)
NUMERO_AMENDEMENT = re.compile(r"^(?:(sous-amendement|amendement)\s*)?(?:n\s*°\s*)?\d+$", re.I)
VOEU = re.compile(r"Approuve le vœu présenté par (le groupe .+?|.+?) et intitulé\s*[\"«“]\s*(.+?)\s*[\"»”]\s*\.")


def sort_amendements(texte: str) -> list[str]:
    """Tableau « Sort des amendements » d'une délibération publiée (une cellule par ligne : numéro, un ou
    plusieurs auteurs, sort) → [« amendements de Rhône et Saône : 8, dont 1 adopté, 7 rejetés », …]."""
    debut = re.search(r"Sort des amendements\s*:", texte)
    if not debut:
        return []
    comptes: dict[tuple[str, str], dict[str, int]] = {}
    genre, auteurs = None, []
    for ligne in texte[debut.end():].splitlines():
        ligne = " ".join(ligne.split())
        if re.match(r"\d+\s*°\s*-", ligne):           # « 2° - Approuve… » : fin du tableau
            break
        if m := NUMERO_AMENDEMENT.match(ligne):
            genre, auteurs = (m.group(1) or "amendement").lower(), []
        elif SORT.match(ligne) and genre and auteurs:
            sorts = comptes.setdefault((genre, " et ".join(auteurs)), {})
            sorts[ligne.lower()] = sorts.get(ligne.lower(), 0) + 1
            genre, auteurs = None, []
        elif ligne and genre and not ligne.startswith("Métropole de Lyon - "):      # hors pied de page
            auteurs.append(ligne)
    out = []
    for (genre, auteur), sorts in comptes.items():
        detail = ", ".join(f"{n} {s}{'s' if n > 1 and not s.endswith('objet') else ''}" for s, n in sorts.items())
        out.append(f"{genre}s de {auteur} : {detail}")
    return out


def objet_voeu(texte: str) -> str | None:
    """« vœu du groupe X approuvé, intitulé « … » », quand la délibération publiée approuve un vœu."""
    m = VOEU.search(" ".join(texte.split()))
    return f"vœu présenté par {m.group(1)}, approuvé, intitulé « {m.group(2)} »" if m else None


def dossiers(conn, seance_id: int) -> tuple[int, int, list[str]]:
    """(nombre de délibérations, nombre de moments clés, description des dossiers marquants) :
    moments clés, votes partagés, dossiers débattus, amendés et vœux, avec le résultat, le sort des
    amendements et le vote des groupes."""
    officiels: dict[int, list[str]] = {}         # délibération → amendements et vœu, d'après son texte publié
    for delib, texte in conn.execute("""
            SELECT deliberation_id, texte FROM document WHERE seance_id = ? AND type = 'deliberation'
            AND deliberation_id IS NOT NULL AND texte IS NOT NULL""", (seance_id,)):
        infos = sort_amendements(texte)
        if voeu := objet_voeu(texte):
            infos.append(voeu)
        if infos:
            officiels[delib] = infos
    amendees = ",".join(str(int(i)) for i in officiels) or "NULL"
    nb = conn.execute("SELECT COUNT(*) FROM deliberation WHERE seance_id = ?", (seance_id,)).fetchone()[0]
    rows = conn.execute(f"""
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
               OR dd.libelle IN ('clive', 'majorite_nette') OR d.debattue = 1 OR d.id IN ({amendees}))
        ORDER BY cle DESC, dd.libelle = 'clive' DESC, dd.libelle = 'majorite_nette' DESC, d.id IN ({amendees}) DESC,
                 i.montant DESC, d.numero
        LIMIT ?""", (seance_id, MAX_DOSSIERS)).fetchall()
    nb_cles = conn.execute("SELECT COUNT(*) FROM moment_cle WHERE seance_id = ?", (seance_id,)).fetchone()[0]
    out = []
    for r in rows:
        titre = r["titre"] if len(r["titre"]) <= 220 else r["titre"][:217] + "…"
        infos = [f"thème : {r['theme']}"] if r["theme"] else []
        if r["montant"]:
            infos.append(f"montant engagé : {r['montant'] / 1e6:.1f} M€".replace(".", ","))
        elif re.search(r"\b(?:milliards?|millions?)\b|M€", titre):
            infos.append("montant cité dans l'intitulé : écrire « annonce mobiliser », pas « prévoit un investissement » "
                         "ni « budget »")
        resultat = r["resultat"] or {"adoptee": "adoptée", "rejetee": "rejetée", "retiree": "retirée"}.get(r["statut"])
        if resultat:
            infos.append(f"résultat : {resultat.rstrip('.')}")
        infos += officiels.get(r["id"], [])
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
                          AND m.collectivite_id = s.collectivite_id
            ORDER BY gp.nom""", (seance_id,))]
    return [n for n in noms if n and not _norm(n).replace("-", " ").startswith("non inscrit")]


def reperes_orateurs(conn, seance_id: int, noms_groupes: list[str]) -> str:
    """Noms officiels des groupes et élus de chacun à la date de la séance (référentiel des mandats)."""
    lignes = []
    if noms_groupes:
        lignes.append(f"Groupes politiques (noms officiels) : {' ; '.join(noms_groupes)}.")
    membres: dict[str, list[str]] = {}
    for groupe, nom in conn.execute("""
            SELECT gp.nom, e.nom FROM appartenance a
            JOIN groupe_politique gp ON gp.id = a.groupe_politique_id JOIN mandat m ON m.id = gp.mandat_id
            JOIN elu e ON e.id = a.elu_id JOIN seance s ON s.id = ?
            WHERE s.date >= m.installation AND (m.fin IS NULL OR s.date < m.fin) AND m.collectivite_id = s.collectivite_id
              AND (a.de IS NULL OR a.de <= s.date) AND (a.a IS NULL OR a.a >= s.date)
            ORDER BY gp.nom, e.nom""", (seance_id,)):
        membres.setdefault(groupe, []).append(nom)
    if membres:
        lignes.append("Élus par groupe :\n" + "\n".join(f"- {g} : {', '.join(n)}" for g, n in membres.items()))
    return "\n".join(lignes)


def votes_annonces(texte: str) -> str:
    """Sans votes officiels par groupe (avant le PV), une position de vote est une annonce, pas un constat."""
    for motif, remplacement in VOTES_ANNONCES:
        texte = motif.sub(remplacement, texte)
    return texte


def mots_qui_qualifient(paragraphes: list[str], noms_groupes: list[str]) -> list[str]:
    """Mots du lexique INTERDITS, hors des noms officiels de groupes (« Socialistes, la gauche sociale… »)."""
    out = set()
    for p in paragraphes:
        for nom in sorted(noms_groupes, key=len, reverse=True):
            p = re.sub(re.escape(nom), " ", p, flags=re.I)
        out |= {m.group(0).lower() for m in INTERDITS.finditer(p)}
    return sorted(out)


# Ce qui suit « groupe » sans désigner un groupe politique (« groupe de travail », « chaque groupe a… »)
# n'est contrôlé que si c'est un nom propre ou une étiquette partisane écrite en minuscules.
PARTISANS = re.compile(r"(communist|socialist|ecologist|insoumi|republicain|centrist|radica|libera|"
                       r"progressist|macronist|gaullist|souverainist|national|ecolo|droite|gauche)", re.I)
APRES_GROUPE = re.compile(r"\bgroupes?\s+(?i:(?:du|des|de\s+la|de|les?|la)\s+|(?:de\s+l|l|d)['’]\s*)*"
                          r"([\w’'-]+(?:\s+(?:et\s+|de\s+|du\s+)?[A-ZÉÈÊÀÂÎÔÛŒ][\w’'-]*){0,3})")


def _norm(texte: str) -> str:
    texte = unicodedata.normalize("NFKD", texte.replace("’", "'"))
    return "".join(c for c in texte if not unicodedata.combining(c)).lower()


def groupes_inconnus(paragraphes: list[str], noms_groupes: list[str]) -> list[str]:
    """Groupes cités après « groupe(s) » qui ne correspondent à aucun nom officiel (nom déformé par la
    transcription, comme « groupe Ronson », ou groupe d'un autre mandat). Un nom est reconnu par son
    premier mot significatif (« groupe Socialiste », « groupe écologiste ») ou par ses initiales (« RN »)."""
    tetes, sigles = set(), set()
    for nom in noms_groupes:
        mots = [m for m in re.findall(r"[\w']+", _norm(nom)) if m not in {"les", "le", "la", "l'"}]
        if mots:
            tetes.add(mots[0][:6])
        sigles.add("".join(m[0] for m in re.findall(r"\w+", nom) if m.lower() not in {"et", "de", "du", "des", "la", "le", "les"}).upper())
    out: list[str] = []
    for p in paragraphes:
        for m in APRES_GROUPE.finditer(p):
            cite = m.group(1)
            premier = cite.split()[0]
            if not (premier[:1].isupper() or PARTISANS.match(_norm(premier))):
                continue
            if _norm(premier)[:6] in tetes or premier.upper() in sigles:
                continue
            if cite not in out:
                out.append(cite)
        for m in PARTIS.finditer(p):
            if m.group(1) not in out and not any(_norm(m.group(1)) in _norm(nom) for nom in noms_groupes):
                out.append(m.group(1))
    return out


def _retirer_phrases(paragraphes: list[str], cites: list[str]) -> list[str]:
    """Dernier recours : retire les phrases qui contiennent l'un des textes cités (groupe inconnu et position
    qui lui est prêtée, ou phrase entière non étayée)."""
    out = []
    for p in paragraphes:
        phrases = DEBUT_PHRASE.split(p)
        gardees = [ph for ph in phrases if not any(c in ph for c in cites)]
        if gardees:
            out.append(" ".join(gardees))
    return out


DEBUT_PHRASE = re.compile(r"(?<=[.!?])\s+(?=[A-ZÉÈÊÀÂÎÔÛ«])")


def relire(entree: str, paragraphes: list[str]) -> list[tuple[str, str]]:
    """Phrases dont le modèle ne retrouve pas une attribution dans les faits ou les données officielles :
    [(phrase, problème)]."""
    phrases = [ph for p in paragraphes for ph in DEBUT_PHRASE.split(p)]
    rep = llm.appeler([{"role": "system", "content": _c(CONSIGNES_RELECTURE)},
                       {"role": "user", "content": f"{entree}\n\nRésumé à vérifier :\n"
                        + "\n".join(f"{k}. {ph}" for k, ph in enumerate(phrases, 1))}])
    out = []
    for e in (rep.get("erreurs") if isinstance(rep, dict) else None) or []:
        try:
            k = int(e["phrase"])
        except (KeyError, TypeError, ValueError):
            continue
        if 1 <= k <= len(phrases):
            out.append((phrases[k - 1], " ".join(str(e.get("probleme", "")).split())))
    return out


def nb_paragraphes(nb_deliberations: int, nb_cles: int, duree_ms: int) -> int:
    """1 à 4 paragraphes selon le nombre de délibérations et de dossiers marquants (moments clés), et
    selon la durée de la séance (seul critère avant leur publication, niveau 1)."""
    if nb_deliberations == 0:
        n = 1 if duree_ms < 90 * 60_000 else 2 if duree_ms < 4 * 3_600_000 else 3
    else:
        n = 1 if nb_deliberations <= 5 else 2 if nb_deliberations <= 40 else 3 if nb_deliberations <= 150 else 4
        n += nb_cles >= 10
        n = max(n, 3 if duree_ms >= 4 * 3_600_000 else 2 if duree_ms >= 90 * 60_000 else 1)
    return min(n, 4)


def rediger(titre: str, duree_ms: int, faits: list[Fait], nb: int, nb_cles: int, marquants: list[str],
            noms_groupes: list[str], votes_publies: bool = False) -> list[str]:
    n = nb_paragraphes(nb, nb_cles, duree_ms)
    consigne = "un paragraphe" if n == 1 else f"de 1 à {n} paragraphes (moins si la séance a peu de contenu)"
    entree = [f"{titre} (vidéo de {hms(duree_ms)}).",
              "Faits relevés dans la transcription, avec le dossier en discussion entre crochets :\n" + "\n".join(f"- {f}" for f in faits)]
    if nb:
        entree.append(f"Délibérations de la séance : {nb}, dont {nb_cles} repérées comme décisions à impact.")
    if marquants:
        entree.append("Dossiers marquants (données officielles) :\n" + "\n".join(marquants))
    if noms_groupes:
        entree.append("Groupes politiques (noms officiels) : " + " ; ".join(noms_groupes) + ".")
    if not votes_publies:
        entree.append("Les votes par groupe ne sont pas encore publiés : toute position de vote d'un groupe est une "
                      "annonce (« a annoncé son abstention », « a annoncé un vote favorable »).")
    messages = [{"role": "system", "content": _c(CONSIGNES_RESUME.format(consigne_paragraphes=consigne))},
                {"role": "user", "content": "\n\n".join(entree)}]
    # Meilleure version : d'abord le moins de groupes inconnus et de phrases non étayées, puis de mots qui qualifient.
    meilleur: tuple[tuple[int, int], list[str], list[str]] | None = None
    for essai in range(3):
        rep = llm.appeler(messages)
        paragraphes = [p[:1500] for p in (" ".join(x.split()) for x in _lire_paragraphes(rep)) if p][:n]
        for motif, remplacement in REMPLACEMENTS:
            paragraphes = [motif.sub(remplacement, p) for p in paragraphes]
        if not votes_publies:
            paragraphes = [votes_annonces(p) for p in paragraphes]
        mots = mots_qui_qualifient(paragraphes, noms_groupes)
        inconnus = groupes_inconnus(paragraphes, noms_groupes) if noms_groupes else []
        erreurs = relire("\n\n".join(entree), paragraphes) if paragraphes else []
        score = (len(inconnus) + len(erreurs), len(mots))
        if paragraphes and (meilleur is None or score < meilleur[0]):
            meilleur = (score, paragraphes, inconnus + [ph for ph, _ in erreurs])
        if paragraphes and not mots and not inconnus and not erreurs:
            break
        if essai == 2:
            break
        log.info("   réécriture demandée (%s)", ", ".join(mots + [f"groupe inconnu : {c}" for c in inconnus]
                                                            + [f"non étayé : {pb}" for _, pb in erreurs])
                 if paragraphes else "réponse sans paragraphe")
        time.sleep(PAUSE_S)
        relances = []
        if mots:
            relances.append(f"Réécris le résumé sans ces mots ni leurs équivalents, qui qualifient ou désignent mal "
                            f"les groupes : {', '.join(mots)}.")
        if inconnus:
            relances.append(f"Ces groupes ne figurent pas dans la liste officielle : {', '.join(inconnus)}. Remplace "
                            f"chacun par son nom officiel seulement s'il s'agit à coup sûr du même groupe ; sinon, "
                            f"retire la mention et la position, le vote ou l'amendement qui lui est attribué.")
        if erreurs:
            relances.append("Ces phrases prêtent une position, un vote ou un amendement que les faits et les données "
                            "ne disent pas ; corrige-les ou retire ce qui n'est pas étayé, sans changer le reste :\n"
                            + "\n".join(f"- « {ph} » : {pb}" for ph, pb in erreurs) + "\n")
        if not paragraphes:
            relances.append("Ta réponse ne contient pas de paragraphe exploitable.")
        messages += [{"role": "assistant", "content": json.dumps(rep, ensure_ascii=False)},
                     {"role": "user", "content": " ".join(relances) + ' Réponds uniquement en JSON : {"paragraphes": ["...", "..."]}'}]
    if not meilleur:
        return []
    (nb_fautes, nb_mots), paragraphes, fautifs = meilleur
    if nb_fautes:
        log.warning("   groupes hors liste officielle ou phrases non étayées : phrases retirées (%s)", " | ".join(fautifs))
        paragraphes = _retirer_phrases(paragraphes, fautifs)
    if nb_mots:
        log.warning("   mots qui qualifient encore présents : %d", nb_mots)
    return paragraphes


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
    noms_groupes = groupes(conn, seance_id)
    exs = extraits(conn, seance_id, noms_groupes, reperes_orateurs(conn, seance_id, noms_groupes))
    if not exs:
        raise EtapeIgnoree("pas encore de transcription de la vidéo (étape 4)")
    conf = llm.configuration()
    if conf is None:
        raise EtapeIgnoree("modèle de langue non configuré (LLM_URL, LLM_CLE : voir traitement/outils/llm.py)")
    nb, nb_cles, marquants = dossiers(conn, seance_id)
    empreinte = _empreinte(VERSION_REDACTION, _c(CONSIGNES_RESUME), nb, nb_cles, *marquants, *noms_groupes,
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
    votes = conn.execute("SELECT 1 FROM scrutin WHERE seance_id = ? LIMIT 1", (seance_id,)).fetchone()
    paragraphes = rediger(titre, sum(fin_par_video.values()), faits, nb, nb_cles, marquants, noms_groupes, bool(votes))
    if not paragraphes:
        raise RuntimeError("le modèle n'a renvoyé aucun paragraphe de résumé exploitable")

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
