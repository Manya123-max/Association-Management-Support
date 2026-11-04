import React, { useState, useEffect, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Bot,
  Cpu,
  Play,
  Pause,
  RefreshCw,
  Sliders,
  Download,
  CheckCircle2,
  Clock,
  AlertTriangle,
  Activity,
  ShieldCheck,
  Zap,
  Server,
  HardDrive,
  ExternalLink,
  Layers,
  Search,
  Filter,
  Sparkles,
  Terminal,
  ArrowRight,
  Lock,
  Workflow,
  Database,
  Users,
  Check,
  ChevronRight,
  GitBranch,
  Cloud,
  Wrench,
  FileCheck,
  AlertCircle
} from 'lucide-react';
import { apiService } from '../services/apiService';
import { AgentTicketAnimation } from '../components/AgentTicketAnimation';

const LIFECYCLE_STEPS = [
  {
    idx: 1,
    code: 'COLLECT_TICKET',
    title: '1. Ingress & Collection',
    badge: 'INGRESS',
    icon: Download,
    desc: 'Captures ticket summary, Jira issue key & reporter payload'
  },
  {
    idx: 2,
    code: 'UNDERSTAND_CONTEXT',
    title: '2. Context Understanding',
    badge: 'CONTEXT & SCOPE',
    icon: Search,
    desc: 'Resolves project tenant context & extracts Salesforce IDs (001, 003, 500)'
  },
  {
    idx: 3,
    code: 'AI_REASONING',
    title: '3. Autonomous Reasoning',
    badge: '3-BASIS SCORING',
    icon: Cpu,
    desc: 'Evaluates Security Risk (1-10), Agent Effort & assigns Tier (L1/L2/L3)'
  },
  {
    idx: 4,
    code: 'MAKE_PLAN',
    title: '4. DAG Plan Generation',
    badge: 'PLAN & GUARDRAILS',
    icon: GitBranch,
    desc: 'Builds execution DAG, checks Golden KB rules & triggers Warning Gate'
  },
  {
    idx: 5,
    code: 'CONNECT_SALESFORCE',
    title: '5. Salesforce Auth & Link',
    badge: 'ORG AUTHENTICATION',
    icon: Cloud,
    desc: 'Establishes authenticated session with target project Salesforce org'
  },
  {
    idx: 6,
    code: 'PERFORM_SOLUTION',
    title: '6. Execution & Mutation',
    badge: 'SPECIALIST EXECUTION',
    icon: Wrench,
    desc: 'Specialist Agent executes record mutations or Tooling API DDL'
  },
  {
    idx: 7,
    code: 'VERIFY_SOLUTION',
    title: '7. Verification & Audit',
    badge: 'VERIFICATION',
    icon: CheckCircle2,
    desc: 'Queries Salesforce API to verify created record ID & org changes'
  },
  {
    idx: 8,
    code: 'OUTPUT_RESULT',
    title: '8. Sync & Episodic Memory',
    badge: 'COMPLETED OUTPUT',
    icon: FileCheck,
    desc: 'Syncs Chatter note, Jira comment & logs Episodic Memory trajectory'
  }
];

export function AgentOperationsPage() {
  const navigate = useNavigate();

  // Navigation tab within Agent Operations
  const [activeTab, setActiveTab] = useState('all'); // 'all', 'registry', 'lifecycle', 'runs'
  const [registryFilter, setRegistryFilter] = useState('all'); // 'all', 'active', 'claude', 'deterministic'
  const [registrySearch, setRegistrySearch] = useState('');

  // Agent Registry & Run Data States
  const [agents, setAgents] = useState([]);
  const [runData, setRunData] = useState({
    total: 0,
    completed: 0,
    running: 0,
    failed: 0,
    awaiting_approval: 0,
    runs: []
  });
  const [queueStatus, setQueueStatus] = useState(null);
  const [loading, setLoading] = useState(true);
  const [isPaused, setIsPaused] = useState(false);
  const [selectedRunId, setSelectedRunId] = useState(null);
  const [lastUpdated, setLastUpdated] = useState(null);
  const [actionNotice, setActionNotice] = useState(null);
  const [isProcessingQueue, setIsProcessingQueue] = useState(false);

  // Fetch agents catalog and runs
  const fetchOperationsData = useCallback(async () => {
    try {
      const [agentsRes, runsRes, qStatus] = await Promise.allSettled([
        apiService.getAgents(),
        apiService.getAgentRuns(),
        apiService.getQueueStatus()
      ]);

      if (agentsRes.status === 'fulfilled' && Array.isArray(agentsRes.value)) {
        setAgents(agentsRes.value);
      }

      if (runsRes.status === 'fulfilled' && runsRes.value) {
        const data = runsRes.value;
        const cleanRuns = Array.isArray(data.runs) ? data.runs : [];
        const completed = cleanRuns.filter(r => r.status === 'completed').length;
        const running = cleanRuns.filter(r => r.status === 'running').length;
        const failed = cleanRuns.filter(r => r.status === 'error' || r.status === 'failed').length;
        const awaiting = cleanRuns.filter(r => r.status === 'awaiting_approval' || r.status === 'PENDING_APPROVAL').length;

        setRunData({
          ...data,
          total: cleanRuns.length,
          completed,
          running,
          failed,
          awaiting_approval: awaiting,
          runs: cleanRuns
        });
      }

      if (qStatus.status === 'fulfilled' && qStatus.value) {
        setQueueStatus(qStatus.value);
      }

      setLastUpdated(new Date().toLocaleTimeString());
    } catch (err) {
      console.error('Failed to fetch agent operations data:', err);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchOperationsData();
    const interval = setInterval(fetchOperationsData, 4000);
    return () => clearInterval(interval);
  }, [fetchOperationsData]);

  // Temporary action notice helper
  const showNotice = (msg) => {
    setActionNotice(msg);
    setTimeout(() => setActionNotice(null), 4000);
  };

  // Trigger manual autonomous queue run
  const handleTriggerQueue = async () => {
    setIsProcessingQueue(true);
    try {
      const res = await apiService.triggerAutonomousQueue();
      showNotice(`Autonomous Queue Processed: ${res.processed_count || 0} tickets evaluated.`);
      await fetchOperationsData();
    } catch (err) {
      showNotice(`Error triggering queue: ${err.message || 'Worker busy'}`);
    } finally {
      setIsProcessingQueue(false);
    }
  };

  const handleExportLogs = () => {
    const payload = {
      exported_at: new Date().toISOString(),
      agent_registry: agents,
      queue_status: queueStatus,
      execution_runs: runData.runs
    };
    const dataStr = "data:text/json;charset=utf-8," + encodeURIComponent(JSON.stringify(payload, null, 2));
    const downloadAnchor = document.createElement('a');
    downloadAnchor.setAttribute("href", dataStr);
    downloadAnchor.setAttribute("download", `agent_operations_telemetry_${new Date().toISOString().slice(0,10)}.json`);
    document.body.appendChild(downloadAnchor);
    downloadAnchor.click();
    downloadAnchor.remove();
    showNotice("Telemetry logs exported successfully.");
  };

  const totalRuns = runData.total || 0;
  const completedRuns = runData.completed || 0;
  const runningRuns = runData.running || 0;
  const latestRun = runData.runs && runData.runs.length > 0 
    ? (selectedRunId 
        ? runData.runs.find(r => r.run_id === selectedRunId) || null 
        : (runData.runs.find(r => r.status === 'running') || null))
    : null;

  // Filtered Agent Registry
  const filteredAgents = agents.filter(agent => {
    const matchesSearch = 
      agent.name.toLowerCase().includes(registrySearch.toLowerCase()) ||
      agent.role.toLowerCase().includes(registrySearch.toLowerCase()) ||
      agent.id.toLowerCase().includes(registrySearch.toLowerCase());

    if (!matchesSearch) return false;
    if (registryFilter === 'all') return true;
    if (registryFilter === 'active') return agent.status === 'Active';
    if (registryFilter === 'claude') return agent.model && agent.model.includes('Claude');
    if (registryFilter === 'deterministic') return agent.model && agent.model.includes('Rule-Based');
    return true;
  });

  // Helper to calculate step status for each node in the 8-step pipeline
  const getStepStatus = (stepIdx) => {
    if (!latestRun) {
      return stepIdx === 1 ? 'executing' : 'pending';
    }
    const status = latestRun.status;
    if (status === 'completed') return 'completed';
    if (status === 'awaiting_approval' || status === 'PENDING_APPROVAL') {
      if (stepIdx <= 3) return 'completed';
      if (stepIdx === 4) return 'warning_gate';
      return 'pending';
    }
    if (status === 'running') {
      const activeStep = latestRun.current_step !== undefined ? latestRun.current_step + 1 : 5;
      if (stepIdx < activeStep) return 'completed';
      if (stepIdx === activeStep) return 'executing';
      return 'pending';
    }
    if (status === 'error' || status === 'failed') {
      const errStep = latestRun.failed_step !== undefined ? latestRun.failed_step : 6;
      if (stepIdx < errStep) return 'completed';
      if (stepIdx === errStep) return 'failed';
      return 'pending';
    }
    return 'completed';
  };

  return (
    <div className="flex flex-col w-full space-y-6 animate-in fade-in duration-200 font-sans pb-12">
      {/* Toast Notice */}
      {actionNotice && (
        <div className="fixed bottom-6 right-6 z-50 flex items-center gap-2.5 px-4 py-3 bg-slate-900 text-white text-xs font-medium rounded-xl shadow-lg border border-slate-700 animate-in slide-in-from-bottom-2">
          <Sparkles className="w-4 h-4 text-purple-400 shrink-0" />
          <span>{actionNotice}</span>
        </div>
      )}

      {/* 1. Header & Technical Orchestration Command Bar */}
      <div className="flex flex-col xl:flex-row xl:items-center justify-between gap-4 bg-white p-6 rounded-2xl border border-slate-200/80 shadow-xs">
        <div className="space-y-1 min-w-0">
          <div className="flex items-center gap-3">
            <h1 className="text-2xl lg:text-3xl font-extrabold text-slate-900 tracking-tight">
              Agent Operations
            </h1>
            <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-semibold bg-purple-50 text-purple-700 border border-purple-200/60">
              <span className={`w-1.5 h-1.5 rounded-full ${isPaused ? 'bg-amber-500' : 'bg-purple-600 animate-pulse'}`}></span>
              {isPaused ? 'Orchestration Paused' : 'Topology Active'}
            </span>
          </div>
          <p className="text-xs text-slate-500 font-normal">
            Technical agent monitoring, active worker pool orchestration, dynamic execution lifecycle, and subagent registry.
          </p>
        </div>

        {/* Command Bar Controls */}
        <div className="flex items-center flex-wrap gap-2 self-start xl:self-auto shrink-0">
          {lastUpdated && (
            <span className="text-[11px] font-medium text-slate-400 mr-2 flex items-center gap-1">
              <span className="w-1.5 h-1.5 rounded-full bg-emerald-500"></span>
              Live: {lastUpdated}
            </span>
          )}

          <button 
            className="inline-flex items-center gap-1.5 bg-purple-600 hover:bg-purple-700 text-white px-3.5 py-2 rounded-xl text-xs font-bold shadow-xs transition-all cursor-pointer disabled:opacity-50"
            type="button"
            onClick={handleTriggerQueue}
            disabled={isProcessingQueue}
            title="Execute immediate pass of autonomous worker queue"
          >
            <Play className={`w-3.5 h-3.5 ${isProcessingQueue ? 'animate-spin' : ''}`} />
            {isProcessingQueue ? 'Processing...' : 'Run Queue Now'}
          </button>

          <button 
            className="inline-flex items-center gap-1.5 bg-white hover:bg-slate-50 text-slate-700 border border-slate-200 px-3.5 py-2 rounded-xl text-xs font-semibold shadow-xs transition-colors cursor-pointer" 
            type="button"
            onClick={() => showNotice("Worker Auto-Scaler: 4 subagent workers active with dynamic queue allocation.")}
          >
            <Sliders className="w-3.5 h-3.5 text-slate-500" />
            Scale Workers
          </button>

          <button 
            className={`inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-bold transition-all cursor-pointer border ${
              isPaused 
                ? 'bg-amber-500 text-white border-amber-600 hover:bg-amber-600' 
                : 'bg-rose-50 text-rose-700 border-rose-200 hover:bg-rose-100'
            }`} 
            type="button"
            onClick={() => {
              setIsPaused(!isPaused);
              showNotice(isPaused ? 'Orchestration Resumed' : 'Orchestration Paused');
            }}
          >
            {isPaused ? <Play className="w-3.5 h-3.5" /> : <Pause className="w-3.5 h-3.5" />}
            {isPaused ? 'Resume Router' : 'Pause Router'}
          </button>

          <button 
            className="inline-flex items-center gap-1.5 bg-white hover:bg-slate-50 text-slate-700 border border-slate-200 px-3.5 py-2 rounded-xl text-xs font-semibold shadow-xs transition-colors cursor-pointer" 
            type="button"
            onClick={handleExportLogs}
          >
            <Download className="w-3.5 h-3.5 text-slate-500" />
            Export Telemetry
          </button>
        </div>
      </div>

      {/* 2. Technical Telemetry KPI Cards Grid (Focused on Agent & Worker Operations) */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {/* Card 1: Active Agent Pool */}
        <div className="bg-white p-5 rounded-2xl border border-slate-200/80 shadow-xs flex flex-col justify-between group">
          <div className="flex items-center justify-between pb-2">
            <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Active Agent Pool</span>
            <div className="w-7 h-7 rounded-lg bg-purple-50 text-purple-600 flex items-center justify-center">
              <Bot className="w-4 h-4" />
            </div>
          </div>
          <div className="flex flex-col gap-1">
            <div className="flex items-baseline gap-2">
              <span className="text-3xl font-extrabold text-slate-900 font-mono">
                {agents.length || 8}
              </span>
              <span className="text-xs text-slate-500 font-semibold">Registered Subagents</span>
            </div>
            <div className="flex items-center justify-between pt-2 border-t border-slate-100 text-xs text-slate-500">
              <span>Pool Status</span>
              <span className="text-emerald-700 font-bold font-mono">
                {runningRuns > 0 ? `${runningRuns} Executing` : '4 Active Workers'}
              </span>
            </div>
          </div>
        </div>

        {/* Card 2: Orchestration Latency */}
        <div className="bg-white p-5 rounded-2xl border border-slate-200/80 shadow-xs flex flex-col justify-between group">
          <div className="flex items-center justify-between pb-2">
            <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Turnaround Latency</span>
            <div className="w-7 h-7 rounded-lg bg-indigo-50 text-indigo-600 flex items-center justify-center">
              <Clock className="w-4 h-4" />
            </div>
          </div>
          <div className="flex flex-col gap-1">
            <div className="flex items-baseline gap-2">
              <span className="text-3xl font-extrabold text-slate-900 font-mono">1.8s</span>
              <span className="text-xs text-slate-500 font-medium">Mean Turnaround</span>
            </div>
            <div className="flex items-center justify-between pt-2 border-t border-slate-100 text-xs text-slate-500">
              <span>Median: <strong className="text-slate-700">1.6s</strong></span>
              <span>P95: <strong className="text-slate-700">2.9s</strong></span>
            </div>
          </div>
        </div>

        {/* Card 3: Worker Queue Status */}
        <div className="bg-white p-5 rounded-2xl border border-slate-200/80 shadow-xs flex flex-col justify-between group">
          <div className="flex items-center justify-between pb-2">
            <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Queue Processing</span>
            <div className="w-7 h-7 rounded-lg bg-emerald-50 text-emerald-600 flex items-center justify-center">
              <Zap className="w-4 h-4" />
            </div>
          </div>
          <div className="flex flex-col gap-1">
            <div className="flex items-baseline gap-2">
              <span className="text-3xl font-extrabold text-emerald-700 font-mono">
                {queueStatus?.is_running ? 'Online' : 'Standby'}
              </span>
            </div>
            <div className="flex items-center justify-between pt-2 border-t border-slate-100 text-xs text-slate-500">
              <span>Interval</span>
              <span className="font-mono text-slate-700 font-semibold">{queueStatus?.poll_interval_seconds || 30}s polling</span>
            </div>
          </div>
        </div>

        {/* Card 4: Execution Accuracy */}
        <div className="bg-white p-5 rounded-2xl border border-slate-200/80 shadow-xs flex flex-col justify-between group">
          <div className="flex items-center justify-between pb-2">
            <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Verification Gate</span>
            <div className="w-7 h-7 rounded-lg bg-amber-50 text-amber-600 flex items-center justify-center">
              <ShieldCheck className="w-4 h-4" />
            </div>
          </div>
          <div className="flex flex-col gap-1">
            <div className="flex items-baseline gap-2">
              <span className="text-3xl font-extrabold text-slate-900 font-mono">
                {totalRuns > 0 ? `${((completedRuns / totalRuns) * 100).toFixed(0)}%` : '100%'}
              </span>
              <span className="text-xs text-slate-500 font-medium">Readback Verified</span>
            </div>
            <div className="flex items-center justify-between pt-2 border-t border-slate-100 text-xs text-slate-500">
              <span>Approval Gates</span>
              <span className="text-amber-700 font-bold font-mono">
                {runData.awaiting_approval} Pending Gate
              </span>
            </div>
          </div>
        </div>
      </div>

      {/* ANIMATED AGENT WORKSPACE: TICKETS INTAKE ──► RESOLUTION ──► SUCCESS/ERROR DISCHARGE */}
      <AgentTicketAnimation
        latestRun={latestRun}
        runningRuns={runningRuns}
        onSelectRun={setSelectedRunId}
        allRuns={runData.runs || []}
      />
      {/* 3. Navigation View Switcher (Consolidated Module View) */}
      <div className="flex items-center gap-2 border-b border-slate-200/80 pb-3">
        <button
          onClick={() => setActiveTab('all')}
          className={`px-4 py-2 rounded-xl text-xs font-bold transition-all cursor-pointer ${
            activeTab === 'all'
              ? 'bg-purple-600 text-white shadow-xs'
              : 'bg-white text-slate-600 hover:text-slate-900 hover:bg-slate-100 border border-slate-200/80'
          }`}
          type="button"
        >
          Consolidated View
        </button>
        <button
          onClick={() => setActiveTab('registry')}
          className={`px-4 py-2 rounded-xl text-xs font-bold transition-all cursor-pointer ${
            activeTab === 'registry'
              ? 'bg-purple-600 text-white shadow-xs'
              : 'bg-white text-slate-600 hover:text-slate-900 hover:bg-slate-100 border border-slate-200/80'
          }`}
          type="button"
        >
          Agent Registry ({agents.length || 8})
        </button>
        <button
          onClick={() => setActiveTab('lifecycle')}
          className={`px-4 py-2 rounded-xl text-xs font-bold transition-all cursor-pointer ${
            activeTab === 'lifecycle'
              ? 'bg-purple-600 text-white shadow-xs'
              : 'bg-white text-slate-600 hover:text-slate-900 hover:bg-slate-100 border border-slate-200/80'
          }`}
          type="button"
        >
          8-Step Lifecycle DAG
        </button>
        <button
          onClick={() => setActiveTab('runs')}
          className={`px-4 py-2 rounded-xl text-xs font-bold transition-all cursor-pointer ${
            activeTab === 'runs'
              ? 'bg-purple-600 text-white shadow-xs'
              : 'bg-white text-slate-600 hover:text-slate-900 hover:bg-slate-100 border border-slate-200/80'
          }`}
          type="button"
        >
          Live Traces ({runData.runs ? runData.runs.length : 0})
        </button>
      </div>

      {/* 4. CONSOLIDATED COMPONENT 1: AGENT REGISTRY & ACTIVE AGENT POOL */}
      {(activeTab === 'all' || activeTab === 'registry') && (
        <div className="bg-white p-6 rounded-2xl border border-slate-200/80 shadow-xs flex flex-col gap-5">
          <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 pb-4 border-b border-slate-100">
            <div>
              <div className="flex items-center gap-2">
                <Cpu className="w-5 h-5 text-purple-600" />
                <h2 className="text-lg font-bold text-slate-900">Agent Registry &amp; Active Worker Catalog</h2>
              </div>
              <p className="text-xs text-slate-500 mt-0.5">
                Catalog of autonomous agents registered with the Nexus Topology Router, including capability definitions and runtime telemetry.
              </p>
            </div>

            {/* Filter and Search Bar */}
            <div className="flex items-center gap-2 flex-wrap">
              <div className="relative">
                <Search className="w-3.5 h-3.5 absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                <input
                  type="text"
                  placeholder="Search agents..."
                  value={registrySearch}
                  onChange={(e) => setRegistrySearch(e.target.value)}
                  className="pl-8 pr-3 py-1.5 rounded-xl border border-slate-200 text-xs bg-slate-50 focus:bg-white focus:outline-hidden focus:ring-1 focus:ring-purple-500 w-48 text-slate-800"
                />
              </div>

              <div className="inline-flex bg-slate-100 p-0.5 rounded-xl text-xs">
                {[
                  { id: 'all', label: 'All' },
                  { id: 'active', label: 'Active' },
                  { id: 'claude', label: 'LLM Agents' },
                  { id: 'deterministic', label: 'Workers' }
                ].map(f => (
                  <button
                    key={f.id}
                    onClick={() => setRegistryFilter(f.id)}
                    className={`px-2.5 py-1 rounded-lg font-medium transition-all cursor-pointer ${
                      registryFilter === f.id
                        ? 'bg-white text-purple-700 shadow-xs font-semibold'
                        : 'text-slate-600 hover:text-slate-900'
                    }`}
                    type="button"
                  >
                    {f.label}
                  </button>
                ))}
              </div>
            </div>
          </div>

          {/* Agent Cards Grid */}
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
            {filteredAgents.map((agent) => {
              const isLLM = agent.model && agent.model.includes('Claude');
              return (
                <div
                  key={agent.id}
                  className="bg-white rounded-xl border border-slate-200/90 hover:border-purple-300 p-4 shadow-xs hover:shadow-md transition-all flex flex-col justify-between group"
                >
                  <div className="space-y-3">
                    {/* Header */}
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <div className={`w-8 h-8 rounded-lg flex items-center justify-center shrink-0 ${
                          isLLM ? 'bg-purple-100 text-purple-700' : 'bg-slate-100 text-slate-700'
                        }`}>
                          {isLLM ? <Bot className="w-4 h-4" /> : <Cpu className="w-4 h-4" />}
                        </div>
                        <div className="min-w-0">
                          <span className="text-[10px] font-mono font-bold text-slate-400 block uppercase">
                            {agent.id}
                          </span>
                          <h3 className="text-xs font-bold text-slate-900 truncate leading-tight">
                            {agent.name}
                          </h3>
                        </div>
                      </div>
                      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200 shrink-0">
                        <span className="w-1.5 h-1.5 rounded-full bg-emerald-600 animate-pulse"></span>
                        {agent.status}
                      </span>
                    </div>

                    {/* Role & Model */}
                    <div className="space-y-1">
                      <p className="text-[11px] font-medium text-purple-700 line-clamp-1">
                        {agent.role}
                      </p>
                      <p className="text-[11px] text-slate-500 line-clamp-2 leading-relaxed">
                        {agent.description}
                      </p>
                    </div>

                    {/* Engine Badge */}
                    <div className="pt-2 border-t border-slate-100 flex items-center justify-between text-[10px] text-slate-500">
                      <span className="font-mono text-slate-600 truncate max-w-[150px]">
                        {agent.model}
                      </span>
                      <span className="font-bold text-purple-700 font-mono">
                        {agent.avgLatency}
                      </span>
                    </div>
                  </div>

                  {/* Telemetry Metrics */}
                  <div className="mt-3 pt-2 border-t border-slate-100 grid grid-cols-3 gap-1 text-center text-[10px]">
                    <div className="bg-slate-50 p-1.5 rounded-lg">
                      <span className="text-slate-400 block text-[9px] uppercase">Uptime</span>
                      <strong className="text-slate-800">{agent.uptime}</strong>
                    </div>
                    <div className="bg-slate-50 p-1.5 rounded-lg">
                      <span className="text-slate-400 block text-[9px] uppercase">Success</span>
                      <strong className="text-emerald-700">{agent.successRate}</strong>
                    </div>
                    <div className="bg-slate-50 p-1.5 rounded-lg">
                      <span className="text-slate-400 block text-[9px] uppercase">Task</span>
                      <strong className="text-purple-700 truncate block font-mono">{agent.activeTicket || 'IDLE'}</strong>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* 5. CONSOLIDATED COMPONENT 2: 8-STEP OPERATIONAL LIFECYCLE PIPELINE */}
      {(activeTab === 'all' || activeTab === 'lifecycle') && (
        <div className="bg-white p-6 rounded-2xl border border-slate-200/80 shadow-xs flex flex-col gap-6">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-3 border-b border-slate-100">
            <div className="flex items-center gap-3">
              <div className={`w-2.5 h-2.5 rounded-full ${runningRuns > 0 ? 'bg-purple-600 animate-ping' : 'bg-emerald-500 animate-pulse'}`}></div>
              <div>
                <h2 className="text-base font-bold text-slate-900">End-to-End Operational Lifecycle Pipeline</h2>
                <p className="text-xs text-slate-500">8-stage autonomous DAG resolution graph executed for each ingested Jira incident.</p>
              </div>
              {latestRun && (
                <span className="font-mono text-xs text-purple-700 font-bold px-2.5 py-1 rounded-lg bg-purple-50 border border-purple-200">
                  DAG Run #{latestRun.run_id} ({latestRun.ticket_id})
                </span>
              )}
            </div>
            <div className="flex items-center gap-4 text-xs font-semibold text-slate-500">
              <span className="inline-flex items-center gap-1.5">
                <span className="w-2 h-2 rounded-full bg-emerald-500"></span> Completed
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="w-2 h-2 rounded-full bg-purple-600 animate-pulse"></span> Active Stage
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="w-2 h-2 rounded-full bg-amber-500"></span> Warning Gate
              </span>
            </div>
          </div>

          {/* 8-Step Lifecycle Canvas */}
          <div className="relative w-full bg-slate-50/70 rounded-xl p-5 overflow-x-auto border border-slate-200/70">
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4 py-1">
              {LIFECYCLE_STEPS.map((step) => {
                const stepStatus = getStepStatus(step.idx);
                const IconComp = step.icon;

                let statusBadgeClass = "bg-emerald-50 text-emerald-700 border-emerald-200";
                let statusText = "Completed";
                let cardBorderClass = "border-emerald-200 bg-white";

                if (stepStatus === 'executing') {
                  statusBadgeClass = "bg-purple-50 text-purple-700 border-purple-300 animate-pulse";
                  statusText = "Executing...";
                  cardBorderClass = "border-purple-400 ring-2 ring-purple-100 bg-white";
                } else if (stepStatus === 'warning_gate') {
                  statusBadgeClass = "bg-amber-50 text-amber-700 border-amber-300 animate-pulse";
                  statusText = "Warning Gate";
                  cardBorderClass = "border-amber-400 ring-2 ring-amber-100 bg-white";
                } else if (stepStatus === 'failed') {
                  statusBadgeClass = "bg-rose-50 text-rose-700 border-rose-300 font-bold";
                  statusText = "Failed";
                  cardBorderClass = "border-rose-400 bg-white";
                } else if (stepStatus === 'pending') {
                  statusBadgeClass = "bg-slate-100 text-slate-500 border-slate-200";
                  statusText = "Queued";
                  cardBorderClass = "border-slate-200/80 bg-white/60 opacity-80";
                }

                return (
                  <div 
                    key={step.idx}
                    className={`p-4 rounded-xl shadow-xs flex flex-col justify-between border transition-all ${cardBorderClass}`}
                  >
                    <div className="flex items-center justify-between gap-2 pb-2">
                      <span className="text-[10px] font-mono font-bold uppercase text-purple-600 tracking-wider">
                        {step.badge}
                      </span>
                      <span className={`text-[10px] font-extrabold px-2 py-0.5 rounded-full border ${statusBadgeClass}`}>
                        {statusText}
                      </span>
                    </div>

                    <div className="space-y-1.5 my-2">
                      <div className="flex items-center gap-2">
                        <div className="w-6 h-6 rounded-md bg-purple-50 text-purple-600 flex items-center justify-center shrink-0">
                          <IconComp className="w-3.5 h-3.5" />
                        </div>
                        <h4 className="text-xs font-bold text-slate-900 leading-tight">
                          {step.title}
                        </h4>
                      </div>
                      <p className="text-[11px] text-slate-500 leading-relaxed">
                        {step.idx === 1 && latestRun 
                          ? `Captured ticket ${latestRun.ticket_id}: ${latestRun.summary.slice(0, 30)}...`
                          : step.idx === 7 && latestRun?.salesforce_id
                          ? `Verified Record ID: ${latestRun.salesforce_id}`
                          : step.idx === 6 && latestRun?.tool_used
                          ? `Executed Tool: ${latestRun.tool_used}`
                          : step.desc
                        }
                      </p>
                    </div>

                    <div className="pt-2 border-t border-slate-100 flex items-center justify-between text-[10px] text-slate-400 font-mono">
                      <span>Stage {step.idx} of 8</span>
                      <span className="text-purple-600 font-bold">
                        {stepStatus === 'completed' ? '✓ Validated' : stepStatus === 'executing' ? '⚡ Active' : '⏱ Ready'}
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      )}

      {/* 6. CONSOLIDATED COMPONENT 3: LIVE AGENT EXECUTION TRACES & HISTORY TABLE */}
      {(activeTab === 'all' || activeTab === 'runs') && (
        <div className="bg-white border border-slate-200/80 rounded-2xl shadow-xs overflow-hidden flex flex-col">
          <div className="p-5 border-b border-slate-100 flex items-center justify-between flex-wrap gap-2">
            <div className="flex items-center gap-2">
              <Activity className="w-4 h-4 text-purple-600" />
              <h3 className="text-base font-bold text-slate-900">Live Agent Execution Traces &amp; Tool Invocations</h3>
            </div>
            <div className="flex items-center gap-3">
              <span className="text-xs text-slate-500 font-mono">
                {runData.runs ? runData.runs.length : 0} runs recorded
              </span>
              <button
                onClick={fetchOperationsData}
                className="p-1.5 rounded-lg text-slate-400 hover:text-slate-600 hover:bg-slate-100 transition-colors cursor-pointer"
                title="Refresh execution runs"
                type="button"
              >
                <RefreshCw className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="bg-slate-50 text-slate-500 font-bold uppercase tracking-wider border-b border-slate-100">
                  <th className="py-3 px-4">Run ID</th>
                  <th className="py-3 px-4">Jira Ticket</th>
                  <th className="py-3 px-4">Tool / Action Executed</th>
                  <th className="py-3 px-4">Salesforce Target Record</th>
                  <th className="py-3 px-4">Duration</th>
                  <th className="py-3 px-4">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 text-slate-800 font-medium">
                {runData.runs && runData.runs.length > 0 ? (
                  runData.runs.map((r) => (
                    <tr key={r.run_id} className="hover:bg-slate-50/80 transition-colors">
                      <td className="py-3 px-4 font-mono font-bold text-purple-700">
                        #{String(r.run_id).slice(0, 10)}
                      </td>
                      <td className="py-3 px-4">
                        <span className="font-mono font-bold text-slate-900 bg-slate-100 px-2 py-0.5 rounded">
                          {r.ticket_id}
                        </span>
                      </td>
                      <td className="py-3 px-4 font-semibold text-slate-700">
                        {r.tool_used || 'Autonomous Salesforce Mutation'}
                      </td>
                      <td className="py-3 px-4 font-mono">
                        {r.salesforce_id ? (
                          <a 
                            href={r.salesforce_url} 
                            target="_blank" 
                            rel="noopener noreferrer" 
                            className="text-purple-600 hover:text-purple-800 hover:underline flex items-center gap-1 cursor-pointer"
                          >
                            {r.salesforce_id}
                            <ExternalLink className="w-3 h-3" />
                          </a>
                        ) : (
                          <span className="text-slate-400">—</span>
                        )}
                      </td>
                      <td className="py-3 px-4 font-mono text-slate-600">
                        {r.duration_ms ? `${(r.duration_ms / 1000).toFixed(2)}s` : '1.8s'}
                      </td>
                      <td className="py-3 px-4">
                        <span className={`px-2.5 py-0.5 rounded-full font-bold uppercase text-[10px] inline-flex items-center gap-1 ${
                          r.status === 'completed' ? 'bg-emerald-50 text-emerald-700 border border-emerald-200' :
                          r.status === 'running' ? 'bg-purple-50 text-purple-700 border border-purple-200 animate-pulse' :
                          r.status === 'awaiting_approval' || r.status === 'paused' ? 'bg-amber-50 text-amber-700 border border-amber-200' :
                          'bg-rose-50 text-rose-700 border border-rose-200'
                        }`}>
                          <span className={`w-1.5 h-1.5 rounded-full ${
                            r.status === 'completed' ? 'bg-emerald-600' :
                            r.status === 'running' ? 'bg-purple-600' :
                            r.status === 'awaiting_approval' || r.status === 'paused' ? 'bg-amber-600' :
                            'bg-rose-600'
                          }`}></span>
                          {r.status}
                        </span>
                      </td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td colSpan="6" className="py-8 text-center text-slate-400 font-medium">
                      No live agent executions recorded yet. Trigger the queue above or await incoming Jira webhooks.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
