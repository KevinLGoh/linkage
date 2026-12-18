import { useCallback, useEffect, useLayoutEffect, useRef, useState, type FocusEvent, type KeyboardEvent, type PointerEvent } from "react";
import { flushSync } from "react-dom";
import { clamp, day } from "../data";
import { timelineLabelIndices } from "../timeline";
import type { Snapshot } from "../types";
import { usePanel } from "../panels";
import { useViewer, type Viewer } from "../viewer";
import { Button } from "./ui/button";

const savedTimelineState = () => {
  try {
    const stored = localStorage.getItem("linkage:timeline-collapsed-v3");
    if (stored !== null) return stored === "1";
  } catch { /* File URLs may deny storage. */ }
  return false;
};

function TimelineTicks({ snapshots, last }: { snapshots: Snapshot[]; last: number }) {
  const ruler = useRef<HTMLDivElement>(null), measure = useRef<HTMLSpanElement>(null);
  const [size, setSize] = useState({ width: 0, labelWidth: 0 });
  useLayoutEffect(() => {
    const axis = ruler.current!, probe = measure.current!;
    const readSize = () => ({ width: axis.getBoundingClientRect().width, labelWidth: probe.getBoundingClientRect().width });
    let previous = readSize();
    setSize(previous);
    const observer = new ResizeObserver(() => {
      const next = readSize();
      if (next.width === previous.width && next.labelWidth === previous.labelWidth) return;
      previous = next;
      // ResizeObserver runs before paint, so a narrower ruler never shows the previous set of labels.
      flushSync(() => setSize(next));
    });
    observer.observe(axis);
    observer.observe(probe);
    return () => observer.disconnect();
  }, []);

  const years = snapshots.slice(0, last + 1).map((snap) => snap.cutoff.slice(0, 4));
  const first = Number(years[0]);
  const consecutive = years.every((year, i) => Number(year) === first + i);
  const labels = new Set(timelineLabelIndices(last, size.width, size.labelWidth, consecutive ? first : 0));
  return <div className="ticks" id="ticks" ref={ruler} aria-hidden="true">
    <span className="tick-measure" ref={measure}>0000</span>
    {years.map((year, i) => <span className="tick" key={i} style={{ left: `${i / Math.max(1, last) * 100}%` }}>
      {labels.has(i) && <span className="tick-label">{year}</span>}
    </span>)}
  </div>;
}

/**
 * The play button, the year boxes and the slider. The year boxes are uncontrolled: they show the selected years unless
 * someone is typing in them, so a move made while typing never overwrites what was typed.
 */
export function Timeline({ viewer, collapseOnOpen = false }: { viewer: Viewer; collapseOnOpen?: boolean }) {
  const { ui, data } = useViewer(viewer);
  const fromBox = useRef<HTMLInputElement>(null), toBox = useRef<HTMLInputElement>(null), fill = useRef<HTMLDivElement>(null);
  const drag = useRef<number | null>(null);
  const [error, setError] = useState("");
  const [{ collapsed, docked }, setShape] = usePanel(viewer, "timeline.shape",
    () => ({ collapsed: collapseOnOpen || savedTimelineState(), docked: collapseOnOpen }));
  const ranged = ui.from !== null;
  const hasStart = ranged && !ui.single;
  // The slider runs over filing years, one fewer than the cutoffs, since the last cutoff opens no year.
  const max = ranged ? viewer.lastIndex() - 1 : viewer.lastIndex();

  const boxes = () => [fromBox.current!, toBox.current!];
  const typed = () => boxes().map((box) => box.value.trim()) as [string, string];
  const showYears = useCallback((force = false) => {
    const all = [fromBox.current!, toBox.current!];
    if (all.includes(document.activeElement as HTMLInputElement) && !force) return;
    viewer.yearTexts().forEach((text, i) => { all[i].value = text; });
  }, [viewer]);
  useEffect(() => { showYears(); });
  // Opening the details collapses the timeline once, after which it can be opened beside them.
  useEffect(() => {
    if (collapseOnOpen !== docked) setShape({ collapsed: collapseOnOpen || collapsed, docked: collapseOnOpen }, false);
  }, [collapseOnOpen, docked, collapsed, setShape]);
  useEffect(() => {
    const finish = (event: globalThis.PointerEvent) => {
      if (event.pointerId !== drag.current) return;
      drag.current = null;
      viewer.finishPeriodDrag();
    };
    window.addEventListener("pointerup", finish);
    window.addEventListener("pointercancel", finish);
    return () => {
      window.removeEventListener("pointerup", finish);
      window.removeEventListener("pointercancel", finish);
    };
  }, [viewer]);
  useEffect(() => {
    try { localStorage.setItem("linkage:timeline-collapsed-v3", collapsed ? "1" : "0"); } catch { /* File URLs may deny storage. */ }
  }, [collapsed]);

  const applyYears = () => {
    const problem = viewer.applyYears(...typed());
    setError(problem || "");
    if (!problem) showYears(true);
    return !problem;
  };

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    const box = event.currentTarget;
    if (event.key === "Enter") { if (applyYears()) box.blur(); }
    else if (event.key === "Escape") { setError(""); showYears(true); box.blur(); }
  };
  // A box holds four digits and nothing else, so the dash between the boxes is the only separator.
  const onInput = (box: HTMLInputElement) => {
    // A pasted range such as 2015–2019 fills both boxes in Year range; elsewhere only its first year is kept.
    const pasted = box.value.match(/(\d{4})\D+(\d{4})/);
    if (pasted && !ui.single) {
      [fromBox.current!.value, toBox.current!.value] = [pasted[1], pasted[2]];
      setError("");
      return;
    }
    const digits = box.value.replace(/\D/g, "").slice(0, 4);
    if (digits !== box.value) box.value = digits;
    setError("");
  };
  // Leaving both boxes applies changed years that read well; otherwise the selection stays and the boxes show it.
  const onBlur = (event: FocusEvent<HTMLSpanElement>) => {
    if (boxes().includes(event.relatedTarget as HTMLInputElement)) return;
    const texts = viewer.yearTexts();
    const changed = boxes().some((box, i) => box.value !== texts[i]);
    if (changed && !("error" in viewer.readYears(...typed()))) applyYears(); else setError("");
    showYears(true);
  };

  // In a range a handle dragged past the other pushes it along, so the two can meet on one year and never jam.
  const onEnd = (value: number) => {
    viewer.stopPlay();
    if (ui.from === null) viewer.setIndex(value, false);
    else viewer.setView(value + 1, ui.single ? value : Math.min(ui.from, value), false);
  };
  const onStart = (value: number) => {
    viewer.stopPlay();
    viewer.setView(Math.max(ui.index, value + 1), value, false);
  };
  // Only the thumbs take the pointer, so a press on the bare track moves a handle there: in a range, the one on that
  // side of the selected years, or the nearer one inside them.
  const onTrack = (event: PointerEvent<HTMLDivElement>) => {
    if (event.target instanceof HTMLInputElement && event.target.type === "range") {
      if (drag.current !== null || event.button !== 0) return;
      drag.current = event.pointerId;
      viewer.beginPeriodDrag();
      return;
    }
    if (event.target !== event.currentTarget && event.target !== fill.current) return;
    viewer.stopPlay();
    const box = event.currentTarget.getBoundingClientRect(), inset = 8;
    const at = Math.round(clamp((event.clientX - box.left - inset) / Math.max(1, box.width - 2 * inset), 0, 1) * max);
    if (ui.from === null) { viewer.setIndex(at, false); return; }
    if (ui.single) { viewer.setView(at + 1, at, false); return; }
    const first = ui.from, lastYear = ui.index - 1;
    if (at < first || (at <= lastYear && at - first < lastYear - at)) viewer.setView(ui.index, at, false);
    else viewer.setView(at + 1, ui.from, false);
  };

  // A point's fill runs from the first cutoff to it; a range's covers its filing years, from the first to the last.
  const last = Math.max(1, max);
  const start = ranged ? ui.from! / last : 0, end = (ranged ? ui.index - 1 : ui.index) / last;
  const playhead = ranged && ui.playhead !== null ? (ui.playhead - 1) / last : null;
  // One cutoff opens no year, and cutoffs off 1 January have no year to type; the handles still work.
  const typeable = ranged && viewer.yearly;
  const groupTitle = !ranged ? "There is only one cutoff, so there are no years to choose."
    : !viewer.yearly ? "Drag the handles: these cutoffs are not yearly." : "Type four-digit years, then press Enter";
  const play = viewer.playLabel();
  const period = ranged ? viewer.rangeLabel() : day(viewer.snapshot().cutoff);
  const step = (by: number) => { viewer.stopPlay(); viewer.step(by); };
  return (
    <div className={collapsed ? "timeline collapsed" : "timeline"}>
      <div className="timeline-layout">
        <div className="timeline-summary" data-period-format={typeable ? "year" : "date"} hidden={!collapsed}>
          <span>{ranged ? "Filed in" : "Knowable at"}</span><b>{period}</b>
        </div>
        <Button variant="outline" size="icon" id="play" className={ui.playing ? "play playing" : "play"} aria-label={play} title={play}
          onClick={() => viewer.togglePlay()}><span></span></Button>
        <div className="timeline-head">
          <label className="eyebrow" id="cutoff-eyebrow" htmlFor={hasStart ? "years-from" : "years-to"}>{ranged ? "Filed in" : "Knowable at"}</label>
          <span className={typeable ? "years" : ranged ? "years years-dates" : "years years-cutoff"}
            id="years" role="group" aria-label="Filing years" aria-describedby="years-help years-error"
            title={groupTitle} onBlur={onBlur}>
            <input id="years-from" ref={fromBox} className="year" type="text" inputMode="numeric" maxLength={4} autoComplete="off"
              spellCheck={false} aria-label="First filing year" aria-invalid={Boolean(error)} disabled={!typeable} hidden={!hasStart}
              onKeyDown={onKeyDown} onInput={(event) => onInput(event.currentTarget)} onFocus={(event) => event.currentTarget.select()} />
            <span className="dash" id="years-dash" aria-hidden="true" hidden={!hasStart}>–</span>
            <input id="years-to" ref={toBox} className="year" type="text" inputMode="numeric" maxLength={4} autoComplete="off"
              spellCheck={false} aria-label={ui.single ? "Filing year" : "Last filing year"} aria-invalid={Boolean(error)} disabled={!typeable}
              onKeyDown={onKeyDown} onInput={(event) => onInput(event.currentTarget)} onFocus={(event) => event.currentTarget.select()} />
          </span>
          <span id="years-error" className="years-error" role="alert" hidden={!error}>{error}</span>
          <span id="years-help" className="visually-hidden">Type four-digit years, then press Enter.</span>
        </div>
        <div className={playhead === null ? "slider" : "slider replaying"} id="slider" onPointerDown={onTrack}>
          <div className="slider-fill" id="slider-fill" ref={fill}
            style={{ left: `calc(var(--thumb) / 2 + (100% - var(--thumb)) * ${start})`, width: `calc((100% - var(--thumb)) * ${end - start})` }} />
          {playhead !== null && <><div className="slider-played"
            style={{ left: `calc(var(--thumb) / 2 + (100% - var(--thumb)) * ${start})`,
              width: `calc((100% - var(--thumb)) * ${Math.max(0, playhead - start)})` }} />
            <div className="slider-playhead" aria-hidden="true"
              style={{ left: `calc(var(--thumb) / 2 + (100% - var(--thumb)) * ${playhead})` }} /></>}
          {/* Handles on one year overlap; the start's goes on top there, except at the first year, where only the end can move. */}
          <input id="cutoff-from" type="range" min={0} max={max} step={1} value={ranged ? ui.from! : 0} aria-label="First filing year"
            className={ranged && ui.index - 1 === ui.from && ui.from > 0 ? "on-top" : undefined} hidden={!hasStart}
            onChange={(event) => onStart(Number(event.currentTarget.value))} />
          <input id="cutoff" type="range" min={0} max={max} step={1} value={ranged ? ui.index - 1 : ui.index}
            aria-label={ui.single ? "Filing year" : "Last filing year"} onChange={(event) => onEnd(Number(event.currentTarget.value))} />
        </div>
        <TimelineTicks snapshots={data.snapshots} last={max} />
        <div className="mode" role="group" aria-label="Choose by">
          <Button variant="ghost" size="sm" id="mode-single" aria-pressed={ui.single} disabled={!ranged}
            onClick={() => viewer.setSingle(true)}>Single year</Button>
          <Button variant="ghost" size="sm" id="mode-range" aria-pressed={!ui.single} disabled={!ranged}
            onClick={() => viewer.setSingle(false)}>Year range</Button>
        </div>
        <div className="timeline-steps" role="group" aria-label="Move the selected period">
          <Button variant="ghost" size="icon" aria-label="Previous period" title="Previous period (, or ←)"
            disabled={!viewer.canStep(-1)} onClick={() => step(-1)}>
            <svg viewBox="0 0 20 20" aria-hidden="true"><path d="m12 5-5 5 5 5" /></svg>
          </Button>
          <Button variant="ghost" size="icon" aria-label="Next period" title="Next period (. or →)"
            disabled={!viewer.canStep(1)} onClick={() => step(1)}>
            <svg viewBox="0 0 20 20" aria-hidden="true"><path d="m8 5 5 5-5 5" /></svg>
          </Button>
        </div>
        <Button variant="ghost" size="icon" className="timeline-toggle" title={collapsed ? "Expand timeline" : "Collapse timeline"}
          aria-label={collapsed ? "Expand timeline" : "Collapse timeline"} aria-expanded={!collapsed}
          onClick={() => setShape({ collapsed: !collapsed, docked })}>
          <svg viewBox="0 0 20 20" aria-hidden="true"><path d={collapsed ? "M12.5 4l-6 6 6 6" : "M7.5 4l6 6-6 6"} /></svg>
          <span className="timeline-toggle-label" aria-hidden="true">{collapsed ? "Change period" : "Done"}</span>
        </Button>
      </div>
    </div>
  );
}
