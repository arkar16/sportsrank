/* Shared by Poll Mixer and Rewrite History. The first season is already in the page's data script. */
(function () {
  "use strict";

  var D = window.RH_DATA;
  if (!D) return;
  var prefix = document.getElementById("pm-app") ? "pm" : "rh";
  var select = document.getElementById(prefix + "-season");
  var note = document.getElementById(prefix + "-season-note");
  var status = document.createElement("p");
  status.setAttribute("role", "status");

  function failure(box, message, retry) {
    box.className = prefix + "-warning";
    box.textContent = message + " ";
    var button = document.createElement("button");
    button.type = "button";
    button.className = prefix + "-btn";
    button.textContent = "Retry";
    button.addEventListener("click", retry);
    box.appendChild(button);
  }

  // Restore the game's six fields and the flip's three fields to their original row order.
  function unpack(columns) {
    var rows = [];
    for (var i = 0; i < columns[0].length; i++) {
      for (var j = 0; j < columns.length; j++) rows.push(columns[j][i]);
    }
    return rows;
  }

  // The same season can be requested by the picker and a replay of later seasons.
  var pending = {}, failed = {};
  D.load = function (si) {
    var entry = D.seasons[si];
    if (!entry.hash) return Promise.resolve();
    if (!pending[si]) {
      var path = "/cfb/assets/replay/" + entry.y + "-" + entry.hash + ".js";
      var digest = entry.hash.replace(/-/g, "+").replace(/_/g, "/") + "=";
      // A failed integrity check can leave bad bytes in the HTTP cache. Bypass it on retry.
      pending[si] = fetch(path, {integrity: "sha256-" + digest, cache: failed[si] ? "reload" : "default"})
        .then(function (response) {
          if (!response.ok) throw Error("Season unavailable");
          return response.json();
        })
        .then(function (rows) {
          var raw = rows[0];
          if (!raw || raw.y !== entry.y || !raw.seed) throw Error("Invalid season");
          raw.g = unpack(raw.g);
          raw.f = unpack(raw.f);
          D.seasons[si] = raw;
        })
        .catch(function (error) { failed[si] = true; throw error; })
        .finally(function () { delete pending[si]; });
    }
    return pending[si];
  };

  var request = 0;
  D.choose = function choose(si, shown, ready) {
    var token = ++request;
    status.remove();
    if (!D.seasons[si].hash) { ready(si); return; }
    select.value = String(si);
    var year = D.seasons[si].y;
    status.className = prefix + "-note";
    status.textContent = "Loading " + year + "…";
    note.before(status);
    D.load(si).then(function () {
      if (request !== token) return;
      status.remove();
      ready(si);
    }, function () {
      if (request !== token) return;
      select.value = String(shown);
      failure(status, "Could not load " + year + ". Still showing " + D.seasons[shown].y + ".", function () {
        choose(si, shown, ready);
      });
    });
  };
  D.failure = failure;
})();
