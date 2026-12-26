import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  ShieldCheck,
  RefreshCw,
  Inbox,
  Users,
  AlertTriangle,
  CheckCircle2,
  XCircle,
  Clock,
  Cloud,
  ExternalLink,
  MailWarning
} from 'lucide-react';
import { apiService } from '../services/apiService';

const LEVEL_LABEL = {
  1: 'Administrator',
  2: 'Higher authority'
};

function timeUntil(iso) {
  if (!iso) return null;
  const ms = new Date(iso).getTime() - Date.now();
  if (Number.isNaN(ms)) return null;
  if (ms <= 0) return 'expired';
  const hours = Math.round(ms / 3600000);
  if (hours < 1) return 'under an hour left';
  if (hours < 48) return `${hours} hour${hours === 1 ? '' : 's'} left`;
  return `${Math.round(hours / 24)} days left`;
}

export function ApprovalsPage() {
  const navigate = useNavigate();

  const [requests, setRequests] = useState([]);
  const [requestsLoading, setRequestsLoading] = useState(true);
  const [requestsError, setRequestsError] = useState(null);

  const [directory, setDirectory] = useState(null);
  const [directoryLoading, setDirectoryLoading] = useState(false);
  const [directoryError, setDirectoryError] = useState(null);

  const [projectKey, setProjectKey] = useState('');
  const [deciding, setDeciding] = useState(null);
  const [rejectingId, setRejectingId] = useState(null);
  const [rejectReason, setRejectReason] = useState('');
  const [banner, setBanner] = useState(null);
  // Lookups can take seconds, so a slow earlier reply must never overwrite a newer one.
  const latestDirectoryRequest = useRef(0);

  // Suggested keys come from the requests already loaded here. This page never waits on the
  // ticket or project endpoints, which call Jira and can take many seconds.
  const projectKeys = useMemo(() => {
    const keys = new Set();
    requests.forEach((r) => {
      const id = String(r.ticket_id || '');
      if (id.includes('-')) keys.add(id.split('-')[0].toUpperCase());
    });
    return Array.from(keys).sort();
  }, [requests]);

  const fetchRequests = useCallback(async () => {
    setRequestsLoading(true);
    setRequestsError(null);
    try {
      const data = await apiService.getMyApprovals();
      setRequests(Array.isArray(data) ? data : []);
    } catch (err) {
      setRequestsError(err?.message || 'Could not load your approvals.');
    } finally {
      setRequestsLoading(false);
    }
  }, []);

  const fetchDirectory = useCallback(async (refresh = false) => {
    const requestId = latestDirectoryRequest.current + 1;
    latestDirectoryRequest.current = requestId;
    setDirectoryLoading(true);
    setDirectoryError(null);
    try {
      const data = await apiService.getApproverDirectory({ projectKey, refresh });
      if (requestId !== latestDirectoryRequest.current) return;
      setDirectory(data);
    } catch (err) {
      if (requestId !== latestDirectoryRequest.current) return;
      setDirectory(null);
      setDirectoryError(err?.message || 'Could not read the approver list from the connected systems.');
    } finally {
      if (requestId === latestDirectoryRequest.current) setDirectoryLoading(false);
    }
  }, [projectKey]);

  useEffect(() => { fetchRequests(); }, [fetchRequests]);
  useEffect(() => { fetchDirectory(false); }, [fetchDirectory]);

  const handleDecision = async (request, decision, comments = null) => {
    setDeciding(request.request_id);
    setBanner(null);
    try {
      const res = await apiService.decideApproval(request.request_id, { decision, comments });
      setRequests((prev) => prev.filter((r) => r.request_id !== request.request_id));
      setRejectingId(null);
      setRejectReason('');
      if (decision === 'APPROVED' && res?.execution_unlocked === false) {
        setBanner({
          tone: 'warning',
          text: res.warning || `Your approval of ${request.ticket_id} was recorded, but the agent was not released. Open the ticket to check.`
        });
      } else {
        setBanner({
          tone: 'success',
          text: decision === 'APPROVED'
            ? `You approved ${request.ticket_id}. The agent can now continue.`
            : `You rejected ${request.ticket_id}. Nothing will be changed.`
        });
      }
    } catch (err) {
      setBanner({ tone: 'error', text: err?.message || 'Your decision could not be recorded.' });
    } finally {
      setDeciding(null);
    }
  };

  const contactable = directory?.approvers?.filter((a) => a.is_contactable) || [];
  const unreachable = directory?.approvers?.filter((a) => !a.is_contactable) || [];

  return (
    <div className="flex flex-col w-full space-y-6 animate-in fade-in duration-200 font-sans pb-12">
      {/* Page Header */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 bg-white p-6 rounded-2xl border border-slate-200/80 shadow-xs">
        <div className="space-y-1 min-w-0">
          <div className="flex items-center gap-3">
            <h1 className="text-2xl lg:text-3xl font-extrabold text-slate-900 tracking-tight">Approvals</h1>
            <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-semibold bg-amber-50 text-amber-700 border border-amber-200/60">
              <ShieldCheck className="w-3.5 h-3.5 text-amber-600" />
              Nothing changes without a decision
            </span>
          </div>
          <p className="text-xs text-slate-500 font-normal">
            Requests waiting on you, and the people the agent asks. Approvers are read from the Salesforce org and
            Jira account that are connected right now.
          </p>
        </div>

        <button
          onClick={() => { fetchRequests(); fetchDirectory(false); }}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-white border border-slate-200 hover:bg-slate-50 text-slate-700 text-xs font-semibold transition-colors shadow-xs cursor-pointer self-start lg:self-auto"
          type="button"
        >
          <RefreshCw className={`w-3.5 h-3.5 text-slate-500 ${requestsLoading ? 'animate-spin' : ''}`} />
          <span>Refresh</span>
        </button>
      </div>

      {banner && (
        <div
          role="status"
          className={`p-4 rounded-xl border text-xs font-semibold flex items-center gap-2 ${
            banner.tone === 'success'
              ? 'bg-emerald-50 border-emerald-200 text-emerald-800'
              : banner.tone === 'warning'
                ? 'bg-amber-50 border-amber-200 text-amber-900'
                : 'bg-rose-50 border-rose-200 text-rose-700'
          }`}
        >
          {banner.tone === 'success'
            ? <CheckCircle2 className="w-4 h-4 shrink-0" />
            : <AlertTriangle className="w-4 h-4 shrink-0" />}
          <span>{banner.text}</span>
        </div>
      )}

      {/* Metrics Strip */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <div className="bg-white p-5 rounded-2xl border border-slate-200/80 shadow-xs flex flex-col justify-between">
          <div className="flex items-center justify-between pb-2">
            <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Waiting on you</span>
            <div className="w-7 h-7 rounded-lg bg-amber-50 text-amber-600 flex items-center justify-center">
              <Inbox className="w-4 h-4" />
            </div>
          </div>
          <div className="flex flex-col gap-1">
            <div className="text-3xl font-extrabold text-slate-900 tracking-tight font-mono">{requests.length}</div>
            <div className="pt-2 border-t border-slate-100 flex items-center justify-between text-xs">
              <span className="text-slate-500">Nothing changed yet</span>
              <span className="text-amber-700 font-bold font-mono">Held</span>
            </div>
          </div>
        </div>

        <div className="bg-white p-5 rounded-2xl border border-slate-200/80 shadow-xs flex flex-col justify-between">
          <div className="flex items-center justify-between pb-2">
            <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Approvers who can be reached</span>
            <div className="w-7 h-7 rounded-lg bg-emerald-50 text-emerald-600 flex items-center justify-center">
              <Users className="w-4 h-4" />
            </div>
          </div>
          <div className="flex flex-col gap-1">
            <div className="text-3xl font-extrabold text-slate-900 tracking-tight font-mono">{contactable.length}</div>
            <div className="pt-2 border-t border-slate-100 flex items-center justify-between text-xs">
              <span className="text-slate-500">
                {directory?.jira_project_key ? `In ${directory.jira_project_key}` : 'Across the connected org'}
              </span>
              <span className={`font-bold font-mono ${unreachable.length ? 'text-amber-700' : 'text-emerald-700'}`}>
                {unreachable.length ? `${unreachable.length} unreachable` : 'All reachable'}
              </span>
            </div>
          </div>
        </div>

        <div className="bg-white p-5 rounded-2xl border border-slate-200/80 shadow-xs flex flex-col justify-between">
          <div className="flex items-center justify-between pb-2">
            <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Read from</span>
            <div className="w-7 h-7 rounded-lg bg-blue-50 text-blue-600 flex items-center justify-center">
              <Cloud className="w-4 h-4" />
            </div>
          </div>
          <div className="flex flex-col gap-1 min-w-0">
            <div className="text-sm font-bold text-slate-900 truncate font-mono">
              {directory?.connection?.jira_site || 'No Jira account'}
            </div>
            <div className="pt-2 border-t border-slate-100 flex items-center justify-between text-xs gap-2">
              <span className="text-slate-500 shrink-0">Salesforce org</span>
              <span className="text-blue-700 font-bold font-mono truncate">
                {directory?.connection?.salesforce_org_id || 'not connected'}
              </span>
            </div>
          </div>
        </div>
      </div>

      {/* Waiting for your approval */}
      <div className="bg-white border border-slate-200/80 rounded-2xl shadow-xs overflow-hidden flex flex-col">
        <div className="px-6 py-4 border-b border-slate-100 flex items-center justify-between">
          <h2 className="text-sm font-bold text-slate-900">Waiting for your approval</h2>
          <span className="text-[11px] text-slate-500">You only see requests that were sent to you</span>
        </div>

        {requestsError && (
          <div className="m-6 p-4 rounded-xl bg-rose-50 border border-rose-200 text-rose-700 text-xs font-semibold flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            <span>{requestsError}</span>
          </div>
        )}

        {!requestsError && requestsLoading && (
          <div className="p-6 text-xs text-slate-500">Loading your approvals…</div>
        )}

        {!requestsError && !requestsLoading && requests.length === 0 && (
          <div className="p-10 flex flex-col items-center text-center gap-2">
            <div className="w-12 h-12 rounded-full bg-emerald-50 text-emerald-600 flex items-center justify-center">
              <CheckCircle2 className="w-6 h-6" />
            </div>
            <p className="text-sm font-bold text-slate-800">Nothing is waiting on you</p>
            <p className="text-xs text-slate-500 max-w-md">
              When a ticket needs approval, the agent works out who can give it from the connected systems and sends
              it here, to Jira and by notification.
            </p>
          </div>
        )}

        <div className="divide-y divide-slate-100">
          {requests.map((request) => {
            const remaining = timeUntil(request.expires_at);
            const isBusy = deciding === request.request_id;
            return (
              <div key={request.request_id} className="p-6 space-y-4">
                <div className="flex flex-col lg:flex-row lg:items-start justify-between gap-3">
                  <div className="space-y-1 min-w-0">
                    <div className="flex items-center gap-2 flex-wrap">
                      <button
                        type="button"
                        onClick={() => navigate(`/tickets/${request.ticket_id}`)}
                        className="text-xs font-bold font-mono text-blue-700 hover:underline cursor-pointer inline-flex items-center gap-1"
                      >
                        {request.ticket_id}
                        <ExternalLink className="w-3 h-3" />
                      </button>
                      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold bg-slate-100 text-slate-600 border border-slate-200">
                        {LEVEL_LABEL[request.required_level] || `Level ${request.required_level}`}
                      </span>
                      {remaining && (
                        <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold border ${
                          remaining === 'expired'
                            ? 'bg-rose-50 text-rose-700 border-rose-200'
                            : 'bg-amber-50 text-amber-700 border-amber-200'
                        }`}>
                          <Clock className="w-3 h-3" />
                          {remaining}
                        </span>
                      )}
                    </div>
                    <p className="text-sm font-bold text-slate-900">{request.title}</p>
                    {request.action_summary && (
                      <p className="text-xs text-slate-600 leading-relaxed">{request.action_summary}</p>
                    )}
                    {request.requested_by && (
                      <p className="text-[11px] text-slate-500">Requested by {request.requested_by}</p>
                    )}
                  </div>

                  <div className="flex items-center gap-2 shrink-0">
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => handleDecision(request, 'APPROVED')}
                      className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 text-white text-xs font-bold transition-colors shadow-xs cursor-pointer"
                    >
                      <CheckCircle2 className="w-3.5 h-3.5" />
                      {isBusy ? 'Saving…' : 'Approve'}
                    </button>
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => {
                        setRejectingId(rejectingId === request.request_id ? null : request.request_id);
                        setRejectReason('');
                      }}
                      className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-white border border-rose-200 hover:bg-rose-50 disabled:opacity-50 text-rose-700 text-xs font-bold transition-colors shadow-xs cursor-pointer"
                    >
                      <XCircle className="w-3.5 h-3.5" />
                      Reject
                    </button>
                  </div>
                </div>

                {(request.risk_notes || []).length > 0 && (
                  <div className="p-3 rounded-lg bg-amber-50 border border-amber-200 text-xs text-amber-900 space-y-1">
                    <p className="font-semibold">Why this needs your approval:</p>
                    <ul className="list-disc pl-5 space-y-0.5">
                      {request.risk_notes.map((note, i) => <li key={i}>{note}</li>)}
                    </ul>
                  </div>
                )}

                {rejectingId === request.request_id && (
                  <div className="p-3 rounded-lg bg-slate-50 border border-slate-200 space-y-2">
                    <label htmlFor={`reject-${request.request_id}`} className="text-xs font-semibold text-slate-700">
                      Tell the requester why you are rejecting this
                    </label>
                    <textarea
                      id={`reject-${request.request_id}`}
                      value={rejectReason}
                      onChange={(e) => setRejectReason(e.target.value)}
                      rows={2}
                      className="w-full rounded-lg border border-slate-200 p-2 text-xs text-slate-800 focus:outline-none focus:ring-2 focus:ring-rose-200"
                      placeholder="For example: this profile is shared with other users, use a permission set instead."
                    />
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        disabled={isBusy || rejectReason.trim().length < 3}
                        onClick={() => handleDecision(request, 'REJECTED', rejectReason.trim())}
                        className="px-3 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-700 disabled:opacity-50 text-white text-xs font-bold cursor-pointer"
                      >
                        Confirm rejection
                      </button>
                      <button
                        type="button"
                        onClick={() => { setRejectingId(null); setRejectReason(''); }}
                        className="px-3 py-1.5 rounded-lg bg-white border border-slate-200 hover:bg-slate-50 text-slate-700 text-xs font-semibold cursor-pointer"
                      >
                        Cancel
                      </button>
                    </div>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </div>

      {/* Who can approve */}
      <div className="bg-white border border-slate-200/80 rounded-2xl shadow-xs overflow-hidden flex flex-col">
        <div className="px-6 py-4 border-b border-slate-100 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="space-y-0.5">
            <h2 className="text-sm font-bold text-slate-900">Who the agent asks</h2>
            <p className="text-[11px] text-slate-500">
              Read from the connected systems each time. Change the connected org or Jira account and this list changes with it.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <input
              value={projectKey}
              onChange={(e) => setProjectKey(e.target.value.toUpperCase().trim())}
              placeholder="All projects"
              list="approvals-project-keys"
              className="px-3 py-2 rounded-xl border border-slate-200 bg-white text-xs font-semibold text-slate-700 w-36"
              aria-label="Jira project key, or blank for the whole org"
            />
            <datalist id="approvals-project-keys">
              {projectKeys.map((key) => <option key={key} value={key} />)}
            </datalist>
            <button
              type="button"
              onClick={() => fetchDirectory(true)}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-white border border-slate-200 hover:bg-slate-50 text-slate-700 text-xs font-semibold transition-colors shadow-xs cursor-pointer"
            >
              <RefreshCw className={`w-3.5 h-3.5 text-slate-500 ${directoryLoading ? 'animate-spin' : ''}`} />
              <span>Re-read connected systems</span>
            </button>
          </div>
        </div>

        {directoryError && (
          <div className="m-6 p-4 rounded-xl bg-rose-50 border border-rose-200 text-rose-700 text-xs font-semibold flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            <span>{directoryError}</span>
          </div>
        )}

        {!directoryError && (directory?.warnings || []).length > 0 && (
          <div className="mx-6 mt-6 p-3 rounded-lg bg-amber-50 border border-amber-200 text-xs text-amber-900 space-y-1">
            <p className="font-semibold">Worth knowing:</p>
            <ul className="list-disc pl-5 space-y-0.5">
              {directory.warnings.map((w, i) => <li key={i}>{w}</li>)}
            </ul>
          </div>
        )}

        {!directoryError && directory && directory.approvers.length === 0 && !directoryLoading && (
          <div className="p-10 flex flex-col items-center text-center gap-2">
            <div className="w-12 h-12 rounded-full bg-rose-50 text-rose-600 flex items-center justify-center">
              <AlertTriangle className="w-6 h-6" />
            </div>
            <p className="text-sm font-bold text-slate-800">No one was found who can approve</p>
            <p className="text-xs text-slate-500 max-w-md">
              Add an administrator to this Jira project, or record one in the connected Salesforce org, then re-read
              the connected systems. Until then the agent will hold these tickets for a human.
            </p>
          </div>
        )}

        {!directoryError && (directory?.approvers || []).length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="bg-slate-50 text-slate-500">
                <tr>
                  <th className="text-left font-bold uppercase tracking-wider px-6 py-3">Person</th>
                  <th className="text-left font-bold uppercase tracking-wider px-6 py-3">Can approve</th>
                  <th className="text-left font-bold uppercase tracking-wider px-6 py-3">Found in</th>
                  <th className="text-left font-bold uppercase tracking-wider px-6 py-3">Can be reached</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {directory.approvers.map((approver, i) => (
                  <tr key={`${approver.name}-${i}`} className="hover:bg-slate-50/60">
                    <td className="px-6 py-3">
                      <div className="font-bold text-slate-900">{approver.name}</div>
                      <div className="text-[11px] text-slate-500 font-mono">{approver.email || 'no email found'}</div>
                    </td>
                    <td className="px-6 py-3">
                      <span className={`inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-semibold border ${
                        approver.level >= 2
                          ? 'bg-purple-50 text-purple-700 border-purple-200'
                          : 'bg-slate-100 text-slate-600 border-slate-200'
                      }`}>
                        {LEVEL_LABEL[approver.level] || `Level ${approver.level}`}
                      </span>
                    </td>
                    <td className="px-6 py-3 text-slate-600">{approver.source_detail || approver.source}</td>
                    <td className="px-6 py-3">
                      {approver.is_contactable ? (
                        <span className="inline-flex items-center gap-1 text-emerald-700 font-semibold">
                          <CheckCircle2 className="w-3.5 h-3.5" /> Yes
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 text-amber-700 font-semibold" title="No usable email address was found in either system">
                          <MailWarning className="w-3.5 h-3.5" /> No email found
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

export default ApprovalsPage;
