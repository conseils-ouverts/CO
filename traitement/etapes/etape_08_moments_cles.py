"""Étape 8 — Moments clés : les décisions à impact de la séance, placées dans la vidéo.

Entrées : délibérations publiées et leur texte (étape 2), presse en ligne (Google Actualités,
flux RSS sans clé), repères de dossier (étape 4) ou, au niveau 3, PV synchronisé (étapes 3-4).
Sorties : article, impact (une ligne par délibération), moment_cle ; cache des recherches de
presse dans presse/<numero>-<empreinte>.xml (dossier de la séance).

Trois axes, évalués pour chaque délibération :
- communication : articles de presse locale qui en parlent, entre 45 jours avant et 30 jours
  après la séance ; « fait débat » quand un titre emploie le vocabulaire de la controverse
  (discorde, critique, polémique, dénonce…). Les sites de la Métropole et de la Ville ne sont
  pas comptés : on mesure l'écho, pas la communication institutionnelle. Pas de recherche pour
  les désignations de représentants (la presse y parle de l'organisme, pas de la décision) ;
- symbolique : enjeu de transparence et de fonctionnement démocratique, lu dans le titre
  (indemnités des élus, délégations au président, cabinet, Chambre régionale des comptes,
  participation citoyenne, déontologie…) ;
- budget : plus gros montant engagé dans le dispositif (ce qui suit « DÉLIBÈRE »), pas dans
  l'exposé des motifs, qui cite souvent des enveloppes d'ensemble (19,5 Md€ pour le SERM).
Une délibération devient un moment clé dès qu'un axe dépasse son seuil (réglables ci-dessous).
Limite connue : la pertinence d'un article est jugée sur son seul titre (mots du sujet en
commun) ; des articles sur le même lieu ou le même public peuvent passer. D'où des seuils de
communication exigeants (plusieurs articles) et la liste des articles toujours affichée.

Comme les moments crousti : moments clés provisoires au niveau 2 (instant d'après les repères
de la transcription), remplacés par les définitifs dès que le PV est importé (instant exact du
point de l'ordre du jour quand le PV est synchronisé avec la vidéo). La presse est relue tant que la fenêtre de 30 jours après
la séance n'est pas close ; au-delà, le cache fait foi.
"""

import glob
import hashlib
import json
import logging
import re
import sqlite3
import time
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path

from ..flux import Contexte, EtapeIgnoree
from ..outils import reseau
from ..outils.textes import cle
from .etape_06_chapitrage import _is_voeu, short_title

TITRE = "Moments clés (décisions à impact)"
NIVEAU = 2

log = logging.getLogger(__name__)

# Presse.
GOOGLE_NEWS = "https://news.google.com/rss/search"
JOURS_AVANT, JOURS_APRES = 45, 30
PAUSE_S = 1.0                       # entre deux requêtes
MOTS_REQUETE = 8
SEUIL_ARTICLES = 5                  # axe communication : au moins 5 articles…
SEUIL_ARTICLES_DEBAT = 3            # … ou 3, dont un qui fait état d'un débat
DEBAT = re.compile(
    r"d[ée]bat|discorde|pol[ée]mi|controvers|critiqu|col[èe]re|d[ée]non[cç]|fustig|regrett|insurg|contest"
    r"|opposition|s.oppos|fronde|toll[ée]|inqui[ée]t|grogne|bataille|bras de fer|accus|clash|tacl|rupture"
    r"|scandal|r[ée]action|p[ée]tition|recours|manifest|mobilis|vent debout|crisp|tension|houleu"
    r"|passe d.armes|charge contre|d[ée]plor|enterre|d[ée]tricot", re.I)
MEDIAS_LOCAUX = {"mesinfos", "tribune de lyon", "le progres"}
SOURCES_EXCLUES = {"metropole de lyon", "grand lyon", "grandlyon com", "ville de lyon"}   # communication institutionnelle
# Autres villes : presse locale et sites des collectivités (exclus comme ceux de Lyon).
MEDIAS_PAR_VILLE = {
    "Lyon": MEDIAS_LOCAUX | {"lyon capitale", "rue89lyon", "lyon mag", "actu lyon"},
    "Lille": {"la voix du nord", "lavoixdunord fr", "actu lille", "lille actu", "mediacites", "metropolitain",
              "nord eclair", "france 3 hauts de france", "20 minutes lille"},
    "Nantes": {"ouest france", "presse ocean", "actu nantes", "nantes actu", "mediacites", "france 3 pays de la loire",
               "20 minutes nantes", "kostar"},
    "Toulouse": {"la depeche", "la depeche du midi", "actu toulouse", "toulouse actu", "le journal toulousain",
                 "mediacites", "france 3 occitanie", "20 minutes toulouse", "voix du midi"},
}
EXCLUES_PAR_VILLE = {
    "Lille": {"metropole europeenne de lille", "mel", "lillemetropole fr", "ville de lille", "lille fr"},
    "Nantes": {"nantes metropole", "ville de nantes", "nantes fr", "metropole nantes fr"},
    "Toulouse": {"toulouse metropole", "mairie de toulouse", "toulouse fr", "metropole toulouse fr"},
}
PAUSE_AUTRES_S = 3.0                # autres collectivités : au ralenti (choix du 2026-12-16)
_bloque = {"presse": False}         # Google a refusé : plus de requête jusqu'à la fin du traitement
COMMUNES_SEP = r"\s+-\s+|[,;]"         # deliberation.communes : « Craponne - Lyon 3ème - … »
NON_PROPRES = {"lyon", "metropole", "etat", "conseil", "president", "presidente", "chambre", "region",
               "departement", "france", "republique", "ville", "ministere", "europe", "lyonnais", "lyonnaise",
               "auvergne rhone alpes", "auvergne", "rhone", "un", "une", "commission",
               "lille", "nantes", "toulouse", "europeenne", "maire", "mairie", "municipal", "municipale"}
VIDES = set("""le la les l un une des de du d et ou a au aux en dans sur pour par avec sans entre vers sous son sa
ses leur leurs ce cet cette ces qui que dont n no numero nos metropole metropolitain metropolitaine lyon approbation
individualisation autorisation programme partielle totale attribution subvention subventions avenant convention
conventions designation designations representant representants modification modifications adoption fixation
lancement principe recours procedure prise decision decisions compte rendu rapport annee exercice periode operation
operations dossier projet projets participation travaux contrat marche marches autorisations signature demande acte
actes mise oeuvre plan relatif relative relatives relatifs titre fonctionnement investissement euros commune communes
association associations eme er cadre global globale generale general dispositif dispositifs montant montants
financement financements deliberation plus presentation provisoire nouvelle nouveau etat complementaire
complementaires tous toutes ville concernant portant suite auvergne rhone alpes conseil conseils administration
assemblee assemblees generales comite comites syndical departemental departementale membre membres titulaire
titulaires suppleant suppleants organisme organismes
lille lillois lilloise nantes nantais nantaise toulouse toulousain toulousaine europeenne municipal municipale
municipaux maire mairie adjoint adjointe delegation delegations pouvoir pouvoirs mises disposition personnel
personnes""".split())
# Désignations de représentants : la presse parle de l'organisme (musée, festival), pas de la décision.
SANS_PRESSE = {"designation"}

# Symbolique : transparence et fonctionnement démocratique, d'après le titre.
SYMBOLIQUE = [
    (re.compile(r"indemnit\w* de fonction|indemnités? des élus|statut de l['’]élu|frais de (?:représentation|mission)"
                r"|formation des élus|droit à la formation", re.I), "moyens et indemnités des élus"),
    (re.compile(r"règlement intérieur|groupes? politiques?|droit d['’]expression", re.I), "règles du débat démocratique"),
    (re.compile(r"délégations? d['’]attributions?|délégation de pouvoirs?", re.I), "pouvoirs délégués à l'exécutif"),
    (re.compile(r"collaborat\w+ de cabinet|\bcabinet\b", re.I), "cabinet de l'exécutif"),
    (re.compile(r"Chambre régionale des comptes|rapport d['’]observations", re.I), "contrôle de la gestion (CRC)"),
    (re.compile(r"déontolog|transparence|éthique|probité|lanceurs? d['’]alerte|conflits? d['’]intérêts?"
                r"|open data|données publiques", re.I), "transparence et déontologie"),
    (re.compile(r"participation citoyenne|budget participatif|concertation|consultation (?:publique|citoyenne)"
                r"|référendum|pétition|droit d['’]interpellation|conseil de développement|convention citoyenne"
                r"|assemblée citoyenne|démocratie", re.I), "participation des habitants"),
]

# Budget.
SEUIL_MONTANT = 10_000_000          # 10 M€ engagés…
TOP_SEANCE, PLANCHER_TOP = 3, 1_000_000   # … ou l'un des 3 plus gros montants de la séance (≥ 1 M€)
MONTANT = re.compile(r"(\d{1,3}(?:[   .]\d{3})+(?:,\d+)?|\d+(?:,\d+)?)\s*"
                     r"(?:(milliards?|millions?|Md|M)\s*(?:d['’]\s*)?)?(?:€|euros?\b|EUR\b)", re.I)
DELIBERE = re.compile(r"D\s*[ÉE]\s*L\s*I\s*B\s*[ÈE]\s*R\s*E\b")
MONTANT_UNITAIRE = re.compile(r"\s*(?:TTC|HT|net)?\s*(?:/|par )\s*(?:an|élève|habitant|mois|m²?|jour|heure|nuit)\b",
                              re.I)

# Montant d'une décision antérieure, seulement rappelé (« individualisée le 17 mars 2025 pour un montant de… »).
RAPPEL = re.compile(r"(?:individualisée|votée|adoptée|approuvée|autorisée)s?,? (?:le|par)\b[^.;]{0,80}$", re.I)
# Recette (« 26 000 000 € en recettes ») : ce n'est pas une dépense de la Métropole.
RECETTE = re.compile(r"\s*(?:TTC|HT)?\s*(?:en|de) recettes?", re.I)

AXES = {"communication": "Écho médiatique", "symbolique": "Enjeu démocratique", "budget": "Enjeu budgétaire"}


# ── Budget ────────────────────────────────────────────────────────────────────

def _euros(m: re.Match) -> float:
    n = float(re.sub(r"[   .]", "", m.group(1)).replace(",", "."))
    unit = (m.group(2) or "").lower()
    return n * (1e9 if unit.startswith(("milliard", "md")) else 1e6 if unit.startswith(("million", "m")) else 1)


def montant_engage(texte: str) -> tuple[float, str] | None:
    """Plus gros montant du dispositif de la délibération (après « DÉLIBÈRE »), avec son extrait.
    Les montants unitaires (« par élève », « /an ») et les rappels de décisions antérieures
    (enveloppe d'un programme déjà voté) sont ignorés."""
    marks = list(DELIBERE.finditer(texte or ""))
    if not marks:
        return None
    dispositif = texte[marks[-1].end():]
    found = [(_euros(m), m) for m in MONTANT.finditer(dispositif)
             if not MONTANT_UNITAIRE.match(dispositif[m.end():m.end() + 25])
             and not RAPPEL.search(dispositif[max(0, m.start() - 120):m.start()])
             and not RECETTE.match(dispositif[m.end():m.end() + 30])]
    if not found:
        return None
    value, m = max(found, key=lambda f: f[0])
    extrait = dispositif[max(0, m.start() - 140):m.end() + 20].replace("\n", " ").strip()
    return value, "…" + extrait + "…"


# ── Presse ────────────────────────────────────────────────────────────────────

def _racine(mot: str) -> str:
    k = cle(mot).replace(" ", "")
    return re.sub(r"(?:es|s|x|e)$", "", k) if len(k) > 4 else k


def _meme_mot(a: str, b: str) -> bool:
    """Même mot, aux terminaisons près (« routier » / « routiere », « universit » / « universite »)."""
    return a == b or (min(len(a), len(b)) >= 6 and (a.startswith(b) or b.startswith(a)))


def _segments(titre: str, communes: str | None) -> list[str]:
    """Segments du titre (séparés par « - »), sans la liste des communes concernées."""
    known = {cle(c) for c in re.split(COMMUNES_SEP, communes or "") if c.strip()}

    def is_communes(s: str) -> bool:
        parts = [cle(p) for p in re.split(r",| et ", s) if p.strip()]
        return bool(parts) and all(p in known or re.match(r"lyon \d", p) for p in parts)

    return [s.strip() for s in titre.split(" - ") if s.strip() and not is_communes(s.strip())]


def mots_cles(titre: str, communes: str | None) -> tuple[list[str], set[str]]:
    """Mots du sujet pour la requête (dans l'ordre du titre, sigles compris) et, parmi eux, les
    noms propres qu'un article doit citer (« Couzon », « Perrache ») ; les sigles (« RSJ »)
    n'en font pas partie : la presse dit souvent la chose en toutes lettres."""
    words, names, acronyms = [], set(), []
    for segment in _segments(titre, communes):
        for k, w in enumerate(re.findall(r"[\wÀ-ÿ’'-]+", segment)):
            w = re.sub(r"^[dlDLjJnNsS][’']", "", w)
            key = cle(w)
            acronym = len(w) >= 2 and w.isupper() and not any(ch.isdigit() for ch in w)
            if ((len(key) < 4 and not acronym) or all(part in VIDES for part in key.split())
                    or any(ch.isdigit() for ch in key)
                    or w in words or w in acronyms):
                continue
            if acronym:
                acronyms.append(w)
            elif len(words) < MOTS_REQUETE:
                words.append(w)
                if k > 0 and w[0].isupper() and key not in NON_PROPRES:
                    names.add(_racine(w))
    return words + acronyms[:2], names


def _fenetre(jour: date) -> tuple[date, date]:
    return jour - timedelta(days=JOURS_AVANT), jour + timedelta(days=JOURS_APRES)


def _rss(session, dossier: Path, numero: str, mots: list[str], jour: date, ville: str = "Lyon",
         pause: float = PAUSE_S, hors_ligne: bool = False) -> bytes | None:
    """Résultats Google Actualités, gardés dans presse/<numero>-<empreinte de la requête>.xml : le
    cache est relu tant que la fenêtre après la séance est ouverte, et refait si la requête change."""
    debut, fin = _fenetre(jour)
    q = f"({' OR '.join(mots)}) {ville} after:{debut.isoformat()} before:{(fin + timedelta(days=1)).isoformat()}"
    prefixe = re.sub(r'[^\w.-]', '_', numero)
    cache = dossier / f"{prefixe}-{hashlib.sha1(q.encode()).hexdigest()[:8]}.xml"
    if hors_ligne:      # --sans-presse : aucune requête, les résultats déjà téléchargés (requête d'alors)
        if cache.exists():
            return cache.read_bytes()
        anciens = sorted(dossier.glob(f"{glob.escape(prefixe)}-*.xml"), key=lambda f: f.stat().st_mtime)
        return anciens[-1].read_bytes() if anciens else None
    if cache.exists():
        fait_le = date.fromtimestamp(cache.stat().st_mtime)
        if fait_le > fin or fait_le == date.today():
            return cache.read_bytes()
    if _bloque["presse"]:
        raise RuntimeError("Google Actualités a refusé une requête précédente : presse suspendue")
    r = session.get(GOOGLE_NEWS, params={"q": q, "hl": "fr", "gl": "FR", "ceid": "FR:fr"}, timeout=reseau.TIMEOUT)
    if r.status_code in (403, 429, 503) or b"<rss" not in r.content[:500]:
        _bloque["presse"] = True
        log.warning("Google Actualités refuse les requêtes (HTTP %s) : presse suspendue pour ce traitement.",
                    r.status_code)
        raise RuntimeError(f"Google Actualités : HTTP {r.status_code}")
    r.raise_for_status()
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(r.content)
    time.sleep(pause)
    return r.content


def articles(rss: bytes, mots: list[str], propres: set[str], communes: str | None,
             frequence: Counter, n_titres: int, ville: str = "Lyon") -> list[dict]:
    """Articles pertinents : presse locale, au moins deux mots du sujet dans le titre, dont un nom
    propre du titre s'il y en a, sinon un mot rare parmi les titres de délibérations."""
    racines = {_racine(m) for m in mots}
    rare = max(3, n_titres // 50)
    lieux = [cle(c) for c in re.split(COMMUNES_SEP, communes or "") if len(c.strip()) > 3]
    found = []
    for item in ET.fromstring(rss).findall(".//item"):
        titre, media = item.findtext("title") or "", item.findtext("source") or ""
        titre = re.sub(rf"\s+-\s+{re.escape(media)}$", "", titre) if media else titre
        t, src = cle(titre).replace(" ", ""), cle(media)
        tokens = {_racine(re.sub(r"^[dlDLjJnNsS][’']", "", w)) for w in re.findall(r"[\wÀ-ÿ’'-]+", titre)}
        exclues = SOURCES_EXCLUES | EXCLUES_PAR_VILLE.get(ville, set())
        if src in exclues or src.replace(" ", "") in {x.replace(" ", "") for x in exclues}:
            continue
        v = cle(ville).replace(" ", "")
        if not (v in t or "metropole" in t or v in src or src in MEDIAS_PAR_VILLE.get(ville, MEDIAS_LOCAUX)
                or any(l.replace(" ", "") in t for l in lieux)):
            continue
        hits = {r for r in racines if any(_meme_mot(r, tok) for tok in tokens)}
        if len(hits) < min(2, len(racines)):
            continue
        if propres:
            if not hits & propres:
                continue
        elif not any(frequence[r] <= rare for r in hits):
            continue
        try:
            publie = parsedate_to_datetime(item.findtext("pubDate")).date().isoformat()
        except (TypeError, ValueError):
            publie = None
        found.append({"titre": titre, "media": media, "url": item.findtext("link"), "publie_le": publie,
                      "debat": bool(DEBAT.search(titre))})
    return found


# ── Moments ───────────────────────────────────────────────────────────────────

def _instant(conn: sqlite3.Connection, d: sqlite3.Row, source: str) -> tuple[int | None, int | None, int | None]:
    """(vidéo, début, fin) du point de l'ordre du jour : chapitre exact (PV) ou première annonce
    du dossier dans la transcription, jusqu'à l'annonce suivante."""
    if source == "pv" and d["section_id"]:
        r = conn.execute("SELECT video_id, debut_ms, fin_ms FROM chapitre_section WHERE section_id = ? "
                         "ORDER BY debut_ms LIMIT 1", (d["section_id"],)).fetchone()
        if r:
            return r["video_id"], r["debut_ms"], r["fin_ms"]
    r = conn.execute("SELECT video_id, MIN(instant_ms) AS ms FROM repere WHERE deliberation_id = ? AND type = 'dossier'",
                     (d["id"],)).fetchone()
    if r is None or r["ms"] is None:
        return None, None, None
    nxt = conn.execute("""SELECT MIN(instant_ms) FROM repere WHERE video_id = ? AND type = 'dossier' AND instant_ms > ?
                          AND COALESCE(deliberation_id, -1) != ?""", (r["video_id"], r["ms"], d["id"])).fetchone()[0]
    return r["video_id"], r["ms"], nxt


def executer(ctx: Contexte) -> str:
    seance_id, conn = ctx.seance_id(), ctx.conn
    delibs = conn.execute("""
        SELECT d.id, d.numero, d.titre, d.communes, d.section_id, ta.slug AS type_acte, s.titre AS section,
               (SELECT GROUP_CONCAT(texte, ' ') FROM document WHERE deliberation_id = d.id AND type = 'deliberation') AS texte
        FROM deliberation d LEFT JOIN classement c ON c.deliberation_id = d.id
        LEFT JOIN section s ON s.id = d.section_id
        LEFT JOIN type_acte ta ON ta.id = c.type_acte_id
        WHERE d.seance_id = ? AND d.publication = 'agora' ORDER BY d.numero""",
                          (seance_id,)).fetchall()
    if not delibs:
        raise EtapeIgnoree("délibérations pas encore publiées (niveau 2)")
    # Définitifs dès que le PV est importé (instant exact s'il est synchronisé avec la vidéo).
    has_pv = conn.execute("SELECT 1 FROM section WHERE seance_id = ? LIMIT 1", (seance_id,)).fetchone()
    source = "pv" if has_pv else "transcription"

    titres = [r[0] for r in conn.execute("SELECT titre FROM deliberation WHERE collectivite_id = ?",
                                         (ctx.collectivite.id,))]
    ville = ctx.collectivite.ville
    pause = PAUSE_S if ctx.collectivite.historique else PAUSE_AUTRES_S
    sans_presse = ctx.options.get("sans_presse", False)
    frequence = Counter(k for t in titres for k in {_racine(w) for w in re.findall(r"[\wÀ-ÿ’'-]+", t)})
    session = reseau.session()
    impacts = {}
    for d in delibs:
        # Un vœu s'intitule « Vœu présenté par le groupe … » : son objet est dans le titre du PV.
        sujet = (d["section"] if d["section"] else None) if _is_voeu(d["titre"]) else d["titre"]
        mots, propres = mots_cles(sujet, d["communes"]) if sujet and d["type_acte"] not in SANS_PRESSE else ([], set())
        found = []
        if mots:
            try:
                rss = _rss(session, ctx.dossier / "presse", d["numero"], mots, ctx.date, ville, pause,
                           hors_ligne=sans_presse)
                found = articles(rss, mots, propres, d["communes"], frequence, len(titres), ville) if rss else []
            except Exception as e:     # presse indisponible : les deux autres axes restent valables
                log.warning("Presse indisponible pour %s : %s", d["numero"], e)
        montant = montant_engage(d["texte"])
        motif = next((label for pattern, label in SYMBOLIQUE if pattern.search(d["titre"])), None)
        impacts[d["id"]] = {"articles": found, "montant": montant, "symbolique": motif}

    gros = sorted((i["montant"][0] for i in impacts.values() if i["montant"]), reverse=True)[:TOP_SEANCE]
    with conn:
        ids = [d["id"] for d in delibs]
        marks = ",".join("?" * len(ids))
        conn.execute(f"DELETE FROM article WHERE deliberation_id IN ({marks})", ids)
        conn.execute(f"DELETE FROM impact WHERE deliberation_id IN ({marks})", ids)
        conn.execute("DELETE FROM moment_cle WHERE seance_id = ?", (seance_id,))
        n_moments = 0
        for d in delibs:
            i = impacts[d["id"]]
            debat = any(a["debat"] for a in i["articles"])
            axes = []
            n = len(i["articles"])
            if n >= SEUIL_ARTICLES or (debat and n >= SEUIL_ARTICLES_DEBAT):
                axes.append("communication")
            if i["symbolique"]:
                axes.append("symbolique")
            if i["montant"] and (i["montant"][0] >= SEUIL_MONTANT
                                 or (i["montant"][0] >= PLANCHER_TOP and i["montant"][0] in gros)):
                axes.append("budget")
            conn.executemany("""INSERT INTO article (deliberation_id, titre, media, url, publie_le, debat)
                                VALUES (?, ?, ?, ?, ?, ?)""",
                             [(d["id"], a["titre"], a["media"], a["url"], a["publie_le"], int(a["debat"]))
                              for a in i["articles"]])
            conn.execute("""INSERT INTO impact (deliberation_id, montant, montant_extrait, nb_articles, debat_presse,
                                                symbolique, axes, evalue_le)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""", (
                d["id"], i["montant"][0] if i["montant"] else None, i["montant"][1] if i["montant"] else None,
                len(i["articles"]), int(debat), i["symbolique"], json.dumps(axes),
                datetime.now().isoformat(timespec="seconds")))
            if not axes:
                continue
            video_id, debut, fin = _instant(conn, d, source)
            conn.execute("""INSERT INTO moment_cle (seance_id, deliberation_id, video_id, debut_ms, fin_ms, titre, axes,
                                                    source)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""", (
                seance_id, d["id"], video_id, debut, fin, f"{d['numero']} · {short_title(d['titre'])}",
                json.dumps(axes), source))
            n_moments += 1
    n_articles = sum(len(i["articles"]) for i in impacts.values())
    kind = "provisoires (transcription)" if source == "transcription" else "(PV)"
    return f"{n_moments} moments clés {kind} sur {len(delibs)} délibérations, {n_articles} articles de presse"


def render(conn: sqlite3.Connection, seance_id: int) -> str:
    """Moments clés de la séance, dans l'ordre de la vidéo, avec ce qui les justifie."""
    from .etape_06_chapitrage import timecode
    rows = conn.execute("""
        SELECT m.*, d.numero, i.montant, i.montant_extrait, i.symbolique, i.nb_articles, i.debat_presse, v.youtube_id
        FROM moment_cle m JOIN deliberation d ON d.id = m.deliberation_id JOIN impact i ON i.deliberation_id = d.id
        LEFT JOIN video v ON v.id = m.video_id
        WHERE m.seance_id = ? ORDER BY m.video_id IS NULL, m.debut_ms, d.numero""", (seance_id,)).fetchall()
    blocks = []
    if any(r["source"] == "transcription" for r in rows):
        blocks.append("Moments clés provisoires : instants d'après la transcription (en attendant le procès-verbal)")
    for r in rows:
        axes = json.loads(r["axes"])
        head = timecode(r["debut_ms"]) if r["debut_ms"] is not None else "  (hors vidéo)"
        lines = [f"{head} {r['titre']}  [{' · '.join(AXES[a] for a in axes)}]"]
        if r["youtube_id"] and r["debut_ms"] is not None:
            lines.append(f"  Vidéo : https://www.youtube.com/watch?v={r['youtube_id']}&t={r['debut_ms'] // 1000}s")
        if r["montant"]:
            lines.append(f"  Montant engagé : {r['montant']:,.0f} €".replace(",", " ") + f" — {r['montant_extrait'][:150]}")
        if r["symbolique"]:
            lines.append(f"  Enjeu démocratique : {r['symbolique']}")
        for a in conn.execute("SELECT * FROM article WHERE deliberation_id = ? ORDER BY publie_le",
                              (r["deliberation_id"],)):
            lines.append(f"  - {a['publie_le'] or '?'} {a['media']}{' [débat]' if a['debat'] else ''} : {a['titre'][:110]}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)
