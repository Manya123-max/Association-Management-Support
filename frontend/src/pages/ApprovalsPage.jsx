import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  RefreshCw,
  AlertTriangle,
  CheckCircle2,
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
  if (ms <= 0) return 'Expired';
  const mins = Math.round(ms / 60000);
  if (mins < 60) return `Expires in ${mins}m`;
  const hours = Math.round(ms / 3600000);
  if (hours < 48) return `Expires in ${hours}h`;
  return `Expires in ${Math.round(hours / 24)}d`;
}

export function ApprovalsPage() {
  const navigate = useNavigate();

  const [activeTab, setActiveTab] = useState('waiting');
  const [requests, setRequests] = useState([]);
  const [decidedRequests, setDecidedRequests] = useState([]);
  const [selectedRequestId, setSelectedRequestId] = useState(null);
  const [requestsLoading, setRequestsLoading] = useState(true);
  const [requestsError, setRequestsError] = useState(null);

  const [directory, setDirectory] = useState(null);
  const [directoryLoading, setDirectoryLoading] = useState(false);
  const [directoryError, setDirectoryError] = useState(null);

  const [projectKey, setProjectKey] = useState('');
  const [deciding, setDeciding] = useState(null);
  const [rejectReason, setRejectReason] = useState('');
  const [banner, setBanner] = useState(null);
  const latestDirectoryRequest = useRef(0);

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
      const list = Array.isArray(data) ? data : [];
      setRequests(list);
      setSelectedRequestId((prev) =>
        prev && list.some((item) => item.request_id === prev)
          ? prev
          : list[0]?.request_id || null
      );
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
      setDirectoryError(
        err?.message || 'Could not read the approver list from the connected systems.'
      );
    } finally {
      if (requestId === latestDirectoryRequest.current) setDirectoryLoading(false);
    }
  }, [projectKey]);

  useEffect(() => {
    fetchRequests();
  }, [fetchRequests]);

  useEffect(() => {
    fetchDirectory(false);
  }, [fetchDirectory]);

  const handleDecision = async (request, decision, comments = null) => {
    setDeciding(request.request_id);
    setBanner(null);
    try {
      const res = await apiService.decideApproval(request.request_id, { decision, comments });
      setRequests((prev) => {
        const remaining = prev.filter((r) => r.request_id !== request.request_id);
        setSelectedRequestId(remaining[0]?.request_id || null);
        return remaining;
      });
      setDecidedRequests((prev) => [
        { ...request, decision, comments, decided_at: new Date().toISOString() },
        ...prev
      ]);
      setRejectReason('');

      if (decision === 'APPROVED' && res?.execution_unlocked === false) {
        setBanner({
          tone: 'warning',
          text:
            res.warning ||
            `Your approval of ${request.ticket_id} was recorded, but the agent was not released. Open the ticket to check.`
        });
      } else {
        setBanner({
          tone: 'success',
          text:
            decision === 'APPROVED'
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

  const visibleList = activeTab === 'waiting' ? requests : decidedRequests;
  const selectedRequest =
    visibleList.find((r) => r.request_id === selectedRequestId) || visibleList[0] || null;

  return (
    <div className="flex flex-col gap-6 font-poppins pb-8">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="font-headline text-[24px] leading-[32px] tracking-[-0.3px] font-semibold text-rn-ink">
            Approvals
          </h1>
          <p className="text-[13px] text-rn-ink-secondary">
            Review proposed Salesforce changes before AI agents execute them.
          </p>
        </div>

        <button
          type="button"
          onClick={() => {
            fetchRequests();
            fetchDirectory(false);
          }}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-rn-surface border border-rn-border hover:bg-rn-surface-muted text-rn-ink text-[13px] font-medium transition-colors cursor-pointer"
        >
          <RefreshCw className={`w-4 h-4 text-rn-ink ${requestsLoading ? 'animate-spin' : ''}`} />
          <span>Refresh</span>
        </button>
      </div>

      {banner && (
        <div
          role="status"
          className={`p-3.5 rounded-[12px] border text-[13px] font-medium flex items-center gap-2 ${
            banner.tone === 'success'
              ? 'bg-rn-success-bg border-rn-success-border text-rn-success-text'
              : banner.tone === 'warning'
              ? 'bg-rn-warning-bg border-rn-warning-border text-rn-warning-text'
              : 'bg-rn-danger-bg border-rn-danger-border text-rn-danger-text'
          }`}
        >
          {banner.tone === 'success' ? (
            <CheckCircle2 className="w-4 h-4 shrink-0" />
          ) : (
            <AlertTriangle className="w-4 h-4 shrink-0" />
          )}
          <span>{banner.text}</span>
        </div>
      )}

      {/* Tabs */}
      <div className="border-b border-rn-border flex items-center gap-6" role="tablist">
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'waiting'}
          onClick={() => {
            setActiveTab('waiting');
            setSelectedRequestId(requests[0]?.request_id || null);
          }}
          className={`pb-2 border-b-2 text-[13px] font-medium transition-colors cursor-pointer ${
            activeTab === 'waiting'
              ? 'border-rn-primary text-rn-primary'
              : 'border-transparent text-rn-ink-secondary hover:text-rn-ink'
          }`}
        >
          Waiting on me ({requests.length})
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'decided'}
          onClick={() => {
            setActiveTab('decided');
            setSelectedRequestId(decidedRequests[0]?.request_id || null);
          }}
          className={`pb-2 border-b-2 text-[13px] font-medium transition-colors cursor-pointer ${
            activeTab === 'decided'
              ? 'border-rn-primary text-rn-primary'
              : 'border-transparent text-rn-ink-secondary hover:text-rn-ink'
          }`}
        >
          Decided ({decidedRequests.length})
        </button>
      </div>

      {/* Two-Pane Inbox */}
      {requestsError ? (
        <div className="p-4 rounded-[12px] bg-rn-danger-bg border border-rn-danger-border text-rn-danger-text text-[13px] font-medium flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0" />
          <span>{requestsError}</span>
        </div>
      ) : requestsLoading && requests.length === 0 ? (
        <div className="bg-rn-surface border border-rn-border rounded-[12px] p-8 text-[13px] text-rn-ink-secondary">
          Loading your approvals…
        </div>
      ) : visibleList.length === 0 ? (
        <div className="bg-rn-surface border border-rn-border rounded-[12px] p-10 flex flex-col items-center text-center gap-2 shadow-sm">
          <div className="w-12 h-12 rounded-full bg-rn-success-bg border border-rn-success-border text-rn-success-text flex items-center justify-center">
            <CheckCircle2 className="w-6 h-6" />
          </div>
          <p className="text-[15px] font-semibold text-rn-ink">
            {activeTab === 'waiting' ? 'Nothing is waiting on you' : 'No decisions recorded in this session'}
          </p>
          <p className="text-[13px] text-rn-ink-secondary max-w-md">
            When a ticket needs approval, the agent works out who can give it from the connected systems and sends it here, to Jira and by notification.
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-12 gap-6 items-start">
          {/* Left List (4 cols) */}
          <section
            aria-label="Approval requests"
            className="col-span-12 lg:col-span-4 bg-rn-surface border border-rn-border rounded-[12px] shadow-sm divide-y divide-rn-border overflow-hidden"
          >
            {visibleList.map((request) => {
              const isSelected = selectedRequest?.request_id === request.request_id;
              const remaining = timeUntil(request.expires_at);
              return (
                <button
                  key={request.request_id}
                  type="button"
                  onClick={() => {
                    setSelectedRequestId(request.request_id);
                    setRejectReason('');
                  }}
                  className={`w-full text-left p-4 flex flex-col gap-1 transition-colors cursor-pointer ${
                    isSelected
                      ? 'bg-rn-primary-container/50 border-l-4 border-rn-primary'
                      : 'hover:bg-rn-surface-muted'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-sourcecode text-[12px] font-medium text-rn-primary">
                      {request.ticket_id}
                    </span>
                    {request.decision ? (
                      <span
                        className={`text-[11px] font-medium px-2 py-0.5 rounded-full border ${
                          request.decision === 'APPROVED'
                            ? 'bg-rn-success-bg text-rn-success-text border-rn-success-border'
                            : 'bg-rn-danger-bg text-rn-danger-text border-rn-danger-border'
                        }`}
                      >
                        {request.decision}
                      </span>
                    ) : remaining ? (
                      <span
                        className={`text-[12px] font-medium tabular-nums ${
                          remaining === 'Expired' ? 'text-rn-danger-text' : 'text-rn-warning-text'
                        }`}
                      >
                        {remaining}
                      </span>
                    ) : null}
                  </div>
                  <p className="text-[13px] font-medium text-rn-ink">{request.title}</p>
                  <p className="text-[12px] text-rn-ink-secondary tabular-nums">
                    {request.requested_by ? `Requester: ${request.requested_by} · ` : ''}
                    {LEVEL_LABEL[request.required_level] || `Level ${request.required_level}`}
                  </p>
                </button>
              );
            })}
          </section>

          {/* Right Detail (8 cols) */}
          {selectedRequest && (
            <section
              aria-label="Approval detail"
              className="col-span-12 lg:col-span-8 bg-rn-surface border border-rn-border rounded-[12px] shadow-sm flex flex-col overflow-hidden"
            >
              <div className="p-6 flex flex-col gap-4">
                <header className="flex flex-wrap items-start justify-between gap-4 pb-4 border-b border-rn-border">
                  <div>
                    <button
                      type="button"
                      onClick={() => navigate(`/tickets/${selectedRequest.ticket_id}`)}
                      className="font-sourcecode text-[12px] font-medium text-rn-primary hover:underline inline-flex items-center gap-1 cursor-pointer"
                    >
                      <span>{selectedRequest.ticket_id}</span>
                      <ExternalLink className="w-3 h-3" />
                    </button>
                    <h2 className="text-[15px] font-semibold text-rn-ink mt-1">
                      {selectedRequest.title}
                    </h2>
                  </div>

                  <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-rn-warning-bg text-rn-warning-text border border-rn-warning-border text-[12px] font-medium">
                    <AlertTriangle className="w-3.5 h-3.5" aria-hidden="true" />
                    {LEVEL_LABEL[selectedRequest.required_level] || `Level ${selectedRequest.required_level}`}
                  </span>
                </header>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <div className="p-3 rounded-lg bg-rn-surface-muted border border-rn-border">
                    <p className="text-[12px] font-medium text-rn-ink-variant">
                      Target Salesforce Org
                    </p>
                    <p className="font-sourcecode text-[12px] text-rn-ink mt-1 truncate">
                      {directory?.connection?.salesforce_org_id || 'Connected Salesforce Org'}
                    </p>
                  </div>
                  <div className="p-3 rounded-lg bg-rn-surface-muted border border-rn-border">
                    <p className="text-[12px] font-medium text-rn-ink-variant">Jira Site</p>
                    <p className="text-[13px] font-medium text-rn-ink mt-1 truncate">
                      {directory?.connection?.jira_site || 'Connected Jira Site'}
                    </p>
                  </div>
                </div>

                {/* What will change */}
                <div>
                  <h3 className="text-[12px] font-medium text-rn-ink-secondary uppercase tracking-wider mb-1.5">
                    What will change
                  </h3>
                  <div className="border border-rn-border rounded-lg overflow-hidden">
                    <table className="w-full text-left border-collapse">
                      <thead className="bg-rn-surface-muted border-b border-rn-border">
                        <tr>
                          <th className="px-4 py-2 text-[12px] font-medium text-rn-ink-variant">
                            Proposed Action
                          </th>
                          <th className="px-4 py-2 text-[12px] font-medium text-rn-ink-variant">
                            Ticket
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-rn-border text-[13px]">
                        <tr>
                          <td className="px-4 py-2.5 text-rn-ink">
                            {selectedRequest.action_summary || 'Proposed Salesforce mutation awaiting sign-off'}
                          </td>
                          <td className="px-4 py-2.5 font-sourcecode text-[12px] text-rn-primary whitespace-nowrap">
                            {selectedRequest.ticket_id}
                          </td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                </div>

                {(selectedRequest.risk_notes || []).length > 0 && (
                  <div>
                    <h3 className="text-[12px] font-medium text-rn-ink-secondary uppercase tracking-wider mb-1">
                      Reason
                    </h3>
                    <ul className="list-disc pl-5 text-[13px] text-rn-ink space-y-0.5">
                      {selectedRequest.risk_notes.map((note, i) => (
                        <li key={i}>{note}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>

              {activeTab === 'waiting' && (
                <footer className="p-4 border-t border-rn-border bg-rn-surface-muted flex flex-wrap items-center justify-between gap-3">
                  <input
                    type="text"
                    value={rejectReason}
                    onChange={(e) => setRejectReason(e.target.value)}
                    aria-label="Rejection reason (required to reject)"
                    placeholder="Comment required to reject..."
                    className="flex-1 min-w-[200px] px-3 py-2 rounded-lg bg-rn-surface border border-rn-border text-[13px] text-rn-ink focus:border-rn-primary focus:outline-none"
                  />
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={deciding === selectedRequest.request_id || rejectReason.trim().length < 3}
                      onClick={() =>
                        handleDecision(selectedRequest, 'REJECTED', rejectReason.trim())
                      }
                      className="px-4 py-2 rounded-lg bg-rn-danger-bg text-rn-danger-text border border-rn-danger-border hover:opacity-90 disabled:opacity-40 text-[13px] font-medium cursor-pointer"
                    >
                      Reject
                    </button>
                    <button
                      type="button"
                      disabled={deciding === selectedRequest.request_id}
                      onClick={() => handleDecision(selectedRequest, 'APPROVED')}
                      className="px-4 py-2 rounded-lg bg-rn-primary text-white hover:bg-rn-primary-hover disabled:opacity-50 text-[14px] font-medium cursor-pointer"
                    >
                      {deciding === selectedRequest.request_id ? 'Saving…' : 'Approve'}
                    </button>
                  </div>
                </footer>
              )}
            </section>
          )}
        </div>
      )}

      {/* Who can approve table */}
      <section className="bg-rn-surface border border-rn-border rounded-[12px] shadow-sm overflow-hidden">
        <header className="px-6 py-4 border-b border-rn-border flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div>
            <h2 className="text-[15px] font-semibold text-rn-ink">Who can approve</h2>
            <p className="text-[13px] text-rn-ink-secondary">
              Read from connected Salesforce org and Jira site
            </p>
          </div>
          <div className="flex items-center gap-2">
            <input
              value={projectKey}
              onChange={(e) => setProjectKey(e.target.value.toUpperCase().trim())}
              placeholder="All projects"
              list="approvals-project-keys"
              className="px-3 py-1.5 rounded-lg border border-rn-border bg-rn-surface text-[12px] font-medium text-rn-ink w-36 focus:border-rn-primary focus:outline-none"
              aria-label="Jira project key, or blank for the whole org"
            />
            <datalist id="approvals-project-keys">
              {projectKeys.map((key) => (
                <option key={key} value={key} />
              ))}
            </datalist>
            <button
              type="button"
              onClick={() => fetchDirectory(true)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-rn-surface border border-rn-border hover:bg-rn-surface-muted text-rn-ink text-[12px] font-medium cursor-pointer"
            >
              <RefreshCw
                className={`w-3.5 h-3.5 text-rn-ink ${directoryLoading ? 'animate-spin' : ''}`}
              />
              <span>Re-read connected systems</span>
            </button>
          </div>
        </header>

        {directoryError && (
          <div className="m-6 p-4 rounded-lg bg-rn-danger-bg border border-rn-danger-border text-rn-danger-text text-[13px] font-medium flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            <span>{directoryError}</span>
          </div>
        )}

        {!directoryError && (directory?.warnings || []).length > 0 && (
          <div className="mx-6 mt-4 p-3 rounded-lg bg-rn-warning-bg border border-rn-warning-border text-[12px] text-rn-warning-text space-y-1">
            <p className="font-medium">Worth knowing:</p>
            <ul className="list-disc pl-5 space-y-0.5">
              {directory.warnings.map((w, i) => (
                <li key={i}>{w}</li>
              ))}
            </ul>
          </div>
        )}

        {!directoryError && directory && directory.approvers.length === 0 && !directoryLoading && (
          <div className="p-8 flex flex-col items-center text-center gap-2">
            <div className="w-10 h-10 rounded-full bg-rn-danger-bg text-rn-danger flex items-center justify-center">
              <AlertTriangle className="w-5 h-5" />
            </div>
            <p className="text-[14px] font-semibold text-rn-ink">No one was found who can approve</p>
            <p className="text-[13px] text-rn-ink-secondary max-w-md">
              Add an administrator to this Jira project, or record one in the connected Salesforce org, then re-read the connected systems.
            </p>
          </div>
        )}

        {!directoryError && (directory?.approvers || []).length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead className="bg-rn-surface-muted border-b border-rn-border">
                <tr>
                  <th className="px-4 py-2.5 text-[12px] font-medium text-rn-ink-variant uppercase">
                    Person
                  </th>
                  <th className="px-4 py-2.5 text-[12px] font-medium text-rn-ink-variant uppercase">
                    Can approve
                  </th>
                  <th className="px-4 py-2.5 text-[12px] font-medium text-rn-ink-variant uppercase">
                    Found in
                  </th>
                  <th className="px-4 py-2.5 text-[12px] font-medium text-rn-ink-variant uppercase">
                    Reachable
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-rn-border">
                {directory.approvers.map((approver, i) => (
                  <tr key={`${approver.name}-${i}`} className="hover:bg-rn-surface-muted/60">
                    <td className="px-4 py-2.5">
                      <p className="text-[13px] font-medium text-rn-ink">{approver.name}</p>
                      <p className="text-[12px] text-rn-ink-secondary font-sourcecode">
                        {approver.email || 'no email found'}
                      </p>
                    </td>
                    <td className="px-4 py-2.5">
                      <span className="px-2.5 py-0.5 rounded-full bg-rn-surface-muted border border-rn-border text-[12px] font-medium text-rn-ink">
                        {LEVEL_LABEL[approver.level] || `Level ${approver.level}`}
                      </span>
                    </td>
                    <td className="px-4 py-2.5 text-[13px] text-rn-ink">
                      {approver.source_detail || approver.source}
                    </td>
                    <td className="px-4 py-2.5">
                      {approver.is_contactable ? (
                        <span className="inline-flex items-center gap-1 text-rn-success-text text-[12px] font-medium">
                          <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
                          Yes
                        </span>
                      ) : (
                        <span
                          className="inline-flex items-center gap-1 text-rn-warning-text text-[12px] font-medium"
                          title="No usable email address was found in either system"
                        >
                          <MailWarning className="w-3.5 h-3.5" aria-hidden="true" />
                          No email found
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

export default ApprovalsPage;
