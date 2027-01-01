import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, NavLink, Outlet } from 'react-router-dom';
import { api, getActiveHost, setActiveHost } from '../api/client';
import { formatRelativeTime } from '../format';
import { useToast } from './ToastContext';

export function Layout(): React.ReactElement {
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const [activeHost, setActiveHostState] = useState(getActiveHost());
  const overview = useQuery({
    queryKey: ['overview'],
    queryFn: api.overview,
    refetchInterval: (query) => (query.state.data?.checking ? 2000 : 10000),
  });
  const uiConfig = useQuery({
    queryKey: ['ui-config'],
    queryFn: api.uiConfig,
    staleTime: Infinity,
  });
  const refresh = useMutation({
    mutationFn: api.refresh,
    onSuccess: () => {
      pushToast('Update check complete', 'ok');
      queryClient.invalidateQueries({ queryKey: ['overview'] });
    },
    onError: (err: Error) => pushToast(`Check failed: ${err.message}`, 'danger'),
  });

  useEffect(() => {
    const agents = uiConfig.data?.agents ?? [];
    if (!agents.length) return;
    const ids = agents.map((a) => a.id);
    if (!activeHost || !ids.includes(activeHost)) {
      const fallback = uiConfig.data?.default_agent && ids.includes(uiConfig.data.default_agent)
        ? uiConfig.data.default_agent
        : ids[0];
      setActiveHost(fallback);
      setActiveHostState(fallback);
      queryClient.invalidateQueries();
    }
  }, [uiConfig.data, activeHost, queryClient]);

  const agents = uiConfig.data?.agents ?? [];
  const activeAgent = agents.find((a) => a.id === activeHost);
  const hostLabel = activeAgent?.label ?? activeHost ?? uiConfig.data?.default_agent ?? 'NAS';
  const isAllHost = activeHost === 'all';
  const showMedia = agents.some((a) => a.id === 'pc' || a.label.toLowerCase() === 'pc') ||
    activeHost === 'pc' || activeAgent?.label?.toLowerCase() === 'pc';
  const duplicateSummary = useQuery({
    queryKey: ['mediaDuplicateSummary'],
    queryFn: api.mediaDuplicatesSummary,
    enabled: showMedia,
    refetchInterval: 60000,
  });

  const changeHost = (hostId: string) => {
    setActiveHost(hostId);
    setActiveHostState(hostId);
    window.location.assign('/');
  };

  const counts = overview.data?.counts;
  const checking = overview.data?.checking ?? false;

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark">◈</span>
          <div>
            <strong>Homelab Dashboard</strong>
            <small>NAS + PC containers</small>
          </div>
        </div>
        <nav className="nav">
          <NavLink to="/" end className={({ isActive }) => (isActive ? 'nav-link active' : 'nav-link')}>
            <span>Overview</span>
            {counts && <span className="nav-count">{counts.total ?? 0}</span>}
          </NavLink>
          <NavLink to="/jobs" className={({ isActive }) => (isActive ? 'nav-link active' : 'nav-link')}>
            <span>Updates &amp; Jobs</span>
            {counts && (counts.active_jobs ?? 0) > 0 && (
              <span className="nav-count nav-count-hot">{counts.active_jobs}</span>
            )}
          </NavLink>
          {showMedia && (
            <NavLink to="/media" className={({ isActive }) => (isActive ? 'nav-link active' : 'nav-link')}>
              <span>Media</span>
              {duplicateSummary.data?.alert && (
                <span
                  className="nav-count nav-count-hot"
                  title={`${duplicateSummary.data.count} duplicate anime episode(s) to review`}
                >
                  {duplicateSummary.data.count}
                </span>
              )}
            </NavLink>
          )}
          {uiConfig.data?.osu_enabled !== false && (
            <NavLink to="/osu" className={({ isActive }) => (isActive ? 'nav-link active' : 'nav-link')}>
              <span>osu! Backups</span>
            </NavLink>
          )}
          <NavLink to="/skills" className={({ isActive }) => (isActive ? 'nav-link active' : 'nav-link')}>
            <span>Skills Sync</span>
          </NavLink>
          <NavLink to="/services" className={({ isActive }) => (isActive ? 'nav-link active' : 'nav-link')}>
            <span>Services</span>
          </NavLink>
          {uiConfig.data?.grafana_url && (
            <a
              href={uiConfig.data.grafana_url}
              target="_blank"
              rel="noopener noreferrer"
              className="nav-link"
            >
              <span>Grafana ↗</span>
            </a>
          )}
          <NavLink to="/settings" className={({ isActive }) => (isActive ? 'nav-link active' : 'nav-link')}>
            <span>Policies &amp; Settings</span>
          </NavLink>
        </nav>
        <div className="sidebar-footer">
          {counts && (
            <>
              <div className="side-stat">
                <span>Updates available</span>
                <strong>{counts.updates_available ?? 0}</strong>
              </div>
              <div className="side-stat">
                <span>Needs attention</span>
                <strong className={(counts.unhealthy ?? 0) > 0 ? 'text-danger' : ''}>
                  {counts.unhealthy ?? 0}
                </strong>
              </div>
              <Link to="/attention?filter=all" className="side-stat side-stat-link">
                <span>Inactive / created</span>
                <strong>{counts.inactive ?? 0}</strong>
              </Link>
              {showMedia && duplicateSummary.data?.alert && (
                <Link to="/media?tab=duplicates" className="side-stat side-stat-link">
                  <span>Duplicate episodes</span>
                  <strong className="text-danger">{duplicateSummary.data.count}</strong>
                </Link>
              )}
            </>
          )}
          <div className="agent-line">
            <span className={`dot ${overview.isError ? 'dot-danger' : 'dot-ok'}`} />
            {overview.isError
              ? `${hostLabel} unreachable`
              : isAllHost
                ? `All hosts · ${Math.max(agents.length - 1, 0)} agents`
                : `${hostLabel} agent v${overview.data?.agent.version ?? '…'}`}
          </div>
        </div>
      </aside>
      <div className="main-column">
        <header className="topbar">
          <div className="topbar-status">
            {agents.length > 0 && (
              <select
                className="host-select"
                aria-label="Host"
                value={activeHost || uiConfig.data?.default_agent || ''}
                onChange={(event) => changeHost(event.target.value)}
              >
                {agents.map((agent) => (
                  <option key={agent.id} value={agent.id}>{agent.label}</option>
                ))}
              </select>
            )}
            <span className={`dot ${overview.isError ? 'dot-danger' : checking ? 'dot-warn' : 'dot-ok'}`} />
            {overview.isError
              ? `Disconnected from ${hostLabel}`
              : checking
                ? 'Checking registry updates…'
                : `Last checked ${formatRelativeTime(overview.data?.last_check)}`}
          </div>
          <button
            type="button"
            className="btn btn-secondary btn-small"
            onClick={() => refresh.mutate()}
            disabled={refresh.isPending || checking}
          >
            {refresh.isPending || checking ? 'Checking…' : 'Check now'}
          </button>
        </header>
        {overview.isError && (
          <div className="error-banner global-error">
            Cannot reach the {hostLabel} agent: {(overview.error as Error).message}
          </div>
        )}
        <main className="content">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
