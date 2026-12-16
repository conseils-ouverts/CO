"""Webdelib+ de Digitech, version standard (Ville de Lyon) : même logiciel qu'Agora, présentation
différente (jsp/seances.jsp, jsp/seance_agenda.jsp).

Index : liens « Conseil Municipal du 22 janvier 2026 » (page de la séance) et liens directs vers
les PDF « Procès-verbal de la séance du … », « Ordre du jour de la séance du … », « Compte rendu de
la séance du … », « Liste des délibérations examinées de la séance du … ».
Page de séance : une table par commission (titre h3 « 1 - Finances - … »), une ligne par
délibération (numéro D_26_0821, titre, lien « Acte numéro … », annexes, dates).
"""

import re
from datetime import date, datetime
from urllib.parse import quote, urljoin

from bs4 import BeautifulSoup

from ...outils.textes import espaces, parse_date_fr
from . import DelibSource, DocSource, SeanceSource

DOCS = (("Procès-verbal", "pv"), ("Ordre du jour", "ordre_du_jour"), ("Compte rendu", "compte_rendu"),
        ("Liste des délibérations examinées", "liste"))


def _date(texte: str) -> date | None:
    if m := re.search(r"(\d{2})/(\d{2})/(\d{4})", texte):
        return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    if m := re.search(r"(\d{1,2}(?:er)? \w+ \d{4})", texte):
        return parse_date_fr(m.group(1))
    return None


def fichier(url: str) -> str:
    """openfile.jsp renvoie une page qui redirige (en JavaScript) vers showFile.jsp, qui sert le PDF."""
    return re.sub(r"jsp/openfile\.jsp\?", "jsp/showFile.jsp?", url)


def _get(s, url: str) -> str:
    r = s.get(url, timeout=(15, 120))
    r.raise_for_status()
    r.encoding = r.encoding if r.encoding and r.encoding.lower() != "iso-8859-1" else "utf-8"
    return r.text


def seances(c, s) -> list[SeanceSource]:
    base, assemblee = c.source["base"], c.source.get("assemblee", "Conseil Municipal")
    index = urljoin(base, "jsp/seances.jsp?role=usager")
    soup = BeautifulSoup(_get(s, index), "html.parser")
    found: dict[date, SeanceSource] = {}
    docs: dict[date, dict[str, DocSource]] = {}
    for a in soup.find_all("a", title=True):
        title, href = espaces(a["title"]), urljoin(index, a.get("href", ""))
        if title.startswith(f"{assemblee} du") and "seance_agenda" in href:
            if d := _date(title):
                found.setdefault(d, SeanceSource(d, title, href))
            continue
        for prefixe, kind in DOCS:
            if title.startswith(prefixe) and "openfile" in href and (d := _date(title)):
                docs.setdefault(d, {})[kind] = DocSource(kind, fichier(href), title)
    for d, kinds in docs.items():
        if d not in found:     # séance annoncée (ordre du jour de la prochaine séance)
            found[d] = SeanceSource(d, f"{assemblee} du {d:%d/%m/%Y}",
                                    urljoin(base, f"jsp/seance_agenda.jsp?date={d:%d-%m-%Y}&assembly="
                                                  f"{quote(assemblee)}&type=apres&role=usager"))
        if "compte_rendu" not in kinds and "liste" in kinds:
            kinds["compte_rendu"] = kinds["liste"]
        found[d].documents = [v for k, v in kinds.items() if k != "liste"]
    return sorted(found.values(), key=lambda x: x.date)


def deliberations(c, s, seance: SeanceSource) -> list[DelibSource]:
    if not seance.url:
        return []
    soup = BeautifulSoup(_get(s, seance.url), "html.parser")
    out = []
    for table in soup.find_all("table"):
        h3 = table.find_previous("h3")
        commission = None
        if h3 and (m := re.match(r"\s*\d+\s*-\s*(.+)", h3.get_text(" ", strip=True))):
            commission = espaces(m.group(1))
            if commission.lower().startswith("hors commission"):
                commission = None
        for tr in table.find_all("tr"):
            cells = tr.find_all("td")
            if len(cells) < 3:
                continue
            numero = espaces(cells[0].get_text())
            if not re.match(r"^[A-Z]{0,3}_?\d{2,4}[_/-]\d{2,5}$", numero):
                continue
            body = cells[1]
            parts = []
            for child in body.children:
                if getattr(child, "name", None) == "a":
                    break
                parts.append(child.get_text() if hasattr(child, "get_text") else str(child))
            titre = espaces("".join(parts)).rstrip(" -")
            acte = body.find("a", title=re.compile(r"^Acte"))
            pub = None
            for cell in cells[2:]:
                t = espaces(cell.get_text())
                if re.match(r"\d{2}/\d{2}/\d{4}$", t):
                    pub = datetime.strptime(t, "%d/%m/%Y").date().isoformat()   # la dernière : publication
            out.append(DelibSource(
                numero=numero, titre=titre, ordre=len(out) + 1, commission=commission,
                url=fichier(urljoin(seance.url, acte["href"])) if acte else None, date_publication=pub,
                statut="adoptee",   # seules les délibérations adoptées sont publiées comme actes
                annexes=[fichier(urljoin(seance.url, a["href"])) for a in body.find_all("a", title=re.compile(r"^Annexe"))],
            ))
    return out
