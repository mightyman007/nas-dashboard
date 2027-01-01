import { useMutation, useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { api } from '../api/client';
import type { SkillsHostStatus, SkillsHostsResponse, SkillsStatus } from '../api/types';
import { Badge } from '../components/Badge';
import { formatRelativeTime, formatTimestamp, type BadgeTone } from '../format';

function isHostsResponse(data: SkillsStatus | SkillsHostsResponse): data is SkillsHostsResponse {
  return Array.isArray((data as SkillsHostsResponse).hosts);
}

function repoState(host: SkillsStatus): { tone: BadgeTone; label: string } {
  if (host.git_error) {
    return { tone: 'danger', label: 'Git error' };
  }
  if (host.behind && host.behind > 0) {
    return { tone: 'danger', label: `Behind by ${host.behind}` };
  }
  if (host.ahead && host.ahead > 0) {
    return { tone: 'warn', label: `Ahead by ${host.ahead}` };
  }
  if ((host.dirty_count ?? 0) > 0) {
    return { tone: 'warn', label: `Dirty · ${host.dirty_count} file(s)` };
  }
  return { tone: 'ok', label: 'In sync' };
}

function syncTone(host: SkillsStatus): { tone: BadgeTone; label: string } {
  const last = host.last_sync;
  if (!last) {
    return { tone: 'muted', label: 'No sync recorded' };
  }
  if (last.checker_ok === false) {
    return { tone: 'danger', label: 'Plugin check failed' };
  }
  if (last.checker_ok === true) {
    return { tone: 'ok', label: 'Sync OK' };
  }
  return { tone: 'info', label: 'Synced' };
}

function troubleshootTone(status: string): { tone: BadgeTone; label: string } {
  if (status === 'running') {
    return { tone: 'info', label: 'Running' };
  }
  return status === 'success'
    ? { tone: 'ok', label: 'Complete' }
    : { tone: 'danger', label: 'Failed' };
}

function HostPanel({ host }: { host: SkillsHostStatus }): React.ReactElement {
  if (!host.reachable) {
    return (
      <section className="panel">
        <div className="panel-header">{host.label} · Skills Sync</div>
        <div className="error-banner">Agent unreachable: {host.error ?? 'unknown error'}</div>
      </section>
    );
  }
  if (!host.configured) {
    return (
      <section className="panel">
        <div className="panel-header">{host.label} · Skills Sync</div>
        <div className="empty-panel">
          <p className="muted">Skills sync is not configured on this host.</p>
        </div>
      </section>
    );
  }

  const repo = repoState(host);
  const sync = syncTone(host);
  const last = host.last_sync;
  const plugins = host.plugins ?? [];
  const dirtyFiles = host.dirty_files ?? [];

  return (
    <section className="panel skills-host">
      <div className="panel-header">
        <span>{host.label} · Skills Sync</span>
        <span className="detail-sub">
          <Badge tone={repo.tone}>{repo.label}</Badge>
          <Badge tone={sync.tone}>{sync.label}</Badge>
        </span>
      </div>

      {host.git_error && <div className="error-banner">Git error: {host.git_error}</div>}

      {!host.git_error && (
        <>
          <div className="kv-grid">
            <div>
              <span className="kv-label">Branch</span>
              <span className="mono">{host.branch ?? '—'}</span>
            </div>
            <div>
              <span className="kv-label">Commit</span>
              <span>
                <span className="mono">{host.commit_short ?? '—'}</span>{' '}
                {host.commit_subject ?? ''}
              </span>
            </div>
            <div>
              <span className="kv-label">Committed</span>
              <span>{formatTimestamp(host.commit_date)}</span>
            </div>
            <div>
              <span className="kv-label">Upstream</span>
              <span className="mono">{host.upstream ?? '—'}</span>
            </div>
            <div>
              <span className="kv-label">Divergence</span>
              <span>
                {host.upstream
                  ? `ahead ${host.ahead ?? '?'} · behind ${host.behind ?? '?'}`
                  : 'no upstream configured'}
              </span>
            </div>
            <div>
              <span className="kv-label">Repo</span>
              <span className="mono small">{host.repo_path}</span>
            </div>
          </div>

          {dirtyFiles.length > 0 && (
            <div className="skills-dirty">
              <span className="kv-label">Uncommitted changes ({host.dirty_count ?? dirtyFiles.length})</span>
              <pre className="log-output small-pre">{dirtyFiles.join('\n')}</pre>
            </div>
          )}

          <div className="skills-section">
            <span className="kv-label">Last sync</span>
            {last ? (
              <div className="detail-sub">
                <span>{formatTimestamp(last.timestamp)}</span>
                <span className="muted">({formatRelativeTime(last.timestamp)})</span>
                {last.mode && <Badge tone="muted">{last.mode}</Badge>}
                {last.host && <span className="muted">on {last.host}</span>}
                {last.model && <span className="mono small">{last.model}</span>}
              </div>
            ) : (
              <div className="muted">Never synced on this host (no status file).</div>
            )}
            {last?.checker_ok === false && (
              <div className="error-banner">Plugin check failed during last sync: {last.checker_summary ?? 'unknown'}</div>
            )}
          </div>

          <div className="skills-section">
            <span className="kv-label">OpenCode plugins</span>
            {plugins.length === 0 ? (
              <div className="muted">No mapped plugins.</div>
            ) : (
              <div className="skills-plugin-list">
                {plugins.map((plugin) => {
                  const missing = !plugin.installed || !plugin.repo_exists;
                  const tone: BadgeTone = missing ? 'danger' : plugin.in_sync ? 'ok' : 'warn';
                  const label = missing ? 'Missing' : plugin.in_sync ? 'In sync' : 'Drift';
                  return (
                    <div className="skills-plugin-row" key={plugin.name}>
                      <span className="mono small">{plugin.name}</span>
                      <Badge tone={tone}>{label}</Badge>
                      <span className="muted small">
                        {plugin.is_symlink ? 'symlink' : 'copy'} → {plugin.target ?? plugin.install_path}
                      </span>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </>
      )}
    </section>
  );
}

export function SkillsPage(): React.ReactElement {
  const query = useQuery({
    queryKey: ['skillsStatus'],
    queryFn: api.skillsStatus,
    refetchInterval: 30000,
  });

  const [troubleshootId, setTroubleshootId] = useState<string | null>(null);
  const startTroubleshoot = useMutation({
    mutationFn: api.skillsTroubleshootStart,
    onSuccess: (data) => setTroubleshootId(data.job.id),
  });
  const troubleshootJob = useQuery({
    queryKey: ['skillsTroubleshoot', troubleshootId],
    queryFn: () => api.skillsTroubleshootJob(troubleshootId ?? ''),
    enabled: troubleshootId !== null,
    refetchInterval: (q) => (q.state.data?.job.status === 'running' ? 2000 : false),
  });
  const job = troubleshootJob.data?.job;
  const busy = startTroubleshoot.isPending || job?.status === 'running';
  const badge = job ? troubleshootTone(job.status) : null;

  const data = query.data;
  const hosts: SkillsHostStatus[] = data
    ? isHostsResponse(data)
      ? data.hosts
      : [{ ...data, id: 'active', label: 'Active host', reachable: true }]
    : [];

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Skills Sync</h1>
          <p className="muted">
            Personal skills repo state, OpenCode plugin health, and last sync per host.
          </p>
        </div>
        <div className="detail-sub">
          <button
            type="button"
            className="btn btn-secondary"
            disabled={busy}
            onClick={() => startTroubleshoot.mutate()}
          >
            {busy ? 'Troubleshooting…' : 'Troubleshoot with agent'}
          </button>
        </div>
      </div>

      {query.isError && (
        <div className="error-banner">Failed to load skills status: {(query.error as Error).message}</div>
      )}
      {query.isLoading && <p className="muted">Loading skills status…</p>}

      {startTroubleshoot.isError && (
        <div className="error-banner">
          Failed to start troubleshooting: {(startTroubleshoot.error as Error).message}
        </div>
      )}

      {job && (
        <section className="panel skills-troubleshoot">
          <div className="panel-header">
            <span>Agent troubleshooting</span>
            <span className="detail-sub">
              {badge && <Badge tone={badge.tone}>{badge.label}</Badge>}
              <span className="muted small">Job {job.id}</span>
              <span className="mono small">{job.model}</span>
            </span>
          </div>
          {job.error && <div className="error-banner">{job.error}</div>}
          <pre className="log-output small-pre">{job.output || 'Waiting for output…'}</pre>
        </section>
      )}

      {hosts.map((host) => (
        <HostPanel key={host.id} host={host} />
      ))}
    </div>
  );
}
