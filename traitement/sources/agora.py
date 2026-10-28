"""Lecture du portail Agora de la Métropole de Lyon (séances, délibérations, PV, CR).

Agora n'a pas d'API : on lit ses pages HTML. Les liens vers les PDF sont des jetons
opaques (`jsp/openfile.jsp?pdf=…`), stables dans le temps mais impossibles à construire :
il faut les relever sur les pages.
"""

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from ..outils.textes import date_fr, espaces, parse_date_fr

log = logging.getLogger(__name__)

BASE = "https://agora.grandlyon.com/portail/"
# L'index est servi de façon inégale : voir fetch_index.
INDEX_URL = BASE + "seances?role=usager&format=html"
ASSEMBLY = {"conseil": "Conseil", "commission_permanente": "Commission permanente"}

SEANCE_TITLE = re.compile(r"^(Conseil|Commission permanente) du (.+)$", re.IGNORECASE)
PV_CR_TITLE = re.compile(r"^(PV|CR) (?:du|de la) (conseil|commission permanente) du (.+)$", re.IGNORECASE)
NUMERO = re.compile(r"\b(\d{4}-\d{4})\b")


@dataclass
class SeanceRef:
    """Une séance telle que listée dans l'index d'Agora."""
    instance: str
    date: date
    url: str | None = None
    url_pv: str | None = None
    url_cr: str | None = None
    url_odj: str | None = None     # ordre du jour (PDF), publié avant la séance

    @property
    def titre(self) -> str:
        return f"{ASSEMBLY[self.instance]} du {date_fr(self.date)}"


@dataclass
class DeliberationRef:
    numero: str
    titre: str
    url: str
    date_publication: date | None
    annexes: list[str] = field(default_factory=list)


@dataclass
class SeancePage:
    titre: str
    informations: str
    deliberations: list[DeliberationRef]


def _instance(label: str) -> str:
    return "conseil" if label.lower() == "conseil" else "commission_permanente"


def _get(s: requests.Session, url: str) -> str:
    """Récupère une page en vérifiant qu'elle est complète : Agora en renvoie parfois des tronquées."""
    for attempt in range(1, 4):
        r = s.get(url, timeout=(15, 120))
        r.raise_for_status()
        r.encoding = "utf-8"    # servi en text/plain sans jeu de caractères, mais c'est de l'UTF-8
        if "</html>" in r.text:
            return r.text
        log.warning("Page tronquée (%d octets), nouvel essai %d/3 : %s", len(r.text), attempt, url)
        time.sleep(5 * attempt)
    raise RuntimeError(f"Agora renvoie une page incomplète : {url}")


def fetch_index(s: requests.Session, reads: int = 4) -> list[SeanceRef]:
    """Index des séances. Le serveur renvoie selon les requêtes des versions plus ou moins
    complètes de la même page : on la lit plusieurs fois et on fusionne."""
    merged: dict[tuple[str, date], SeanceRef] = {}
    for _ in range(reads):
        for r in parse_index(_get(s, INDEX_URL)):
            known = merged.setdefault((r.instance, r.date), r)
            known.url = known.url or r.url
            known.url_pv = known.url_pv or r.url_pv
            known.url_cr = known.url_cr or r.url_cr
            known.url_odj = known.url_odj or r.url_odj
    return sorted(merged.values(), key=lambda r: (r.date, r.instance))


def parse_index(html: str) -> list[SeanceRef]:
    refs: dict[tuple[str, date], SeanceRef] = {}

    def ref(instance: str, day: date) -> SeanceRef:
        return refs.setdefault((instance, day), SeanceRef(instance, day))

    for a in BeautifulSoup(html, "html.parser").find_all("a", title=True):
        title, href = espaces(a["title"]), urljoin(INDEX_URL, a.get("href", ""))
        if m := PV_CR_TITLE.match(title):
            if day := parse_date_fr(m.group(3)):
                r = ref(_instance(m.group(2)), day)
                if m.group(1).upper() == "PV":
                    r.url_pv = href
                else:
                    r.url_cr = href
        elif m := SEANCE_TITLE.match(title):
            if day := parse_date_fr(m.group(2)):
                if "/seances/" in href:
                    ref(_instance(m.group(1)), day).url = href
                elif "openfile" in href:
                    # « Ordre du jour de la prochaine séance » : lien direct vers le PDF.
                    ref(_instance(m.group(1)), day).url_odj = href
    return sorted(refs.values(), key=lambda r: (r.date, r.instance))


def seance_url(instance: str, day: date) -> str:
    return (f"{BASE}seances/{day:%d-%m-%Y}?assembly={ASSEMBLY[instance]}"
            "&type=apres&role=usager&format=html")


def fetch_seance_page(s: requests.Session, ref: SeanceRef) -> str:
    return _get(s, ref.url or seance_url(ref.instance, ref.date))


def parse_seance_page(html: str, page_url: str) -> SeancePage:
    soup = BeautifulSoup(html, "html.parser")
    section = soup.find("section")
    if section is None:
        raise ValueError("Page de séance sans contenu")
    h2 = section.find("h2")
    titre = espaces(h2.get_text()) if h2 else ""

    # Bandeau : lignes « - … » entre le titre et la liste des délibérations.
    infos = []
    for node in (h2.find_all_next(string=True) if h2 else []):
        if node.find_parent("h3") or node.find_parent("table"):
            break
        if node.find_parent("h2"):
            continue
        if text := espaces(node).lstrip("- ").strip():
            infos.append(text)

    delibs = []
    for tr in section.find_all("tr"):
        num = tr.find("td", class_="numDelib")
        if not num or not (m := NUMERO.search(num.get_text())):
            continue
        cells = tr.find_all("td")
        body = cells[1]
        acte = body.find("a", title=re.compile(r"^Acte"))
        # Le titre est le texte qui précède le premier lien.
        parts = []
        for child in body.children:
            if getattr(child, "name", None) == "a":
                break
            parts.append(child.get_text() if hasattr(child, "get_text") else str(child))
        title = espaces("".join(parts)).rstrip(" -")
        pub = None
        if (pub_text := espaces(cells[-1].get_text())) and re.match(r"\d{2}/\d{2}/\d{4}$", pub_text):
            pub = datetime.strptime(pub_text, "%d/%m/%Y").date()
        delibs.append(DeliberationRef(
            numero=m.group(1),
            titre=title,
            url=urljoin(page_url, acte["href"]) if acte else "",
            date_publication=pub,
            annexes=[urljoin(page_url, a["href"])
                     for a in body.find_all("a", title=re.compile(r"^Annexe"))],
        ))
    return SeancePage(titre=titre, informations="\n".join(infos), deliberations=delibs)


def numeros_retires(informations: str) -> set[str]:
    """Numéros des délibérations « retirées de l'ordre du jour » d'après le bandeau."""
    retires = set()
    for line in informations.splitlines():
        if "retiré" in line.lower():
            retires.update(NUMERO.findall(line))
    return retires
