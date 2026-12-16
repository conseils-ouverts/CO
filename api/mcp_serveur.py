"""Serveur MCP : les séances des conseils suivis (Métropole de Lyon et sept autres collectivités)
interrogeables par un modèle de langue.

Transport HTTP « streamable », sans état, en lecture seule, monté sur /mcp par api/app.py
(https://conseils-ouverts.org/mcp). Mêmes requêtes que l'API publique v1 (api/requetes.py).
Documentation : front/documentation/MCP.md.
"""

import os
import sqlite3
from contextlib import contextmanager

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

from . import requetes as r
from .base import DB_PATH

CONSIGNES = """\
Données publiques des conseils de huit collectivités : Métropole de Lyon (depuis avril 2020 :
séances, délibérations, débats des procès-verbaux officiels avec l'orateur, votes par groupe et
nominatifs à partir de 2024, élus et groupes politiques datés, transcription automatique des
vidéos), et, depuis le début du mandat 2026-2032, Ville de Lyon, Métropole européenne de Lille,
Ville de Lille, Nantes Métropole, Ville de Nantes, Toulouse Métropole et Ville de Toulouse
(délibérations, documents officiels, texte des vidéos quand il existe).

Chaque outil accepte `collectivite` (slug donné par `collectivites`) ; sans lui, la Métropole de
Lyon. Les numéros de délibération et les dates de séance sont propres à chaque collectivité.

Bonnes pratiques :
- Citer systématiquement les liens du champ « sources » (PV à la page, vidéo à l'instant,
  document officiel).
- Le procès-verbal fait foi. La transcription vidéo est automatique, sans nom d'orateur et avec
  des erreurs (noms propres surtout) : ne pas attribuer une citation à un élu sur sa seule base.
- Rester factuel et neutre : la plateforme est apolitique ; présenter les positions de chaque
  groupe sans les qualifier.
- Les thématiques marquées « modele-de-langue » viennent d'un classement automatique (thème juste
  environ 9 fois sur 10) ; « manuel » : relues à la main.
- Commencer par `rechercher` pour une question ouverte, puis `deliberation`, `seance` ou `elu`
  pour le détail. Les dates sont au format AAAA-MM-JJ.
"""

LECTURE = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False)

serveur = MCPServer(name="conseils-ouverts", title="Conseils ouverts",
                    description="Séances, délibérations, débats et votes des conseils de Lyon, Lille, Nantes et "
                                "Toulouse (villes et métropoles)",
                    instructions=CONSIGNES, website_url=r.SITE, version="1.0")


@contextmanager
def _conn():
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def _appel(fonction, *args, **kwargs):
    with _conn() as conn:
        try:
            return fonction(conn, *args, **kwargs)
        except r.Introuvable as e:
            return {"erreur": str(e)}


@serveur.tool(annotations=LECTURE)
def collectivites() -> list[dict] | dict:
    """Collectivités couvertes : slug à passer aux autres outils (`collectivite`), période, volume."""
    return _appel(r.collectivites)


@serveur.tool(annotations=LECTURE)
def rechercher(q: str, limite: int = 10, collectivite: str | None = None) -> dict:
    """Recherche plein texte dans les délibérations, les débats des PV et le texte des vidéos.
    Point de départ pour toute question ouverte (« vélo », « ZFE », « budget 2024 »…)."""
    return _appel(r.recherche, q, limite, collectivite=collectivite)


@serveur.tool(annotations=LECTURE)
def statistiques(collectivite: str | None = None) -> dict:
    """Vue d'ensemble de la base : nombre de séances, période couverte, mandats et présidents."""
    return _appel(r.statistiques, collectivite=collectivite)


@serveur.tool(annotations=LECTURE)
def lister_seances(annee: int | None = None, instance: str | None = None, limite: int = 50,
                   decalage: int = 0, collectivite: str | None = None) -> dict:
    """Séances (les plus récentes d'abord). instance : « conseil » ou « commission_permanente »."""
    return _appel(r.seances, annee, instance, limite, decalage, collectivite=collectivite)


@serveur.tool(annotations=LECTURE)
def seance(date: str, instance: str = "conseil", collectivite: str | None = None) -> dict:
    """Détail d'une séance : vidéos, documents officiels, points de l'ordre du jour (sections du PV),
    présences, moments clés."""
    return _appel(r.seance, date, instance, collectivite=collectivite)


@serveur.tool(annotations=LECTURE)
def chercher_deliberations(q: str | None = None, date: str | None = None, depuis: str | None = None,
                           jusqua: str | None = None, thematique: str | None = None, type_acte: str | None = None,
                           commission: str | None = None, statut: str | None = None,
                           division: str | None = None, limite: int = 30, decalage: int = 0, collectivite: str | None = None) -> dict:
    """Délibérations filtrées. thematique / type_acte : slugs de `referentiels`. statut : adoptee,
    rejetee, retiree. division : consensuel, majorite_nette, clive (score de division du vote)."""
    return _appel(r.deliberations, q, date, depuis, jusqua, thematique, type_acte, commission, statut, division,
                  limite, decalage, collectivite=collectivite)


@serveur.tool(annotations=LECTURE)
def deliberation(numero: str, collectivite: str | None = None) -> dict:
    """Détail d'une délibération (numéro « 2025-3257 ») : texte, thématiques, montant engagé,
    scrutins et votes par groupe, débat (prises de parole du PV), presse, sources."""
    return _appel(r.deliberation, numero, collectivite=collectivite)


@serveur.tool(annotations=LECTURE)
def scrutin(scrutin_id: int) -> dict:
    """Un vote : résultat, décompte par groupe et vote nominatif de chaque élu quand le PV le donne."""
    return _appel(r.scrutin, scrutin_id)


@serveur.tool(annotations=LECTURE)
def chercher_interventions(q: str | None = None, date: str | None = None, elu_id: int | None = None,
                           depuis: str | None = None, jusqua: str | None = None, limite: int = 20,
                           decalage: int = 0, collectivite: str | None = None) -> dict:
    """Prises de parole des procès-verbaux (verbatim officiel, orateur identifié), par mots, séance
    ou élu. Chaque résultat renvoie au PV (page) et à la vidéo (instant)."""
    return _appel(r.interventions, q, date, elu_id, depuis, jusqua, limite, decalage, collectivite=collectivite)


@serveur.tool(annotations=LECTURE)
def transcription_video(date: str, debut_s: int = 0, duree_s: int = 600, q: str | None = None,
                        instance: str = "conseil", collectivite: str | None = None) -> dict:
    """Texte horodaté de la vidéo d'une séance : un passage (debut_s, duree_s) ou les passages
    contenant q. Transcription automatique : vérifier dans le PV avant de citer."""
    return _appel(r.transcription, date, instance, debut_s, duree_s, q, collectivite=collectivite)


@serveur.tool(annotations=LECTURE)
def chercher_elus(q: str | None = None, mandat: str | None = None, groupe_id: int | None = None,
                  limite: int = 50, decalage: int = 0, collectivite: str | None = None) -> dict:
    """Élus par nom, mandat (« 2020-2026 », « 2026-2032 ») ou groupe."""
    return _appel(r.elus, q, mandat, groupe_id, limite, decalage, collectivite=collectivite)


@serveur.tool(annotations=LECTURE)
def elu(elu_id: int) -> dict:
    """Fiche d'un élu : groupes successifs (dates et sources), présences, nombre de prises de
    parole et de votes par position."""
    return _appel(r.elu, elu_id)


@serveur.tool(annotations=LECTURE)
def votes_elu(elu_id: int, position: str | None = None, depuis: str | None = None, jusqua: str | None = None,
              q: str | None = None, limite: int = 50, decalage: int = 0) -> dict:
    """Votes nominatifs d'un élu (disponibles à partir de 2024). position : pour, contre,
    abstention, ne_prend_pas_part, non_votant ; q filtre sur l'objet du vote."""
    return _appel(r.votes_elu, elu_id, position, depuis, jusqua, q, limite, decalage)


@serveur.tool(annotations=LECTURE)
def groupes_politiques(mandat: str | None = None, collectivite: str | None = None) -> list[dict] | dict:
    """Groupes politiques par mandat : majorité ou opposition, orientation, présidence, effectifs."""
    return _appel(r.groupes, mandat, collectivite=collectivite)


@serveur.tool(annotations=LECTURE)
def groupe_politique(groupe_id: int) -> dict:
    """Un groupe : membres avec dates d'entrée et de sortie, noms employés dans les PV."""
    return _appel(r.groupe, groupe_id)


@serveur.tool(annotations=LECTURE)
def moments(type: str = "cles", date: str | None = None, depuis: str | None = None, jusqua: str | None = None,
            limite: int = 30, collectivite: str | None = None) -> dict:
    """type « cles » : décisions à impact (budget, presse, enjeu démocratique) ; type « crousti » :
    échanges vifs, réactions de la salle, mises en cause, avec l'instant de la vidéo."""
    return _appel(r.moments, type, date, "conseil", depuis, jusqua, limite, collectivite=collectivite)


@serveur.tool(annotations=LECTURE)
def referentiels() -> dict:
    """Slugs des thématiques et des types d'acte, pour filtrer les délibérations."""
    return _appel(r.thematiques)


HOTES = [h.strip() for h in os.environ.get("CONSEILS_OUVERTS_HOTES", "conseils-ouverts.org,www.conseils-ouverts.org,"
                                            "127.0.0.1:*,localhost:*").split(",") if h.strip()]


def application():
    """Application ASGI à monter sur /mcp (l'appelant lance serveur.session_manager.run())."""
    return serveur.streamable_http_app(
        streamable_http_path="/", stateless_http=True, json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=HOTES,
                                                     allowed_origins=[f"https://{h}" for h in HOTES] + [f"http://{h}" for h in HOTES]))
