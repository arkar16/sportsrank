// The GET ballot owns validation, the share address and every displayed number.
(() => {
  "use strict";
  const form = document.getElementById("slate-form");
  const results = document.getElementById("slate-results");
  if (!form?.querySelector("select") || !results || !window.fetch || !window.AbortController || !history.pushState) return;

  let timer, pending, gesture, savedSearch = location.search;
  const submit = () => form.querySelector('button[type="submit"]');
  const status = () => form.querySelector('[role="status"]');
  submit().hidden = true;

  // Never detach a control between the press and the click that selects it.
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

  function ballot() {
    const url = new URL(form.action);
    for (const [name, value] of new FormData(form)) {
      if (value && value !== "open") url.searchParams.set(name, value);
    }
    return url;
  }

  function render(next, impact) {
    const focus = document.activeElement;
    const top = focus.getBoundingClientRect().top;
    const target = focus.id ? next.querySelector("#slate-reset") :
      [...next.elements].find(el => el.name === focus.name && (el.type !== "radio" || el.value === focus.value));
    for (const details of results.querySelectorAll("details[open]")) {
      const replacement = impact.querySelector("#" + details.id);
      if (replacement) replacement.open = true;
    }
    const restore = form.contains(focus) && target;
    form.replaceChildren(...next.childNodes);
    form.dataset.url = next.dataset.url;
    results.replaceChildren(...impact.childNodes);
    submit().hidden = true;
    if (typeof SportsRankFeatureCard !== "undefined") SportsRankFeatureCard.bindAll(results);
    if (restore) {
      target.focus({preventScroll: true});
      if (top >= 0 && top < innerHeight) scrollBy(0, target.getBoundingClientRect().top - top);
    }
  }

  function update(url, restoring = false) {
    clearTimeout(timer);
    pending?.abort();
    status().textContent = "Updating…";
    form.setAttribute("aria-busy", "true");
    if (url) refresh(url, restoring);
    else timer = setTimeout(() => refresh(ballot(), false), 90);
  }

  async function refresh(url, restoring) {
    const request = new AbortController();
    pending = request;
    try {
      const response = await fetch(url, {signal: request.signal});
      if (!response.ok) throw Error("Slate unavailable");
      const page = new DOMParser().parseFromString(await response.text(), "text/html");
      const next = page.getElementById("slate-form");
      const impact = page.getElementById("slate-results");
      if (!next?.querySelector('[role="status"]') || !next.dataset.url || !impact) throw Error("Missing slate");
      // A second press can begin while the previous click is settling.
      let press;
      do {
        press = gesture;
        await press;
      } while (press !== gesture);
      if (request.signal.aborted) return;
      const accepted = new URL(next.dataset.url, location.origin);
      render(next, impact);
      if (!restoring && accepted.search !== location.search) history.pushState(null, "", accepted);
      savedSearch = location.search;
    } catch {
      if (request.signal.aborted) return;
      status().textContent = "Update failed. Apply picks to retry.";
      submit().hidden = false;
    } finally {
      if (!request.signal.aborted) form.removeAttribute("aria-busy");
    }
  }

  form.addEventListener("change", event => {
    if (["date", "conf", "focus"].includes(event.target.name) && form.elements.page) form.elements.page.value = "1";
    update();
  });
  form.addEventListener("submit", event => {
    event.preventDefault();
    update(ballot());
  });
  form.addEventListener("click", event => {
    if (event.target.id !== "slate-reset" || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    for (const open of form.querySelectorAll('input[value="open"]')) open.checked = true;
    update(event.target.href);
  });
  window.addEventListener("popstate", () => {
    if (savedSearch !== location.search) {
      savedSearch = location.search;
      update(location.href, true);
    }
  });
})();
