"""API publique v1 (lecture seule) : https://conseils-ouverts.org/api/v1 — documentation front/documentation/API.md,
référence interactive /api/v1/docs. Les routes /api/… sans version servent le front et peuvent changer.
"""

import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query

from . import requetes as r, swagger
from .base import connexion

# Fabriques : un même objet Query partagé entre plusieurs paramètres les lierait tous au même nom.
def Date():
    return Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$", description="AAAA-MM-JJ")


def Limite():
    return Query(50, ge=1, le=r.LIMITE_MAX, description="nombre de résultats (200 au plus)")


def Decalage():
    return Query(0, ge=0, description="résultats à sauter (pagination)")


def Mandat():
    return Query(None, pattern=r"^\d{4}-\d{4}$", description="période du mandat, par exemple « 2020-2026 » (voir /mandats)")


def Collectivite():
    return Query(None, description="collectivité (slug, voir /collectivites) ; par défaut la Métropole de Lyon")


router = APIRouter()


def _ou_404(fonction, *args, **kwargs):
    try:
        return fonction(*args, **kwargs)
    except r.Introuvable as e:
        raise HTTPException(404, str(e)) from e


@router.get("/collectivites", tags=["généralités"], summary="Collectivités couvertes")
def collectivites(conn: sqlite3.Connection = Depends(connexion)) -> list[dict]:
    return r.collectivites(conn)


@router.get("/statistiques", tags=["généralités"], summary="Vue d'ensemble de la base")
def statistiques(collectivite: str | None = Collectivite(), conn: sqlite3.Connection = Depends(connexion)) -> dict:
    return r.statistiques(conn, collectivite=collectivite)


@router.get("/recherche", tags=["généralités"], summary="Recherche plein texte (délibérations, débats, vidéos)")
def recherche(q: str = Query(..., min_length=2), limite: int = Query(10, ge=1, le=50),
              collectivite: str | None = Collectivite(), conn: sqlite3.Connection = Depends(connexion)) -> dict:
    return r.recherche(conn, q, limite, collectivite=collectivite)


@router.get("/referentiels", tags=["généralités"], summary="Thématiques et types d'acte")
def referentiels(conn: sqlite3.Connection = Depends(connexion)) -> dict:
    return r.thematiques(conn)


@router.get("/seances", tags=["séances"], summary="Liste des séances")
def seances(annee: int | None = None, instance: Literal["conseil", "commission_permanente"] | None = None,
            limite: int = Limite(), decalage: int = Decalage(), collectivite: str | None = Collectivite(), conn: sqlite3.Connection = Depends(connexion)) -> dict:
    return r.seances(conn, annee, instance, limite, decalage, collectivite=collectivite)


@router.get("/seances/{date}", tags=["séances"], summary="Détail d'une séance")
def seance(date: str, instance: Literal["conseil", "commission_permanente"] = "conseil",
           collectivite: str | None = Collectivite(), conn: sqlite3.Connection = Depends(connexion)) -> dict:
    return _ou_404(r.seance, conn, date, instance, collectivite=collectivite)


@router.get("/seances/{date}/transcription", tags=["séances"], summary="Texte horodaté de la vidéo")
def transcription(date: str, instance: Literal["conseil", "commission_permanente"] = "conseil",
                  debut_s: int = Query(0, ge=0), duree_s: int = Query(600, ge=1, le=3600),
                  q: str | None = None, collectivite: str | None = Collectivite(), conn: sqlite3.Connection = Depends(connexion)) -> dict:
    return _ou_404(r.transcription, conn, date, instance, debut_s, duree_s, q, collectivite=collectivite)


@router.get("/deliberations", tags=["délibérations"], summary="Recherche de délibérations")
def deliberations(q: str | None = None, date: str | None = Date(), depuis: str | None = Date(), jusqua: str | None = Date(),
                  thematique: str | None = None, type_acte: str | None = None, commission: str | None = None,
                  statut: Literal["adoptee", "rejetee", "retiree"] | None = None,
                  division: Literal["consensuel", "majorite_nette", "clive"] | None = None,
                  limite: int = Limite(), decalage: int = Decalage(),
                  collectivite: str | None = Collectivite(), conn: sqlite3.Connection = Depends(connexion)) -> dict:
    return r.deliberations(conn, q, date, depuis, jusqua, thematique, type_acte, commission, statut, division,
                           limite, decalage, collectivite=collectivite)


@router.get("/deliberations/detail", tags=["délibérations"], summary="Détail d'une délibération, numéro en paramètre")
def deliberation_par_parametre(numero: str, collectivite: str | None = Collectivite(),
                               conn: sqlite3.Connection = Depends(connexion)) -> dict:
    """Pour les numéros qui contiennent une barre oblique (Ville de Lille : « 26/353 »)."""
    return _ou_404(r.deliberation, conn, numero, collectivite=collectivite)


@router.get("/deliberations/{numero:path}", tags=["délibérations"], summary="Détail d'une délibération")
def deliberation(numero: str, collectivite: str | None = Collectivite(), conn: sqlite3.Connection = Depends(connexion)) -> dict:
    return _ou_404(r.deliberation, conn, numero, collectivite=collectivite)


@router.get("/scrutins/{scrutin_id}", tags=["votes"], summary="Un scrutin et ses votes nominatifs")
def scrutin(scrutin_id: int, conn: sqlite3.Connection = Depends(connexion)) -> dict:
    return _ou_404(r.scrutin, conn, scrutin_id)


@router.get("/interventions", tags=["débats"], summary="Prises de parole des procès-verbaux")
def interventions(q: str | None = None, date: str | None = Date(), elu_id: int | None = None,
                  depuis: str | None = Date(), jusqua: str | None = Date(), limite: int = Query(20, ge=1, le=r.LIMITE_MAX),
                  decalage: int = Decalage(), collectivite: str | None = Collectivite(), conn: sqlite3.Connection = Depends(connexion)) -> dict:
    return r.interventions(conn, q, date, elu_id, depuis, jusqua, limite, decalage, collectivite=collectivite)


@router.get("/elus", tags=["élus et groupes"], summary="Liste des élus")
def elus(q: str | None = None, mandat: str | None = Mandat(), groupe_id: int | None = None,
         limite: int = Limite(), decalage: int = Decalage(), collectivite: str | None = Collectivite(), conn: sqlite3.Connection = Depends(connexion)) -> dict:
    return r.elus(conn, q, mandat, groupe_id, limite, decalage, collectivite=collectivite)


@router.get("/elus/{elu_id}", tags=["élus et groupes"], summary="Fiche d'un élu")
def elu(elu_id: int, conn: sqlite3.Connection = Depends(connexion)) -> dict:
    return _ou_404(r.elu, conn, elu_id)


@router.get("/elus/{elu_id}/votes", tags=["élus et groupes"], summary="Votes nominatifs d'un élu")
def votes_elu(elu_id: int, position: Literal["pour", "contre", "abstention", "ne_prend_pas_part", "non_votant"] | None = None,
              depuis: str | None = Date(),
              jusqua: str | None = Date(), q: str | None = None, limite: int = Limite(), decalage: int = Decalage(),
              conn: sqlite3.Connection = Depends(connexion)) -> dict:
    return r.votes_elu(conn, elu_id, position, depuis, jusqua, q, limite, decalage)


@router.get("/elus/{elu_id}/interventions", tags=["élus et groupes"], summary="Prises de parole d'un élu")
def interventions_elu(elu_id: int, q: str | None = None, limite: int = Query(20, ge=1, le=r.LIMITE_MAX),
                      decalage: int = Decalage(), conn: sqlite3.Connection = Depends(connexion)) -> dict:
    return r.interventions(conn, q, elu_id=elu_id, limite=limite, decalage=decalage)


@router.get("/mandats", tags=["élus et groupes"], summary="Mandats")
def mandats(collectivite: str | None = Collectivite(), conn: sqlite3.Connection = Depends(connexion)) -> list[dict]:
    return r.mandats(conn, collectivite=collectivite)


@router.get("/groupes", tags=["élus et groupes"], summary="Groupes politiques")
def groupes(mandat: str | None = Mandat(),
            collectivite: str | None = Collectivite(), conn: sqlite3.Connection = Depends(connexion)) -> list[dict]:
    return r.groupes(conn, mandat, collectivite=collectivite)


@router.get("/groupes/{groupe_id}", tags=["élus et groupes"], summary="Un groupe et ses membres")
def groupe(groupe_id: int, conn: sqlite3.Connection = Depends(connexion)) -> dict:
    return _ou_404(r.groupe, conn, groupe_id)


@router.get("/moments", tags=["moments"], summary="Moments clés ou moments « crousti »")
def moments(type: Literal["cles", "crousti"] = "cles", date: str | None = Date(), depuis: str | None = Date(),
            jusqua: str | None = Date(), limite: int = Limite(), decalage: int = Decalage(),
            collectivite: str | None = Collectivite(), conn: sqlite3.Connection = Depends(connexion)) -> dict:
    return r.moments(conn, type, date, "conseil", depuis, jusqua, limite, decalage, collectivite=collectivite)


DESCRIPTION = """\
Données publiques des conseils de **huit collectivités** (Métropole et Ville de Lyon, de Lille,
de Nantes et de Toulouse), en lecture seule et sans clé : séances, délibérations, débats
(procès-verbaux), votes, élus et groupes politiques, transcription des vidéos. Chaque objet porte
ses **sources** (document officiel, page du PV, instant de la vidéo).

Paramètre **`collectivite`** (slug, liste dans `/collectivites`) : sans lui, la Métropole de Lyon,
couverte depuis avril 2020 ; les autres depuis le début du mandat 2026-2032.

Limite : 60 requêtes par minute et par adresse IP (réponse 429 au-delà). Guide complet :
[documentation](https://conseils-ouverts.org/documentation/?doc=api).
"""

app = FastAPI(title="Conseils ouverts — API publique", version="1.0", description=DESCRIPTION,
              docs_url=None, redoc_url=None, openapi_url="/openapi.json")
app.include_router(router)
swagger.ajouter(app, "/api/v1/openapi.json")
