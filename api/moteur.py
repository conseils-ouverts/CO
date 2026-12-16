"""Moteur de recherche : de la saisie libre à la requête FTS5, et ordre des résultats.

Lecture de la saisie, à la manière des grands moteurs :
- les mots doivent tous être présents (ET) ; les mots vides (le, de, à…) sont ignorés, sauf
  dans une expression ou si la requête n'a que cela ;
- chaque mot trouve aussi ses variantes (pluriel, féminin : « collège » trouve « collèges »)
  mais plus d'autres mots qui commencent pareil (« métro » ne trouve plus « Métropole ») ;
- des mots reliés par un tiret forment une expression (« Part-Dieu ») ; une lettre ou un
  chiffre isolé se colle au mot précédent (« métro E », « ligne B ») ; l'élision tombe
  (« l'investissement » → « investissement ») ;
- syntaxe : "expression exacte", -mot (exclu), mot1 OR mot2 (ou OU).

Classement par paliers (voir `paliers`) : d'abord les documents dont le titre contient la requête
entière, puis tous ses mots, puis ceux dont le texte contient la requête entière telle quelle,
enfin l'ordre BM25.

Les variantes d'un mot viennent du vocabulaire réellement indexé (tables fts5vocab
temporaires, créées sur la connexion en lecture seule) : rien à recalculer à l'indexation.
"""

import re
import sqlite3
import unicodedata
from dataclasses import dataclass

TABLES = ("recherche_deliberation", "recherche_intervention", "recherche_sous_titre")
VIDES = frozenset("""a à au aux avec ce ces d de des du en et l la le les leur leurs ou où par pour qu que qui
    sa se ses son sur un une y""".split())
ELISIONS = frozenset("c d j l m n qu s t jusqu lorsqu puisqu quoiqu".split())
APOSTROPHES = "'’`"
MAX_VARIANTES = 12


def plat(mot: str) -> str:
    """Comme le tokenizer des index : minuscules, sans accents (« Métro » → « metro »)."""
    mot = unicodedata.normalize("NFD", mot.lower().replace("œ", "oe").replace("æ", "ae"))
    return "".join(c for c in mot if unicodedata.category(c) != "Mn")


def racine(mot: str) -> str:
    """Racine « minimale » d'un mot français (algorithme de Savoy, celui du FrenchMinimalStemmer
    de Lucene) : pluriel, féminin, -er. Prudente à dessein : « métropole » et « métro » restent
    distincts. Les mots de moins de 5 lettres et ceux qui ont des chiffres ne changent pas."""
    m = plat(mot)
    if len(m) < 5 or any(c.isdigit() for c in m):
        return m
    if m.endswith("x"):
        return m[:-3] + "al" if m.endswith("aux") else m[:-1]
    for fin in "sre":
        if m.endswith(fin):
            m = m[:-1]
    if m.endswith("e"):
        m = m[:-1]
    if len(m) > 2 and m[-1] == m[-2]:
        m = m[:-1]
    return m


def _phrase(mots: list[str]) -> str:
    return '"' + " ".join(m.replace('"', "") for m in mots) + '"'


@dataclass
class Requete:
    """Requête FTS5 prête à l'emploi. `match` filtre ; `titre(col)` et `expression` servent au
    classement."""
    positif: str               # tous les termes requis (sans les exclusions)
    exclus: str | None         # termes exclus, en une alternative
    expression: str | None     # la requête entière, mot à mot, si elle a plusieurs mots

    @property
    def match(self) -> str:
        return f"{self.positif} NOT ({self.exclus})" if self.exclus else self.positif

    def dans(self, colonne: str) -> str:
        return f"{colonne} : ({self.positif})"


def _jetons(q: str) -> list[tuple[str, str]]:
    """Découpe la saisie : ('expr', texte entre guillemets), ('exclu', mot), ('ou', ''), ('mot', jeton)."""
    out = []
    for m in re.finditer(r'"([^"]*)"?|(\S+)', q):
        if m.group(1) is not None:
            out.append(("expr", m.group(1)))
        elif m.group(2) in ("OR", "OU"):
            out.append(("ou", ""))
        elif m.group(2).startswith("-") and len(m.group(2)) > 1:
            out.append(("exclu", m.group(2)[1:]))
        else:
            out.append(("mot", m.group(2)))
    return out


def _mots(jeton: str) -> list[str]:
    """Mots d'un jeton : l'élision tombe, le reste (tirets, apostrophes internes) est gardé."""
    parties = re.split(f"[{APOSTROPHES}]", jeton)
    while len(parties) > 1 and plat(parties[0]) in ELISIONS:
        parties = parties[1:]
    return [m for p in parties for m in re.findall(r"\w+", p)]


class _Variantes:
    """Variantes d'un mot présentes dans les index (même racine)."""

    def __init__(self, conn: sqlite3.Connection | None):
        self.tables = []
        if conn is None:
            return
        for t in TABLES:
            try:
                conn.execute(f"CREATE VIRTUAL TABLE IF NOT EXISTS temp.vocab_{t} USING fts5vocab(main, {t}, row)")
                self.tables.append(t)
            except sqlite3.Error:
                pass
        self.conn = conn

    def __call__(self, mot: str) -> list[str]:
        r = racine(mot)
        trouves = {plat(mot)}
        if self.tables and len(r) >= 4:
            debut = r[:-1]
            fin = debut[:-1] + chr(ord(debut[-1]) + 1)
            for t in self.tables:
                for (terme,) in self.conn.execute(f"SELECT term FROM temp.vocab_{t} WHERE term >= ? AND term < ?",
                                                  (debut, fin)):
                    if racine(terme) == r:
                        trouves.add(terme)
        return sorted(trouves, key=lambda t: (t != plat(mot), len(t)))[:MAX_VARIANTES]


def requete(q: str | None, conn: sqlite3.Connection | None = None) -> Requete | None:
    """Saisie libre → requête FTS5, ou None si elle ne cherche rien. Sans connexion, les mots ne
    sont pas étendus à leurs variantes."""
    variantes = _Variantes(conn)
    groupes: list[list[str]] = []       # alternatives (OR) d'un terme, chacune en syntaxe FTS5
    exclus: list[str] = []
    tous: list[str] = []                # mots de la requête, dans l'ordre (expression entière)
    termes: list[tuple[str, list[str], bool]] = []   # (nature, mots, relié au précédent par OR)
    ou = False
    for nature, texte in _jetons(q or ""):
        if nature == "ou":
            ou = bool(termes)
            continue
        mots = _mots(texte)
        if not mots:
            continue
        if nature == "exclu":
            exclus.append(_phrase(mots))
            continue
        tous += mots
        # Une lettre ou un chiffre isolé prolonge le terme précédent : « métro E », « ligne B ».
        if (nature == "mot" and len(mots) == 1 and len(mots[0]) == 1 and plat(mots[0]) not in VIDES
                and termes and termes[-1][0] != "expr" and not ou):
            termes[-1] = ("colle", termes[-1][1] + mots, termes[-1][2])
            continue
        termes.append(("expr" if nature == "expr" or len(mots) > 1 else "mot", mots, ou))
        ou = False
    if not termes:
        return None
    seulement_vides = all(n == "mot" and plat(m[0]) in VIDES for n, m, _ in termes)
    for nature, mots, alternative in termes:
        if nature == "mot" and plat(mots[0]) in VIDES and not seulement_vides:
            continue
        if nature == "mot" and conn is not None:
            alternatives = [_phrase([v]) for v in variantes(mots[0])]
            fts = alternatives[0] if len(alternatives) == 1 else "(" + " OR ".join(alternatives) + ")"
        else:
            fts = _phrase(mots)
        if alternative and groupes:
            groupes[-1].append(fts)
        else:
            groupes.append([fts])
    positif = " AND ".join(g[0] if len(g) == 1 else "(" + " OR ".join(g) + ")" for g in groupes)
    return Requete(positif=positif, exclus=" OR ".join(exclus) or None,
                   expression=_phrase(tous) if len(tous) > 1 else None)


def paliers(table: str, r: Requete, rowid: str = "f.rowid", titre: str | None = None) -> tuple[list[str], list]:
    """Critères de tri qui précèdent le BM25, du plus fort au plus faible : la requête entière dans
    le titre, tous les mots dans le titre, la requête entière dans le texte. Renvoie (expressions
    SQL « … DESC », paramètres)."""
    tests = []
    if titre and r.expression:
        tests.append(f"{titre} : {r.expression}")
    if titre:
        tests.append(r.dans(titre))
    if r.expression:
        tests.append(r.expression)
    return ([f"({rowid} IN (SELECT rowid FROM {table} WHERE {table} MATCH ?)) DESC" for _ in tests], tests)
