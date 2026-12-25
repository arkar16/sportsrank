/* Auto-bind every .share-card-bar[data-card-spec] to SportsRankCard for 960x540 PNG receipts. */
const SportsRankFeatureCard = (() => {
  const LEFT = 80;
  const RIGHT = 880;
  const CONTENT_WIDTH = RIGHT - LEFT;
  const SANS = "Arial, Helvetica, sans-serif";
  const SERIF = '"SportsRank Serif", Georgia, serif';
  const INK = "#252a23";
  const MUTED = "#565b50";
  const RULE = "#cfcbbb";
  const STRIPE = "#f1eee3";
  const PAPER = "#faf7ef";
  const PINE = "#195348";
  const RUST = "#823b27";
  const OCHRE = "#66551a";
  const SAFE_MARK_RE = /^(?:https?:\/\/|\/(?!\/))/i;

  const TONE_COLORS = {
    rise: PINE,
    true: PINE,
    fall: RUST,
    myth: RUST,
    mixed: OCHRE,
  };

  function cleanText(value) {
    return typeof value === "string" ? value.replace(/\s+/g, " ").trim() : "";
  }

  function displayPath(url, footer) {
    const text = cleanText(url).replace(/^https?:\/\/(?:www\.)?/i, "").replace(/\/$/, "");
    if (!text) return "";
    const normalizedFooter = cleanText(footer).replace(/^https?:\/\/(?:www\.)?/i, "").replace(/\/$/, "");
    return text.toLowerCase() === normalizedFooter.toLowerCase() ? "" : text;
  }

  function parseSpec(bar) {
    if (!bar) return null;
    const raw = (bar.dataset && bar.dataset.cardSpec)
      || (typeof bar.getAttribute === "function" && bar.getAttribute("data-card-spec"))
      || "";
    if (!raw) return null;
    try {
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === "object" ? parsed : null;
    } catch {
      return null;
    }
  }

  function wrapLines(ctx, text, maxWidth, fontSize, face, maxLines = 2) {
    const words = cleanText(text).split(" ").filter(Boolean);
    if (!words.length) return [];
    ctx.font = "bold " + fontSize + "px " + face;
    if (ctx.measureText(words.join(" ")).width <= maxWidth || maxLines <= 1) {
      return [words.join(" ")];
    }
    const lines = [];
    let current = words[0];
    for (let i = 1; i < words.length; i += 1) {
      const candidate = current + " " + words[i];
      if (ctx.measureText(candidate).width <= maxWidth) {
        current = candidate;
      } else if (lines.length < maxLines - 1) {
        lines.push(current);
        current = words[i];
      } else {
        current = candidate;
      }
    }
    lines.push(current);
    return lines;
  }

  async function loadMark(markPath) {
    const path = cleanText(markPath);
    if (!path || !SAFE_MARK_RE.test(path)) return null;
    if (typeof document !== "undefined" && typeof document.querySelectorAll === "function") {
      for (const img of document.querySelectorAll("img")) {
        const src = img.getAttribute ? img.getAttribute("src") : img.src;
        if (src === path && img.naturalWidth && img.naturalHeight) return img;
      }
    }
    if (typeof Image === "undefined") return null;
    return new Promise(resolve => {
      const img = new Image();
      if ("crossOrigin" in img) img.crossOrigin = "anonymous";
      const finish = ok => resolve(ok && img.naturalWidth && img.naturalHeight ? img : null);
      img.onload = () => {
        if (typeof img.decode === "function") {
          img.decode().then(() => finish(true), () => finish(true));
        } else {
          finish(true);
        }
      };
      img.onerror = () => finish(false);
      img.src = path;
    });
  }

  async function renderFeatureCard(ctx, spec) {
    const {drawText, drawMark} = SportsRankCard;
    const eyebrow = cleanText(spec.eyebrow);
    const title = cleanText(spec.title);
    const headline = cleanText(spec.headline) || title || "SportsRank";
    const subtitle = cleanText(spec.subtitle);
    const footer = cleanText(spec.footer) || "sportsrank.top";
    const rows = Array.isArray(spec.rows)
      ? spec.rows
          .map(r => (r && typeof r === "object"
            ? {label: cleanText(r.label), value: cleanText(r.value), tone: cleanText(r.tone).toLowerCase()}
            : null))
          .filter(r => r && (r.label || r.value))
          .slice(0, 4)
      : [];

    const markImage = await loadMark(spec.markPath);
    const hasMark = Boolean(markImage && markImage.naturalWidth && markImage.naturalHeight);

    // Top rust rule along the full bleed.
    ctx.fillStyle = RUST;
    ctx.fillRect(0, 0, 960, 8);

    // Header bar (eyebrow left, title right) safely inside y >= 19.
    const showTitleRight = Boolean(title && eyebrow && title.toLowerCase() !== eyebrow.toLowerCase());
    if (eyebrow) {
      drawText(ctx, eyebrow.toUpperCase(), LEFT, 46, {
        size: 21,
        width: showTitleRight ? 510 : CONTENT_WIDTH,
        color: RUST,
        face: SANS,
      });
    } else if (title) {
      drawText(ctx, title.toUpperCase(), LEFT, 46, {
        size: 21,
        width: CONTENT_WIDTH,
        color: RUST,
        face: SANS,
      });
    }
    if (showTitleRight) {
      drawText(ctx, title, RIGHT, 46, {
        size: 21,
        width: 270,
        align: "right",
        color: MUTED,
        face: SANS,
      });
    }

    // Double almanac hairline rule.
    ctx.fillStyle = INK;
    ctx.fillRect(LEFT, 72, CONTENT_WIDTH, 2);
    ctx.fillStyle = RULE;
    ctx.fillRect(LEFT, 77, CONTENT_WIDTH, 1);

    const hasRows = rows.length > 0;
    const markSize = hasRows ? 92 : 110;
    const markY = hasRows ? 96 : 164;
    if (hasMark) drawMark(ctx, markImage, LEFT, markY, markSize);
    const heroX = hasMark ? LEFT + markSize + 20 : LEFT;
    const heroWidth = RIGHT - heroX;

    // Fit headline on one large PT Serif line when possible; otherwise cleanly wrap onto two lines.
    const singleMax = hasRows ? 48 : 54;
    const singleMin = hasRows ? 34 : 38;
    ctx.font = "bold " + singleMin + "px " + SERIF;
    const fitsSingle = ctx.measureText(headline).width <= heroWidth;

    if (fitsSingle) {
      const headlineY = hasRows ? (subtitle ? 132 : 154) : (subtitle ? 208 : 244);
      drawText(ctx, headline, heroX, headlineY, {size: singleMax, width: heroWidth, color: INK, face: SERIF});
      if (subtitle) {
        drawText(ctx, subtitle, heroX, hasRows ? 186 : 276, {
          size: hasRows ? 23 : 27,
          width: heroWidth,
          color: MUTED,
          face: SANS,
        });
      }
    } else {
      const multiSize = hasRows ? 35 : 42;
      const lines = wrapLines(ctx, headline, heroWidth, multiSize, SERIF, 2);
      const lineStep = hasRows ? 44 : 52;
      const line1Y = hasRows ? (subtitle ? 116 : 132) : (subtitle ? 186 : 216);
      lines.forEach((line, idx) => {
        drawText(ctx, line, heroX, line1Y + idx * lineStep, {
          size: multiSize,
          width: heroWidth,
          color: INK,
          face: SERIF,
        });
      });
      if (subtitle) {
        const subY = line1Y + (lines.length - 1) * lineStep + (hasRows ? 44 : 58);
        drawText(ctx, subtitle, heroX, subY, {
          size: hasRows ? 21 : 25,
          width: heroWidth,
          color: MUTED,
          face: SANS,
        });
      }
    }

    if (hasRows) {
      ctx.fillStyle = RULE;
      ctx.fillRect(LEFT, 228, CONTENT_WIDTH, 1);

      const layoutByCount = {
        1: {top: 286, step: 64, labelSize: 24, valueSize: 30},
        2: {top: 258, step: 76, labelSize: 24, valueSize: 28},
        3: {top: 244, step: 62, labelSize: 23, valueSize: 27},
        4: {top: 238, step: 49, labelSize: 21, valueSize: 24},
      };
      const cfg = layoutByCount[rows.length] || layoutByCount[4];

      rows.forEach((row, i) => {
        const rowTop = cfg.top + i * cfg.step;
        const centerY = rowTop + cfg.step / 2;
        if (i % 2 === 1) {
          ctx.fillStyle = STRIPE;
          ctx.fillRect(LEFT, rowTop, CONTENT_WIDTH, cfg.step);
        }
        if (i < rows.length - 1) {
          ctx.fillStyle = RULE;
          ctx.fillRect(LEFT, rowTop + cfg.step - 1, CONTENT_WIDTH, 1);
        }
        drawText(ctx, row.label, LEFT + 14, centerY, {
          size: cfg.labelSize,
          width: 460,
          color: MUTED,
          face: SANS,
        });
        drawText(ctx, row.value, RIGHT - 14, centerY, {
          size: cfg.valueSize,
          width: 296,
          align: "right",
          color: TONE_COLORS[row.tone] || INK,
          face: SERIF,
        });
      });
    }

    // Pine footer band matching SportsRank spread & team share cards, crop-safe inside y <= 521.
    ctx.fillStyle = PINE;
    ctx.fillRect(0, 446, 960, 94);
    const shortUrl = displayPath(spec.url, footer);
    drawText(ctx, footer, LEFT, 490, {
      size: 30,
      width: shortUrl ? 310 : CONTENT_WIDTH,
      color: PAPER,
      face: SERIF,
    });
    if (shortUrl) {
      drawText(ctx, shortUrl, RIGHT, 490, {
        size: 21,
        width: 460,
        align: "right",
        color: "#e8e2d2",
        face: SANS,
      });
    }
  }

  function bind(bar) {
    if (!bar || (bar.dataset && bar.dataset.cardBound === "1")) return false;
    if (typeof SportsRankCard === "undefined" || typeof SportsRankCard.setup !== "function") return false;
    const initial = parseSpec(bar);
    if (!initial) return false;
    if (bar.dataset) bar.dataset.cardBound = "1";

    const currentSpec = () => parseSpec(bar) || initial;
    const link = bar.querySelector("[data-share-link]");
    const copy = bar.querySelector("[data-share-copy]");
    const save = bar.querySelector("[data-share-save]");
    const share = bar.querySelector("[data-share-native]");
    const status = bar.querySelector("[data-share-status]");

    SportsRankCard.setup({
      root: bar,
      link,
      copy,
      save,
      share,
      status,
      filename: () => {
        const spec = currentSpec();
        return cleanText(spec.filename) || ((cleanText(spec.id) || "sportsrank-card") + ".png");
      },
      getCopyUrl: () => cleanText(currentSpec().url),
      getCacheKey: () => (bar.dataset && bar.dataset.cardSpec)
        || (typeof bar.getAttribute === "function" && bar.getAttribute("data-card-spec"))
        || "",
      render: ctx => renderFeatureCard(ctx, currentSpec()),
    });
    return true;
  }

  function bindAll(scope) {
    const root = scope || (typeof document !== "undefined" ? document : null);
    if (!root || typeof root.querySelectorAll !== "function") return 0;
    let count = 0;
    for (const bar of root.querySelectorAll(".share-card-bar[data-card-spec]")) {
      if (bind(bar)) count += 1;
    }
    return count;
  }

  if (typeof document !== "undefined") bindAll(document);
  return {bind, bindAll, renderFeatureCard, wrapLines};
})();
