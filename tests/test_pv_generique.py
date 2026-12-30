"""Lecture générique des PV : blocs de délibérations (Ville de Toulouse), maire en fonction."""

from traitement import presidences
from traitement.etapes import pv_generique as g


def lignes(*textes):
    return [(1, t) for t in textes]


def test_blocs_toulouse():
    L = lignes(
        "4.2", "Convention de partenariat avec l’association \"Parcours Le Monde\" et attribution d’une",
        "subvention au titre de 2026-(Jeunesses -", "- 26-0396)", "Ne participe pas au vote", "Demain Toulouse",
        "Adopté",
        "1.2", "Attribution d'une subvention à l'association Cité Caritas-(Solidarités et cohésion sociale -    - 23-",
        "0261)", "Adopté à l'unanimité",
        "11.1", "Débat d'orientations budgétaires pour l'exercice 2027-(Finances -", "- 26-0456)",
        "Le Conseil Municipal prend acte",
        # Sommaire : le numéro suit le service sans tiret, ce n'est pas un bloc.
        "4.3", "Convention avec l'ADERGES", "(Jeunesses    26-0397)",
    )
    blocs = g._blocs(L, {"26-0396", "23-0261", "26-0456", "26-0397"})
    assert blocs == {0: ("26-0396", 6), 7: ("23-0261", 10), 11: ("26-0456", 14)}


def test_maire_en_fonction():
    assert presidences.titulaire("ville-lille", "2025-03-20")["nom"] == "Aubry"
    assert presidences.titulaire("ville-lille", "2025-03-21")["nom"] == "Deslandes"
    assert presidences.titulaire("ville-toulouse", "2020-06-30") is None
    assert presidences.titulaire("metropole-lyon", "2025-01-01") is None
