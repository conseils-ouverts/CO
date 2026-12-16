"""Qualité du moteur de recherche de la page d'accueil (api/recherche.py, api/moteur.py).

Deux familles de tests :
- l'analyse de la saisie (sans base) : lancée partout, CI comprise ;
- des requêtes de référence sur une vraie base, avec les résultats attendus. Elles sont
  ignorées si la base ne couvre pas les deux mandats (base locale en retard, base vide de la CI).
  Base utilisée : $CONSEILS_OUVERTS_BASE_RECHERCHE, sinon donnees/conseils-ouverts.sqlite.
  Sur le serveur : `.venv/bin/pytest tests/test_recherche.py`.

Ajouter ici toute requête qui a donné de mauvais résultats, avec ce qu'on attendait.
"""

import os
import re
import sqlite3
import unicodedata
from pathlib import Path

import pytest

from traitement.outils.config import BASE, ROOT

CHEMIN = Path(os.environ.get("CONSEILS_OUVERTS_BASE_RECHERCHE", ROOT / "donnees" / BASE))


def plat(s: str | None) -> str:
    """Minuscules, sans accents ni balises <mark>, espaces simples."""
    s = re.sub(r"</?mark>", "", s or "")
    s = "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s)


# --- Analyse de la saisie --------------------------------------------------------------------

def analyse(q: str) -> str:
    from api import moteur
    r = moteur.requete(q)
    return r.match if r else None


def test_lettre_isolee_collee_au_mot_precedent():
    assert analyse("Métro E") == '"Métro E"'
    assert analyse("ligne B du métro") == '"ligne B" AND "métro"'


def test_mots_relies_par_un_tiret():
    assert analyse("Part-Dieu") == '"Part Dieu"'
    assert analyse("2024-2208") == '"2024 2208"'


def test_elision_et_mots_vides():
    assert analyse("l'investissement") == '"investissement"'
    assert analyse("zone à faibles émissions") == '"zone" AND "faibles" AND "émissions"'
    assert analyse("la") == '"la"'          # une requête faite seulement de mots vides les garde


def test_syntaxe_expression_exclusion_ou():
    assert analyse('"logement social" -étudiant') == '"logement social" NOT ("étudiant")'
    assert analyse("vélo OR trottinette") == '("vélo" OR "trottinette")'
    assert analyse("-seul") is None         # une exclusion seule ne cherche rien
    assert analyse("  ") is None


def test_expression_entiere_pour_le_classement():
    from api import moteur
    assert moteur.requete("zone à faibles émissions").expression == '"zone à faibles émissions"'
    assert moteur.requete("tramway").expression is None


def test_racines():
    from api.moteur import racine
    assert racine("collèges") == racine("collège")
    assert racine("sociaux") == racine("sociales") == racine("social")
    assert racine("vélos") == racine("vélo")
    assert racine("métropole") != racine("métro")


# --- Requêtes de référence sur la vraie base ---------------------------------------------------

def _couvre(chemin: Path) -> bool:
    if not chemin.exists():
        return False
    c = sqlite3.connect(f"file:{chemin}?mode=ro", uri=True)
    try:
        debut, n = c.execute("SELECT min(date), count(*) FROM seance").fetchone()
        return bool(debut) and debut <= "2020-12-31" and n >= 30
    except sqlite3.Error:
        return False
    finally:
        c.close()


base = pytest.mark.skipif(not _couvre(CHEMIN), reason=f"{CHEMIN} ne couvre pas les deux mandats")


@pytest.fixture(scope="module")
def conn():
    c = sqlite3.connect(f"file:{CHEMIN}?mode=ro", uri=True, check_same_thread=False)
    c.row_factory = sqlite3.Row
    yield c
    c.close()


def chercher(conn, q, **kw):
    from api.recherche import chercher
    return chercher(conn, q, **kw)


METRO_E = re.compile(r"\bmetro[\s-]*e\b|\bligne e\b")


@base
def test_metro_e_debats(conn):
    r = chercher(conn, "Métro E", type="debats", limite=10)
    assert len(r["debats"]) >= 10
    for x in r["debats"]:
        assert METRO_E.search(plat(x["extrait"])), x["extrait"]


@base
def test_metro_e_pas_de_deliberations_au_hasard(conn):
    # Aucune délibération ne parle du « métro E » : le « E » d'une section cadastrale ne compte pas.
    assert chercher(conn, "Métro E", type="deliberations")["totaux"]["deliberations"] <= 5


@base
def test_metro_e_transcriptions(conn):
    for x in chercher(conn, "Métro E", type="transcriptions", limite=10)["transcriptions"]:
        assert METRO_E.search(plat(x["extrait"])), x["extrait"]


@base
def test_metro_ne_trouve_pas_metropole(conn):
    assert chercher(conn, "métro", type="deliberations")["totaux"]["deliberations"] < 300


@base
def test_part_dieu_pas_participation(conn):
    r = chercher(conn, "Part-Dieu", limite=10)
    for x in r["deliberations"]:
        assert "part dieu" in plat(x["titre"] + " " + x["extrait"]).replace("-", " "), x["titre"]
    for x in r["debats"]:
        assert "part dieu" in plat(x["extrait"]).replace("-", " "), x["extrait"]


@base
def test_budget_2026(conn):
    titre = chercher(conn, "budget 2026", type="deliberations")["deliberations"][0]["titre"]
    assert plat(titre).startswith("budget primitif 2026"), titre


@base
def test_budget_primitif(conn):
    for x in chercher(conn, "budget primitif", type="deliberations", limite=5)["deliberations"]:
        assert "budget primitif" in plat(x["titre"]), x["titre"]


@base
def test_zone_a_faibles_emissions(conn):
    for x in chercher(conn, "zone à faibles émissions", type="deliberations", limite=5)["deliberations"]:
        assert "zone a faibles emissions" in plat(x["titre"]), x["titre"]


@base
def test_logement_social(conn):
    r = chercher(conn, "logement social", type="deliberations", limite=10)["deliberations"]
    for x in r[:5]:
        assert "logement social" in plat(x["titre"]), x["titre"]
    for x in r:   # extraits tirés du corps du texte, pas de l'en-tête administratif
        assert "consultee" not in plat(x["extrait"]), x["extrait"]


@base
def test_pluriels(conn):
    singulier = chercher(conn, "collège", type="debats")["totaux"]["debats"]
    assert singulier == chercher(conn, "collèges", type="debats")["totaux"]["debats"]
    assert singulier >= 150


@base
def test_listes_de_presents_hors_index(conn):
    # Le nom d'un élu figure dans la liste des présents de chaque délibération.
    assert chercher(conn, "Doucet", type="deliberations")["totaux"]["deliberations"] < 1000


@base
def test_filtre_elu(conn):
    elu = conn.execute("SELECT elu_id FROM intervention WHERE elu_id IS NOT NULL AND texte LIKE '%métro%' "
                       "GROUP BY elu_id ORDER BY count(*) DESC LIMIT 1").fetchone()[0]
    r = chercher(conn, "métro", elu=elu, limite=50)
    assert r["debats"] and all(x["elu_id"] == elu for x in r["debats"])
    assert r["totaux"]["deliberations"] == r["totaux"]["transcriptions"] == 0


@base
def test_filtre_periode(conn):
    r = chercher(conn, "tramway", depuis="2024-01-01", jusqua="2024-12-31", limite=50)
    dates = [x["date"] for t in ("deliberations", "debats", "transcriptions") for x in r[t]]
    assert dates and all("2024-01-01" <= d <= "2024-12-31" for d in dates)


@base
def test_tri_par_date(conn):
    r = chercher(conn, "tramway", tri="date", limite=30)
    for t in ("deliberations", "debats"):
        dates = [x["date"] for x in r[t]]
        assert dates == sorted(dates, reverse=True)


@base
def test_un_resultat_par_debat(conn):
    r = chercher(conn, "Métro E", type="debats", limite=50)["debats"]
    sections = [x["section_id"] for x in r]
    assert len(sections) == len(set(sections))
    x = max(r, key=lambda x: x["passages"])
    assert x["passages"] > 1
    detail = chercher(conn, "Métro E", type="debats", section=x["section_id"], limite=50)["debats"]
    assert len(detail) == x["passages"]


@base
def test_un_resultat_par_passage_de_video(conn):
    r = chercher(conn, "métropole", type="transcriptions", limite=50)["transcriptions"]
    cles = [(x["video_id"], x["de_ms"]) for x in r]
    assert len(cles) == len(set(cles))
    x = max(r, key=lambda x: x["passages"])
    assert x["passages"] > 1 and x["de_ms"] <= x["debut_ms"] <= x["a_ms"]
    detail = chercher(conn, "métropole", type="transcriptions", video=x["video_id"], de_ms=x["de_ms"],
                      a_ms=x["a_ms"], limite=100)["transcriptions"]
    assert len(detail) == x["passages"]
    assert [y["debut_ms"] for y in detail] == sorted(y["debut_ms"] for y in detail)
