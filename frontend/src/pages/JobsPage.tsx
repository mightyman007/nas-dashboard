import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useSearchParams } from 'react-router-dom';
import { api, getActiveHost } from '../api/client';
import type { ContainerSummary, Job } from '../api/types';
import { Badge } from '../components/Badge';
import { Modal } from '../components/Modal';
import { useToast } from '../components/ToastContext';
import {
  containerDisplayVersion,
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

function canUpdate(container: ContainerSummary): boolean {
  return container.policy.mode === 'auto' || container.policy.mode === 'notify';
}

function isReady(container: ContainerSummary): boolean {
  return canUpdate(container) && container.update.available && container.update.auto_ready;
}

function updateTargetKey(container: ContainerSummary): string {
  const workflow = container.policy.workflow;
  const target =
    workflow === 'immich' ? 'immich' : workflow === 'plex' ? 'plex' : container.name;
  return `${container.host_id ?? ''}:${target}`;
}

function eligibleUpdateTargets(containers: ContainerSummary[]): ContainerSummary[] {
  const ready = containers.filter((c) => isReady(c));
  const immichServerHosts = new Set(
    ready
      .filter((c) => c.policy.workflow === 'immich' && c.name === 'immich_server')
      .map((c) => c.host_id ?? ''),
  );
  const seen = new Set<string>();
  const out: ContainerSummary[] = [];
  for (const c of ready) {
    if (
      c.policy.workflow === 'immich' &&
      c.name !== 'immich_server' &&
      immichServerHosts.has(c.host_id ?? '')
    ) {
      continue;
    }
    const key = updateTargetKey(c);
    if (seen.has(key)) {
      continue;
    }
    seen.add(key);
    out.push(c);
  }
  return out;
}

export function JobsPage(): React.ReactElement {
  const [params, setParams] = useSearchParams();
  const selectedId = params.get('job');
  const isAllHost = getActiveHost() === 'all';
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const [confirmApplyAll, setConfirmApplyAll] = useState(false);

  const overview = useQuery({
    queryKey: ['overview'],
    queryFn: api.overview,
    refetchInterval: (query) => (query.state.data?.checking ? 2000 : 8000),
  });
  const jobsQuery = useQuery({
    queryKey: ['jobs'],
    queryFn: api.jobs,
    refetchInterval: 3000,
  });
  const jobQuery = useQuery({
    queryKey: ['job', selectedId],
    queryFn: () => api.job(selectedId ?? ''),
    enabled: Boolean(selectedId),
    refetchInterval: (query) => {
      const status = query.state.data?.job.status;
      return status === 'running' || status === 'queued' ? 1200 : 5000;
    },
  });

  const pendingUpdates = useMemo(() => {
    const containers = (overview.data?.containers ?? []).filter((c) => c.update?.available);
    return [...containers].sort((a, b) => {
      const hostDiff = (a.host_label ?? '').localeCompare(b.host_label ?? '');
      if (hostDiff !== 0) {
        return hostDiff;
      }
      return a.name.localeCompare(b.name);
    });
  }, [overview.data]);
  const eligible = useMemo(() => eligibleUpdateTargets(pendingUpdates), [pendingUpdates]);

  const updateOne = useMutation({
    mutationFn: (vars: { id: string; name: string }) => api.updateContainer(vars.id),
    onSuccess: (res, vars) => {
      pushToast(
        res.existing ? `Update already queued for ${vars.name}` : `Update queued for ${vars.name}`,
        'ok',
      );
      queryClient.invalidateQueries({ queryKey: ['overview'] });
      queryClient.invalidateQueries({ queryKey: ['jobs'] });
    },
    onError: (err: Error) => pushToast(`Update failed to start: ${err.message}`, 'danger'),
  });
  const applyAll = useMutation({
    mutationFn: async (targets: ContainerSummary[]) => {
      const queued: string[] = [];
      const failed: string[] = [];
      for (const c of targets) {
        try {
          const res = await api.updateContainer(c.id);
          queued.push(res.existing ? `${c.name} (already queued)` : c.name);
        } catch (err) {
          failed.push(`${c.name}: ${(err as Error).message}`);
        }
      }
      return { queued, failed };
    },
    onSuccess: (res) => {
      if (res.failed.length > 0) {
        pushToast(
          `Queued ${res.queued.length} update(s); failed: ${res.failed.join('; ')}`,
          'danger',
        );
      } else {
        pushToast(`Queued ${res.queued.length} update job(s)`, 'ok');
      }
      setConfirmApplyAll(false);
      queryClient.invalidateQueries({ queryKey: ['overview'] });
      queryClient.invalidateQueries({ queryKey: ['jobs'] });
    },
    onError: (err: Error) => pushToast(`Apply updates failed: ${err.message}`, 'danger'),
  });

  const jobs: Job[] = jobsQuery.data?.jobs ?? [];
  const active = jobs.filter((j) => j.status === 'running' || j.status === 'queued');
  const selectedJob = jobQuery.data?.job;
  const settings = overview.data?.settings;

  function selectJob(id: string): void {
    setParams({ job: id });
  }

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Updates &amp; Jobs</h1>
          <p className="muted">Pending updates, serialized update jobs, live progress, and history.</p>
        </div>
      </div>

      <section className="panel pending-updates-panel">
        <div className="panel-header">
          <span>Pending updates</span>
          <span className="muted small">
            {pendingUpdates.length} available · {eligible.length} ready
            {settings
              ? settings.auto_enabled
                ? ` · auto-updates on (${settings.window_start}–${settings.window_end} local)`
                : ' · auto-updates off'
              : ''}
          </span>
        </div>
        {isAllHost && (
          <p className="muted small">
            Showing all hosts. Auto-update windows are configured per host under{' '}
            <Link to="/settings">Policies &amp; Settings</Link>.
          </p>
        )}
        {overview.isError && (
          <div className="error-banner">
            Failed to load update status: {(overview.error as Error).message}
          </div>
        )}
        {overview.isLoading && <p className="muted">Loading update status…</p>}
        {overview.data && pendingUpdates.length === 0 && (
          <p className="muted">All containers are up to date (or pinned/ignored).</p>
        )}
        {pendingUpdates.length > 0 && (
          <>
            <table className="data-table pending-updates-table">
              <thead>
                <tr>
                  <th>Container</th>
                  <th>Version</th>
                  <th>Update</th>
                  <th>Policy</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {pendingUpdates.map((c) => (
                  <tr key={c.id}>
                    <td>
                      {c.host_label && <Badge tone="muted">{c.host_label}</Badge>}{' '}
                      <Link to={`/containers/${encodeURIComponent(c.id)}`}>
                        <strong>{c.name}</strong>
                      </Link>
                      <div className="muted small">{c.project}</div>
                    </td>
                    <td className="mono">
                      {containerDisplayVersion(c)} →{' '}
                      {c.update.latest_version ?? shortDigest(c.update.remote_digest)}
                    </td>
                    <td>
                      <Badge tone={updateBadgeTone(c.update)}>{updateBadgeLabel(c.update)}</Badge>
                      {c.update.note && <div className="muted small">{c.update.note}</div>}
                    </td>
                    <td>
                      <Badge tone="muted">{policyLabel(c.policy.mode)}</Badge>
                    </td>
                    <td>
                      <button
                        type="button"
                        className="btn btn-secondary btn-small"
                        disabled={!canUpdate(c) || updateOne.isPending || applyAll.isPending}
                        onClick={() => updateOne.mutate({ id: c.id, name: c.name })}
                      >
                        Update
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="pending-updates-actions">
              <button
                type="button"
                className="btn btn-primary btn-small"
                disabled={eligible.length === 0 || applyAll.isPending}
                onClick={() => setConfirmApplyAll(true)}
              >
                {applyAll.isPending
                  ? 'Queueing…'
                  : `Apply all ready updates (${eligible.length})`}
              </button>
            </div>
          </>
        )}
      </section>

      {jobsQuery.isError && (
        <div className="error-banner">Failed to load jobs: {(jobsQuery.error as Error).message}</div>
      )}
      {active.length > 0 && (
        <div className="info-banner">{active.length} job(s) queued or running.</div>
      )}

      <div className="jobs-layout">
        <section className="panel jobs-list-panel">
          <div className="panel-header">Job history</div>
          {jobs.length === 0 && <p className="muted">No update jobs yet.</p>}
          {jobs.map((job) => (
            <button
              key={job.id}
              type="button"
              className={job.id === selectedId ? 'job-row selected' : 'job-row'}
              onClick={() => selectJob(job.id)}
            >
              <div className="job-row-top">
                <Badge tone={jobStatusTone(job.status)}>{job.status}</Badge>
                {job.host_label && <Badge tone="muted">{job.host_label}</Badge>}
                <span className="job-title">{job.title}</span>
              </div>
              <div className="job-row-meta">
                <span>{formatRelativeTime(job.created_at)}</span>
                <span>{formatDuration(job.started_at, job.finished_at)}</span>
                <span className="muted">{jobSummary(job)}</span>
              </div>
            </button>
          ))}
        </section>

        <section className="panel job-detail-panel">
          {!selectedId && (
            <div className="empty-panel">
              <p className="muted">Select a job to see its output and result.</p>
              {active[0] && (
                <button type="button" className="btn btn-primary" onClick={() => selectJob(active[0].id)}>
                  Open active job: {active[0].title}
                </button>
              )}
            </div>
          )}
          {selectedId && jobQuery.isLoading && <p className="muted">Loading job…</p>}
          {selectedJob && (
            <>
              <div className="job-detail-header">
                <div>
                  <h2>{selectedJob.title}</h2>
                  <div className="detail-sub">
                    <Badge tone={jobStatusTone(selectedJob.status)}>{selectedJob.status}</Badge>
                    {selectedJob.host_label && <Badge tone="muted">{selectedJob.host_label}</Badge>}
                    <span className="mono">{selectedJob.id}</span>
                    <span className="muted">target: {selectedJob.target}</span>
                  </div>
                </div>
                <Link to="/jobs" className="btn btn-secondary btn-small">
                  Active / list
                </Link>
              </div>
              <div className="kv-grid job-meta-grid">
                <div>
                  <span className="kv-label">Created</span>
                  <span>{formatTimestamp(selectedJob.created_at)}</span>
                </div>
                <div>
                  <span className="kv-label">Started</span>
                  <span>{formatTimestamp(selectedJob.started_at)}</span>
                </div>
                <div>
                  <span className="kv-label">Finished</span>
                  <span>{formatTimestamp(selectedJob.finished_at)}</span>
                </div>
                <div>
                  <span className="kv-label">Duration</span>
                  <span>{formatDuration(selectedJob.started_at, selectedJob.finished_at)}</span>
                </div>
              </div>
              {selectedJob.error && <div className="error-banner">{selectedJob.error}</div>}
              {selectedJob.result && (
                <div className="result-box">
                  <span className="kv-label">Result</span>
                  <pre className="log-output small-pre">{JSON.stringify(selectedJob.result, null, 2)}</pre>
                </div>
              )}
              <div className="panel-header">Output</div>
              <pre className="log-output">{selectedJob.output || '(no output yet)'}</pre>
            </>
          )}
          {selectedId && jobQuery.isError && (
            <div className="error-banner">Failed to load job: {(jobQuery.error as Error).message}</div>
          )}
        </section>
      </div>

      {confirmApplyAll && (
        <Modal
          title={`Apply ${eligible.length} ready update(s)?`}
          confirmLabel={`Queue ${eligible.length} update(s)`}
          busy={applyAll.isPending}
          onCancel={() => setConfirmApplyAll(false)}
          onConfirm={() => applyAll.mutate(eligible)}
        >
          <p>
            This will queue serialized update jobs for:{' '}
            <strong>{eligible.map((c) => c.name).join(', ')}</strong>. Each update pulls the new
            image, recreates the container, and waits for health checks.
          </p>
        </Modal>
      )}
    </div>
  );
}
