# Serveur MCP — interroger les conseils avec un assistant IA

Le serveur MCP (*Model Context Protocol*) permet à un assistant comme Claude de consulter
directement les séances des conseils de **huit collectivités** (Métropole et Ville de Lyon, de
Lille, de Nantes et de Toulouse) : il cherche les délibérations, lit les débats, compare les votes
des groupes et répond en citant ses sources (page du procès-verbal, instant de la vidéo). L'outil
`collectivites` donne leurs slugs ; chaque outil accepte `collectivite`, la Métropole de Lyon par
défaut.

- Adresse : `https://conseils-ouverts.org/mcp`
- Transport : HTTP « streamable » (spécification MCP 2025-06-18), sans état, **sans clé**
- Lecture seule ; limite de 60 requêtes par minute et par adresse IP
- Mêmes données que l'[API publique](/documentation/?doc=api)

## Brancher le serveur

**Claude (claude.ai, application de bureau).** Paramètres → Connecteurs → *Ajouter un connecteur
personnalisé* → nom « Conseils ouverts », URL `https://conseils-ouverts.org/mcp`. Aucune
authentification.

**Claude Code.**

```bash
claude mcp add --transport http conseils-ouverts https://conseils-ouverts.org/mcp
```

**Autres clients** (Cursor, VS Code, LM Studio…), configuration JSON habituelle :

```json
{
  "mcpServers": {
    "conseils-ouverts": { "type": "http", "url": "https://conseils-ouverts.org/mcp" }
  }
}
```

Un client qui ne parle que le transport `stdio` peut passer par un pont, par exemple
`npx mcp-remote https://conseils-ouverts.org/mcp`.

## Outils

| Outil | Ce qu'il fait |
|---|---|
| `collectivites()` | Les huit collectivités : slug à passer en `collectivite` aux autres outils, période, volume |
| `rechercher(q)` | Recherche plein texte dans les délibérations, les débats et le texte des vidéos ; point de départ d'une question ouverte |
| `statistiques()` | Période couverte, nombre de séances, mandats et présidents |
| `lister_seances(annee, instance)` | Séances, les plus récentes d'abord |
| `seance(date)` | Une séance : vidéos, documents, points de l'ordre du jour, présences, moments clés |
| `chercher_deliberations(q, date, depuis, jusqua, thematique, type_acte, commission, statut, division)` | Délibérations filtrées |
| `deliberation(numero)` | Une délibération : texte, montant, votes par groupe, débat, presse |
| `scrutin(scrutin_id)` | Un vote, avec le vote de chaque élu quand le PV le donne |
| `chercher_interventions(q, date, elu_id, depuis, jusqua)` | Prises de parole des procès-verbaux |
| `transcription_video(date, debut_s, duree_s, q)` | Texte horodaté de la vidéo |
| `chercher_elus(q, mandat, groupe_id)` | Élus |
| `elu(elu_id)` | Fiche d'un élu : groupes successifs, présences, votes |
| `votes_elu(elu_id, position, depuis, jusqua, q)` | Votes nominatifs d'un élu (à partir de 2024) |
| `groupes_politiques(mandat)` | Groupes, majorité ou opposition, orientation |
| `groupe_politique(groupe_id)` | Membres d'un groupe avec leurs dates |
| `moments(type, date, depuis, jusqua)` | Moments clés (`cles`) ou moments vifs (`crousti`) |
| `referentiels()` | Slugs des thématiques et des types d'acte |

Tous les outils sont en lecture seule (`readOnlyHint`). Les paramètres et les résultats sont ceux
de l'API : listes paginées, champ `sources` sur chaque objet. Le serveur transmet aussi des
consignes au modèle : citer les sources, préférer le PV à la transcription, rester neutre.

## Exemples de questions

- « Qu'a décidé le Conseil sur la zone à faibles émissions depuis 2021 ? Cite les délibérations. »
- « Comment les groupes ont-ils voté le budget primitif 2026 ? »
- « Quelles délibérations ont été les plus clivées en 2025 ? »
- « Retrouve dans la séance du 15 décembre 2025 le moment où le budget est voté, avec le lien vidéo. »
- « Quels élus ont changé de groupe pendant le mandat 2020-2026 ? »

## Limites à connaître

- Le **procès-verbal fait foi** ; la transcription des vidéos est automatique (pas d'orateur, erreurs
  sur les noms propres). Le modèle est invité à vérifier dans le PV avant d'attribuer une citation.
- Votes nominatifs à partir de 2024 seulement ; avant, décompte par groupe (depuis juin 2020 ; certaines séances de 2020 n'ont pas de vote électronique).
- Thématiques `modele-de-langue` : classement automatique, juste environ 9 fois sur 10 (`manuel` : relu à la main).
- Les séances récentes arrivent en trois temps (ordre du jour et vidéo le jour même, délibérations
  quelques jours après, PV plusieurs mois après) : le champ `niveau` d'une séance l'indique.

## Tester sans assistant

```bash
curl -s https://conseils-ouverts.org/mcp \
  -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"rechercher","arguments":{"q":"tramway"}}}'
```

Ou avec l'inspecteur officiel : `npx @modelcontextprotocol/inspector`, transport « Streamable HTTP »,
URL `https://conseils-ouverts.org/mcp`.
