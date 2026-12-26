// Every edit asks the server for the same page a plain form would, so the server alone decides
// which picks still fit, what the odds are and which address shares the bracket.
(() => {
  "use strict";
  const live = document.getElementById("ceb-status");
  if (!live || !window.fetch || !window.AbortController || !history.pushState) return;

  const app = () => document.getElementById("ceb-app");
  let pending, timer, gesture, savedSearch = location.search;

  // Swapping the bracket between pointerdown and click loses the next tap. Wait
  // through pointerup and its click, which may itself supersede the response.
  document.addEventListener("pointerdown", event => {
    if (!app().contains(event.target)) return;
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

  function edited(control) {
    if (control.matches("select")) return !control.selectedOptions[0]?.defaultSelected;
    return control.type !== "text" || control.value !== control.defaultValue;
  }

  // The hidden lineup already names every slot, so send only the slots that changed.
  function address(form, submitter) {
    const data = new URLSearchParams();
    for (const control of form.elements) {
      if (!control.name || !control.value || control.matches("button")) continue;
      if (control.type === "radio" ? control.checked : form.id !== "ceb-form" || edited(control)) {
        data.append(control.name, control.value);
        if (control.type === "text") control.dataset.sent = control.value;
      }
    }
    if (submitter?.name) data.append(submitter.name, submitter.value);
    const url = new URL(form.action);
    url.search = data;
    return url;
  }

  function selector(element) {
    if (element.id) return "#" + CSS.escape(element.id);
    if (!element.name) return null;
    const value = element.matches("button, [type=radio]") ? `[value=${JSON.stringify(element.value)}]` : "";
    return `${element.localName}[name=${JSON.stringify(element.name)}]${value}`;
  }

  function prepare() {
    app().querySelector("#ceb-update").hidden = true;
    if (typeof SportsRankFeatureCard !== "undefined") SportsRankFeatureCard.bindAll(app());
  }

  function render(next) {
    // Read focus and the viewport at response time. The reader may have moved on.
    const old = app(), focus = old.contains(document.activeElement) ? document.activeElement : null;
    const game = focus?.closest(".bracket-game fieldset");
    const find = focus && selector(focus);
    const top = (focus || game)?.getBoundingClientRect().top;
    const visible = top > 0 && top < innerHeight;
    // Keep words typed since the request left. The answer already settles the ones it carried.
    const typed = focus?.matches("input[list]") && focus.value !== (focus.dataset.sent ?? focus.defaultValue) ? focus.value : null;
    const scrolled = old.querySelector(".table-scroll").scrollLeft;
    next.querySelector("#ceb-edit").open = old.querySelector("#ceb-edit").open;

    old.replaceWith(document.adoptNode(next));
    prepare();
    next.querySelector(".table-scroll").scrollLeft = scrolled;
    live.textContent = next.dataset.status;
    if (!focus) return;
    const same = (find && next.querySelector(find)) ||
      (game && next.querySelector(`#${game.id} :is(input:checked, input, a)`));
    if (!same) return;
    if (typed !== null) same.value = typed;
    same.focus({preventScroll: true});
    if (visible) scrollBy(0, same.getBoundingClientRect().top - top);
  }

  function update(url, {restoring = false, delay = 0} = {}) {
    clearTimeout(timer);
    pending?.abort();
    app().setAttribute("aria-busy", "true");
    app().querySelector(".ceb-error").hidden = true;
    // Coalesce a burst of picks. The form is read when the request leaves.
    if (delay) timer = setTimeout(() => refresh(url(), restoring), delay);
    else refresh(url(), restoring);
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
      const next = new DOMParser().parseFromString(html, "text/html").getElementById("ceb-app");
      if (!next?.querySelector("#ceb-form .bracket-grid") || !next.querySelector(".table-scroll")) throw Error("Missing bracket");
      const accepted = new URL(next.dataset.url, location.href);
      render(next);
      if (!restoring && accepted.search !== location.search) history.pushState(null, "", accepted);
      savedSearch = location.search;
    } catch {
      if (request.signal.aborted) return;
      const error = app().querySelector(".ceb-error");
      error.hidden = false;
      error.querySelector("button").onclick = () => update(() => url, {restoring});
      app().removeAttribute("aria-busy");
      live.textContent = "Odds are out of date.";
    }
  }

  document.addEventListener("change", event => {
    const form = event.target.form;
    if (form?.id === "ceb-form") update(() => address(app().querySelector("#ceb-form")), {delay: 90});
  });
  document.addEventListener("submit", event => {
    if (!app().contains(event.target)) return;
    event.preventDefault();
    const {target, submitter} = event;
    update(() => address(target, submitter));
  });
  document.addEventListener("click", event => {
    const link = event.target.closest("a[data-ceb-nav]");
    if (!link || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    update(() => link.href);
  });
  window.addEventListener("popstate", () => {
    if (savedSearch === location.search) return;
    savedSearch = location.search;
    update(() => location.href, {restoring: true});
  });
  prepare();
})();
