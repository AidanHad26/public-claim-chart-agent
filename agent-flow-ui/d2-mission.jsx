/* Direction 2: Mission Control / Swimlane Timeline
   Horizontal swimlanes, one per element. Live time cursor sweeps right.
   Each lane shows: agent badge, tool segments (retrieve/analyze), thought bubble, result chip.
   Top: aggregate progress bar with stage waypoints. Right: stacked element results.
*/

const { useEffect: useEffectD2, useRef: useRefD2, useState: useStateD2 } = React;

function D2Mission() {
  const { state, progress, running } = useSimulatedRun({ totalSeconds: 15 });
  const agents = SCENARIO.elements.map((el, i) => state.agents[`element-agent-${i + 1}`]);
  const allDone = state.completedCount === state.totalCount && state.stages.find(s => s.id === "export").status === "completed";

  return (
    <div className="proto">
      <D2TopBar state={state} progress={progress} running={running} allDone={allDone} />
      <div className="d2-progress">
        <div className="d2-progress-track">
          <div className="d2-progress-fill" style={{ width: `${progress * 100}%` }}></div>
          {state.stages.map((s, i) => (
            <div key={s.id} className={`d2-progress-stage is-${s.status}`} style={{ left: `${(i / (state.stages.length - 1)) * 100}%` }}>
              <span className={`status-dot is-${s.status}`}></span>
              <span className="d2-progress-stagelabel">{s.label}</span>
            </div>
          ))}
        </div>
      </div>

      <div className="d2-body">
        <div className="d2-lanes">
          <div className="d2-lanes-head">
            <div className="d2-lane-id">#</div>
            <div className="d2-lane-element">claim element</div>
            <div className="d2-lane-flow">
              <span>retrieve</span>
              <span>analyze</span>
              <span>cite</span>
            </div>
            <div className="d2-lane-result">result</div>
          </div>
          {SCENARIO.elements.map((el, i) => (
            <D2Lane key={el.label} element={el} agent={agents[i]} index={i} progress={progress} />
          ))}
        </div>
        <D2RightRail state={state} agents={agents} />
      </div>
    </div>
  );
}

function D2TopBar({ state, progress, running, allDone }) {
  const eta = running ? Math.max(0, Math.ceil(15 * (1 - progress))) : 0;
  return (
    <div className="proto-topbar">
      <div className="proto-brand">
        <div className="proto-brand-mark">P</div>
        <span>Patent Charting Agent</span>
      </div>
      <div className="proto-doc">
        <strong>{SCENARIO.patent.title}</strong>
      </div>
      <div className="proto-spacer" />
      <span className="proto-eta">{Math.round(progress * 100)}%</span>
      {!allDone ? (
        <span className="proto-runstate">
          <span className="thinking-dots"><span></span><span></span><span></span></span>
          ~{eta}s remaining
        </span>
      ) : (
        <span className="proto-runstate is-done">✓ Complete</span>
      )}
      <button className="btn">Cancel</button>
    </div>
  );
}

function D2Lane({ element, agent, index, progress }) {
  const state = agent ? agent.state : "queued";
  const lastThought = agent && agent.thoughts.length ? agent.thoughts[agent.thoughts.length - 1] : null;
  const retrieveStatus = agent ? agent.tools.retrieve : "idle";
  const analyzeStatus = agent ? agent.tools.analyze : "idle";
  const hasResult = agent && agent.confidence;

  return (
    <div className={`d2-lane is-${state}`}>
      <div className="d2-lane-id">
        <span className={`status-dot is-${state}`}></span>
        <span className="d2-lane-num">{element.label}</span>
      </div>
      <div className="d2-lane-element">
        <div className="d2-lane-elementtext">{element.text}</div>
        {lastThought && state === "running" && (
          <div className="d2-lane-thought">
            <span className="shimmer">{lastThought.text}</span>
            <span className="stream-caret"></span>
          </div>
        )}
      </div>
      <div className="d2-lane-flow">
        <D2Segment label="retrieve" status={retrieveStatus} detail={agent && agent.hits.length ? `${agent.hits.length} passages` : null} />
        <div className={`d2-flow-conn ${retrieveStatus === "completed" ? "is-active" : ""}`}></div>
        <D2Segment label="analyze" status={analyzeStatus} detail={null} />
        <div className={`d2-flow-conn ${analyzeStatus === "completed" ? "is-active" : ""}`}></div>
        <D2Segment label="cite" status={hasResult ? "completed" : "idle"} detail={null} />
      </div>
      <div className="d2-lane-result">
        {hasResult ? (
          <div className="d2-result-chip fade-up">
            <span className={`conf is-${agent.confidence}`}>{agent.confidence}</span>
            {agent.selected ? (
              <div className="d2-result-cite">
                <strong>{agent.selected.standard}</strong>
                <span>{agent.selected.section}</span>
              </div>
            ) : (
              <span className="d2-result-nomatch">no match — review</span>
            )}
          </div>
        ) : state === "running" ? (
          <span className="d2-result-pending"><span className="thinking-dots"><span></span><span></span><span></span></span></span>
        ) : (
          <span className="d2-result-pending">—</span>
        )}
      </div>
    </div>
  );
}

function D2Segment({ label, status, detail }) {
  return (
    <div className={`d2-segment is-${status}`}>
      <span className={`status-dot is-${status}`}></span>
      <span className="d2-segment-label">{label}</span>
      {detail && <span className="d2-segment-detail">{detail}</span>}
    </div>
  );
}

function D2RightRail({ state, agents }) {
  // Build a flat thought log
  const ref = useRefD2();
  const thoughts = [];
  agents.forEach((a, i) => {
    if (!a) return;
    a.thoughts.forEach(t => thoughts.push({ agent: i + 1, label: a.element_label, text: t.text, at: t.at }));
  });
  thoughts.sort((a, b) => a.at - b.at);

  useEffectD2(() => {
    if (ref.current) ref.current.scrollTop = ref.current.scrollHeight;
  }, [thoughts.length]);

  // Find selected agent — last running or last completed
  const focused = agents.slice().reverse().find(a => a && a.hits.length) || agents.find(a => a && a.hits.length);

  return (
    <div className="d2-rail">
      <div className="d2-rail-section">
        <div className="d2-rail-head">
          <span>Reasoning stream</span>
          <span className="d1-side-count">{thoughts.length}</span>
        </div>
        <div className="d2-thoughts" ref={ref}>
          {thoughts.length === 0 && <div className="d1-side-empty">Waiting for sub-agents to emit thoughts…</div>}
          {thoughts.map((t, i) => (
            <div key={i} className="d2-thought-item fade-up">
              <span className="d2-thought-agent">a{String(t.agent).padStart(2, "0")}</span>
              <span className="d2-thought-label">{t.label}</span>
              <span className="d2-thought-text">{t.text}</span>
            </div>
          ))}
        </div>
      </div>

      <div className="d2-rail-section">
        <div className="d2-rail-head">
          <span>Top retrieval</span>
          <span className="d1-side-count">{focused ? focused.element_label : "—"}</span>
        </div>
        <div className="d2-retrieval">
          {focused ? (
            focused.hits.slice(0, 5).map((h, i) => {
              const isSelected = focused.selected && h.section === focused.selected.section;
              return (
                <div key={i} className={`d2-hit ${isSelected ? "is-selected" : ""}`}>
                  <span className="d1-hit-rank">{i + 1}</span>
                  <div className="d1-hit-body">
                    <div className="d1-hit-cite"><strong>{h.standard}</strong> {h.section}</div>
                    <div className="d1-hit-title">{h.title}</div>
                  </div>
                  <span className="d1-hit-score">{h.score.toFixed(2)}</span>
                </div>
              );
            })
          ) : (
            <div className="d1-side-empty">No retrieval yet.</div>
          )}
        </div>
      </div>
    </div>
  );
}

window.D2Mission = D2Mission;
