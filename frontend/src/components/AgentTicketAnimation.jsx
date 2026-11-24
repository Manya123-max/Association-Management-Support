import React from 'react';

/**
 * AgentTicketAnimation Component
 * 
 * Interactive, animated autonomous execution arena matching the original design:
 * Inbound Ticket Intake ──► Specialist Robot Agent ──► Verified Output Queue
 */
export function AgentTicketAnimation({ latestRun, runningRuns = 0, onSelectRun, allRuns = [] }) {
  // Determine current active operational state from real backend
  // Only enter SOLVING mode if a ticket is actively running right now
  const isRealRunActive = latestRun && latestRun.status === 'running';
  const isRealRunAwaiting = latestRun && (latestRun.status === 'awaiting_approval' || latestRun.status === 'PENDING_APPROVAL');
  const isRealRunFailed = latestRun && (latestRun.status === 'error' || latestRun.status === 'failed');
  const isRealRunCompleted = latestRun && latestRun.status === 'completed' && latestRun.ticket_id !== 'KAN-5';

  // Unified status: 'SOLVING' | 'SOLVED' | 'ERROR' | 'AWAITING' | 'IDLE'
  let currentState = 'IDLE';
  if (isRealRunActive) {
    currentState = 'SOLVING';
  } else if (isRealRunAwaiting) {
    currentState = 'AWAITING';
  } else if (isRealRunFailed) {
    currentState = 'ERROR';
  } else if (isRealRunCompleted) {
    currentState = 'SOLVED';
  }

  // Active ticket metadata:
  // When in IDLE / Standby mode, use the canonical KAN-5 exemplar from original design
  const standbyTicket = {
    ticket_id: 'KAN-5',
    summary: 'Assign Permission Set "Sales Manager" to user Deborah Palmer',
    agent_type: 'IdentityAccessAgent',
    salesforce_id: '0PS8b00000042XAAA',
    tool_used: 'salesforce.assign_permission_set',
    duration_ms: 1900,
    status: 'waiting',
    priority: 'High'
  };

  const activeTicket = (currentState === 'IDLE' || !latestRun)
    ? standbyTicket
    : {
        ticket_id: latestRun.ticket_id || 'KAN-5',
        summary: latestRun.summary || 'Assign Permission Set "Sales Manager" to user Deborah Palmer',
        agent_type: latestRun.agent_type || 'IdentityAccessAgent',
        salesforce_id: latestRun.salesforce_id || '0PS8b00000042XAAA',
        tool_used: latestRun.tool_used || 'salesforce.assign_permission_set',
        duration_ms: latestRun.duration_ms || 1900,
        status: latestRun.status || 'waiting',
        priority: latestRun.priority || 'High',
        error_message: latestRun.error || latestRun.error_message || null
      };

  // Pipeline step label resolution
  const stepLabels = [
    'Ingesting Jira Ticket',
    'Extracting Scope & SObjects',
    '3-Basis Scoring Reasoning',
    'Building Execution DAG',
    'Authenticating Salesforce',
    'Executing Salesforce Mutation',
    'Verifying Record Writeback',
    'Publishing Audit Resolution'
  ];

  const currentStepNum = latestRun?.current_step != null 
    ? latestRun.current_step + 1 
    : (currentState === 'SOLVED' ? 8 : (currentState === 'SOLVING' ? 4 : 1));

  return (
    <div className="bg-surface-container-lowest p-6 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col gap-6 overflow-hidden">
      
      {/* Top Header & Status Indicator */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-3 border-b border-outline-variant/15">
        <div className="flex items-center gap-3">
          {/* Prominent Left Circle Dot */}
          <div className="w-2.5 h-2.5 rounded-full bg-indigo-600 shrink-0"></div>
          <div>
            <h2 className="text-lg font-bold text-on-surface flex items-center gap-2.5">
              <span>Autonomous Agent Execution Engine</span>
              <span className={`text-[10px] font-mono uppercase px-2.5 py-0.5 rounded font-bold border ${
                currentState === 'SOLVING'
                  ? 'bg-blue-500/10 text-blue-600 border-blue-500/30'
                  : currentState === 'SOLVED'
                  ? 'bg-emerald-500/10 text-emerald-700 border-emerald-500/30'
                  : currentState === 'ERROR'
                  ? 'bg-red-500/10 text-red-600 border-red-500/30'
                  : currentState === 'AWAITING'
                  ? 'bg-amber-500/10 text-amber-600 border-amber-500/30'
                  : 'bg-slate-100 text-slate-700 border-slate-300'
              }`}>
                {currentState === 'SOLVING' ? '⚡ Actively Resolving' :
                 currentState === 'SOLVED' ? '✓ Resolved & Verified' :
                 currentState === 'ERROR' ? '✕ Resolution Blocked' :
                 currentState === 'AWAITING' ? '⚠️ Gated Approval' : '• IDLE / STANDBY'}
              </span>
            </h2>
            <p className="text-xs text-on-surface-variant mt-0.5">
              Live automated pipeline: watching inbound Jira tickets, executing specialist mutations, and verifying Salesforce writebacks.
            </p>
          </div>
        </div>
      </div>

      {/* =========================================================================
          THE MAIN ANIMATED ARENA: INTAKE QUEUE ──► ROBOT AGENT ──► RESOLVED TRAY
         ========================================================================= */}
      <div className="relative w-full rounded-2xl bg-gradient-to-b from-slate-50/90 to-slate-100/60 p-6 border border-slate-200/80 overflow-hidden min-h-[340px] flex flex-col justify-between">
        
        {/* Stage Grid: Left (Intake), Center (Agent), Right (Output) */}
        <div className="relative z-10 grid grid-cols-1 lg:grid-cols-12 gap-6 items-center my-auto py-2">
          
          {/* =============================================================
              STAGE 1: INCOMING TICKETS CONVEYOR (LEFT - 4 COLS)
             ============================================================= */}
          <div className="lg:col-span-4 flex flex-col items-center lg:items-start gap-3">
            <div className="flex items-center gap-2">
              <span className="material-symbols-outlined text-slate-600 text-sm">move_to_inbox</span>
              <span className="text-xs font-mono font-bold uppercase tracking-wider text-slate-700">
                Inbound Ticket Intake
              </span>
            </div>

            {/* Inbound Ticket Card - Vintage Retro Ticket Stub */}
            <div
              className={`ticket w-full max-w-sm transition-all duration-500 relative select-none ${
                currentState === 'SOLVING'
                  ? 'ticket-solving ring-2 ring-blue-500/30'
                  : ''
              }`}
            >
              {/* Corner Circular Notch Cutouts */}
              <div className="ticket-edge-top-left"></div>
              <div className="ticket-edge-top-right"></div>
              <div className="ticket-edge-bottom-left"></div>
              <div className="ticket-edge-bottom-right"></div>

              {/* Clean Single Side Notches */}
              <div className="ticket-punches"></div>
              <div className="ticket-punches-right"></div>

              {/* Inner Framed Box with Dashed Border */}
              <div className="ticket-inner">
                {/* Headline: Ticket Key + Priority */}
                <div className="flex items-center justify-between pb-1">
                  <div className="flex items-center gap-1.5 font-mono font-extrabold text-sm text-slate-800">
                    <svg className="w-4 h-4 text-blue-600 shrink-0" viewBox="0 0 24 24" fill="currentColor">
                      <path d="M11.53 2c0 2.4 1.97 4.35 4.35 4.35h1.78v1.7c0 2.4 1.94 4.34 4.34 4.35V2.84a.84.84 0 0 0-.84-.84H11.53zM6.77 6.8a4.36 4.36 0 0 0 4.34 4.34h1.8v1.72a4.36 4.36 0 0 0 4.34 4.35V7.63a.84.84 0 0 0-.83-.83H6.77zM2 11.6a4.36 4.36 0 0 0 4.34 4.34h1.8v1.72a4.35 4.35 0 0 0 4.35 4.34v-9.56a.84.84 0 0 0-.84-.84H2z" />
                    </svg>
                    <span>{activeTicket.ticket_id}</span>
                  </div>
                  <span className="text-[9px] font-mono uppercase font-bold tracking-wider px-2 py-0.5 rounded bg-amber-500/10 text-amber-700 border border-amber-500/30">
                    Priority High
                  </span>
                </div>

                {/* Decorative Star Rule */}
                <div className="ticket-star">
                  <span className="ticket-star-icon">★</span>
                </div>

                {/* Main Body Description */}
                <div className="flex flex-col justify-center flex-1 py-1.5">
                  <p className="text-xs font-semibold text-slate-700 leading-relaxed text-left">
                    {activeTicket.summary}
                  </p>
                </div>
              </div>
            </div>

            {/* Conveyor Track Lights / 5 Segments */}
            <div className="w-full max-w-sm flex items-center gap-1.5 pt-1 px-2">
              {[0, 1, 2, 3, 4].map((dot) => (
                <div
                  key={dot}
                  className={`h-1 flex-1 rounded-full transition-all duration-300 ${
                    currentState === 'SOLVING' 
                      ? 'bg-blue-500 animate-pulse' 
                      : 'bg-slate-200'
                  }`}
                  style={{ animationDelay: `${dot * 150}ms` }}
                ></div>
              ))}
            </div>
          </div>

          {/* =============================================================
              STAGE 2: THE SMALL ROBOT AGENT CHARACTER (CENTER - 4 COLS)
             ============================================================= */}
          <div className="lg:col-span-4 flex flex-col items-center justify-center relative py-2">
            
            {/* Holographic Step HUD Floating Above Agent */}
            <div className={`mb-3 px-4 py-1.5 rounded-full border shadow-xs transition-all duration-500 flex items-center gap-2 text-xs font-mono font-semibold ${
              currentState === 'SOLVING' 
                ? 'bg-blue-50 border-blue-200 text-blue-600 animate-pulse' :
              currentState === 'SOLVED' 
                ? 'bg-emerald-50 border-emerald-200 text-emerald-700' :
              currentState === 'ERROR' 
                ? 'bg-red-50 border-red-200 text-red-600' :
              currentState === 'AWAITING'
                ? 'bg-amber-50 border-amber-200 text-amber-700' :
                'bg-blue-100/70 border-blue-200/80 text-blue-950'
            }`}>
              <span className="material-symbols-outlined text-base">
                {currentState === 'SOLVING' ? 'hourglass_top' :
                 currentState === 'SOLVED' ? 'verified' :
                 currentState === 'ERROR' ? 'report_problem' :
                 currentState === 'AWAITING' ? 'shield' : 'smart_toy'}
              </span>
              <span>
                {currentState === 'SOLVING' ? `Step ${currentStepNum}/8: ${stepLabels[currentStepNum - 1] || 'Processing...'}` :
                 currentState === 'SOLVED' ? `All 8 Steps Completed — Validated in Salesforce` :
                 currentState === 'ERROR' ? `Execution Halted: ${activeTicket.error_message || 'Policy Guardrail Block'}` :
                 currentState === 'AWAITING' ? `Waiting for Human Permission Sign-Off` :
                 'Agent Pool Ready – Standing by for Next Inbound Ticket'}
              </span>
            </div>

            {/* THE ROBOT AGENT SVG CHARACTER */}
            <div className="relative group cursor-pointer" title={`Active Specialist Agent: ${activeTicket.specialist_agent || activeTicket.agent_type || 'IdentityAccessAgent'}`}>
              
              {/* Outer Energy Ambient Glow */}
              <div className={`absolute -inset-4 rounded-full filter blur-xl transition-all duration-700 pointer-events-none ${
                currentState === 'SOLVING'
                  ? 'bg-blue-500/30 animate-pulse'
                  : currentState === 'SOLVED'
                  ? 'bg-emerald-400/25'
                  : currentState === 'ERROR'
                  ? 'bg-red-500/25'
                  : 'bg-indigo-400/20'
              }`}></div>

              {/* The Agent Avatar Canvas */}
              <div className="relative z-10 w-36 h-36 flex items-center justify-center transition-transform duration-500 hover:scale-105">
                <svg
                  viewBox="0 0 160 160"
                  className="w-full h-full drop-shadow-md overflow-visible"
                  style={{
                    animation: currentState === 'SOLVING' ? 'agentBob 1.8s ease-in-out infinite' : 'agentFloat 3s ease-in-out infinite'
                  }}
                >
                  <defs>
                    <linearGradient id="bodyGrad" x1="0%" y1="0%" x2="100%" y2="100%">
                      <stop offset="0%" stopColor="#4f46e5" />
                      <stop offset="100%" stopColor="#312e81" />
                    </linearGradient>
                    <linearGradient id="visorGrad" x1="0%" y1="0%" x2="0%" y2="100%">
                      <stop offset="0%" stopColor="#0f172a" />
                      <stop offset="100%" stopColor="#1e293b" />
                    </linearGradient>
                    <linearGradient id="coreGrad" x1="0%" y1="0%" x2="100%" y2="100%">
                      <stop offset="0%" stopColor={currentState === 'SOLVED' ? '#10b981' : currentState === 'ERROR' ? '#ef4444' : '#38bdf8'} />
                      <stop offset="100%" stopColor={currentState === 'SOLVED' ? '#047857' : currentState === 'ERROR' ? '#b91c1c' : '#0369a1'} />
                    </linearGradient>
                    <filter id="glow" x="-20%" y="-20%" width="140%" height="140%">
                      <feGaussianBlur stdDeviation="3" result="blur" />
                      <feComposite in="SourceGraphic" in2="blur" operator="over" />
                    </filter>
                  </defs>

                  {/* Antenna & Beacon Light */}
                  <line x1="80" y1="26" x2="80" y2="42" stroke="#6366f1" strokeWidth="4" strokeLinecap="round" />
                  <circle
                    cx="80"
                    cy="24"
                    r="6"
                    fill={currentState === 'SOLVED' ? '#34d399' : currentState === 'ERROR' ? '#f87171' : currentState === 'SOLVING' ? '#38bdf8' : '#818cf8'}
                    filter="url(#glow)"
                    className={currentState === 'SOLVING' ? 'animate-pulse' : ''}
                  />

                  {/* Robotic Floating Ears / Sensor Pods */}
                  <rect x="24" y="58" width="8" height="24" rx="4" fill="#4338ca" />
                  <rect x="128" y="58" width="8" height="24" rx="4" fill="#4338ca" />

                  {/* Robot Head Chassis */}
                  <rect x="30" y="40" width="100" height="60" rx="20" fill="url(#bodyGrad)" stroke="#6366f1" strokeWidth="2.5" />

                  {/* Glass Visor Screen */}
                  <rect x="42" y="52" width="76" height="36" rx="12" fill="url(#visorGrad)" stroke="#334155" strokeWidth="1.5" />

                  {/* VISOR EYES - Dynamic Expressions based on backend state */}
                  {currentState === 'SOLVED' ? (
                    // Happy Crescent Eyes (^ ^)
                    <g stroke="#34d399" strokeWidth="3" strokeLinecap="round" fill="none" filter="url(#glow)">
                      <path d="M 54 72 Q 62 60 70 72" />
                      <path d="M 90 72 Q 98 60 106 72" />
                    </g>
                  ) : currentState === 'ERROR' ? (
                    // Warning Alert Eyes (X X)
                    <g stroke="#f87171" strokeWidth="3" strokeLinecap="round" filter="url(#glow)">
                      <line x1="56" y1="64" x2="68" y2="74" />
                      <line x1="68" y1="64" x2="56" y2="74" />
                      <line x1="92" y1="64" x2="104" y2="74" />
                      <line x1="104" y1="64" x2="92" y2="74" />
                    </g>
                  ) : currentState === 'SOLVING' ? (
                    // Laser Scanning Bar moving across Visor
                    <g>
                      <circle cx="58" cy="70" r="5" fill="#38bdf8" filter="url(#glow)" />
                      <circle cx="102" cy="70" r="5" fill="#38bdf8" filter="url(#glow)" />
                      <rect x="46" y="68" width="68" height="3" rx="1.5" fill="#38bdf8" opacity="0.8" filter="url(#glow)">
                        <animate attributeName="x" values="46;86;46" dur="1.2s" repeatCount="indefinite" />
                        <animate attributeName="width" values="16;28;16" dur="1.2s" repeatCount="indefinite" />
                      </rect>
                    </g>
                  ) : (
                    // Normal Standby Eyes (Soft Cyan Dots)
                    <g fill="#38bdf8" filter="url(#glow)">
                      <circle cx="58" cy="70" r="5" />
                      <circle cx="102" cy="70" r="5" />
                    </g>
                  )}

                  {/* Articulated Body / Torso */}
                  <rect x="46" y="104" width="68" height="42" rx="14" fill="url(#bodyGrad)" stroke="#6366f1" strokeWidth="2" />

                  {/* Chest Holographic Reactor Core */}
                  <circle
                    cx="80"
                    cy="125"
                    r="12"
                    fill="url(#coreGrad)"
                    stroke="#ffffff"
                    strokeWidth="1.5"
                    filter="url(#glow)"
                  />
                  <circle
                    cx="80"
                    cy="125"
                    r="6"
                    fill="#ffffff"
                    opacity="0.85"
                  />

                  {/* Left Robotic Arm */}
                  <g stroke="#6366f1" strokeWidth="5" strokeLinecap="round" fill="none">
                    <path d={currentState === 'SOLVING' ? "M 46 112 Q 22 105 16 118" : "M 46 114 Q 30 120 28 132"} />
                    <circle cx={currentState === 'SOLVING' ? "16" : "28"} cy={currentState === 'SOLVING' ? "118" : "132"} r="4" fill="#a5b4fc" />
                  </g>

                  {/* Right Robotic Arm */}
                  <g stroke="#6366f1" strokeWidth="5" strokeLinecap="round" fill="none">
                    <path d={currentState === 'SOLVED' ? "M 114 112 Q 138 105 144 118" : "M 114 114 Q 130 120 132 132"} />
                    <circle cx={currentState === 'SOLVED' ? "144" : "132"} cy={currentState === 'SOLVED' ? "118" : "132"} r="4" fill="#a5b4fc" />
                  </g>

                  {/* Hover Ion Thruster Exhaust Flame */}
                  <ellipse
                    cx="80"
                    cy="150"
                    rx={currentState === 'SOLVING' ? "14" : "9"}
                    ry="5"
                    fill={currentState === 'SOLVED' ? '#34d399' : '#38bdf8'}
                    opacity="0.75"
                    filter="url(#glow)"
                  />
                </svg>
              </div>

              {/* Agent Role Badge */}
              <div className="text-center mt-2">
                <span className="font-mono text-[11px] font-extrabold text-secondary bg-surface-container px-2.5 py-0.5 rounded-full border border-outline-variant/30">
                  {activeTicket.specialist_agent || activeTicket.agent_type || 'IdentityAccessAgent'}
                </span>
              </div>
            </div>

            {/* Active Live Progress Bar (ONLY during Solving) */}
            {currentState === 'SOLVING' && (
              <div className="w-full max-w-xs mt-3 flex flex-col gap-1">
                <div className="flex justify-between text-[10px] font-mono font-bold text-on-surface-variant">
                  <span>Executing Pipeline...</span>
                  <span className="text-blue-500 font-extrabold">{`Step ${currentStepNum} of 8`}</span>
                </div>
                <div className="w-full bg-slate-200 h-2 rounded-full overflow-hidden border border-outline-variant/20">
                  <div
                    className="bg-gradient-to-r from-blue-500 to-indigo-500 h-full rounded-full transition-all duration-300"
                    style={{ width: `${Math.min(100, Math.round((currentStepNum / 8) * 100))}%` }}
                  ></div>
                </div>
              </div>
            )}
          </div>

          {/* =============================================================
              STAGE 3: RESOLVED / VERIFIED TICKET DISCHARGE (RIGHT - 4 COLS)
             ============================================================= */}
          <div className="lg:col-span-4 flex flex-col items-center lg:items-end gap-3">
            <div className="flex items-center gap-2">
              <span className="text-xs font-mono font-bold uppercase tracking-wider text-slate-700">
                Verified Output Queue
              </span>
              <span className="material-symbols-outlined text-emerald-600 text-sm">check_circle</span>
            </div>

            {/* Resolved Ticket Card - Vintage Retro Ticket Stub */}
            <div
              className={`ticket w-full max-w-sm transition-all duration-500 relative select-none ${
                currentState === 'SOLVED'
                  ? 'ticket-solved ring-2 ring-emerald-500/30'
                  : currentState === 'ERROR'
                  ? 'ticket-error ring-2 ring-red-500/30'
                  : 'ticket-idle'
              }`}
            >
              {/* Corner Circular Notch Cutouts */}
              <div className="ticket-edge-top-left"></div>
              <div className="ticket-edge-top-right"></div>
              <div className="ticket-edge-bottom-left"></div>
              <div className="ticket-edge-bottom-right"></div>

              {/* Clean Single Side Notches */}
              <div className="ticket-punches"></div>
              <div className="ticket-punches-right"></div>

              {/* Inner Framed Box with Dashed Border */}
              <div className="ticket-inner">
                {/* Headline: Ticket Key + Status */}
                <div className="flex items-center justify-between pb-1">
                  <div className="flex items-center gap-1.5 font-mono font-extrabold text-sm text-slate-800">
                    <span className="material-symbols-outlined text-emerald-600 text-base">check_circle</span>
                    <span>{activeTicket.ticket_id}</span>
                  </div>
                  <span
                    className={`text-[9px] font-mono uppercase font-bold tracking-wider px-2 py-0.5 rounded border ${
                      currentState === 'SOLVED'
                        ? 'bg-emerald-500/10 text-emerald-700 border-emerald-500/30'
                        : currentState === 'ERROR'
                        ? 'bg-red-500/10 text-red-700 border-red-500/30'
                        : 'bg-slate-100 text-slate-600 border-slate-300'
                    }`}
                  >
                    {currentState === 'SOLVED'
                      ? '✓ Resolved'
                      : currentState === 'ERROR'
                      ? '✕ Failed'
                      : 'Waiting'}
                  </span>
                </div>

                {/* Decorative Star Rule */}
                <div className="ticket-star">
                  <span className="ticket-star-icon">★</span>
                </div>

                {/* Main Body Details */}
                <div className="flex flex-col justify-center flex-1 py-1.5">
                  <div className="space-y-1.5 text-left">
                    <p className="text-[11px] font-mono text-slate-600 flex items-center justify-between">
                      <span className="text-slate-400">Salesforce ID:</span>
                      <span
                        className={`font-bold ${
                          currentState === 'SOLVED'
                            ? 'text-emerald-600'
                            : 'text-slate-700'
                        }`}
                      >
                        {activeTicket.salesforce_id || '0PS8b00000042XAAA'}
                      </span>
                    </p>
                    <p className="text-[11px] font-mono text-slate-600 flex items-center justify-between">
                      <span className="text-slate-400">Execution:</span>
                      <span className="text-slate-700 font-semibold">
                        {activeTicket.duration_ms
                          ? `${(activeTicket.duration_ms / 1000).toFixed(1)}s`
                          : '1.9s'}
                      </span>
                    </p>
                  </div>
                </div>
              </div>
            </div>

            {/* Output Indicator Lights / 5 Segments */}
            <div className="w-full max-w-sm flex items-center gap-1.5 pt-1 px-2">
              {[0, 1, 2, 3, 4].map((dot) => (
                <div
                  key={dot}
                  className={`h-1 flex-1 rounded-full transition-all duration-300 ${
                    currentState === 'SOLVED' 
                      ? 'bg-emerald-500' 
                      : currentState === 'ERROR'
                      ? 'bg-red-400'
                      : 'bg-slate-200'
                  }`}
                ></div>
              ))}
            </div>
          </div>
        </div>

        {/* =========================================================================
            DYNAMIC BOTTOM NOTIFICATION BANNER (SUCCESS / ERROR / LIVE STEP / IDLE)
           ========================================================================= */}
        <div className="mt-4 pt-4 border-t border-slate-200/60">
          {currentState === 'SOLVED' ? (
            // SUCCESS BANNER
            <div className="bg-emerald-500/10 border border-emerald-500/30 rounded-xl p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 animate-in fade-in duration-300">
              <div className="flex items-center gap-3.5">
                <div className="w-10 h-10 rounded-full bg-emerald-500/20 border border-emerald-500/40 text-emerald-400 flex items-center justify-center font-bold text-xl shrink-0">
                  <span className="material-symbols-outlined text-2xl">check_circle</span>
                </div>
                <div>
                  <h4 className="text-sm font-extrabold text-emerald-700">
                    Autonomous Execution Verified for Ticket {activeTicket.ticket_id}
                  </h4>
                  <p className="text-xs text-on-surface-variant mt-0.5">
                    Mutation executed by <span className="font-semibold text-secondary">{activeTicket.specialist_agent || activeTicket.agent_type || 'IdentityAccessAgent'}</span> | Verified Record ID: <span className="font-mono text-emerald-400 font-bold">{activeTicket.salesforce_id || '0PS8b00000042XAAA'}</span> | Duration: {(activeTicket.duration_ms / 1000 || 1.8).toFixed(1)}s
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-2 self-end sm:self-center">
                <span className="text-[11px] font-mono text-emerald-700 font-bold px-2 py-1 rounded bg-emerald-500/10 border border-emerald-500/30">
                  Zero Human Touch
                </span>
              </div>
            </div>
          ) : currentState === 'ERROR' ? (
            // ERROR BANNER
            <div className="bg-red-500/10 border border-red-500/30 rounded-xl p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 animate-in fade-in duration-300">
              <div className="flex items-center gap-3.5">
                <div className="w-10 h-10 rounded-full bg-red-500/20 border border-red-500/40 text-red-500 flex items-center justify-center font-bold text-xl shrink-0">
                  <span className="material-symbols-outlined text-2xl">error</span>
                </div>
                <div>
                  <h4 className="text-sm font-extrabold text-red-600">
                    Ticket {activeTicket.ticket_id} Resolution Failed in Backend Execution
                  </h4>
                  <p className="text-xs text-red-600/90 mt-0.5">
                    {activeTicket.error_message || 'Salesforce API mutation rejected or policy guardrail violation detected. Ticket safely escalated to Human Engineering Queue.'}
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-2 self-end sm:self-center">
                <span className="text-[11px] font-mono text-red-600 font-bold px-2.5 py-1 rounded bg-red-500/15 border border-red-500/30">
                  Escalated to Tier 3
                </span>
              </div>
            </div>
          ) : currentState === 'AWAITING' ? (
            // WARNING GATE / APPROVAL BANNER
            <div className="bg-amber-500/10 border border-amber-500/30 rounded-xl p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 animate-in fade-in duration-300">
              <div className="flex items-center gap-3.5">
                <div className="w-10 h-10 rounded-full bg-amber-500/20 border border-amber-500/40 text-amber-500 flex items-center justify-center font-bold text-xl shrink-0">
                  <span className="material-symbols-outlined text-2xl">shield</span>
                </div>
                <div>
                  <h4 className="text-sm font-extrabold text-amber-600">
                    Warning Gate Activated: Human Permission Required for {activeTicket.ticket_id}
                  </h4>
                  <p className="text-xs text-on-surface-variant mt-0.5">
                    Agent constructed resolution plan with DDL mutations or elevated permissions. Waiting for one-click human authorization before applying in Salesforce.
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-2 self-end sm:self-center">
                <span className="text-[11px] font-mono text-amber-600 font-bold px-2.5 py-1 rounded bg-amber-500/15 border border-amber-500/30 animate-pulse">
                  Approval Modal Open
                </span>
              </div>
            </div>
          ) : currentState === 'SOLVING' ? (
            // IN PROGRESS / SOLVING BANNER
            <div className="bg-blue-500/10 border border-blue-500/30 rounded-xl p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 animate-in fade-in duration-300">
              <div className="flex items-center gap-3.5">
                <div className="w-10 h-10 rounded-full bg-blue-500/20 border border-blue-500/40 text-blue-500 flex items-center justify-center font-bold text-xl shrink-0 animate-spin">
                  <span className="material-symbols-outlined text-2xl">sync</span>
                </div>
                <div>
                  <h4 className="text-sm font-extrabold text-blue-600">
                    Agent Actively Solving Ticket {activeTicket.ticket_id} in Backend...
                  </h4>
                  <p className="text-xs text-on-surface-variant mt-0.5">
                    Executing Step {currentStepNum} of 8: <span className="font-semibold text-secondary">{stepLabels[currentStepNum - 1] || 'Processing'}</span> | Target System: Salesforce REST API
                  </p>
                </div>
              </div>
              <span className="text-[11px] font-mono text-blue-600 font-bold px-2.5 py-1 rounded bg-blue-500/15 border border-blue-500/30">
                Live Mutating Org
              </span>
            </div>
          ) : (
            // IDLE / STANDBY BANNER - Matches Original Design Exactly
            <div className="bg-blue-50/80 border border-blue-100/80 rounded-xl p-3.5 flex items-center justify-between text-xs text-slate-700">
              <div className="flex items-center gap-2.5">
                <span className="w-2.5 h-2.5 rounded-full bg-indigo-600"></span>
                <span>Agent Swarm Standby: All queues synchronized with Jira Cloud &amp; Salesforce CRM.</span>
              </div>
              <span className="font-mono text-[11px] font-semibold text-blue-600">
                Autonomous Engine Active
              </span>
            </div>
          )}
        </div>
      </div>

      {/* Embedded CSS for Exact Ticket Cutouts & Animations */}
      <style>{`
        /* Clean Ticket Card Base */
        .ticket {
          --ticket-border: #334155;
          --ticket-inner-border: rgba(100, 116, 139, 0.4);
          background: #ffffff;
          box-shadow: inset 0 0 0 2.5px var(--ticket-border), 0 4px 14px -2px rgba(15, 23, 42, 0.06);
          position: relative;
          overflow: hidden;
          border-radius: 0.65rem;
          min-height: 165px;
        }

        .ticket.ticket-solving {
          --ticket-border: #2563eb;
          --ticket-inner-border: rgba(37, 99, 235, 0.45);
          box-shadow: inset 0 0 0 2.5px #2563eb, 0 0 16px rgba(37, 99, 235, 0.18);
        }

        .ticket.ticket-solved {
          --ticket-border: #059669;
          --ticket-inner-border: rgba(5, 150, 105, 0.45);
          box-shadow: inset 0 0 0 2.5px #059669;
        }

        .ticket.ticket-error {
          --ticket-border: #dc2626;
          --ticket-inner-border: rgba(220, 38, 38, 0.45);
          box-shadow: inset 0 0 0 2.5px #dc2626;
        }

        .ticket.ticket-idle {
          --ticket-border: #475569;
          --ticket-inner-border: rgba(148, 163, 184, 0.45);
        }

        /* 4 Corner Cutouts */
        [class*="ticket-edge"] {
          background: #f8fafc;
          border: 2.5px solid var(--ticket-border);
          border-radius: 50%;
          height: 1.6rem;
          width: 1.6rem;
          position: absolute;
          z-index: 3;
        }

        .ticket-edge-top-left {
          top: -0.8rem;
          left: -0.8rem;
        }

        .ticket-edge-top-right {
          top: -0.8rem;
          right: -0.8rem;
        }

        .ticket-edge-bottom-left {
          bottom: -0.8rem;
          left: -0.8rem;
        }

        .ticket-edge-bottom-right {
          bottom: -0.8rem;
          right: -0.8rem;
        }

        /* Clean Single Side Semi-Circle Notches */
        .ticket-punches,
        .ticket-punches-right {
          background: #f8fafc;
          border: 2.5px solid var(--ticket-border);
          border-radius: 50%;
          height: 1.35rem;
          width: 1.35rem;
          position: absolute;
          top: calc(50% - 0.675rem);
          z-index: 3;
        }

        .ticket-punches {
          left: -0.75rem;
        }

        .ticket-punches-right {
          right: -0.75rem;
        }

        /* Inner Ticket Frame with Crisp Dashed Border */
        .ticket-inner {
          margin: 0.75rem 1.15rem;
          padding: 0.75rem 0.85rem;
          border-radius: 0.4rem;
          border: 1.5px dashed var(--ticket-inner-border);
          position: relative;
          z-index: 2;
          background: #ffffff;
          min-height: 135px;
          display: flex;
          flex-direction: column;
          justify-content: space-between;
        }

        /* Star Divider */
        .ticket-star {
          background: linear-gradient(to right, transparent 15%, var(--ticket-border) 50%, transparent 85%);
          background-position: 0 50%;
          background-repeat: no-repeat;
          background-size: 100% 1px;
          height: 0.9rem;
          width: 100%;
          display: flex;
          align-items: center;
          justify-content: center;
          margin: 0.2rem 0;
          opacity: 0.5;
        }

        .ticket-star-icon {
          background: #ffffff;
          padding: 0 0.35rem;
          font-size: 0.65rem;
          color: var(--ticket-border);
          line-height: 1;
        }

        @keyframes agentFloat {
          0%, 100% {
            transform: translateY(0px) rotate(0deg);
          }
          50% {
            transform: translateY(-6px) rotate(1deg);
          }
        }
        @keyframes agentBob {
          0%, 100% {
            transform: translateY(0px) scale(1);
          }
          50% {
            transform: translateY(-4px) scale(1.02);
          }
        }
      `}</style>
    </div>
  );
}

export default AgentTicketAnimation;
