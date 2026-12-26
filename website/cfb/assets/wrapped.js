// Link the schools followed in this browser to their Season Wrapped pages, on /wrapped only.
// The list is read here and goes nowhere: no request, no change to the saved value, and one school per link.
(() => {
  "use strict";
  const KEY = "sr-my-teams";
  const LIMIT = 12;
  const NOUNS = {cfb: "football", cbb: "basketball"};
  const strip = document.getElementById("wrapped-my-teams");
  const list = strip?.querySelector("ul");
  if (!list) return;

  // The page already lists every school with its newest season, so a followed school never needs a lookup.
  const schools = new Map();
  for (const source of document.querySelectorAll("datalist[data-wrapped-sport]")) {
    const {wrappedSport: sport, activeYear} = source.dataset;
    for (const option of source.querySelectorAll("option")) {
      const {slug, year} = option.dataset;
      schools.set(`${sport}:${slug}`, {sport, slug, year, name: option.value, active: year === activeYear});
    }
  }

  // My Teams saves {v, teams}. Older lists were bare arrays or comma-separated text.
  function read() {
    let saved;
    try {
      saved = localStorage.getItem(KEY);
    } catch {
      return [];
    }
    if (typeof saved !== "string") return [];
    try {
      saved = JSON.parse(saved);
    } catch { /* Plain text, or a damaged value that matches no school below. */ }
    const items = typeof saved === "string" ? saved.split(",") : Array.isArray(saved) ? saved : saved?.teams;
    const teams = new Set();
    for (const item of Array.isArray(items) ? items : []) {
      const text = typeof item === "string" ? item : item ? `${item.sport}:${item.slug}` : "";
      const school = schools.get(text.toLowerCase().replace(/\s+/g, ""));
      if (school) teams.add(school);
    }
    return [...teams].slice(0, LIMIT);
  }

  function card({sport, slug, year, name, active}) {
    const item = document.createElement("li");
    const link = document.createElement("a");
    const season = document.createElement("span");
    link.href = `/${sport}/wrapped/${slug}/${year}`;
    season.textContent = `${sport === "cbb" ? `${year - 1}–${String(year).slice(-2)}` : year} season${active ? " so far" : ""}`;
    link.append(`${name} ${NOUNS[sport]}`, season);
    item.append(link);
    return item;
  }

  function show() {
    const cards = read().map(card);
    list.replaceChildren(...cards);
    strip.hidden = !cards.length;
  }

  show();
  // Another tab changed the list, or the browser brought back an old copy of this page.
  window.addEventListener("storage", event => {
    if (event.key === KEY || event.key === null) show();
  });
  window.addEventListener("pageshow", event => {
    if (event.persisted) show();
  });
})();
