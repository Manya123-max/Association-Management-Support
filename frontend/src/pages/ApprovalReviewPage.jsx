import React, { useState, useEffect, useCallback } from 'react';
import { useParams, useSearchParams, useNavigate } from 'react-router-dom';
import { ShieldCheck, CheckCircle2, XCircle, AlertTriangle, Clock } from 'lucide-react';
import { apiService } from '../services/apiService';

/**
 * Opened by the link in an approval email. The link only brings the request up for review;
 * approving is a separate, deliberate action on this page.
 */
export function ApprovalReviewPage() {
  const { requestId } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();

  const [request, setRequest] = useState(null);
  const [approverEmail, setApproverEmail] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [deciding, setDeciding] = useState(false);
  const [outcome, setOutcome] = useState(null);
  const [showReject, setShowReject] = useState(false);
  const [reason, setReason] = useState('');

  const token = searchParams.get('t');

  useEffect(() => {
    let cancelled = false;
    if (!token) {
      // Without a link token there is nothing to exchange; the inbox is the way in.
      navigate('/approvals', { replace: true });
      return;
    }
    (async () => {
      try {
        const res = await apiService.openApprovalFromLink(requestId, token, searchParams.get('c'));
        if (cancelled) return;
        setRequest(res.request);
        setApproverEmail(res.approver_email);
        // Keep the token out of the address bar, history and any referrer.
        const next = new URLSearchParams(searchParams);
        next.delete('t');
        next.delete('c');
        setSearchParams(next, { replace: true });
      } catch (err) {
        if (!cancelled) setError(err?.message || 'This link could not be opened.');
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [requestId, token]);

  const decide = useCallback(async (decision, comments = null) => {
    setDeciding(true);
    setError(null);
    try {
      const res = await apiService.decideApproval(requestId, { decision, comments });
      setOutcome({ decision, executionUnlocked: res?.execution_unlocked !== false, warning: res?.warning });
    } catch (err) {
      setError(err?.message || 'Your decision could not be recorded.');
    } finally {
      setDeciding(false);
    }
  }, [requestId]);

  if (loading) {
    return <Centered>Opening this request…</Centered>;
  }

  if (error && !request) {
    return (
      <Centered>
        <div className="flex flex-col items-center gap-3 text-center max-w-sm">
          <div className="w-12 h-12 rounded-full bg-rose-50 text-rose-600 flex items-center justify-center">
            <AlertTriangle className="w-6 h-6" />
          </div>
          <p className="text-sm font-bold text-slate-900">This link could not be opened</p>
          <p className="text-xs text-slate-600">{error}</p>
          <button
            type="button"
            onClick={() => navigate('/approvals')}
            className="px-4 py-2 rounded-xl bg-slate-900 text-white text-xs font-bold cursor-pointer"
          >
            Go to approvals
          </button>
        </div>
      </Centered>
    );
  }

  if (outcome) {
    const approved = outcome.decision === 'APPROVED';
    return (
      <Centered>
        <div className="flex flex-col items-center gap-3 text-center max-w-md">
          <div className={`w-12 h-12 rounded-full flex items-center justify-center ${approved ? 'bg-emerald-50 text-emerald-600' : 'bg-slate-100 text-slate-600'}`}>
            {approved ? <CheckCircle2 className="w-6 h-6" /> : <XCircle className="w-6 h-6" />}
          </div>
          <p className="text-sm font-bold text-slate-900">
            {approved ? `You approved ${request.ticket_id}` : `You rejected ${request.ticket_id}`}
          </p>
          <p className="text-xs text-slate-600">
            {approved
              ? 'The agent can now carry out the change. Whoever raised it has been told.'
              : 'Nothing will be changed. Whoever raised it has been told, with your reason.'}
          </p>
          {outcome.warning && (
            <p className="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-lg p-3">{outcome.warning}</p>
          )}
          <button
            type="button"
            onClick={() => navigate(`/tickets/${request.ticket_id}`)}
            className="px-4 py-2 rounded-xl bg-slate-900 text-white text-xs font-bold cursor-pointer"
          >
            Open the ticket
          </button>
        </div>
      </Centered>
    );
  }

  const alreadyDecided = request.status && request.status !== 'PENDING';

  return (
    <div className="min-h-screen w-full bg-slate-50 p-6 font-sans">
      <div className="max-w-xl mx-auto space-y-4 pt-8">
        <div className="flex items-center gap-2">
          <ShieldCheck className="w-5 h-5 text-amber-600" />
          <h1 className="text-lg font-extrabold text-slate-900">Approval needed</h1>
        </div>

        <div className="bg-white rounded-2xl border border-slate-200/80 shadow-xs p-6 space-y-4">
          <div className="space-y-1">
            <p className="text-xs font-mono font-bold text-blue-700">{request.ticket_id}</p>
            <p className="text-sm font-bold text-slate-900">{request.title}</p>
            {request.requested_by && (
              <p className="text-[11px] text-slate-500">Requested by {request.requested_by}</p>
            )}
            {approverEmail && (
              <p className="text-[11px] text-slate-500">You are reviewing this as {approverEmail}</p>
            )}
          </div>

          {request.action_summary && (
            <div className="space-y-1">
              <p className="text-xs font-semibold text-slate-700">What the agent would do</p>
              <p className="text-xs text-slate-600 leading-relaxed">{request.action_summary}</p>
            </div>
          )}

          {(request.risk_notes || []).length > 0 && (
            <div className="p-3 rounded-lg bg-amber-50 border border-amber-200 text-xs text-amber-900 space-y-1">
              <p className="font-semibold">Why this needs your approval:</p>
              <ul className="list-disc pl-5 space-y-0.5">
                {request.risk_notes.map((note, i) => <li key={i}>{note}</li>)}
              </ul>
            </div>
          )}

          {request.expires_at && (
            <p className="text-[11px] text-slate-500 flex items-center gap-1">
              <Clock className="w-3 h-3" />
              Expires {new Date(request.expires_at).toLocaleString()}
            </p>
          )}

          {error && (
            <div role="alert" className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-xs text-rose-700">
              {error}
            </div>
          )}

          {alreadyDecided ? (
            <p className="text-xs text-slate-600 bg-slate-50 border border-slate-200 rounded-lg p-3">
              This request was already {request.status.toLowerCase()}
              {request.decided_by ? ` by ${request.decided_by}` : ''}. Nothing further is needed.
            </p>
          ) : showReject ? (
            <div className="space-y-2">
              <label htmlFor="reason" className="text-xs font-semibold text-slate-700">
                Tell the requester why you are rejecting this
              </label>
              <textarea
                id="reason"
                rows={3}
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                className="w-full rounded-lg border border-slate-200 p-2 text-xs"
                placeholder="For example: this profile is shared with other users."
              />
              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={deciding || reason.trim().length < 3}
                  onClick={() => decide('REJECTED', reason.trim())}
                  className="px-3 py-2 rounded-xl bg-rose-600 hover:bg-rose-700 disabled:opacity-50 text-white text-xs font-bold cursor-pointer"
                >
                  Confirm rejection
                </button>
                <button
                  type="button"
                  onClick={() => setShowReject(false)}
                  className="px-3 py-2 rounded-xl bg-white border border-slate-200 text-slate-700 text-xs font-semibold cursor-pointer"
                >
                  Cancel
                </button>
              </div>
            </div>
          ) : (
            <div className="flex items-center gap-2 pt-1">
              <button
                type="button"
                disabled={deciding}
                onClick={() => decide('APPROVED')}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 text-white text-xs font-bold cursor-pointer"
              >
                <CheckCircle2 className="w-3.5 h-3.5" />
                {deciding ? 'Saving…' : 'Approve'}
              </button>
              <button
                type="button"
                disabled={deciding}
                onClick={() => setShowReject(true)}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-white border border-rose-200 hover:bg-rose-50 text-rose-700 text-xs font-bold cursor-pointer"
              >
                <XCircle className="w-3.5 h-3.5" />
                Reject
              </button>
            </div>
          )}
        </div>

        <p className="text-[11px] text-slate-500 text-center">
          Nothing has been changed in Salesforce, and nothing will be until you approve.
        </p>
      </div>
    </div>
  );
}

function Centered({ children }) {
  return (
    <div className="min-h-screen w-full flex items-center justify-center bg-slate-50 p-6 font-sans text-xs text-slate-600">
      {children}
    </div>
  );
}

export default ApprovalReviewPage;
