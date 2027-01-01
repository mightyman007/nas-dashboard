import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useSearchParams } from 'react-router-dom';
import { api } from '../api/client';
import type { ContainerSummary } from '../api/types';
import { Badge } from '../components/Badge';
import { Modal } from '../components/Modal';
import { useToast } from '../components/ToastContext';
import {
  containerStatusLabel,
  containerStatusTone,
  containerDisplayVersion,
  policyLabel,
} from '../format';

type Filter = 'attention' | 'inactive' | 'all';

function parseFilter(value: string | null): Filter {
  if (value === 'inactive' || value === 'all') {
    return value;
  }
  return 'attention';
}

export function AttentionPage(): React.ReactElement {
  const [params, setParams] = useSearchParams();
  const filter = parseFilter(params.get('filter'));
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const [confirmStart, setConfirmStart] = useState<ContainerSummary | null>(null);

  const overview = useQuery({
    queryKey: ['overview'],
    queryFn: api.overview,
    refetchInterval: 8000,
  });

  const actionMutation = useMutation({
    mutationFn: ({ id, action }: { id: string; action: 'start' | 'restart' | 'stop' }) =>
      api.action(id, action),
    onSuccess: (_res, vars) => {
      pushToast(`${vars.action} requested`, 'ok');
      setConfirmStart(null);
      queryClient.invalidateQueries({ queryKey: ['overview'] });
    },
    onError: (err: Error) => pushToast(`Action failed: ${err.message}`, 'danger'),
  });

  const containers = overview.data?.containers ?? [];
  const attention = containers.filter((c) => c.attention);
  const inactive = containers.filter((c) => c.inactive);
  const shown =
    filter === 'attention' ? attention : filter === 'inactive' ? inactive : [...attention, ...inactive];

  function setFilter(next: Filter): void {
    setParams({ filter: next });
  }

  return (
    <div className="page">
      <div className="breadcrumb">
        <Link to="/">← Overview</Link>
      </div>
      <div className="page-header">
        <div>
          <h1>Needs attention</h1>
          <p className="muted">
            What is going on with non-running containers and how to fix real problems.
          </p>
        </div>
      </div>

      {overview.isError && (
        <div className="error-banner">
          Failed to load container status: {(overview.error as Error).message}
        </div>
      )}
      {overview.isLoading && <div className="panel empty-panel">Loading container status…</div>}

      {overview.data && (
        <>
          <div className="tabs attention-tabs" role="tablist">
            <button
              type="button"
              role="tab"
              aria-selected={filter === 'attention'}
              className={filter === 'attention' ? 'tab active' : 'tab'}
              onClick={() => setFilter('attention')}
            >
              Needs attention ({attention.length})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={filter === 'inactive'}
              className={filter === 'inactive' ? 'tab active' : 'tab'}
              onClick={() => setFilter('inactive')}
            >
              Inactive / created ({inactive.length})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={filter === 'all'}
              className={filter === 'all' ? 'tab active' : 'tab'}
              onClick={() => setFilter('all')}
            >
              All non-running ({attention.length + inactive.length})
            </button>
          </div>

          {filter === 'attention' && attention.length === 0 && (
            <div className="panel empty-panel">
              <strong>No containers need attention.</strong>
              <p>
                {inactive.length > 0
                  ? `${inactive.length} inactive container(s) are intentionally stopped/created (one-shots or managed helpers).`
                  : 'All containers are running normally.'}
              </p>
              {inactive.length > 0 && (
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => setFilter('inactive')}
                >
                  Explain the {inactive.length} inactive container(s)
                </button>
              )}
            </div>
          )}
          {filter === 'inactive' && inactive.length === 0 && (
            <div className="panel empty-panel">No inactive/created containers.</div>
          )}
          {filter === 'all' && shown.length === 0 && (
            <div className="panel empty-panel">All containers are running normally.</div>
          )}

          <div className="attention-list">
            {shown.map((c) => {
              const issue = c.issue;
              return (
                <section key={c.id} className={`panel issue-card issue-${issue?.severity ?? 'info'}`}>
                  <div className="issue-header">
                    <div>
                      <Link to={`/containers/${c.id}`} className="issue-title">
                        {c.name}
                      </Link>
                      <div className="issue-sub">
                        {c.host_label && <span>{c.host_label}</span>}
                        <span>{c.project}</span>
                        <span className="mono">{containerDisplayVersion(c)}</span>
                        <span>{policyLabel(c.policy.mode)} policy</span>
                      </div>
                    </div>
                    <div className="container-badges">
                      <Badge tone={containerStatusTone(c)}>{containerStatusLabel(c)}</Badge>
                    </div>
                  </div>
                  <div className="issue-body">
                    <h3>{issue?.summary ?? c.state}</h3>
                    <p>{issue?.detail ?? 'No diagnostic detail available.'}</p>
                    {c.policy.note && <p className="muted small">Policy note: {c.policy.note}</p>}
                  </div>
                  <div className="issue-actions">
                    {(issue?.suggested_actions ?? []).includes('view_logs') && (
                      <Link to={`/containers/${c.id}?tab=logs`} className="btn btn-secondary btn-small">
                        View logs
                      </Link>
                    )}
                    {(issue?.suggested_actions ?? []).includes('diagnostics') && (
                      <Link
                        to={`/containers/${c.id}?tab=diagnostics`}
                        className="btn btn-secondary btn-small"
                      >
                        Open diagnostics
                      </Link>
                    )}
                    {(issue?.suggested_actions ?? []).includes('restart') && (
                      <button
                        type="button"
                        className="btn btn-secondary btn-small"
                        disabled={actionMutation.isPending}
                        onClick={() => actionMutation.mutate({ id: c.id, action: 'restart' })}
                      >
                        Restart container
                      </button>
                    )}
                    {(issue?.suggested_actions ?? []).includes('start') && (
                      <button
                        type="button"
                        className="btn btn-secondary btn-small"
                        disabled={actionMutation.isPending}
                        onClick={() => setConfirmStart(c)}
                      >
                        Start container
                      </button>
                    )}
                    <Link to={`/containers/${c.id}`} className="btn btn-secondary btn-small">
                      Open container
                    </Link>
                  </div>
                </section>
              );
            })}
          </div>
        </>
      )}

      {confirmStart && (
        <Modal
          title={`Start ${confirmStart.name}?`}
          confirmLabel="Start container"
          busy={actionMutation.isPending}
          onCancel={() => setConfirmStart(null)}
          onConfirm={() => actionMutation.mutate({ id: confirmStart.id, action: 'start' })}
        >
          <p>
            {confirmStart.name} is currently inactive ({confirmStart.state}). Starting it will run it
            now; one-shot containers may exit again after completing their task.
          </p>
        </Modal>
      )}
    </div>
  );
}
