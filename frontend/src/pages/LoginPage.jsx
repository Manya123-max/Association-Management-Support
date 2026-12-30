import React, { useState, useEffect } from 'react';
import { useNavigate, useLocation } from 'react-router-dom';
import {
  LogIn,
  AlertTriangle,
  Cloud,
  Eye,
  EyeOff,
  Cpu,
  ShieldCheck,
  History,
  Ticket,
  CheckCircle2,
  Box,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { apiService } from '../services/apiService';

export function LoginPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const { user, methods, login, loading } = useAuth();

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState(null);
  const [submitting, setSubmitting] = useState(false);

  const nextPath = new URLSearchParams(location.search).get('next') || '/';

  useEffect(() => {
    const failure = new URLSearchParams(location.search).get('error');
    if (failure) setError(failure);
  }, [location.search]);

  useEffect(() => {
    if (!loading && user) navigate(nextPath, { replace: true });
  }, [user, loading, nextPath, navigate]);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      await login(email.trim(), password);
      navigate(nextPath, { replace: true });
    } catch (err) {
      setError(err?.message || 'Could not sign you in.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen w-full grid grid-cols-1 lg:grid-cols-12 bg-rn-bg text-rn-ink font-poppins antialiased">
      {/* Left Column: Application Overview & Vision */}
      <section className="relative overflow-hidden lg:col-span-7 bg-rn-surface-muted border-b lg:border-b-0 lg:border-r border-rn-border p-6 lg:p-12 flex flex-col justify-between gap-10">
        {/* Background Design: Architectural Grid, Tonal Waves & Semantic Constellation */}
        <div
          className="pointer-events-none select-none absolute inset-0 z-0 overflow-hidden"
          aria-hidden="true"
        >
          <svg
            className="w-full h-full"
            viewBox="0 0 840 1024"
            fill="none"
            preserveAspectRatio="xMidYMid slice"
            xmlns="http://www.w3.org/2000/svg"
          >
            <defs>
              <pattern id="login-arch-grid" width="48" height="48" patternUnits="userSpaceOnUse">
                <path
                  d="M 48 0 L 0 0 0 48"
                  fill="none"
                  stroke="#E5E0EC"
                  strokeOpacity="0.7"
                  strokeWidth="1"
                />
                <circle cx="0" cy="0" r="1.5" fill="#CEC3D5" fillOpacity="0.85" />
              </pattern>
              <radialGradient
                id="login-glow-top"
                cx="0"
                cy="0"
                r="1"
                gradientUnits="userSpaceOnUse"
                gradientTransform="translate(730 180) rotate(135) scale(560 480)"
              >
                <stop offset="0%" stopColor="#D8B9FF" stopOpacity="0.58" />
                <stop offset="45%" stopColor="#F8EDFF" stopOpacity="0.42" />
                <stop offset="100%" stopColor="#F4F2F7" stopOpacity="0" />
              </radialGradient>
              <radialGradient
                id="login-glow-mid"
                cx="0"
                cy="0"
                r="1"
                gradientUnits="userSpaceOnUse"
                gradientTransform="translate(680 540) rotate(150) scale(440 380)"
              >
                <stop offset="0%" stopColor="#FCEBFF" stopOpacity="0.8" />
                <stop offset="55%" stopColor="#F8EDFF" stopOpacity="0.3" />
                <stop offset="100%" stopColor="#F4F2F7" stopOpacity="0" />
              </radialGradient>
              <radialGradient
                id="login-glow-bottom"
                cx="0"
                cy="0"
                r="1"
                gradientUnits="userSpaceOnUse"
                gradientTransform="translate(140 940) rotate(-30) scale(520 420)"
              >
                <stop offset="0%" stopColor="#D8B9FF" stopOpacity="0.38" />
                <stop offset="55%" stopColor="#FCEBFF" stopOpacity="0.3" />
                <stop offset="100%" stopColor="#F4F2F7" stopOpacity="0" />
              </radialGradient>
              <linearGradient id="ribbon-1" x1="360" y1="0" x2="840" y2="720" gradientUnits="userSpaceOnUse">
                <stop offset="0%" stopColor="#F8EDFF" stopOpacity="0.1" />
                <stop offset="50%" stopColor="#D8B9FF" stopOpacity="0.36" />
                <stop offset="100%" stopColor="#A663CC" stopOpacity="0.18" />
              </linearGradient>
              <linearGradient id="ribbon-2" x1="480" y1="140" x2="840" y2="920" gradientUnits="userSpaceOnUse">
                <stop offset="0%" stopColor="#FCEBFF" stopOpacity="0.15" />
                <stop offset="55%" stopColor="#D8B9FF" stopOpacity="0.28" />
                <stop offset="100%" stopColor="#6F2DBD" stopOpacity="0.14" />
              </linearGradient>
              <linearGradient id="arc-stroke-primary" x1="540" y1="180" x2="820" y2="680" gradientUnits="userSpaceOnUse">
                <stop offset="0%" stopColor="#6F2DBD" stopOpacity="0.45" />
                <stop offset="50%" stopColor="#A663CC" stopOpacity="0.38" />
                <stop offset="100%" stopColor="#D8B9FF" stopOpacity="0.15" />
              </linearGradient>
            </defs>

            <rect width="840" height="1024" fill="url(#login-arch-grid)" />
            <rect width="840" height="1024" fill="url(#login-glow-top)" />
            <rect width="840" height="1024" fill="url(#login-glow-mid)" />
            <rect width="840" height="1024" fill="url(#login-glow-bottom)" />

            <path
              d="M470 0 C540 160 510 310 615 445 C710 568 790 610 840 690 L840 0 Z"
              fill="url(#ribbon-1)"
            />
            <path
              d="M585 0 C610 140 570 280 675 410 C755 510 810 565 840 640 L840 960 C720 880 630 780 575 650 C505 485 570 260 440 0 Z"
              fill="url(#ribbon-2)"
            />

            <circle cx="715" cy="410" r="135" stroke="#D8B9FF" strokeOpacity="0.7" strokeWidth="1.25" strokeDasharray="4 6" />
            <circle cx="715" cy="410" r="220" stroke="#D8B9FF" strokeOpacity="0.5" strokeWidth="1" />
            <circle cx="715" cy="410" r="320" stroke="#E5E0EC" strokeOpacity="0.95" strokeWidth="1" />
            <circle cx="715" cy="410" r="420" stroke="#E5E0EC" strokeOpacity="0.65" strokeWidth="1" strokeDasharray="2 8" />

            <path d="M565 245 C625 275 655 340 715 410 C765 468 795 535 840 600" stroke="url(#arc-stroke-primary)" strokeWidth="2" />
            <path d="M590 575 C645 535 675 470 715 410 C750 355 795 290 840 235" stroke="#A663CC" strokeOpacity="0.34" strokeWidth="1.6" strokeDasharray="5 5" />
            <path d="M525 395 C605 380 660 395 715 410 C770 425 805 435 840 445" stroke="#6F2DBD" strokeOpacity="0.25" strokeWidth="1.4" />
            <path d="M0 785 C130 750 245 795 340 875 C415 938 485 980 575 1024" stroke="#A663CC" strokeOpacity="0.28" strokeWidth="1.6" />
            <path d="M0 845 C110 820 205 860 285 935 C340 986 385 1005 435 1024" stroke="#D8B9FF" strokeOpacity="0.55" strokeWidth="1.2" strokeDasharray="4 5" />

            <g transform="translate(681 376)">
              <circle cx="34" cy="34" r="46" fill="#F8EDFF" fillOpacity="0.75" stroke="#D8B9FF" strokeWidth="1.2" />
              <rect x="8" y="12" width="52" height="44" rx="10" fill="#FFFFFF" fillOpacity="0.92" stroke="#D8B9FF" strokeWidth="1.5" />
              <path d="M23 34 L31 42 L47 26" stroke="#6F2DBD" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" />
              <circle cx="20" cy="31" r="2.5" fill="#FFFFFF" stroke="#6F2DBD" strokeWidth="1.8" />
              <circle cx="49" cy="24" r="2.5" fill="#FFFFFF" stroke="#6F2DBD" strokeWidth="1.8" />
            </g>

            <g>
              <circle cx="628" cy="285" r="14" fill="#FFFFFF" fillOpacity="0.85" stroke="#D8B9FF" strokeWidth="1.5" />
              <circle cx="628" cy="285" r="5" fill="#6F2DBD" fillOpacity="0.75" />
              <circle cx="585" cy="392" r="10" fill="#FFFFFF" fillOpacity="0.85" stroke="#D8B9FF" strokeWidth="1.4" />
              <circle cx="585" cy="392" r="3.5" fill="#A663CC" fillOpacity="0.8" />
              <circle cx="622" cy="542" r="12" fill="#FFFFFF" fillOpacity="0.85" stroke="#D8B9FF" strokeWidth="1.5" />
              <circle cx="622" cy="542" r="4.5" fill="#6F2DBD" fillOpacity="0.65" />
              <circle cx="792" cy="296" r="11" fill="#FFFFFF" fillOpacity="0.85" stroke="#D8B9FF" strokeWidth="1.4" />
              <circle cx="792" cy="296" r="4" fill="#A663CC" fillOpacity="0.75" />
              <circle cx="786" cy="526" r="13" fill="#FFFFFF" fillOpacity="0.85" stroke="#D8B9FF" strokeWidth="1.5" />
              <circle cx="786" cy="526" r="4.5" fill="#6F2DBD" fillOpacity="0.7" />
              <circle cx="340" cy="875" r="7" fill="#FFFFFF" fillOpacity="0.9" stroke="#A663CC" strokeWidth="1.6" />
              <circle cx="195" cy="775" r="4.5" fill="#D8B9FF" stroke="#6F2DBD" strokeWidth="1.3" />
            </g>
          </svg>
        </div>

        {/* Brand Mark */}
        <header className="relative z-10 flex items-center justify-between gap-4">
          <div className="flex items-center gap-2.5">
            <svg className="w-10 h-8 shrink-0" viewBox="0 0 40 32" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
              <path d="M25 6H3V13A4 4 0 0 1 3 21V28H20" stroke="#171123" strokeWidth="2.6" strokeLinecap="square" strokeLinejoin="miter" />
              <path d="M23.5 28H31V21A4 4 0 0 1 31 13V12" stroke="#6F2DBD" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" />
              <path d="M12.5 17.5L16.5 21.5L34 4" stroke="#6F2DBD" strokeWidth="2.8" strokeLinecap="round" strokeLinejoin="round" />
              <circle cx="11" cy="16" r="2.2" fill="#F4F2F7" stroke="#6F2DBD" strokeWidth="2.2" />
              <circle cx="35.5" cy="3.5" r="2.2" fill="#F4F2F7" stroke="#6F2DBD" strokeWidth="2.2" />
            </svg>
            <div>
              <p className="text-[15px] font-semibold text-rn-ink leading-tight">ResolveNow AI</p>
              <p className="text-[11px] font-medium text-rn-primary uppercase tracking-wider">4CECloud Labs</p>
            </div>
          </div>

          <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-rn-primary-container text-rn-primary border border-rn-primary-border text-[12px] font-medium">
            <Box className="w-3.5 h-3.5" />
            <span>Salesforce Operations AI</span>
          </span>
        </header>

        {/* Hero Vision & Core Capabilities */}
        <div className="relative z-10 flex flex-col gap-6 max-w-xl">
          <div className="space-y-2.5">
            <h1 className="font-headline text-[24px] leading-[32px] font-semibold tracking-[-0.3px] text-rn-ink">
              Autonomous Salesforce ticket resolution, built for human oversight.
            </h1>
            <p className="text-[14px] leading-[20px] text-rn-ink-variant">
              ResolveNow AI connects your Jira support queue to specialist Salesforce agents—resolving routine low and medium requests automatically while routing high and critical changes for explicit team approval.
            </p>
          </div>

          <ul className="space-y-4">
            <li className="flex items-start gap-3.5">
              <div className="w-9 h-9 rounded-[8px] bg-rn-surface border border-rn-border flex items-center justify-center shrink-0">
                <Cpu className="w-4 h-4 text-rn-ink" />
              </div>
              <div className="space-y-0.5">
                <h2 className="text-[15px] font-semibold text-rn-ink">
                  Autonomous low &amp; medium execution
                </h2>
                <p className="text-[13px] text-rn-ink-variant leading-[18px]">
                  Specialist agents handle permission sets, user unlocks, and schema updates with automated post-change verification.
                </p>
              </div>
            </li>

            <li className="flex items-start gap-3.5">
              <div className="w-9 h-9 rounded-[8px] bg-rn-surface border border-rn-border flex items-center justify-center shrink-0">
                <ShieldCheck className="w-4 h-4 text-rn-ink" />
              </div>
              <div className="space-y-0.5">
                <h2 className="text-[15px] font-semibold text-rn-ink">
                  Approval-gated high &amp; critical changes
                </h2>
                <p className="text-[13px] text-rn-ink-variant leading-[18px]">
                  Every high and critical action pauses with a clear diff and execution plan until an administrator approves or rejects it.
                </p>
              </div>
            </li>

            <li className="flex items-start gap-3.5">
              <div className="w-9 h-9 rounded-[8px] bg-rn-surface border border-rn-border flex items-center justify-center shrink-0">
                <History className="w-4 h-4 text-rn-ink" />
              </div>
              <div className="space-y-0.5">
                <h2 className="text-[15px] font-semibold text-rn-ink">
                  Complete operational visibility
                </h2>
                <p className="text-[13px] text-rn-ink-variant leading-[18px]">
                  Track ticket throughput, agent success rates, and every Salesforce readback check from a single operations console.
                </p>
              </div>
            </li>
          </ul>
        </div>

        {/* Bottom Ticket Resolution Overview */}
        <div className="relative z-10 bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm space-y-3 max-w-xl">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Ticket className="w-4 h-4 text-rn-primary" />
              <span className="text-[15px] font-semibold text-rn-ink">Ticket Resolution Overview</span>
            </div>
            <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-rn-success-bg text-rn-success-text border border-rn-success-border text-[12px] font-medium">
              <CheckCircle2 className="w-3.5 h-3.5" />
              <span>Sandbox Guardrails Active</span>
            </span>
          </div>
          <p className="text-[13px] text-rn-ink-variant">
            Incoming tickets are triaged by risk—routine requests resolve autonomously with readback verification, while high-impact changes await team approval.
          </p>
          <div className="grid grid-cols-3 gap-4 pt-3 border-t border-rn-border">
            <div>
              <p className="text-[12px] font-medium text-rn-ink-secondary">Risk triage</p>
              <p className="text-[16px] font-semibold text-rn-ink">L1–L3 Policy</p>
            </div>
            <div>
              <p className="text-[12px] font-medium text-rn-ink-secondary">Verification</p>
              <p className="text-[16px] font-semibold text-rn-ink">Readback Check</p>
            </div>
            <div>
              <p className="text-[12px] font-medium text-rn-ink-secondary">Approval gated</p>
              <p className="text-[16px] font-semibold text-rn-ink">100% High/Crit</p>
            </div>
          </div>
        </div>
      </section>

      {/* Right Column: Sign-In Form */}
      <main className="relative overflow-hidden lg:col-span-5 bg-rn-bg p-6 lg:p-12 flex flex-col items-center justify-center">
        <div
          className="pointer-events-none select-none absolute inset-0 z-0 overflow-hidden"
          aria-hidden="true"
        >
          <svg
            className="w-full h-full"
            viewBox="0 0 600 1024"
            fill="none"
            preserveAspectRatio="xMidYMid slice"
            xmlns="http://www.w3.org/2000/svg"
          >
            <defs>
              <pattern id="login-right-grid" width="40" height="40" patternUnits="userSpaceOnUse">
                <path d="M 40 0 L 0 0 0 40" fill="none" stroke="#E5E0EC" strokeOpacity="0.55" strokeWidth="1" />
              </pattern>
              <radialGradient
                id="login-right-center"
                cx="0"
                cy="0"
                r="1"
                gradientUnits="userSpaceOnUse"
                gradientTransform="translate(300 512) rotate(90) scale(460 360)"
              >
                <stop offset="0%" stopColor="#F8EDFF" stopOpacity="0.7" />
                <stop offset="65%" stopColor="#FBFBFB" stopOpacity="0.2" />
                <stop offset="100%" stopColor="#FBFBFB" stopOpacity="0" />
              </radialGradient>
              <radialGradient
                id="login-right-mask"
                cx="0"
                cy="0"
                r="1"
                gradientUnits="userSpaceOnUse"
                gradientTransform="translate(300 512) rotate(90) scale(440 320)"
              >
                <stop offset="0%" stopColor="#FFFFFF" stopOpacity="1" />
                <stop offset="100%" stopColor="#FFFFFF" stopOpacity="0" />
              </radialGradient>
              <mask id="login-grid-fade">
                <rect width="600" height="1024" fill="url(#login-right-mask)" />
              </mask>
            </defs>
            <rect width="600" height="1024" fill="url(#login-right-grid)" mask="url(#login-grid-fade)" />
            <rect width="600" height="1024" fill="url(#login-right-center)" />
          </svg>
        </div>

        <div className="relative z-10 w-full max-w-md space-y-4">
          <div className="bg-rn-surface border border-rn-border rounded-[12px] p-7 shadow-sm space-y-6">
            <div className="space-y-1">
              <h2 className="font-headline text-[18px] leading-[26px] font-semibold text-rn-ink">
                Sign in to the console
              </h2>
              <p className="text-[13px] text-rn-ink-secondary">
                Enter your workspace credentials or continue with Salesforce SSO.
              </p>
            </div>

            {error && (
              <div
                role="alert"
                className="p-3 rounded-[8px] bg-rn-danger-bg border border-rn-danger-border text-[12px] text-rn-danger-text flex items-start gap-2"
              >
                <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
                <span>{error}</span>
              </div>
            )}

            <form onSubmit={handleSubmit} className="space-y-4">
              <div className="space-y-1.5">
                <label htmlFor="email" className="block text-[13px] font-medium text-rn-ink">
                  Email
                </label>
                <input
                  id="email"
                  type="email"
                  required
                  autoComplete="username"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="you@company.com"
                  className="w-full px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-[14px] text-rn-ink placeholder:text-rn-ink-secondary focus:border-rn-primary focus:outline-none"
                />
              </div>

              <div className="space-y-1.5">
                <label htmlFor="password" className="block text-[13px] font-medium text-rn-ink">
                  Password
                </label>
                <div className="relative flex items-center">
                  <input
                    id="password"
                    type={showPassword ? 'text' : 'password'}
                    required
                    autoComplete="current-password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="Your password"
                    className="w-full pl-3 pr-10 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-[14px] text-rn-ink placeholder:text-rn-ink-secondary focus:border-rn-primary focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword((prev) => !prev)}
                    aria-label={showPassword ? 'Hide password' : 'Show password'}
                    className="absolute right-2 p-1 rounded-[6px] text-rn-ink hover:bg-rn-surface-muted flex items-center justify-center cursor-pointer"
                  >
                    {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                  </button>
                </div>
              </div>

              <button
                type="submit"
                disabled={submitting}
                className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-[8px] bg-rn-primary hover:bg-rn-primary-hover disabled:opacity-50 text-white text-[14px] font-medium transition-colors cursor-pointer"
              >
                <LogIn className="w-4 h-4" />
                <span>{submitting ? 'Signing in...' : 'Sign in'}</span>
              </button>
            </form>

            {methods.salesforce && (
              <>
                <div className="flex items-center gap-3">
                  <div className="flex-1 h-px bg-rn-border" />
                  <span className="text-[12px] font-medium text-rn-ink-secondary">or</span>
                  <div className="flex-1 h-px bg-rn-border" />
                </div>

                <div className="space-y-2">
                  <a
                    href={apiService.salesforceSignInUrl(nextPath)}
                    className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-[8px] bg-rn-surface text-rn-ink border border-rn-border hover:bg-rn-surface-muted text-[13px] font-medium transition-colors cursor-pointer"
                  >
                    <Cloud className="w-4 h-4 text-rn-info" />
                    <span>Sign in with Salesforce</span>
                  </a>

                  <a
                    href={apiService.salesforceSignInUrl(nextPath, true)}
                    className="block text-center text-[12px] font-medium text-rn-primary hover:underline"
                  >
                    Use a Salesforce sandbox instead
                  </a>
                </div>
              </>
            )}

            {!methods.self_signup && (
              <p className="text-[12px] text-rn-ink-secondary text-center">
                Accounts are created by an administrator. Ask yours if you cannot sign in.
              </p>
            )}
          </div>

          <p className="text-center text-[12px] text-rn-ink-secondary">
            Protected by 4CECloud Labs SSO &amp; Sandbox Guardrails
          </p>
        </div>
      </main>
    </div>
  );
}

export default LoginPage;
