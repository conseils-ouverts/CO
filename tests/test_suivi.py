"""Suivi automatique des séances : choix des séances à traiter, fin d'un live, inscription du passage."""

import dataclasses
import os
import time
from datetime import date

import pytest

from traitement import suivi
from traitement.outils import collectivites, db
from traitement.outils.config import Settings

JOUR = date(2027, 1, 25)
AUJOURD_HUI = date(2027, 1, 27)
LYON = collectivites.par_slug("metropole-lyon")
NANTES_VILLE = collectivites.par_slug("ville-nantes")
LILLE_VILLE = collectivites.par_slug("ville-lille")


def base(niveau=1, videos=1, delibs=0, resume=0, sid=1):
    return {"id": sid, "niveau": niveau, "videos": videos, "delibs": delibs, "resume": resume}


def ligne(empreinte="e1", statut="ok", echecs=0):
    return {"empreinte": empreinte, "statut": statut, "echecs": echecs, "enregistrements": None}


@pytest.mark.parametrize("b, s, attendu", [
    (None, None, "nouvelle séance"),
    (base(), None, "pas encore suivie"),
    (base(), ligne("autre"), "sources modifiées"),
    (base(), ligne(statut="erreur", echecs=2), "nouvel essai après 2 échec(s)"),
    (base(), ligne(statut="erreur", echecs=suivi.ECHECS_MAX), None),
    (base(), ligne(statut="initialise"), None),
    (base(), ligne(), None),
])
def test_raison(b, s, attendu):
    assert suivi.raison(b, s, "e1", LYON, JOUR, AUJOURD_HUI) == attendu


def test_video_cherchee_quelques_semaines_seulement():
    sans_video = base(videos=0)
    assert suivi.raison(sans_video, ligne(), "e1", LYON, JOUR, AUJOURD_HUI) == "vidéo pas encore trouvée"
    tard = date.fromordinal(JOUR.toordinal() + suivi.VIDEO_JOURS + 1)
    assert suivi.raison(sans_video, ligne(), "e1", LYON, JOUR, tard) is None
    # Ville de Lille : vidéos chez Vodalys ; sans diffuseur connu, rien à chercher.
    assert suivi.raison(sans_video, ligne(), "e1", LILLE_VILLE, JOUR, AUJOURD_HUI) == "vidéo pas encore trouvée"
    sans_diffuseur = dataclasses.replace(LILLE_VILLE, vodalys="")
    assert suivi.raison(sans_video, ligne(), "e1", sans_diffuseur, JOUR, AUJOURD_HUI) is None
    # Ville de Nantes : vidéos trouvées dans l'article « L'essentiel du conseil ».
    assert suivi.cherche_video(NANTES_VILLE)


def test_seance_au_niveau_3_plus_suivie_sauf_erreur():
    assert suivi.suivie(None, None)
    assert suivi.suivie(base(niveau=2), ligne())
    assert not suivi.suivie(base(niveau=3), ligne())
    assert not suivi.suivie(base(niveau=3), None)
    assert suivi.suivie(base(niveau=3), ligne(statut="erreur", echecs=1))


def test_empreinte_stable():
    assert suivi.empreinte([("pv", "u")], 3) == suivi.empreinte([("pv", "u")], 3)
    assert suivi.empreinte([("pv", "u")], 3) != suivi.empreinte([("pv", "u")], 4)


def _fichier(dossier, nom, age_min):
    p = dossier / nom
    p.write_bytes(b"x")
    t = time.time() - age_min * 60
    os.utime(p, (t, t))
    return p


def test_enregistrements_termines(tmp_path):
    _fichier(tmp_path, "2027-01-25_09h01m02_Conseil de la Métropole [abcdefghijk].mp4", 0)
    _fichier(tmp_path, "2027-01-25_09h01m02_Conseil [abcdefghijk].f299.mp4", 0)
    _fichier(tmp_path, "2027-01-25_09h01m02_Conseil [abcdefghijk].mp4.part", 0)
    _fichier(tmp_path, "sans-identifiant.mp4", 0)
    plus_tard = time.time() + suivi.FIN_LIVE_MIN * 60 + 5     # ctime : ne recule pas avec utime
    assert suivi.enregistrements_termines(tmp_path, time.time()) == {}
    termines = suivi.enregistrements_termines(tmp_path, plus_tard)
    assert list(termines) == [JOUR]
    assert [p.name for p in termines[JOUR]] == ["2027-01-25_09h01m02_Conseil de la Métropole [abcdefghijk].mp4"]


def test_nouveaute():
    cand = suivi.Candidat(NANTES_VILLE, JOUR, "e1", 3, "nouvelle séance")
    assert suivi.nouveaute(cand, None, base(niveau=2, delibs=40, videos=1)) == \
        "En ligne au niveau 2 (délibérations et compte-rendu) : 40 délibération(s), vidéo"
    assert suivi.nouveaute(cand, base(niveau=2), base(niveau=3, videos=0)).startswith("Niveau 2 → 3 (procès-verbal)")
    assert suivi.nouveaute(cand, base(niveau=2, videos=0), base(niveau=2, videos=1)) == "Vidéo ajoutée (niveau 2)"
    assert suivi.nouveaute(cand, base(niveau=2), base(niveau=2)) is None


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "base.sqlite")
    with c:
        c.execute("INSERT INTO seance (collectivite_id, instance, date, titre) VALUES (?, 'conseil', ?, 'Conseil')",
                  (NANTES_VILLE.id, JOUR.isoformat()))
    yield c
    c.close()


def test_enregistrer_echecs_puis_succes(conn, monkeypatch):
    envoyes = []
    monkeypatch.setattr(suivi, "prevenir", lambda titre, message, priorite="default": envoyes.append(titre))
    cand = suivi.Candidat(NANTES_VILLE, JOUR, "e1", 3, "sources modifiées")
    for _ in range(suivi.ECHECS_MAX):
        suivi.enregistrer(conn, cand, None, "étape 1 (sources) : délai dépassé")
    s = suivi.ligne_suivi(conn, NANTES_VILLE, JOUR)
    assert (s["statut"], s["echecs"], s["empreinte"]) == ("erreur", suivi.ECHECS_MAX, "e1")
    assert [t.split(" · ")[0] for t in envoyes] == ["Erreur", "Abandon"]      # pas une alerte par nuit
    envoyes.clear()
    suivi.enregistrer(conn, cand, None, None)
    s = suivi.ligne_suivi(conn, NANTES_VILLE, JOUR)
    assert (s["statut"], s["echecs"], s["niveau"]) == ("ok", 0, 1)
    assert envoyes == [cand.libelle]          # séance absente avant le passage : mise en ligne


def test_enregistrer_mode_direct(conn, monkeypatch):
    monkeypatch.setattr(suivi, "prevenir", lambda *a, **k: None)
    cand = suivi.Candidat(NANTES_VILLE, JOUR, None, 1, "live enregistré", enregistrements=["a.mp4"])
    suivi.enregistrer(conn, cand, None, "étape 4 (transcription) : mémoire")
    s = suivi.ligne_suivi(conn, NANTES_VILLE, JOUR)
    assert s["enregistrements"] is None       # échec : le fichier sera repris au prochain passage
    suivi.enregistrer(conn, cand, None, None)
    s = suivi.ligne_suivi(conn, NANTES_VILLE, JOUR)
    assert s["enregistrements"] == '["a.mp4"]' and s["empreinte"] is None


def test_verrou_exclusif(tmp_path):
    settings = Settings(data_dir=tmp_path)
    premier = suivi.verrou(settings, 0)
    assert premier is not None
    assert suivi.verrou(settings, 0) is None
    premier.close()
    assert suivi.verrou(settings, 0) is not None


def test_notification_sans_email_si_refuse(monkeypatch):
    import io
    import urllib.error
    envois = []

    def urlopen(req, timeout):
        envois.append(req.full_url)
        if "email=" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(b'{"code":40053}'))
        return io.BytesIO(b"{}")

    monkeypatch.setenv("NTFY_URL", "https://ntfy.exemple/sujet")
    monkeypatch.setenv("NTFY_EMAIL", "a@exemple.fr")
    monkeypatch.setattr(suivi._ntfy, "open", urlopen)
    suivi.prevenir("Titre", "Message")
    assert len(envois) == 2 and "email=" not in envois[1]


def test_jours_suite():
    from traitement.sources import youtube
    j = date(2026, 9, 24)
    # La séance suivante (19/11) est loin : les 10 jours qui suivent, jusqu'à aujourd'hui.
    assert youtube.jours_suite(j, [j, date(2026, 11, 19)], date(2026, 10, 3))[-1] == date(2026, 10, 3)
    assert len(youtube.jours_suite(j, [j, date(2026, 11, 19)], date(2026, 12, 1))) == 10
    # Une séance quatre jours après : seulement les trois jours entre les deux.
    assert youtube.jours_suite(j, [date(2026, 9, 28)], date(2026, 12, 1)) == [
        date(2026, 9, 25), date(2026, 9, 26), date(2026, 9, 27)]


def test_videos_de_la_suite(monkeypatch):
    from traitement.sources import youtube
    entrees = [{"id": "LJMYNLoKXvQ", "title": "Conseil municipal du 02/10/2026 - Ville de Lyon", "duration": 9000},
               {"id": "JSV-Dn5o8ug", "title": "Conseil municipal du 24/09/2026 - Ville de Lyon", "duration": 30000},
               {"id": "autre000000", "title": "Conseil municipal du 19/11/2026 - Ville de Lyon", "duration": 30000}]
    monkeypatch.setattr(youtube, "_liste", lambda url, cookies: entrees)
    suites = youtube.jours_suite(date(2026, 9, 24), [date(2026, 11, 19)], date(2026, 12, 1))
    refs = youtube.find_videos_chaine(date(2026, 9, 24), "@villedelyon", "conseil municipal", ["streams"], None, suites)
    assert [r.id for r in refs] == ["JSV-Dn5o8ug", "LJMYNLoKXvQ"]
