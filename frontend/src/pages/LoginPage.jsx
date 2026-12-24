import React, { useState, useEffect } from 'react';
import { useNavigate, useLocation } from 'react-router-dom';
import { Sparkles, LogIn, AlertTriangle, Cloud } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { apiService } from '../services/apiService';

export function LoginPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const { user, methods, login, loading } = useAuth();

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState(null);
  const [submitting, setSubmitting] = useState(false);

  // Set when the email and password are right in more than one workspace.
  const [workspaces, setWorkspaces] = useState(null);
  const [showOrgOptions, setShowOrgOptions] = useState(false);
  const [orgAddress, setOrgAddress] = useState(() => localStorage.getItem('salesforceAddress') || '');

  const query = new URLSearchParams(location.search);
  const nextPath = query.get('next') || '/';
  // After a refusal, let the person pick another Salesforce user instead of silently reusing the same one.
  const again = query.get('error') ? { again: 'true' } : {};

  useEffect(() => {
    // Salesforce sends people back here with a message when sign-in could not be completed.
    const failure = new URLSearchParams(location.search).get('error');
    if (failure) setError(failure);
  }, [location.search]);

  useEffect(() => {
    if (!loading && user) navigate(nextPath, { replace: true });
  }, [user, loading, nextPath, navigate]);

  const signIn = async (workspace) => {
    setSubmitting(true);
    setError(null);
    try {
      const choices = await login(email.trim(), password, workspace);
      if (choices) setWorkspaces(choices);
      else navigate(nextPath, { replace: true });
    } catch (err) {
      setError(err?.message || 'Could not sign you in.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleSubmit = (e) => {
    e.preventDefault();
    signIn();
  };

  const signInAtOrg = (e) => {
    e.preventDefault();
    localStorage.setItem('salesforceAddress', orgAddress.trim());
    window.location.assign(apiService.salesforceSignInUrl(nextPath, { my_domain: orgAddress.trim(), ...again }));
  };

  if (workspaces) {
    return (
      <div className="min-h-screen w-full flex items-center justify-center bg-slate-50 p-6 font-sans">
        <div className="w-full max-w-sm bg-white rounded-2xl border border-slate-200/80 shadow-xs p-6 space-y-4">
          <div>
            <h1 className="text-base font-bold text-slate-900">Choose a workspace</h1>
            <p className="text-xs text-slate-500">Your account can open more than one.</p>
          </div>
          {error && <p role="alert" className="text-xs text-rose-700">{error}</p>}
          <div className="space-y-2">
            {workspaces.map((w) => (
              <button
                key={w.id}
                type="button"
                disabled={submitting}
                onClick={() => signIn(w.id)}
                className="w-full text-left px-4 py-2.5 rounded-xl border border-slate-200 hover:bg-slate-50 disabled:opacity-50 text-sm font-semibold text-slate-800 cursor-pointer"
              >
                {w.name}
              </button>
            ))}
          </div>
          <button type="button" onClick={() => setWorkspaces(null)} className="text-xs text-slate-500 hover:underline cursor-pointer">
            Back
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen w-full flex items-center justify-center bg-slate-50 p-6 font-sans">
      <div className="w-full max-w-sm space-y-6">
        <div className="flex flex-col items-center gap-2 text-center">
          <div className="w-12 h-12 rounded-2xl bg-purple-600 text-white flex items-center justify-center shadow-sm">
            <Sparkles className="w-6 h-6" />
          </div>
          <div>
            <h1 className="text-xl font-extrabold text-slate-900 tracking-tight">ResolveNow AI</h1>
            <p className="text-xs text-slate-500">Sign in to the operations console</p>
          </div>
        </div>

        <div className="bg-white rounded-2xl border border-slate-200/80 shadow-xs p-6 space-y-4">
          {error && (
            <div role="alert" className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-xs text-rose-700 flex items-start gap-2">
              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>{error}</span>
            </div>
          )}

          <form onSubmit={handleSubmit} className="space-y-3">
            <div className="space-y-1">
              <label htmlFor="email" className="text-xs font-semibold text-slate-700">Email</label>
              <input
                id="email"
                type="email"
                required
                autoComplete="username"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="w-full px-3 py-2 rounded-xl border border-slate-200 text-sm text-slate-800 focus:outline-none focus:ring-2 focus:ring-purple-200"
                placeholder="you@company.com"
              />
            </div>
            <div className="space-y-1">
              <label htmlFor="password" className="text-xs font-semibold text-slate-700">Password</label>
              <input
                id="password"
                type="password"
                required
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full px-3 py-2 rounded-xl border border-slate-200 text-sm text-slate-800 focus:outline-none focus:ring-2 focus:ring-purple-200"
                placeholder="Your password"
              />
            </div>
            <button
              type="submit"
              disabled={submitting}
              className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl bg-purple-600 hover:bg-purple-700 disabled:opacity-50 text-white text-sm font-bold transition-colors cursor-pointer"
            >
              <LogIn className="w-4 h-4" />
              {submitting ? 'Signing in…' : 'Sign in'}
            </button>
          </form>

          {methods.salesforce && (
            <>
              <div className="flex items-center gap-3 text-[11px] text-slate-400">
                <span className="h-px bg-slate-200 flex-1" />
                or
                <span className="h-px bg-slate-200 flex-1" />
              </div>
              <a
                href={apiService.salesforceSignInUrl(nextPath, again)}
                className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl bg-white border border-slate-200 hover:bg-slate-50 text-slate-700 text-sm font-bold transition-colors cursor-pointer"
              >
                <Cloud className="w-4 h-4 text-blue-600" />
                Sign in with Salesforce
              </a>
              {showOrgOptions ? (
                <form onSubmit={signInAtOrg} className="space-y-2">
                  <label htmlFor="org-address" className="text-xs font-semibold text-slate-700">
                    Your company's Salesforce address
                  </label>
                  <div className="flex gap-2">
                    <input
                      id="org-address"
                      type="text"
                      required
                      value={orgAddress}
                      onChange={(e) => setOrgAddress(e.target.value)}
                      className="flex-1 min-w-0 px-3 py-2 rounded-xl border border-slate-200 text-xs text-slate-800 focus:outline-none focus:ring-2 focus:ring-purple-200"
                      placeholder="your-company.my.salesforce.com"
                    />
                    <button type="submit" className="px-3 py-2 rounded-xl bg-slate-800 hover:bg-slate-900 text-white text-xs font-bold cursor-pointer">
                      Continue
                    </button>
                  </div>
                </form>
              ) : (
                <button
                  type="button"
                  onClick={() => setShowOrgOptions(true)}
                  className="w-full text-center text-[11px] text-slate-500 hover:text-slate-700 hover:underline cursor-pointer"
                >
                  Use my company's own Salesforce address
                </button>
              )}
            </>
          )}

          {!methods.self_signup && (
            <p className="text-[11px] text-slate-500 text-center">
              Accounts are created by an administrator. Ask yours if you cannot sign in.
            </p>
          )}
        </div>
      </div>
    </div>
  );
}

export default LoginPage;
