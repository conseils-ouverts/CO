"""PDF supprimés une fois lus (étape 11) : ce qui est supprimé, ce qui est gardé, et la suite du flux."""

import json
from datetime import date

import pymupdf
import pytest

from traitement import flux
from traitement.etapes import etape_03_proces_verbal as proces_verbal, etape_11_nettoyage as nettoyage
from traitement.outils import collectivites, db, documents
from traitement.outils.config import Settings
from traitement.outils.reseau import sha256_of

JOUR = date(2026, 12, 14)


def _pdf(path, texte):
    path.parent.mkdir(parents=True, exist_ok=True)
    with pymupdf.open() as d:
        d.new_page().insert_text((72, 72), texte)
        d.save(path)


@pytest.fixture
def ctx(tmp_path):
    c = flux.Contexte(Settings(data_dir=tmp_path), "conseil", JOUR, {}, niveau=3,
                      collectivite=collectivites.par_slug("metropole-lyon"))
    dossier = c.dossier
    _pdf(dossier / "deliberations" / "2026-0240.pdf", "Délibération")
    _pdf(dossier / "deliberations" / "2026-0241.pdf", "Pas encore importée")
    _pdf(dossier / "pv.pdf", "Procès-verbal")
    docs = [{"type": t, "numero": None, "titre": f, "url": f"https://exemple.fr/{f}", "fichier": f,
             "recupere_le": "2026-12-15T10:00:00"}
            for t, f in [("deliberation", "deliberations/2026-0240.pdf"), ("deliberation", "deliberations/2026-0241.pdf"),
                         ("pv", "pv.pdf")]]
    (dossier / "manifeste.json").write_text(json.dumps({"documents": docs}))
    conn = c.conn
    with conn:
        sid = db.insert(conn, "seance", {"collectivite_id": c.collectivite.id, "instance": "conseil",
                                         "date": JOUR.isoformat(), "titre": "Conseil"})
        for f in ("deliberations/2026-0240.pdf", "pv.pdf"):
            db.insert(conn, "document", {"seance_id": sid, "type": "pv" if f == "pv.pdf" else "deliberation",
                                         "titre": f, "url_source": f"https://exemple.fr/{f}", "texte": "texte",
                                         "fichier": c.settings.relative(dossier / f), "sha256": sha256_of(dossier / f)})
    yield c
    c.close()


def _journal_pv(ctx, statut, debut="2026-12-15T11:00:00"):
    with ctx.conn:
        ctx.conn.execute("INSERT INTO journal (collectivite_id, instance, date, etape, nom, debut, statut, niveau) "
                         "VALUES (?, 'conseil', ?, 3, 'proces_verbal', ?, ?, 3)",
                         (ctx.collectivite.id, JOUR.isoformat(), debut, statut))


def test_supprime_ce_qui_est_lu(ctx):
    _journal_pv(ctx, "erreur")
    assert nettoyage.executer(ctx).startswith("1 PDF supprimés")
    d = ctx.dossier
    assert not (d / "deliberations" / "2026-0240.pdf").exists()
    assert (d / "deliberations" / "2026-0241.pdf").exists()        # pas importé
    assert (d / "pv.pdf").exists()                                 # étape 3 en erreur
    assert documents.supprime(d, "deliberations/2026-0240.pdf")
    assert not documents.supprime(d, "pv.pdf")
    # Le texte reste en base.
    assert ctx.conn.execute("SELECT texte FROM document WHERE fichier LIKE '%2026-0240.pdf'").fetchone()[0] == "texte"


def test_pv_lu_puis_supprime(ctx):
    _journal_pv(ctx, "ok", debut="2026-12-15T09:00:00")            # avant le téléchargement : pas ce PV-là
    nettoyage.executer(ctx)
    assert (ctx.dossier / "pv.pdf").exists()
    _journal_pv(ctx, "ok")
    nettoyage.executer(ctx)
    assert not (ctx.dossier / "pv.pdf").exists()
    with pytest.raises(flux.EtapeIgnoree, match="déjà lu"):        # l'étape 3 ne recrée rien
        proces_verbal.executer(ctx)


def test_garder_pdf(ctx):
    ctx.options["garder_pdf"] = True
    with pytest.raises(flux.EtapeIgnoree):
        nettoyage.executer(ctx)
    assert (ctx.dossier / "deliberations" / "2026-0240.pdf").exists()


def test_redirection_vers_la_source():
    from api.base import source_url
    assert source_url("https://x.fr/showFile.jsp?name=Acte n° D_26_0248&pdf=ab%2Bc%3D") == \
        "https://x.fr/showFile.jsp?name=Acte%20n%C2%B0%20D_26_0248&pdf=ab%2Bc%3D"


def test_relu_puis_resupprime(ctx):
    _journal_pv(ctx, "ok")
    nettoyage.executer(ctx)
    _pdf(ctx.dossier / "pv.pdf", "Procès-verbal retéléchargé")      # --force : autre empreinte
    nettoyage.executer(ctx)
    assert not (ctx.dossier / "pv.pdf").exists()


def test_arcade_renvoie_a_la_page_de_la_seance():
    from api.base import lien_document
    page = "https://leaa-citoyens.nantesmetropole.fr/arcade/index.html#/portal/advancedListing/v/details/54959"
    pdf = "https://leaa-citoyens.nantesmetropole.fr/arcade/api/entities/content/99b7ffdd"
    assert lien_document(pdf, page) == page
    assert lien_document(pdf, "https://leaa-citoyens.nantesmetropole.fr/arcade/index.html") == pdf   # pas encore migrée
    assert lien_document("https://agora.grandlyon.com/x.pdf", page) == "https://agora.grandlyon.com/x.pdf"
