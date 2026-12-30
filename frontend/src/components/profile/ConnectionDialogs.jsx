import React, { useCallback, useEffect, useState } from 'react';
import { apiService } from '../../services/apiService';

const PRIMARY =
  'px-4 py-2 rounded-xl bg-purple-600 hover:bg-purple-700 text-white text-xs font-bold cursor-pointer disabled:opacity-50';
const SECONDARY =
  'px-3.5 py-2 rounded-xl border border-slate-200 text-xs font-semibold text-slate-600 hover:bg-slate-50 cursor-pointer';
const INPUT = 'w-full px-3 py-2 rounded-xl border border-slate-200 text-xs text-slate-900';

export function Dialog({ title, onClose, children }) {
  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  return (
    <div className="fixed inset-0 !m-0 z-50 bg-slate-900/40 flex items-center justify-center p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="bg-white rounded-2xl border border-slate-200 shadow-xl w-full max-w-md p-6 space-y-4 max-h-full overflow-y-auto"
      >
        <h3 className="text-base font-bold text-slate-900">{title}</h3>
        {children}
      </div>
    </div>
  );
}

export function ConfirmDialog({ title, message, confirmLabel, onConfirm, onClose }) {
  const [working, setWorking] = useState(false);
  const confirm = async () => {
    setWorking(true);
    await onConfirm();
    onClose();
  };
  return (
    <Dialog title={title} onClose={onClose}>
      <p className="text-xs text-slate-600 leading-relaxed">{message}</p>
      <div className="flex justify-end gap-2">
        <button type="button" autoFocus onClick={onClose} className={SECONDARY}>Cancel</button>
        <button type="button" onClick={confirm} disabled={working} className={PRIMARY}>
          {working ? 'Working…' : confirmLabel}
        </button>
      </div>
    </Dialog>
  );
}

/** Shown after Atlassian sign-in when the account gave access to more than one Jira site. */
export function JiraSitePicker({ selection, onSaved, onClose }) {
  const [sites, setSites] = useState(null);
  const [chosen, setChosen] = useState([]);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let active = true;
    apiService
      .getJiraSitesToSave(selection)
      .then((res) => active && setSites(res.sites))
      .catch((err) => active && setError(err.message || 'Could not load the sites.'));
    return () => {
      active = false;
    };
  }, [selection]);

  const toggle = (id) => setChosen((ids) => (ids.includes(id) ? ids.filter((i) => i !== id) : [...ids, id]));

  const save = async (e) => {
    e.preventDefault();
    setSaving(true);
    setError('');
    try {
      const res = await apiService.saveJiraSites(selection, chosen);
      onSaved(res.message);
    } catch (err) {
      setError(err.message || 'Could not save the sites.');
      setSaving(false);
    }
  };

  return (
    <Dialog title="Choose Jira sites" onClose={onClose}>
      <form onSubmit={save} className="space-y-4">
        <p className="text-xs text-slate-600">Your Atlassian account can reach these sites. Choose the ones to save.</p>
        {!sites && !error && <p className="text-xs text-slate-500">Loading sites…</p>}
        {sites && (
          <ul className="rounded-xl border border-slate-200 divide-y divide-slate-100">
            {sites.map((site) => (
              <li key={site.id}>
                <label className="flex items-center gap-3 p-3 cursor-pointer hover:bg-slate-50">
                  <input type="checkbox" checked={chosen.includes(site.id)} onChange={() => toggle(site.id)} />
                  <span className="min-w-0">
                    <span className="block text-xs font-bold text-slate-800 truncate">{site.name}</span>
                    <span className="block text-[11px] text-slate-500 truncate">
                      {site.url.replace('https://', '')}
                      {site.already_saved && ' · already saved, choosing it renews the sign-in'}
                    </span>
                  </span>
                </label>
              </li>
            ))}
          </ul>
        )}
        {error && <p role="alert" className="text-xs text-rose-700">{error}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" onClick={onClose} className={SECONDARY}>Cancel</button>
          <button type="submit" disabled={saving || chosen.length === 0} className={PRIMARY}>
            {saving ? 'Saving…' : 'Save sites'}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

/** Adding a further Salesforce org: one admin asks, a different admin approves, then either signs in. */
export function SalesforceOrgDialog({ environment, onSignIn, onClose }) {
  const [request, setRequest] = useState(undefined);
  const [orgId, setOrgId] = useState('');
  const [reason, setReason] = useState('');
  const [error, setError] = useState('');
  const [working, setWorking] = useState(false);

  const load = useCallback(async () => {
    try {
      setRequest((await apiService.getSalesforceOrgRequest()).request);
    } catch (err) {
      setRequest(null);
      setError(err.message || 'Could not load the current request.');
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const run = async (action) => {
    setWorking(true);
    setError('');
    try {
      await action();
      await load();
    } catch (err) {
      setError(err.message || 'The request failed.');
    } finally {
      setWorking(false);
    }
  };

  const submit = (e) => {
    e.preventDefault();
    run(() => apiService.requestSalesforceOrg(orgId.trim(), reason.trim()));
  };

  return (
    <Dialog title="Add a Salesforce org" onClose={onClose}>
      {request === undefined && <p className="text-xs text-slate-500">Loading…</p>}

      {request === null && (
        <form onSubmit={submit} className="space-y-3">
          <p className="text-xs text-slate-600 leading-relaxed">
            A second admin has to approve each new org before anyone signs in to it.
          </p>
          <label className="block text-xs font-semibold text-slate-600 space-y-1">
            <span>Organization ID</span>
            <input
              required
              pattern="00D[A-Za-z0-9]{12}([A-Za-z0-9]{3})?"
              title="15 or 18 characters, starting with 00D"
              placeholder="00D…"
              value={orgId}
              onChange={(e) => setOrgId(e.target.value)}
              className={INPUT}
            />
          </label>
          <p className="text-[11px] text-slate-500">In Salesforce, open Setup and search for Company Information.</p>
          <label className="block text-xs font-semibold text-slate-600 space-y-1">
            <span>Reason (optional)</span>
            <input value={reason} onChange={(e) => setReason(e.target.value)} className={INPUT} />
          </label>
          <div className="flex justify-end gap-2">
            <button type="button" onClick={onClose} className={SECONDARY}>Cancel</button>
            <button type="submit" disabled={working} className={PRIMARY}>Request approval</button>
          </div>
        </form>
      )}

      {request && (
        <div className="space-y-4">
          <dl className="text-xs space-y-1.5 rounded-xl border border-slate-200 p-3">
            <div className="flex justify-between gap-3">
              <dt className="text-slate-500">Org</dt>
              <dd className="font-mono text-slate-800">{request.new_org_id}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-slate-500">Requested by</dt>
              <dd className="text-slate-800 truncate">{request.requester_email}</dd>
            </div>
            {request.reason && (
              <div className="flex justify-between gap-3">
                <dt className="text-slate-500">Reason</dt>
                <dd className="text-slate-800 text-right">{request.reason}</dd>
              </div>
            )}
          </dl>
          <p className="text-xs text-slate-600">
            {request.approved
              ? `Approved. Sign in to this org to save it (${environment === 'sandbox' ? 'sandbox' : 'production or developer'} login).`
              : request.can_approve
                ? 'Approve this only if you recognise the org.'
                : 'Waiting for a different admin to open this window and approve it.'}
          </p>
          <div className="flex justify-end gap-2">
            <button type="button" onClick={onClose} className={SECONDARY}>Close</button>
            {request.can_approve && (
              <button
                type="button"
                disabled={working}
                onClick={() => run(() => apiService.approveSalesforceOrg(request.new_org_id, request.plan_hash))}
                className={PRIMARY}
              >
                Approve org
              </button>
            )}
            {request.approved && (
              <button type="button" onClick={onSignIn} className={PRIMARY}>Sign in to Salesforce</button>
            )}
          </div>
          {!request.approved && (
            <button
              type="button"
              onClick={() => setRequest(null)}
              className="text-[11px] font-semibold text-purple-700 cursor-pointer"
            >
              Request a different org instead
            </button>
          )}
        </div>
      )}
      {error && <p role="alert" className="text-xs text-rose-700">{error}</p>}
    </Dialog>
  );
}
