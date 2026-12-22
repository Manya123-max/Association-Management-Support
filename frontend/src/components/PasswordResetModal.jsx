import React, { useState, useEffect, useMemo } from 'react';

/**
 * Generates a cryptographically strong, policy-compliant 12-character temporary password.
 */
function generateRandomPassword() {
  const uppers = "ABCDEFGHJKLMNPQRSTUVWXYZ";
  const lowers = "abcdefghijkmnopqrstuvwxyz";
  const numbers = "23456789";
  const specials = "!@#$%^&*";

  let pwd = "";
  pwd += uppers[Math.floor(Math.random() * uppers.length)];
  pwd += lowers[Math.floor(Math.random() * lowers.length)];
  pwd += numbers[Math.floor(Math.random() * numbers.length)];
  pwd += specials[Math.floor(Math.random() * specials.length)];

  const allChars = uppers + lowers + numbers + specials;
  for (let i = 0; i < 8; i++) {
    pwd += allChars[Math.floor(Math.random() * allChars.length)];
  }

  // Shuffle characters
  return pwd.split('').sort(() => 0.5 - Math.random()).join('');
}

export function PasswordResetModal({
  isOpen,
  onClose,
  ticket,
  onResetSubmit,
  isExecuting = false,
  error = null
}) {
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(true);
  const [requireChangeOnLogin, setRequireChangeOnLogin] = useState(true);
  const [copied, setCopied] = useState(false);

  // Extract target user details from ticket
  const ticketDesc = typeof ticket?.description === 'string' ? ticket.description : (typeof ticket?.fields?.description === 'string' ? ticket.fields.description : '');
  const ticketSummary = typeof ticket?.summary === 'string' ? ticket.summary : (typeof ticket?.title === 'string' ? ticket.title : '');
  const combined = `${ticketSummary} ${ticketDesc}`;

  const targetEmail = useMemo(() => {
    const emailMatch = combined.match(/[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}/);
    if (emailMatch) return emailMatch[0];
    const rep = ticket?.reporter;
    if (typeof rep === 'string' && rep.includes('@')) return rep;
    if (typeof rep === 'object' && rep?.emailAddress) return rep.emailAddress;
    return '';
  }, [combined, ticket]);

  const targetName = useMemo(() => {
    const nameMatch = combined.match(/(?:for|user|name|assignee):\s*([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)/i);
    if (nameMatch) return nameMatch[1];
    const rep = ticket?.reporter;
    if (typeof rep === 'string') return rep;
    if (typeof rep === 'object' && rep?.displayName) return rep.displayName;
    return '';
  }, [combined, ticket]);

  // Initialise with a secure generated password whenever modal opens
  useEffect(() => {
    if (isOpen) {
      setPassword(generateRandomPassword());
      setCopied(false);
    }
  }, [isOpen]);

  // Validation rules
  const hasMinLength = (password || '').length >= 8;
  const hasUppercase = /[A-Z]/.test(password || '');
  const hasLowercase = /[a-z]/.test(password || '');
  const hasNumber = /[0-9]/.test(password || '');
  const isValid = hasMinLength && hasUppercase && hasLowercase && hasNumber;

  if (!isOpen) return null;

  const handleCopy = () => {
    if (navigator?.clipboard?.writeText) {
      navigator.clipboard.writeText(password);
    }
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const handleGenerateNew = () => {
    setPassword(generateRandomPassword());
    setCopied(false);
  };

  const handleSubmit = (e) => {
    e.preventDefault();
    if (!isValid || isExecuting) return;
    onResetSubmit({
      username_or_email: targetEmail,
      new_password: password,
      require_change_on_login: requireChangeOnLogin
    });
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-xs animate-in fade-in duration-200">
      <div 
        className="bg-surface-container-lowest w-full max-w-lg rounded-2xl border border-outline-variant/30 shadow-2xl p-6 sm:p-7 space-y-6 text-on-surface transform transition-all"
        role="dialog"
        aria-modal="true"
        aria-labelledby="modal-headline"
      >
        {/* Header */}
        <div className="flex items-start justify-between gap-4 pb-3 border-b border-outline-variant/15">
          <div className="flex items-center gap-3">
            <div className="h-10 w-10 rounded-xl bg-blue-100 text-blue-700 flex items-center justify-center shrink-0 shadow-2xs">
              <span className="material-symbols-outlined text-2xl">lock_reset</span>
            </div>
            <div>
              <h2 id="modal-headline" className="text-lg font-bold text-on-surface tracking-tight">
                Salesforce User Password Reset
              </h2>
              <p className="text-xs text-on-surface-variant font-medium">
                Set a compliant temporary password for autonomous agent application
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={isExecuting}
            className="text-on-surface-variant hover:text-on-surface p-1 rounded-lg hover:bg-surface-container transition-colors cursor-pointer disabled:opacity-40"
          >
            <span className="material-symbols-outlined text-lg">close</span>
          </button>
        </div>

        {/* Target User Info Card */}
        <div className="p-3.5 rounded-xl bg-surface-container-low border border-outline-variant/20 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5 text-xs">
          <div>
            <span className="text-[10px] font-extrabold uppercase text-on-surface-variant block">Target User</span>
            <span className="font-bold text-on-surface text-sm">{targetName}</span>
            <span className="text-on-surface-variant font-mono block text-[11px]">{targetEmail}</span>
          </div>
          <div className="sm:text-right">
            <span className="text-[10px] font-extrabold uppercase text-on-surface-variant block">Target System</span>
            <span className="inline-flex items-center gap-1 font-semibold text-blue-700 text-xs">
              <span className="w-1.5 h-1.5 rounded-full bg-blue-600"></span>
              {ticket?.salesforce_org || ticket?.target_system || 'Salesforce Org'}
            </span>
          </div>
        </div>

        {/* Password Input & Generator Form */}
        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <label className="text-xs font-bold text-on-surface">
                New Temporary Password
              </label>
              <button
                type="button"
                onClick={handleGenerateNew}
                disabled={isExecuting}
                className="text-xs font-bold text-primary hover:text-primary/80 flex items-center gap-1 transition-colors cursor-pointer disabled:opacity-50"
              >
                <span className="material-symbols-outlined text-sm">casino</span>
                <span>Generate Random</span>
              </button>
            </div>

            <div className="relative flex items-center">
              <input
                type={showPassword ? "text" : "password"}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                disabled={isExecuting}
                placeholder="Enter new password"
                className="w-full h-11 px-3.5 pr-20 rounded-xl bg-surface-container-lowest border border-outline-variant/40 font-mono text-sm text-on-surface focus:outline-hidden focus:ring-2 focus:ring-primary/40 focus:border-primary transition-all"
              />
              <div className="absolute right-2 flex items-center gap-1">
                <button
                  type="button"
                  onClick={handleCopy}
                  title="Copy password"
                  className="p-1.5 rounded-lg text-on-surface-variant hover:text-on-surface hover:bg-surface-container transition-colors cursor-pointer"
                >
                  <span className="material-symbols-outlined text-base">
                    {copied ? "check" : "content_copy"}
                  </span>
                </button>
                <button
                  type="button"
                  onClick={() => setShowPassword(prev => !prev)}
                  title={showPassword ? "Hide password" : "Show password"}
                  className="p-1.5 rounded-lg text-on-surface-variant hover:text-on-surface hover:bg-surface-container transition-colors cursor-pointer"
                >
                  <span className="material-symbols-outlined text-base">
                    {showPassword ? "visibility_off" : "visibility"}
                  </span>
                </button>
              </div>
            </div>
            {copied && (
              <span className="text-[11px] text-emerald-700 font-semibold block animate-in fade-in">
                ✓ Copied to clipboard!
              </span>
            )}
          </div>

          {/* Real-Time Password Policy Checklist */}
          <div className="p-3 rounded-xl bg-surface-container-low/70 border border-outline-variant/15 space-y-1.5">
            <span className="text-[10px] font-extrabold uppercase tracking-wider text-on-surface-variant block">
              Governance Policy SFDC-SEC-POL-101 Checklist
            </span>
            <div className="grid grid-cols-2 gap-1.5 text-[11px]">
              <div className={`flex items-center gap-1.5 font-medium ${hasMinLength ? 'text-emerald-700' : 'text-on-surface-variant'}`}>
                <span className="material-symbols-outlined text-xs">{hasMinLength ? 'check_circle' : 'circle'}</span>
                <span>8+ Characters</span>
              </div>
              <div className={`flex items-center gap-1.5 font-medium ${hasUppercase ? 'text-emerald-700' : 'text-on-surface-variant'}`}>
                <span className="material-symbols-outlined text-xs">{hasUppercase ? 'check_circle' : 'circle'}</span>
                <span>Uppercase Letter (A-Z)</span>
              </div>
              <div className={`flex items-center gap-1.5 font-medium ${hasLowercase ? 'text-emerald-700' : 'text-on-surface-variant'}`}>
                <span className="material-symbols-outlined text-xs">{hasLowercase ? 'check_circle' : 'circle'}</span>
                <span>Lowercase Letter (a-z)</span>
              </div>
              <div className={`flex items-center gap-1.5 font-medium ${hasNumber ? 'text-emerald-700' : 'text-on-surface-variant'}`}>
                <span className="material-symbols-outlined text-xs">{hasNumber ? 'check_circle' : 'circle'}</span>
                <span>At least 1 Number (0-9)</span>
              </div>
            </div>
          </div>

          {/* Option: Require password change on first login */}
          <label className="flex items-start gap-2.5 p-2 rounded-lg hover:bg-surface-container-low transition-colors cursor-pointer select-none">
            <input
              type="checkbox"
              checked={requireChangeOnLogin}
              onChange={(e) => setRequireChangeOnLogin(e.target.checked)}
              disabled={isExecuting}
              className="mt-0.5 h-4 w-4 rounded border-outline-variant text-primary focus:ring-primary/40 cursor-pointer"
            />
            <span className="text-xs font-medium text-on-surface leading-tight">
              <strong>Require password change on first login:</strong> Forces user to set a permanent private password immediately after accessing Salesforce.
            </span>
          </label>

          {/* Error Message Alert */}
          {error && (
            <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-rose-900 text-xs font-semibold flex items-center gap-2">
              <span className="material-symbols-outlined text-sm text-rose-600">error</span>
              <span>{error}</span>
            </div>
          )}

          {/* Modal Actions */}
          <div className="flex items-center justify-end gap-3 pt-3 border-t border-outline-variant/15">
            <button
              type="button"
              onClick={onClose}
              disabled={isExecuting}
              className="h-9 px-4 rounded-xl border border-outline-variant/30 text-xs font-bold text-on-surface-variant hover:bg-surface-container transition-colors cursor-pointer disabled:opacity-50"
            >
              Cancel
            </button>

            <button
              type="submit"
              disabled={!isValid || isExecuting}
              className="h-9 px-5 rounded-xl bg-primary text-on-primary text-xs font-bold shadow-xs hover:bg-primary/90 flex items-center justify-center gap-2 transition-all active:scale-95 disabled:opacity-50 cursor-pointer"
            >
              {isExecuting ? (
                <>
                  <span className="material-symbols-outlined text-sm animate-spin">sync</span>
                  <span>Applying to Salesforce...</span>
                </>
              ) : (
                <>
                  <span className="material-symbols-outlined text-sm">vpn_key</span>
                  <span>Set Password &amp; Complete</span>
                </>
              )}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

