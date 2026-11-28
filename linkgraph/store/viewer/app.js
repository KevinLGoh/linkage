// The panel half: inspector, controls and start-up. It shares one closure with graph.js, which comes first.
  // ---- inspector -----------------------------------------------------------------------------------------------------

  const statusBadge = (status) => el("span", { class: `badge s-${status}`, text: status });
  const nodeName = (id) => (scene.byId.get(id) || {}).label || id.split(":").slice(1).join(":");

  function guide() {
    const snap = snapshot();
    const cards = [
      ["01", "Move through time", "Drag the slider or press ← and →. Each cutoff shows only what filings had made public by then."],
      ["02", "Read the evidence", "Hover a company or a link. A link lists every quoted claim visible at the cutoff, with its filing."],
      ["03", "Pin and follow", "Click to pin, then step through the years to watch one relationship start, go stale or end."],
    ].map(([n, title, text]) => el("div", { class: "guide-card" }, el("span", { text: n }), el("div", {}, el("b", { text: title }), el("p", { text }))));
    return [el("div", { class: "note-heading" }, el("h1", { text: "Who supplied whom, and when it was known." }),
      el("p", { text: "Links between companies extracted from 10-K filings, each backed by a quoted passage." })),
    el("div", { class: "note-body" }, ...cards,
      el("p", { class: "provenance", text: `Colours are communities found by ${snap.communities_by} on customer and supplier links at each cutoff; `
        + "a colour follows the community most like it at the cutoff before. Filled rings mark the filers; plain dots are the counterparties they name. "
        + `Built ${day(DATA.generated_at)}.` }))];
  }

  function linkRow(edge, otherId) {
    return el("li", {}, el("button", { type: "button", onclick: () => { ui.pinned = { kind: "edge", data: edge }; ui.hover = null; render(); } },
      el("span", { class: "name", text: nodeName(otherId) }), statusBadge(edge.status),
      el("span", { class: "count", text: `${edge.evidence_count} claim${edge.evidence_count === 1 ? "" : "s"}` })));
  }

  function nodePanel(node) {
    const groups = [
      ["Customers", (e) => e.type === "supplies_to" && e.source === node.id, (e) => e.target],
      ["Suppliers", (e) => e.type === "supplies_to" && e.target === node.id, (e) => e.source],
      ["Subsidiaries", (e) => e.type === "owns" && e.source === node.id, (e) => e.target],
      ["Parents", (e) => e.type === "owns" && e.target === node.id, (e) => e.source],
      ["Competitors", (e) => e.type === "competes_with", (e) => (e.source === node.id ? e.target : e.source)],
      ["Partners", (e) => e.type === "partners_with", (e) => (e.source === node.id ? e.target : e.source)],
    ];
    const mine = scene.adjacency.get(node.id) || [];
    const sections = groups.map(([title, test, other]) => {
      const list = mine.filter(test).sort((x, y) => y.evidence_count - x.evidence_count || nodeName(other(x)).localeCompare(nodeName(other(y))));
      return list.length ? [el("h2", {}, title, el("small", { text: String(list.length) })), el("ul", { class: "link-list" }, list.map((e) => linkRow(e, other(e))))] : [];
    }).flat();
    return [el("div", { class: "note-heading" }, el("h1", { text: node.label }),
      el("p", { text: node.kind === "issuer" ? "A filer in the corpus: its links come from its own 10-K filings."
        : "A counterparty named in a filer's 10-K. Name nodes are not matched to identifiers, so spellings of one firm can stay apart." })),
    el("div", { class: "note-meta" },
      el("span", { class: "chip", text: node.community === null || node.community === undefined ? "No supply community" : `Community ${node.community}` }),
      el("span", { class: "chip quiet", text: `${node.degree} link${node.degree === 1 ? "" : "s"} shown` }),
      el("span", { class: "chip quiet", text: node.id })),
    el("div", { class: "note-body" }, sections.length ? sections : el("p", { text: "No link of the chosen types is shown." }))];
  }

  const CAVEATS = {
    stale: "Not confirmed by a filing in the 456 days before this cutoff, so it may have lapsed unreported.",
    ended: "Ended by a termination claim. Most ended links in this graph come from misread revenue-share sentences, so read the quote before trusting it.",
    conflicted: "A negation and a present-tense confirmation are both visible at this cutoff.",
  };

  function claimCard(id) {
    const claim = DATA.claims[String(id)];
    if (!claim) return el("div", { class: "claim", text: `Claim ${id} is not in this page.` });
    const doc = DATA.documents[claim.document_id] || {};
    const check = claim.source_check === 1 ? el("span", { class: "check-pass", text: "source check passed" })
      : claim.source_check === 0 ? el("span", { class: "check-fail", text: "source check failed" }) : el("span", { text: "source check not recorded" });
    const url = typeof doc.url === "string" && doc.url.startsWith("https://www.sec.gov/") ? doc.url : null;
    return el("div", { class: "claim" },
      el("div", { class: "claim-head" }, el("span", { class: `kind k-${claim.kind}`, text: claim.kind }),
        el("b", { text: doc.company || claim.raw_issuer || claim.document_id }),
        el("span", { text: `${doc.form || "filing"} · ${day(doc.published_at)}` }),
        claim.method && el("span", { text: `by ${claim.method}` }), claim.source_status && claim.source_status !== "current" && el("span", { text: claim.source_status })),
      el("blockquote", { text: claim.quote }),
      el("div", { class: "claim-foot" },
        claim.raw_counterparty && el("span", { text: `Named as “${claim.raw_counterparty}”` }),
        claim.exposure && el("span", { text: `Exposure: ${claim.exposure}` }), check,
        doc.accession && el("span", { text: doc.accession }),
        url && el("a", { href: url, target: "_blank", rel: "noopener noreferrer", text: "Open filing ↗" })));
  }

  function edgePanel(edge) {
    const directed = DIRECTED.has(edge.type);
    const claims = [...edge.claims].sort((x, y) => {
      const a = DATA.claims[String(x)], b = DATA.claims[String(y)];
      const da = (DATA.documents[a && a.document_id] || {}).published_at || "", db = (DATA.documents[b && b.document_id] || {}).published_at || "";
      return db.localeCompare(da) || x - y;
    });
    const facts = [["Status", statusBadge(edge.status)], ["Evidence", `${edge.evidence_count} positive claim${edge.evidence_count === 1 ? "" : "s"}`],
      ["Exposure", edge.exposure], ["Valid from", edge.valid_from], ["Valid to", edge.valid_to], ["Last confirmed", day(edge.last_confirmed_at)]]
      .filter(([, value]) => value);
    return [el("div", { class: "note-heading" },
      el("h1", {}, el("span", { text: nodeName(edge.source) }), el("span", { class: "arrow", text: directed ? "→" : "↔" }), el("span", { text: nodeName(edge.target) })),
      el("p", { text: edge.type === "supplies_to" ? `${nodeName(edge.source)} supplies ${nodeName(edge.target)}.`
        : edge.type === "owns" ? `${nodeName(edge.source)} owns ${nodeName(edge.target)}, by an Exhibit 21 list.`
        : `${TYPE_LABEL[edge.type] || edge.type}, as named in prose: this describes the industry, not the supply chain.` })),
    el("div", { class: "note-body" },
      CAVEATS[edge.status] && el("p", { class: "caveat", text: CAVEATS[edge.status] }),
      el("dl", { class: "facts" }, facts.map(([k, v]) => [el("dt", { text: k }), el("dd", {}, v)])),
      el("h2", {}, "Evidence", el("small", { text: `${claims.length} visible at ${day(snapshot().cutoff)}` })),
      claims.map(claimCard))];
  }

  function render() {
    const active = ui.hover || ui.pinned;
    const pinnedShown = Boolean(ui.pinned && keyOf(active) === keyOf(ui.pinned));
    $("eyebrow").textContent = !active ? "Graph guide" : active.kind === "node" ? (active.data.kind === "issuer" ? "Filer" : "Counterparty")
      : (TYPE_LABEL[active.data.type] || active.data.type);
    $("pin-state").hidden = !active;
    $("pin-state").textContent = pinnedShown ? "Pinned" : "Previewing";
    $("pin-state").classList.toggle("is-pinned", pinnedShown);
    $("unpin").hidden = !ui.pinned;
    $("inspector").classList.toggle("active", Boolean(active));
    const panel = $("panel");
    const key = `${keyOf(active)}@${version}`;
    if (panel.dataset.key !== key) {
      panel.replaceChildren(...(active ? (active.kind === "node" ? nodePanel(active.data) : edgePanel(active.data)) : guide()));
      panel.dataset.key = key;
    }
    dirty = true;
  }

  // ---- controls ------------------------------------------------------------------------------------------------------

  function renderStats() {
    const snap = snapshot();
    const shownClaims = scene.edges.reduce((sum, edge) => sum + edge.claims.length, 0);
    $("cutoff-label").textContent = day(snap.cutoff);
    $("cutoff-counts").textContent = `${scene.nodes.length} companies · ${scene.edges.length} links shown`;
    $("stats").replaceChildren(el("span", {}, el("b", { text: String(scene.nodes.length) }), " companies"),
      el("span", {}, el("b", { text: String(scene.edges.length) }), " links"), el("span", {}, el("b", { text: String(shownClaims) }), " claims"),
      el("span", { text: snap.communities_by.split(" ")[0] }));
    $("empty").hidden = scene.nodes.length > 0;
    const sizes = new Map();
    for (const node of scene.nodes) if (node.colour !== null && node.colour !== undefined) {
      const entry = sizes.get(node.colour) || { size: 0, lead: null };
      entry.size += 1;
      if (!entry.lead || node.degree > entry.lead.degree || (node.kind === "issuer" && entry.lead.kind !== "issuer")) entry.lead = node;
      sizes.set(node.colour, entry);
    }
    const top = [...sizes.entries()].sort((a, b) => b[1].size - a[1].size).slice(0, 6);
    $("legend").replaceChildren(
      el("div", { class: "legend-row" }, top.map(([colour, entry]) => el("span", {}, el("i", { class: "dot", style: `background:${PALETTE[colour % PALETTE.length]}` }),
        `${entry.lead.label} · ${entry.size}`))),
      el("div", { class: "legend-row" }, ["active", "stale", "ended", "conflicted"].map((s) =>
        el("span", { class: `s-${s}` }, el("i", { class: "stroke", style: s === "stale" ? "border-top-style:dashed" : "" }), s))));
  }

  function setIndex(index, refit) {
    ui.index = Math.max(0, Math.min(DATA.snapshots.length - 1, index));
    $("cutoff").value = String(ui.index);
    buildScene(); renderStats(); render();
    if (refit) requestAnimationFrame(() => fit(true));
  }

  function setupControls() {
    const slider = $("cutoff");
    slider.max = String(DATA.snapshots.length - 1);
    slider.addEventListener("input", () => setIndex(Number(slider.value), false));
    const ticks = $("ticks"), last = Math.max(1, DATA.snapshots.length - 1);
    const every = Math.ceil(DATA.snapshots.length / 9);
    DATA.snapshots.forEach((snap, i) => {
      if (i % every && i !== DATA.snapshots.length - 1) return;
      ticks.append(el("span", { style: `left:${(i / last) * 100}%`, text: snap.cutoff.slice(0, 4) }));
    });
    $("play").addEventListener("click", togglePlay);
    for (const type of DATA.types) {
      const swatch = type === "supplies_to" ? STATUS_STROKE.active : TYPE_STROKE[type];
      const button = el("button", { type: "button", class: "type-toggle", "aria-pressed": String(ui.types.has(type)) },
        el("i", { style: `color:${swatch};${type === "competes_with" || type === "partners_with" ? "border-top-style:dashed" : ""}` }), TYPE_LABEL[type] || type);
      button.addEventListener("click", () => {
        if (ui.types.has(type)) ui.types.delete(type); else ui.types.add(type);
        button.setAttribute("aria-pressed", String(ui.types.has(type)));
        buildScene(); renderStats(); render();
      });
      $("types").append(button);
    }
    $("status").addEventListener("change", (event) => {
      ui.statuses = event.target.value ? new Set(event.target.value.split(" ")) : null;
      buildScene(); renderStats(); render();
    });
    const search = $("search");
    search.addEventListener("input", () => {
      ui.query = search.value;
      const found = ui.query.trim() ? scene.nodes.filter(matches) : [];
      $("search-count").textContent = ui.query.trim() ? `${found.length}` : "";
      $("search-key").hidden = Boolean(ui.query);
      dirty = true;
    });
    search.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        const found = scene.nodes.filter(matches).sort((a, b) => (b.kind === "issuer") - (a.kind === "issuer") || b.degree - a.degree);
        if (found[0]) { ui.pinned = { kind: "node", data: found[0] }; centreOn(found[0]); render(); }
      }
      if (event.key === "Escape") { search.value = ""; search.dispatchEvent(new Event("input")); search.blur(); }
    });
    $("zoom-in").addEventListener("click", () => zoomBy(1.25));
    $("zoom-out").addEventListener("click", () => zoomBy(0.8));
    $("fit").addEventListener("click", () => fit(true));
    $("unpin").addEventListener("click", () => pin(null));
    window.addEventListener("keydown", (event) => {
      const typing = ["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement && document.activeElement.tagName);
      if (event.key === "/" && !typing) { event.preventDefault(); search.focus(); }
      else if (event.key === "Escape" && !typing) { ui.pinned = null; render(); }
      else if ((event.key === "ArrowLeft" || event.key === "ArrowRight") && !typing) setIndex(ui.index + (event.key === "ArrowLeft" ? -1 : 1), false);
    });
    new ResizeObserver(resize).observe(canvas.parentElement);
  }

  function togglePlay() {
    const button = $("play");
    if (ui.playing) { clearInterval(ui.playing); ui.playing = null; button.classList.remove("playing"); return; }
    if (ui.index >= DATA.snapshots.length - 1) setIndex(0, true);
    button.classList.add("playing");
    ui.playing = setInterval(() => {
      if (ui.index >= DATA.snapshots.length - 1) { togglePlay(); return; }
      setIndex(ui.index + 1, false);
    }, 1500);
  }

  document.title = DATA.title || document.title;
  $("brand-sub").textContent = `${DATA.snapshots.length} cutoffs · ${Object.keys(DATA.documents).length} filings`;
  setupControls();
  resize();
  if (DATA.snapshots.length) {
    setIndex(ui.index, false);
    // Let the layout settle before the first fit, so the camera frames the shape it will keep.
    for (let i = 0; i < 260; i += 1) simulate();
    heat = 200;
    fit(false);
  }
  requestAnimationFrame(frame);
