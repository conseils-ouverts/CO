// Affiche API.md ou MCP.md (?doc=mcp) ; dans un fichier à part : la politique de sécurité du site refuse les scripts en ligne.
const doc = new URLSearchParams(location.search).get("doc") === "mcp" ? "MCP" : "API";
document.getElementById("lien-" + doc.toLowerCase()).classList.add("actif");
document.getElementById("source").href = doc + ".md";
fetch(doc + ".md").then(r => r.text()).then(md => {
  document.getElementById("contenu").innerHTML = marked.parse(md);
  document.title = (doc === "MCP" ? "Serveur MCP" : "API publique") + " · Conseils ouverts";
});
