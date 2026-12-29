import React, { useEffect, useState } from 'react';
import { Dialog } from '../profile/ConnectionDialogs';
import { apiService } from '../../services/apiService';

/** After GitHub sign-in: the accounts GitHub confirmed this person owns, to choose one from. */
export function GitHubLinkDialog({ selection, onLinked, onClose }) {
  const [found, setFound] = useState(null);
  const [error, setError] = useState('');
  const [linkingId, setLinkingId] = useState(null);

  useEffect(() => {
    let active = true;
    apiService
      .getGitHubChoices(selection)
      .then((res) => active && setFound(res))
      .catch((err) => active && setError(err.message || 'Could not load your GitHub accounts.'));
    return () => {
      active = false;
    };
  }, [selection]);

  const link = async (id) => {
    setLinkingId(id);
    setError('');
    try {
      onLinked((await apiService.linkGitHubChoice(selection, id)).message);
    } catch (err) {
      setError(err.message || 'The account could not be connected.');
      setLinkingId(null);
    }
  };

  return (
    <Dialog title="Connect a GitHub account" onClose={onClose}>
      {!found && !error && <p className="text-xs text-slate-500">Loading your GitHub accounts…</p>}
      {found && (
        <div className="space-y-3 text-xs">
          <p className="text-slate-600">
            Signed in to GitHub as <strong className="text-slate-900">{found.github_login}</strong>. Choose an account you own.
          </p>
          {found.installations.length === 0 && (
            <p className="text-slate-700">None of your accounts has the app installed yet. Install it, then connect again.</p>
          )}
          {found.installations.length > 0 && (
            <ul className="rounded-xl border border-slate-200 divide-y divide-slate-100">
              {found.installations.map((item) => (
                <li key={item.installation_id} className="p-3 flex items-center gap-3">
                  <div className="min-w-0 flex-1">
                    <p className="font-bold text-slate-800 truncate">{item.account_login}</p>
                    <p className="text-[11px] text-slate-500">
                      {item.linked_elsewhere
                        ? 'Already connected to another company here'
                        : item.account_type === 'User' ? 'Personal account' : 'Organization you own'}
                    </p>
                  </div>
                  <button
                    type="button"
                    disabled={item.linked_elsewhere || linkingId !== null}
                    onClick={() => link(item.installation_id)}
                    className="px-3 py-1.5 rounded-lg bg-purple-600 hover:bg-purple-700 text-white font-bold cursor-pointer disabled:opacity-40 disabled:cursor-default"
                  >
                    {linkingId === item.installation_id ? 'Connecting…' : item.linked_here ? 'Reconnect' : 'Connect'}
                  </button>
                </li>
              ))}
            </ul>
          )}
          {found.unconfirmed.length > 0 && (
            <p className="text-[11px] text-slate-500 leading-relaxed">
              Not offered, because GitHub did not confirm you are an owner: {found.unconfirmed.join(', ')}. An owner has to
              connect it, and may first need to accept the app&rsquo;s request to read organization members.
            </p>
          )}
          <a href={found.install_url} className="inline-block font-semibold text-purple-700 hover:text-purple-900">
            Install the app on another account
          </a>
        </div>
      )}
      {error && <p role="alert" className="text-xs text-rose-700">{error}</p>}
      <div className="flex justify-end">
        <button
          type="button" onClick={onClose}
          className="px-3.5 py-2 rounded-xl border border-slate-200 text-xs font-semibold text-slate-600 hover:bg-slate-50 cursor-pointer"
        >
          Close
        </button>
      </div>
    </Dialog>
  );
}
