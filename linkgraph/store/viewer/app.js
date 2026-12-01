// The panel half: inspector, controls and start-up. It shares one closure with graph.js, which comes first.
  // ---- inspector -----------------------------------------------------------------------------------------------------

  const statusBadge = (status) => el("span", { class: `badge s-${status}`, text: status });
  const nodeName = (id) => (scene.byId.get(id) || {}).label || id.split(":").slice(1).join(":");

  function guide() {
    const snap = snapshot();
    const cards = [
      ["01", "Choose the years", "Pick Single year or Year range, then drag the handle, type years into the label, or press ← and →. "
        + "Only links with a claim filed in those years show, as knowable at the end of them."],
      ["02", "Read the evidence", "Hover a company or a link. A link lists every quoted claim visible at the cutoff, with its filing."],
      ["03", "Pin and follow", "Click to pin, then step through the years to watch one relationship start, go stale or end."],
    ].map(([n, title, text]) => el("div", { class: "guide-card" }, el("span", { text: n }), el("div", {}, el("b", { text: title }), el("p", { text }))));
    return [el("div", { class: "note-heading" }, el("h1", { text: "Who supplied whom, and when it was known." }),
      el("p", { text: "Links between companies extracted from 10-K filings, each backed by a quoted passage." })),
    el("div", { class: "note-body" }, ...cards,
      el("p", { class: "provenance", text: `Colours are communities found by ${snap.communities_by} on the active and stale customer and supplier `
        + "links at each cutoff, each pair counted once; counterparties named by one filer only join the community of the company that names them. "
        + "A colour follows the community most like it at the cutoff before. Communities are named after their filers' commonest SEC industry, "
        + "which describes them but never decides them. Filled rings mark the filers; plain dots are the counterparties they name. "
        + `Built ${day(DATA.generated_at)}.` }))];
  }

  function linkRow(edge, otherId) {
    const count = ui.from === null ? `${edge.evidence_count} claim${edge.evidence_count === 1 ? "" : "s"}` : `${edge.range.length} in range`;
    return el("li", {}, el("button", { type: "button", onclick: () => { ui.pinned = { kind: "edge", data: edge }; ui.hover = null; render(); } },
      el("span", { class: "name", text: nodeName(otherId) }), statusBadge(edge.status), el("span", { class: "count", text: count })));
  }

  // Every community value comes from the snapshot; the page only looks them up by colour and names their members.
  const swatch = (colour) => el("i", { class: "dot", style: `background:${PALETTE[colour % PALETTE.length]}` });
  const groupOf = (snap, colour) => (snap.communities || []).find((group) => group.colour === colour);
  const labelIn = (snap, id) => (snap.nodes.find((node) => node.id === id) || {}).label || id.split(":").slice(1).join(":");
  // The lead member comes first: in a one-industry corpus the commonest industry rarely tells communities apart.
  const groupTitle = (snap, group) => [labelIn(snap, group.central[0]), group.industries.length ? group.industries[0][0] : null]
    .filter(Boolean).join(" · ");

  function communitySection(node) {
    const snap = snapshot();
    const group = node.colour === null || node.colour === undefined ? null : groupOf(snap, node.colour);
    if (!group) return [];
    const before = ui.index > 0 ? DATA.snapshots[ui.index - 1] : null;
    const earlier = (colour) => { const old = before && groupOf(before, colour); return old ? groupTitle(before, old) : "an earlier community"; };
    const industries = group.industries.length
      ? `${group.industries.map(([name, n]) => `${name} (${n})`).join(", ")}: the SEC industries of the ${group.with_industry} of its ${group.size} `
        + "members that have one. SEC gives each filer's present industry, not the one it had at this cutoff."
      : "None of its members has an SEC industry on file.";
    const linkItem = (id) => {
      const edge = scene.edgeById.get(id), row = edge || snap.edges.find((e) => e.id === id);
      const text = `${labelIn(snap, row.source)} → ${labelIn(snap, row.target)}`;
      return el("li", {}, edge ? el("button", { type: "button", onclick: () => { ui.pinned = { kind: "edge", data: edge }; ui.hover = null; render(); } },
        el("span", { class: "name", text }), statusBadge(edge.status)) : el("span", { class: "name", text }));
    };
    const lineage = group.from.map(([colour, n]) => el("li", {}, swatch(colour), `${n} from ${earlier(colour)}`));
    if (group.new) lineage.push(el("li", { text: `${group.new} in no community then` }));
    const split = group.split_with.map(([colour, n]) => el("li", {}, swatch(colour), `${n} now in ${groupTitle(snap, groupOf(snap, colour))}`));
    return [el("h2", {}, "Supply community", el("small", { text: `${group.size} members` })),
      el("p", { text: industries }),
      el("p", { text: `Most connected inside it: ${group.central.map((id) => labelIn(snap, id)).join(", ")}.` }),
      group.links.length ? el("ul", { class: "link-list" }, group.links.map(linkItem)) : null,
      before ? [el("h2", {}, "At the cutoff before", el("small", { text: day(before.cutoff) })), el("ul", { class: "lineage" }, lineage)] : null,
      split.length ? [el("p", { text: "Members of the community it drew most from are now also in:" }), el("ul", { class: "lineage" }, split)] : null];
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
      el("span", { class: "chip", text: groupOf(snapshot(), node.colour) ? groupTitle(snapshot(), groupOf(snapshot(), node.colour)) : "No present supply link" }),
      el("span", { class: "chip quiet", text: `${node.degree} link${node.degree === 1 ? "" : "s"} shown` }),
      el("span", { class: "chip quiet", text: node.id })),
    el("div", { class: "note-body" }, sections.length ? sections : el("p", { text: "No link of the chosen types is shown." }), communitySection(node))];
  }

  const CAVEATS = {
    stale: `Not confirmed by a filing in the ${DATA.stale_after_days} days before this cutoff, so it may have lapsed unreported.`,
    ended: "Ended by a termination claim; read its quote before trusting it.",
    conflicted: "A negation and a present-tense confirmation are both visible at this cutoff.",
  };

  function claimCard(id) {
    const claim = DATA.claims[String(id)];
    if (!claim) return el("div", { class: "claim", text: `Claim ${id} is not in this page.` });
    const doc = DATA.documents[claim.document_id] || {};
    const check = claim.source_check === 1 ? el("span", { class: "check-pass", text: "source check passed" })
      : claim.source_check === 0 ? el("span", { class: "check-fail", text: "source check failed" }) : el("span", { text: "source check not recorded" });
    // The claim's own document (the 10-K, or the EX-21 for a subsidiary row), opened at its quote by a text fragment the
    // build checked against the saved copy. Only sec.gov addresses are linked, and the directive is already encoded.
    const file = (doc.files || [])[claim.file] || { url: doc.url, type: doc.form };
    const base = typeof file.url === "string" && file.url.startsWith("https://www.sec.gov/") ? file.url.split("#")[0] : null;
    const href = base && claim.fragment && /^text=[A-Za-z0-9%._~,-]+$/.test(claim.fragment) ? `${base}#:~:${claim.fragment}` : base;
    const label = !base ? null : !claim.fragment ? "Open filing on sec.gov ↗"
      : claim.located ? "Open passage on sec.gov ↗" : "Open on sec.gov ↗ (passage unchecked)";
    const title = !claim.fragment ? "This claim quotes no text on the page, so the link opens the document at its top."
      : claim.located ? "Opens the filing with this quote highlighted, in browsers that support text fragments."
      : "The quote was not found in the saved copy, so the browser may open the document at its top.";
    return el("div", { class: "claim" },
      el("div", { class: "claim-head" }, el("span", { class: `kind k-${claim.kind}`, text: claim.kind }),
        el("b", { text: doc.company || claim.raw_issuer || claim.document_id }),
        el("span", { text: `${file.type || doc.form || "filing"} · ${day(doc.published_at)}` }),
        claim.method && el("span", { text: `by ${claim.method}` }), claim.source_status && claim.source_status !== "current" && el("span", { text: claim.source_status })),
      el("blockquote", { text: claim.quote }),
      el("div", { class: "claim-foot" },
        claim.raw_counterparty && el("span", { text: `Named as “${claim.raw_counterparty}”` }),
        claim.exposure && el("span", { text: `Exposure: ${claim.exposure}` }), check,
        doc.accession && el("span", { text: doc.accession }),
        href && el("a", { href, title, target: "_blank", rel: "noopener noreferrer", class: claim.fragment && !claim.located ? "unchecked" : null, text: label })));
  }

  function edgePanel(edge) {
    const directed = DIRECTED.has(edge.type);
    const newestFirst = (ids) => [...ids].sort((x, y) => (CLAIM_TIME.get(y) || 0) - (CLAIM_TIME.get(x) || 0) || x - y);
    const claims = newestFirst(edge.range);
    const shown = new Set(edge.range);
    const earlier = newestFirst(edge.claims.filter((id) => !shown.has(id)));
    const ranged = ui.from !== null;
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
      ranged && el("p", { class: "provenance", text: `Status and counts are as knowable at ${day(snapshot().cutoff)}, from every filing to then.` }),
      el("h2", {}, "Evidence", el("small", { text: ranged ? `${claims.length} filed in ${rangeLabel()}` : `${claims.length} visible at ${day(snapshot().cutoff)}` })),
      claims.map(claimCard),
      earlier.length > 0 && el("details", { class: "earlier" },
        el("summary", { text: `${earlier.length} earlier claim${earlier.length === 1 ? "" : "s"}, filed before the range` }),
        earlier.map(claimCard)))];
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
    const ranged = ui.from !== null;
    const shownClaims = scene.edges.reduce((sum, edge) => sum + edge.range.length, 0);
    $("cutoff-eyebrow").textContent = ranged ? "Filed in" : "Knowable at";
    showYears();
    $("cutoff-counts").textContent = `${scene.nodes.length} companies · ${scene.edges.length} links shown`
      + (ranged ? ` · as knowable at ${day(snap.cutoff)}` : "");
    $("empty-text").textContent = ranged ? "No link of the chosen types and statuses has a claim filed in these years."
      : "No link of the chosen types and statuses was public by this cutoff.";
    // A point's fill runs from the first cutoff to it; a range's covers its filing years, from the first to the last.
    const last = Math.max(1, Number($("cutoff").max));
    const from = ranged ? ui.from / last : 0, to = (ranged ? ui.index - 1 : ui.index) / last;
    $("slider-fill").style.left = `calc(var(--thumb) / 2 + (100% - var(--thumb)) * ${from})`;
    $("slider-fill").style.width = `calc((100% - var(--thumb)) * ${to - from})`;
    $("stats").replaceChildren(el("span", {}, el("b", { text: String(scene.nodes.length) }), " companies"),
      el("span", {}, el("b", { text: String(scene.edges.length) }), " links"), el("span", {}, el("b", { text: String(shownClaims) }), " claims"),
      el("span", { text: snap.communities_by.split(" ")[0] }));
    $("empty").hidden = scene.nodes.length > 0;
    const shownColours = new Set(scene.nodes.map((node) => node.colour));
    const top = (snap.communities || []).filter((group) => shownColours.has(group.colour)).slice(0, 6);
    $("legend").replaceChildren(
      el("div", { class: "legend-row" }, top.map((group) => el("span", {}, swatch(group.colour), `${groupTitle(snap, group)} · ${group.size}`))),
      el("div", { class: "legend-row" }, ["active", "stale", "ended", "conflicted"].map((s) =>
        el("span", { class: `s-${s}` }, el("i", { class: "stroke", style: s === "stale" ? "border-top-style:dashed" : "" }), s))));
  }

  const lastIndex = () => DATA.snapshots.length - 1;
  const clamp = (value, low, high) => Math.max(low, Math.min(high, value));

  /**
   * Moves the view. A point is the cutoff `index`. A range is the filing years from `from` to `index - 1`, both included:
   * filing year i runs from cutoff i to cutoff i + 1, so a range of one year has `index === from + 1`.
   */
  function setView(index, from, refit) {
    if (from === null) ui.index = clamp(index, 0, lastIndex());
    else {
      ui.from = clamp(from, 0, lastIndex() - 1);
      ui.index = clamp(index, ui.from + 1, lastIndex());
    }
    const ranged = ui.from !== null;
    $("cutoff").value = String(ranged ? ui.index - 1 : ui.index);
    $("cutoff-from").value = String(ranged ? ui.from : 0);
    // Handles on one year overlap; the start's goes on top there, except at the first year, where only the end can move.
    $("cutoff-from").classList.toggle("on-top", ranged && ui.index - 1 === ui.from && ui.from > 0);
    buildScene(); renderStats(); render(); playLabel();
    if (refit) requestAnimationFrame(() => fit(true));
  }
  const setIndex = (index, refit) => setView(index, ui.from, refit);

  /** Steps the view: a point moves by one cutoff, a range slides with its width kept, until it meets an end. */
  function step(by) {
    if (ui.from === null) { setIndex(ui.index + by, false); return; }
    const shift = clamp(by, -ui.from, lastIndex() - ui.index);
    if (shift) setView(ui.index + shift, ui.from + shift, false);
  }

  /** The slider runs over filing years, one fewer than the cutoffs, since the last cutoff opens no year. */
  function renderTicks(ranged) {
    const max = ranged ? lastIndex() - 1 : lastIndex();
    $("cutoff").max = $("cutoff-from").max = String(max);
    const every = Math.ceil((max + 1) / 9);
    $("ticks").replaceChildren(...DATA.snapshots.slice(0, max + 1).map((snap, i) =>
      (i % every && i !== max) ? null : el("span", { style: `left:${(i / Math.max(1, max)) * 100}%`, text: snap.cutoff.slice(0, 4) }))
      .filter(Boolean));
  }

  // Typed years map to filing years only when every cutoff is 1 January, as the default cutoffs are.
  const YEARLY = DATA.snapshots.every((snap) => isNewYear(snap.cutoff));
  const yearIndex = new Map(DATA.snapshots.slice(0, -1).map((snap, i) => [Number(snap.cutoff.slice(0, 4)), i]));
  const firstYear = () => Number(DATA.snapshots[0].cutoff.slice(0, 4));
  const lastYear = () => Number(DATA.snapshots[lastIndex() - 1].cutoff.slice(0, 4));

  const yearBoxes = () => [$("years-from"), $("years-to")];
  const typing = () => yearBoxes().includes(document.activeElement);

  /** What each box shows: the first and last filing year, or, off yearly cutoffs, the dates the years run between. */
  function yearTexts() {
    if (ui.from === null) return ["", day(snapshot().cutoff)];
    if (!YEARLY) return [day(DATA.snapshots[ui.from].cutoff), day(snapshot().cutoff)];
    return [DATA.snapshots[ui.from].cutoff.slice(0, 4), DATA.snapshots[ui.index - 1].cutoff.slice(0, 4)];
  }

  const fitBox = (box) => { box.style.width = `${Math.max(4, box.value.length) + 0.6}ch`; };

  /** The boxes show the selected years, unless someone is typing in them or `force` says to overwrite. */
  function showYears(force = false) {
    if (typing() && !force) return;
    yearTexts().forEach((text, i) => { yearBoxes()[i].value = text; fitBox(yearBoxes()[i]); });
  }

  /** Reads the boxes into filing years, or says why it cannot. Single year reads only the second box. */
  function readYears() {
    const [fromText, toText] = yearBoxes().map((box) => box.value.trim());
    const texts = ui.single ? [toText, toText] : [fromText, toText];
    if (!texts.every((text) => /^\d{4}$/.test(text))) return { error: "Type a four-digit year in each box, such as 2024." };
    let [first, last] = texts.map(Number);
    if (first > last) [first, last] = [last, first];
    if (!yearIndex.has(first) || !yearIndex.has(last))
      return { error: `Filings run from ${firstYear()} to ${lastYear()}; type years in that span.` };
    return { first: yearIndex.get(first), last: yearIndex.get(last) };
  }

  function setYearsError(message) {
    $("years-error").textContent = message || "";
    $("years-error").hidden = !message;
    for (const box of yearBoxes()) box.setAttribute("aria-invalid", String(Boolean(message)));
  }

  /**
   * Single year shows one filing year with one handle; Year range, two handles. Going to Single year keeps the range's
   * last year and remembers the range, which going back restores.
   */
  function setSingle(single) {
    if (single === ui.single || ui.from === null) return;
    stopPlay();
    ui.single = single;
    $("mode-single").setAttribute("aria-pressed", String(single));
    $("mode-range").setAttribute("aria-pressed", String(!single));
    $("cutoff-from").hidden = single;
    $("cutoff").setAttribute("aria-label", single ? "Filing year" : "Last filing year");
    // Single year keeps one box; the first box and the dash between them go with the start handle.
    $("years-from").hidden = $("years-dash").hidden = single;
    $("years-to").setAttribute("aria-label", single ? "Filing year" : "Last filing year");
    $("cutoff-eyebrow").htmlFor = single ? "years-to" : "years-from";
    if (single) {
      ui.lastRange = { index: ui.index, from: ui.from };
      setView(ui.index, ui.index - 1, false);
    } else if (ui.lastRange) setView(ui.lastRange.index, ui.lastRange.from, false);
  }

  function applyYears() {
    const read = readYears();
    if (read.error) { setYearsError(read.error); return false; }
    setYearsError("");
    stopPlay();
    setView(read.last + 1, read.first, false);
    showYears(true);
    return true;
  }

  function setupControls() {
    const slider = $("cutoff"), fromSlider = $("cutoff-from");
    // In a range a handle dragged past the other pushes it along, so the two can meet on one year and never jam.
    slider.addEventListener("input", () => {
      stopPlay();
      const value = Number(slider.value);
      if (ui.from === null) setIndex(value, false);
      else setView(value + 1, ui.single ? value : Math.min(ui.from, value), false);
    });
    fromSlider.addEventListener("input", () => {
      stopPlay();
      const value = Number(fromSlider.value);
      setView(Math.max(ui.index, value + 1), value, false);
    });
    // Only the thumbs take the pointer, so a press on the bare track moves a handle there: in a range, the one on that
    // side of the selected years, or the nearer one inside them.
    $("slider").addEventListener("pointerdown", (event) => {
      if (event.target !== event.currentTarget && event.target !== $("slider-fill")) return;
      stopPlay();
      const box = event.currentTarget.getBoundingClientRect(), inset = 8;
      const at = Math.round(clamp((event.clientX - box.left - inset) / Math.max(1, box.width - 2 * inset), 0, 1) * Number(slider.max));
      if (ui.from === null) { setIndex(at, false); return; }
      if (ui.single) { setView(at + 1, at, false); return; }
      const first = ui.from, lastYear = ui.index - 1;
      if (at < first || (at <= lastYear && at - first < lastYear - at)) setView(ui.index, at, false);
      else setView(at + 1, ui.from, false);
    });
    renderTicks(ui.from !== null);
    $("cutoff-from").hidden = ui.from === null;
    $("mode-single").addEventListener("click", () => setSingle(true));
    $("mode-range").addEventListener("click", () => setSingle(false));
    $("mode-single").disabled = $("mode-range").disabled = ui.from === null;
    setYearsError("");
    const group = $("years");
    if (ui.from === null || !YEARLY) {
      // One cutoff opens no year, and cutoffs off 1 January have no year to type; the handles still work.
      for (const box of yearBoxes()) box.disabled = true;
      group.title = ui.from === null ? "There is only one cutoff, so there are no years to choose." : "Drag the handles: these cutoffs are not yearly.";
    }
    for (const box of yearBoxes()) {
      box.addEventListener("keydown", (event) => {
        if (event.key === "Enter") { if (applyYears()) box.blur(); }
        else if (event.key === "Escape") { setYearsError(""); showYears(true); box.blur(); }
      });
      // A box holds four digits and nothing else, so the dash between the boxes is the only separator.
      box.addEventListener("input", () => {
        // A pasted range such as 2015–2019 fills both boxes in Year range; elsewhere only its first year is kept.
        const pasted = box.value.match(/(\d{4})\D+(\d{4})/);
        if (pasted && !ui.single) {
          [$("years-from").value, $("years-to").value] = [pasted[1], pasted[2]];
          setYearsError(""); yearBoxes().forEach(fitBox);
          return;
        }
        const digits = box.value.replace(/\D/g, "").slice(0, 4);
        if (digits !== box.value) box.value = digits;
        setYearsError(""); fitBox(box);
      });
      box.addEventListener("focus", () => box.select());
    }
    // Leaving both boxes applies changed years that read well; otherwise the selection stays and the boxes show it.
    group.addEventListener("focusout", (event) => {
      if (yearBoxes().includes(event.relatedTarget)) return;
      const changed = yearBoxes().some((box, i) => box.value !== yearTexts()[i]);
      if (changed && !readYears().error) applyYears(); else setYearsError("");
      showYears(true);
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
      else if ((event.key === "ArrowLeft" || event.key === "ArrowRight") && !typing) { stopPlay(); step(event.key === "ArrowLeft" ? -1 : 1); }
    });
    new ResizeObserver(resize).observe(canvas.parentElement);
  }

  /** Stops play. A paused replay remembers where it was going, so the button resumes it; any other move forgets it. */
  function stopPlay(pause = false) {
    if (!pause) ui.replay = null;
    if (!ui.playing) return;
    clearInterval(ui.playing);
    ui.playing = null;
    $("play").classList.remove("playing");
    playLabel();
  }

  /** What play does now: replay a range's filings, slide a single year, or step through the cutoffs. */
  function playLabel() {
    const paused = ui.replay && !ui.playing;
    const text = ui.playing ? "Pause" : paused ? `Resume the filings of ${ui.replayLabel}` : ui.from === null ? "Play through the cutoffs"
      : ui.index - 1 > ui.from ? `Play the filings of ${rangeLabel()} a year at a time` : "Play the years one at a time";
    $("play").setAttribute("aria-label", text);
    $("play").title = text;
  }

  function togglePlay() {
    if (ui.playing) { stopPlay(ui.replay !== null); return; }
    $("play").classList.add("playing");
    if (ui.replay || (ui.from !== null && ui.index - 1 > ui.from)) {
      // A range of years replays its filings as they came: its first year alone, then each next year added, until it
      // stops on the whole range it started from. A paused replay carries on from where it stopped.
      if (!ui.replay) {
        ui.replay = { first: ui.from, end: ui.index };
        ui.replayLabel = rangeLabel();
        setView(ui.from + 1, ui.from, false);
      }
      const { first, end } = ui.replay;
      ui.playing = setInterval(() => {
        setView(ui.index + 1, first, false);
        if (ui.index >= end) stopPlay();
      }, 1500);
      playLabel();
      return;
    }
    // A point steps through the cutoffs and a single year slides forward, each from the start again once at the end.
    if (ui.index >= lastIndex()) {
      if (ui.from === null) setIndex(0, true); else setView(1, 0, true);
    }
    ui.playing = setInterval(() => {
      step(1);
      if (ui.index >= lastIndex()) stopPlay();
    }, 1500);
    playLabel();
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
