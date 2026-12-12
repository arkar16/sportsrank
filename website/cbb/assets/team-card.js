/* Draw an active basketball team's snapshot from facts this page already shows. */
(() => {
  const link = document.querySelector("#team-link");
  if (!link || typeof SportsRankCard === "undefined") return;
  const card = SportsRankCard;

  const text = element => (element ? element.textContent.replace(/\s+/g, " ").trim() : "");
  const known = value => value && value !== "—" ? value : "";
  const meta = name => {
    const tag = document.querySelector('meta[name="sportsrank:' + name + '"]');
    return tag ? tag.content.trim() : "";
  };

  // Map each label to its value: outlook rows as dt/dd, the resume table by column heading.
  function outlook() {
    const facts = {};
    for (const row of document.querySelectorAll(".team-outlook dl > div")) {
      facts[text(row.querySelector("dt"))] = known(text(row.querySelector("dd")));
    }
    return facts;
  }
  function resume() {
    const heads = [...document.querySelectorAll(".team-sheet-table thead th")].map(text);
    const cells = [...document.querySelectorAll(".team-sheet-table tbody td")].map(text);
    return Object.fromEntries(heads.map((head, i) => [head, known(cells[i])]));
  }

  const filename = link.href.replace(/[?#].*$/, "").split("/").filter(Boolean).slice(-2).join("-") + ".png";

  card.setup({link, filename, render: async ctx => {
    const title = document.querySelector("h1 .team-title");
    const image = title && title.querySelector("img");
    if (image && image.decode) await image.decode().catch(() => {});
    const hasMark = Boolean(image && image.naturalWidth && image.naturalHeight);
    const fact = selector => known(text(document.querySelector(selector)));
    const stats = [
      ["CORS rank", fact(".season-snapshot .trend-rank > strong")],
      ["CORS rating", fact(".season-snapshot .trend-rating > strong")],
      ["Record", fact(".season-snapshot .season-stats > div:last-child > strong")],
    ].filter(([, value]) => value);
    const projected = fact("#projected-season-record strong");
    const field = outlook();
    const sheet = resume();

    // Keep everything inside a messaging client's 3:2 crop and a link preview's 1.91:1 crop.
    const left = 80;
    const right = 960 - left;
    const width = right - left;
    const ink = "#252a23";
    const muted = "#565b50";
    const paper = "#faf7ef";
    const sans = "Arial, sans-serif";
    card.drawText(ctx, "sportsrank.top", left, 55, {size: 35, width: 242, color: "#823b27"});
    card.drawText(ctx, ["MBB", meta("as-of")].filter(Boolean).join(" · "), right, 55,
      {size: 27, width: width - 264, align: "right", face: sans});
    ctx.fillStyle = ink;
    ctx.fillRect(left, 94, width, 2);

    const markSize = 104;
    card.drawMark(ctx, hasMark ? image : null, left, 112, markSize);
    const nameX = hasMark ? left + markSize + 22 : left;
    const school = (title && title.dataset.program) || text(document.querySelector("h1"));
    card.drawText(ctx, school, nameX, 146, {size: 56, width: right - nameX});
    card.drawText(ctx, [meta("season"), meta("conference")].filter(Boolean).join(" · "), nameX, 200,
      {size: 28, width: right - nameX, color: muted, face: sans});
    ctx.fillStyle = "#cfcbbb";
    ctx.fillRect(left, 232, width, 1);

    const column = width / 3;
    stats.forEach(([label, value], i) => {
      const x = left + i * column;
      card.drawText(ctx, label, x, 264, {size: 22, width: column - 20, color: muted, face: sans});
      card.drawText(ctx, value, x, 314, {size: 54, width: column - 20});
    });

    ctx.fillStyle = "#195348";
    ctx.fillRect(0, 362, 960, 178);
    const status = field["Projected NCAA field"];
    const seed = field.Seed;
    const lines = [
      status && "NCAA projection · " + status + (seed ? " · Seed " + seed : ""),
      projected && "Projected " + projected,
    ].filter(Boolean);
    const details = [sheet.WAB && "WAB " + sheet.WAB, sheet.Q1 && "Q1 " + sheet.Q1].filter(Boolean);
    const headline = lines.shift() || details.shift() || "Men’s college basketball";
    card.drawText(ctx, headline, left, 420, {size: 46, width, color: paper});
    const detail = [...lines, ...details].join(" · ");
    if (detail) card.drawText(ctx, detail, left, 484, {size: 29, width, color: paper, face: sans});
  }});
})();
