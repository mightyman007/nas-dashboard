import type { ContainerSummary, Job, PolicyMode, UpdateInfo } from './api/types';

export function shortDigest(digest: string | null | undefined): string {
  if (!digest) {
    return '—';
  }
  const clean = digest.replace(/^sha256:/, '');
  return clean.slice(0, 12);
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) {
    return '—';
  }
  if (bytes < 1024) {
    return `${Math.round(bytes)} B`;
  }
  const units = ['KB', 'MB', 'GB', 'TB'];
  let value = bytes / 1024;
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  return `${value >= 100 ? value.toFixed(0) : value.toFixed(1)} ${units[index]}`;
}

export function formatTimestamp(value: string | null | undefined): string {
  if (!value) {
    return '—';
  }
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) {
    return value;
  }
  return d.toLocaleString();
}

export function formatRelativeTime(value: string | null | undefined): string {
  if (!value) {
    return 'never';
  }
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) {
    return value;
  }
  const seconds = Math.round((Date.now() - d.getTime()) / 1000);
  if (seconds < 60) {
    return `${Math.max(seconds, 0)}s ago`;
  }
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) {
    return `${minutes}m ago`;
  }
  const hours = Math.round(minutes / 60);
  if (hours < 48) {
    return `${hours}h ago`;
  }
  return `${Math.round(hours / 24)}d ago`;
}

export function formatDuration(start: string | null, end: string | null): string {
  if (!start) {
    return '—';
  }
  const startMs = new Date(start).getTime();
  const endMs = end ? new Date(end).getTime() : Date.now();
  if (Number.isNaN(startMs) || Number.isNaN(endMs)) {
    return '—';
  }
  const seconds = Math.max(0, Math.round((endMs - startMs) / 1000));
  if (seconds < 60) {
    return `${seconds}s`;
  }
  return `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
}

export function updateBadgeLabel(update: UpdateInfo): string {
  if (update.status === 'update_available') {
    if (update.soak_pending) {
      return 'Update available (soaking)';
    }
    return 'Update available';
  }
  if (update.status === 'up_to_date') {
    return 'Up to date';
  }
  if (update.status === 'pinned') {
    return 'Pinned';
  }
  if (update.status === 'ignored') {
    return 'Managed / ignored';
  }
  if (update.status === 'local') {
    return 'Local / untracked';
  }
  if (update.status === 'error') {
    return 'Check failed';
  }
  return update.status;
}

export type BadgeTone = 'ok' | 'warn' | 'danger' | 'info' | 'muted';

export function updateBadgeTone(update: UpdateInfo): BadgeTone {
  if (update.status === 'update_available') {
    return update.soak_pending ? 'warn' : 'info';
  }
  if (update.status === 'up_to_date') {
    return 'ok';
  }
  if (update.status === 'error') {
    return 'danger';
  }
  return 'muted';
}

export function containerStatusTone(container: ContainerSummary): BadgeTone {
  if (container.issue?.attention) {
    return 'danger';
  }
  if (!container.running) {
    return 'muted';
  }
  if (container.health === 'starting') {
    return 'warn';
  }
  if (container.health === 'unhealthy') {
    return 'danger';
  }
  if (container.health === 'healthy') {
    return 'ok';
  }
  return 'info';
}

export function containerStatusLabel(container: ContainerSummary): string {
  if (container.issue?.attention) {
    return container.issue.summary;
  }
  if (!container.running) {
    if (container.issue?.code === 'created') {
      return 'created · inactive';
    }
    if (container.issue?.code === 'exited_cleanly') {
      return 'exited cleanly';
    }
    if (container.issue?.code === 'paused') {
      return 'paused';
    }
    return container.state;
  }
  if (container.health) {
    return `${container.state} · ${container.health}`;
  }
  return container.state;
}

export function policyLabel(mode: PolicyMode): string {
  if (mode === 'auto') {
    return 'Auto';
  }
  if (mode === 'notify') {
    return 'Notify';
  }
  if (mode === 'pinned') {
    return 'Pinned';
  }
  return 'Ignored';
}

export function jobStatusTone(status: string): BadgeTone {
  if (status === 'success') {
    return 'ok';
  }
  if (status === 'failed') {
    return 'danger';
  }
  if (status === 'running') {
    return 'info';
  }
  return 'warn';
}

export function jobSummary(job: Job): string {
  if (job.status === 'queued') {
    return 'Queued';
  }
  if (job.status === 'running') {
    return 'Running';
  }
  if (job.status === 'failed') {
    return job.error ?? 'Failed';
  }
  const result = job.result ?? {};
  if (result.deferred) {
    return 'Deferred (active playback)';
  }
  if (result.up_to_date) {
    return 'Already up to date';
  }
  if (result.from && result.to) {
    return `${String(result.from)} → ${String(result.to)}`;
  }
  return 'Complete';
}

export function containerDisplayVersion(container: ContainerSummary): string {
  const raw = container.update.current_version || container.version_label || container.image.split(':').slice(-1)[0] || '';
  if (!raw) {
    return container.image;
  }
  return raw;
}
