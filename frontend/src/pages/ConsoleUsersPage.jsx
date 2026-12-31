import React, { useState, useEffect, useCallback } from 'react';
import {
  Users, UserPlus, RefreshCw, AlertTriangle, CheckCircle2,
  ShieldCheck, Power, RotateCw
} from 'lucide-react';
import { apiService } from '../services/apiService';
import { useAuth } from '../context/AuthContext';

const ROLE_HELP = {
  admin: 'Can approve anything and manage accounts',
  approver: 'Can approve requests sent to them',
  operator: 'Can run agents and raise requests',
  viewer: 'Read only',
};

export function ConsoleUsersPage() {
  const { user: me, methods } = useAuth();
  const [users, setUsers] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [banner, setBanner] = useState(null);
  const [busyId, setBusyId] = useState(null);

  const [form, setForm] = useState({ email: '', full_name: '', password: '', role_override: '' });
  const [creating, setCreating] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setUsers(await apiService.listConsoleUsers());
    } catch (err) {
      setError(err?.message || 'Could not load accounts.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const handleCreate = async (e) => {
    e.preventDefault();
    setCreating(true);
    setBanner(null);
    setError(null);
    try {
      const created = await apiService.createConsoleUser({
        email: form.email.trim(),
        full_name: form.full_name.trim() || null,
        password: form.password || null,
        role_override: form.role_override || null,
      });
      setBanner({
        tone: created.role === 'viewer' ? 'warning' : 'success',
        text: created.role === 'viewer'
          ? `Created ${created.email}, but it came out as a viewer, so it cannot approve. Nobody with that address was found as an administrator in the connected systems.`
          : `Created ${created.email} with the role ${created.role}, worked out from ${
              (created.role_sources || []).map((s) => s.source).join(', ') || 'the connected systems'
            }.`,
      });
      setForm({ email: '', full_name: '', password: '', role_override: '' });
      await load();
    } catch (err) {
      setError(err?.message || 'The account could not be created.');
    } finally {
      setCreating(false);
    }
  };

  const act = async (id, fn, successText) => {
    setBusyId(id);
    setBanner(null);
    setError(null);
    try {
      await fn();
      setBanner({ tone: 'success', text: successText });
      await load();
    } catch (err) {
      setError(err?.message || 'That did not work.');
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="flex flex-col w-full space-y-6 animate-in fade-in duration-200 font-sans pb-12">
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 bg-white p-6 rounded-2xl border border-slate-200/80 shadow-xs">
        <div className="space-y-1 min-w-0">
          <div className="flex items-center gap-3">
            <h1 className="text-2xl lg:text-3xl font-extrabold text-slate-900 tracking-tight">Console accounts</h1>
            <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-semibold bg-purple-50 text-purple-700 border border-purple-200/60">
              <ShieldCheck className="w-3.5 h-3.5 text-purple-600" />
              Roles come from your connected systems
            </span>
          </div>
          <p className="text-xs text-slate-500">
            Who can sign in to ResolveNow. A role is worked out from the Salesforce org and Jira
            account connected right now, so it is not typed in by hand.
          </p>
        </div>
        <button
          type="button"
          onClick={load}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-white border border-slate-200 hover:bg-slate-50 text-slate-700 text-xs font-semibold shadow-xs cursor-pointer self-start lg:self-auto"
        >
          <RefreshCw className={`w-3.5 h-3.5 text-slate-500 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </div>

      {banner && (
        <div role="status" className={`p-4 rounded-xl border text-xs font-semibold flex items-start gap-2 ${
          banner.tone === 'success'
            ? 'bg-emerald-50 border-emerald-200 text-emerald-800'
            : 'bg-amber-50 border-amber-200 text-amber-900'
        }`}>
          {banner.tone === 'success' ? <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" /> : <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />}
          <span>{banner.text}</span>
        </div>
      )}
      {error && (
        <div role="alert" className="p-4 rounded-xl bg-rose-50 border border-rose-200 text-rose-700 text-xs font-semibold flex items-start gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
          <span>{error}</span>
        </div>
      )}

      {/* Create */}
      <div className="bg-white border border-slate-200/80 rounded-2xl shadow-xs p-6 space-y-4">
        <div className="flex items-center gap-2">
          <UserPlus className="w-4 h-4 text-purple-600" />
          <h2 className="text-sm font-bold text-slate-900">Add an account</h2>
        </div>
        <p className="text-xs text-slate-500">
          Use the email address the person has in Salesforce or Jira, so their role can be matched.
          Adding someone here counts as vouching for that address.
        </p>

        <form onSubmit={handleCreate} className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <div className="space-y-1">
            <label htmlFor="new-email" className="text-xs font-semibold text-slate-700">Email</label>
            <input
              id="new-email" type="email" required value={form.email}
              onChange={(e) => setForm({ ...form, email: e.target.value })}
              placeholder="person@yourcompany.com"
              className="w-full px-3 py-2 rounded-xl border border-slate-200 text-sm focus:outline-none focus:ring-2 focus:ring-purple-200"
            />
          </div>
          <div className="space-y-1">
            <label htmlFor="new-name" className="text-xs font-semibold text-slate-700">Full name</label>
            <input
              id="new-name" value={form.full_name}
              onChange={(e) => setForm({ ...form, full_name: e.target.value })}
              placeholder="Optional"
              className="w-full px-3 py-2 rounded-xl border border-slate-200 text-sm focus:outline-none focus:ring-2 focus:ring-purple-200"
            />
          </div>
          <div className="space-y-1">
            <label htmlFor="new-password" className="text-xs font-semibold text-slate-700">Starting password</label>
            <input
              id="new-password" type="password" required={!methods.salesforce} value={form.password}
              onChange={(e) => setForm({ ...form, password: e.target.value })}
              placeholder="At least 12 characters, with a number"
              className="w-full px-3 py-2 rounded-xl border border-slate-200 text-sm focus:outline-none focus:ring-2 focus:ring-purple-200"
            />
            <p className="text-[11px] text-slate-500">
              They will be asked to change it after signing in.
              {methods.salesforce && ' Leave it empty if they will sign in with Salesforce.'}
            </p>
          </div>
          <div className="space-y-1">
            <label htmlFor="new-role" className="text-xs font-semibold text-slate-700">Role</label>
            <select
              id="new-role" value={form.role_override}
              onChange={(e) => setForm({ ...form, role_override: e.target.value })}
              className="w-full px-3 py-2 rounded-xl border border-slate-200 bg-white text-sm cursor-pointer"
            >
              <option value="">Work it out from the connected systems</option>
              {Object.keys(ROLE_HELP).map((r) => (
                <option key={r} value={r}>{r} — {ROLE_HELP[r]}</option>
              ))}
            </select>
          </div>
          <div className="md:col-span-2">
            <button
              type="submit" disabled={creating}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-purple-600 hover:bg-purple-700 disabled:opacity-50 text-white text-xs font-bold cursor-pointer"
            >
              <UserPlus className="w-3.5 h-3.5" />
              {creating ? 'Creating…' : 'Create account'}
            </button>
          </div>
        </form>
      </div>

      {/* List */}
      <div className="bg-white border border-slate-200/80 rounded-2xl shadow-xs overflow-hidden">
        <div className="px-6 py-4 border-b border-slate-100 flex items-center gap-2">
          <Users className="w-4 h-4 text-slate-500" />
          <h2 className="text-sm font-bold text-slate-900">Accounts</h2>
          <span className="text-[11px] text-slate-500">{users.length}</span>
        </div>

        {loading && <p className="p-6 text-xs text-slate-500">Loading accounts…</p>}

        {!loading && users.length === 0 && (
          <div className="p-10 text-center space-y-2">
            <p className="text-sm font-bold text-slate-800">No accounts yet</p>
            <p className="text-xs text-slate-500 max-w-md mx-auto">
              Add the first one above. Until one exists, the console signs everyone in as a
              built-in administrator, which is only safe while you are developing.
            </p>
          </div>
        )}

        {!loading && users.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="bg-slate-50 text-slate-500">
                <tr>
                  <th className="text-left font-bold uppercase tracking-wider px-6 py-3">Person</th>
                  <th className="text-left font-bold uppercase tracking-wider px-6 py-3">Role</th>
                  <th className="text-left font-bold uppercase tracking-wider px-6 py-3">Worked out from</th>
                  <th className="text-left font-bold uppercase tracking-wider px-6 py-3">State</th>
                  <th className="text-right font-bold uppercase tracking-wider px-6 py-3">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {users.map((u) => {
                  const isMe = me && (me.email || '').toLowerCase() === (u.email || '').toLowerCase();
                  return (
                    <tr key={u.id} className="hover:bg-slate-50/60">
                      <td className="px-6 py-3">
                        <div className="font-bold text-slate-900">{u.full_name || u.email}</div>
                        <div className="text-[11px] text-slate-500 font-mono">{u.email}{isMe ? ' (you)' : ''}</div>
                      </td>
                      <td className="px-6 py-3">
                        <span className={`inline-flex px-2 py-0.5 rounded-full text-[10px] font-semibold border ${
                          u.role === 'admin' ? 'bg-purple-50 text-purple-700 border-purple-200'
                          : u.role === 'approver' ? 'bg-blue-50 text-blue-700 border-blue-200'
                          : 'bg-slate-100 text-slate-600 border-slate-200'
                        }`}>{u.role}</span>
                        {u.role_override && <span className="ml-1 text-[10px] text-slate-500">set by hand</span>}
                      </td>
                      <td className="px-6 py-3 text-slate-600">
                        {(u.role_sources || []).map((s) => s.source).join(', ') || '—'}
                      </td>
                      <td className="px-6 py-3">
                        {u.is_active
                          ? <span className="text-emerald-700 font-semibold">Active</span>
                          : <span className="text-slate-500 font-semibold">Disabled</span>}
                        {!u.email_verified && <div className="text-[10px] text-amber-700">Address not confirmed</div>}
                      </td>
                      <td className="px-6 py-3">
                        <div className="flex items-center justify-end gap-1.5">
                          <button
                            type="button" disabled={busyId === u.id}
                            onClick={() => act(u.id, () => apiService.resyncConsoleUserRole(u.id), `Re-read the role for ${u.email}.`)}
                            title="Re-read this person's role from Salesforce and Jira"
                            className="p-1.5 rounded-lg text-slate-500 hover:bg-slate-100 disabled:opacity-40 cursor-pointer"
                          >
                            <RotateCw className="w-3.5 h-3.5" />
                          </button>
                          <button
                            type="button" disabled={busyId === u.id || isMe}
                            onClick={() => act(
                              u.id,
                              () => apiService.setConsoleUserActive(u.id, !u.is_active),
                              `${u.is_active ? 'Disabled' : 'Enabled'} ${u.email}.`
                            )}
                            title={isMe ? 'You cannot disable your own account' : (u.is_active ? 'Disable' : 'Enable')}
                            className="p-1.5 rounded-lg text-slate-500 hover:bg-slate-100 disabled:opacity-40 cursor-pointer"
                          >
                            <Power className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

export default ConsoleUsersPage;
