"use strict";
(() => {
  const byId = (id) => document.getElementById(id);

  const form = byId("form");
  const input = byId("url");
  const button = byId("submit");
  const status = byId("status");
  const statusText = byId("status-text");
  const errorBox = byId("error");
  const errorMessage = errorBox.querySelector(".message");
  const errorHint = errorBox.querySelector(".hint");
  const result = byId("result");
  const title = byId("title");
  const meta = byId("meta");
  const noRecipe = byId("no-recipe");
  const recipeBlock = byId("recipe");
  const ingredients = byId("ingredients");
  const instructions = byId("instructions");
  const showEvidence = byId("show-evidence");
  const warnings = byId("warnings");
  const warningList = byId("warning-list");
  const stats = byId("stats");
  const footer = byId("footer");

  const LABELS = {
    validation: "Requête invalide",
    fetch: "Impossible de récupérer la page",
    model: "Le modèle n'a pas pu lire la page",
    timeout: "L'extraction a dépassé le délai du serveur",
    busy: "Le serveur traite déjà d'autres pages",
    internal: "Erreur interne du serveur",
  };

  const idleLabel = button.textContent;

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function setLoading(loading) {
    button.disabled = loading;
    button.textContent = loading ? "Extraction…" : idleLabel;
    status.hidden = !loading;
    if (loading) {
      statusText.textContent = "Extraction en cours…";
      errorBox.hidden = true;
      result.hidden = true;
    }
  }

  function showError(error, httpStatus) {
    let message;
    let hint = null;
    if (error && typeof error.message === "string") {
      message = `${LABELS[error.code] || "Erreur"} : ${error.message}`;
      if (typeof error.hint === "string") hint = error.hint;
    } else if (httpStatus === 0) {
      message = "Le serveur est injoignable.";
    } else {
      message = `Le serveur a répondu HTTP ${httpStatus} sans détail.`;
    }
    errorMessage.textContent = message;
    errorHint.textContent = hint || "";
    errorHint.hidden = hint === null;
    errorBox.hidden = false;
  }

  function plural(count, singular, pluralForm) {
    return `${count} ${count === 1 ? singular : pluralForm}`;
  }

  function appendLines(list, lines, emptyText) {
    list.replaceChildren();
    if (lines.length === 0) {
      list.append(element("li", "empty", emptyText));
      return;
    }
    for (const line of lines) {
      const item = element("li", "", line.text);
      if (line.evidence) item.append(element("small", "evidence", line.evidence));
      list.append(item);
    }
  }

  function summary(s) {
    const parts = [plural(s.blocks || 0, "bloc lu", "blocs lus")];
    const ids = s.recipe_block_ids || [];
    if (ids.length) parts.push(`recette dans ${plural(ids.length, "bloc", "blocs")}`);
    parts.push(plural(s.kept_items || 0, "ligne gardée", "lignes gardées"));
    if (s.repaired_items) parts.push(plural(s.repaired_items, "réparée", "réparées"));
    if (s.dropped_items) parts.push(plural(s.dropped_items, "abandonnée", "abandonnées"));
    return parts.join(" · ");
  }

  function renderSource(url) {
    meta.replaceChildren();
    meta.append("Source : ");
    if (/^https?:\/\//i.test(url)) {
      const link = element("a", "", url);
      link.href = url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      meta.append(link);
    } else {
      meta.append(url);
    }
  }

  function render(report) {
    const recipe = report.recipe;
    result.hidden = false;
    title.textContent = recipe ? recipe.title || "Recette" : "Pas de recette";
    renderSource(String(report.url || ""));
    noRecipe.hidden = recipe !== null;
    recipeBlock.hidden = recipe === null;
    if (recipe) {
      if (recipe.servings) meta.append(` · Pour ${recipe.servings}`);
      appendLines(ingredients, recipe.ingredients || [], "Aucun trouvé.");
      appendLines(instructions, recipe.instructions || [], "Aucune trouvée.");
    } else {
      noRecipe.textContent = "Aucune recette n'a pu être extraite de cette page.";
    }
    const list = report.warnings || [];
    warningList.replaceChildren(...list.map((warning) => element("li", "", warning)));
    warnings.hidden = list.length === 0;
    stats.textContent = summary(report.stats || {});
  }

  footer.textContent = `blog2recipe · ${window.location.origin}`;
  footer.hidden = false;

  showEvidence.addEventListener("change", () => {
    result.classList.toggle("with-evidence", showEvidence.checked);
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const url = input.value.trim();
    if (!url) return;
    setLoading(true);
    try {
      const response = await fetch("/api/extract", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url }),
      });
      const data = await response.json().catch(() => null);
      if (!response.ok) {
        showError(data && data.error ? data.error : null, response.status);
      } else if (data && typeof data === "object") {
        render(data);
      } else {
        showError(null, response.status);
      }
    } catch {
      showError(null, 0);
    } finally {
      setLoading(false);
    }
  });
})();
