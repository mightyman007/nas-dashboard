import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import { api, getActiveHost } from '../api/client';
import type { PolicyMode } from '../api/types';
import { Badge } from '../components/Badge';
import { Modal } from '../components/Modal';
import { PolicySelect } from '../components/PolicySelect';
import { useToast } from '../components/ToastContext';
import {
  containerDisplayVersion,
  containerStatusLabel,
  containerStatusTone,
  updateBadgeLabel,
  updateBadgeTone,
} from '../format';
import { ContainerRow } from './OverviewPage';

export function StackPage(): React.ReactElement {
  const { project = '' } = useParams();
  const isAllHost = getActiveHost() === 'all';
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const [confirmUpdate, setConfirmUpdate] = useState(false);

  const overview = useQuery({
    queryKey: ['overview'],
    queryFn: api.overview,
    refetchInterval: 8000,
  });
  const policies = useQuery({ queryKey: ['policies'], queryFn: api.policies });
  const stack = overview.data?.stacks.find((s) => s.name === project);
  const containers = overview.data?.containers.filter((c) => c.project === project) ?? [];
  const stackOverride = policies.data?.overrides.find(
    (o) => o.scope === 'stack' && o.key === project,
  );

  const updateStack = useMutation({
    mutationFn: () => api.updateStack(project),
    onSuccess: (res) => {
      const count = res.jobs.filter((j) => j.job_id).length;
      pushToast(`Queued ${count} update job(s) for ${project}`, 'ok');
      setConfirmUpdate(false);
      queryClient.invalidateQueries({ queryKey: ['overview'] });
      queryClient.invalidateQueries({ queryKey: ['jobs'] });
    },
    onError: (err: Error) => pushToast(`Update failed to start: ${err.message}`, 'danger'),
  });

  const setPolicy = useMutation({
    mutationFn: (update: { scope: 'container' | 'stack'; key: string; mode: PolicyMode | null }) =>
      api.setPolicies([update]),
    onSuccess: () => {
      pushToast('Policy updated', 'ok');
      queryClient.invalidateQueries({ queryKey: ['overview'] });
      queryClient.invalidateQueries({ queryKey: ['policies'] });
    },
    onError: (err: Error) => pushToast(`Policy update failed: ${err.message}`, 'danger'),
  });

  const eligibleCount = containers.filter(
    (c) =>
      (c.policy.mode === 'auto' || c.policy.mode === 'notify') &&
      c.update.available &&
      c.update.auto_ready,
  ).length;

  return (
    <div className="page">
      <div className="breadcrumb">
        <Link to="/">← Overview</Link>
      </div>
      <div className="page-header">
        <div>
          <h1>{project}</h1>
          <p className="muted">
            {containers.length} containers · {containers.filter((c) => c.running).length} running
          </p>
        </div>
        <div className="page-actions">
          {!isAllHost && (
            <>
              <label className="field-inline">
                Stack policy
                <PolicySelect
                  value={stackOverride?.mode ?? ''}
                  defaultMode="auto"
                  disabled={setPolicy.isPending}
                  onChange={(mode) => setPolicy.mutate({ scope: 'stack', key: project, mode })}
                />
              </label>
              <button
                type="button"
                className="btn btn-primary"
                disabled={eligibleCount === 0 || updateStack.isPending}
                onClick={() => setConfirmUpdate(true)}
              >
                Update eligible ({eligibleCount})
              </button>
            </>
          )}
        </div>
      </div>

      {overview.isLoading && <div className="panel empty-panel">Loading stack…</div>}
      {!overview.isLoading && !stack && (
        <div className="panel empty-panel">Stack not found: {project}</div>
      )}

      {stack && (
        <>
          <section className="metric-grid compact">
            <div className="metric-card">
              <div className="metric-label">Updates available</div>
              <div className="metric-value">{stack.updates_available}</div>
            </div>
            <div className="metric-card">
              <div className="metric-label">Auto-ready</div>
              <div className="metric-value">{stack.auto_ready}</div>
            </div>
            <div className="metric-card">
              <div className="metric-label">Pinned</div>
              <div className="metric-value">{stack.pinned}</div>
            </div>
            <div className="metric-card">
              <div className="metric-label">Managed / ignored</div>
              <div className="metric-value">{stack.ignored}</div>
            </div>
          </section>

          <section className="panel">
            <div className="stack-container-table">
              {containers.map((c) => (
                <div key={c.id} className="stack-container-item">
                  <ContainerRow container={c} />
                  <div className="stack-row-policy">
                    {!isAllHost && (
                      <PolicySelect
                        value={
                          policies.data?.overrides.find(
                            (o) => o.scope === 'container' && o.key === c.name,
                          )?.mode ?? ''
                        }
                        defaultMode={c.policy.default_mode}
                        disabled={setPolicy.isPending}
                        onChange={(mode) =>
                          setPolicy.mutate({ scope: 'container', key: c.name, mode })
                        }
                      />
                    )}
                  </div>
                </div>
              ))}
            </div>
          </section>
        </>
      )}

      {confirmUpdate && (
        <Modal
          title={`Update ${project}?`}
          confirmLabel={`Update ${eligibleCount} container(s)`}
          busy={updateStack.isPending}
          onConfirm={() => updateStack.mutate()}
          onCancel={() => setConfirmUpdate(false)}
        >
          <p>
            This will queue serialized update jobs for the auto-ready containers in{' '}
            <strong>{project}</strong>. Each update takes a pre-update snapshot where supported and waits
            for health checks.
          </p>
        </Modal>
      )}
    </div>
  );
}

export function StackContainerBadges({
  container,
}: {
  container: Parameters<typeof ContainerRow>[0]['container'];
}): React.ReactElement {
  return (
    <span className="container-badges">
      <Badge tone={containerStatusTone(container)}>{containerStatusLabel(container)}</Badge>
      <Badge tone={updateBadgeTone(container.update)}>{updateBadgeLabel(container.update)}</Badge>
      <span className="mono">{containerDisplayVersion(container)}</span>
    </span>
  );
}
