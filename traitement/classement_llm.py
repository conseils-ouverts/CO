"""Classement thématique par un modèle de langue (serveur compatible OpenAI).

    python -m traitement.classement_llm evaluer [DATE …]    compare aux classements relus à la main
    python -m traitement.classement_llm classer [DATE …]    écrit classements/modele/conseil_<date>.csv

Variables d'environnement : LLM_URL (adresse de l'API, ex. https://…/v1) et LLM_CLE, obligatoires ;
LLM_MODELE (default). Voir traitement/outils/llm.py.

Pour chaque délibération, le modèle reçoit le titre, la commission et le début de l'exposé des
motifs, avec le référentiel traitement/thematiques.toml et des exemples tirés de
classements/conseil_2025-12-15.csv (relu à la main ; exclu de l'évaluation). Les délibérations
partent par lots de TAILLE_LOT, une requête à la fois avec une pause entre deux : le serveur est
léger. Le résultat est marqué « modele-de-langue » en base (étape 5) ; un classement manuel
(classements/conseil_<date>.csv) reste prioritaire. Une séance déjà classée n'est pas refaite,
sauf avec --refaire.
"""

import argparse
import csv
import json
import logging
import re
import sqlite3
import sys
import time
import tomllib
from pathlib import Path

from .etapes.etape_05_classement import nom_fichier
from .outils import collectivites, llm
from .outils.config import BASE, ROOT

log = logging.getLogger("traitement.classement_llm")

CLASSEMENTS = ROOT / "classements"
SORTIE = CLASSEMENTS / "modele"
REFERENTIEL = ROOT / "traitement" / "thematiques.toml"
EXEMPLES = CLASSEMENTS / "conseil_2025-12-15.csv"
SOURCE = "modele-de-langue"
CHAMPS = ["numero", "type_acte", "thematique_principale", "thematiques_secondaires", "justification", "titre"]

TAILLE_LOT = 8
PAUSE_S = 1.0
EXTRAIT = 600

# Début de l'exposé des motifs : « … expose ce qui suit : » jusqu'en 2023, « Le Conseil, Vu le rapport du … » ensuite.
DEBUT_EXPOSE = re.compile(r"expose ce qui suit\s*:|Vu le rapport du [^,\n]{0,40}\d{4}\s*,?", re.I)

CONSIGNES = """Tu classes les délibérations {assemblee} pour un site citoyen grand public, neutre et apolitique.

Pour chaque délibération reçue, donne :
- type_acte : la nature juridique de l'acte (un slug de la liste des types) ;
- thematique_principale : le domaine dont parle la délibération pour un habitant (un slug de la liste des thématiques) ;
- thematiques_secondaires : 0, 1 ou 2 autres thématiques, seulement si la délibération porte vraiment aussi sur ce domaine (le plus souvent aucune) ;
- justification : 3 à 12 mots qui disent concrètement de quoi parle la délibération, sans reprendre le jargon administratif.

Règles :
- La thématique suit le sujet, pas la commission ni le service : une subvention à un club sportif → culture-sport-patrimoine, même votée en commission finances.
- Désignation de représentants dans un organisme : thématique principale = domaine de l'organisme (un syndicat de rivière → eau-inondations, un collège → colleges-education) ; type designation. Organisme sans domaine propre (commission d'appel d'offres, association d'élus) → fonctionnement.
- Comptes rendus des décisions prises par délégation, indemnisations de sinistres, actions en justice → type information, thématique fonctionnement.
- Rapports de la Chambre régionale des comptes ou rapports annuels d'un organisme : thématique = domaine contrôlé ou de l'organisme (un aménageur → urbanisme-foncier), type information.
- Dotations, forfaits et participations versés à un organisme (collèges, établissements, associations) → type subvention.
- Vœux et motions → type voeu ; thématique = sujet du vœu, ou politique-generale s'il porte sur l'actualité ou la politique nationale.
- Budget, décision modificative, compte administratif, taux, tarifs généraux → budget-impots ; un tarif propre à un service (eau, déchets, musée) va dans le domaine de ce service avec le type budget-fiscalite.
- N'utilise que les slugs listés, en minuscules, exactement comme écrits.

Réponds uniquement en JSON : {"resultats": [{"numero": "...", "type_acte": "...", "thematique_principale": "...", "thematiques_secondaires": ["..."], "justification": "..."}]}, une entrée par délibération reçue, dans le même ordre."""


def referentiel() -> tuple[dict[str, str], dict[str, str]]:
    r = tomllib.loads(REFERENTIEL.read_text())
    return ({t["slug"]: f"{t['libelle']} : {t['description']}" for t in r["thematique"]},
            {t["slug"]: t["libelle"] for t in r["type_acte"]})


def _lire(path: Path) -> list[dict]:
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def _assemblee(c) -> str:
    """« du Conseil de la Métropole de Lyon », « du Conseil municipal de la Ville de Nantes »."""
    if c.historique:
        return "du Conseil de la Métropole de Lyon"
    return f"du {c.assemblee} de {c.nom}" if c.nature == "ville" else f"du {c.assemblee} de {c.nom}"


def systeme(themes: dict[str, str], types: dict[str, str], conn: sqlite3.Connection, c=None) -> str:
    c = c or collectivites.par_slug(collectivites.DEFAUT)
    # Exemples relus à la main : délibérations de la Métropole de Lyon.
    commissions = dict(conn.execute("SELECT numero, commission FROM deliberation WHERE collectivite_id = 1"))
    exemples = [{"entree": {"numero": r["numero"], "titre": r["titre"], "commission": commissions.get(r["numero"])},
                 "sortie": {"type_acte": r["type_acte"], "thematique_principale": r["thematique_principale"],
                            "thematiques_secondaires": [s for s in r["thematiques_secondaires"].split(";") if s],
                            "justification": r["justification"]}}
                for r in _lire(EXEMPLES)[::3] if r["justification"]]
    consignes = CONSIGNES.replace("{assemblee}", _assemblee(c))
    if not c.historique:
        consignes += ("\n\nLes exemples ci-dessous viennent de la Métropole de Lyon ; applique les mêmes règles "
                      f"à {c.nom} (compétences d'une {'commune' if c.nature == 'ville' else 'métropole'}).")
    return "\n\n".join([
        consignes,
        "Thématiques :\n" + "\n".join(f"- {s} ({d})" for s, d in themes.items()),
        "Types d'acte :\n" + "\n".join(f"- {s} ({d})" for s, d in types.items()),
        "Exemples relus à la main :\n" + "\n".join(json.dumps(e, ensure_ascii=False) for e in exemples),
    ])


def extrait(texte: str | None) -> str | None:
    if not texte:
        return None
    m = DEBUT_EXPOSE.search(texte)
    if not m:
        # Autres collectivités : pas de formule d'exposé commune ; le début du texte, en-tête sauté.
        mots = " ".join(texte.split())
        return mots[200:200 + EXTRAIT] or None
    return " ".join(texte[m.end():m.end() + EXTRAIT * 2].split())[:EXTRAIT] or None


def deliberations(conn: sqlite3.Connection, date: str, collectivite_id: int = 1) -> list[dict]:
    rows = conn.execute("""
        SELECT d.numero, d.titre, d.commission, doc.texte FROM deliberation d JOIN seance s ON s.id = d.seance_id
        LEFT JOIN document doc ON doc.deliberation_id = d.id AND doc.type = 'deliberation'
        WHERE s.instance = 'conseil' AND s.date = ? AND s.collectivite_id = ?
        GROUP BY d.id ORDER BY d.numero""", (date, collectivite_id)).fetchall()
    return [{"numero": n, "titre": t, "commission": c, "expose": extrait(x)} for n, t, c, x in rows]


def appeler(messages: list[dict], cle: str, essais: int = 4) -> dict:
    return llm.appeler(messages, essais)


def valider(r: dict, themes: dict, types: dict) -> dict | None:
    principale = str(r.get("thematique_principale", "")).strip()
    secondaires = r.get("thematiques_secondaires") or []
    if isinstance(secondaires, str):
        secondaires = secondaires.split(";")
    secondaires = list(dict.fromkeys(s.strip() for s in secondaires if s.strip() and s.strip() != principale))[:2]
    type_acte = str(r.get("type_acte", "")).strip()
    if principale not in themes or type_acte not in types or any(s not in themes for s in secondaires):
        return None
    return {"type_acte": type_acte, "thematique_principale": principale,
            "thematiques_secondaires": ";".join(secondaires),
            "justification": " ".join(str(r.get("justification", "")).split())[:160]}


def classer_lot(lot: list[dict], sys_msg: str, cle: str, themes: dict, types: dict) -> dict[str, dict]:
    """numero → classement ; une délibération mal classée est redemandée seule, une fois.
    Certains lots font échouer le serveur à coup sûr (HTTP 502 à chaque essai, Ville de Lyon 16/12/2021,
    alors que leurs moitiés passent) : un lot en échec est coupé en deux ; une délibération qui échoue
    seule est laissée sans classement plutôt que d'arrêter la séance."""
    entree = [{k: v for k, v in d.items() if v} for d in lot]
    messages = [{"role": "system", "content": sys_msg},
                {"role": "user", "content": json.dumps(entree, ensure_ascii=False)}]
    try:
        rep = appeler(messages, cle, essais=2 if len(lot) > 1 else 4)
    except RuntimeError:
        if len(lot) == 1:
            log.warning("%s : pas de réponse du modèle, laissée sans classement", lot[0]["numero"])
            return {}
        moitie = len(lot) // 2
        log.info("Lot de %d en échec : coupé en deux", len(lot))
        return (classer_lot(lot[:moitie], sys_msg, cle, themes, types)
                | classer_lot(lot[moitie:], sys_msg, cle, themes, types))
    out = {}
    for r in rep.get("resultats", []) if isinstance(rep, dict) else []:
        if isinstance(r, dict) and (v := valider(r, themes, types)) and r.get("numero") in {d["numero"] for d in lot}:
            out[r["numero"]] = v
    manquants = [d for d in lot if d["numero"] not in out]
    if manquants and len(lot) > 1:
        for d in manquants:
            time.sleep(PAUSE_S)
            out |= classer_lot([d], sys_msg, cle, themes, types)
    return out


def classer_seance(conn, date: str, sys_msg: str, cle: str, themes: dict, types: dict,
                   collectivite_id: int = 1) -> list[dict]:
    delibs = deliberations(conn, date, collectivite_id)
    res = {}
    for i in range(0, len(delibs), TAILLE_LOT):
        res |= classer_lot(delibs[i:i + TAILLE_LOT], sys_msg, cle, themes, types)
        time.sleep(PAUSE_S)
    if len(res) < len(delibs):
        log.warning("%s : %d délibération(s) sans classement valide : %s", date, len(delibs) - len(res),
                    ", ".join(d["numero"] for d in delibs if d["numero"] not in res))
    return [{"numero": d["numero"], **res[d["numero"]], "titre": d["titre"]} for d in delibs if d["numero"] in res]


def evaluer(conn, dates: list[str], cle: str) -> None:
    themes, types = referentiel()
    sys_msg = systeme(themes, types, conn)
    manuels = [p for p in sorted(CLASSEMENTS.glob("conseil_*.csv")) if p != EXEMPLES
               and (not dates or any(d in p.name for d in dates))]
    total = bons_theme = bons_type = 0
    for path in manuels:
        date = path.stem.removeprefix("conseil_")
        attendu = {r["numero"]: r for r in _lire(path)}
        t0 = time.monotonic()
        obtenu = {r["numero"]: r for r in classer_seance(conn, date, sys_msg, cle, themes, types)}
        ok_th = sum(obtenu.get(n, {}).get("thematique_principale") == r["thematique_principale"] for n, r in attendu.items())
        ok_ty = sum(obtenu.get(n, {}).get("type_acte") == r["type_acte"] for n, r in attendu.items())
        n = len(attendu)
        print(f"{date}  {n:>4} délib.  thème {ok_th / n:5.0%}  type {ok_ty / n:5.0%}  "
              f"({time.monotonic() - t0:.0f} s)", flush=True)
        total, bons_theme, bons_type = total + n, bons_theme + ok_th, bons_type + ok_ty
        with (SORTIE / f"evaluation_{date}.csv").open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["numero", "theme_manuel", "theme_modele", "type_manuel", "type_modele", "justification", "titre"])
            for num, r in attendu.items():
                o = obtenu.get(num, {})
                w.writerow([num, r["thematique_principale"], o.get("thematique_principale"), r["type_acte"],
                            o.get("type_acte"), o.get("justification"), r["titre"]])
    if total:
        print(f"ensemble    {total:>4} délib.  thème {bons_theme / total:5.0%}  type {bons_type / total:5.0%}")


def classer(conn, dates: list[str], cle: str, refaire: bool, c=None) -> None:
    c = c or collectivites.par_slug(collectivites.DEFAUT)
    themes, types = referentiel()
    sys_msg = systeme(themes, types, conn, c)
    if not dates:
        dates = [d for (d,) in conn.execute("SELECT date FROM seance WHERE instance = 'conseil' "
                                            "AND collectivite_id = ? ORDER BY date", (c.id,))]
    for d in dates:
        path = SORTIE / nom_fichier("conseil", d, c.slug)
        if (CLASSEMENTS / nom_fichier("conseil", d, c.slug)).exists():
            log.info("%s : classement manuel présent, rien à faire", d)
            continue
        if path.exists() and not refaire:
            log.info("%s : déjà classée (%s)", d, path.relative_to(ROOT))
            continue
        t0 = time.monotonic()
        rows = classer_seance(conn, d, sys_msg, cle, themes, types, c.id)
        if not rows:
            log.info("%s : aucune délibération classée", d)
            continue
        with path.open("w", newline="") as f:
            w = csv.DictWriter(f, CHAMPS)
            w.writeheader()
            w.writerows(rows)
        log.info("%s : %d délibérations → %s (%.0f min)", d, len(rows), path.relative_to(ROOT),
                 (time.monotonic() - t0) / 60)


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m traitement.classement_llm", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-d", "--donnees", type=Path, default=ROOT / "donnees")
    parser.add_argument("-c", "--collectivite", default=collectivites.DEFAUT, help="slug de la collectivité")
    sub = parser.add_subparsers(dest="commande", required=True)
    sub.add_parser("evaluer").add_argument("dates", nargs="*")
    p = sub.add_parser("classer")
    p.add_argument("dates", nargs="*")
    p.add_argument("--refaire", action="store_true", help="reclasser les séances déjà classées")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    conf = llm.configuration()
    if conf is None:
        parser.error("variables LLM_URL et LLM_CLE obligatoires (adresse et clé du serveur du modèle)")
    cle = conf[1]
    SORTIE.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(args.donnees / BASE)
    if args.commande == "evaluer":
        evaluer(conn, args.dates, cle)
    else:
        classer(conn, args.dates, cle, args.refaire, collectivites.par_slug(args.collectivite))
    return 0


if __name__ == "__main__":
    sys.exit(main())
