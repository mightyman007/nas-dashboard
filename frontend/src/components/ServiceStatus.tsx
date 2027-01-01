import { useQuery } from '@tanstack/react-query';
import { api } from '../api/client';
import type { ServiceLink, ServiceStatusEntry, ServiceStatusKind } from '../api/types';

export function useServiceStatus() {
  return useQuery({
    queryKey: ['service-status'],
    queryFn: api.serviceStatus,
    refetchInterval: 60000,
    staleTime: 30000,
  });
}

export function statusTone(status?: ServiceStatusKind): 'ok' | 'warn' | 'danger' {
  if (status === 'up') return 'ok';
  if (status === 'down') return 'danger';
  return 'warn';
}

export function ServiceDot({ status }: { status?: ServiceStatusKind }): React.ReactElement {
  const tone = statusTone(status);
  const label = status ?? 'unknown';
  return <span className={`dot dot-${tone}`} title={label} aria-label={`${label}`} />;
}

export function serviceUrl(service: ServiceLink): string {
  return service.local || service.remote || '#';
}

export function ServiceStatusStrip(): React.ReactElement {
  const uiConfig = useQuery({ queryKey: ['ui-config'], queryFn: api.uiConfig, staleTime: Infinity });
  const status = useServiceStatus();
  const services = uiConfig.data?.services ?? [];
  const statusMap = new Map<string, ServiceStatusEntry>();
  for (const entry of status.data?.services ?? []) {
    statusMap.set(entry.name, entry);
  }
  return (
    <section className="panel service-strip-panel">
      <div className="panel-header service-strip-head">
        <span>Services</span>
        <span className="muted small">
          {status.isFetching ? 'checking…' : `checked ${status.data?.checked_at ?? ''}`}
        </span>
      </div>
      {services.length > 0 ? (
        <div className="service-strip">
          {services.map((service) => (
            <a
              key={`${service.group}-${service.name}`}
              className="service-strip-item"
              href={serviceUrl(service)}
              target="_blank"
              rel="noopener noreferrer"
              title={service.description ?? service.name}
            >
              <ServiceDot status={statusMap.get(service.name)?.status} />
              <span>{service.name}</span>
            </a>
          ))}
        </div>
      ) : (
        <span className="muted small">No services configured.</span>
      )}
    </section>
  );
}
