import React from 'react';

/**
 * AgentTicketAnimation Component
 * 
 * Replaces the static 8-step lifecycle pipeline with an interactive, animated agent
 * that ingests tickets from the queue, processes them through reasoning and Salesforce execution,
 * and outputs either a verified resolved ticket (success) or diagnostic escalation (error).
 */
export function AgentTicketAnimation({ latestRun, runningRuns, onSelectRun, allRuns = [] }) {
  // Determine current active operational state from real backend
  const isRealRunActive = latestRun && (latestRun.status === 'running' || runningRuns > 0);
  const isRealRunCompleted = latestRun && latestRun.status === 'completed';
  const isRealRunFailed = latestRun && (latestRun.status === 'error' || latestRun.status === 'failed');
  const isRealRunAwaiting = latestRun && (latestRun.status === 'awaiting_approval' || latestRun.status === 'PENDING_APPROVAL');

  // Unified status: 'SOLVING' | 'SOLVED' | 'ERROR' | 'AWAITING' | 'IDLE'
  let currentState = 'IDLE';
  if (isRealRunActive) {
    currentState = 'SOLVING';
  } else if (isRealRunCompleted) {
    currentState = 'SOLVED';
  } else if (isRealRunFailed) {
    currentState = 'ERROR';
  } else if (isRealRunAwaiting) {
    currentState = 'AWAITING';
  }

  // Active ticket metadata (from real backend run or fallback exemplar)
  const activeTicket = latestRun || {
    ticket_id: 'KAN-5',
    summary: 'Assign Permission Set "Sales Manager" to user Deborah Palmer',
    agent_type: 'IdentityAccessAgent',
    salesforce_id: '0PS8b00000042XAAA',
    tool_used: 'salesforce.assign_permission_set',
    duration_ms: 1850,
    status: 'completed',
    error_message: null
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
      
      {/* Hidden SVG with turbulent-displace filter for the Electric Border cards */}
      <svg className="absolute w-0 h-0 pointer-events-none" aria-hidden="true">
        <defs>
          <filter id="turbulent-displace" colorInterpolationFilters="sRGB" x="-20%" y="-20%" width="140%" height="140%">
            <feTurbulence type="turbulence" baseFrequency="0.02" numOctaves="10" result="noise1" seed="1" />
            <feOffset in="noise1" dx="0" dy="0" result="offsetNoise1">
              <animate attributeName="dy" values="700; 0" dur="6s" repeatCount="indefinite" calcMode="linear" />
            </feOffset>

            <feTurbulence type="turbulence" baseFrequency="0.02" numOctaves="10" result="noise2" seed="1" />
            <feOffset in="noise2" dx="0" dy="0" result="offsetNoise2">
              <animate attributeName="dy" values="0; -700" dur="6s" repeatCount="indefinite" calcMode="linear" />
            </feOffset>

            <feTurbulence type="turbulence" baseFrequency="0.02" numOctaves="10" result="noise1" seed="2" />
            <feOffset in="noise1" dx="0" dy="0" result="offsetNoise3">
              <animate attributeName="dx" values="490; 0" dur="6s" repeatCount="indefinite" calcMode="linear" />
            </feOffset>

            <feTurbulence type="turbulence" baseFrequency="0.02" numOctaves="10" result="noise2" seed="2" />
            <feOffset in="noise2" dx="0" dy="0" result="offsetNoise4">
              <animate attributeName="dx" values="0; -490" dur="6s" repeatCount="indefinite" calcMode="linear" />
            </feOffset>

            <feComposite in="offsetNoise1" in2="offsetNoise2" result="part1" />
            <feComposite in="offsetNoise3" in2="offsetNoise4" result="part2" />
            <feBlend in="part1" in2="part2" mode="color-dodge" result="combinedNoise" />

            <feDisplacementMap in="SourceGraphic" in2="combinedNoise" scale="30" xChannelSelector="R" yChannelSelector="B" />
          </filter>
        </defs>
      </svg>
      
      {/* Top Header & Real-Time Sync Indicator */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-3 border-b border-outline-variant/15">
        <div className="flex items-center gap-3">
          <div className="relative flex items-center justify-center">
            <div className={`w-3 h-3 rounded-full ${
              currentState === 'SOLVING' ? 'bg-blue-500 animate-ping' :
              currentState === 'SOLVED' ? 'bg-emerald-500' :
              currentState === 'ERROR' ? 'bg-red-500 animate-pulse' :
              currentState === 'AWAITING' ? 'bg-amber-500 animate-pulse' :
              'bg-secondary/60'
            }`}></div>
            <div className={`w-3 h-3 rounded-full absolute ${
              currentState === 'SOLVING' ? 'bg-blue-500' :
              currentState === 'SOLVED' ? 'bg-emerald-500' :
              currentState === 'ERROR' ? 'bg-red-500' :
              currentState === 'AWAITING' ? 'bg-amber-500' :
              'bg-secondary'
            }`}></div>
          </div>
          <div>
            <h2 className="text-lg font-bold text-on-surface flex items-center gap-2">
              Autonomous Agent Execution Engine
              <span className={`text-[10px] font-mono uppercase px-2 py-0.5 rounded font-bold border ${
                currentState === 'SOLVING' ? 'bg-blue-500/10 text-blue-500 border-blue-500/30' :
                currentState === 'SOLVED' ? 'bg-emerald-500/10 text-emerald-600 border-emerald-500/30' :
                currentState === 'ERROR' ? 'bg-red-500/10 text-red-600 border-red-500/30' :
                currentState === 'AWAITING' ? 'bg-amber-500/10 text-amber-600 border-amber-500/30' :
                'bg-surface-container-high text-on-surface-variant border-outline-variant/30'
              }`}>
                {currentState === 'SOLVING' ? '⚡ Actively Resolving' :
                 currentState === 'SOLVED' ? '✓ Resolved & Verified' :
                 currentState === 'ERROR' ? '✕ Resolution Blocked' :
                 currentState === 'AWAITING' ? '⚠️ Gated Approval' : '● Idle / Standby'}
              </span>
            </h2>
            <p className="text-xs text-on-surface-variant">
              Live automated pipeline: watching inbound Jira tickets, executing specialist mutations, and verifying Salesforce writebacks.
            </p>
          </div>
        </div>
      </div>

      {/* =========================================================================
          THE MAIN ANIMATED ARENA: INTAKE QUEUE ──► ROBOT AGENT ──► RESOLVED TRAY
         ========================================================================= */}
      <div className="relative w-full rounded-2xl bg-gradient-to-b from-surface-container-low/90 to-surface-container/60 p-6 border border-outline-variant/20 overflow-hidden min-h-[340px] flex flex-col justify-between">
        
        {/* Subtle Background Grid & Energy Conduits */}
        <div className="absolute inset-0 opacity-[0.03] pointer-events-none bg-[radial-gradient(#4648d4_1px,transparent_1px)] [background-size:16px_16px]"></div>
        
        {/* Stage Grid: Left (Intake), Center (Agent), Right (Output) */}
        <div className="relative z-10 grid grid-cols-1 lg:grid-cols-12 gap-6 items-center my-auto py-2">
          
          {/* =============================================================
              STAGE 1: INCOMING TICKETS CONVEYOR (LEFT - 3 COLS)
             ============================================================= */}
          <div className="lg:col-span-3 flex flex-col items-center lg:items-start gap-3">
            <div className="flex items-center gap-2">
              <span className="material-symbols-outlined text-secondary text-sm">move_to_inbox</span>
              <span className="text-xs font-mono font-bold uppercase tracking-wider text-on-surface-variant">
                Inbound Ticket Intake
              </span>
            </div>

            {/* Electric Border Inbound Ticket Card */}
            <div 
              className={`electric-card-container w-full max-w-xs transition-transform duration-700 ${
                currentState === 'SOLVING' ? 'translate-x-2' : ''
              }`}
              style={{
                '--electric-border-color': '#2776EA',
                '--electric-light-color': '#5ea2ff',
                '--gradient-color': 'rgba(39, 118, 234, 0.35)',
                '--color-neutral-900': '#0d131f',
                '--border-outer-color': 'rgba(221, 132, 72, 0.5)',
              }}
            >
              <div className="electric-inner-container">
                <div className="electric-border-outer">
                  <div className="electric-main-card"></div>
                </div>
                <div className="electric-glow-layer-1"></div>
                <div className="electric-glow-layer-2"></div>
              </div>

              <div className="electric-overlay-1"></div>
              <div className="electric-overlay-2"></div>
              <div className="electric-background-glow"></div>

              <div className="electric-content-container">
                <div className="flex flex-col gap-2">
                  <div className="flex items-center justify-between">
                    <div className="scrollbar-glass font-mono">
                      {activeTicket.ticket_id}
                    </div>
                    <span className="px-2 py-0.5 rounded-full font-bold uppercase tracking-wider bg-amber-500/20 text-amber-300 text-[10px] border border-amber-500/30">
                      Priority High
                    </span>
                  </div>
                  <p className="text-xs sm:text-sm font-semibold text-white/95 line-clamp-2 mt-1 leading-snug">
                    {activeTicket.summary}
                  </p>
                </div>

                <div>
                  <hr className="electric-divider" />
                  <div className="flex items-center justify-between text-[10px] sm:text-[11px] text-white/70 font-mono">
                    <span className="flex items-center gap-1.5">
                      <span className={`w-1.5 h-1.5 rounded-full ${currentState === 'SOLVING' ? 'bg-blue-400 animate-ping' : 'bg-blue-400'}`}></span>
                      Origin: Jira Cloud
                    </span>
                    <span className="text-blue-300 font-bold bg-blue-500/15 px-1.5 py-0.5 rounded border border-blue-500/30">Queue #1</span>
                  </div>
                </div>
              </div>

              {/* Animated Flow Arrow Stream */}
              {currentState === 'SOLVING' && (
                <div className="absolute -right-5 top-1/2 -translate-y-1/2 flex items-center text-blue-400 animate-pulse hidden lg:flex z-20">
                  <span className="material-symbols-outlined text-xl">arrow_forward</span>
                </div>
              )}
            </div>

            {/* Conveyor Track Lights */}
            <div className="w-full flex items-center gap-1.5 pt-1 px-2">
              {[0, 1, 2, 3, 4].map((dot) => (
                <div
                  key={dot}
                  className={`h-1 flex-1 rounded-full transition-all duration-300 ${
                    currentState === 'SOLVING' 
                      ? 'bg-blue-500 animate-pulse' 
                      : 'bg-outline-variant/30'
                  }`}
                  style={{ animationDelay: `${dot * 150}ms` }}
                ></div>
              ))}
            </div>
          </div>

          {/* =============================================================
              STAGE 2: THE SMALL ROBOT AGENT CHARACTER (CENTER - 6 COLS)
             ============================================================= */}
          <div className="lg:col-span-6 flex flex-col items-center justify-center relative py-4">
            
            {/* Holographic Step HUD Floating Above Agent */}
            <div className={`mb-4 px-4 py-1.5 rounded-full border shadow-sm transition-all duration-500 flex items-center gap-2.5 text-xs font-mono font-semibold ${
              currentState === 'SOLVING' 
                ? 'bg-blue-500/10 border-blue-500/40 text-blue-500 animate-pulse' :
              currentState === 'SOLVED' 
                ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-600' :
              currentState === 'ERROR' 
                ? 'bg-red-500/10 border-red-500/40 text-red-600' :
              currentState === 'AWAITING'
                ? 'bg-amber-500/10 border-amber-500/40 text-amber-600' :
                'bg-surface-container-highest border-outline-variant/30 text-on-surface-variant'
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
                 'Agent Pool Ready — Standing by for Next Inbound Ticket'}
              </span>
            </div>

            {/* THE ROBOT AGENT SVG CHARACTER */}
            <div className="relative group cursor-pointer" title={`Active Specialist Agent: ${activeTicket.agent_type || 'IdentityAccessAgent'}`}>
              
              {/* Outer Energy Glow Ring */}
              <div className={`absolute -inset-4 rounded-full filter blur-xl transition-all duration-700 pointer-events-none opacity-60 ${
                currentState === 'SOLVING' ? 'bg-blue-500 animate-pulse' :
                currentState === 'SOLVED' ? 'bg-emerald-400' :
                currentState === 'ERROR' ? 'bg-red-500 animate-ping' :
                currentState === 'AWAITING' ? 'bg-amber-400' :
                'bg-secondary/20'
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
                    <g fill="#818cf8" filter="url(#glow)">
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

                  {/* Left Robotic Arm (Reaching Left for Ingress) */}
                  <g stroke="#6366f1" strokeWidth="5" strokeLinecap="round" fill="none">
                    <path d={currentState === 'SOLVING' ? "M 46 112 Q 22 105 16 118" : "M 46 114 Q 30 120 28 132"} />
                    <circle cx={currentState === 'SOLVING' ? "16" : "28"} cy={currentState === 'SOLVING' ? "118" : "132"} r="4" fill="#a5b4fc" />
                  </g>

                  {/* Right Robotic Arm (Reaching Right for Output) */}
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
                  {activeTicket.agent_type || 'IdentityAccessAgent'}
                </span>
              </div>
            </div>

            {/* Active Live Progress Bar (During Solving) */}
            {currentState === 'SOLVING' && (
              <div className="w-full max-w-xs mt-3 flex flex-col gap-1">
                <div className="flex justify-between text-[10px] font-mono font-bold text-on-surface-variant">
                  <span>Executing Pipeline...</span>
                  <span className="text-blue-500 font-extrabold">{`Step ${currentStepNum} of 8`}</span>
                </div>
                <div className="w-full bg-surface-container-high h-2 rounded-full overflow-hidden border border-outline-variant/20">
                  <div
                    className="bg-gradient-to-r from-blue-500 to-indigo-500 h-full rounded-full transition-all duration-300"
                    style={{ width: `${Math.min(100, Math.round((currentStepNum / 8) * 100))}%` }}
                  ></div>
                </div>
              </div>
            )}
          </div>

          {/* =============================================================
              STAGE 3: RESOLVED / VERIFIED TICKET DISCHARGE (RIGHT - 3 COLS)
             ============================================================= */}
          <div className="lg:col-span-3 flex flex-col items-center lg:items-end gap-3">
            <div className="flex items-center gap-2">
              <span className="text-xs font-mono font-bold uppercase tracking-wider text-on-surface-variant">
                Verified Output Queue
              </span>
              <span className="material-symbols-outlined text-emerald-500 text-sm">task_alt</span>
            </div>

            {/* Electric Border Verified Output Ticket Card */}
            <div 
              className="electric-card-container w-full max-w-xs transition-transform duration-700"
              style={{
                '--electric-border-color': currentState === 'SOLVED' ? '#10b981' : currentState === 'ERROR' ? '#ef4444' : '#2776EA',
                '--electric-light-color': currentState === 'SOLVED' ? '#34d399' : currentState === 'ERROR' ? '#f87171' : '#5ea2ff',
                '--gradient-color': currentState === 'SOLVED' ? 'rgba(16, 185, 129, 0.35)' : currentState === 'ERROR' ? 'rgba(239, 68, 68, 0.35)' : 'rgba(39, 118, 234, 0.35)',
                '--color-neutral-900': currentState === 'SOLVED' ? '#071611' : currentState === 'ERROR' ? '#180808' : '#0d131f',
                '--border-outer-color': currentState === 'SOLVED' ? 'rgba(16, 185, 129, 0.5)' : currentState === 'ERROR' ? 'rgba(239, 68, 68, 0.5)' : 'rgba(221, 132, 72, 0.5)',
              }}
            >
              <div className="electric-inner-container">
                <div className="electric-border-outer">
                  <div className="electric-main-card"></div>
                </div>
                <div className="electric-glow-layer-1"></div>
                <div className="electric-glow-layer-2"></div>
              </div>

              <div className="electric-overlay-1"></div>
              <div className="electric-overlay-2"></div>
              <div className="electric-background-glow"></div>

              <div className="electric-content-container">
                <div className="flex flex-col gap-2">
                  <div className="flex items-center justify-between">
                    <div className="scrollbar-glass font-mono">
                      {activeTicket.ticket_id}
                    </div>
                    <span className={`px-2 py-0.5 rounded-full font-extrabold uppercase text-[10px] border tracking-wider ${
                      currentState === 'SOLVED' 
                        ? 'bg-emerald-500/25 text-emerald-300 border-emerald-500/40 shadow-xs' :
                      currentState === 'ERROR' 
                        ? 'bg-red-500/25 text-red-300 border-red-500/40 shadow-xs' :
                        'bg-white/10 text-white/60 border-white/20'
                    }`}>
                      {currentState === 'SOLVED' ? '✓ Resolved' : currentState === 'ERROR' ? '✕ Failed' : 'Waiting'}
                    </span>
                  </div>

                  <div className="mt-1 space-y-1">
                    <div className="text-[11px] font-mono text-white/70 flex items-center justify-between">
                      <span>Salesforce ID:</span>
                      <span className={`font-bold ${currentState === 'SOLVED' ? 'text-emerald-300' : 'text-white/95'}`}>
                        {activeTicket.salesforce_id || '0PS8b00000042X...'}
                      </span>
                    </div>
                    <div className="text-[11px] font-mono text-white/70 flex items-center justify-between">
                      <span>Execution:</span>
                      <span className="text-blue-300 font-semibold">
                        {activeTicket.duration_ms ? `${(activeTicket.duration_ms / 1000).toFixed(1)}s` : '1.8s'}
                      </span>
                    </div>
                  </div>
                </div>

                <div>
                  <hr className="electric-divider" />
                  <div className="flex items-center justify-between text-[10px] sm:text-[11px] text-white/70 font-mono">
                    <span>Sync: Jira + SFDC</span>
                    <span className={`font-bold ${
                      currentState === 'SOLVED' ? 'text-emerald-300' :
                      currentState === 'ERROR' ? 'text-red-300' :
                      'text-white/50'
                    }`}>
                      {currentState === 'SOLVED' ? '✓ Audited' : currentState === 'ERROR' ? 'Escalated' : 'Pending'}
                    </span>
                  </div>
                </div>
              </div>
            </div>

            {/* Output Indicator Lights */}
            <div className="w-full flex items-center gap-1.5 pt-1 px-2">
              {[0, 1, 2, 3, 4].map((dot) => (
                <div
                  key={dot}
                  className={`h-1 flex-1 rounded-full transition-all duration-300 ${
                    currentState === 'SOLVED' 
                      ? 'bg-emerald-500' 
                      : currentState === 'ERROR'
                      ? 'bg-red-400'
                      : 'bg-outline-variant/30'
                  }`}
                ></div>
              ))}
            </div>
          </div>
        </div>

        {/* =========================================================================
            DYNAMIC BOTTOM NOTIFICATION BANNER (SUCCESS / ERROR / LIVE STEP / IDLE)
           ========================================================================= */}
        <div className="mt-4 pt-4 border-t border-outline-variant/15">
          {currentState === 'SOLVED' ? (
            // SUCCESS BANNER
            <div className="bg-emerald-500/10 border border-emerald-500/30 rounded-xl p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 animate-in fade-in duration-300">
              <div className="flex items-center gap-3.5">
                <div className="w-10 h-10 rounded-full bg-emerald-500/20 border border-emerald-500/40 text-emerald-400 flex items-center justify-center font-bold text-xl shrink-0">
                  <span className="material-symbols-outlined text-2xl">check_circle</span>
                </div>
                <div>
                  <h4 className="text-sm font-extrabold text-emerald-500">
                    Ticket {activeTicket.ticket_id} Successfully Solved in Backend &amp; Verified in Salesforce!
                  </h4>
                  <p className="text-xs text-on-surface-variant mt-0.5">
                    Mutation executed by <span className="font-semibold text-secondary">{activeTicket.agent_type || 'IdentityAccessAgent'}</span> | Verified Record ID: <span className="font-mono text-emerald-400 font-bold">{activeTicket.salesforce_id || '0PS8b00000042XAAA'}</span> | Duration: {(activeTicket.duration_ms / 1000 || 1.8).toFixed(1)}s
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-2 self-end sm:self-center">
                <span className="text-[11px] font-mono text-emerald-500 font-bold px-2 py-1 rounded bg-emerald-500/10 border border-emerald-500/30">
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
                  <h4 className="text-sm font-extrabold text-red-500">
                    Ticket {activeTicket.ticket_id} Resolution Failed in Backend Execution
                  </h4>
                  <p className="text-xs text-red-400/90 mt-0.5">
                    {activeTicket.error_message || activeTicket.error || 'Salesforce API mutation rejected or policy guardrail violation detected. Ticket safely escalated to Human Engineering Queue.'}
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-2 self-end sm:self-center">
                <span className="text-[11px] font-mono text-red-500 font-bold px-2.5 py-1 rounded bg-red-500/15 border border-red-500/30">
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
                  <h4 className="text-sm font-extrabold text-amber-500">
                    Warning Gate Activated: Human Permission Required for {activeTicket.ticket_id}
                  </h4>
                  <p className="text-xs text-on-surface-variant mt-0.5">
                    Agent constructed resolution plan with DDL mutations or elevated permissions. Waiting for one-click human authorization before applying in Salesforce.
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-2 self-end sm:self-center">
                <span className="text-[11px] font-mono text-amber-500 font-bold px-2.5 py-1 rounded bg-amber-500/15 border border-amber-500/30 animate-pulse">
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
                  <h4 className="text-sm font-extrabold text-blue-500">
                    Agent Actively Solving Ticket {activeTicket.ticket_id} in Backend...
                  </h4>
                  <p className="text-xs text-on-surface-variant mt-0.5">
                    Executing Step {currentStepNum} of 8: <span className="font-semibold text-secondary">{stepLabels[currentStepNum - 1] || 'Processing'}</span> | Target System: Salesforce REST API
                  </p>
                </div>
              </div>
              <span className="text-[11px] font-mono text-blue-500 font-bold px-2.5 py-1 rounded bg-blue-500/15 border border-blue-500/30">
                Live Mutating Org
              </span>
            </div>
          ) : (
            // IDLE / STANDBY BANNER
            <div className="bg-surface-container-high/60 border border-outline-variant/20 rounded-xl p-3.5 flex items-center justify-between text-xs text-on-surface-variant">
              <div className="flex items-center gap-2.5">
                <span className="w-2 h-2 rounded-full bg-secondary animate-pulse"></span>
                <span>Agent Swarm Standby: All queues synchronized with Jira Cloud &amp; Salesforce CRM.</span>
              </div>
              <span className="font-mono text-[11px] font-semibold text-secondary">
                Autonomous Engine Active
              </span>
            </div>
          )}
        </div>
      </div>

      {/* Embedded CSS for Robot Floating, Bobbing & the Electric Border Shader */}
      <style>{`
        @keyframes agentFloat {
          0%, 100% {
            transform: translateY(0px) rotate(0deg);
          }
          50% {
            transform: translateY(-8px) rotate(1deg);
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

        /* Electric Border System */
        .electric-card-container {
          padding: 2px;
          border-radius: 20px;
          position: relative;
          background: linear-gradient(
              -30deg,
              var(--gradient-color, rgba(39, 118, 234, 0.35)),
              transparent,
              var(--gradient-color, rgba(39, 118, 234, 0.35))
            ),
            linear-gradient(
              to bottom,
              var(--color-neutral-900, #0d131f),
              var(--color-neutral-900, #0d131f)
            );
          box-shadow: 0 10px 30px -10px rgba(0, 0, 0, 0.5);
          overflow: visible;
        }

        .electric-inner-container {
          position: absolute;
          inset: 0;
          pointer-events: none;
          border-radius: 20px;
        }

        .electric-border-outer {
          border: 2px solid var(--border-outer-color, rgba(221, 132, 72, 0.5));
          border-radius: 20px;
          width: 100%;
          height: 100%;
          position: absolute;
          inset: 0;
          padding-right: 4px;
          padding-bottom: 4px;
          pointer-events: none;
        }

        .electric-main-card {
          width: calc(100% + 4px);
          height: calc(100% + 4px);
          border-radius: 20px;
          border: 2px solid var(--electric-border-color, #2776EA);
          margin-top: -4px;
          margin-left: -4px;
          filter: url(#turbulent-displace);
          pointer-events: none;
        }

        .electric-glow-layer-1 {
          border: 2px solid var(--border-outer-color, rgba(221, 132, 72, 0.6));
          border-radius: 20px;
          width: 100%;
          height: 100%;
          position: absolute;
          top: 0;
          left: 0;
          right: 0;
          bottom: 0;
          filter: blur(1px);
          pointer-events: none;
        }

        .electric-glow-layer-2 {
          border: 2px solid var(--electric-light-color, #5ea2ff);
          border-radius: 20px;
          width: 100%;
          height: 100%;
          position: absolute;
          top: 0;
          left: 0;
          right: 0;
          bottom: 0;
          filter: blur(4px);
          pointer-events: none;
        }

        .electric-overlay-1 {
          position: absolute;
          width: 100%;
          height: 100%;
          top: 0;
          left: 0;
          right: 0;
          bottom: 0;
          border-radius: 20px;
          opacity: 0.9;
          mix-blend-mode: overlay;
          transform: scale(1.04);
          filter: blur(12px);
          background: linear-gradient(
            -30deg,
            white,
            transparent 30%,
            transparent 70%,
            white
          );
          pointer-events: none;
        }

        .electric-overlay-2 {
          position: absolute;
          width: 100%;
          height: 100%;
          top: 0;
          left: 0;
          right: 0;
          bottom: 0;
          border-radius: 20px;
          opacity: 0.45;
          mix-blend-mode: overlay;
          transform: scale(1.04);
          filter: blur(12px);
          background: linear-gradient(
            -30deg,
            white,
            transparent 30%,
            transparent 70%,
            white
          );
          pointer-events: none;
        }

        .electric-background-glow {
          position: absolute;
          width: 100%;
          height: 100%;
          top: 0;
          left: 0;
          right: 0;
          bottom: 0;
          border-radius: 20px;
          filter: blur(28px);
          transform: scale(1.05);
          opacity: 0.35;
          z-index: 0;
          background: linear-gradient(
            -30deg,
            var(--electric-light-color, #5ea2ff),
            transparent,
            var(--electric-border-color, #2776EA)
          );
          pointer-events: none;
        }

        .electric-content-container {
          position: relative;
          z-index: 10;
          width: 100%;
          height: 100%;
          display: flex;
          flex-direction: column;
          justify-content: space-between;
          padding: 16px 18px;
          min-height: 180px;
        }

        .scrollbar-glass {
          background: radial-gradient(
              47.2% 50% at 50.39% 88.37%,
              rgba(255, 255, 255, 0.16) 0%,
              rgba(255, 255, 255, 0) 100%
            ),
            rgba(255, 255, 255, 0.05);
          position: relative;
          transition: background 0.3s ease;
          border-radius: 12px;
          width: fit-content;
          height: fit-content;
          padding: 4px 10px;
          text-transform: uppercase;
          font-weight: 700;
          font-size: 11px;
          letter-spacing: 0.04em;
          color: rgba(255, 255, 255, 0.95);
          backdrop-filter: blur(6px);
          -webkit-backdrop-filter: blur(6px);
        }

        .scrollbar-glass:hover {
          background: radial-gradient(
              47.2% 50% at 50.39% 88.37%,
              rgba(255, 255, 255, 0.22) 0%,
              rgba(255, 255, 255, 0) 100%
            ),
            rgba(255, 255, 255, 0.1);
        }

        .scrollbar-glass::before {
          content: "";
          position: absolute;
          top: 0;
          left: 0;
          right: 0;
          bottom: 0;
          padding: 1px;
          background: linear-gradient(
            150deg,
            rgba(255, 255, 255, 0.48) 16.73%,
            rgba(255, 255, 255, 0.08) 30.2%,
            rgba(255, 255, 255, 0.08) 68.2%,
            rgba(255, 255, 255, 0.6) 81.89%
          );
          border-radius: inherit;
          mask: linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0);
          mask-composite: xor;
          -webkit-mask-composite: xor;
          pointer-events: none;
        }

        .electric-divider {
          margin: 10px 0;
          border: none;
          height: 1px;
          background-color: rgba(255, 255, 255, 0.5);
          opacity: 0.2;
          mask-image: linear-gradient(to right, transparent, black, transparent);
          -webkit-mask-image: linear-gradient(
            to right,
            transparent,
            black,
            transparent
          );
        }

        @supports (color: oklch(from #2776EA l c h)) {
          .electric-card-container {
            --electric-light-color: oklch(from var(--electric-border-color) l c h);
            --gradient-color: oklch(
              from var(--electric-border-color) 0.3 calc(c / 2) h / 0.4
            );
          }
        }
      `}</style>
    </div>
  );
}

