// Keep the server-rendered GET ballot authoritative, including which picks still fit.
(() => {
  "use strict";
  const form = document.getElementById("bracket-form");
  if (!form || !window.fetch || !window.AbortController || !history.pushState) return;

  const results = document.getElementById("bracket-results");
  const status = form.querySelector('[role="status"]');
  const retry = form.querySelector("button[type=button]");
  const reset = document.getElementById("bracket-reset");
  const submit = form.querySelector("button[type=submit]");
  let pending, timer, gesture, savedSearch = location.search;

  // Swapping the grid between pointerdown and click loses the next tap. Wait
  // through pointerup and its click, which may itself supersede the response.
  form.addEventListener("pointerdown", () => {
    gesture = new Promise(resolve => {
      function release() {
        window.removeEventListener("pointerup", release, true);
        window.removeEventListener("pointercancel", release, true);
        window.removeEventListener("blur", release);
        setTimeout(resolve, 0);
      }
      window.addEventListener("pointerup", release, true);
      window.addEventListener("pointercancel", release, true);
      window.addEventListener("blur", release);
    });
  });

  function ballot(source) {
    const url = new URL(source.action);
    url.hash = "";
    url.search = new URLSearchParams(new FormData(source));
    return url;
  }

  function render(page, next) {
    // Read the viewport at response time. The reader may already be in another round.
    const focus = document.activeElement;
    const game = focus.closest(".bracket-game fieldset");
    const alignControl = focus.matches("input") && focus.value !== "";
    const anchor = (alignControl ? focus : game)?.getBoundingClientRect();
    const left = results.querySelector(".table-scroll").scrollLeft;
    const offsets = new Map();
    for (const list of form.querySelectorAll("details[open]")) {
      const replacement = page.getElementById(list.closest("fieldset").id)?.querySelector("details");
      if (replacement) {
        replacement.open = true;
        offsets.set(replacement, list.scrollTop);
      }
    }

    results.replaceChildren(...page.getElementById("bracket-results").childNodes);
    results.querySelector(".table-scroll").scrollLeft = left;
    const grids = next.querySelectorAll(".bracket-grid");
    form.querySelectorAll(".bracket-grid").forEach((grid, i) => grid.replaceWith(grids[i]));
    for (const [list, offset] of offsets) list.scrollTop = offset;
    status.textContent = next.querySelector('[role="status"]').textContent;

    if (game) {
      const updated = document.getElementById(game.id);
      if (!updated) return;
      const same = [...updated.querySelectorAll("input")].find(input => input.value === focus.value);
      (same || updated.querySelector("summary, input"))?.focus({preventScroll: true});
      const target = alignControl && same ? same : updated;
      if (anchor.bottom > 0 && anchor.top < innerHeight) scrollBy(0, target.getBoundingClientRect().top - anchor.top);
    }
  }

  function update(url, restoring = false) {
    clearTimeout(timer);
    pending?.abort();
    status.textContent = "Updating odds…";
    retry.hidden = true;
    form.setAttribute("aria-busy", "true");
    // Coalesce a burst of picks, but give immediate feedback on every change.
    if (url) refresh(url, restoring);
    else timer = setTimeout(() => refresh(ballot(form), false), 90);
  }

  async function refresh(url, restoring) {
    const request = new AbortController();
    pending = request;
    try {
      const response = await fetch(url, {signal: request.signal});
      if (!response.ok) throw Error("Bracket unavailable");
      const html = await response.text();
      await gesture;
      if (request.signal.aborted) return;
      const page = new DOMParser().parseFromString(html, "text/html");
      const next = page.getElementById("bracket-form");
      if (!next || next.elements.year.value !== form.elements.year.value ||
          !page.querySelector("#bracket-results .table-scroll #advancement") || !next.querySelector('[role="status"]') ||
          next.querySelectorAll(".bracket-grid").length !== form.querySelectorAll(".bracket-grid").length) {
        throw Error("Missing bracket");
      }

      // Invalidated later picks must disappear from both the form and its share link.
      const accepted = next.querySelector("input:checked") ? ballot(next) : new URL(reset.href);
      render(page, next);
      if (!restoring && accepted.search !== location.search) history.pushState(null, "", accepted);
      savedSearch = location.search;
    } catch {
      if (request.signal.aborted) return;
      status.textContent = "Odds out of date";
      retry.hidden = false;
      retry.onclick = () => update(url, restoring);
    } finally {
      if (!request.signal.aborted) form.removeAttribute("aria-busy");
    }
  }

  submit.hidden = true;
  form.addEventListener("change", event => {
    if (event.target.type === "radio") update();
  });
  form.addEventListener("submit", event => {
    event.preventDefault();
    update(ballot(form));
  });
  reset.addEventListener("click", event => {
    if (event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    for (const pick of form.querySelectorAll("input:checked")) pick.checked = false;
    update(reset.href);
  });
  window.addEventListener("popstate", () => {
    if (savedSearch !== location.search) {
      savedSearch = location.search;
      update(location.href, true);
    }
  });
})();
