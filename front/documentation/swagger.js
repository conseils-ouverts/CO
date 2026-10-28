// Lance Swagger UI sur le schéma indiqué par la page (api/swagger.py) ; dans un fichier à part :
// la politique de sécurité du site refuse les scripts en ligne.
const cible = document.getElementById("swagger-ui");
SwaggerUIBundle({ url: cible.dataset.openapi, domNode: cible, deepLinking: true });
