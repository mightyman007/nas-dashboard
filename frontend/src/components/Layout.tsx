import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, NavLink, Outlet } from 'react-router-dom';
import { api } from '../api/client';
import { formatRelativeTime } from '../format';
import { useToast } from './ToastContext';

export function Layout(): React.ReactElement {
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const overview = useQuery({
    queryKey: ['overview'],
    queryFn: api.overview,
    refetchInterval: (query) => (query.state.data?.checking ? 2000 : 10000),
  });
  const refresh = useMutation({
    mutationFn: api.refresh,
    onSuccess: () => {
      pushToast('Update check complete', 'ok');
      queryClient.invalidateQueries({ queryKey: ['overview'] });
    },
    onError: (err: Error) => pushToast(`Check failed: ${err.message}`, 'danger'),
  });

  const counts = overview.data?.counts;
  const checking = overview.data?.checking ?? false;

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark">◈</span>
          <div>
            <strong>NAS Dashboard</strong>
            <small>homelab containers</small>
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
            </>
          )}
          <div className="agent-line">
            <span className={`dot ${overview.isError ? 'dot-danger' : 'dot-ok'}`} />
            {overview.isError
              ? 'Agent unreachable'
              : `Agent v${overview.data?.agent.version ?? '…'}`}
          </div>
        </div>
      </aside>
      <div className="main-column">
        <header className="topbar">
          <div className="topbar-status">
            <span className={`dot ${overview.isError ? 'dot-danger' : checking ? 'dot-warn' : 'dot-ok'}`} />
            {overview.isError
              ? 'Disconnected'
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
            Cannot reach the NAS agent: {(overview.error as Error).message}
          </div>
        )}
        <main className="content">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
