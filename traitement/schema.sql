-- Schéma de la base SQLite de la plateforme.
-- Appliqué à chaque ouverture (CREATE … IF NOT EXISTS) : ajouter les évolutions ici.

PRAGMA foreign_keys = ON;

-- Collectivités suivies (recopiées de traitement/collectivites.toml, par identifiant).
CREATE TABLE IF NOT EXISTS collectivite (
    id         INTEGER PRIMARY KEY,
    slug       TEXT NOT NULL UNIQUE,          -- « metropole-lyon », « ville-nantes »…
    nom        TEXT NOT NULL,                 -- « Métropole de Lyon »
    nature     TEXT NOT NULL CHECK (nature IN ('metropole', 'ville')),
    ville      TEXT NOT NULL,
    assemblee  TEXT NOT NULL,                 -- « Conseil municipal »
    president  TEXT NOT NULL,                 -- « Maire », « Président »
    logo       TEXT,                          -- chemin dans front/
    couleur    TEXT,
    depuis     TEXT                           -- première séance traitée (AAAA-MM-JJ)
);

-- Une séance d'une instance (Conseil ou Commission permanente) d'une collectivité.
CREATE TABLE IF NOT EXISTS seance (
    id            INTEGER PRIMARY KEY,
    collectivite_id INTEGER NOT NULL DEFAULT 1 REFERENCES collectivite(id),
    instance      TEXT NOT NULL CHECK (instance IN ('conseil', 'commission_permanente')),
    date          TEXT NOT NULL,              -- AAAA-MM-JJ
    titre         TEXT NOT NULL,              -- « Conseil du 15 décembre 2025 »
    url_agora     TEXT,
    informations  TEXT,                       -- bandeau de la page Agora (publication, retraits…)
    debut         TEXT,                       -- ouverture de la séance selon le PV (AAAA-MM-JJTHH:MM)
    fin           TEXT,                       -- levée de la séance selon le PV
    UNIQUE (collectivite_id, instance, date)
);

-- Élus, identifiés par leur nom et prénom (orthographe du PV).
CREATE TABLE IF NOT EXISTS elu (
    id        INTEGER PRIMARY KEY,
    collectivite_id INTEGER NOT NULL DEFAULT 1 REFERENCES collectivite(id),
    civilite  TEXT,                           -- « M. » ou « Mme »
    nom       TEXT NOT NULL,
    prenom    TEXT NOT NULL DEFAULT '',        -- vide tant que seul le PV le donne
    initiale  TEXT,                           -- initiale du prénom (liste d'appel)
    UNIQUE (collectivite_id, nom, prenom)
);

-- Autres noms d'un élu (nom d'usage qui change, autre orthographe : « Brunel Vieira » devenue
-- « Brunel »), d'après le référentiel des groupes ; reconnus par outils/elus.elu_id.
CREATE TABLE IF NOT EXISTS elu_variante (
    elu_id  INTEGER NOT NULL REFERENCES elu(id) ON DELETE CASCADE,
    collectivite_id INTEGER NOT NULL DEFAULT 1 REFERENCES collectivite(id),
    nom     TEXT NOT NULL,
    prenom  TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (collectivite_id, nom, prenom)
);

CREATE TABLE IF NOT EXISTS groupe (
    id   INTEGER PRIMARY KEY,
    collectivite_id INTEGER NOT NULL DEFAULT 1 REFERENCES collectivite(id),
    nom  TEXT NOT NULL,
    UNIQUE (collectivite_id, nom)
);

-- Présence des élus à une séance (liste d'appel du PV) et groupe à cette date.
CREATE TABLE IF NOT EXISTS presence (
    seance_id      INTEGER NOT NULL REFERENCES seance(id) ON DELETE CASCADE,
    elu_id         INTEGER NOT NULL REFERENCES elu(id),
    statut         TEXT NOT NULL CHECK (statut IN ('present', 'excuse', 'absent')),
    mandataire_id  INTEGER REFERENCES elu(id),     -- élu ayant reçu son pouvoir
    groupe_id      INTEGER REFERENCES groupe(id),  -- groupe d'après les votes de la séance
    source         TEXT NOT NULL DEFAULT 'pv' CHECK (source IN ('deliberation', 'pv')),
    PRIMARY KEY (seance_id, elu_id)
);

-- Découpage du PV : un point de l'ordre du jour (titre centré ou groupe de dossiers).
CREATE TABLE IF NOT EXISTS section (
    id          INTEGER PRIMARY KEY,
    seance_id   INTEGER NOT NULL REFERENCES seance(id) ON DELETE CASCADE,
    ordre       INTEGER NOT NULL,
    titre       TEXT NOT NULL,
    partie      TEXT,                         -- « PREMIÈRE PARTIE » (débattus), « DEUXIÈME PARTIE »…
    page_pv     INTEGER,                      -- numéro de page imprimé dans le PV
    UNIQUE (seance_id, ordre)
);

CREATE TABLE IF NOT EXISTS deliberation (
    id                 INTEGER PRIMARY KEY,
    seance_id          INTEGER NOT NULL REFERENCES seance(id) ON DELETE CASCADE,
    collectivite_id    INTEGER NOT NULL DEFAULT 1 REFERENCES collectivite(id),  -- celle de la séance
    numero             TEXT NOT NULL,         -- « 2025-3257 », unique dans la collectivité
    titre              TEXT NOT NULL,         -- titre de la page Agora (ou de l'ordre du jour)
    publication        TEXT NOT NULL DEFAULT 'agora'
                       CHECK (publication IN ('ordre_du_jour', 'agora')),  -- projet (niveau 1) ou publiée
    rubrique           TEXT,                  -- rubrique de la programmation de l'ordre du jour
    communes           TEXT,                  -- communes concernées (en-tête du PDF)
    date_publication   TEXT,                  -- AAAA-MM-JJ
    commission         TEXT,                  -- commission thématique (en-tête du PDF ou PV)
    delegation         TEXT,                  -- délégation de l'administration (PV)
    direction          TEXT,                  -- direction de l'administration (PV)
    rapporteur         TEXT,                  -- tel qu'écrit dans le PV
    rapporteur_elu_id  INTEGER REFERENCES elu(id),
    debattue           INTEGER,               -- 1 : temps de parole demandé, 0 : sans débat
    resultat           TEXT,                  -- phrase du PV : « Adopté à l'unanimité. »
    statut             TEXT CHECK (statut IN ('adoptee', 'rejetee', 'retiree')),
    section_id         INTEGER REFERENCES section(id) ON DELETE SET NULL,
    url_source         TEXT,                  -- page ou PDF officiel, quand le PDF n'est pas gardé
    vote_detail        TEXT,                  -- décompte publié par la collectivité (JSON), à défaut de PV
    UNIQUE (collectivite_id, numero)
);

-- Documents sources (PDF) : téléchargés le temps du traitement, supprimés une fois lus (étape 11) ;
-- le site renvoie à url_source.
CREATE TABLE IF NOT EXISTS document (
    id               INTEGER PRIMARY KEY,
    seance_id        INTEGER NOT NULL REFERENCES seance(id) ON DELETE CASCADE,
    deliberation_id  INTEGER REFERENCES deliberation(id) ON DELETE CASCADE,
    type             TEXT NOT NULL CHECK (type IN ('ordre_du_jour', 'deliberation', 'annexe', 'pv', 'compte_rendu')),
    titre            TEXT,
    url_source       TEXT NOT NULL,
    fichier          TEXT NOT NULL UNIQUE,    -- chemin relatif au dossier de données (le temps du traitement)
    sha256           TEXT,
    taille           INTEGER,                 -- octets
    nb_pages         INTEGER,
    recupere_le      TEXT,
    texte            TEXT                     -- texte extrait (délibérations, annexes, CR), gardé après suppression
);

-- Prises de parole du PV, dans l'ordre de la séance.
CREATE TABLE IF NOT EXISTS intervention (
    id          INTEGER PRIMARY KEY,
    section_id  INTEGER NOT NULL REFERENCES section(id) ON DELETE CASCADE,
    ordre       INTEGER NOT NULL,             -- ordre dans la séance
    type        TEXT NOT NULL CHECK (type IN ('parole', 'didascalie', 'recit')),
    orateur     TEXT,                         -- libellé du PV : « Mme la Vice-Présidente Grosperrin »
    fonction    TEXT,                         -- Président, Vice-Présidente, Conseiller…
    elu_id      INTEGER REFERENCES elu(id),
    texte       TEXT NOT NULL,
    page_pv     INTEGER
);

-- Un vote électronique, d'après l'annexe « Résultats des votes » du PV.
CREATE TABLE IF NOT EXISTS scrutin (
    id               INTEGER PRIMARY KEY,
    seance_id        INTEGER NOT NULL REFERENCES seance(id) ON DELETE CASCADE,
    deliberation_id  INTEGER REFERENCES deliberation(id) ON DELETE SET NULL,
    ordre            INTEGER NOT NULL,
    objet            TEXT NOT NULL,           -- « N° 2025-3236 - Budget primitif 2026 », « Amendement n°1… »
    horodatage       TEXT,                    -- AAAA-MM-JJTHH:MM:SS
    resultat         TEXT,                    -- « Adoptée », « Unanimité », « Rejetée »…
    mode             TEXT,                    -- « Public »…
    majorite         TEXT,
    votants          INTEGER,
    voix_exprimees   INTEGER,
    pour             INTEGER,
    contre           INTEGER,
    abstention       INTEGER,
    ne_prend_pas_part INTEGER,                -- déclaration explicite de l'élu
    non_votant       INTEGER,                 -- présent ou représenté, mais n'a pas voté
    page_pv          INTEGER,
    UNIQUE (seance_id, ordre)
);

-- Décompte par groupe (tableaux de l'annexe des votes).
CREATE TABLE IF NOT EXISTS scrutin_groupe (
    scrutin_id  INTEGER NOT NULL REFERENCES scrutin(id) ON DELETE CASCADE,
    groupe_id   INTEGER NOT NULL REFERENCES groupe(id),
    position    TEXT,                         -- position majoritaire du groupe (« Pour », « Non défini »…)
    pour        INTEGER NOT NULL,
    contre      INTEGER NOT NULL,
    abstention  INTEGER NOT NULL,
    ne_prend_pas_part INTEGER NOT NULL,
    PRIMARY KEY (scrutin_id, groupe_id)
);

-- Vote de chaque élu (détail nominatif de l'annexe des votes).
CREATE TABLE IF NOT EXISTS vote (
    scrutin_id     INTEGER NOT NULL REFERENCES scrutin(id) ON DELETE CASCADE,
    elu_id         INTEGER NOT NULL REFERENCES elu(id),
    groupe_id      INTEGER REFERENCES groupe(id),
    position       TEXT NOT NULL CHECK (position IN ('pour', 'contre', 'abstention', 'ne_prend_pas_part', 'non_votant')),
    voix           INTEGER NOT NULL DEFAULT 1,
    mandataire_id  INTEGER REFERENCES elu(id),     -- vote exprimé par procuration
    source         TEXT NOT NULL CHECK (source IN ('texte', 'ocr')),
    PRIMARY KEY (scrutin_id, elu_id)
);

-- Demandes de rectification de vote portées au PV, pour information (le résultat ne change pas).
CREATE TABLE IF NOT EXISTS rectification_vote (
    id               INTEGER PRIMARY KEY,
    seance_id        INTEGER NOT NULL REFERENCES seance(id) ON DELETE CASCADE,
    deliberation_id  INTEGER REFERENCES deliberation(id) ON DELETE SET NULL,
    elu_id           INTEGER REFERENCES elu(id),
    position         TEXT CHECK (position IN ('pour', 'contre', 'abstention', 'ne_prend_pas_part', 'non_votant')),
    texte            TEXT NOT NULL            -- ligne du PV
);

-- Vidéos de la séance (une séance peut être découpée en plusieurs parties).
CREATE TABLE IF NOT EXISTS video (
    id          INTEGER PRIMARY KEY,
    seance_id   INTEGER NOT NULL REFERENCES seance(id) ON DELETE CASCADE,
    youtube_id  TEXT NOT NULL UNIQUE,
    titre       TEXT,
    partie      INTEGER NOT NULL DEFAULT 1,
    debut       TEXT,                         -- début réel de la diffusion (AAAA-MM-JJTHH:MM:SS, heure de Paris)
    duree_s     INTEGER,
    fichier     TEXT,                         -- chemin relatif au dossier de données (NULL si non téléchargée)
    origine     TEXT,                         -- « enregistrement » (veille), « youtube » ou « vodalys »
    transcription TEXT,                       -- « youtube » (sous-titres automatiques) ou « whisper-small »…
    flux        TEXT                          -- liste HLS lue par le site (vidéos Vodalys, non copiées)
);

-- Sous-titres automatiques de YouTube, horodatés.
CREATE TABLE IF NOT EXISTS sous_titre (
    id        INTEGER PRIMARY KEY,
    video_id  INTEGER NOT NULL REFERENCES video(id) ON DELETE CASCADE,
    debut_ms  INTEGER NOT NULL,
    fin_ms    INTEGER NOT NULL,
    texte     TEXT NOT NULL
);

-- Position de chaque prise de parole dans la vidéo (calculée par traitement/etapes/etape_04_transcription.py).
CREATE TABLE IF NOT EXISTS intervention_video (
    intervention_id  INTEGER PRIMARY KEY REFERENCES intervention(id) ON DELETE CASCADE,
    video_id         INTEGER NOT NULL REFERENCES video(id) ON DELETE CASCADE,
    debut_ms         INTEGER NOT NULL,
    fin_ms           INTEGER NOT NULL,
    ancres           INTEGER NOT NULL            -- points d'ancrage dans la prise de parole (0 : interpolée)
);

-- Moments crousti (calculés par traitement/etapes/etape_07_moments.py : réactions, échanges, propos
-- virulents, mises en cause). Provisoires au niveau 2 (transcription), remplacés par ceux du PV.
CREATE TABLE IF NOT EXISTS moment (
    id          INTEGER PRIMARY KEY,
    seance_id   INTEGER NOT NULL REFERENCES seance(id) ON DELETE CASCADE,
    video_id    INTEGER REFERENCES video(id) ON DELETE CASCADE,
    section_id  INTEGER REFERENCES section(id) ON DELETE CASCADE,
    type        TEXT NOT NULL CHECK (type IN ('echange_vif', 'reaction_salle', 'propos_virulents',
                                              'mise_en_cause')),
    titre       TEXT NOT NULL,
    score       REAL NOT NULL,              -- somme des poids des indices
    debut_ms    INTEGER NOT NULL,
    fin_ms      INTEGER NOT NULL,
    page_pv     INTEGER,
    indices     TEXT NOT NULL,              -- JSON : [{type, texte, page_pv, instant_ms, cible?}]
    source      TEXT NOT NULL DEFAULT 'pv' CHECK (source IN ('transcription', 'pv'))
);

CREATE TABLE IF NOT EXISTS moment_elu (
    moment_id  INTEGER NOT NULL REFERENCES moment(id) ON DELETE CASCADE,
    elu_id     INTEGER NOT NULL REFERENCES elu(id),
    PRIMARY KEY (moment_id, elu_id)
);

-- Décisions à impact (calculées par traitement/etapes/etape_08_moments_cles.py).
-- Articles de presse en ligne qui parlent d'une délibération (Google Actualités).
CREATE TABLE IF NOT EXISTS article (
    id               INTEGER PRIMARY KEY,
    deliberation_id  INTEGER NOT NULL REFERENCES deliberation(id) ON DELETE CASCADE,
    titre            TEXT NOT NULL,
    media            TEXT,
    url              TEXT,
    publie_le        TEXT,                      -- AAAA-MM-JJ
    debat            INTEGER NOT NULL           -- 1 : le titre emploie le vocabulaire de la controverse
);

-- Impact d'une délibération sur les trois axes.
CREATE TABLE IF NOT EXISTS impact (
    deliberation_id  INTEGER PRIMARY KEY REFERENCES deliberation(id) ON DELETE CASCADE,
    montant          REAL,                      -- plus gros montant engagé dans le dispositif (€)
    montant_extrait  TEXT,                      -- phrase du dispositif qui le donne
    nb_articles      INTEGER NOT NULL,
    debat_presse     INTEGER NOT NULL,
    symbolique       TEXT,                      -- enjeu démocratique repéré dans le titre
    axes             TEXT NOT NULL,             -- JSON : axes au-dessus du seuil (communication, symbolique, budget)
    evalue_le        TEXT NOT NULL
);

-- Moments clés : décisions à impact placées dans la vidéo. Provisoires au niveau 2 (repères de la
-- transcription), remplacés par ceux du PV.
CREATE TABLE IF NOT EXISTS moment_cle (
    id               INTEGER PRIMARY KEY,
    seance_id        INTEGER NOT NULL REFERENCES seance(id) ON DELETE CASCADE,
    deliberation_id  INTEGER NOT NULL REFERENCES deliberation(id) ON DELETE CASCADE,
    video_id         INTEGER REFERENCES video(id) ON DELETE CASCADE,   -- NULL : dossier non repéré dans la vidéo
    debut_ms         INTEGER,
    fin_ms           INTEGER,
    titre            TEXT NOT NULL,
    axes             TEXT NOT NULL,             -- JSON, comme impact.axes
    source           TEXT NOT NULL CHECK (source IN ('transcription', 'pv'))
);

-- Résumé de la séance, écrit par un modèle de langue d'après la transcription de la vidéo et les
-- délibérations publiées (étape 10).
CREATE TABLE IF NOT EXISTS resume (
    seance_id   INTEGER PRIMARY KEY REFERENCES seance(id) ON DELETE CASCADE,
    texte       TEXT NOT NULL,                -- 1 à 4 paragraphes séparés par une ligne vide
    source      TEXT NOT NULL,                -- textes résumés : « transcription », « transcription, délibérations, votes »
    modele      TEXT NOT NULL,
    empreinte   TEXT NOT NULL,                -- empreinte des textes et des consignes : inchangée → pas refait
    cree_le     TEXT NOT NULL
);

-- Journal du flux de traitement : une ligne par exécution d'étape (voir traitement/flux.py).
CREATE TABLE IF NOT EXISTS journal (
    id        INTEGER PRIMARY KEY,
    collectivite_id INTEGER NOT NULL DEFAULT 1,
    instance  TEXT NOT NULL,
    date      TEXT NOT NULL,
    etape     INTEGER NOT NULL,
    nom       TEXT NOT NULL,
    debut     TEXT NOT NULL,
    duree_s   REAL,
    statut    TEXT NOT NULL CHECK (statut IN ('ok', 'ignoree', 'erreur')),
    message   TEXT,
    niveau    INTEGER                         -- niveau de publication demandé (1, 2 ou 3)
);

-- Suivi automatique des séances (python -m traitement.suivi) : ce que les sources publiaient au
-- dernier passage, pour ne retraiter une séance que lorsqu'elle a changé.
CREATE TABLE IF NOT EXISTS suivi (
    collectivite_id INTEGER NOT NULL,
    instance        TEXT NOT NULL,
    date            TEXT NOT NULL,
    empreinte       TEXT,                     -- sources au dernier passage (documents, délibérations, vidéo)
    niveau          INTEGER,                  -- niveau de publication atteint après ce passage
    enregistrements TEXT,                     -- JSON : enregistrements de la veille déjà traités
    statut          TEXT NOT NULL CHECK (statut IN ('ok', 'erreur', 'initialise')),
    message         TEXT,
    echecs          INTEGER NOT NULL DEFAULT 0,   -- passages en erreur d'affilée
    dernier_passage TEXT NOT NULL,
    PRIMARY KEY (collectivite_id, instance, date)
);

-- Repères dans la vidéo tirés de la transcription (sans le PV) : annonce d'un dossier, d'une
-- prise de parole, d'un résultat de vote. Chapitres provisoires des niveaux 1 et 2.
CREATE TABLE IF NOT EXISTS repere (
    id               INTEGER PRIMARY KEY,
    seance_id        INTEGER NOT NULL REFERENCES seance(id) ON DELETE CASCADE,
    video_id         INTEGER NOT NULL REFERENCES video(id) ON DELETE CASCADE,
    instant_ms       INTEGER NOT NULL,
    type             TEXT NOT NULL CHECK (type IN ('dossier', 'parole', 'vote')),
    deliberation_id  INTEGER REFERENCES deliberation(id) ON DELETE SET NULL,
    texte            TEXT NOT NULL           -- extrait de la transcription
);
CREATE INDEX IF NOT EXISTS idx_repere_video ON repere(video_id, instant_ms);

-- Référentiels (chargés depuis traitement/thematiques.toml).
CREATE TABLE IF NOT EXISTS thematique (
    id           INTEGER PRIMARY KEY,
    slug         TEXT NOT NULL UNIQUE,
    libelle      TEXT NOT NULL,
    description  TEXT,
    ordre        INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS type_acte (
    id       INTEGER PRIMARY KEY,
    slug     TEXT NOT NULL UNIQUE,
    libelle  TEXT NOT NULL,
    ordre    INTEGER NOT NULL
);

-- Classement d'une délibération : donnée produite par la plateforme (pas par la source),
-- conservée lors des réimports de la séance.
CREATE TABLE IF NOT EXISTS classement (
    deliberation_id  INTEGER PRIMARY KEY REFERENCES deliberation(id) ON DELETE CASCADE,
    type_acte_id     INTEGER REFERENCES type_acte(id),
    source           TEXT NOT NULL,           -- « manuel » ou modèle utilisé
    justification    TEXT,
    classe_le        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS deliberation_thematique (
    deliberation_id  INTEGER NOT NULL REFERENCES deliberation(id) ON DELETE CASCADE,
    thematique_id    INTEGER NOT NULL REFERENCES thematique(id),
    principale       INTEGER NOT NULL CHECK (principale IN (0, 1)),
    PRIMARY KEY (deliberation_id, thematique_id)
);

-- Mandats et groupes politiques datés (python -m traitement.groupes, depuis groupes.json des
-- archives « Débats Métropole » : pages officielles, PV, presse ; chaque fait a sa source).
CREATE TABLE IF NOT EXISTS mandat (
    id            INTEGER PRIMARY KEY,
    collectivite_id INTEGER NOT NULL DEFAULT 1 REFERENCES collectivite(id),
    periode       TEXT NOT NULL,              -- « 2020-2026 »
    installation  TEXT NOT NULL,              -- AAAA-MM-JJ
    fin           TEXT,                       -- NULL : mandat en cours
    president     TEXT,
    parti_president TEXT,
    majorite      TEXT,                       -- description de la majorité
    UNIQUE (collectivite_id, periode)
);

CREATE TABLE IF NOT EXISTS groupe_politique (
    id                 INTEGER PRIMARY KEY,
    mandat_id          INTEGER NOT NULL REFERENCES mandat(id) ON DELETE CASCADE,
    nom                TEXT NOT NULL,
    orientation        TEXT,
    famille_politique  TEXT,
    majorite           INTEGER,               -- 1 majorité, 0 opposition, NULL incertain
    statut             TEXT,
    president          TEXT,
    UNIQUE (mandat_id, nom)
);

-- Appartenance d'un élu à un groupe : de inclus, a exclu (NULL : jusqu'à la fin du mandat).
CREATE TABLE IF NOT EXISTS appartenance (
    id                   INTEGER PRIMARY KEY,
    groupe_politique_id  INTEGER NOT NULL REFERENCES groupe_politique(id) ON DELETE CASCADE,
    elu_id               INTEGER NOT NULL REFERENCES elu(id),
    de                   TEXT,
    a                    TEXT,
    precision            TEXT,                -- « au plus tard », « approximative »…
    circonscription      TEXT,
    note                 TEXT,
    sources              TEXT                 -- liste JSON
);
CREATE INDEX IF NOT EXISTS idx_appartenance_elu ON appartenance(elu_id);

-- Nom du groupe tel qu'écrit dans les PV (table groupe) → groupe du référentiel, par mandat.
CREATE TABLE IF NOT EXISTS groupe_correspondance (
    groupe_id            INTEGER NOT NULL REFERENCES groupe(id) ON DELETE CASCADE,
    groupe_politique_id  INTEGER NOT NULL REFERENCES groupe_politique(id) ON DELETE CASCADE,
    PRIMARY KEY (groupe_id, groupe_politique_id)
);

CREATE INDEX IF NOT EXISTS idx_deliberation_seance ON deliberation(seance_id);
CREATE INDEX IF NOT EXISTS idx_seance_collectivite ON seance(collectivite_id, date);
CREATE INDEX IF NOT EXISTS idx_elu_collectivite ON elu(collectivite_id);
CREATE INDEX IF NOT EXISTS idx_intervention_section ON intervention(section_id, ordre);
CREATE INDEX IF NOT EXISTS idx_intervention_elu ON intervention(elu_id);
CREATE INDEX IF NOT EXISTS idx_vote_elu ON vote(elu_id);
CREATE INDEX IF NOT EXISTS idx_scrutin_deliberation ON scrutin(deliberation_id);
CREATE INDEX IF NOT EXISTS idx_sous_titre_video ON sous_titre(video_id, debut_ms);
CREATE INDEX IF NOT EXISTS idx_deliberation_thematique ON deliberation_thematique(thematique_id);

-- Recherche plein texte (insensible aux accents).
CREATE VIRTUAL TABLE IF NOT EXISTS recherche_deliberation USING fts5(
    numero, titre, commission, texte,
    tokenize = 'unicode61 remove_diacritics 2'
);
CREATE VIRTUAL TABLE IF NOT EXISTS recherche_intervention USING fts5(
    texte, content = 'intervention', content_rowid = 'id',
    tokenize = 'unicode61 remove_diacritics 2'
);
CREATE VIRTUAL TABLE IF NOT EXISTS recherche_sous_titre USING fts5(
    texte, content = 'sous_titre', content_rowid = 'id',
    tokenize = 'unicode61 remove_diacritics 2'
);

-- Décompte par groupe recalculé à partir du détail nominatif (pour contrôle).
CREATE VIEW IF NOT EXISTS vote_par_groupe AS
SELECT v.scrutin_id, v.groupe_id,
       SUM(CASE WHEN v.position = 'pour' THEN v.voix ELSE 0 END)       AS pour,
       SUM(CASE WHEN v.position = 'contre' THEN v.voix ELSE 0 END)     AS contre,
       SUM(CASE WHEN v.position = 'abstention' THEN v.voix ELSE 0 END) AS abstention,
       SUM(CASE WHEN v.position = 'ne_prend_pas_part' THEN v.voix ELSE 0 END) AS ne_prend_pas_part,
       SUM(CASE WHEN v.position = 'non_votant' THEN v.voix ELSE 0 END) AS non_votant
FROM vote v
GROUP BY v.scrutin_id, v.groupe_id;

-- Score de division (1 = tous les votants dans le même sens, 0 = autant de « pour » que
-- d'« autres »). « Autres » : contre, abstention et « ne prend pas part au vote » ; les non
-- votants sont exclus. Libellés : consensuel ≥ 0,8 > majorité nette ≥ 0,5 > clivé.
-- Vues recréées à chaque ouverture : modifier la formule ici suffit (le score des délibérations
-- est recopié dans la table deliberation_division par l'étape 9, voir plus bas).
DROP VIEW IF EXISTS deliberation_division_calcul;
DROP VIEW IF EXISTS scrutin_division;

CREATE VIEW scrutin_division AS
SELECT scrutin_id, pour, autres, division,
       CASE WHEN division >= 0.8 THEN 'consensuel'
            WHEN division >= 0.5 THEN 'majorite_nette'
            WHEN division IS NOT NULL THEN 'clive' END AS libelle
FROM (
    SELECT id AS scrutin_id, COALESCE(pour, 0) AS pour,
           COALESCE(contre, 0) + COALESCE(abstention, 0) + COALESCE(ne_prend_pas_part, 0) AS autres,
           CASE WHEN COALESCE(pour, 0) + COALESCE(contre, 0) + COALESCE(abstention, 0)
                     + COALESCE(ne_prend_pas_part, 0) > 0
                THEN ABS(2.0 * COALESCE(pour, 0) / (COALESCE(pour, 0) + COALESCE(contre, 0)
                     + COALESCE(abstention, 0) + COALESCE(ne_prend_pas_part, 0)) - 1) END AS division
    FROM scrutin
);

-- Score d'une délibération :
-- - base « scrutin » : vote électronique sur la délibération elle-même (hors amendements, dont
--   l'objet contient le mot où qu'il soit ;
--   s'il y en a plusieurs, le vote « sur le rapport », sinon le premier) ;
-- - base « sans_opposition » : pas de vote électronique, et adoptée à l'unanimité ou sans
--   opposition déclarée (« Pas d'opposition ? Adoptés. ») → score 1 ;
-- - base « sans_decompte » : un élu autre que le président a déclaré à main levée un vote
--   contre ou une abstention (il cite le dossier, ou le dossier est seul dans sa section),
--   sans décompte des voix → pas de score.
CREATE VIEW deliberation_division_calcul AS
WITH candidats AS (
    SELECT deliberation_id, id AS scrutin_id,
           ROW_NUMBER() OVER (PARTITION BY deliberation_id
                              ORDER BY objet LIKE '%rapport%' DESC, horodatage) AS rang
    FROM scrutin
    WHERE deliberation_id IS NOT NULL AND objet NOT LIKE '%amendement%'   -- votes.est_amendement
), bases AS (
    SELECT d.id AS deliberation_id, c.scrutin_id,
           CASE WHEN c.scrutin_id IS NOT NULL THEN 'scrutin'
                WHEN d.statut NOT IN ('adoptee', 'rejetee') OR d.statut IS NULL THEN NULL
                WHEN d.resultat LIKE '%unanimit%' THEN 'sans_opposition'
                WHEN EXISTS (
                    SELECT 1 FROM intervention i
                    WHERE i.section_id = d.section_id AND i.type = 'parole'
                      AND COALESCE(i.fonction, '') NOT LIKE 'Président%'
                      AND (i.texte LIKE '%' || d.numero || '%'
                           OR (SELECT COUNT(*) FROM deliberation d2 WHERE d2.section_id = d.section_id) = 1)
                ) THEN 'sans_decompte'
                ELSE 'sans_opposition' END AS base
    FROM deliberation d
    LEFT JOIN candidats c ON c.deliberation_id = d.id AND c.rang = 1
)
SELECT b.deliberation_id, b.scrutin_id, b.base,
       CASE b.base WHEN 'scrutin' THEN sd.division WHEN 'sans_opposition' THEN 1.0 END AS division,
       CASE b.base WHEN 'scrutin' THEN sd.libelle WHEN 'sans_opposition' THEN 'consensuel' END AS libelle
FROM bases b
LEFT JOIN scrutin_division sd ON sd.scrutin_id = b.scrutin_id;

-- Copie de deliberation_division_calcul, que le site lit : la vue parcourt tous les scrutins et
-- les débats (plus d'une seconde par requête). Remplie par db.calculer_divisions (étape 9, dernière
-- de chaque niveau) ; une délibération supprimée emporte sa ligne.
CREATE TABLE IF NOT EXISTS deliberation_division (
    deliberation_id  INTEGER PRIMARY KEY REFERENCES deliberation(id) ON DELETE CASCADE,
    scrutin_id       INTEGER,
    base             TEXT,
    division         REAL,
    libelle          TEXT
);

-- Chapitres : début et fin de chaque point de l'ordre du jour dans la vidéo, et instant de
-- chaque scrutin (heure du vote − début de la diffusion).
DROP VIEW IF EXISTS chapitre_section;
DROP VIEW IF EXISTS scrutin_video;

CREATE VIEW chapitre_section AS
SELECT s.id AS section_id, s.seance_id, iv.video_id,
       MIN(iv.debut_ms) AS debut_ms, MAX(iv.fin_ms) AS fin_ms
FROM section s
JOIN intervention i ON i.section_id = s.id
JOIN intervention_video iv ON iv.intervention_id = i.id
GROUP BY s.id, iv.video_id;

CREATE VIEW scrutin_video AS
SELECT scrutin_id, video_id, instant_ms FROM (
    SELECT s.id AS scrutin_id, v.id AS video_id, v.duree_s,
           (CAST(strftime('%s', s.horodatage) AS INTEGER) - CAST(strftime('%s', v.debut) AS INTEGER)) * 1000 AS instant_ms
    FROM scrutin s JOIN video v ON v.seance_id = s.seance_id
    WHERE s.horodatage IS NOT NULL AND v.debut IS NOT NULL
)
WHERE instant_ms BETWEEN 0 AND duree_s * 1000;

-- Niveau de publication atteint par chaque séance :
-- 1 = ordre du jour et vidéo, 2 = délibérations publiées (et compte-rendu), 3 = procès-verbal.
DROP VIEW IF EXISTS seance_niveau;
CREATE VIEW seance_niveau AS
SELECT s.id AS seance_id,
       CASE WHEN EXISTS (SELECT 1 FROM section WHERE seance_id = s.id) THEN 3
            WHEN EXISTS (SELECT 1 FROM deliberation WHERE seance_id = s.id AND publication = 'agora') THEN 2
            ELSE 1 END AS niveau
FROM seance s;
