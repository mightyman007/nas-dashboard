import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, getActiveHost } from '../api/client';
import type { PolicyMode, Settings } from '../api/types';
import { PolicySelect } from '../components/PolicySelect';
import { useToast } from '../components/ToastContext';
import { policyLabel } from '../format';

function SettingsForm({
  initial,
  onSave,
  busy,
}: {
  initial: Settings;
  onSave: (settings: Settings) => void;
  busy: boolean;
}): React.ReactElement {
  const [autoEnabled, setAutoEnabled] = useState(initial.auto_enabled);
  const [windowStart, setWindowStart] = useState(initial.window_start);
  const [windowEnd, setWindowEnd] = useState(initial.window_end);
  const [soakDays, setSoakDays] = useState(initial.major_soak_days);

  return (
    <form
      className="settings-form"
      onSubmit={(e) => {
        e.preventDefault();
        onSave({
          auto_enabled: autoEnabled,
          window_start: windowStart,
          window_end: windowEnd,
          major_soak_days: soakDays,
        });
      }}
    >
      <label className="checkbox-label big">
        <input
          type="checkbox"
          checked={autoEnabled}
          onChange={(e) => setAutoEnabled(e.target.checked)}
        />
        Enable automatic updates (nightly maintenance window)
      </label>
      <div className="form-row">
        <label>
          Window start
          <input
            className="input"
            type="time"
            value={windowStart}
            onChange={(e) => setWindowStart(e.target.value)}
          />
        </label>
        <label>
          Window end
          <input
            className="input"
            type="time"
            value={windowEnd}
            onChange={(e) => setWindowEnd(e.target.value)}
          />
        </label>
        <label>
          Major soak days
          <input
            className="input"
            type="number"
            min={0}
            max={365}
            value={soakDays}
            onChange={(e) => setSoakDays(Number(e.target.value))}
          />
        </label>
        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy ? 'Saving…' : 'Save settings'}
        </button>
      </div>
      <p className="muted small">
        Automatic updates only run inside this local-time window. A new major version is soaked until a
        follow-up patch exists or the soak period passes.
      </p>
    </form>
  );
}

export function SettingsPage(): React.ReactElement {
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const isAllHost = getActiveHost() === 'all';
  const overview = useQuery({
    queryKey: ['overview'],
    queryFn: api.overview,
    enabled: !isAllHost,
    refetchInterval: 10000,
  });
  const policies = useQuery({ queryKey: ['policies'], queryFn: api.policies, enabled: !isAllHost });

  const saveSettings = useMutation({
    mutationFn: (settings: Settings) => api.saveSettings(settings),
    onSuccess: () => {
      pushToast('Settings saved', 'ok');
      queryClient.invalidateQueries({ queryKey: ['overview'] });
    },
    onError: (err: Error) => pushToast(`Save failed: ${err.message}`, 'danger'),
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

  const overrides = policies.data?.overrides ?? [];
  const settings = overview.data?.settings;

  if (isAllHost) {
    return (
      <div className="page">
        <div className="page-header">
          <div>
            <h1>Policies &amp; Settings</h1>
            <p className="muted">Automatic update schedule and per-stack / per-container policies.</p>
          </div>
        </div>
        <div className="panel empty-panel">
          Select <strong>NAS</strong> or <strong>PC</strong> in the Host menu to manage policies and settings.
        </div>
      </div>
    );
  }

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Policies &amp; Settings</h1>
          <p className="muted">Automatic update schedule and per-stack / per-container policies.</p>
        </div>
      </div>

      <section className="panel">
        <div className="panel-header">Automatic update settings</div>
        {settings ? (
          <SettingsForm
            key={JSON.stringify(settings)}
            initial={settings}
            busy={saveSettings.isPending}
            onSave={(next) => saveSettings.mutate(next)}
          />
        ) : (
          <p className="muted">Loading settings…</p>
        )}
      </section>

      <section className="panel">
        <div className="panel-header">Stack policies</div>
        <p className="muted small">
          A stack policy applies to every container in that stack unless a container override exists.
          Defaults are derived from image tags and managed workflows.
        </p>
        <table className="data-table">
          <thead>
            <tr>
              <th>Stack</th>
              <th>Containers</th>
              <th>Override</th>
            </tr>
          </thead>
          <tbody>
            {(overview.data?.stacks ?? []).map((stack) => (
              <tr key={stack.name}>
                <td>
                  <strong>{stack.name}</strong>
                </td>
                <td>{stack.containers}</td>
                <td>
                  <PolicySelect
                    value={
                      overrides.find((o) => o.scope === 'stack' && o.key === stack.name)?.mode ?? ''
                    }
                    defaultMode="auto"
                    disabled={setPolicy.isPending}
                    onChange={(mode) => setPolicy.mutate({ scope: 'stack', key: stack.name, mode })}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="panel">
        <div className="panel-header">Container policies</div>
        <table className="data-table">
          <thead>
            <tr>
              <th>Container</th>
              <th>Stack</th>
              <th>Default</th>
              <th>Workflow</th>
              <th>Override</th>
              <th>Note</th>
            </tr>
          </thead>
          <tbody>
            {(overview.data?.containers ?? []).map((c) => (
              <tr key={c.id}>
                <td>
                  <strong>{c.name}</strong>
                </td>
                <td>{c.project}</td>
                <td>
                  {policyLabel(c.policy.default_mode)}
                  {c.policy.source !== 'default' && (
                    <span className="muted small"> (effective: {policyLabel(c.policy.mode)})</span>
                  )}
                </td>
                <td>{c.policy.workflow}</td>
                <td>
                  <PolicySelect
                    value={
                      overrides.find((o) => o.scope === 'container' && o.key === c.name)?.mode ?? ''
                    }
                    defaultMode={c.policy.default_mode}
                    disabled={setPolicy.isPending}
                    onChange={(mode) => setPolicy.mutate({ scope: 'container', key: c.name, mode })}
                  />
                </td>
                <td className="muted small">{c.policy.note}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </div>
  );
}
