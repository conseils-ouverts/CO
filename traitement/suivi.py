"""Suivi automatique des séances : ce que les collectivités publient passe en ligne sans
intervention, niveau par niveau.

    python -m traitement.suivi nuit [-c SLUG …] [--simulation]
        passage de nuit (conseils-ouverts-suivi.timer, 2 h) : séances publiées depuis SUIVI_JOURS
        jours ; celles qui ont changé depuis le passage précédent (nouvelle séance, délibérations,
        compte-rendu, PV, vidéo) sont traitées.
    python -m traitement.suivi direct [--simulation]
        Métropole de Lyon, jour du conseil (conseils-ouverts-suivi-direct.timer, toutes les
        15 min) : dès que la veille a fini d'enregistrer le live, niveau 1 avec Whisper.
    python -m traitement.suivi initialiser [-c SLUG …]
        relève l'état actuel des sources comme point de départ, sans rien traiter (à la mise en
        service : les séances déjà en ligne ne sont pas retraitées pour rien).
    python -m traitement.suivi etat
        séances suivies : niveau atteint, dernier passage, erreurs.

Une séance passe par l'enchaînement des traitements faits à la main : étapes 1 à 4, classement
par le modèle de langue (cette séance seulement), étapes 5 à 11. Métropole de Lyon : le niveau
suit ce qu'Agora publie (PV → 3, délibérations → 2, sinon 1), et une vidéo sans sous-titres est
transcrite par Whisper. Autres collectivités : tout ce qui est publié est pris (niveau 3).

Une séance dont la source n'a pas changé n'est pas retraitée. Une séance en erreur est retentée
aux passages suivants, ECHECS_MAX fois au plus tant que sa source ne change pas. Une séance au
niveau 3 n'est plus suivie, ni une séance de plus de SUIVI_JOURS jours. La séance du jour même
n'est vue que par le mode direct (Lyon) ou le lendemain.

Un verrou (donnees/.suivi.lock) empêche deux passages simultanés : le passage de nuit attend la
fin d'une transcription lancée par le mode direct.

Notifications ntfy (facultatives) : une par séance mise en ligne ou passée au niveau supérieur,
une par séance en erreur (premier échec, puis abandon). Adresse : variable NTFY_URL, dans
l'environnement ou dans ~/.config/conseils-ouverts/suivi.env (ligne NTFY_URL=https://…/<sujet>) ;
NTFY_EMAIL=<adresse> les fait aussi envoyer par e-mail par le serveur ntfy, ce qui demande sur
ntfy.sh un compte et son jeton d'accès : NTFY_JETON=tk_….
Journal : donnees/journaux/suivi-AAAA-MM.log.
"""

import argparse
import csv
import fcntl
import functools
import hashlib
import http.client
import json
import logging
import os
import re
import sqlite3
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from . import classement_llm, flux
from .etapes.etape_05_classement import nom_fichier
from .outils import collectivites, db, llm, reseau
from .outils.collectivites import Collectivite
from .outils.config import ROOT, Settings
from .sources import adaptateurs, agora, youtube

log = logging.getLogger("traitement.suivi")

INSTANCE = "conseil"
SUIVI_JOURS = 365           # au-delà, une séance qui n'a pas atteint le niveau 3 n'est plus suivie
ECHECS_MAX = 5              # passages en erreur d'affilée avant abandon (tant que la source ne change pas)
VIDEO_JOURS = 21            # une séance sans vidéo est recherchée sur YouTube chaque nuit pendant ce délai
FIN_LIVE_MIN = 30           # live terminé : plus d'enregistrement en cours, dernier fichier intact depuis
ATTENTE_VERROU_H = 6        # passage de nuit : attente d'un passage en cours (transcription)
SITE = os.environ.get("CONSEILS_OUVERTS_SITE", "https://conseils-ouverts.org")
FICHIER_ENV = Path(os.environ.get("CONSEILS_OUVERTS_SUIVI_ENV", "~/.config/conseils-ouverts/suivi.env")).expanduser()

# Enregistrements de la veille : « 2026-12-14_09h01m02_<titre> [<id YouTube>].mp4 » ; les fichiers
# intermédiaires de yt-dlp (« ….f299.mp4 », « ….mp4.part ») ne comptent pas.
ENREGISTREMENT = re.compile(r"^(\d{4}-\d{2}-\d{2})_.*\[([\w-]{11})\]\.mp4$")
INTERMEDIAIRE = re.compile(r"\.f\d+\.mp4$")


@dataclass
class Candidat:
    c: Collectivite
    jour: date
    empreinte: str | None       # sources vues à ce passage ; None : pas relevée (mode direct)
    niveau: int                 # niveau de publication visé
    raison: str
    options: dict = field(default_factory=dict)
    enregistrements: list[str] = field(default_factory=list)    # mode direct : fichiers traités

    @property
    def libelle(self) -> str:
        return f"{self.c.nom} · {self.c.assemblee} du {self.jour:%d/%m/%Y}"


# ── État en base ────────────────────────────────────────────────────────────────

def etat_base(conn: sqlite3.Connection, c: Collectivite, jour: date) -> dict | None:
    """Séance en base : identifiant, niveau atteint, nombre de vidéos et de délibérations publiées."""
    row = conn.execute("""
        SELECT s.id, n.niveau,
               (SELECT COUNT(*) FROM video v WHERE v.seance_id = s.id) AS videos,
               (SELECT COUNT(*) FROM deliberation d WHERE d.seance_id = s.id AND d.publication = 'agora') AS delibs,
               (SELECT COUNT(*) FROM resume r WHERE r.seance_id = s.id) AS resume
        FROM seance s JOIN seance_niveau n ON n.seance_id = s.id
        WHERE s.collectivite_id = ? AND s.instance = ? AND s.date = ?""",
                       (c.id, INSTANCE, jour.isoformat())).fetchone()
    return dict(row) if row else None


def ligne_suivi(conn: sqlite3.Connection, c: Collectivite, jour: date) -> dict | None:
    row = conn.execute("SELECT * FROM suivi WHERE collectivite_id = ? AND instance = ? AND date = ?",
                       (c.id, INSTANCE, jour.isoformat())).fetchone()
    return dict(row) if row else None


def empreinte(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()[:16]


def cherche_video(c: Collectivite) -> bool:
    """La collectivité diffuse ses conseils sur YouTube ou Vodalys (vidéo à chercher si elle manque)."""
    return bool(c.historique or c.youtube or c.vodalys or c.source.get("essentiel"))


def suivie(base: dict | None, suivi: dict | None) -> bool:
    """La séance est encore à surveiller : pas encore au niveau 3, ou en erreur."""
    return not (base and base["niveau"] == 3) or bool(suivi and suivi["statut"] == "erreur")


def raison(base: dict | None, suivi: dict | None, emp: str, c: Collectivite, jour: date,
           aujourd_hui: date | None = None) -> str | None:
    """Pourquoi la séance est à traiter à ce passage (None : rien de neuf)."""
    aujourd_hui = aujourd_hui or date.today()
    if base is None:
        return "nouvelle séance"
    if suivi is None:
        return "pas encore suivie"
    if suivi["empreinte"] != emp:
        return "sources modifiées"
    if suivi["statut"] == "erreur" and suivi["echecs"] < ECHECS_MAX:
        return f"nouvel essai après {suivi['echecs']} échec(s)"
    if base["videos"] == 0 and cherche_video(c) and (aujourd_hui - jour).days <= VIDEO_JOURS:
        return "vidéo pas encore trouvée"
    return None


# ── Ce que publient les sources ─────────────────────────────────────────────────

def _fenetre(c: Collectivite, aujourd_hui: date) -> date:
    return max(date.fromisoformat(c.depuis), aujourd_hui - timedelta(days=SUIVI_JOURS))


def videos_suite(conn, c: Collectivite, jour: date, dates_seances: list[date], aujourd_hui: date,
                 cookies: Path | None = None) -> list[str] | None:
    """Vidéos de la séance si la chaîne en a une nouvelle d'un jour où elle s'est poursuivie
    (youtube.jours_suite), séance déjà en ligne ; None sinon."""
    if not c.youtube or not 0 < (aujourd_hui - jour).days <= youtube.SUITE_JOURS:
        return None
    suites = youtube.jours_suite(jour, dates_seances, aujourd_hui)
    if not suites:
        return None
    connues = [v for (v,) in conn.execute("""
        SELECT v.youtube_id FROM video v JOIN seance s ON s.id = v.seance_id
        WHERE s.collectivite_id = ? AND s.instance = ? AND s.date = ? ORDER BY v.partie""",
                                          (c.id, INSTANCE, jour.isoformat()))]
    if not connues:
        return None             # pas encore de vidéo : l'étape 1 cherchera aussi les suites
    y = c.youtube
    ids = [v.id for v in youtube.find_videos_chaine(jour, y["chaine"], y["motif"],
                                                     [y["onglet"]] if y.get("onglet") else None, cookies, suites)]
    nouvelles = [v for v in ids if v not in connues]
    return connues + nouvelles if nouvelles else None


def candidats_generique(conn, c: Collectivite, s, cookies: Path | None = None) -> tuple[list[Candidat], list[str]]:
    """Séances d'une collectivité lue par un adaptateur (traitement/sources/adaptateurs/)."""
    module = adaptateurs.module(c.adaptateur)
    aujourd_hui = date.today()
    debut = _fenetre(c, aujourd_hui)
    out, erreurs = [], []
    refs = module.seances(c, s)
    dates_seances = [r.date for r in refs]
    for ref in refs:
        if not debut <= ref.date < aujourd_hui:
            continue
        base, suivi = etat_base(conn, c, ref.date), ligne_suivi(conn, c, ref.date)
        if not suivie(base, suivi):
            continue
        try:
            delibs = module.deliberations(c, s, ref)        # complète parfois ref.documents
        except Exception as e:
            log.warning("%s %s : délibérations illisibles (%s)", c.slug, ref.date, e)
            erreurs.append(f"{c.nom}, séance du {ref.date:%d/%m/%Y} : délibérations illisibles ({e})")
            continue
        emp = empreinte(sorted((d.type, d.url) for d in ref.documents),
                        sorted((d.numero, d.url, d.resultat, d.statut) for d in delibs),
                        ref.video_url, sorted(ref.extra.get("youtube_ids") or []))
        if r := raison(base, suivi, emp, c, ref.date, aujourd_hui):
            # Vidéos Vodalys sans sous-titres : transcrites par Whisper (≈ 3 h pour une séance de 9 h).
            out.append(Candidat(c, ref.date, emp, 3, r, {"transcrire": True} if c.vodalys else {}))
        elif ids := videos_suite(conn, c, ref.date, dates_seances, aujourd_hui, cookies):
            out.append(Candidat(c, ref.date, emp, 3, "suite de la séance en vidéo", {"video_ids": ids}))
    return out, erreurs


def candidats_lyon(conn, c: Collectivite, s) -> tuple[list[Candidat], list[str]]:
    """Séances de la Métropole de Lyon d'après l'index d'Agora ; le niveau suit ce qui est publié."""
    aujourd_hui = date.today()
    debut = _fenetre(c, aujourd_hui)
    out, erreurs = [], []
    for ref in agora.fetch_index(s):
        if ref.instance != INSTANCE or not debut <= ref.date < aujourd_hui:
            continue
        base, suivi = etat_base(conn, c, ref.date), ligne_suivi(conn, c, ref.date)
        if not suivie(base, suivi):
            continue
        n_page = 0
        if not ref.url_pv and ref.url:
            try:
                page = agora.parse_seance_page(agora.fetch_seance_page(s, ref), ref.url)
                n_page = len(page.deliberations)
            except Exception as e:
                log.warning("Agora, séance du %s : page illisible (%s)", ref.date, e)
        # Agora sert parfois une page vide ou incomplète : le nombre déjà importé fait foi.
        n = max(n_page, base["delibs"] if base else 0)
        vise = 3 if ref.url_pv else 2 if n else 1
        vise = max(vise, base["niveau"] if base else 1)
        emp = empreinte(vise, bool(ref.url_odj), bool(ref.url_cr), bool(ref.url_pv), n)
        if r := raison(base, suivi, emp, c, ref.date, aujourd_hui):
            out.append(Candidat(c, ref.date, emp, vise, r, {"transcrire": True}))
    return out, erreurs


def enregistrement_en_cours() -> bool:
    """La veille enregistre (processus yt_dlp lancé par elle)."""
    return subprocess.run(["pgrep", "-f", "[y]t_dlp"], capture_output=True).returncode == 0


def enregistrements_termines(dossier: Path, maintenant: float | None = None) -> dict[date, list[Path]]:
    """Enregistrements de la veille par jour, pour les jours dont le dernier fichier n'a plus bougé
    depuis FIN_LIVE_MIN minutes (une reprise du live après une coupure en produirait un autre)."""
    maintenant = maintenant or time.time()
    par_jour: dict[date, list[Path]] = {}
    for p in sorted(dossier.glob("*.mp4")) if dossier.is_dir() else []:
        if (m := ENREGISTREMENT.match(p.name)) and not INTERMEDIAIRE.search(p.name):
            par_jour.setdefault(date.fromisoformat(m.group(1)), []).append(p)
    # ctime : yt-dlp peut dater le fichier (mtime) de la mise en ligne de la vidéo.
    dernier = lambda p: max(p.stat().st_mtime, p.stat().st_ctime)    # noqa: E731
    return {j: fs for j, fs in par_jour.items()
            if maintenant - max(dernier(p) for p in fs) >= FIN_LIVE_MIN * 60}


def dates_conseil(s=None) -> set[date]:
    """Jours de conseil de la Métropole de Lyon : calendrier de la veille et index d'Agora."""
    jours = set()
    try:
        with (ROOT / "enregistrement" / "config.toml").open("rb") as f:
            seances = tomllib.load(f).get("surveillance", {}).get("seances", [])
        jours |= {date.fromisoformat(x[:10]) for x in seances}
    except (OSError, ValueError, tomllib.TOMLDecodeError) as e:
        log.warning("Calendrier de la veille illisible (%s)", e)
    try:
        jours |= {r.date for r in agora.fetch_index(s or reseau.session()) if r.instance == INSTANCE}
    except Exception as e:
        log.warning("Index d'Agora illisible (%s)", e)
    return jours


def candidats_direct(conn, settings: Settings) -> list[Candidat]:
    """Lives de la Métropole de Lyon enregistrés par la veille et terminés, pas encore traités.
    Seuls comptent les jours de conseil : la veille peut capter un autre live de la chaîne."""
    c = collectivites.par_slug(collectivites.DEFAUT)
    if not c.enregistrement or enregistrement_en_cours():
        return []
    termines = enregistrements_termines(settings.recordings_dir)
    conseils = dates_conseil() if termines else set()
    out = []
    for jour, fichiers in termines.items():
        if jour not in conseils:
            log.debug("Enregistrement du %s : pas un jour de conseil, ignoré", jour)
            continue
        suivi = ligne_suivi(conn, c, jour)
        deja = set(json.loads(suivi["enregistrements"] or "[]")) if suivi else set()
        nouveaux = [p.name for p in fichiers if p.name not in deja]
        if not nouveaux:
            continue
        if suivi and suivi["statut"] == "erreur" and suivi["echecs"] >= ECHECS_MAX:
            continue
        base = etat_base(conn, c, jour)
        options = {"transcrire": True}
        # Vidéos déjà retenues pour la séance (manifeste) : l'étape 1 ne cherche plus les autres ; un
        # second live du même jour (reprise après une coupure) lui est donc donné explicitement.
        manifeste = settings.seance_dir(INSTANCE, jour, c.slug) / "manifeste.json"
        retenues = [v["id"] for v in json.loads(manifeste.read_text()).get("videos", [])] if manifeste.exists() else []
        if retenues:
            ids = [ENREGISTREMENT.match(p.name).group(2) for p in fichiers]
            options["video_ids"] = list(dict.fromkeys(retenues + ids))
        out.append(Candidat(c, jour, None, max(1, base["niveau"] if base else 1),
                            f"live enregistré ({len(nouveaux)} fichier(s))", options, sorted(deja | set(nouveaux))))
    return out


# ── Traitement d'une séance ─────────────────────────────────────────────────────

def classer(settings: Settings, c: Collectivite, jour: date) -> str | None:
    """Classement des délibérations de la séance par le modèle de langue ; refait si de nouvelles
    délibérations sont arrivées depuis. Renvoie un message d'erreur, ou None."""
    conf = llm.configuration()
    if conf is None:
        return "modèle de langue non configuré (LLM_URL, LLM_CLE)"
    conn = sqlite3.connect(settings.db_path)
    try:
        classement_llm.SORTIE.mkdir(parents=True, exist_ok=True)
        jour_txt = jour.isoformat()
        path = classement_llm.SORTIE / nom_fichier(INSTANCE, jour_txt, c.slug)
        refaire = False
        if path.exists():
            with path.open(newline="") as f:
                classees = {r["numero"] for r in csv.DictReader(f)}
            refaire = bool({d["numero"] for d in classement_llm.deliberations(conn, jour_txt, c.id)} - classees)
        classement_llm.classer(conn, [jour_txt], conf[1], refaire, c)
        return None
    except Exception as e:
        log.exception("Classement par le modèle de langue impossible")
        return f"classement par le modèle de langue impossible ({type(e).__name__} : {e})"
    finally:
        conn.close()


def _derniere_erreur(conn, cand: Candidat, depuis: str) -> str:
    row = conn.execute("""SELECT etape, nom, message FROM journal WHERE collectivite_id = ? AND instance = ?
                          AND date = ? AND statut = 'erreur' AND debut >= ? ORDER BY id DESC LIMIT 1""",
                       (cand.c.id, INSTANCE, cand.jour.isoformat(), depuis)).fetchone()
    return f"étape {row['etape']} ({row['nom']}) : {row['message']}" if row else "erreur (voir le journal)"


def traiter(settings: Settings, conn, cand: Candidat) -> str | None:
    """Étapes 1 à 4, classement, étapes 5 à 11. Renvoie un message d'erreur, ou None."""
    debut = datetime.now().isoformat(timespec="seconds")
    etapes = flux.liste_etapes()

    def lancer(premiere: int, derniere: int) -> bool:
        ctx = flux.Contexte(settings, INSTANCE, cand.jour, dict(cand.options), niveau=cand.niveau,
                            collectivite=cand.c)
        try:
            return flux.executer(ctx, [e for e in etapes if premiere <= e.numero <= derniere])
        finally:
            ctx.close()

    if not lancer(1, 4):
        return _derniere_erreur(conn, cand, debut)
    erreur_classement = classer(settings, cand.c, cand.jour)
    if not lancer(5, etapes[-1].numero):
        return _derniere_erreur(conn, cand, debut)
    return erreur_classement


def enregistrer(conn, cand: Candidat, avant: dict | None, erreur: str | None) -> None:
    """Inscrit le passage dans la table suivi et prévient des nouveautés et des erreurs."""
    apres = etat_base(conn, cand.c, cand.jour)
    suivi = ligne_suivi(conn, cand.c, cand.jour)
    echecs = (suivi["echecs"] + 1 if suivi and suivi["statut"] == "erreur" else 1) if erreur else 0
    # Mode direct (sources non relevées) : empreinte effacée après un succès, pour que le passage de
    # nuit relève les sources et complète la séance ; gardée après un échec.
    emp = cand.empreinte if cand.empreinte is not None else (suivi or {}).get("empreinte") if erreur else None
    enregs = json.dumps(cand.enregistrements) if cand.enregistrements and not erreur else (suivi or {}).get("enregistrements")
    with conn:
        conn.execute("""INSERT INTO suivi (collectivite_id, instance, date, empreinte, niveau, enregistrements,
                                           statut, message, echecs, dernier_passage)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT (collectivite_id, instance, date) DO UPDATE SET
                          empreinte = excluded.empreinte, niveau = excluded.niveau,
                          enregistrements = excluded.enregistrements, statut = excluded.statut,
                          message = excluded.message, echecs = excluded.echecs,
                          dernier_passage = excluded.dernier_passage""",
                     (cand.c.id, INSTANCE, cand.jour.isoformat(), emp, apres["niveau"] if apres else None, enregs,
                      "erreur" if erreur else "ok", erreur or cand.raison, echecs,
                      datetime.now().isoformat(timespec="seconds")))
    if erreur:
        log.warning("%s : en erreur (%d fois) : %s", cand.libelle, echecs, erreur)
        if echecs == 1:
            prevenir(f"Erreur · {cand.libelle}", f"{erreur}\nNouvel essai au prochain passage.", "high")
        elif echecs == ECHECS_MAX:
            prevenir(f"Abandon · {cand.libelle}", f"{echecs} échecs d'affilée, plus retentée tant que sa source "
                     f"ne change pas.\nDernière erreur : {erreur}", "high")
        return
    message = nouveaute(cand, avant, apres)
    log.info("%s : %s", cand.libelle, message or "à jour, rien de neuf à publier")
    if message:
        prevenir(cand.libelle, f"{message}\n{SITE}/#/{cand.c.slug}/seance/{apres['id']}")


def nouveaute(cand: Candidat, avant: dict | None, apres: dict | None) -> str | None:
    """Ce qu'il y a de neuf en ligne après le passage (None : rien)."""
    if apres is None:
        return None
    n = apres["niveau"]
    detail = [f"{apres['delibs']} délibération(s)" if apres["delibs"] else None,
              "vidéo" if apres["videos"] else None, "résumé" if apres["resume"] else None]
    detail = ", ".join(d for d in detail if d)
    if avant is None:
        return f"En ligne au niveau {n} ({flux.NIVEAUX[n]})" + (f" : {detail}" if detail else "")
    if n > avant["niveau"]:
        return f"Niveau {avant['niveau']} → {n} ({flux.NIVEAUX[n]})" + (f" : {detail}" if detail else "")
    if apres["videos"] and not avant["videos"]:
        return f"Vidéo ajoutée (niveau {n})"
    if apres["resume"] and not avant["resume"]:
        return f"Résumé ajouté (niveau {n})"
    return None


# ── Notifications ───────────────────────────────────────────────────────────────

def reglage(cle: str) -> str | None:
    """Réglage des notifications : environnement, sinon ~/.config/conseils-ouverts/suivi.env."""
    if val := os.environ.get(cle):
        return val
    try:
        lignes = FICHIER_ENV.read_text().splitlines()
    except OSError:
        return None
    for ligne in lignes:
        k, _, v = ligne.strip().removeprefix("export ").partition("=")
        if k.strip() == cle and v.strip():
            return v.strip().strip("'\"")
    return None


class _HTTPSIPv4(urllib.request.HTTPSHandler):
    """ntfy.sh compte le quota des comptes gratuits par adresse, et en IPv6 par bloc entier : celui de
    l'hébergeur, partagé avec ses autres clients, est épuisé chaque jour. Le serveur passe donc par l'IPv4
    (une socket IPv6 ne peut pas se lier à 0.0.0.0 : create_connection essaie l'adresse suivante)."""

    def https_open(self, req):
        return self.do_open(functools.partial(http.client.HTTPSConnection, source_address=("0.0.0.0", 0)),
                            req, context=self._context)


_ntfy = urllib.request.build_opener(_HTTPSIPv4)


def prevenir(titre: str, message: str, priorite: str = "default") -> None:
    """Notification ntfy ; recopiée par e-mail si NTFY_EMAIL est réglé (ntfy l'envoie lui-même ;
    ntfy.sh refuse l'e-mail sans compte : jeton d'accès dans NTFY_JETON)."""
    url = reglage("NTFY_URL")
    if not url:
        return
    # Titre passé en paramètre d'URL : les en-têtes HTTP gèrent mal les accents.
    params = {"title": titre, "priority": priorite, "tags": "classical_building"}
    if email := reglage("NTFY_EMAIL"):
        params["email"] = email
    entetes = {"Authorization": f"Bearer {jeton}"} if (jeton := reglage("NTFY_JETON")) else {}
    for essai in ([params, {k: v for k, v in params.items() if k != "email"}] if "email" in params else [params]):
        req = urllib.request.Request(f"{url}?{urllib.parse.urlencode(essai)}", data=message.encode(), method="POST",
                                     headers=entetes)
        try:
            _ntfy.open(req, timeout=15).close()
            return
        except urllib.error.HTTPError as e:
            # E-mail refusé (ntfy.sh sans compte, quota du jour atteint) : la notification part sans.
            log.warning("Notification ntfy refusée (HTTP %s : %s)", e.code, e.read()[:200].decode("utf-8", "replace"))
        except OSError as e:
            log.warning("Notification ntfy impossible : %s", e)
            return


# ── Commandes ───────────────────────────────────────────────────────────────────

def verrou(settings: Settings, attente_s: float):
    """Prend le verrou du suivi (fichier ouvert à garder jusqu'à la fin), ou None après l'attente."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    f = (settings.data_dir / ".suivi.lock").open("w")
    fin = time.monotonic() + attente_s
    while True:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except BlockingIOError:
            if time.monotonic() >= fin:
                f.close()
                return None
            time.sleep(min(60, max(1, fin - time.monotonic())))


def lister(conn, choisies: list[Collectivite], cookies: Path | None = None) -> tuple[list[Candidat], list[str]]:
    s = reseau.session()
    candidats, erreurs = [], []
    for c in choisies:
        try:
            cands, errs = candidats_lyon(conn, c, s) if c.historique else candidats_generique(conn, c, s, cookies)
        except Exception as e:
            log.exception("%s : liste des séances illisible", c.nom)
            erreurs.append(f"{c.nom} : liste des séances illisible ({type(e).__name__} : {e})")
            continue
        log.info("%s : %d séance(s) à traiter%s", c.nom, len(cands),
                 "".join(f"\n    {x.jour} niveau {x.niveau} · {x.raison}" for x in cands))
        candidats += cands
        erreurs += errs
    return candidats, erreurs


def passer(settings: Settings, conn, candidats: list[Candidat]) -> int:
    n_erreurs = 0
    for cand in candidats:
        log.info("═══ %s · niveau %d · %s", cand.libelle, cand.niveau, cand.raison)
        avant = etat_base(conn, cand.c, cand.jour)
        t0 = time.monotonic()
        try:
            erreur = traiter(settings, conn, cand)
        except Exception as e:      # ne devrait pas arriver : flux.executer journalise ses erreurs
            log.exception("Traitement interrompu")
            erreur = f"{type(e).__name__} : {e}"
        enregistrer(conn, cand, avant, erreur)
        log.info("    %s en %.0f min", "en erreur" if erreur else "terminé", (time.monotonic() - t0) / 60)
        n_erreurs += bool(erreur)
    return n_erreurs


def etat(conn) -> str:
    noms = {c.id: c.slug for c in collectivites.toutes()}
    rows = conn.execute("SELECT * FROM suivi ORDER BY date DESC, collectivite_id").fetchall()
    if not rows:
        return "Aucune séance suivie pour l'instant."
    lignes = [f"{'collectivité':<20} {'séance':<10}  niv.  {'statut':<10} {'dernier passage':<19}  message"]
    for r in rows:
        statut = r["statut"] + (f" ×{r['echecs']}" if r["echecs"] else "")
        lignes.append(f"{noms.get(r['collectivite_id'], r['collectivite_id']):<20} {r['date']:<10}  "
                      f"{r['niveau'] or '-':>4}  {statut:<10} {r['dernier_passage']:<19}  {r['message'] or ''}")
    return "\n".join(lignes)


def initialiser(conn, candidats: list[Candidat]) -> int:
    """Point de départ : l'état actuel des sources est relevé pour les séances déjà en base."""
    n = 0
    with conn:
        for cand in candidats:
            base = etat_base(conn, cand.c, cand.jour)
            if base is None:
                continue        # séance absente : elle sera traitée au prochain passage
            conn.execute("""INSERT INTO suivi (collectivite_id, instance, date, empreinte, niveau, statut, message,
                                               dernier_passage) VALUES (?, ?, ?, ?, ?, 'initialise', ?, ?)
                            ON CONFLICT (collectivite_id, instance, date) DO UPDATE SET
                              empreinte = excluded.empreinte, niveau = excluded.niveau, statut = excluded.statut,
                              message = excluded.message, echecs = 0, dernier_passage = excluded.dernier_passage""",
                         (cand.c.id, INSTANCE, cand.jour.isoformat(), cand.empreinte, base["niveau"],
                          f"état initial ({cand.raison})", datetime.now().isoformat(timespec="seconds")))
            n += 1
    return n


def journaliser(settings: Settings) -> None:
    dossier = settings.data_dir / "journaux"
    dossier.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    fichier = logging.FileHandler(dossier / f"suivi-{date.today():%Y-%m}.log", encoding="utf-8")
    fichier.setFormatter(fmt)
    logging.getLogger().addHandler(fichier)


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m traitement.suivi", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-d", "--donnees", type=Path, default=ROOT / "donnees")
    parser.add_argument("--cookies", type=Path, default=ROOT / "enregistrement" / "cookies.txt",
                        help="cookies YouTube (défaut : enregistrement/cookies.txt, s'il existe)")
    sub = parser.add_subparsers(dest="commande", required=True)
    for nom in ("nuit", "initialiser"):
        p = sub.add_parser(nom)
        p.add_argument("-c", "--collectivite", action="append", help="slug (répétable ; défaut : toutes)")
        if nom == "nuit":
            p.add_argument("--simulation", action="store_true", help="liste ce qui serait traité, sans rien traiter")
    sub.add_parser("direct").add_argument("--simulation", action="store_true")
    sub.add_parser("etat")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    settings = Settings(data_dir=args.donnees.resolve(), cookies=args.cookies if args.cookies.exists() else None)
    simulation = getattr(args, "simulation", False)

    if args.commande == "etat":
        conn = db.connect(settings.db_path)
        try:
            print(etat(conn))
        finally:
            conn.close()
        return 0

    attente = ATTENTE_VERROU_H * 3600 if args.commande == "nuit" and not simulation else 0
    lock = verrou(settings, attente)
    if lock is None:
        if args.commande == "direct":
            return 0            # un passage est en cours : nouvel essai dans 15 min
        log.error("Un autre passage du suivi est en cours (verrou %s)", settings.data_dir / ".suivi.lock")
        return 1
    if not simulation and args.commande == "nuit":
        journaliser(settings)
    conn = db.connect(settings.db_path)
    try:
        if args.commande == "direct":
            candidats, erreurs = candidats_direct(conn, settings), []
            if not candidats:
                return 0        # rien à faire : rien au journal (passage toutes les 15 min)
            if not simulation:
                journaliser(settings)
        else:
            choisies = ([collectivites.par_slug(s) for s in args.collectivite] if args.collectivite
                        else collectivites.toutes())
            log.info("Suivi : %s", ", ".join(c.slug for c in choisies))
            candidats, erreurs = lister(conn, choisies, settings.cookies)
        if args.commande == "initialiser":
            print(f"{initialiser(conn, candidats)} séance(s) relevée(s) comme point de départ")
            return 0
        if simulation:
            for x in candidats:
                print(f"{x.c.slug:<20} {x.jour}  niveau {x.niveau}  {x.raison}"
                      + (f"  {x.options}" if x.options else ""))
            for e in erreurs:
                print(f"erreur : {e}")
            return 0
        n_erreurs = passer(settings, conn, candidats)
        if erreurs:
            prevenir("Erreur · suivi des séances", "\n".join(erreurs), "high")
        log.info("Bilan : %d séance(s) traitée(s), %d en erreur, %d source(s) illisible(s)",
                 len(candidats) - n_erreurs, n_erreurs, len(erreurs))
        return 1 if n_erreurs or erreurs else 0
    finally:
        conn.close()
        lock.close()


if __name__ == "__main__":
    sys.exit(main())
