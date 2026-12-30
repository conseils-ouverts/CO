// Front d'exploration des séances (Vue 3 sans étape de compilation).
// Routes, toutes préfixées par la collectivité (#/<slug>/…, par exemple #/ville-nantes/seances) :
//   #/<slug>/?q=…&type=…&depuis=…&jusqua=…&elu=…&tri=date  #/<slug>/seances  #/<slug>/seance/<id>?t=<ms>&v=<video>
//   #/<slug>/deliberation/<numero>  #/<slug>/deliberations?q=… (ancien #/recherche)  #/<slug>/elu/<id>
// Une adresse sans collectivité (anciens liens) désigne la Métropole de Lyon ; l'accueil nu (#/) mène
// à la collectivité choisie lors d'une visite précédente.
import { createApp, reactive, computed, watch, ref, nextTick, onMounted, onBeforeUnmount } from
  "./vendor/vue-3.5.44.esm-browser.prod.js";   // servi par le site (aucun script tiers) ; même adresse que dans index.html

// ── Outils ────────────────────────────────────────────────────────────────────────────
async function api(path, params = {}) {
  params = { collectivite: route.collectivite, ...params };
  const query = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== "" && v != null));
  const r = await fetch(`/api/${path}${query.size ? "?" + query : ""}`);
  if (!r.ok) throw new Error(`${r.status} ${path}`);
  return r.json();
}
const temps = ms => {
  const s = Math.max(0, Math.floor((ms || 0) / 1000));
  return `${Math.floor(s / 3600)}:${String(Math.floor(s % 3600 / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
};
const dateFr = iso => iso ? new Date(iso + "T12:00").toLocaleDateString("fr-FR", { day: "numeric", month: "long", year: "numeric" }) : "";
const NIVEAUX = {
  1: ["Ordre du jour et vidéo", "Les délibérations et le compte-rendu ne sont pas encore publiés : rapports de l'ordre du jour et vidéo seulement."],
  2: ["Délibérations publiées", "Le procès-verbal n'est pas encore publié : pas encore de débats détaillés ni de votes nominatifs ; chapitres, moments clés et moments crousti provisoires d'après la transcription."],
  3: ["Procès-verbal", "Toutes les sources sont publiées : débats avec le nom de chaque orateur, chapitres exacts, et les votes quand le procès-verbal les détaille (à la Métropole de Lyon : par élu à partir de 2024, par groupe avant)."],
};
const POSITIONS = { pour: "Pour", contre: "Contre", abstention: "Abstention", ne_prend_pas_part: "Ne prend pas part", non_votant: "Non votant" };
const DIVISION = { consensuel: "Consensuel", majorite_nette: "Majorité nette", clive: "Clivé" };
const AXES = { communication: "Écho médiatique", symbolique: "Enjeu démocratique", budget: "Enjeu budgétaire" };
const euros = n => n == null ? "" : n >= 1e6 ? (n / 1e6).toLocaleString("fr-FR", { maximumFractionDigits: 1 }) + " M€"
  : Math.round(n).toLocaleString("fr-FR") + " €";
const STATUTS = { adoptee: "Adoptée", rejetee: "Rejetée", retiree: "Retirée" };
const lienVideo = (seanceId, videoId, ms) => `${L("/seance/")}${seanceId}?v=${videoId}&t=${ms}`;
const nombre = n => (n ?? 0).toLocaleString("fr-FR");
// Extraits de la recherche plein texte : texte échappé, seuls les <mark> de l'API sont gardés.
const surligner = s => (s || "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c])
  .replace(/&lt;(\/?)mark&gt;/g, "<$1mark>");

// ── Routeur ───────────────────────────────────────────────────────────────────────────
const DEFAUT = "metropole-lyon";
const SLUG = /^(metropole|ville)-[a-z-]+$/;
// Collectivité choisie, gardée d'une visite à l'autre (aucun cookie : stockage local du navigateur).
const memoire = {
  lire: () => { try { return localStorage.getItem("collectivite"); } catch { return null; } },
  ecrire: v => { try { localStorage.setItem("collectivite", v); } catch { /* navigation privée */ } },
};
const route = reactive({ collectivite: DEFAUT, nom: "accueil", params: {}, query: {}, explicite: false });
function lireRoute() {
  const [chemin, qs] = (location.hash.slice(1) || "/").split("?");
  const parts = chemin.split("/").filter(Boolean);
  if (SLUG.test(parts[0] || "")) {
    route.collectivite = parts.shift();
    route.explicite = true;
  } else {   // anciens liens : Métropole de Lyon ; accueil nu : la collectivité déjà choisie
    route.collectivite = parts.length || qs ? DEFAUT : (memoire.lire() || DEFAUT);
    history.replaceState(null, "", `#/${route.collectivite}/${parts.join("/")}${qs ? "?" + qs : ""}`);
  }
  route.query = Object.fromEntries(new URLSearchParams(qs || ""));
  route.nom = { recherche: "deliberations" }[parts[0]] || parts[0] || "accueil";   // #/recherche : anciens liens
  route.params = { id: parts[1] == null ? undefined : decodeURIComponent(parts[1]) };
  window.scrollTo(0, 0);
}
window.addEventListener("hashchange", lireRoute);
lireRoute();
// Lien interne, dans la collectivité en cours : L("/seances") → "#/ville-nantes/seances".
const L = chemin => `#/${route.collectivite}${chemin}`;

// ── Collectivités ─────────────────────────────────────────────────────────────────────
const univers = reactive({ liste: [], choix: false });
// « de la Métropole de Lyon », « de Nantes Métropole », « de la Ville de Toulouse »
const de = nom => /^(Métropole|Ville)/.test(nom) ? `de la ${nom}` : `de ${nom}`;
const courante = computed(() => {
  const c = univers.liste.find(x => x.slug === route.collectivite) || { slug: route.collectivite, nom: "" };
  return { ...c, de: c.nom ? de(c.nom) : "" };
});
fetch("/api/collectivites").then(r => r.json()).then(l => {
  univers.liste = l;
  // Première visite, arrivée sur l'accueil sans collectivité dans l'adresse : on demande laquelle.
  if (!memoire.lire() && !route.explicite && route.nom === "accueil" && !route.query.q) univers.choix = true;
}).catch(() => {});
watch(courante, c => {
  document.title = c.nom ? `Conseils ouverts · ${c.nom}` : "Conseils ouverts";
});

const ChoixCollectivite = {
  setup() {
    const villes = computed(() => {
      const g = [];
      for (const c of univers.liste) {
        let v = g.find(x => x.ville === c.ville);
        if (!v) g.push(v = { ville: c.ville, membres: [] });
        v.membres.push(c);
      }
      return g;
    });
    const choisir = slug => {
      memoire.ecrire(slug);
      univers.choix = false;
      // Même écran dans l'autre collectivité quand il existe (listes), sinon son accueil.
      const page = ["seances", "deliberations"].includes(route.nom) ? route.nom : "";
      location.hash = `#/${slug}/${page}`;
    };
    const fermer = () => memoire.lire() ? (univers.choix = false) : choisir(route.collectivite);
    const touche = e => { if (e.key === "Escape") fermer(); };
    const boite = ref(null);
    onMounted(() => {
      document.addEventListener("keydown", touche);
      nextTick(() => boite.value?.querySelector("button.actif, .choix-collectivite")?.focus());
    });
    onBeforeUnmount(() => document.removeEventListener("keydown", touche));
    return { villes, choisir, fermer, boite, route, nombre };
  },
  template: `<div class="modale-fond" @click.self="fermer">
    <div class="modale" ref="boite" role="dialog" aria-modal="true" aria-labelledby="titre-choix">
      <button class="fermer" @click="fermer" aria-label="Fermer">×</button>
      <h2 id="titre-choix">Quelle collectivité voulez-vous explorer ?</h2>
      <p class="doux petit">Séances, délibérations, débats et votes : les mêmes écrans pour chacune.
        Pour en changer, cliquez sur son logo, en haut de la page.</p>
      <div class="choix-villes">
        <div v-for="g in villes" :key="g.ville" class="choix-ville">
          <h3>{{ g.ville }}</h3>
          <button v-for="c in g.membres" :key="c.slug" :class="['choix-collectivite', {actif: c.slug === route.collectivite}]"
                  @click="choisir(c.slug)">
            <img :src="c.logo" alt="" loading="lazy">
            <span><strong>{{ c.nom }}</strong><br>
              <span class="doux petit">{{ c.nb_seances ? nombre(c.nb_seances) + (c.nb_seances > 1 ? ' séances' : ' séance') + ' depuis ' + c.premiere_seance.slice(0, 4) : 'bientôt' }}</span></span>
          </button>
        </div>
      </div>
    </div>
  </div>`,
};

// ── Composants communs ────────────────────────────────────────────────────────────────
const BarreVote = {
  props: ["s"],
  computed: {
    total() { const s = this.s; return (s.pour || 0) + (s.contre || 0) + (s.abstention || 0) + (s.ne_prend_pas_part || 0) || 1; },
  },
  template: `<div>
    <div class="barre" role="img" :aria-label="\`\${s.pour} pour, \${s.contre} contre, \${s.abstention} abstentions\`">
      <span class="b-pour" :style="{width: 100*s.pour/total+'%'}"></span>
      <span class="b-contre" :style="{width: 100*s.contre/total+'%'}"></span>
      <span class="b-abst" :style="{width: 100*s.abstention/total+'%'}"></span>
      <span class="b-nppv" :style="{width: 100*(s.ne_prend_pas_part||0)/total+'%'}"></span>
    </div>
    <div class="legende">
      <span><i class="b-pour"></i>{{ s.pour }} pour</span><span><i class="b-contre"></i>{{ s.contre }} contre</span>
      <span><i class="b-abst"></i>{{ s.abstention }} abstention(s)</span>
      <span v-if="s.ne_prend_pas_part"><i class="b-nppv"></i>{{ s.ne_prend_pas_part }} ne prennent pas part</span>
      <span v-if="s.non_votant" class="doux">{{ s.non_votant }} non votant(s)</span>
    </div></div>`,
};

// ── Accueil : moteur de recherche ─────────────────────────────────────────────────────
const EXEMPLES = { "metropole-lyon": ["zone à faibles émissions", "logement social", "tramway", "collèges", "budget primitif"],
  autres: ["budget", "logement social", "vélo", "école", "subvention"] };
const ONGLETS = { tout: "Tout", deliberations: "Délibérations", debats: "Débats", transcriptions: "Transcriptions" };
const PAR_PAGE = 20;
const FILTRES = ["depuis", "jusqua", "elu", "tri"];   // gardés dans l'adresse, comme q et type

// Période : préréglages (toutes les dates, mandats, années), une date précise ou une période libre,
// avec les champs de date du navigateur. Émet { depuis, jusqua } (AAAA-MM-JJ, "" pour sans borne).
const ChoixPeriode = {
  props: { prereglages: Array, depuis: String, jusqua: String, min: String, max: String },
  emits: ["choix"],
  setup(props, { emit }) {
    const prereglage = () => props.prereglages.findIndex(p => p.depuis === props.depuis && p.jusqua === props.jusqua);
    const deduit = () => prereglage() >= 0 ? String(prereglage()) : props.depuis && props.depuis === props.jusqua ? "date" : "periode";
    const mode = ref(deduit());
    watch(() => [props.depuis, props.jusqua, props.prereglages], () => { mode.value = deduit(); });
    const changerMode = v => {
      mode.value = v;
      if (/^\d+$/.test(v)) emit("choix", { depuis: props.prereglages[v].depuis, jusqua: props.prereglages[v].jusqua });
      else if (v === "date" && props.depuis) emit("choix", { depuis: props.depuis, jusqua: props.depuis });
    };
    const dater = (borne, v) => {
      if (mode.value === "date") return emit("choix", { depuis: v, jusqua: v });
      let [d, j] = borne === "depuis" ? [v, props.jusqua] : [props.depuis, v];
      if (d && j && d > j) [d, j] = [j, d];
      emit("choix", { depuis: d, jusqua: j });
    };
    return { mode, changerMode, dater };
  },
  template: `<span class="choix-periode">
    <select :value="mode" @change="changerMode($event.target.value)" aria-label="Période">
      <option v-for="(p, i) in prereglages" :value="String(i)">{{ p.libelle }}</option>
      <option value="date">Une date précise…</option>
      <option value="periode">Une période…</option>
    </select>
    <input v-if="mode === 'date'" type="date" :value="depuis" :min="min" :max="max" aria-label="Date de la séance"
      @change="dater('depuis', $event.target.value)">
    <template v-if="mode === 'periode'">
      <label>du <input type="date" :value="depuis" :min="min" :max="max" @change="dater('depuis', $event.target.value)"></label>
      <label>au <input type="date" :value="jusqua" :min="min" :max="max" @change="dater('jusqua', $event.target.value)"></label>
    </template>
  </span>`,
};

// Élu : liste déroulante filtrée à la saisie (prénom, nom ou groupe, sans tenir compte des accents),
// au clavier (↑ ↓ Entrée Échap) ou à la souris. v-model : identifiant de l'élu, "" pour tous.
const sansAccents = s => (s || "").normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
const ChoixElu = {
  props: { elus: Array, modelValue: String },
  emits: ["update:modelValue"],
  setup(props, { emit }) {
    const texte = ref(""), ouvert = ref(false), actif = ref(0);
    const nom = e => `${e.prenom || ""} ${e.nom}`.trim();
    const choisi = computed(() => props.elus.find(e => String(e.id) === props.modelValue));
    watch(choisi, e => { texte.value = e ? nom(e) : ""; }, { immediate: true });
    // Les noms qui commencent par la saisie d'abord, puis les prénoms, puis le reste (groupe compris).
    const propositions = computed(() => {
      const mots = sansAccents(texte.value).split(/\s+/).filter(Boolean);
      if (choisi.value && texte.value === nom(choisi.value)) return props.elus.filter(e => e === choisi.value);
      const rang = e => {
        const n = sansAccents(e.nom), p = sansAccents(e.prenom);
        return mots.some(m => n.startsWith(m)) ? 0 : mots.some(m => p.startsWith(m)) ? 1 : 2;
      };
      return props.elus.filter(e => mots.every(m => sansAccents(`${e.prenom} ${e.nom} ${e.groupe}`).includes(m)))
        .map(e => [rang(e), e]).sort((a, b) => a[0] - b[0]).map(([, e]) => e).slice(0, 10);
    });
    const montre = computed(() => ouvert.value && texte.value.trim() && propositions.value.length > 0);
    const choisir = e => { emit("update:modelValue", e ? String(e.id) : ""); texte.value = e ? nom(e) : ""; ouvert.value = false; };
    const bouger = d => {
      ouvert.value = true;
      const n = propositions.value.length;
      if (n) actif.value = (actif.value + d + n) % n;
    };
    const valider = () => {
      if (!texte.value.trim()) choisir(null);
      else if (montre.value) choisir(propositions.value[actif.value]);
    };
    const fermer = () => { ouvert.value = false; texte.value = choisi.value ? nom(choisi.value) : ""; };
    const saisir = () => { ouvert.value = true; actif.value = 0; };
    return { texte, actif, propositions, montre, nom, choisir, bouger, valider, fermer, saisir };
  },
  template: `<span class="choix-elu">
    <input v-model="texte" placeholder="Tous les élus" aria-label="Élu" role="combobox" aria-autocomplete="list"
      aria-controls="choix-elu-liste" :aria-expanded="!!montre" :aria-activedescendant="montre ? 'choix-elu-' + actif : null"
      autocomplete="off" @input="saisir" @focus="$event.target.select()" @blur="fermer"
      @keydown.down.prevent="bouger(1)" @keydown.up.prevent="bouger(-1)" @keydown.enter.prevent="valider"
      @keydown.esc="fermer">
    <button v-if="modelValue" type="button" class="effacer" title="Tous les élus" aria-label="Retirer le filtre élu"
      @click="choisir(null)">×</button>
    <ul v-if="montre" id="choix-elu-liste" class="propositions" role="listbox">
      <li v-for="(e, i) in propositions" :id="'choix-elu-' + i" role="option" :aria-selected="i === actif"
        :class="{ actif: i === actif }" @mousedown.prevent="choisir(e)" @mouseenter="actif = i">
        <span class="nom">{{ nom(e) }}</span><span v-if="e.groupe" class="groupe">{{ e.groupe }}</span></li>
    </ul>
  </span>`,
};

const Accueil = {
  components: { ChoixPeriode, ChoixElu },
  setup() {
    const saisie = ref(route.query.q || ""), stats = ref(null), res = ref(null), suite = ref(false), elus = ref([]);
    const q = computed(() => (route.query.q || "").trim());
    const onglet = computed(() => ONGLETS[route.query.type] ? route.query.type : "tout");
    const filtres = computed(() => Object.fromEntries(FILTRES.map(k => [k, route.query[k] || ""])));
    api("v1/statistiques").then(r => stats.value = r).catch(() => {});
    api("elus").then(r => elus.value = r).catch(() => {});
    // Adresse de la page de résultats : la requête, l'onglet et les filtres en cours, avec des changements.
    const url = (changes = {}) => {
      const p = { q: q.value, type: onglet.value === "tout" ? "" : onglet.value, ...filtres.value, ...changes };
      return L("/?") + new URLSearchParams(Object.entries(p).filter(([, v]) => v)).toString();
    };
    const lien = (texte, type) => L("/?q=") + encodeURIComponent(texte) + (type && type !== "tout" ? "&type=" + type : "");
    const chercher = () => { if (saisie.value.trim()) location.hash = url({ q: saisie.value.trim() }); };
    const filtrer = changes => { location.hash = url(changes); };

    // Période : préréglages (toutes les dates, un mandat, une année) ; date ou période libres dans ChoixPeriode.
    const periodes = computed(() => {
      const out = [{ libelle: "Toutes les dates", depuis: "", jusqua: "" }];
      for (const m of [...(stats.value?.mandats || [])].reverse())
        out.push({ libelle: `Mandat ${m.periode}`, depuis: m.installation, jusqua: m.fin ? m.fin : "" });
      const [debut, fin] = (stats.value?.periode || []).map(d => Number(d?.slice(0, 4)));
      for (let a = fin; debut && a >= debut; a--) out.push({ libelle: String(a), depuis: `${a}-01-01`, jusqua: `${a}-12-31` });
      return out;
    });
    const elu = computed({ get: () => filtres.value.elu, set: v => filtrer({ elu: v }) });
    const filtre = computed(() => FILTRES.some(k => filtres.value[k] && k !== "tri"));

    const charger = async () => {
      saisie.value = q.value;
      if (q.value.length < 2) { res.value = null; return; }
      const t = onglet.value === "tout" ? {} : { type: onglet.value };
      const r = await api("recherche", { q: q.value, limite: onglet.value === "tout" ? 5 : PAR_PAGE, ...filtres.value, ...t });
      // Les totaux de chaque onglet restent affichés quand on n'en regarde qu'un.
      if (onglet.value !== "tout") r.totaux = (await api("recherche", { q: q.value, limite: 1, ...filtres.value })).totaux;
      res.value = { ...r, q: q.value };
    };
    const plus = async () => {
      suite.value = true;
      const t = onglet.value;
      const r = await api("recherche", { q: q.value, type: t, limite: PAR_PAGE, decalage: res.value[t].length, ...filtres.value });
      res.value[t].push(...r[t]);
      suite.value = false;
    };
    // Débats et transcriptions : un résultat par point de l'ordre du jour ; ses autres passages à la demande.
    const autres = async (x, t) => {
      if (x.autres) { x.ouvert = !x.ouvert; return; }
      const passage = t === "debats" ? { section: x.section_id } : { video: x.video_id, de_ms: x.de_ms, a_ms: x.a_ms };
      const r = await api("recherche", { q: q.value, type: t, limite: 100, ...passage, ...filtres.value });
      x.autres = r[t].filter(y => y.id !== x.id);
      x.ouvert = true;
    };
    watch(() => [route.nom, route.query.q, route.query.type, ...FILTRES.map(k => route.query[k])],
          () => route.nom === "accueil" && charger(), { immediate: true });
    return { saisie, stats, res, q, onglet, suite, lien, url, chercher, filtrer, plus, autres, filtres, filtre,
             periodes, elus, elu,
             dateFr, temps, nombre, surligner, lienVideo, ONGLETS, STATUTS,
             EXEMPLES: EXEMPLES[route.collectivite] || EXEMPLES.autres };
  },
  template: `<section v-if="!q" class="moteur">
    <h1 class="marque">Conseils <span>ouverts</span></h1>
    <p class="accroche">Le moteur de recherche des conseils {{ $c.de }}</p>
    <form class="champ" role="search" @submit.prevent="chercher">
      <input type="search" v-model="saisie" autofocus placeholder="Un sujet, un lieu, un élu, une citation…" aria-label="Rechercher">
      <button type="submit">Rechercher</button>
    </form>
    <p class="exemples">Par exemple : <a v-for="e in EXEMPLES" :href="lien(e)">{{ e }}</a></p>
    <p v-if="stats" class="petit doux">{{ stats.seances }} séances, du {{ dateFr(stats.periode[0]) }} au {{ dateFr(stats.periode[1]) }} ·
      {{ nombre(stats.deliberations) }} délibérations · {{ nombre(stats.prises_de_parole) }} prises de parole · {{ stats.heures_de_video }} h de vidéo</p>
  </section>
  <section v-else class="resultats-moteur">
    <form class="champ compact" role="search" @submit.prevent="chercher">
      <input type="search" v-model="saisie" aria-label="Rechercher">
      <button type="submit">Rechercher</button>
    </form>
    <div class="onglets" role="tablist">
      <a v-for="(nom, t) in ONGLETS" :href="url({ type: t === 'tout' ? '' : t })" :class="{actif: onglet===t}" role="tab">{{ nom }}<span
        v-if="t !== 'tout' && res?.totaux" class="doux"> ({{ nombre(res.totaux[t]) }})</span></a>
    </div>
    <div class="outils">
      <ChoixPeriode :prereglages="periodes" :depuis="filtres.depuis" :jusqua="filtres.jusqua"
        :min="stats?.periode?.[0]" :max="stats?.periode?.[1]" @choix="filtrer" />
      <ChoixElu v-model="elu" :elus="elus" />
      <select :value="filtres.tri || 'pertinence'" @change="filtrer({ tri: $event.target.value === 'date' ? 'date' : '' })" aria-label="Tri">
        <option value="pertinence">Les plus pertinents</option><option value="date">Les plus récents</option></select>
      <a v-if="filtre" :href="url({ depuis: '', jusqua: '', elu: '' })" class="petit">Retirer les filtres</a>
    </div>
    <p v-if="filtres.elu" class="petit doux">Filtre élu : seules les prises de parole des procès-verbaux nomment
      l'orateur ; délibérations et transcriptions des vidéos ne sont pas filtrées par élu.</p>
    <p v-if="!res" class="doux">Recherche…</p>
    <p v-else-if="!Object.values(res.totaux).some(n => n)" class="doux">Aucun résultat pour « {{ q }} »<span v-if="filtre">
      avec ces filtres (<a :href="url({ depuis: '', jusqua: '', elu: '' })">les retirer</a>)</span>.
      Essayer moins de mots, ou un autre mot du même sujet.</p>
    <template v-else><template v-for="t in (onglet === 'tout' ? ['deliberations', 'debats', 'transcriptions'] : [onglet])">
      <h2 v-if="onglet === 'tout' && res[t]?.length">{{ ONGLETS[t] }}</h2>
      <div v-for="x in res[t]" class="r">
        <template v-if="t === 'deliberations'">
          <div class="r-source">Délibération n° {{ x.numero }} · séance du {{ dateFr(x.date) }}
            <span v-if="x.thematique_libelle"> · {{ lib(x.thematique_libelle) }}</span><span v-if="x.statut"> · {{ STATUTS[x.statut] }}</span></div>
          <a class="r-titre" :href="L('/deliberation/') + encodeURIComponent(x.numero)">{{ x.titre }}</a>
        </template>
        <template v-else-if="t === 'debats'">
          <div class="r-source">Débat · séance du {{ dateFr(x.date) }}<span v-if="x.page_pv"> · procès-verbal p. {{ x.page_pv }}</span></div>
          <a class="r-titre" :href="x.debut_ms != null ? lienVideo(x.seance_id, x.video_id, x.debut_ms) : L('/seance/') + x.seance_id">
            {{ x.elu || x.orateur || 'Débat' }}<span v-if="x.debut_ms != null"> · {{ temps(x.debut_ms) }}</span></a>
          <div class="petit doux">{{ x.section }}</div>
        </template>
        <template v-else>
          <div class="r-source">Transcription de la vidéo · séance du {{ dateFr(x.date) }}<span v-if="x.partie > 1"> · partie {{ x.partie }}</span></div>
          <a class="r-titre" :href="lienVideo(x.seance_id, x.video_id, x.debut_ms)">Passage à {{ temps(x.debut_ms) }}</a>
          <div v-if="x.deliberation_titre" class="petit doux">Délibération n° {{ x.deliberation_numero }} · {{ x.deliberation_titre }}</div>
        </template>
        <div class="r-extrait" v-html="surligner(x.extrait)"></div>
        <template v-if="t !== 'deliberations' && x.passages > 1">
          <button type="button" class="lien petit" @click="autres(x, t)" :aria-expanded="!!x.ouvert">
            {{ x.ouvert ? 'Masquer' : (x.passages - 1) + (x.passages > 2 ? ' autres passages' : ' autre passage')
               + (t === 'debats' ? ' dans ce débat' : ' à proximité dans la vidéo') }}</button>
          <div v-if="x.ouvert" class="r-autres">
            <div v-for="y in x.autres" class="r-autre">
              <a v-if="t === 'transcriptions'" :href="lienVideo(y.seance_id, y.video_id, y.debut_ms)">Passage à {{ temps(y.debut_ms) }}</a>
              <a v-else :href="y.debut_ms != null ? lienVideo(y.seance_id, y.video_id, y.debut_ms) : L('/seance/') + y.seance_id">
                {{ y.elu || y.orateur || 'Débat' }}<span v-if="y.debut_ms != null"> · {{ temps(y.debut_ms) }}</span></a>
              <div class="r-extrait" v-html="surligner(y.extrait)"></div>
            </div>
          </div>
        </template>
      </div>
      <p v-if="onglet === 'tout' && res.totaux[t] > res[t].length"><a :href="url({ type: t })">Voir les {{ nombre(res.totaux[t]) }} résultats
        ({{ ONGLETS[t].toLowerCase() }}) →</a></p>
      <p v-if="onglet !== 'tout' && res.totaux[t] > res[t].length">
        <button class="bouton" :disabled="suite" @click="plus">Plus de résultats</button></p>
    </template></template>
    <p class="petit doux">Tous les mots sont cherchés, avec leurs variantes (« collège » trouve « collèges ») ;
      "entre guillemets" pour une expression exacte, -mot pour l'exclure, OR pour l'un ou l'autre.
      Les débats viennent des procès-verbaux officiels ; chacun renvoie au passage de la vidéo.
      Pour les séances dont le procès-verbal n'est pas encore publié, on cherche dans la transcription automatique
      de la vidéo, sans nom d'orateur. Pour filtrer les délibérations par thème, type d'acte ou vote :
      <a :href="L('/deliberations?q=') + encodeURIComponent(q)">page Délibérations</a>.</p>
  </section>`,
};

// ── Séances ───────────────────────────────────────────────────────────────────────────
const Seances = {
  setup() {
    const seances = ref(null);
    api("seances").then(r => seances.value = r);
    return { seances, dateFr, NIVEAUX };
  },
  template: `<section>
    <h1>Les séances du Conseil {{ $c.de }}</h1>
    <p class="doux">Vidéos, délibérations, débats et votes, avec leurs sources. Chaque séance s'enrichit
      au fil des publications de la collectivité : ordre du jour, puis délibérations, puis procès-verbal.</p>
    <p v-if="!seances" class="doux">Chargement…</p>
    <div class="grille">
      <a v-for="s in seances" :key="s.id" class="carte" :href="L('/seance/') + s.id">
        <div class="pastille niveau">Niveau {{ s.niveau }} · {{ NIVEAUX[s.niveau][0] }}</div>
        <h2 style="margin:.5rem 0">{{ s.titre }}</h2>
        <div class="doux petit">{{ s.nb_deliberations }} délibérations · {{ s.nb_videos }} vidéo(s)
          <span v-if="s.nb_scrutins"> · {{ s.nb_scrutins }} votes électroniques</span>
          <span v-if="s.nb_moments_cles"> · {{ s.nb_moments_cles }} moments clés</span>
          <span v-if="s.nb_moments"> · {{ s.nb_moments }} moments crousti</span></div>
      </a>
    </div></section>`,
};

// ── Séance ────────────────────────────────────────────────────────────────────────────
const Seance = {
  components: { BarreVote },
  setup() {
    const s = ref(null), texte = ref(null), onglet = ref("chapitres"), video = ref(null), suivre = ref(true);
    const instant = ref(0), videoId = ref(null), erreur = ref(null);
    const charger = async id => {
      try {
        [s.value, texte.value] = await Promise.all([api(`seances/${id}`), api(`seances/${id}/transcription`)]);
        videoId.value = Number(route.query.v) || s.value.videos[0]?.id;
        if (s.value.resume?.paragraphes.length) onglet.value = "resume";
        else if (!s.value.chapitres.length) onglet.value = "deliberations";
        await nextTick();
        if (route.query.t) aller(Number(route.query.t), videoId.value, false);
      } catch (e) { erreur.value = e.message; }
    };
    const videoCourante = computed(() => s.value?.videos.find(v => v.id === videoId.value));
    // Sous-titres YouTube : fragments de quelques mots, regroupés par paragraphes d'environ 30 s.
    const lignes = computed(() => {
      if (!texte.value) return [];
      // Sans vidéo, le verbatim du PV en entier (sans instants).
      const l = s.value?.videos.length ? texte.value.lignes.filter(x => x.video_id === videoId.value) : texte.value.lignes;
      if (texte.value.source === "pv") return l;
      const blocs = [];
      for (const x of l) {
        const b = blocs[blocs.length - 1];
        if (b && x.debut_ms - b.debut_ms < 30000) { b.texte += " " + x.texte; b.fin_ms = x.fin_ms; }
        else blocs.push({ ...x });
      }
      return blocs;
    });
    const actif = computed(() => {
      let k = -1;
      lignes.value.forEach((x, i) => { if (x.debut_ms <= instant.value) k = i; });
      return k;
    });
    const chapitres = computed(() => (s.value?.chapitres || []).filter(c => c.video_id === videoId.value));
    const chapitreActif = computed(() => {
      let k = -1;
      chapitres.value.forEach((c, i) => { if (c.instant_ms <= instant.value && c.type !== "vote") k = i; });
      return k;
    });
    // Vidéo sans copie sur la plateforme : lecteur YouTube (IFrame API, sans cookies).
    const ytBox = ref(null);
    let yt = null, ytTimer = null, ytPending = null;
    function lecteurYouTube(id) {
      detruireYouTube();
      const creer = () => {
        yt = new YT.Player(ytBox.value, {
          videoId: id, host: "https://www.youtube-nocookie.com",
          playerVars: { rel: 0, modestbranding: 1 },
          events: { onReady: () => { if (ytPending) { const [ms, lecture] = ytPending; ytPending = null; seekYouTube(ms, lecture); } } },
        });
        ytTimer = setInterval(() => { if (yt?.getCurrentTime) instant.value = yt.getCurrentTime() * 1000; }, 500);
      };
      if (window.YT?.Player) return creer();
      window.onYouTubeIframeAPIReady = creer;
      if (!document.getElementById("yt-api")) {
        const s = Object.assign(document.createElement("script"), { id: "yt-api", src: "https://www.youtube.com/iframe_api" });
        document.head.appendChild(s);
      }
    }
    function seekYouTube(ms, lecture) {
      if (!yt?.seekTo) { ytPending = [ms, lecture]; return; }
      yt.seekTo(ms / 1000, true);
      if (lecture) yt.playVideo();
    }
    function detruireYouTube() {
      clearInterval(ytTimer);
      yt?.destroy?.();
      yt = null;
    }
    // Vidéo lue depuis le flux HLS du diffuseur de la collectivité (Vodalys) : hls.js, sauf là où le
    // navigateur lit le HLS lui-même (Safari).
    let hls = null;
    function lecteurFlux(flux) {
      detruireFlux();
      const el = video.value;
      if (!el) return;
      if (el.canPlayType("application/vnd.apple.mpegurl")) { el.src = flux; return; }
      const brancher = () => {
        hls = new Hls({ enableWorker: false });
        hls.loadSource(flux);
        hls.attachMedia(el);
      };
      if (window.Hls) return brancher();
      let s = document.getElementById("hls-js");
      if (!s) {
        s = Object.assign(document.createElement("script"), { id: "hls-js", src: "vendor/hls.light-1.7.5.min.js" });
        document.head.appendChild(s);
      }
      s.addEventListener("load", brancher, { once: true });
    }
    function detruireFlux() { hls?.destroy(); hls = null; }
    onBeforeUnmount(() => { detruireYouTube(); detruireFlux(); });
    watch(videoCourante, v => {
      if (v && !v.url && !v.flux) nextTick(() => lecteurYouTube(v.youtube_id)); else detruireYouTube();
      if (v?.flux) nextTick(() => lecteurFlux(v.flux)); else detruireFlux();
    });

    function aller(ms, vid = videoId.value, lecture = true) {
      videoId.value = vid;
      nextTick(() => {
        if (!videoCourante.value?.url && !videoCourante.value?.flux) return seekYouTube(ms, lecture);
        const el = video.value;
        if (!el) return;
        const go = () => { el.currentTime = ms / 1000; if (lecture) el.play().catch(() => {}); };
        el.readyState >= 1 ? go() : el.addEventListener("loadedmetadata", go, { once: true });
      });
    }
    const maj = () => { instant.value = (video.value?.currentTime || 0) * 1000; };
    watch(actif, k => {
      if (!suivre.value || k < 0) return;
      document.getElementById("ligne-" + k)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    });
    watch(() => route.params.id, id => id && route.nom === "seance" && charger(id), { immediate: true });
    return { s, texte, onglet, video, ytBox, suivre, instant, videoId, videoCourante, lignes, actif, chapitres,
             chapitreActif, erreur, aller, maj, temps, dateFr, NIVEAUX, DIVISION, STATUTS, AXES, euros };
  },
  template: `<section v-if="erreur" class="note">Séance introuvable ({{ erreur }}).</section>
  <section v-else-if="s">
    <div class="doux petit"><a :href="L('/seances')">Séances</a> › {{ dateFr(s.date) }}</div>
    <h1>{{ s.titre }}</h1>
    <div><span class="pastille niveau">Niveau {{ s.niveau }} · {{ NIVEAUX[s.niveau][0] }}</span>
      <span v-if="s.presences.present" class="pastille neutre">{{ s.presences.present }} présents · {{ s.presences.excuse || 0 }} excusés</span></div>
    <p class="note">{{ NIVEAUX[s.niveau][1] }}</p>
    <div class="seance">
      <div>
        <div v-if="videoCourante">
          <video v-if="videoCourante.url" ref="video" :src="videoCourante.url" controls preload="metadata" @timeupdate="maj" @seeked="maj"></video>
          <video v-else-if="videoCourante.flux" ref="video" :key="videoCourante.id" controls preload="metadata" @timeupdate="maj" @seeked="maj"></video>
          <div v-else class="youtube"><div ref="ytBox"></div></div>
          <div class="doux petit">
            <span v-if="s.videos.length > 1">
              <select v-model="videoId"><option v-for="v in s.videos" :value="v.id">Partie {{ v.partie }}</option></select> ·
            </span>
            Vidéo : {{ videoCourante.flux ? 'lue depuis Vodalys, le diffuseur de la collectivité'
              : !videoCourante.url ? 'lue depuis YouTube (pas encore de copie sur la plateforme)'
              : videoCourante.origine === 'enregistrement' ? 'enregistrée en direct par la plateforme' : 'copie de la vidéo YouTube' }}
            · <a v-if="videoCourante.page" :href="videoCourante.page" target="_blank" rel="noopener">page Vodalys</a>
            <a v-else :href="videoCourante.youtube" target="_blank" rel="noopener">page YouTube</a>
            <span v-if="!videoCourante.transcription"> · pas encore de transcription</span>
          </div>
        </div>
        <p v-else class="note">Pas de vidéo pour cette séance.</p>
        <div class="onglets" role="tablist">
          <button v-if="s.resume?.paragraphes.length" :class="{actif: onglet==='resume'}" @click="onglet='resume'">Résumé</button>
          <button :class="{actif: onglet==='chapitres'}" @click="onglet='chapitres'">
            Chapitres{{ s.chapitres_exacts ? '' : ' provisoires' }} ({{ chapitres.length }})</button>
          <button v-if="s.moments_cles.length" :class="{actif: onglet==='cles'}" @click="onglet='cles'">Moments clés{{ s.moments_cles_provisoires ? ' provisoires' : '' }} ({{ s.moments_cles.length }})</button>
          <button v-if="s.moments.length" :class="{actif: onglet==='moments'}" @click="onglet='moments'">Moments crousti{{ s.moments_provisoires ? ' provisoires' : '' }} ({{ s.moments.length }})</button>
          <button :class="{actif: onglet==='deliberations'}" @click="onglet='deliberations'">Délibérations ({{ s.deliberations.length }})</button>
          <button :class="{actif: onglet==='documents'}" @click="onglet='documents'">Documents</button>
        </div>
        <div v-if="onglet==='resume' && s.resume">
          <div class="resume"><p v-for="p in s.resume.paragraphes">{{ p }}</p></div>
          <p class="doux petit">Résumé écrit automatiquement par un modèle de langue, avec la consigne de rester
            neutre et factuel, à partir de la transcription de la vidéo{{ s.resume.source.includes('délibérations')
            ? ' et des délibérations publiées' + (s.resume.source.includes('votes') ? ' (résultats et votes des groupes)' : '') : '' }}.
            Il peut contenir des erreurs : la vidéo et les documents officiels font foi. Pour retrouver un passage :
            onglets Chapitres et Délibérations.</p>
        </div>
        <div v-if="onglet==='chapitres'">
          <p v-if="!s.chapitres_exacts && chapitres.length" class="doux petit">Chapitres provisoires, repérés dans la
            transcription (annonces de la présidence de séance) : ils seront remplacés par des chapitres exacts à la publication du procès-verbal.</p>
          <p v-if="!chapitres.length" class="doux">Pas encore de chapitres : il faut une transcription de la vidéo ou le procès-verbal.</p>
          <ul class="liste defile">
            <li v-for="(c, i) in chapitres" :class="{actif: i===chapitreActif}">
              <button class="temps" @click="aller(c.instant_ms)">{{ temps(c.instant_ms) }}</button>
              <span :class="{doux: c.type==='vote'}">{{ c.titre }}</span>
            </li>
          </ul>
        </div>
        <div v-if="onglet==='cles'">
          <p class="doux petit">Décisions à impact : écho dans la presse locale (au moins 5 articles, ou 3 dont un qui fait
            état d'un débat ; articles repérés automatiquement d'après leur titre), enjeu démocratique (transparence, pouvoirs de l'exécutif, élus, participation) ou montant
            engagé parmi les plus élevés (au moins 10 M€, ou l'un des 3 plus gros de la séance).
            <template v-if="s.moments_cles_provisoires"> Instants provisoires, d'après la transcription : ils seront
            précisés à la publication du procès-verbal.</template></p>
          <div v-for="m in s.moments_cles" class="moment cle">
            <button v-if="m.debut_ms != null" class="temps" @click="aller(m.debut_ms, m.video_id)">{{ temps(m.debut_ms) }}</button>
            <a :href="L('/deliberation/') + encodeURIComponent(m.numero)"><strong>{{ m.titre }}</strong></a>
            <div class="petit"><span v-for="a in m.axes" class="pastille">{{ AXES[a] }}</span>
              <span v-if="m.montant" class="doux"> · {{ euros(m.montant) }} engagés</span>
              <span v-if="m.symbolique" class="doux"> · {{ m.symbolique }}</span></div>
          </div>
        </div>
        <div v-if="onglet==='moments'">
          <p v-if="s.moments_provisoires" class="doux petit">Moments provisoires, repérés dans la transcription de la
            vidéo : propos virulents ou visant quelqu'un dans la salle, recadrages (même vocabulaire pour tous les
            orateurs : le ton est repéré, jamais les positions). Ils seront remplacés à la publication du procès-verbal,
            qui note aussi les réactions de la salle et les interruptions.</p>
          <p v-else class="doux petit">Passages animés repérés dans le procès-verbal : réactions de la salle, interruptions,
            recadrages par la présidence, et propos virulents ou visant quelqu'un dans la salle (même vocabulaire pour
            tous les orateurs : le ton est repéré, jamais les positions).</p>
          <div v-for="m in s.moments" class="moment">
            <button class="temps" @click="aller(m.debut_ms, m.video_id)">{{ temps(m.debut_ms) }}</button>
            <strong>{{ m.titre }}</strong>
            <div class="petit" v-if="m.elus.length">Élus :
              <span v-for="(e, k) in m.elus"><a :href="L('/elu/') + e.id">{{ e.prenom }} {{ e.nom }}</a><span class="doux" v-if="e.groupe"> ({{ e.groupe }})</span>{{ k < m.elus.length - 1 ? ', ' : '' }}</span></div>
            <ul><li v-for="x in m.indices">{{ x.page_pv ? 'PV p. ' + x.page_pv : 'Vidéo ' + temps(x.instant_ms) }}<span v-if="x.cible" class="doux"> (vise : {{ x.cible }})</span> : {{ x.texte }}</li></ul>
          </div>
        </div>
        <div v-if="onglet==='deliberations'">
          <ul class="liste">
            <li v-for="d in s.deliberations">
              <button v-if="d.debut_ms != null || d.repere_ms != null" class="temps" @click="aller(d.debut_ms ?? d.repere_ms)">{{ temps(d.debut_ms ?? d.repere_ms) }}</button>
              <a :href="L('/deliberation/') + encodeURIComponent(d.numero)">{{ d.numero }}</a> · {{ d.titre }}
              <div class="petit doux">
                <span v-if="d.publication==='ordre_du_jour'" class="pastille neutre">À l'ordre du jour</span>
                <span v-if="d.thematique_libelle" class="pastille">{{ lib(d.thematique_libelle) }}</span>
                <span v-else-if="d.rubrique">{{ d.rubrique }}</span>
                <span v-if="d.statut"> · {{ STATUTS[d.statut] }}</span>
                <span v-if="d.division_libelle" :class="['division', d.division_libelle]"> · {{ DIVISION[d.division_libelle] }}</span>
              </div>
            </li>
          </ul>
        </div>
        <div v-if="onglet==='documents'">
          <ul class="liste">
            <li v-for="d in s.documents"><a :href="d.url" target="_blank" rel="noopener">{{ d.titre }}</a>
              <span class="doux petit"> · {{ d.nb_pages }} pages · {{ d.url === d.url_source ? 'sur le site de la collectivité'
                : 'à ouvrir depuis la page de la séance, sur le site de la collectivité' }}</span></li>
          </ul>
          <p v-if="!s.documents.length" class="doux">Aucun document général publié pour l'instant.</p>
        </div>
      </div>
      <aside class="carte">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:.5rem;flex-wrap:wrap">
          <h2 style="margin:0">Transcription</h2>
          <label v-if="s.videos.length" class="petit doux"><input type="checkbox" v-model="suivre"> suivre la vidéo</label>
        </div>
        <p class="doux petit" v-if="texte">
          <template v-if="texte.source==='pv' && !s.videos.length">Verbatim du procès-verbal (pas de vidéo pour cette séance).</template>
          <template v-else-if="texte.source==='pv'">Verbatim du procès-verbal, placé dans la vidéo.</template>
          <template v-else-if="texte.source==='youtube'">Sous-titres automatiques de YouTube (reconnaissance vocale, sans nom d'orateur).</template>
          <template v-else-if="texte.source && texte.source.startsWith('whisper')">Transcription automatique (Whisper), sans nom d'orateur.</template>
          <template v-else>Pas encore de transcription pour cette vidéo.</template>
        </p>
        <div class="defile transcription">
          <div v-for="(l, i) in lignes" :id="'ligne-' + i" :class="['ligne', {actif: i===actif}]">
            <button v-if="l.debut_ms != null" class="temps" @click="aller(l.debut_ms)">{{ temps(l.debut_ms) }}</button>
            <span v-if="l.type==='didascalie'" class="didascalie">{{ l.texte }}</span>
            <template v-else>
              <span v-if="l.orateur" class="orateur"><a v-if="l.elu_id" :href="L('/elu/') + l.elu_id">{{ l.orateur }}</a><template v-else>{{ l.orateur }}</template>
                <span class="doux" v-if="l.groupe"> ({{ l.groupe }})</span> :</span>
              {{ l.texte }}
              <span v-if="l.page_pv" class="doux petit"> [PV p. {{ l.page_pv }}]</span>
            </template>
          </div>
        </div>
      </aside>
    </div>
  </section>
  <p v-else class="doux">Chargement…</p>`,
};

// ── Délibération ──────────────────────────────────────────────────────────────────────
const Deliberation = {
  components: { BarreVote },
  setup() {
    const d = ref(null), erreur = ref(null);
    watch(() => route.params.id, async n => {
      if (!n || route.nom !== "deliberation") return;
      // Numéro en paramètre : ceux de Lille contiennent une barre oblique (« 26/353 »).
      try { d.value = await api("deliberations/detail", { numero: n }); } catch (e) { erreur.value = e.message; }
    }, { immediate: true });
    const parGroupe = votes => {
      const g = {};
      for (const v of votes) (g[v.groupe || "?"] ??= []).push(v);
      return g;
    };
    return { d, erreur, parGroupe, temps, dateFr, lienVideo, POSITIONS, DIVISION, STATUTS, AXES, euros };
  },
  template: `<section v-if="erreur" class="note">Délibération introuvable ({{ erreur }}).</section>
  <section v-else-if="d">
    <div class="doux petit"><a :href="L('/seances')">Séances</a> › <a :href="L('/seance/') + d.seance_id">{{ d.seance }}</a> › n° {{ d.numero }}</div>
    <h1>{{ d.titre }}</h1>
    <div style="display:flex;gap:.4rem;flex-wrap:wrap">
      <span v-if="d.publication==='ordre_du_jour'" class="pastille neutre">À l'ordre du jour (pas encore publiée)</span>
      <span v-if="d.statut" class="pastille neutre">{{ STATUTS[d.statut] }}</span>
      <span v-for="t in d.thematiques" :class="['pastille', {neutre: !t.principale}]">{{ lib(t.libelle) }}</span>
      <span v-if="d.type_acte_libelle" class="pastille neutre">{{ lib(d.type_acte_libelle) }}</span>
    </div>
    <div class="grille fiche" style="margin-top:1rem">
      <div class="carte">
        <table>
          <tr v-if="d.commission"><th>Commission</th><td>{{ d.commission }}</td></tr>
          <tr v-if="d.rubrique"><th>Rubrique de l'ordre du jour</th><td>{{ d.rubrique }}</td></tr>
          <tr v-if="d.rapporteur"><th>Rapporteur</th><td>
            <a v-if="d.rapporteur_elu_id" :href="L('/elu/') + d.rapporteur_elu_id">{{ d.rapporteur_elu || d.rapporteur }}</a><template v-else>{{ d.rapporteur }}</template></td></tr>
          <tr v-if="d.communes"><th>Communes</th><td>{{ d.communes }}</td></tr>
          <tr v-if="d.delegation"><th>Service</th><td>{{ d.delegation }}<span v-if="d.direction"> · {{ d.direction }}</span></td></tr>
          <tr v-if="d.date_publication"><th>Publication</th><td>{{ dateFr(d.date_publication) }}</td></tr>
          <tr v-if="d.resultat"><th>Résultat (PV)</th><td>{{ d.resultat }}</td></tr>
        </table>
      </div>
      <div class="carte">
        <h3 style="margin-top:0">Division</h3>
        <p v-if="d.division != null"><span :class="['division', d.division_libelle]">{{ DIVISION[d.division_libelle] }}</span>
          <span class="doux"> · score {{ d.division.toFixed(2) }}</span></p>
        <p v-else-if="d.division_base==='sans_decompte'" class="doux">Opposition déclarée à main levée, sans décompte des voix.</p>
        <p v-else class="doux">Pas encore connue (procès-verbal non publié).</p>
        <p class="doux petit">1 : tous les votants dans le même sens ; 0 : autant de « pour » que de contre, abstentions et refus de vote.</p>
        <template v-if="d.impact">
          <h3>Impact</h3>
          <p v-if="d.impact.axes.length"><span v-for="a in d.impact.axes" class="pastille">{{ AXES[a] }}</span></p>
          <p v-if="d.impact.montant">Montant engagé : <strong>{{ euros(d.impact.montant) }}</strong>
            <span class="doux petit"><br>« {{ d.impact.montant_extrait }} »</span></p>
          <p v-if="d.impact.symbolique">Enjeu démocratique : {{ d.impact.symbolique }}</p>
          <p class="petit">Presse locale : {{ d.articles.length }} article(s) repéré(s) automatiquement d'après leur titre<span v-if="d.impact.debat_presse">, dont au moins un fait état d'un débat</span>.</p>
        </template>
        <h3>Documents</h3>
        <ul class="liste"><li v-for="doc in d.documents"><a :href="doc.url" target="_blank" rel="noopener">{{ doc.titre }}</a>
          <span class="doux petit"><span v-if="doc.nb_pages"> · {{ doc.nb_pages }} pages</span> · {{ doc.url === doc.url_source
            ? 'sur le site de la collectivité' : 'à ouvrir depuis la page de la séance, sur le site de la collectivité' }}</span></li></ul>
        <p v-if="!d.documents.length && d.url_source"><a :href="d.url_source" target="_blank" rel="noopener">La délibération
          sur le site de la collectivité</a></p>
        <p v-else-if="!d.documents.length" class="doux">Pas encore publiés.</p>
      </div>
    </div>

    <h2 v-if="d.scrutins.length">Votes</h2>
    <div v-for="s in d.scrutins" class="carte" style="margin-bottom:1rem">
      <strong>{{ s.objet }}</strong>
      <div class="doux petit">{{ s.resultat }} · {{ s.votants }} votants
        <span v-if="s.instant_ms != null"> · <a :href="lienVideo(d.seance_id, s.video_id, s.instant_ms)">voir le vote ({{ temps(s.instant_ms) }})</a></span>
        <span v-if="s.page_pv"> · PV p. {{ s.page_pv }}</span>
        <span v-if="s.division_libelle" :class="['division', s.division_libelle]"> · {{ DIVISION[s.division_libelle] }}</span></div>
      <BarreVote :s="s" />
      <table style="margin-top:.6rem">
        <tr><th>Groupe</th><th>Position</th><th class="n">Pour</th><th class="n">Contre</th><th class="n">Abst.</th><th class="n">NPPV</th></tr>
        <tr v-for="g in s.groupes"><td>{{ g.groupe }}</td><td>{{ g.position }}</td><td class="n">{{ g.pour }}</td>
          <td class="n">{{ g.contre }}</td><td class="n">{{ g.abstention }}</td><td class="n">{{ g.ne_prend_pas_part }}</td></tr>
      </table>
      <details v-if="s.votes.length"><summary>Vote de chaque élu ({{ s.votes.length }})</summary>
        <div v-for="(votes, groupe) in parGroupe(s.votes)"><h3>{{ groupe }}</h3>
          <span v-for="v in votes" class="petit" style="display:inline-block;margin:0 .8rem .2rem 0">
            <a :href="L('/elu/') + v.elu_id">{{ v.prenom }} {{ v.nom }}</a> <span :class="'pos-' + v.position">{{ POSITIONS[v.position] }}</span>
            <span v-if="v.mandataire" class="doux"> (procuration : {{ v.mandataire }})</span>
            <span v-if="v.source==='ocr'" class="doux" title="Ligne relue par reconnaissance de caractères dans le PV"> *</span></span>
        </div>
        <p class="doux petit">* ligne du PV relue par reconnaissance de caractères (le PDF ne la contient qu'en image).</p>
      </details>
    </div>
    <div v-if="d.rectifications.length" class="note"><strong>Demandes de rectification de vote</strong> (pour information, le résultat ne change pas) :
      <ul><li v-for="r in d.rectifications">{{ r.texte }}</li></ul></div>

    <h2>Débat</h2>
    <p v-if="!d.debat.length && !d.reperes.length" class="doux">Pas encore disponible (procès-verbal non publié).</p>
    <div v-if="!d.debat.length && d.reperes.length"><p class="doux petit">En attendant le procès-verbal, annonces repérées dans la transcription :</p>
      <ul class="liste"><li v-for="r in d.reperes"><a class="temps" :href="lienVideo(d.seance_id, r.video_id, r.instant_ms)">{{ temps(r.instant_ms) }}</a>« {{ r.texte }} »</li></ul></div>
    <div class="carte transcription" v-if="d.debat.length">
      <div v-for="l in d.debat" class="ligne">
        <a v-if="l.debut_ms != null" class="temps" :href="lienVideo(d.seance_id, l.video_id, l.debut_ms)">{{ temps(l.debut_ms) }}</a>
        <span v-if="l.type==='didascalie'" class="didascalie">{{ l.texte }}</span>
        <template v-else><span v-if="l.orateur" class="orateur"><a v-if="l.elu_id" :href="L('/elu/') + l.elu_id">{{ l.orateur }}</a><template v-else>{{ l.orateur }}</template> :</span>
          {{ l.texte }} <span class="doux petit">[PV p. {{ l.page_pv }}]</span></template>
      </div>
    </div>
  </section>
  <p v-else class="doux">Chargement…</p>`,
};

// ── Délibérations : liste filtrable ───────────────────────────────────────────────────
const Deliberations = {
  setup() {
    const f = reactive({ q: route.query.q || "", thematique: "", type_acte: "", division: "", seance_id: "" });
    const refs = ref(null), seances = ref([]), res = ref(null);
    api("referentiels").then(r => refs.value = r);
    api("seances").then(r => seances.value = r);
    const lancer = async () => { res.value = await api("deliberations", { ...f, limite: 100 }); };
    watch(() => route.query.q, q => { if (route.nom === "deliberations") { f.q = q || ""; lancer(); } });
    watch(() => [f.thematique, f.type_acte, f.division, f.seance_id], lancer);
    onMounted(lancer);
    return { f, refs, seances, res, lancer, surligner, DIVISION, STATUTS };
  },
  template: `<section>
    <h1>Délibérations</h1>
    <form class="filtres" @submit.prevent="lancer">
      <input v-model="f.q" placeholder="Mot-clé (ex. vélo, logement social…)" aria-label="Mot-clé">
      <select v-model="f.thematique" aria-label="Thématique"><option value="">Toutes les thématiques</option>
        <option v-for="t in refs?.thematiques" :value="t.slug">{{ lib(t.libelle) }} ({{ t.nb }})</option></select>
      <select v-model="f.type_acte" aria-label="Type d'acte"><option value="">Tous les types d'acte</option>
        <option v-for="t in refs?.types_acte" :value="t.slug">{{ lib(t.libelle) }}</option></select>
      <select v-model="f.division" aria-label="Division"><option value="">Toute division</option>
        <option value="clive">Clivé</option><option value="majorite_nette">Majorité nette</option><option value="consensuel">Consensuel</option></select>
      <select v-model="f.seance_id" aria-label="Séance"><option value="">Toutes les séances</option>
        <option v-for="s in seances" :value="s.id">{{ s.titre }}</option></select>
      <button type="submit">Rechercher</button>
    </form>
    <p v-if="res" class="doux petit">{{ res.total }} délibération(s){{ res.total > res.resultats.length ? ', les ' + res.resultats.length + ' premières affichées' : '' }}.
      Pour chercher aussi dans les débats et les vidéos : <a :href="L('/')">moteur de recherche</a>.</p>
    <div v-for="d in res?.resultats" class="resultat">
      <a :href="L('/deliberation/') + encodeURIComponent(d.numero)">{{ d.numero }}</a> · {{ d.titre }}
      <div class="petit doux">{{ d.seance }}
        <span v-if="d.thematique_libelle" class="pastille">{{ lib(d.thematique_libelle) }}</span>
        <span v-if="d.statut"> · {{ STATUTS[d.statut] }}</span>
        <span v-if="d.division_libelle" :class="['division', d.division_libelle]"> · {{ DIVISION[d.division_libelle] }}</span></div>
      <div v-if="d.extrait" class="extrait" v-html="surligner(d.extrait)"></div>
    </div>
  </section>`,
};

// ── Élu ───────────────────────────────────────────────────────────────────────────────
const Elu = {
  setup() {
    const e = ref(null);
    watch(() => route.params.id, async id => { if (id && route.nom === "elu") e.value = await api(`elus/${id}`); }, { immediate: true });
    return { e, temps, dateFr, lienVideo, POSITIONS };
  },
  template: `<section v-if="e">
    <h1>{{ e.civilite }} {{ e.prenom }} {{ e.nom }}</h1>
    <p class="doux" v-if="e.presences[0]?.groupe">{{ e.presences[0].groupe }}</p>
    <div class="seance">
      <div>
        <h2>Prises de parole ({{ e.interventions.length }})</h2>
        <div v-for="i in e.interventions" class="resultat">
          <a v-if="i.debut_ms != null" :href="lienVideo(i.seance_id, i.video_id, i.debut_ms)">{{ dateFr(i.date) }} · {{ temps(i.debut_ms) }}</a>
          <span v-else class="doux">{{ dateFr(i.date) }}</span> <span class="doux">— {{ i.section }}</span>
          <div class="extrait">{{ i.texte.slice(0, 400) }}{{ i.texte.length > 400 ? '…' : '' }}</div></div>
        <p v-if="!e.interventions.length" class="doux">Aucune prise de parole dans les procès-verbaux importés.</p>
      </div>
      <aside>
        <h2>Présences</h2>
        <ul class="liste"><li v-for="p in e.presences"><a :href="L('/seance/') + p.seance_id">{{ p.titre }}</a> ·
          {{ p.statut === 'present' ? 'présent(e)' : p.statut === 'excuse' ? 'excusé(e)' : 'absent(e)' }}</li></ul>
        <h2>Votes ({{ e.votes.length }})</h2>
        <table><tr v-for="v in e.votes"><td><a v-if="v.numero" :href="L('/deliberation/') + encodeURIComponent(v.numero)">{{ v.numero }}</a>
          <span v-else class="petit">{{ v.objet.slice(0, 40) }}</span></td><td :class="'pos-' + v.position">{{ POSITIONS[v.position] }}</td></tr></table>
      </aside>
    </div>
  </section>`,
};

// ── Application ───────────────────────────────────────────────────────────────────────
const app = createApp({
  components: { Accueil, Seances, Seance, Deliberation, Deliberations, Elu, ChoixCollectivite },
  setup() {
    const vue = computed(() => ({ seances: "Seances", seance: "Seance", deliberation: "Deliberation",
      deliberations: "Deliberations", elu: "Elu" })[route.nom] || "Accueil");
    return { vue, route, univers };
  },
  template: `<header class="site">
      <a class="logo" :href="L('/')">Conseils <span>ouverts</span></a>
      <button class="univers" @click="univers.choix = true" title="Changer de collectivité" aria-haspopup="dialog">
        <img v-if="$c.logo" :src="$c.logo" alt=""><span class="nom">{{ $c.nom }}</span><span class="changer">changer</span>
      </button>
      <nav><a :href="L('/seances')" :class="{actif: route.nom.startsWith('seance')}">Séances</a>
        <a :href="L('/deliberations')" :class="{actif: route.nom.startsWith('deliberation')}">Délibérations</a></nav>
    </header>
    <ChoixCollectivite v-if="univers.choix" />
    <!-- Changer de collectivité recharge l'écran en cours, comme une autre application. -->
    <main><component :is="vue" :key="route.collectivite" /></main>
    <footer class="site">Initiative citoyenne, apolitique et sourcée. Sources : sites officiels des collectivités
      (délibérations, procès-verbaux), vidéos des séances. Chaque information renvoie à sa source.
      Données réutilisables : <a href="/documentation/">API publique et serveur MCP</a>.
      <a href="/mentions-legales.html">Mentions légales</a>.</footer>`,
});
app.config.globalProperties.L = L;
// Référentiel commun (thèmes, types d'acte) écrit pour la Métropole : « la Ville » pour une ville.
app.config.globalProperties.lib = l => l && courante.value.nature === "ville" ? l.replace(/\bla Métropole\b/g, "la Ville") : l;
Object.defineProperty(app.config.globalProperties, "$c", { get: () => courante.value });
app.mount("#app");
