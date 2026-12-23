import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { api } from '../api/client';
import type { ContainerSummary } from '../api/types';
import { Badge } from '../components/Badge';
import {
  containerDisplayVersion,
  containerStatusLabel,
  containerStatusTone,
  policyLabel,
  shortDigest,
  updateBadgeLabel,
  updateBadgeTone,
} from '../format';

interface ContainerRowProps {
  container: ContainerSummary;
}

export function ContainerRow({ container }: ContainerRowProps): React.ReactElement {
  const update = container.update;
  return (
    <Link to={`/containers/${container.id}`} className="container-row">
      <div className="container-main">
        <div className="container-name">{container.name}</div>
        <div className="container-meta">
          <span className="mono">{containerDisplayVersion(container)}</span>
          <span className="muted">{container.image}</span>
        </div>
      </div>
      <div className="container-badges">
        <Badge tone={containerStatusTone(container)}>{containerStatusLabel(container)}</Badge>
        <Badge tone={updateBadgeTone(update)}>{updateBadgeLabel(update)}</Badge>
        <Badge tone="muted">{policyLabel(container.policy.mode)}</Badge>
      </div>
      {update.available && (
        <div className="container-update-note">
          {update.current_version ?? shortDigest(update.local_digest)} →{' '}
          {update.latest_version ?? shortDigest(update.remote_digest)}
          {update.note ? ` · ${update.note}` : ''}
        </div>
      )}
      {container.issue && (container.issue.attention || container.issue.inactive) && container.issue.detail && (
        <div className="container-update-note">{container.issue.detail}</div>
      )}
    </Link>
  );
}

export function OverviewPage(): React.ReactElement {
  const overview = useQuery({
    queryKey: ['overview'],
    queryFn: api.overview,
    refetchInterval: (query) => (query.state.data?.checking ? 2000 : 10000),
  });

  const data = overview.data;

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Overview</h1>
          <p className="muted">All Docker containers on jpeezy-nas, grouped by compose stack.</p>
        </div>
      </div>

      {overview.isLoading && <div className="panel empty-panel">Loading dashboard data…</div>}
      {overview.isError && (
        <div className="panel empty-panel error-text">
          Failed to load overview: {(overview.error as Error).message}
        </div>
      )}

      {data && (
        <>
          <section className="metric-grid">
            <MetricCard label="Containers" value={data.counts.total ?? 0} detail={`${data.counts.running ?? 0} running`} />
            <MetricCard
              label="Updates available"
              value={data.counts.updates_available ?? 0}
              detail={`${data.counts.auto_ready ?? 0} auto-ready`}
              tone={(data.counts.updates_available ?? 0) > 0 ? 'info' : 'muted'}
              to="/jobs"
            />
            <MetricCard
              label="Needs attention"
              value={data.counts.unhealthy ?? 0}
              detail={`${data.counts.inactive ?? 0} inactive / created`}
              tone={(data.counts.unhealthy ?? 0) > 0 ? 'danger' : 'ok'}
              to="/attention?filter=attention"
            />
            <MetricCard
              label="Inactive / created"
              value={data.counts.inactive ?? 0}
              detail="one-shot / stopped cleanly"
              tone="muted"
              to="/attention?filter=inactive"
            />
            <MetricCard
              label="Pinned / managed"
              value={`${data.counts.pinned ?? 0} / ${data.counts.ignored ?? 0}`}
              detail="manual or grouped"
            />
            <MetricCard
              label="Active jobs"
              value={data.counts.active_jobs ?? 0}
              detail="serialized updates"
              tone={(data.counts.active_jobs ?? 0) > 0 ? 'warn' : 'muted'}
              to="/jobs"
            />
          </section>

          {data.last_error && <div className="error-banner">Last check error: {data.last_error}</div>}
          {(data.counts.unhealthy ?? 0) > 0 && (
            <div className="error-banner">
              {(data.counts.unhealthy ?? 0)} container(s) need attention.{' '}
              <Link to="/attention?filter=attention">See what&apos;s wrong and how to fix it →</Link>
            </div>
          )}
          {(data.counts.inactive ?? 0) > 0 && (
            <div className="info-banner">
              {(data.counts.inactive ?? 0)} inactive / created container(s) are not errors —{' '}
              <Link to="/attention?filter=inactive">view explanation</Link>
            </div>
          )}
          {data.active_jobs.length > 0 && (
            <div className="info-banner">
              {data.active_jobs.length} update job(s) in progress.{' '}
              <Link to="/jobs">Open Jobs</Link>
            </div>
          )}

          <div className="stack-list">
            {data.stacks.map((stack) => {
              const containers = data.containers.filter((c) => c.project === stack.name);
              return (
                <section key={stack.name} className="panel stack-card">
                  <div className="stack-header">
                    <div>
                      <Link to={`/stacks/${encodeURIComponent(stack.name)}`} className="stack-title">
                        {stack.name}
                      </Link>
                      <div className="stack-sub">
                        {stack.containers} containers · {stack.running} running
                        {stack.unhealthy > 0 ? ` · ${stack.unhealthy} unhealthy` : ''}
                        {stack.updates_available > 0 ? ` · ${stack.updates_available} updates` : ''}
                      </div>
                    </div>
                    <div className="stack-header-right">
                      {stack.updates_available > 0 && (
                        <Badge tone="info">{stack.updates_available} update(s)</Badge>
                      )}
                      <Link to={`/stacks/${encodeURIComponent(stack.name)}`} className="btn btn-secondary btn-small">
                        Stack details
                      </Link>
                    </div>
                  </div>
                  <div className="container-list">
                    {containers.map((c) => (
                      <ContainerRow key={c.id} container={c} />
                    ))}
                  </div>
                </section>
              );
            })}
          </div>
        </>
      )}
    </div>
  );
}

function MetricCard({
  label,
  value,
  detail,
  tone = 'muted',
  to,
}: {
  label: string;
  value: number | string;
  detail: string;
  tone?: 'muted' | 'info' | 'danger' | 'ok' | 'warn';
  to?: string;
}): React.ReactElement {
  const body = (
    <>
      <div className="metric-label">{label}</div>
      <div className="metric-value">{value}</div>
      <div className="metric-detail">{detail}</div>
    </>
  );
  if (to) {
    return (
      <Link to={to} className={`metric-card metric-${tone} metric-card-link`}>
        {body}
      </Link>
    );
  }
  return <div className={`metric-card metric-${tone}`}>{body}</div>;
}
