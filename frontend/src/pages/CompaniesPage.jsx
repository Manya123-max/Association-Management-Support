import React, { useCallback, useEffect, useState } from 'react';
import { AlertTriangle, Building2, CheckCircle2, Plus } from 'lucide-react';
import { apiService } from '../services/apiService';
import { useAuth } from '../context/AuthContext';

const INPUT =
  'w-full px-3 py-2 rounded-xl border border-slate-200 text-sm focus:outline-none focus:ring-2 focus:ring-purple-200';
const EMPTY = { name: '', admin_name: '', admin_email: '', admin_password: '' };

function Field({ id, label, hint, ...input }) {
  return (
    <div className="space-y-1">
      <label htmlFor={id} className="text-xs font-semibold text-slate-700">{label}</label>
      <input id={id} className={INPUT} {...input} />
      {hint && <p className="text-[11px] text-slate-500">{hint}</p>}
    </div>
  );
}

/** Where the platform owner adds customer companies and pauses their access. */
export function CompaniesPage() {
  const { user } = useAuth();
  const [companies, setCompanies] = useState([]);
  const [loading, setLoading] = useState(true);
  const [form, setForm] = useState(EMPTY);
  const [creating, setCreating] = useState(false);
  const [pausing, setPausing] = useState(null);
  const [busyId, setBusyId] = useState(null);
  const [notice, setNotice] = useState(null);

  const load = useCallback(async () => {
    try {
      setCompanies(await apiService.listCompanies());
    } catch (err) {
      setNotice({ ok: false, text: err.message || 'Could not load the companies.' });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (user?.is_platform_admin) load();
  }, [load, user]);

  if (!user?.is_platform_admin) {
    return <p className="p-6 text-sm text-slate-600">Only the platform owner&rsquo;s administrators can open this page.</p>;
  }

  const set = (key) => (e) => setForm((f) => ({ ...f, [key]: e.target.value }));

  const create = async (e) => {
    e.preventDefault();
    setCreating(true);
    setNotice(null);
    try {
      const made = await apiService.createCompany({
        name: form.name.trim(),
        admin_name: form.admin_name.trim() || null,
        admin_email: form.admin_email.trim(),
        admin_password: form.admin_password
      });
      setNotice({ ok: true, text: `Created ${made.name}. Send ${made.admin.email} their starting password.` });
      setForm(EMPTY);
      await load();
    } catch (err) {
      setNotice({ ok: false, text: err.message || 'The company could not be created.' });
    } finally {
      setCreating(false);
    }
  };

  const setActive = async (company, isActive) => {
    setBusyId(company.id);
    setNotice(null);
    try {
      await apiService.setCompanyActive(company.id, isActive);
      setNotice({ ok: true, text: isActive ? `${company.name} can sign in again.` : `${company.name} is paused.` });
      await load();
    } catch (err) {
      setNotice({ ok: false, text: err.message || 'That did not work.' });
    } finally {
      setBusyId(null);
      setPausing(null);
    }
  };

  return (
    <div className="flex flex-col w-full space-y-6 font-sans pb-12">
      <header className="bg-white p-6 rounded-2xl border border-slate-200/80 shadow-xs space-y-1">
        <h1 className="text-2xl lg:text-3xl font-extrabold text-slate-900 tracking-tight">Companies</h1>
        <p className="text-xs text-slate-500">
          Each company has its own tickets, people, Jira and Salesforce, and cannot see any other company&rsquo;s.
        </p>
      </header>

      {notice && (
        <div
          role={notice.ok ? 'status' : 'alert'}
          className={`p-4 rounded-xl border text-xs font-semibold flex items-start gap-2 ${
            notice.ok ? 'bg-emerald-50 border-emerald-200 text-emerald-800' : 'bg-rose-50 border-rose-200 text-rose-700'
          }`}
        >
          {notice.ok ? <CheckCircle2 className="w-4 h-4 shrink-0" /> : <AlertTriangle className="w-4 h-4 shrink-0" />}
          <span>{notice.text}</span>
        </div>
      )}

      <section className="bg-white border border-slate-200/80 rounded-2xl shadow-xs p-6 space-y-4">
        <h2 className="text-sm font-bold text-slate-900">Add a company</h2>
        <form onSubmit={create} className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <Field id="company-name" label="Company name" required minLength={2} maxLength={120} value={form.name} onChange={set('name')} />
          <Field id="company-admin-name" label="First administrator (optional)" value={form.admin_name} onChange={set('admin_name')} />
          <Field
            id="company-admin-email" label="Administrator email" type="email" required
            value={form.admin_email} onChange={set('admin_email')}
            hint="They add the rest of their team themselves."
          />
          <Field
            id="company-admin-password" label="Starting password" type="password" required autoComplete="new-password"
            value={form.admin_password} onChange={set('admin_password')}
            hint="At least 12 characters, with a number. They change it when they first sign in."
          />
          <div className="md:col-span-2">
            <button
              type="submit" disabled={creating}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-purple-600 hover:bg-purple-700 disabled:opacity-50 text-white text-xs font-bold cursor-pointer"
            >
              <Plus className="w-3.5 h-3.5" />
              {creating ? 'Creating…' : 'Create company'}
            </button>
          </div>
        </form>
      </section>

      <section className="bg-white border border-slate-200/80 rounded-2xl shadow-xs overflow-hidden">
        <h2 className="px-6 py-4 border-b border-slate-100 text-sm font-bold text-slate-900">All companies</h2>
        {loading && <p className="p-6 text-xs text-slate-500">Loading companies…</p>}
        <ul className="divide-y divide-slate-100">
          {companies.map((c) => (
            <li key={c.id} className="px-6 py-4 flex flex-wrap items-center gap-x-4 gap-y-2 text-xs">
              <Building2 className="w-4 h-4 text-slate-400 shrink-0" />
              <div className="min-w-0 flex-1">
                <p className="font-bold text-slate-900 truncate">{c.name}</p>
                <p className="text-slate-500">
                  {c.user_count} {c.user_count === 1 ? 'person' : 'people'}
                  {c.is_platform_owner && ' · runs this platform'}
                </p>
              </div>
              <span className={`font-semibold ${c.is_active ? 'text-emerald-700' : 'text-slate-500'}`}>
                {c.is_active ? 'Active' : 'Paused'}
              </span>
              {!c.is_platform_owner && pausing !== c.id && (
                <button
                  type="button" disabled={busyId === c.id}
                  onClick={() => (c.is_active ? setPausing(c.id) : setActive(c, true))}
                  className="px-3 py-1.5 rounded-lg border border-slate-200 font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50 cursor-pointer"
                >
                  {c.is_active ? 'Pause' : 'Resume'}
                </button>
              )}
              {pausing === c.id && (
                <div className="basis-full flex flex-wrap items-center gap-2 text-slate-700">
                  <span>Everyone at {c.name} is signed out and its tickets stop being processed. Its data is kept.</span>
                  <button
                    type="button" disabled={busyId === c.id} onClick={() => setActive(c, false)}
                    className="px-3 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-700 text-white font-bold disabled:opacity-50 cursor-pointer"
                  >
                    Pause {c.name}
                  </button>
                  <button type="button" onClick={() => setPausing(null)} className="px-2 py-1.5 font-semibold cursor-pointer">
                    Cancel
                  </button>
                </div>
              )}
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

export default CompaniesPage;
