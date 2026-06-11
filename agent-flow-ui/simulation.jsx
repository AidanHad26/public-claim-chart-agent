// Shared simulation engine for the live agent flow.
// Emits the same event shape the real backend will eventually produce.
//
// Event types (forward-compatible with current Python /jobs/<id>):
//   pipeline.stage      { stage: 'parse'|'scope'|'fanout'|'merge'|'export', status, detail }
//   element.discovered  { element_label, text }
//   subagent.state      { agent_id, element_label, state: 'queued'|'running'|'completed'|'failed' }
//   subagent.tool       { agent_id, tool: 'retrieve'|'analyze'|'cite', status, detail }
//   subagent.thought    { agent_id, text }                 // streamed line ("Searching corpus for: ...")
//   subagent.retrieval  { agent_id, hits: [{standard,section,title,score}] }
//   subagent.result     { agent_id, confidence, selected:{standard,section,title}, rationale }
//
// useSimulatedRun() returns { events, state, restart, running } and replays a fixed scenario
// scaled to a wall-clock duration. Cards built from `state` have the same shape the real
// frontend will see.

const { useState, useEffect, useRef, useMemo, useCallback } = React;

// A reasonable fake patent run — 6 elements drawn from the example LTE patent.
const SCENARIO = {
  patent: {
    title: "Cell-Specific Reference Signal Coordination Across Neighboring Cells",
    abstract:
      "A radio base station transmits a first cell-specific reference signal within radio resources that differ from those of a neighboring cell, and signals the neighbor's resource allocation to user equipment.",
    standard: "3GPP TS 36.211",
  },
  elements: [
    { label: "1.a", text: "A radio base station comprising:" },
    { label: "1.b", text: "a transceiver;" },
    { label: "1.c", text: "a processor;" },
    {
      label: "1.d",
      text: "a memory containing instructions executable by the processor to cause the radio base station to:",
    },
    {
      label: "1.e",
      text: "transmit, via the transceiver, a first cell-specific reference signal in a first cell within first radio resources that differ from second radio resources within which a second cell-specific reference signal is transmitted in a second cell neighboring the first cell;",
    },
    {
      label: "1.f",
      text: "transmit, via the transceiver, resource information in the first cell indicative of the second radio resources within which the second cell-specific reference signal is transmitted in the second cell.",
    },
  ],
};

// Per-element scripted behavior. Each element's sub-agent goes through:
// queued -> running -> [thought, retrieve, thought, analyze, thought, cite] -> completed/failed
const PER_ELEMENT_SCRIPTS = {
  "1.a": {
    delay: 0.05,
    duration: 0.55,
    confidence: "high",
    selected: {
      standard: "TS 36.211",
      section: "§4.1",
      title: "Frame structure / base-station model",
    },
    hits: [
      { standard: "TS 36.211", section: "§4.1", title: "Frame structure", score: 0.318 },
      { standard: "TS 36.300", section: "§4.6.1", title: "eNodeB architecture", score: 0.262 },
      { standard: "TS 36.401", section: "§6", title: "E-UTRAN logical nodes", score: 0.241 },
      { standard: "TS 36.211", section: "§5.1", title: "Uplink frame structure", score: 0.198 },
      { standard: "TS 36.211", section: "§6.1", title: "Downlink slot structure", score: 0.184 },
    ],
    thoughts: [
      "Decomposing claim preamble — identifying device class.",
      "Querying corpus: 'radio base station' OR 'eNodeB' specification.",
      "Best match in TS 36.211 §4.1 — base-station role in frame structure.",
    ],
    rationale:
      "TS 36.211 §4.1 establishes the radio base station (eNodeB) as the entity transmitting frame structure and reference signals on the downlink. Strong preamble match.",
  },
  "1.b": {
    delay: 0.08,
    duration: 0.45,
    confidence: "medium",
    selected: {
      standard: "TS 36.104",
      section: "§4.3",
      title: "Transmitter characteristics",
    },
    hits: [
      { standard: "TS 36.104", section: "§4.3", title: "Transmitter characteristics", score: 0.241 },
      { standard: "TS 36.104", section: "§7", title: "Receiver characteristics", score: 0.218 },
      { standard: "TS 36.211", section: "§5.6", title: "Modulation and upconversion", score: 0.162 },
      { standard: "TS 36.101", section: "§6.2", title: "UE transmitter", score: 0.121 },
      { standard: "TS 36.104", section: "§9", title: "Performance requirements", score: 0.108 },
    ],
    thoughts: [
      "Element narrow scope: hardware component.",
      "Searching for transceiver / RF front-end definitions.",
      "Multiple weak candidates — flagging for review.",
    ],
    rationale:
      "TS 36.104 §4.3 specifies eNodeB transmitter characteristics. Reasonable match but the claim term 'transceiver' is broader than the standard's split TX/RX sections.",
  },
  "1.c": {
    delay: 0.1,
    duration: 0.4,
    confidence: "low",
    selected: null,
    hits: [
      { standard: "TS 36.300", section: "§4", title: "Overall architecture", score: 0.092 },
      { standard: "TS 36.401", section: "§5", title: "E-UTRAN architecture", score: 0.084 },
    ],
    thoughts: [
      "Element is generic ('a processor').",
      "No standard passage describes a generic processor at claim granularity.",
      "Returning low confidence — attorney review recommended.",
    ],
    rationale:
      "Generic structural element. 3GPP standards do not typically specify CPU/processor at this granularity. Recommend attorney supplement with implementation evidence.",
  },
  "1.d": {
    delay: 0.12,
    duration: 0.5,
    confidence: "medium",
    selected: {
      standard: "TS 36.300",
      section: "§4.3",
      title: "Functional split",
    },
    hits: [
      { standard: "TS 36.300", section: "§4.3", title: "Functional split", score: 0.197 },
      { standard: "TS 36.401", section: "§6.1", title: "eNodeB functions", score: 0.171 },
      { standard: "TS 36.331", section: "§5", title: "Procedures", score: 0.142 },
      { standard: "TS 36.300", section: "§4.6.1", title: "User-plane / control-plane", score: 0.124 },
      { standard: "TS 36.300", section: "§4.6.2", title: "Layer 2 functions", score: 0.110 },
    ],
    thoughts: [
      "Memory + executable instructions → look for stored procedures / functional split.",
      "TS 36.300 §4.3 describes eNodeB functional split between layers.",
    ],
    rationale:
      "TS 36.300 §4.3 maps base-station functions to executable procedures. Indirect match — the standard describes function rather than the memory + instruction structural element.",
  },
  "1.e": {
    delay: 0.15,
    duration: 0.85,
    confidence: "high",
    selected: {
      standard: "TS 36.211",
      section: "§6.10.1",
      title: "Cell-specific reference signals",
    },
    hits: [
      { standard: "TS 36.211", section: "§6.10.1", title: "Cell-specific reference signals", score: 0.412 },
      { standard: "TS 36.211", section: "§6.10.1.2", title: "Sequence generation", score: 0.358 },
      { standard: "TS 36.211", section: "§6.10.1.1", title: "Mapping to resource elements", score: 0.334 },
      { standard: "TS 36.213", section: "§5.2", title: "Reference signal received power", score: 0.211 },
      { standard: "TS 36.331", section: "§6.3.4", title: "Measurement information elements", score: 0.187 },
    ],
    thoughts: [
      "Core element — cell-specific reference signal across neighbors.",
      "Searching corpus: 'cell-specific reference signal' AND 'neighboring cell'.",
      "Strong cluster in TS 36.211 §6.10. Cross-referencing mapping rules.",
      "TS 36.211 §6.10.1 mandates that neighboring cells use distinct resource elements for CRS.",
      "Quoting evidence — high confidence.",
    ],
    rationale:
      "TS 36.211 §6.10.1 specifies that cell-specific reference signals are mapped to resource elements determined by physical-layer cell ID, ensuring neighboring cells use different resource positions. Direct read on the claim limitation.",
  },
  "1.f": {
    delay: 0.18,
    duration: 0.95,
    confidence: "high",
    selected: {
      standard: "TS 36.331",
      section: "§5.5.4 / §6.3.4",
      title: "Measurement configuration & neighbor resource info",
    },
    hits: [
      { standard: "TS 36.331", section: "§6.3.4", title: "MeasObjectEUTRA — neighbor cell resources", score: 0.391 },
      { standard: "TS 36.331", section: "§5.5.4", title: "Measurement reporting", score: 0.327 },
      { standard: "TS 36.211", section: "§6.10.1", title: "Cell-specific reference signals", score: 0.244 },
      { standard: "TS 36.331", section: "§5.3.5", title: "RRC connection reconfiguration", score: 0.219 },
      { standard: "TS 36.213", section: "§5.2", title: "RSRP / RSRQ measurements", score: 0.176 },
    ],
    thoughts: [
      "Element about signaling neighbor's resource info to UE.",
      "Searching: 'neighbor cell' + 'resource information' + 'transmit'.",
      "TS 36.331 MeasObjectEUTRA carries neighbor cell PCI / resource info.",
      "Cross-checking with §5.5.4 measurement procedures.",
      "High confidence: this is precisely the RRC signaling that the claim describes.",
    ],
    rationale:
      "TS 36.331 §6.3.4 (MeasObjectEUTRA) and §5.5.4 describe RRC signaling that informs the UE about neighbor cell physical-layer identifiers and reference-signal resources. Direct mapping to claim 1.f.",
  },
};

const PIPELINE_STAGES = [
  { id: "parse", label: "Parse", detail: "Decomposing claim text into elements" },
  { id: "scope", label: "Scope", detail: "Filtering retrieval to selected standard" },
  { id: "fanout", label: "Dispatch", detail: "Spawning element sub-agents" },
  { id: "merge", label: "Merge", detail: "Coordinator collecting results" },
  { id: "export", label: "Export", detail: "Building DOCX / HTML chart" },
];

// Build a flat timeline of (offset_seconds, event) pairs scaled by `totalSeconds`.
function buildTimeline(totalSeconds) {
  const t = (frac) => frac * totalSeconds;
  const events = [];

  // Stage: parse
  events.push({ at: t(0.0), type: "pipeline.stage", stage: "parse", status: "running", detail: "Reading patent text" });
  SCENARIO.elements.forEach((el, i) => {
    events.push({
      at: t(0.02 + i * 0.005),
      type: "element.discovered",
      element_label: el.label,
      text: el.text,
    });
  });
  events.push({ at: t(0.06), type: "pipeline.stage", stage: "parse", status: "completed" });

  // Stage: scope
  events.push({ at: t(0.07), type: "pipeline.stage", stage: "scope", status: "running", detail: "Filter: 36.211 + 36.331" });
  events.push({ at: t(0.09), type: "pipeline.stage", stage: "scope", status: "completed" });

  // Stage: fanout — emit all queued
  events.push({ at: t(0.1), type: "pipeline.stage", stage: "fanout", status: "running", detail: "Spawning 6 element sub-agents" });
  SCENARIO.elements.forEach((el, i) => {
    const agent_id = `element-agent-${i + 1}`;
    events.push({
      at: t(0.1 + i * 0.005),
      type: "subagent.state",
      agent_id,
      element_label: el.label,
      state: "queued",
    });
  });

  // Per-element life cycle, all running in parallel
  SCENARIO.elements.forEach((el, i) => {
    const agent_id = `element-agent-${i + 1}`;
    const script = PER_ELEMENT_SCRIPTS[el.label];
    const start = script.delay;
    const span = script.duration;
    const at = (frac) => t(start + frac * span);

    events.push({ at: at(0.0), type: "subagent.state", agent_id, element_label: el.label, state: "running" });

    // Tool: retrieve
    events.push({ at: at(0.05), type: "subagent.tool", agent_id, tool: "retrieve", status: "running", detail: "Vector search over corpus" });
    if (script.thoughts[0]) events.push({ at: at(0.08), type: "subagent.thought", agent_id, text: script.thoughts[0] });
    if (script.thoughts[1]) events.push({ at: at(0.18), type: "subagent.thought", agent_id, text: script.thoughts[1] });
    events.push({
      at: at(0.32),
      type: "subagent.retrieval",
      agent_id,
      hits: script.hits,
    });
    events.push({ at: at(0.34), type: "subagent.tool", agent_id, tool: "retrieve", status: "completed", detail: `${script.hits.length} hits` });

    // Tool: analyze
    events.push({ at: at(0.4), type: "subagent.tool", agent_id, tool: "analyze", status: "running", detail: "LLM grounding pass" });
    if (script.thoughts[2]) events.push({ at: at(0.5), type: "subagent.thought", agent_id, text: script.thoughts[2] });
    if (script.thoughts[3]) events.push({ at: at(0.65), type: "subagent.thought", agent_id, text: script.thoughts[3] });
    if (script.thoughts[4]) events.push({ at: at(0.78), type: "subagent.thought", agent_id, text: script.thoughts[4] });
    events.push({ at: at(0.85), type: "subagent.tool", agent_id, tool: "analyze", status: "completed" });

    // Result
    events.push({
      at: at(0.95),
      type: "subagent.result",
      agent_id,
      confidence: script.confidence,
      selected: script.selected,
      rationale: script.rationale,
    });
    events.push({
      at: at(1.0),
      type: "subagent.state",
      agent_id,
      element_label: el.label,
      state: "completed",
    });
  });

  // Stage: merge
  events.push({ at: t(0.92), type: "pipeline.stage", stage: "fanout", status: "completed" });
  events.push({ at: t(0.93), type: "pipeline.stage", stage: "merge", status: "running", detail: "Coordinator merging element analyses" });
  events.push({ at: t(0.97), type: "pipeline.stage", stage: "merge", status: "completed" });

  // Stage: export
  events.push({ at: t(0.97), type: "pipeline.stage", stage: "export", status: "running", detail: "Writing DOCX" });
  events.push({ at: t(0.999), type: "pipeline.stage", stage: "export", status: "completed", detail: "Chart ready" });

  return events.sort((a, b) => a.at - b.at);
}

// Reduce events into a structured live state — same shape the real frontend will consume.
function reduceState(events) {
  const state = {
    patent: SCENARIO.patent,
    stages: PIPELINE_STAGES.map((s) => ({ ...s, status: "idle" })),
    elements: SCENARIO.elements.map((e) => ({ ...e, discovered: false })),
    agents: {}, // agent_id -> { id, element_label, state, tools:{retrieve,analyze}, thoughts:[], hits:[], confidence, selected, rationale }
    eventCount: 0,
    lastEvent: null,
    completedCount: 0,
    totalCount: SCENARIO.elements.length,
    startedAt: null,
    endedAt: null,
  };
  for (const ev of events) {
    applyEvent(state, ev);
  }
  return state;
}

function applyEvent(state, ev) {
  state.eventCount += 1;
  state.lastEvent = ev;
  if (state.startedAt === null) state.startedAt = ev.at;

  switch (ev.type) {
    case "pipeline.stage": {
      const s = state.stages.find((x) => x.id === ev.stage);
      if (s) {
        s.status = ev.status;
        if (ev.detail) s.detail = ev.detail;
      }
      if (ev.stage === "export" && ev.status === "completed") state.endedAt = ev.at;
      break;
    }
    case "element.discovered": {
      const el = state.elements.find((x) => x.label === ev.element_label);
      if (el) el.discovered = true;
      break;
    }
    case "subagent.state": {
      const a = state.agents[ev.agent_id] || {
        id: ev.agent_id,
        element_label: ev.element_label,
        state: "queued",
        tools: { retrieve: "idle", analyze: "idle" },
        thoughts: [],
        hits: [],
        confidence: null,
        selected: null,
        rationale: null,
      };
      a.state = ev.state;
      a.element_label = ev.element_label || a.element_label;
      state.agents[ev.agent_id] = a;
      if (ev.state === "completed") state.completedCount += 1;
      break;
    }
    case "subagent.tool": {
      const a = state.agents[ev.agent_id];
      if (a) {
        a.tools[ev.tool] = ev.status;
        a.tools[`${ev.tool}_detail`] = ev.detail || "";
      }
      break;
    }
    case "subagent.thought": {
      const a = state.agents[ev.agent_id];
      if (a) a.thoughts = [...a.thoughts, { text: ev.text, at: ev.at }];
      break;
    }
    case "subagent.retrieval": {
      const a = state.agents[ev.agent_id];
      if (a) a.hits = ev.hits;
      break;
    }
    case "subagent.result": {
      const a = state.agents[ev.agent_id];
      if (a) {
        a.confidence = ev.confidence;
        a.selected = ev.selected;
        a.rationale = ev.rationale;
      }
      break;
    }
  }
}

// Hook: drives the timeline with requestAnimationFrame, returns current reduced state + events.
function useSimulatedRun({ totalSeconds = 14, autoStart = true, loop = false } = {}) {
  const [tick, setTick] = useState(0);
  const [running, setRunning] = useState(autoStart);
  const startRef = useRef(null);
  const cursorRef = useRef(0);
  const timelineRef = useRef(buildTimeline(totalSeconds));
  const emittedRef = useRef([]);

  const restart = useCallback(() => {
    startRef.current = null;
    cursorRef.current = 0;
    emittedRef.current = [];
    timelineRef.current = buildTimeline(totalSeconds);
    setRunning(true);
    setTick((t) => t + 1);
  }, [totalSeconds]);

  useEffect(() => {
    if (!running) return;
    let raf;
    const step = (now) => {
      if (startRef.current === null) startRef.current = now;
      const elapsed = (now - startRef.current) / 1000;
      const timeline = timelineRef.current;
      let advanced = false;
      while (cursorRef.current < timeline.length && timeline[cursorRef.current].at <= elapsed) {
        emittedRef.current.push(timeline[cursorRef.current]);
        cursorRef.current += 1;
        advanced = true;
      }
      if (advanced) setTick((t) => t + 1);
      if (cursorRef.current >= timeline.length) {
        if (loop) {
          setTimeout(() => restart(), 1500);
        } else {
          setRunning(false);
        }
        return;
      }
      raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [running, loop, restart]);

  const events = emittedRef.current;
  const state = useMemo(() => reduceState(events), [tick]);

  // progress 0..1 based on time
  const progress = state.endedAt
    ? 1
    : startRef.current
    ? Math.min(1, ((performance.now() - startRef.current) / 1000) / totalSeconds)
    : 0;

  return { events, state, restart, running, progress, scenario: SCENARIO };
}

window.useSimulatedRun = useSimulatedRun;
window.SCENARIO = SCENARIO;
window.PIPELINE_STAGES = PIPELINE_STAGES;
