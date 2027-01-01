import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { api, getActiveHost } from '../api/client';
import type { ContainerSummary, HostResources } from '../api/types';
import { Badge } from '../components/Badge';
import { ServiceStatusStrip } from '../components/ServiceStatus';
import {
  containerDisplayVersion,
  containerStatusLabel,
  containerStatusTone,
  formatBytes,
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
        {container.host_label && <Badge tone="muted">{container.host_label}</Badge>}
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

function metricTone(percent: number): string {
  if (percent >= 90) return 'resource-danger';
  if (percent >= 75) return 'resource-warn';
  return 'resource-ok';
}

function ResourceBar({ percent }: { percent: number }): React.ReactElement {
  const clamped = Math.max(0, Math.min(100, percent));
  return (
    <div className="resource-bar">
      <div
        className={`resource-bar-fill ${metricTone(clamped)}`}
        style={{ width: `${clamped}%` }}
      />
    </div>
  );
}

function ResourceCard({ host }: { host: HostResources }): React.ReactElement {
  const cpu = host.cpu;
  const memory = host.memory;
  const gpus = host.gpus ?? [];
  return (
    <div className="panel resource-card">
      <div className="resource-card-header">
        <div>
          <strong>{host.label}</strong>
          {host.hostname && <span className="muted small"> · {host.hostname}</span>}
        </div>
        <span className={`dot ${host.reachable ? 'dot-ok' : 'dot-danger'}`} />
      </div>
      {!host.reachable ? (
        <p className="muted small">Agent unreachable{host.error ? `: ${host.error}` : ''}</p>
      ) : (
        <>
          <div className="resource-row">
            <div className="resource-row-top">
              <span className="resource-label">CPU</span>
              <span className="resource-value">{cpu ? `${cpu.percent.toFixed(1)}%` : '—'}</span>
            </div>
            <ResourceBar percent={cpu?.percent ?? 0} />
            <div className="resource-sub">
              {cpu ? `${cpu.cores} cores` : ''}
              {cpu?.load?.length ? ` · load ${cpu.load.join(' / ')}` : ''}
            </div>
          </div>

          <div className="resource-row">
            <div className="resource-row-top">
              <span className="resource-label">RAM</span>
              <span className="resource-value">{memory ? `${memory.percent.toFixed(1)}%` : '—'}</span>
            </div>
            <ResourceBar percent={memory?.percent ?? 0} />
            <div className="resource-sub">
              {memory
                ? `${formatBytes(memory.used_bytes)} / ${formatBytes(memory.total_bytes)}`
                : ''}
            </div>
          </div>

          <div className="resource-row">
            {gpus.length > 0 ? (
              gpus.map((gpu) => (
                <div key={gpu.index} className="resource-gpu">
                  <div className="resource-row">
                    <div className="resource-row-top">
                      <span className="resource-label">GPU{gpus.length > 1 ? ` ${gpu.index}` : ''}</span>
                      <span className="resource-value">
                        {gpu.utilization_percent != null
                          ? `${gpu.utilization_percent.toFixed(1)}%`
                          : '—'}
                      </span>
                    </div>
                    <ResourceBar percent={gpu.utilization_percent ?? 0} />
                    <div className="resource-sub">
                      <span>{gpu.name}</span>
                      {gpu.temperature_c != null && <span> · {gpu.temperature_c.toFixed(0)}°C</span>}
                      {gpu.power_w != null && <span> · {gpu.power_w.toFixed(0)}W</span>}
                    </div>
                  </div>
                  {gpu.memory_used_bytes != null && gpu.memory_total_bytes != null && (
                    <div className="resource-row">
                      <div className="resource-row-top">
                        <span className="resource-label">VRAM{gpus.length > 1 ? ` ${gpu.index}` : ''}</span>
                        <span className="resource-value">
                          {gpu.memory_percent != null
                            ? `${gpu.memory_percent.toFixed(1)}%`
                            : '—'}
                        </span>
                      </div>
                      <ResourceBar percent={gpu.memory_percent ?? 0} />
                      <div className="resource-sub">
                        {formatBytes(gpu.memory_used_bytes)} / {formatBytes(gpu.memory_total_bytes)} used
                      </div>
                    </div>
                  )}
                </div>
              ))
            ) : (
              <>
                <div className="resource-row-top">
                  <span className="resource-label">GPU</span>
                  <span className="resource-value muted">N/A</span>
                </div>
                <div className="resource-sub">
                  {host.gpu_error || 'No GPU metrics available on this host'}
                </div>
              </>
            )}
          </div>

          {host.processes && host.processes.length > 0 && (
            <div className="resource-consumers">
              <div className="resource-label">Host processes</div>
              <ul className="resource-consumer-list">
                {host.processes.map((proc) => (
                  <li key={proc.id} className="resource-consumer-item">
                    <div className="resource-consumer-body">
                      <div className="resource-consumer-name">
                        {proc.name}{' '}
                        <Badge tone={proc.running ? 'ok' : 'muted'}>
                          {proc.running ? 'running' : 'stopped'}
                        </Badge>
                      </div>
                      {proc.detail && <div className="resource-sub">{proc.detail}</div>}
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          )}

          <div className="resource-consumers">
            <div className="resource-label">Top 3 consumers</div>
            {host.top_consumers && host.top_consumers.length > 0 ? (
              <ol className="resource-consumer-list">
                {host.top_consumers.map((consumer, index) => {
                  const consumerId =
                    getActiveHost() === 'all' ? `${host.id}:${consumer.id}` : consumer.id;
                  return (
                    <li key={consumer.id || consumer.name} className="resource-consumer-item">
                      <span className="resource-consumer-rank">{index + 1}</span>
                      <div className="resource-consumer-body">
                        <Link to={`/containers/${encodeURIComponent(consumerId)}`} className="resource-consumer-name">
                          {consumer.name}
                        </Link>
                        <div className="resource-sub">
                          CPU {consumer.cpu_percent.toFixed(1)}% · RAM{' '}
                          {formatBytes(consumer.memory_bytes)} ({consumer.memory_percent.toFixed(1)}%)
                        </div>
                      </div>
                    </li>
                  );
                })}
              </ol>
            ) : (
              <div className="resource-sub">
                {host.top_consumers ? 'No container stats available' : 'Consumer stats unavailable'}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}

function ResourceSection(): React.ReactElement | null {
  const resources = useQuery({
    queryKey: ['resources'],
    queryFn: api.resources,
    refetchInterval: 2000,
  });
  if (resources.isError) {
    return (
      <div className="error-banner">
        Failed to load host resources: {(resources.error as Error).message}
      </div>
    );
  }
  if (!resources.data) {
    return null;
  }
  return (
    <section className="resource-section">
      <div className="resource-section-header">
        <h2>Host resources</h2>
        <span className="muted small">live · refreshes every 2s</span>
      </div>
      <div className="resource-grid">
        {resources.data.hosts.map((host) => (
          <ResourceCard key={host.id} host={host} />
        ))}
      </div>
    </section>
  );
}

export function OverviewPage(): React.ReactElement {
  const duplicateSummary = useQuery({
    queryKey: ['mediaDuplicateSummary'],
    queryFn: api.mediaDuplicatesSummary,
    refetchInterval: 60000,
  });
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
          <p className="muted">All Docker containers across monitored hosts, grouped by compose stack.</p>
        </div>
      </div>

      <ResourceSection />

      <ServiceStatusStrip />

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
            {duplicateSummary.data?.alert && (
              <MetricCard
                label="Duplicate anime episodes"
                value={duplicateSummary.data.count}
                detail={`${formatBytes(duplicateSummary.data.total_bytes)} · review & remove`}
                tone="danger"
                to="/media?tab=duplicates"
              />
            )}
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
          {duplicateSummary.data?.alert && (
            <div className="info-banner">
              {duplicateSummary.data.count} duplicate anime episode(s) ({formatBytes(duplicateSummary.data.total_bytes)})
              are ready for review. Nothing is deleted automatically.{' '}
              <Link to="/media?tab=duplicates">Review &amp; remove duplicates →</Link>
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
