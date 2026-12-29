'use client';

import { useMemo, useState } from 'react';
import type { User } from 'firebase/auth';
import { useQueryClient } from '@tanstack/react-query';
import MarkdownRenderer from '@/components/MarkdownRenderer';
import { API_URL } from '@/lib/api';
import { usePoliciesMetaQuery, usePoliciesVersionsQuery } from '@/hooks/queries/usePoliciesQuery';
import type { PolicyVersion } from '@/hooks/queries/usePoliciesQuery';
import Throbber from '@/components/shared/Throbber';

export default function PolicyManager({ user }: { user: User }) {
  const queryClient = useQueryClient();

  const [actionLoading, setActionLoading] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');

  const [policyKey, setPolicyKey] = useState<string>('dataPolicy');

  const [selectedVersion, setSelectedVersion] = useState<string>('');

  // Editor fields
  const [editVersion, setEditVersion] = useState<string>('');
  const [titleDa, setTitleDa] = useState<string>('');
  const [contentMdDa, setContentMdDa] = useState<string>('');
  const [changeType, setChangeType] = useState<'minor' | 'major'>('minor');
  const [requiresReaccept, setRequiresReaccept] = useState<boolean>(false);
  const [changeSummary, setChangeSummary] = useState<string>('');

  const { data: metaData } = usePoliciesMetaQuery();
  const knownPolicies = metaData?.knownPolicies ?? [];
  const meta = metaData?.policies ?? {};

  const {
    data: versions = [],
    isFetching: versionsLoading,
    refetch: refetchVersions,
  } = usePoliciesVersionsQuery(policyKey);

  const loading = versionsLoading || actionLoading;

  const selected = useMemo(
    () => versions.find(v => v.version === (selectedVersion || editVersion)) || null,
    [versions, selectedVersion, editVersion]
  );

  const versionExists = useMemo(() => {
    const v = editVersion.trim();
    if (!v) return false;
    return versions.some(x => x.version === v);
  }, [versions, editVersion]);

  const loadIntoEditor = (v: PolicyVersion) => {
    setSelectedVersion(v.version);
    setEditVersion(v.version);
    setTitleDa(v.titleDa || '');
    setContentMdDa(v.contentMdDa || '');
    setChangeType((v.changeType as 'minor' | 'major') || (v.requiresReaccept ? 'major' : 'minor'));
    setRequiresReaccept(!!v.requiresReaccept);
    setChangeSummary(v.changeSummary || '');
  };

  const invalidateAll = () => {
    queryClient.invalidateQueries({ queryKey: ['policy', 'versions', policyKey] });
    queryClient.invalidateQueries({ queryKey: ['policy', 'meta'] });
  };

  const saveDraft = async () => {
    setActionLoading(true);
    setError('');
    setMessage('');
    try {
      if (!editVersion.trim()) throw new Error('Version is required');
      if (!titleDa.trim()) throw new Error('Title (DA) is required');
      if (!contentMdDa.trim()) throw new Error('Content (Markdown) is required');

      const token = await user.getIdToken();
      const res = await fetch(`${API_URL}/admin/policy/${policyKey}/versions/${encodeURIComponent(editVersion.trim())}`, {
        method: 'PUT',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({
          titleDa,
          contentMdDa,
          changeType,
          requiresReaccept,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.message || 'Failed to save draft');
      setMessage('Draft saved.');
      queryClient.invalidateQueries({ queryKey: ['policy', 'versions', policyKey] });
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Failed to save draft');
    } finally {
      setActionLoading(false);
    }
  };

  const submit = async () => {
    setActionLoading(true);
    setError('');
    setMessage('');
    try {
      const v = editVersion.trim();
      if (!v) throw new Error('Version is required');
      if (!versionExists) throw new Error('Version not found. Click "Save draft" first to create it.');
      const token = await user.getIdToken();
      const res = await fetch(`${API_URL}/admin/policy/${policyKey}/versions/${encodeURIComponent(v)}/submit`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.message || 'Failed to submit');
      setMessage('Submitted for review.');
      queryClient.invalidateQueries({ queryKey: ['policy', 'versions', policyKey] });
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Failed to submit');
    } finally {
      setActionLoading(false);
    }
  };

  const approve = async () => {
    setActionLoading(true);
    setError('');
    setMessage('');
    try {
      const v = editVersion.trim();
      if (!v) throw new Error('Version is required');
      if (!versionExists) throw new Error('Version not found. Click "Save draft" first to create it.');
      const token = await user.getIdToken();
      const res = await fetch(`${API_URL}/admin/policy/${policyKey}/versions/${encodeURIComponent(v)}/approve`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.message || 'Failed to approve');
      setMessage('Approved.');
      queryClient.invalidateQueries({ queryKey: ['policy', 'versions', policyKey] });
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Failed to approve');
    } finally {
      setActionLoading(false);
    }
  };

  const publish = async () => {
    setActionLoading(true);
    setError('');
    setMessage('');
    try {
      const v = editVersion.trim();
      if (!v) throw new Error('Version is required');
      if (!versionExists) throw new Error('Version not found. Click "Save draft" first to create it.');
      const token = await user.getIdToken();
      const res = await fetch(`${API_URL}/admin/policy/${policyKey}/versions/${encodeURIComponent(v)}/publish`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ changeSummary }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.message || 'Failed to publish');
      setMessage('Published.');
      invalidateAll();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Failed to publish');
    } finally {
      setActionLoading(false);
    }
  };

  const currentMeta = meta[policyKey];

  return (
    <div className="space-y-6">
      <details className="bg-card rounded-lg shadow border border-border overflow-hidden">
        <summary className="cursor-pointer select-none p-4 text-sm font-medium text-card-foreground hover:bg-muted/20">
          How the policy system works (click to expand)
        </summary>
        <div className="p-4 pt-0 text-sm text-muted-foreground space-y-3">
          <p>
            Policies are stored as <strong>versioned, immutable documents</strong> in Firestore. The website renders the
            <strong> current display version</strong>, and users must accept the <strong>current required version</strong> to continue.
          </p>

          <div className="space-y-1">
            <div className="font-medium text-card-foreground">Key concepts</div>
            <ul className="list-disc pl-5 space-y-1">
              <li>
                <strong>Policy</strong>: choose <code>dataPolicy</code> (Datapolitik) or <code>publicResultsConsent</code> (Offentliggørelse).
              </li>
              <li>
                <strong>Version</strong>: a unique identifier (e.g. <code>2026-02-03</code> or <code>2026-02-03.1</code>).
              </li>
              <li>
                <strong>Content format</strong>: the policy text is stored and edited as <strong>Markdown</strong> (GFM). The Preview on the right shows
                how it will render on the public pages.
              </li>
              <li>
                <strong>Display vs Required</strong>:
                <ul className="list-disc pl-5 mt-1 space-y-1">
                  <li>
                    <strong>Display</strong>: what the public pages show (<code>/datapolitik</code>, <code>/offentliggoerelse</code>).
                  </li>
                  <li>
                    <strong>Required</strong>: what users must accept. If required changes, users are redirected to <code>/consent</code>.
                  </li>
                </ul>
              </li>
              <li>
                <strong>requires re-accept</strong>: if checked, publishing will also update "Required" (and force users to accept again).
              </li>
            </ul>
          </div>

          <div className="space-y-1">
            <div className="font-medium text-card-foreground">Workflow</div>
            <ol className="list-decimal pl-5 space-y-1">
              <li><strong>Save draft</strong>: creates/updates the version (status: <code>draft</code>).</li>
              <li><strong>Submit for review</strong>: locks the draft for review (status: <code>pending_review</code>).</li>
              <li><strong>Approve</strong>: a different admin approves (status: <code>approved</code>).</li>
              <li><strong>Publish</strong>: makes it live (status: <code>published</code>) and updates Display/Required depending on flags.</li>
            </ol>
            <p className="text-xs">
              Four-eyes rule: for <strong>major</strong> changes (<code>requires re-accept</code>), the author cannot approve their own version.
            </p>
          </div>

          <div className="space-y-1">
            <div className="font-medium text-card-foreground">Markdown quick example</div>
            <p className="text-xs text-muted-foreground">
              Helpful guide: <a className="text-primary hover:underline" href="https://guides.github.com/features/mastering-markdown/" target="_blank" rel="noreferrer">Mastering Markdown</a>
            </p>
            <pre className="text-xs p-3 bg-muted/20 border border-border rounded overflow-auto">
{`# Datapolitik

**Version:** 2026-02-03

## 1. Hvem er vi?
...`}
            </pre>
          </div>

          <div className="space-y-1">
            <div className="font-medium text-card-foreground">Minor vs major edits</div>
            <ul className="list-disc pl-5 space-y-1">
              <li>
                <strong>Minor</strong> (typos/format/clarifications): publish with <code>requires re-accept</code> unchecked. Users are not interrupted.
              </li>
              <li>
                <strong>Major</strong> (new data/sharing/purpose/retention/public visibility): publish with <code>requires re-accept</code> checked.
              </li>
            </ul>
          </div>

          <p className="text-xs">
            Tip: once a version is submitted/published, it can&apos;t be edited. Create a new version for changes.
          </p>
        </div>
      </details>

      <div className="bg-card p-6 rounded-lg shadow border border-border">
        <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
          <div className="flex-1">
            <label className="block text-sm font-medium text-muted-foreground mb-1">Policy</label>
            <select
              value={policyKey}
              onChange={(e) => { setPolicyKey(e.target.value); setSelectedVersion(''); }}
              className="w-full p-2 border border-input rounded bg-background text-foreground"
            >
              {(knownPolicies.length ? knownPolicies : ['dataPolicy', 'publicResultsConsent']).map((k) => (
                <option key={k} value={k}>{k}</option>
              ))}
            </select>
            {currentMeta && (
              <p className="text-xs text-muted-foreground mt-2">
                Display: <strong>{currentMeta.displayVersion}</strong> • Required: <strong>{currentMeta.requiredVersion}</strong>
              </p>
            )}
          </div>
          <div className="flex gap-2">
            <button
              onClick={() => refetchVersions()}
              className="px-4 py-2 rounded border border-border bg-background hover:bg-muted text-sm"
              disabled={loading}
            >
              Refresh
            </button>
            <button
              onClick={() => {
                setSelectedVersion('');
                setEditVersion('');
                setTitleDa('');
                setContentMdDa('');
                setChangeType('minor');
                setRequiresReaccept(false);
                setChangeSummary('');
              }}
              className="px-4 py-2 rounded border border-border bg-background hover:bg-muted text-sm"
              disabled={loading}
            >
              New
            </button>
          </div>
        </div>

        {message && <div className="mt-4 bg-green-50 text-green-700 p-3 rounded border border-green-200">{message}</div>}
        {error && <div className="mt-4 bg-red-50 text-red-700 p-3 rounded border border-red-200">{error}</div>}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <div className="bg-card p-6 rounded-lg shadow border border-border">
          <h2 className="text-lg font-semibold mb-4 text-card-foreground">Versions</h2>
          {loading ? (
            <Throbber size="sm" />
          ) : versions.length === 0 ? (
            <div className="text-muted-foreground text-sm">No versions yet.</div>
          ) : (
            <div className="space-y-2">
              {versions.map(v => (
                <button
                  key={v.version}
                  onClick={() => loadIntoEditor(v)}
                  className={`w-full text-left p-3 rounded border transition ${
                    (selectedVersion === v.version || editVersion === v.version)
                      ? 'border-primary bg-primary/5'
                      : 'border-border hover:bg-muted/20'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="font-medium text-card-foreground">{v.version}</div>
                    <div className="text-xs text-muted-foreground">{v.status || ''}</div>
                  </div>
                  <div className="text-xs text-muted-foreground truncate">
                    {(v.titleDa || '').trim() || '(no title)'} • {v.changeType || (v.requiresReaccept ? 'major' : 'minor')}
                    {v.requiresReaccept ? ' • requires re-accept' : ''}
                  </div>
                </button>
              ))}
            </div>
          )}
        </div>

        <div className="bg-card p-6 rounded-lg shadow border border-border lg:col-span-2 space-y-4">
          <h2 className="text-lg font-semibold text-card-foreground">Editor</h2>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div>
              <label className="block text-sm font-medium text-muted-foreground mb-1">Version</label>
              <input
                value={editVersion}
                onChange={(e) => setEditVersion(e.target.value)}
                className="w-full p-2 border border-input rounded bg-background text-foreground"
                placeholder="e.g. 2026-02-03"
              />
            </div>
            <div>
              <label className="block text-sm font-medium text-muted-foreground mb-1">Title (DA)</label>
              <input
                value={titleDa}
                onChange={(e) => setTitleDa(e.target.value)}
                className="w-full p-2 border border-input rounded bg-background text-foreground"
                placeholder="Datapolitik"
              />
            </div>
          </div>

          <div className="flex flex-wrap gap-4 items-center">
            <label className="flex items-center gap-2 text-sm">
              <span className="text-muted-foreground">Change type</span>
              <select
                value={changeType}
                onChange={(e) => setChangeType(e.target.value as 'minor' | 'major')}
                className="p-2 border border-input rounded bg-background text-foreground"
              >
                <option value="minor">minor</option>
                <option value="major">major</option>
              </select>
            </label>
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={requiresReaccept}
                onChange={(e) => setRequiresReaccept(e.target.checked)}
              />
              <span className="text-muted-foreground">Requires re-accept</span>
            </label>
          </div>

          <div>
            <label className="block text-sm font-medium text-muted-foreground mb-1">Change summary (optional)</label>
            <input
              value={changeSummary}
              onChange={(e) => setChangeSummary(e.target.value)}
              className="w-full p-2 border border-input rounded bg-background text-foreground"
              placeholder="Short summary shown in history"
            />
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div>
              <label className="block text-sm font-medium text-muted-foreground mb-1">Content (Markdown, DA)</label>
              <textarea
                value={contentMdDa}
                onChange={(e) => setContentMdDa(e.target.value)}
                className="w-full h-72 p-2 border border-input rounded bg-background text-foreground font-mono text-xs"
                placeholder="# Datapolitik\n..."
              />
            </div>
            <div>
              <label className="block text-sm font-medium text-muted-foreground mb-1">Preview</label>
              <div className="h-72 overflow-auto p-3 border border-border rounded bg-background">
                <div className="prose prose-slate dark:prose-invert max-w-none">
                  <MarkdownRenderer markdown={contentMdDa || '_No content_'} />
                </div>
              </div>
            </div>
          </div>

          <div className="flex flex-wrap gap-2">
            <button
              onClick={saveDraft}
              disabled={loading}
              className="px-4 py-2 rounded bg-primary text-primary-foreground hover:opacity-90 font-medium disabled:opacity-50"
            >
              Save draft
            </button>
            <button
              onClick={submit}
              disabled={loading || !editVersion}
              className="px-4 py-2 rounded border border-border bg-background hover:bg-muted font-medium disabled:opacity-50"
            >
              Submit for review
            </button>
            <button
              onClick={approve}
              disabled={loading || !editVersion}
              className="px-4 py-2 rounded border border-border bg-background hover:bg-muted font-medium disabled:opacity-50"
            >
              Approve
            </button>
            <button
              onClick={publish}
              disabled={loading || !editVersion}
              className="px-4 py-2 rounded bg-foreground text-background hover:opacity-90 font-medium disabled:opacity-50"
            >
              Publish
            </button>
          </div>
          {!versionExists && editVersion.trim() && (
            <div className="text-xs text-muted-foreground">
              Tip: Click <strong>Save draft</strong> first to create the version before you can submit/approve/publish.
            </div>
          )}

          {selected && (
            <div className="text-xs text-muted-foreground">
              Status: <strong>{selected.status || '-'}</strong>
              {selected.createdByUid ? <> • Created by: <strong>{selected.createdByUid}</strong></> : null}
              {selected.approvedByUid ? <> • Approved by: <strong>{selected.approvedByUid}</strong></> : null}
              {selected.publishedByUid ? <> • Published by: <strong>{selected.publishedByUid}</strong></> : null}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
