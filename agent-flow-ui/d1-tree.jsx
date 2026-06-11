/* Direction 1: Tree / Org Chart
   Layout: top-down hierarchical tree.
   Top: Coordinator. Below: row of element sub-agents (parallel).
   Below each: tool calls (Retrieve / Analyze) with streaming thought line.
   Right rail: live event log + final chart filling in.
*/

const { useEffect: useEffectD1, useRef: useRefD1, useState: useStateD1 } = React;

function D1Tree() {
  const { state, progress, running } = useSimulatedRun({ totalSeconds: 15 });
  const agents = SCENARIO.elements.map((el, i) => state.agents[`element-agent-${i + 1}`]);
  const allDone = state.completedCount === state.totalCount && state.stages.find(s => s.id === "export").status === "completed";

  return (
    <div className="proto">
      <D1TopBar state={state} progress={progress} running={running} allDone={allDone} />
      <PipelineRail stages={state.stages} />
      <div className="d1-body">
        <D1Canvas agents={agents} state={state} allDone={allDone} />
        <D1Sidebar state={state} agents={agents} allDone={allDone} />
      </div>
    </div>
  );
}

function D1TopBar({ state, progress, running, allDone }) {
  const eta = running ? Math.max(0, Math.ceil(15 * (1 - progress))) : 0;
  return (
    <div className="proto-topbar">
      <div className="proto-brand">
        <div className="proto-brand-mark">P</div>
        <span>Patent Charting Agent</span>
      </div>
      <div className="proto-doc">
        <strong>{SCENARIO.patent.title}</strong>
        <span style={{ marginLeft: 8 }}>· {SCENARIO.patent.standard}</span>
      </div>
      <div className="proto-spacer" />
      <span className="proto-eta">{state.completedCount}/{state.totalCount} elements</span>
      {!allDone ? (
        <span className="proto-runstate">
          <span className="thinking-dots"><span></span><span></span><span></span></span>
          Running · ~{eta}s
        </span>
      ) : (
        <span className="proto-runstate is-done">✓ Chart ready</span>
      )}
      <button className="btn">Pause</button>
      <button className="btn btn-primary">View chart</button>
    </div>
  );
}

function PipelineRail({ stages }) {
  return (
    <div className="pipeline-rail">
      {stages.map((s, i) => (
        <React.Fragment key={s.id}>
          <div className={`pipeline-step is-${s.status}`}>
            <span className={`status-dot is-${s.status}`}></span>
            {s.label}
          </div>
          {i < stages.length - 1 && (
            <div className={`pipeline-connector ${stages[i].status === "completed" ? "is-active" : ""}`}></div>
          )}
        </React.Fragment>
      ))}
    </div>
  );
}

function D1Canvas({ agents, state, allDone }) {
  return (
    <div className="d1-canvas">
      <div className="d1-tree">
        {/* Root: claim */}
        <div className="d1-root">
          <div className="d1-root-card">
            <div className="d1-root-kicker">CLAIM 1 · DECOMPOSER</div>
            <div className="d1-root-title">Independent claim · {state.totalCount} elements</div>
            <div className="d1-root-meta">
              <span>{state.elements.filter(e => e.discovered).length}/{state.totalCount} parsed</span>
              <span className="d1-dot-sep">·</span>
              <span>fan-out to parallel sub-agents</span>
            </div>
          </div>
        </div>

        {/* Edges from root to each agent */}
        <D1Edges count={agents.length} agents={agents} />

        {/* Agent row */}
        <div className="d1-agent-row" style={{ gridTemplateColumns: `repeat(${agents.length}, minmax(0, 1fr))` }}>
          {agents.map((a, i) => (
            <D1AgentColumn key={i} agent={a} index={i} element={SCENARIO.elements[i]} />
          ))}
        </div>
      </div>
    </div>
  );
}

function D1Edges({ count, agents }) {
  // Render as SVG so we can curve and animate
  return (
    <svg className="d1-edges" viewBox={`0 0 ${count * 100} 60`} preserveAspectRatio="none" aria-hidden="true">
      {agents.map((a, i) => {
        const x = (i + 0.5) * 100;
        const cx1 = count * 50;
        const cy1 = 0;
        const isActive = a && a.state === "running";
        const isDone = a && a.state === "completed";
        const stroke = isDone ? "var(--good)" : isActive ? "var(--accent)" : "var(--border-strong)";
        const dash = isActive ? "4 4" : "0";
        return (
          <path
            key={i}
            d={`M ${cx1} 0 C ${cx1} 40, ${x} 20, ${x} 60`}
            fill="none"
            stroke={stroke}
            strokeWidth="1.5"
            strokeDasharray={dash}
            style={{ animation: isActive ? "edge-flow 1.2s linear infinite" : "none" }}
          />
        );
      })}
    </svg>
  );
}

function D1AgentColumn({ agent, index, element }) {
  const state = agent ? agent.state : "queued";
  const lastThought = agent && agent.thoughts.length ? agent.thoughts[agent.thoughts.length - 1] : null;

  return (
    <div className="d1-agent-col">
      {/* Agent card */}
      <div className={`d1-agent-card is-${state}`}>
        <div className="d1-agent-head">
          <span className={`status-dot is-${state}`}></span>
          <span className="d1-agent-id">agent_{String(index + 1).padStart(2, "0")}</span>
          <span className="d1-agent-label">claim {element.label}</span>
        </div>
        <div className="d1-agent-elementtext">{element.text}</div>

        {/* Tool calls */}
        <div className="d1-tools">
          <D1Tool name="retrieve" status={agent ? agent.tools.retrieve : "idle"} detail={agent && agent.hits.length ? `${agent.hits.length} passages` : null} />
          <D1Tool name="analyze" status={agent ? agent.tools.analyze : "idle"} detail={agent && agent.confidence ? agent.confidence : null} />
        </div>

        {/* Streaming thought */}
        <div className="d1-thought">
          {lastThought ? (
            <span className={state === "running" ? "shimmer" : ""}>{lastThought.text}</span>
          ) : (
            <span className="d1-thought-placeholder">{state === "queued" ? "Waiting…" : state === "completed" ? "Done." : "Thinking…"}</span>
          )}
          {state === "running" && <span className="stream-caret"></span>}
        </div>

        {/* Result */}
        {agent && agent.confidence && (
          <div className="d1-result fade-up">
            <div className="d1-result-row">
              <span className={`conf is-${agent.confidence}`}>{agent.confidence}</span>
              {agent.selected ? (
                <span className="d1-result-cite">
                  <strong>{agent.selected.standard}</strong> {agent.selected.section}
                </span>
              ) : (
                <span className="d1-result-cite d1-result-nomatch">no clean match</span>
              )}
            </div>
            {agent.selected && (
              <div className="d1-result-title">{agent.selected.title}</div>
            )}
          </div>
        )}
      </div>

      {/* Sub-tree: hits */}
      {agent && agent.hits.length > 0 && (
        <>
          <div className="d1-sub-edges">
            {agent.hits.slice(0, 5).map((_, hi) => (
              <span key={hi} className="d1-sub-edge" style={{ animationDelay: `${hi * 60}ms` }}></span>
            ))}
          </div>
          <div className="d1-hits">
            {agent.hits.slice(0, 5).map((h, hi) => {
              const isSelected = agent.selected && h.standard.includes(agent.selected.standard.replace("TS ", "")) && h.section === agent.selected.section;
              return (
                <div key={hi} className={`d1-hit fade-up ${isSelected ? "is-selected" : ""}`} style={{ animationDelay: `${hi * 60}ms` }}>
                  <span className="d1-hit-rank">{hi + 1}</span>
                  <div className="d1-hit-body">
                    <div className="d1-hit-cite"><strong>{h.standard}</strong> {h.section}</div>
                    <div className="d1-hit-title">{h.title}</div>
                  </div>
                  <span className="d1-hit-score">{h.score.toFixed(2)}</span>
                </div>
              );
            })}
          </div>
        </>
      )}
    </div>
  );
}

function D1Tool({ name, status, detail }) {
  return (
    <div className={`d1-tool is-${status}`}>
      <span className={`status-dot is-${status}`}></span>
      <span className="d1-tool-name">{name}</span>
      {detail && <span className="d1-tool-detail">{detail}</span>}
      {status === "running" && <span className="thinking-dots"><span></span><span></span><span></span></span>}
    </div>
  );
}

function D1Sidebar({ state, agents, allDone }) {
  const ref = useRefD1();
  useEffectD1(() => {
    if (ref.current) ref.current.scrollTop = ref.current.scrollHeight;
  }, [state.eventCount]);

  // Build event log from state
  const events = [];
  agents.forEach((a, i) => {
    if (!a) return;
    if (a.state !== "queued") events.push({ kind: "spawn", label: `agent_${String(i + 1).padStart(2, "0")} spawned for claim ${a.element_label}` });
    a.thoughts.forEach(t => events.push({ kind: "thought", agent: i + 1, label: t.text }));
    if (a.hits.length) events.push({ kind: "retrieve", agent: i + 1, label: `retrieved ${a.hits.length} passages` });
    if (a.confidence) events.push({ kind: "result", agent: i + 1, label: `result · ${a.confidence}${a.selected ? ` · ${a.selected.standard} ${a.selected.section}` : ""}` });
  });

  return (
    <div className="d1-sidebar">
      <div className="d1-side-section">
        <div className="d1-side-head">
          <span>Event stream</span>
          <span className="d1-side-count">{events.length}</span>
        </div>
        <div className="d1-side-events" ref={ref}>
          {events.length === 0 && <div className="d1-side-empty">Waiting for events…</div>}
          {events.map((e, i) => (
            <div key={i} className="d1-side-event fade-up">
              <span className={`d1-side-event-kind is-${e.kind}`}>{e.kind}</span>
              {e.agent && <span className="d1-side-event-agent">agent_{String(e.agent).padStart(2, "0")}</span>}
              <span className="d1-side-event-label">{e.label}</span>
            </div>
          ))}
        </div>
      </div>

      <div className="d1-side-section">
        <div className="d1-side-head">
          <span>Claim chart</span>
          <span className="d1-side-count">{state.completedCount}/{state.totalCount}</span>
        </div>
        <div className="d1-side-chart">
          {SCENARIO.elements.map((el, i) => {
            const a = agents[i];
            const has = a && a.confidence;
            return (
              <div key={el.label} className={`d1-chart-row ${has ? "has-result" : ""}`}>
                <div className="d1-chart-label">{el.label}</div>
                <div className="d1-chart-text">{el.text.length > 80 ? el.text.slice(0, 80) + "…" : el.text}</div>
                <div className="d1-chart-cite">
                  {has ? (
                    a.selected ? (
                      <>
                        <span className={`conf is-${a.confidence}`}>{a.confidence}</span>
                        <span className="d1-chart-citetext">{a.selected.standard} {a.selected.section}</span>
                      </>
                    ) : (
                      <span className="conf is-low">no match</span>
                    )
                  ) : a && a.state === "running" ? (
                    <span className="shimmer">analyzing…</span>
                  ) : (
                    <span className="d1-chart-pending">—</span>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}

window.D1Tree = D1Tree;
