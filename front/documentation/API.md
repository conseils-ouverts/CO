# API publique — Conseils ouverts

Les données du **Conseil de la Métropole de Lyon** depuis avril 2020, en lecture seule, sans clé
et sans inscription : séances, délibérations, débats (procès-verbaux), votes, élus et groupes
politiques, texte des vidéos.

- Adresse : `https://conseils-ouverts.org/api/v1`
- Référence interactive (essayer chaque requête) : [/api/v1/docs](/api/v1/docs) · schéma OpenAPI : [/api/v1/openapi.json](/api/v1/openapi.json)
- Format : JSON, UTF-8. Dates au format `AAAA-MM-JJ`.
- Limite : **60 requêtes par minute et par adresse IP**. Au-delà, réponse `429` avec un en-tête
  `Retry-After` (secondes à attendre).
- Pour un modèle de langue (Claude, ChatGPT…), préférer le [serveur MCP](/documentation/?doc=mcp).

## Ce que contiennent les données

| Donnée | Source | Depuis |
|---|---|---|
| Séances, ordre du jour, délibérations (texte, commission, rapporteur, résultat) | portail Agora de la Métropole | 2020 |
| Débats : chaque prise de parole, avec l'orateur | procès-verbal officiel (PV) | 2020 |
| Votes par groupe politique | annexe des votes du PV | juin 2020 |
| Votes nominatifs (chaque élu, procurations) | annexe des votes du PV | 2024 |
| Élus, groupes politiques, appartenance datée (entrées, départs, sources) | pages officielles, PV, presse | 2020 |
| Texte horodaté des vidéos | sous-titres automatiques YouTube ou transcription Whisper | 2020 |
| Thématiques, montant engagé, moments clés, articles de presse | calculés par la plateforme | 2020 |

Le **procès-verbal fait foi**. Le texte des vidéos est une transcription automatique : il ne dit
pas qui parle et se trompe parfois, notamment sur les noms propres. Les thématiques sont relues à
la main pour certaines séances (`classement : "manuel"`) et attribuées par un modèle de langue
pour les autres (`"modele-de-langue"` : thème juste environ 9 fois sur 10, type d'acte plus souvent
encore).

## Conventions

**Sources.** Chaque objet a un champ `sources` avec les liens à citer : `pv` (PDF officiel du
procès-verbal à la page concernée), `video` (YouTube, à l'instant exact), `agora` (page ou PDF du
portail de la Métropole), `plateforme` (page de conseils-ouverts.org).

**Séances.** Une séance est désignée par sa date : `/seances/2025-12-15`. Paramètre `instance`
(`conseil` par défaut, ou `commission_permanente`).

**Pagination.** Les listes renvoient `{"total", "limite", "decalage", "resultats"}`. `limite`
vaut 50 par défaut (200 au plus) ; `decalage` donne le nombre de résultats à sauter.

**Recherche.** Le paramètre `q` cherche des mots, tous requis, insensible aux accents et à la
casse ; chaque mot trouve aussi ses variantes (`collège` trouve « collèges », `social` trouve
« sociaux », mais `metro` ne trouve pas « Métropole »). Des mots reliés par un tiret forment une
expression (`Part-Dieu`), une lettre isolée se colle au mot précédent (`métro E`). Syntaxe :
`"expression exacte"`, `-mot` pour l'exclure, `mot1 OR mot2`. Les résultats sont alors classés
par pertinence (d'abord la requête entière dans le titre, puis tous ses mots dans le titre, puis
la requête entière dans le texte), avec un `extrait` où les mots trouvés sont entre « ».

## Points d'accès

### Généralités

| Requête | Rôle |
|---|---|
| `GET /statistiques` | Nombre de séances, période couverte, mandats et présidents |
| `GET /recherche?q=` | Recherche dans les trois sources à la fois : délibérations, débats, vidéos |
| `GET /referentiels` | Slugs des thématiques et des types d'acte (pour filtrer) |

### Séances

| Requête | Rôle |
|---|---|
| `GET /seances?annee=&instance=` | Liste des séances, les plus récentes d'abord |
| `GET /seances/{date}` | Détail : vidéos, documents officiels, points de l'ordre du jour, présences, moments clés |
| `GET /seances/{date}/transcription?debut_s=&duree_s=&q=` | Texte horodaté de la vidéo : un passage, ou les passages qui contiennent `q` |

### Délibérations et votes

| Requête | Rôle |
|---|---|
| `GET /deliberations` | Recherche, filtres : `q`, `date`, `depuis`, `jusqua`, `thematique`, `type_acte`, `commission`, `statut` (`adoptee`, `rejetee`, `retiree`), `division` (`consensuel`, `majorite_nette`, `clive`) |
| `GET /deliberations/{numero}` | Détail : texte, thématiques, montant engagé, scrutins et votes par groupe, débat, presse |
| `GET /scrutins/{id}` | Un vote : décompte par groupe et vote de chaque élu |

`division` résume le vote : 1 = unanimité, 0 = moitié pour, moitié contre (calcul : |2p − 1|,
p = part des voix « pour ») ; `consensuel` ≥ 0,8, `majorite_nette` ≥ 0,5, sinon `clive`.

### Débats

| Requête | Rôle |
|---|---|
| `GET /interventions?q=&date=&elu_id=&depuis=&jusqua=` | Prises de parole des PV (verbatim officiel, orateur identifié) |

### Élus et groupes

| Requête | Rôle |
|---|---|
| `GET /elus?q=&mandat=&groupe_id=` | Élus (nom, groupe actuel, nombre de séances et de prises de parole) |
| `GET /elus/{id}` | Fiche : groupes successifs avec dates et sources, présences, votes par position |
| `GET /elus/{id}/votes?position=&depuis=&q=` | Votes nominatifs de l'élu (à partir de 2024) |
| `GET /elus/{id}/interventions?q=` | Prises de parole de l'élu |
| `GET /mandats` | Mandats 2020-2026 et 2026-2032 |
| `GET /groupes?mandat=` | Groupes : majorité ou opposition, orientation, présidence, effectifs |
| `GET /groupes/{id}` | Membres du groupe, avec dates d'entrée et de sortie |

### Moments

| Requête | Rôle |
|---|---|
| `GET /moments?type=cles` | Décisions à impact (budget engagé, écho dans la presse, enjeu démocratique) |
| `GET /moments?type=crousti` | Échanges vifs, réactions de la salle, mises en cause, avec l'instant de la vidéo |

## Exemples

```bash
# Les délibérations sur le vélo votées depuis 2024
curl 'https://conseils-ouverts.org/api/v1/deliberations?q=vélo&depuis=2024-01-01'

# Les votes les plus clivés de 2025
curl 'https://conseils-ouverts.org/api/v1/deliberations?division=clive&depuis=2025-01-01&jusqua=2025-12-31'

# Qui a parlé de la zone à faibles émissions, et quand
curl 'https://conseils-ouverts.org/api/v1/interventions?q=zone+faibles+émissions'

# Le budget primitif 2026 : votes par groupe et débat
curl 'https://conseils-ouverts.org/api/v1/deliberations/2025-3236'
```

```python
import requests

API = "https://conseils-ouverts.org/api/v1"
r = requests.get(f"{API}/deliberations", params={"thematique": "logement", "limite": 200})
for d in r.json()["resultats"]:
    print(d["seance"], d["numero"], d["titre"][:80])
```

## Réutilisation

Les documents d'origine sont publics (portail Agora, chaîne YouTube de la Métropole). Merci de
**citer la source** de chaque information (champ `sources`) et de mentionner conseils-ouverts.org.
Pour récupérer une grande partie de la base, paginer (`limite=200`) en respectant la limite de
débit : une pause d'une seconde entre deux requêtes suffit.
