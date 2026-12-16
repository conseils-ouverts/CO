// Mesure d'audience sans cookie : signale chaque page vue à Liwan, hébergé sur le même serveur
// (voir docs/TECHNIQUE.md, « Mesure d'audience »). Le script fourni par Liwan ignore ce qui suit
// le # des adresses, donc toutes les pages de ce site : celui-ci le remplace.
// Ne sont envoyés que l'adresse de la page, sans ses paramètres (ni recherche, ni filtres), et
// le site d'où vient le visiteur. Rien n'est écrit dans le navigateur ; rien n'est envoyé si
// celui-ci demande à ne pas être suivi (« Do Not Track », « Global Privacy Control »).
(() => {
  if (["localhost", "127.0.0.1", "[::1]"].includes(location.hostname)) return;
  if (navigator.globalPrivacyControl || navigator.doNotTrack === "1") return;

  const interne = document.referrer.startsWith(location.origin + "/");
  let page = null;
  let referent = interne ? "" : document.referrer.split(/[?#]/)[0].slice(0, 256);

  // « /#/seance/12?t=3 » → « /seance/12 » ; « /documentation/?doc=mcp » → « /documentation/mcp ».
  function adresse() {
    if (location.pathname === "/") {
      const [nom, id] = location.hash.slice(1).split("?")[0].split("/").filter(Boolean);
      return "/" + [nom === "recherche" ? "deliberations" : nom, id].filter(Boolean).join("/");
    }
    const doc = new URLSearchParams(location.search).get("doc");
    return location.pathname.replace(/\/(index\.html)?$/, "") + (["api", "mcp"].includes(doc) ? "/" + doc : "");
  }

  function envoyer(compteur, chemin, sortie) {
    const vue = { entity_id: compteur, name: "pageview", url: location.origin + chemin, exit: sortie };
    if (referent) vue.referrer = referent;
    return fetch("/audience", { method: "POST", keepalive: true, body: JSON.stringify(vue) }).catch(() => {});
  }

  function changement() {
    const nouvelle = adresse();
    if (nouvelle === page) return;
    page = nouvelle;
    const envoi = envoyer("site", page, false);
    referent = "";          // la provenance ne vaut que pour la première page de la visite
    return envoi;
  }

  // Liwan mesure le temps passé par page, pas par visite : second compteur, « visites », ouvert en
  // arrivant d'ailleurs et prolongé à chaque fois que le visiteur quitte une page (30 min au plus).
  window.addEventListener("hashchange", changement);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "hidden") return;
    envoyer("site", page, true);
    envoyer("visites", "/visite", true);
  });
  // L'un après l'autre : deux envois simultanés au moment où la clé du jour change compteraient deux visiteurs.
  const premier = changement();
  if (!interne) premier.then(() => envoyer("visites", "/visite", false));
})();
