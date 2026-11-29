---
status: accepted
---

# Publish complete static HTML with progressive enhancement

[ADR-0033](0033-serve-dynamic-html-from-sqlite.md) moved HTML generation to
request time. The complete initial response and enhancement boundary remain.

Every public SportsRank page will contain its core content in generated HTML and CSS so it remains useful without client-side execution. JavaScript may add focused enhancements such as sorting or search, but it will not own core rendering or turn the site into a single-page application; this favors durability, speed, accessibility, and inspectable output over framework-driven presentation.
