/* Game and team cards share the same crop-safe canvas and browser actions. */
const SportsRankCard = (() => {
  function drawText(ctx, text, x, y, {size, width, color = "#252a23", face = '"SportsRank Serif", Georgia, serif', align = "left"}) {
    ctx.fillStyle = color;
    ctx.textAlign = align;
    ctx.textBaseline = "middle";
    ctx.font = 'bold ' + size + 'px ' + face;
    while (size > 18 && ctx.measureText(text).width > width) {
      size -= 1;
      ctx.font = 'bold ' + size + 'px ' + face;
    }
    ctx.fillText(text, x, y, width);
  }

  function drawMark(ctx, image, x, y, size) {
    if (!image?.naturalWidth || !image.naturalHeight) return;
    const scale = Math.min(size / image.naturalWidth, size / image.naturalHeight);
    const w = image.naturalWidth * scale;
    const h = image.naturalHeight * scale;
    ctx.drawImage(image, x + (size - w) / 2, y + (size - h) / 2, w, h);
  }

  async function makeImage(render) {
    const canvas = document.createElement("canvas");
    canvas.width = 960;
    canvas.height = 540;
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#faf7ef";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    await document.fonts?.load('bold 64px "SportsRank Serif"').catch(() => {});
    await render(ctx);
    return new Promise((resolve, reject) => canvas.toBlob(blob => {
      if (blob) resolve(blob);
      else reject(new Error("Could not encode the card image"));
    }, "image/png"));
  }

  function setup({link, filename, render, root, copy, save, share, status, getCacheKey, getCopyUrl}) {
    const scope = root || null;
    save = save || (scope && scope.querySelector("[data-share-save]")) || document.querySelector("#save-card");
    share = share || (scope && scope.querySelector("[data-share-native]")) || document.querySelector("#share-card");
    status = status || (scope && scope.querySelector("[data-share-status]")) || document.querySelector("#share-status") || {textContent: ""};
    const resolveFilename = () => typeof filename === "function" ? filename() : filename;

    if (copy) {
      copy.addEventListener("click", async () => {
        const url = (typeof getCopyUrl === "function" ? getCopyUrl() : "")
          || copy.dataset?.copyUrl
          || link?.href
          || (typeof location !== "undefined" ? location.href : "");
        if (navigator.clipboard?.writeText && (typeof window === "undefined" || window.isSecureContext !== false)) {
          try {
            await navigator.clipboard.writeText(url);
            status.textContent = "Link copied.";
            return;
          } catch {
            // Fall through to link fallback below.
          }
        }
        if (link) {
          link.hidden = false;
          if (copy.replaceWith) copy.replaceWith(link);
          status.textContent = "Press and hold or right-click the link to copy it.";
          if (link.focus) link.focus();
        } else {
          status.textContent = "Copy the page URL from your browser address bar.";
        }
      });
    } else if (link && navigator.clipboard?.writeText && window.isSecureContext) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = "Copy link";
      link.replaceWith(btn);
      btn.addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText(link.href);
          status.textContent = "Link copied.";
        } catch {
          btn.replaceWith(link);
          status.textContent = "Press and hold or right-click the link to copy it.";
          link.focus();
        }
      });
    }
    if (!save || !HTMLCanvasElement.prototype.toBlob) return;

    function enable(button, action) {
      button.hidden = false;
      button.addEventListener("click", async () => {
        save.disabled = true;
        if (share) share.disabled = true;
        status.textContent = "Preparing image…";
        try {
          await action();
        } catch (error) {
          status.textContent = error.name === "AbortError" ? "" : button === share
            ? "Try Share image again, save the image or copy the link."
            : "Couldn’t save the image. Try again or copy the link.";
        } finally {
          save.disabled = false;
          if (share) share.disabled = false;
        }
      });
    }
    enable(save, async () => {
      const url = URL.createObjectURL(await makeImage(render));
      const download = document.createElement("a");
      download.href = url;
      download.download = resolveFilename();
      document.body.append(download);
      download.click();
      download.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
      status.textContent = "Image ready.";
    });
    if (share && navigator.share && navigator.canShare && typeof File !== "undefined") {
      const png = parts => new File(parts, resolveFilename(), {type: "image/png"});
      try {
        if (!navigator.canShare({files: [png(["png"])]})) return;
      } catch {
        return;
      }
      // Keep a prepared file so a retry can open the share sheet synchronously.
      let file;
      let cachedKey;
      enable(share, async () => {
        const key = typeof getCacheKey === "function" ? getCacheKey() : null;
        if (!file || (key !== null && key !== cachedKey)) {
          file = png([await makeImage(render)]);
          cachedKey = key;
        }
        if (!navigator.canShare({files: [file]})) {
          share.hidden = true;
          status.textContent = "Use Save image to share this file.";
          return;
        }
        await navigator.share({files: [file]});
        status.textContent = "";
      });
    }
  }

  return {setup, drawText, drawMark, makeImage};
})();

(() => {
  const link = document.querySelector("#game-link");
  if (!link) return;
  const {drawText, drawMark} = SportsRankCard;
  const sans = "Arial, sans-serif";
  const paper = "#faf7ef";
  // Leave the scoreboard inside a messaging client's narrower 3:2 crop.
  const left = 80, right = 880, contentWidth = right - left;

  function drawFinal(ctx, rows, nameX, impactLabel) {
    const scoreWidth = rows.some(row => row.querySelector(".score").textContent.length > 2) ? 130 : 92;
    const impactX = right - scoreWidth - 32;
    const nameWidth = (impactLabel ? impactX - 218 : impactX) - nameX;
    rows.forEach((row, i) => {
      const y = 159 + i * 128;
      drawText(ctx, row.querySelector(".school").textContent, nameX, y - 15,
        {size: 48, width: nameWidth});
      drawText(ctx, row.querySelector(".pregame").textContent, nameX, y + 30,
        {size: 25, width: nameWidth, color: "#565b50", face: sans});
      if (impactLabel) {
        const impact = row.querySelector(".impact").textContent;
        drawText(ctx, impactLabel.textContent, impactX, y - 20,
          {size: 22, width: 196, align: "right", color: "#565b50", face: sans});
        drawText(ctx, impact, impactX, y + 16, {size: 36, width: 196, align: "right", face: sans,
          color: impact.startsWith("-") ? "#823b27" : impact.startsWith("+") ? "#195348" : "#565b50"});
      }
      drawText(ctx, row.querySelector(".score").textContent, right, y,
        {size: 76, width: scoreWidth, align: "right"});
    });
  }

  function drawForecast(ctx, rows, rankX) {
    ctx.font = "bold 32px " + sans;
    const rankWidth = Math.max(...rows.map(row => ctx.measureText(row.querySelector(".rank").textContent).width));
    const nameX = rankWidth ? rankX + rankWidth + 12 : rankX;
    ctx.font = 'bold 40px "SportsRank Serif", Georgia, serif';
    const recordWidth = Math.min(236, Math.max(...rows.map(row => ctx.measureText(row.querySelector("td").textContent).width)));
    rows.forEach((row, i) => {
      const y = 159 + i * 128;
      drawText(ctx, row.querySelector(".rank").textContent, rankX, y,
        {size: 32, width: rankWidth || 1, color: "#565b50", face: sans});
      drawText(ctx, row.querySelector(".school").textContent, nameX, y,
        {size: 51, width: right - recordWidth - 20 - nameX});
      drawText(ctx, row.querySelector("td").textContent, right, y,
        {size: 40, width: recordWidth, align: "right"});
    });
  }

  async function render(ctx) {
    const rows = [...document.querySelectorAll(".game-line tbody tr")];
    const images = rows.map(row => row.querySelector("img"));
    await Promise.allSettled(images.filter(Boolean).map(image => image.decode()));
    drawText(ctx, "sportsrank.top", left, 55, {size: 35, width: 242, color: "#823b27"});
    const edition = document.querySelector(".edition");
    drawText(ctx, edition.dataset?.imageEdition || edition.textContent, right, 55,
      {size: 27, width: contentWidth - 264, align: "right", face: sans});
    ctx.fillStyle = "#252a23";
    ctx.fillRect(left, 94, contentWidth, 2);
    ctx.fillStyle = "#cfcbbb";
    ctx.fillRect(left, 223, contentWidth, 1);
    images.forEach((image, i) => drawMark(ctx, image, left, 123 + i * 128, 72));
    const textX = images.some(image => image?.naturalWidth) ? left + 86 : left;
    const outcome = document.querySelector(".outcome");
    if (outcome) drawFinal(ctx, rows, textX, document.querySelector(".impact-label"));
    else drawForecast(ctx, rows, textX);

    ctx.fillStyle = "#195348";
    ctx.fillRect(0, 352, 960, 188);
    const pick = document.querySelector(".pick strong");
    const prediction = pick.dataset.imagePick || pick.textContent;
    function metric(name) {
      const value = document.querySelector('meta[name="sportsrank:' + name + '"]')?.content;
      const grade = document.querySelector('meta[name="sportsrank:' + name + '-grade"]')?.content;
      return value ? name.toUpperCase() + " " + value + (grade ? " (" + grade + ")" : "") : "";
    }
    const bev = metric("bev");
    if (outcome) {
      const scores = [bev, metric("aev")].filter(Boolean);
      const width = scores.length ? contentWidth - 244 : contentWidth;
      const label = document.querySelector(".estimate-label").textContent;
      drawText(ctx, label, left, 388, {size: 25, width, color: paper, face: sans});
      drawText(ctx, prediction, left, 437, {size: 42, width, color: paper});
      scores.forEach((score, i) => drawText(ctx, score, right, 389 + i * 48,
        {size: 27, width: 218, align: "right", color: paper, face: sans}));
      drawText(ctx, outcome.textContent, left, 497, {size: 28, width: contentWidth, color: paper, face: sans});
    } else {
      const details = document.querySelector(".game-details").textContent;
      const width = bev ? contentWidth - 265 : contentWidth;
      drawText(ctx, prediction, left, 420, {size: 55, width: contentWidth, color: paper});
      drawText(ctx, details, left, 482, {size: 29, width, color: paper, face: sans});
      if (bev) drawText(ctx, bev, right, 482,
        {size: 32, width: 245, align: "right", color: paper, face: sans});
    }
  }
  const filename = location.pathname.split("/").pop().replace(/\.html$/, "") + ".png";
  SportsRankCard.setup({link, filename, render});
})();
