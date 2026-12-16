"""Étape 3 pour les autres collectivités : lecture générique d'un PV (voir plus bas)."""

from ..flux import Contexte, EtapeIgnoree


def executer(ctx: Contexte) -> str:
    raise EtapeIgnoree("lecture du PV pas encore disponible pour cette collectivité")
