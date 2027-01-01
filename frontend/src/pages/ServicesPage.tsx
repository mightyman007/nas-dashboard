import { useQuery } from '@tanstack/react-query';
import { useMemo, useState } from 'react';
import { api } from '../api/client';
import type { ServiceLink, ServiceStatusKind } from '../api/types';
import { Badge } from '../components/Badge';
import { ServiceDot, useServiceStatus } from '../components/ServiceStatus';

function ServiceCard({ service, status }: { service: ServiceLink; status?: ServiceStatusKind }): React.ReactElement {
  return (
    <article className="media-card">
      <div className="media-card-head">
        <div className="service-card-title">
          <ServiceDot status={status} />
          <div>
            <strong>{service.name}</strong>
            {service.description && <div className="muted">{service.description}</div>}
          </div>
        </div>
        <div className="media-badges">
          {service.host && <Badge tone="muted">{service.host}</Badge>}
          {service.group && <Badge tone="info">{service.group}</Badge>}
          {!service.remote && <Badge tone="warn">LAN only</Badge>}
        </div>
      </div>
      <div className="media-links">
        {service.local && (
          <a className="btn btn-secondary btn-small" href={service.local} target="_blank" rel="noopener noreferrer">
            Local ↗
          </a>
        )}
        {service.remote ? (
          <a className="btn btn-primary btn-small" href={service.remote} target="_blank" rel="noopener noreferrer">
            Remote (Tailscale) ↗
          </a>
        ) : (
          <span className="muted">No remote URL configured</span>
        )}
      </div>
      <div className="muted" style={{ fontSize: 11 }}>
        {service.local && <span>Local: {service.local}</span>}
        {service.remote && <span> · Remote: {service.remote}</span>}
      </div>
    </article>
  );
}

export function ServicesPage(): React.ReactElement {
  const [query, setQuery] = useState('');
  const [group, setGroup] = useState('all');
  const uiConfig = useQuery({
    queryKey: ['ui-config'],
    queryFn: api.uiConfig,
    staleTime: Infinity,
  });
  const serviceStatus = useServiceStatus();
  const statusMap = useMemo(() => {
    const map = new Map<string, ServiceStatusKind>();
    for (const entry of serviceStatus.data?.services ?? []) {
      map.set(entry.name, entry.status);
    }
    return map;
  }, [serviceStatus.data]);

  const services = uiConfig.data?.services ?? [];
  const groups = useMemo(
    () => ['all', ...Array.from(new Set(services.map((s) => s.group || 'Other')))],
    [services]
  );
  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return services.filter((s) => {
      if (group !== 'all' && (s.group || 'Other') !== group) return false;
      if (!q) return true;
      return [s.name, s.description ?? '', s.host ?? '', s.local, s.remote]
        .join(' ')
        .toLowerCase()
        .includes(q);
    });
  }, [services, query, group]);

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Services</h1>
          <p className="muted">Quick links to local (LAN) and remote (Tailscale) service UIs.</p>
        </div>
      </div>

      <section className="panel media-summary">
        <input
          type="search"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Filter services…"
          aria-label="Filter services"
        />
        <div className="media-links">
          {groups.map((g) => (
            <button
              key={g}
              type="button"
              className={`media-tab ${group === g ? 'active' : ''}`}
              onClick={() => setGroup(g)}
            >
              {g === 'all' ? `All (${services.length})` : g}
            </button>
          ))}
        </div>
        <button
          type="button"
          className="btn btn-secondary btn-small"
          onClick={() => serviceStatus.refetch()}
          disabled={serviceStatus.isFetching}
        >
          {serviceStatus.isFetching ? 'Checking…' : 'Refresh status'}
        </button>
      </section>

      {uiConfig.isError && (
        <div className="error-banner">Failed to load service links: {(uiConfig.error as Error).message}</div>
      )}
      {!uiConfig.isLoading && services.length === 0 && (
        <section className="panel empty-panel">
          No service links configured. Add [[services]] entries to config.toml.
        </section>
      )}
      {filtered.length > 0 && (
        <section className="services-grid">
          {filtered.map((service) => (
            <ServiceCard
              key={`${service.group}-${service.name}`}
              service={service}
              status={statusMap.get(service.name)}
            />
          ))}
        </section>
      )}
    </div>
  );
}
