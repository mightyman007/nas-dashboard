import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { api, getActiveHost } from '../api/client';
import type { PolicyMode } from '../api/types';
import { Badge } from '../components/Badge';
import { LogsPanel } from '../components/LogsPanel';
import { Modal } from '../components/Modal';
import { PolicySelect } from '../components/PolicySelect';
import { TerminalView } from '../components/TerminalView';
import { useToast } from '../components/ToastContext';
import {
  formatDuration,
  formatRelativeTime,
  formatTimestamp,
  jobStatusTone,
  jobSummary,
  policyLabel,
  shortDigest,
  updateBadgeLabel,
  updateBadgeTone,
} from '../format';

type TabId = 'logs' | 'diagnostics' | 'terminal' | 'details';

export function ContainerDetailPage(): React.ReactElement {
  const { id = '' } = useParams();
  const isAllHost = getActiveHost() === 'all';
  const [searchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const queryTab = searchParams.get('tab');
  const initialTab: TabId =
    queryTab === 'diagnostics' || queryTab === 'terminal' || queryTab === 'details'
      ? queryTab
      : 'logs';
  const [tab, setTab] = useState<TabId>(initialTab);
  const [confirm, setConfirm] = useState<null | 'stop' | 'restart' | 'update'>(null);

  const detail = useQuery({
    queryKey: ['container', id],
    queryFn: () => api.containerDetail(id),
    refetchInterval: 5000,
  });
  const overview = useQuery({
    queryKey: ['overview'],
    queryFn: api.overview,
    refetchInterval: 8000,
  });
  const policies = useQuery({ queryKey: ['policies'], queryFn: api.policies });
  const diagnostics = useQuery({
    queryKey: ['diagnostics', id],
    queryFn: () => api.diagnostics(id),
    enabled: tab === 'diagnostics',
    staleTime: 0,
  });

  const actionMutation = useMutation({
    mutationFn: (action: 'start' | 'stop' | 'restart') => api.action(id, action),
    onSuccess: (_res, action) => {
      pushToast(`${action} requested`, 'ok');
      setConfirm(null);
      queryClient.invalidateQueries({ queryKey: ['container', id] });
      queryClient.invalidateQueries({ queryKey: ['overview'] });
    },
    onError: (err: Error) => pushToast(`Action failed: ${err.message}`, 'danger'),
  });

  const updateMutation = useMutation({
    mutationFn: () => api.updateContainer(id),
    onSuccess: (res) => {
      pushToast(
        res.existing ? `Update already running (job ${res.job_id})` : `Update queued (job ${res.job_id})`,
        'ok',
      );
      setConfirm(null);
      queryClient.invalidateQueries({ queryKey: ['container', id] });
      queryClient.invalidateQueries({ queryKey: ['jobs'] });
      queryClient.invalidateQueries({ queryKey: ['overview'] });
    },
    onError: (err: Error) => pushToast(`Update failed to start: ${err.message}`, 'danger'),
  });

  const policyMutation = useMutation({
    mutationFn: (mode: PolicyMode | null) =>
      api.setPolicies([{ scope: 'container', key: detail.data?.container.name ?? '', mode }]),
    onSuccess: () => {
      pushToast('Policy updated', 'ok');
      queryClient.invalidateQueries({ queryKey: ['container', id] });
      queryClient.invalidateQueries({ queryKey: ['overview'] });
      queryClient.invalidateQueries({ queryKey: ['policies'] });
    },
    onError: (err: Error) => pushToast(`Policy update failed: ${err.message}`, 'danger'),
  });

  if (detail.isLoading) {
    return <div className="panel empty-panel">Loading container…</div>;
  }
  if (detail.isError || !detail.data) {
    return (
      <div className="panel empty-panel error-text">
        Failed to load container: {(detail.error as Error)?.message ?? 'not found'}
      </div>
    );
  }

  const c = detail.data.container;
  const policy = detail.data.policy;
  const update = detail.data.update;
  const summary = overview.data?.containers.find((x) => x.id === id || x.name === c.name);
  const containerOverride = policies.data?.overrides.find(
    (o) => o.scope === 'container' && o.key === c.name,
  );
  const running = c.running;
  const issue = c.issue;
  const unhealthy = Boolean(issue?.attention);
  const statusTone = unhealthy
    ? 'danger'
    : !running
      ? 'muted'
      : c.health === 'starting'
        ? 'warn'
        : c.health === 'healthy'
          ? 'ok'
          : 'info';
  const statusText = issue?.attention
    ? issue.summary
    : !running
      ? issue?.code === 'created'
        ? 'created · inactive'
        : issue?.code === 'exited_cleanly'
          ? 'exited cleanly'
          : c.state
      : `${c.state}${c.health ? ` · ${c.health}` : ''}`;
  const blockedByPolicy = policy?.mode === 'pinned' || policy?.mode === 'ignored';

  async function copyText(text: string, label: string): Promise<void> {
    try {
      await navigator.clipboard.writeText(text);
      pushToast(`${label} copied`, 'ok');
    } catch {
      pushToast('Clipboard unavailable', 'danger');
    }
  }

  function downloadDiagnostics(text: string): void {
    const blob = new Blob([text], { type: 'text/plain' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${c.name}-diagnostics.txt`;
    a.click();
    URL.revokeObjectURL(url);
  }

  return (
    <div className="page">
      <div className="breadcrumb">
        <Link to={`/stacks/${encodeURIComponent(c.labels['com.docker.compose.project'] ?? summary?.project ?? 'standalone')}`}>
          ← {summary?.project ?? c.labels['com.docker.compose.project'] ?? 'Standalone'}
        </Link>
      </div>

      <div className="page-header detail-header">
        <div>
          <h1>{c.name}</h1>
          <div className="detail-sub">
            <Badge tone={statusTone}>{statusText}</Badge>
            {summary?.host_label && <Badge tone="muted">{summary.host_label}</Badge>}
            {update && <Badge tone={updateBadgeTone(update)}>{updateBadgeLabel(update)}</Badge>}
            {policy && <Badge tone="muted">{policyLabel(policy.mode)} policy</Badge>}
            <span className="muted mono">{c.image}</span>
          </div>
        </div>
        <div className="page-actions">
          {policy && !isAllHost && (
            <label className="field-inline">
              Policy
              <PolicySelect
                value={containerOverride?.mode ?? ''}
                defaultMode={policy.default_mode}
                disabled={policyMutation.isPending}
                onChange={(mode) => policyMutation.mutate(mode)}
              />
            </label>
          )}
          <button
            type="button"
            className="btn btn-secondary"
            disabled={!running || actionMutation.isPending}
            onClick={() => {
              actionMutation.mutate('restart');
            }}
          >
            Restart
          </button>
          {running ? (
            <button
              type="button"
              className="btn btn-danger-outline"
              disabled={actionMutation.isPending}
              onClick={() => setConfirm('stop')}
            >
              Stop
            </button>
          ) : (
            <button
              type="button"
              className="btn btn-secondary"
              disabled={actionMutation.isPending}
              onClick={() => actionMutation.mutate('start')}
            >
              Start
            </button>
          )}
          <button
            type="button"
            className="btn btn-primary"
            disabled={blockedByPolicy || updateMutation.isPending}
            title={
              blockedByPolicy
                ? `Policy is ${policy?.mode}; switch to auto/notify to enable updates`
                : 'Take a backup where supported, pull images, recreate, and verify health'
            }
            onClick={() => setConfirm('update')}
          >
            {update?.soak_pending ? 'Update now (major override)' : 'Update now'}
          </button>
        </div>
      </div>

      {policy?.note && <p className="policy-note">{policy.note}</p>}

      {issue && (issue.attention || issue.inactive) && (
        <section className={`panel issue-card issue-${issue.severity}`}>
          <div className="issue-header">
            <div>
              <h3>What&apos;s going on</h3>
              <div className="issue-title">{issue.summary}</div>
            </div>
            <Badge tone={issue.attention ? 'danger' : 'muted'}>
              {issue.attention ? 'Needs attention' : 'Inactive / informational'}
            </Badge>
          </div>
          <div className="issue-body">
            <p>{issue.detail}</p>
          </div>
          <div className="issue-actions">
            {issue.suggested_actions.includes('view_logs') && (
              <button type="button" className="btn btn-secondary btn-small" onClick={() => setTab('logs')}>
                View logs
              </button>
            )}
            {issue.suggested_actions.includes('diagnostics') && (
              <button
                type="button"
                className="btn btn-secondary btn-small"
                onClick={() => setTab('diagnostics')}
              >
                Open diagnostics
              </button>
            )}
            {issue.suggested_actions.includes('restart') && running && (
              <button
                type="button"
                className="btn btn-secondary btn-small"
                disabled={actionMutation.isPending}
                onClick={() => actionMutation.mutate('restart')}
              >
                Restart container
              </button>
            )}
            {issue.suggested_actions.includes('start') && !running && (
              <button
                type="button"
                className="btn btn-secondary btn-small"
                disabled={actionMutation.isPending}
                onClick={() => actionMutation.mutate('start')}
              >
                Start container
              </button>
            )}
          </div>
        </section>
      )}

      {detail.data.recent_jobs.length > 0 && (
        <div className="panel recent-jobs">
          <div className="panel-header">Recent jobs for this container</div>
          {detail.data.recent_jobs.map((job) => (
            <Link key={job.id} to={`/jobs?job=${job.id}`} className="recent-job-link">
              <Badge tone={jobStatusTone(job.status)}>{job.status}</Badge>
              <span>{job.title}</span>
              <span className="muted">{formatRelativeTime(job.created_at)}</span>
              <span className="muted">{jobSummary(job)}</span>
            </Link>
          ))}
        </div>
      )}

      <section className="detail-grid">
        <div className="panel update-card">
          <div className="panel-header">Update status</div>
          {update ? (
            <>
              <div className="kv-grid">
                <div>
                  <span className="kv-label">Status</span>
                  <span>
                    <Badge tone={updateBadgeTone(update)}>{updateBadgeLabel(update)}</Badge>
                  </span>
                </div>
                <div>
                  <span className="kv-label">Current version</span>
                  <span className="mono">{update.current_version ?? '—'}</span>
                </div>
                <div>
                  <span className="kv-label">Latest version</span>
                  <span className="mono">{update.latest_version ?? '—'}</span>
                </div>
                <div>
                  <span className="kv-label">Local digest</span>
                  <span className="mono">{shortDigest(update.local_digest)}</span>
                </div>
                <div>
                  <span className="kv-label">Remote digest</span>
                  <span className="mono">{shortDigest(update.remote_digest)}</span>
                </div>
                <div>
                  <span className="kv-label">Checked</span>
                  <span>{formatRelativeTime(update.checked_at)}</span>
                </div>
              </div>
              {update.note && <p className="muted small">{update.note}</p>}
              {update.error && <div className="error-banner small">{update.error}</div>}
            </>
          ) : (
            <p className="muted">No update information available.</p>
          )}
        </div>

        <div className="panel">
          <div className="panel-header">Container</div>
          <div className="kv-grid">
            <div>
              <span className="kv-label">State</span>
              <span>{summary?.status_text || c.state}</span>
            </div>
            <div>
              <span className="kv-label">Started</span>
              <span>{formatRelativeTime(c.started_at)}</span>
            </div>
            <div>
              <span className="kv-label">Restart count</span>
              <span>{c.restart_count}</span>
            </div>
            <div>
              <span className="kv-label">Uptime</span>
              <span>{formatDuration(c.started_at, null)}</span>
            </div>
            <div>
              <span className="kv-label">Container ID</span>
              <span className="mono">{c.id}</span>
            </div>
            <div>
              <span className="kv-label">Workflow</span>
              <span>{policy?.workflow ?? 'generic'}</span>
            </div>
          </div>
        </div>
      </section>

      <section className="panel tabs-panel">
        <div className="tabs" role="tablist">
          {(['logs', 'diagnostics', 'terminal', 'details'] as TabId[]).map((t) => (
            <button
              key={t}
              type="button"
              role="tab"
              aria-selected={tab === t}
              className={tab === t ? 'tab active' : 'tab'}
              onClick={() => setTab(t)}
            >
              {t === 'logs' && 'Logs'}
              {t === 'diagnostics' && 'Diagnostics'}
              {t === 'terminal' && 'Terminal / exec'}
              {t === 'details' && 'Inspect details'}
            </button>
          ))}
        </div>
        <div className="tab-content">
          {tab === 'logs' && <LogsPanel containerId={c.id} />}
          {tab === 'diagnostics' && (
            <div className="diagnostics-panel">
              <div className="toolbar">
                <span className="muted small">
                  Sanitized bundle: logs, health, policy, update state, inspect with secrets redacted.
                </span>
                <div className="toolbar-spacer" />
                <button
                  type="button"
                  className="btn btn-secondary btn-small"
                  onClick={() => diagnostics.refetch()}
                  disabled={diagnostics.isFetching}
                >
                  {diagnostics.isFetching ? 'Loading…' : 'Regenerate'}
                </button>
                <button
                  type="button"
                  className="btn btn-secondary btn-small"
                  disabled={!diagnostics.data}
                  onClick={() => diagnostics.data && copyText(diagnostics.data.text, 'Diagnostics')}
                >
                  Copy
                </button>
                <button
                  type="button"
                  className="btn btn-secondary btn-small"
                  disabled={!diagnostics.data}
                  onClick={() => diagnostics.data && downloadDiagnostics(diagnostics.data.text)}
                >
                  Download
                </button>
              </div>
              {diagnostics.isError && (
                <div className="error-banner">{(diagnostics.error as Error).message}</div>
              )}
              <pre className="log-output">{diagnostics.data?.text ?? 'Generating diagnostics…'}</pre>
            </div>
          )}
          {tab === 'terminal' && <TerminalView containerId={c.id} containerName={c.name} />}
          {tab === 'details' && (
            <div className="details-panel">
              <div className="detail-section">
                <h3>Image &amp; compose</h3>
                <div className="kv-grid">
                  <div>
                    <span className="kv-label">Image ref</span>
                    <span className="mono">{c.image}</span>
                  </div>
                  <div>
                    <span className="kv-label">Image ID</span>
                    <span className="mono">{c.image_id}</span>
                  </div>
                  <div>
                    <span className="kv-label">Working dir</span>
                    <span className="mono">{summary?.compose.working_dir ?? '—'}</span>
                  </div>
                  <div>
                    <span className="kv-label">Compose files</span>
                    <span className="mono">{summary?.compose.config_files.join(', ') || '—'}</span>
                  </div>
                  <div>
                    <span className="kv-label">Created</span>
                    <span>{formatTimestamp(c.created)}</span>
                  </div>
                  <div>
                    <span className="kv-label">Networks</span>
                    <span>{c.networks.join(', ') || '—'}</span>
                  </div>
                </div>
              </div>

              <div className="detail-section">
                <h3>Mounts</h3>
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Source</th>
                      <th>Destination</th>
                      <th>Mode</th>
                    </tr>
                  </thead>
                  <tbody>
                    {c.mounts.map((m) => (
                      <tr key={`${m.source}-${m.destination}`}>
                        <td className="mono small">{m.source}</td>
                        <td className="mono small">{m.destination}</td>
                        <td>{m.rw ? 'rw' : 'ro'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {c.health_log.length > 0 && (
                <div className="detail-section">
                  <h3>Health check log</h3>
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Exit</th>
                        <th>Output</th>
                        <th>Time</th>
                      </tr>
                    </thead>
                    <tbody>
                      {c.health_log.map((h, i) => (
                        <tr key={`${h.start}-${i}`}>
                          <td>{h.exit_code ?? '—'}</td>
                          <td className="mono small">{h.output || '—'}</td>
                          <td className="small">{formatTimestamp(h.start)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              <div className="detail-section">
                <h3>Environment (secrets redacted)</h3>
                <div className="env-grid">
                  {c.env.map((e) => (
                    <div key={e.key} className="env-row">
                      <span className="mono env-key">{e.key}</span>
                      <span className="mono env-val">{e.value}</span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
        </div>
      </section>

      {confirm && (
        <Modal
          title={
            confirm === 'update'
              ? `Update ${c.name}?`
              : confirm === 'stop'
                ? `Stop ${c.name}?`
                : `Restart ${c.name}?`
          }
          confirmLabel={
            confirm === 'update' ? 'Start update' : confirm === 'stop' ? 'Stop container' : 'Restart container'
          }
          confirmTone={confirm === 'stop' ? 'danger' : 'primary'}
          busy={updateMutation.isPending || actionMutation.isPending}
          onCancel={() => setConfirm(null)}
          onConfirm={() => {
            if (confirm === 'update') {
              updateMutation.mutate();
            } else {
              actionMutation.mutate(confirm);
            }
          }}
        >
          {confirm === 'update' && (
            <p>
              {policy?.workflow === 'immich' &&
                'This runs the managed Immich workflow: DB backup, exact version pin, image pull, recreate, health + API verification (with rollback on failure). '}
              {policy?.workflow === 'plex' &&
                'This runs the managed Plex workflow: defers while playback is active, pulls latest, recreates Plex and verifies health. '}
              {policy?.workflow === 'generic' &&
                'This pulls the current image tag and recreates the container through its compose project, then waits for health (rolls back the image on failure). '}
              {update?.soak_pending && (
                <strong>
                  This is a major version that has not finished its soak window; the update is being
                  triggered manually.
                </strong>
              )}
            </p>
          )}
          {confirm === 'stop' && <p>The container will be stopped. Its restart policy will not restart it until started manually.</p>}
          {confirm === 'restart' && <p>The container will be restarted; brief downtime is expected.</p>}
        </Modal>
      )}
    </div>
  );
}
