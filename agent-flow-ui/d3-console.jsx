/* Direction 3: Console / IDE
   Three-pane layout. Left: agent tree (collapsible nodes).
   Center: focused-agent details with streaming reasoning + tool calls timeline.
   Right: live claim chart that fills in row-by-row.
   Vibe: dense, monospace-leaning, debugger-feel.
*/

const { useEffect: useEffectD3, useRef: useRefD3, useState: useStateD3 } = React;

function D3Console() {
  const { state, progress, running } = useSimulatedRun({ totalSeconds: 15 });
  const agents = SCENARIO.elements.map((el, i) => state.agents[`element-agent-${i + 1}`]);
  const allDone = state.completedCount === state.totalCount && state.stages.find(s => s.id === "export").status === "completed";

  // Auto-focus on the most-recent running agent
  const [manualFocus, setFocus] = useStateD3(null);
  const autoFocus = (() => {
    const running = agents.filter(a => a && a.state === "running");
    if (running.length) return running[running.length - 1].id;
    const completed = agents.filter(a => a && a.state === "completed");
    if (completed.length) return completed[completed.length - 1].id;
    return null;
  })();
  const focusId = manualFocus || autoFocus;
  const focused = focusId ? state.agents[focusId] : null;

  return (
    <div className="proto">
      <D3TopBar state={state} progress={progress} running={running} allDone={allDone} />
      <div className="d3-body">
        <D3LeftTree state={state} agents={agents} focusId={focusId} setFocus={setFocus} />
        <D3Center focused={focused} state={state} />
        <D3RightChart state={state} agents={agents} />
      </div>
    </div>
  );
}

function D3TopBar({ state, progress, running, allDone }) {
  const eta = running ? Math.max(0, Math.ceil(15 * (1 - progress))) : 0;
  return (
    <div className="proto-topbar d3-topbar">
      <div className="proto-brand">
        <div className="proto-brand-mark">P</div>
        <span>Patent Charting Agent</span>
      </div>
      <span className="d3-bread">
        <span>run_{Math.floor(Date.now() / 1000) % 10000}</span>
        <span className="d3-bread-sep">/</span>
        <span>{SCENARIO.patent.standard}</span>
      </span>
      <div className="proto-spacer" />
      <span className="proto-eta">{state.completedCount}/{state.totalCount} · {Math.round(progress * 100)}%</span>
      {!allDone ? (
        <span className="proto-runstate">
          <span className="thinking-dots"><span></span><span></span><span></span></span>
          ~{eta}s
        </span>
      ) : (
        <span className="proto-runstate is-done">✓ Complete</span>
      )}
    </div>
  );
}

function D3LeftTree({ state, agents, focusId, setFocus }) {
  return (
    <div className="d3-left">
      <div className="d3-section-head">
        <span>Agents</span>
        <span className="d1-side-count">{agents.filter(a => a).length}/{state.totalCount}</span>
      </div>
      <div className="d3-tree-list">
        <div className="d3-tree-root">
          <span className={`status-dot is-${state.stages.find(s => s.id === "fanout").status}`}></span>
          <span className="d3-tree-rootname">coordinator</span>
          <span className="d3-tree-rootmeta">claim 1</span>
        </div>
        {agents.map((a, i) => {
          const el = SCENARIO.elements[i];
          const id = `element-agent-${i + 1}`;
          const isFocus = focusId === id;
          const status = a ? a.state : "queued";
          return (
            <div key={id} className={`d3-tree-item ${isFocus ? "is-focus" : ""}`} onClick={() => setFocus(id)}>
              <div className="d3-tree-spine"></div>
              <div className="d3-tree-row">
                <span className={`status-dot is-${status}`}></span>
                <span className="d3-tree-name">agent_{String(i + 1).padStart(2, "0")}</span>
                <span className="d3-tree-elem">{el.label}</span>
                {a && a.confidence && <span className={`confbar is-${a.confidence}`}><i></i><i></i><i></i></span>}
              </div>
              {a && (
                <div className="d3-tree-tools">
                  <span className={`d3-tool is-${a.tools.retrieve}`}>● retrieve</span>
                  <span className={`d3-tool is-${a.tools.analyze}`}>● analyze</span>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function D3Center({ focused, state }) {
  if (!focused) {
    return (
      <div className="d3-center d3-center-empty">
        <div className="d3-empty-card">
          <div className="d3-empty-title">No agent selected</div>
          <div className="d3-empty-sub">Sub-agents will appear as the coordinator dispatches work.</div>
        </div>
      </div>
    );
  }
  const ref = useRefD3();
  useEffectD3(() => {
    if (ref.current) ref.current.scrollTop = ref.current.scrollHeight;
  }, [focused.thoughts.length]);

  return (
    <div className="d3-center">
      <div className="d3-center-head">
        <div>
          <div className="d3-center-title">
            <span className={`status-dot is-${focused.state}`}></span>
            {focused.id}
            <span className="d3-center-elem">claim {focused.element_label}</span>
          </div>
          <div className="d3-center-elemtext">{(SCENARIO.elements.find(e => e.label === focused.element_label) || {}).text}</div>
        </div>
        {focused.confidence && (
          <div className="d3-center-conf">
            <span className={`conf is-${focused.confidence}`}>{focused.confidence}</span>
            {focused.selected && (
              <span className="d3-center-cite">
                <strong>{focused.selected.standard}</strong> {focused.selected.section}
              </span>
            )}
          </div>
        )}
      </div>

      <div className="d3-trace">
        <div className="d3-trace-head">trace</div>
        <div className="d3-trace-list" ref={ref}>
          <D3TraceEntry kind="span" label="sub-agent.spawn" detail={focused.id} />
          {focused.tools.retrieve !== "idle" && (
            <D3TraceEntry kind="tool" label="tool.retrieve" status={focused.tools.retrieve} detail={focused.tools.retrieve_detail || ""} />
          )}
          {focused.thoughts.map((t, i) => (
            <D3TraceEntry key={`t${i}`} kind="thought" label="reasoning" detail={t.text} streaming={i === focused.thoughts.length - 1 && focused.state === "running"} />
          ))}
          {focused.hits.length > 0 && (
            <D3TraceEntry kind="data" label="retrieval.hits" detail={`${focused.hits.length} passages returned`}>
              <div className="d3-hits-inline">
                {focused.hits.slice(0, 5).map((h, i) => {
                  const isSelected = focused.selected && h.section === focused.selected.section;
                  return (
                    <div key={i} className={`d3-hit-row ${isSelected ? "is-selected" : ""}`}>
                      <span className="d3-hit-rank">{i + 1}</span>
                      <span className="d3-hit-cite"><strong>{h.standard}</strong> {h.section}</span>
                      <span className="d3-hit-title">{h.title}</span>
                      <span className="d3-hit-score">{h.score.toFixed(2)}</span>
                    </div>
                  );
                })}
              </div>
            </D3TraceEntry>
          )}
          {focused.tools.analyze !== "idle" && (
            <D3TraceEntry kind="tool" label="tool.analyze" status={focused.tools.analyze} detail="LLM grounding" />
          )}
          {focused.rationale && (
            <D3TraceEntry kind="result" label="result" detail={focused.rationale} />
          )}
        </div>
      </div>
    </div>
  );
}

function D3TraceEntry({ kind, label, status, detail, streaming, children }) {
  return (
    <div className={`d3-trace-entry is-${kind} fade-up`}>
      <div className="d3-trace-gutter">
        <span className={`status-dot is-${status || (kind === "thought" ? "running" : "completed")}`}></span>
      </div>
      <div className="d3-trace-content">
        <div className="d3-trace-line">
          <span className="d3-trace-kind">{kind}</span>
          <span className="d3-trace-label">{label}</span>
          {status && <span className={`d3-trace-status is-${status}`}>{status}</span>}
        </div>
        {detail && (
          <div className={`d3-trace-detail ${kind === "thought" ? "is-thought" : ""}`}>
            {streaming ? <span className="shimmer">{detail}</span> : detail}
            {streaming && <span className="stream-caret"></span>}
          </div>
        )}
        {children}
      </div>
    </div>
  );
}

function D3RightChart({ state, agents }) {
  return (
    <div className="d3-right">
      <div className="d3-section-head">
        <span>Claim chart · live</span>
        <span className="d1-side-count">{state.completedCount}/{state.totalCount}</span>
      </div>
      <div className="d3-chart">
        <div className="d3-chart-row d3-chart-head">
          <div>element</div>
          <div>citation</div>
        </div>
        {SCENARIO.elements.map((el, i) => {
          const a = agents[i];
          const has = a && a.confidence;
          return (
            <div key={el.label} className={`d3-chart-row ${has ? "has-result" : ""} ${a && a.state === "running" ? "is-running" : ""}`}>
              <div className="d3-chart-cell">
                <div className="d3-chart-label">{el.label}</div>
                <div className="d3-chart-text">{el.text}</div>
              </div>
              <div className="d3-chart-cell">
                {has ? (
                  <>
                    <div className="d3-chart-citerow">
                      <span className={`conf is-${a.confidence}`}>{a.confidence}</span>
                      {a.selected ? (
                        <span className="d3-chart-cite"><strong>{a.selected.standard}</strong> {a.selected.section}</span>
                      ) : (
                        <span className="d3-result-nomatch">no clean match</span>
                      )}
                    </div>
                    {a.selected && <div className="d3-chart-citetitle">{a.selected.title}</div>}
                  </>
                ) : a && a.state === "running" ? (
                  <div className="d3-chart-streaming">
                    <span className="shimmer">{a.thoughts.length ? a.thoughts[a.thoughts.length - 1].text : "analyzing…"}</span>
                    <span className="stream-caret"></span>
                  </div>
                ) : (
                  <span className="d3-chart-pending">pending</span>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

window.D3Console = D3Console;
