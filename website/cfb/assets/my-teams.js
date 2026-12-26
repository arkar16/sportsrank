// Keep followed schools in this browser. The server renders every card, and public pages work without this file.
(() => {
  "use strict";
  const KEY = "sr-my-teams";
  const LIMIT = 12;
  const ENTRY = /^(?:cfb|cbb):[a-z0-9-]{1,80}$/;
  const SPORTS = {cfb: "football", cbb: "basketball"};

  const home = document.getElementById("my-teams-home");
  const page = document.getElementById("my-teams-page");
  const buttons = document.querySelectorAll("button[data-follow-team]");

  const pack = teams => JSON.stringify({v: 1, teams});

  // Accept a bare list, {sport, slug} objects, stray spaces, capitals and repeats.
  function clean(list) {
    const teams = new Set();
    for (const item of Array.isArray(list) ? list : []) {
      const text = typeof item === "string" ? item : item ? `${item.sport}:${item.slug}` : "";
      const team = text.toLowerCase().replace(/\s+/g, "");
      if (ENTRY.test(team)) teams.add(team);
    }
    return [...teams].slice(0, LIMIT);
  }

  function write(teams) {
    try {
      if (teams.length) localStorage.setItem(KEY, pack(teams));
      else localStorage.removeItem(KEY);
      return true;
    } catch {
      return false;
    }
  }

  function read() {
    let raw = null, saved;
    try {
      raw = localStorage.getItem(KEY);
    } catch { /* Storage is blocked. */ }
    if (raw === null) return [];
    try {
      saved = JSON.parse(raw);
    } catch { /* The value is damaged, so start over. */ }
    const teams = clean(Array.isArray(saved) ? saved : saved?.teams);
    if (raw !== pack(teams)) write(teams);
    return teams;
  }

  function canSave() {
    try {
      localStorage.setItem(KEY + "-test", "1");
      localStorage.removeItem(KEY + "-test");
      return true;
    } catch {
      return false;
    }
  }

  const FULL = `You can follow up to ${LIMIT} schools. Remove one to add another.`;
  const BLOCKED = "This browser isn’t saving data for SportsRank, so your teams didn’t change.";

  // Return the reason a list could not be saved, or "" once it is.
  function follow(added) {
    const teams = [...new Set([...read(), ...added])];
    if (teams.length > LIMIT) return FULL;
    return write(teams) ? "" : BLOCKED;
  }
  const unfollow = team => write(read().filter(other => other !== team)) ? "" : BLOCKED;

  // Team pages
  function paintButtons() {
    const teams = read();
    for (const button of buttons) {
      const {followTeam, followSport, followName} = button.dataset;
      const following = teams.includes(followTeam);
      button.textContent = following ? "Following" : "Follow";
      button.setAttribute("aria-pressed", following);
      button.setAttribute("aria-label", `${button.textContent} ${followName} ${SPORTS[followSport]}`);
    }
  }

  function startButton(button) {
    const note = document.createElement("span");
    note.className = "follow-team-note";
    note.setAttribute("role", "status");
    button.after(note);
    button.hidden = false;
    button.addEventListener("click", () => {
      const team = button.dataset.followTeam;
      const following = read().includes(team);
      const problem = following ? unfollow(team) : follow([team]);
      paintButtons();
      const link = document.createElement("a");
      link.href = "/my-teams";
      link.textContent = "My Teams";
      note.replaceChildren(...(problem ? [problem + " ", link] : [following ? "Removed from " : "Added to ", link, "."]));
    });
  }

  // Cards on the front page and /my-teams
  const saved = page?.dataset.list === "saved";
  const list = home || (saved ? document.getElementById("my-teams-list") : null);
  const empty = document.getElementById("my-teams-empty");
  const status = document.getElementById("my-teams-status");
  const say = text => { if (status) status.textContent = text; };
  let request;

  function show(cards) {
    list.replaceChildren(...cards);
    if (home) home.hidden = !cards.length;
    if (empty) empty.hidden = cards.length > 0;
  }

  async function loadCards() {
    request?.abort();
    request = undefined;
    const teams = read();
    if (!teams.length) return show([]);
    const current = request = new AbortController();
    if (empty) empty.hidden = true;
    try {
      const response = await fetch(`/my-teams/panel?teams=${teams.join(",")}`, {cache: "no-store", signal: current.signal});
      if (!response.ok) throw Error("My Teams unavailable");
      const markup = new DOMParser().parseFromString(await response.text(), "text/html");
      if (current.signal.aborted) return;
      const panel = markup.querySelector(".my-teams-panel");
      if (!panel) throw Error("My Teams unavailable");
      // The server answers with today's slugs. Keep the saved list if it recognized none of them.
      const canonical = clean(panel.dataset.canonicalTeams.split(","));
      if (canonical.length && pack(canonical) !== pack(teams) && pack(read()) === pack(teams)) write(canonical);
      const grid = panel.querySelector(".my-teams-grid");
      show(!grid ? [] : home ? [panel] : [grid]);
    } catch {
      // Leave the public front page alone, and keep any cards already on screen.
      if (!current.signal.aborted) say("Your teams didn’t load. Reload the page to try again.");
    } finally {
      if (request === current) request = undefined;
    }
  }

  function removeCard(button) {
    const problem = unfollow(button.dataset.unfollow);
    if (problem) return say(problem);
    const card = button.closest(".my-team");
    const next = (card.nextElementSibling || card.previousElementSibling)?.querySelector("[data-unfollow]");
    card.remove();
    say(`${button.getAttribute("aria-label").replace("Unfollow", "Removed")}.`);
    if (!next) show([]);
    (next || document.getElementById("my-teams-heading") || document.querySelector('main a[href="/my-teams"]'))?.focus();
    // An answer still on its way was for the longer list.
    if (request) loadCards();
  }

  document.addEventListener("click", event => {
    const button = event.target.closest?.("[data-unfollow]");
    if (!button) return;
    // A list in the address reloads without the school. Forget it here too.
    if (button.type === "submit") unfollow(button.dataset.unfollow);
    else removeCard(button);
  });

  function startPage() {
    const form = page.querySelector(".my-teams-picker");
    if (!canSave()) {
      page.querySelector("[data-storage-unavailable]").hidden = false;
      return;
    }
    form?.addEventListener("submit", event => {
      const chosen = [...form.querySelectorAll("select")].filter(select => select.value);
      const problem = follow(chosen.map(select => `${select.name}:${select.value}`));
      if (!saved) return;
      event.preventDefault();
      if (!chosen.length) return say("Choose a school first.");
      if (problem) return say(problem);
      const names = chosen.map(select => `${select.selectedOptions[0].text} ${SPORTS[select.name]}`);
      say(`Following ${names.join(" and ")}.`);
      for (const select of chosen) select.value = "";
      loadCards();
    });

    const save = document.getElementById("my-teams-save");
    const listed = clean(page.dataset.teams.split(","));
    const teams = read();
    save.hidden = saved || listed.every(team => teams.includes(team));
    save.querySelector("button").addEventListener("click", () => {
      const problem = follow(listed);
      if (problem) say(problem);
      else location.assign("/my-teams");
    });
  }

  function sync() {
    paintButtons();
    if (list) loadCards();
  }

  if (page) startPage();
  if (buttons.length && canSave()) buttons.forEach(startButton);
  sync();
  // Another tab changed the list, or the browser brought back an old copy of this page.
  window.addEventListener("storage", event => {
    if (event.key === KEY || event.key === null) sync();
  });
  window.addEventListener("pageshow", event => {
    if (event.persisted) sync();
  });
})();
