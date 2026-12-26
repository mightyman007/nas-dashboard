export type PolicyMode = 'auto' | 'notify' | 'pinned' | 'ignored';

export interface Policy {
  mode: PolicyMode;
  default_mode: PolicyMode;
  source: 'default' | 'container' | 'stack';
  note: string;
  workflow: 'generic' | 'immich' | 'plex';
  overridden: boolean;
}

export interface UpdateInfo {
  status: string;
  available: boolean;
  auto_ready: boolean;
  soak_pending: boolean;
  current_version: string | null;
  latest_version: string | null;
  local_digest: string | null;
  remote_digest: string | null;
  checked_at: string | null;
  error: string | null;
  note: string | null;
}

export interface ContainerIssue {
  severity: 'ok' | 'info' | 'problem';
  code: string;
  summary: string;
  detail: string;
  suggested_actions: string[];
  attention: boolean;
  inactive: boolean;
}

export interface ContainerSummary {
  id: string;
  name: string;
  project: string;
  service: string;
  image: string;
  image_id: string;
  version_label: string;
  state: string;
  running: boolean;
  health: string | null;
  status_text: string;
  created_at: string | null;
  started_at: string | null;
  restart_count: number;
  ports: string[];
  policy: Policy;
  update: UpdateInfo;
  issue: ContainerIssue;
  attention: boolean;
  inactive: boolean;
  compose: {
    working_dir: string | null;
    config_files: string[];
  };
}

export interface StackSummary {
  name: string;
  containers: number;
  running: number;
  unhealthy: number;
  inactive: number;
  updates_available: number;
  auto_ready: number;
  pinned: number;
  ignored: number;
}

export interface Job {
  id: string;
  kind: string;
  target: string;
  title: string;
  status: 'queued' | 'running' | 'success' | 'failed' | string;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  result: Record<string, unknown> | null;
  output: string;
}

export interface Settings {
  auto_enabled: boolean;
  window_start: string;
  window_end: string;
  major_soak_days: number;
}

export interface AgentInfo {
  id: string;
  label: string;
  default: boolean;
}

export interface UiConfig {
  osu_enabled: boolean;
  agents: AgentInfo[];
  default_agent: string;
}

export interface Overview {
  generated_at: string;
  agent: { version: string };
  checking: boolean;
  last_check: string | null;
  last_error: string | null;
  counts: Record<string, number>;
  settings: Settings;
  containers: ContainerSummary[];
  stacks: StackSummary[];
  active_jobs: Job[];
}

export interface ContainerDetailData {
  id: string;
  name: string;
  image: string;
  image_id: string;
  created: string | null;
  state: string;
  running: boolean;
  started_at: string | null;
  finished_at: string | null;
  restart_count: number;
  health: string | null;
  health_log: { exit_code: number | null; output: string; start: string | null; end: string | null }[];
  ports: Record<string, unknown>;
  mounts: { type: string; source: string; destination: string; mode: string; rw: boolean }[];
  labels: Record<string, string>;
  env: { key: string; value: string }[];
  command: string[] | null;
  networks: string[];
  issue: ContainerIssue | null;
  policy: Policy | null;
  update: UpdateInfo | null;
}

export interface ContainerDetailResponse {
  container: ContainerDetailData;
  policy: Policy | null;
  update: UpdateInfo | null;
  recent_jobs: Job[];
}

export interface PolicyOverride {
  scope: string;
  key: string;
  mode: PolicyMode;
  updated_at: number;
}

export interface AuditEntry {
  id: number;
  ts: string | null;
  action: string;
  target: string;
  detail: string;
}

export interface OsuSnapshot {
  name: string;
  size_bytes: number;
  created_at: string;
  is_latest: boolean;
}

export interface OsuJob {
  id: string;
  action: 'backup' | 'restore';
  target: string | null;
  status: 'running' | 'success' | 'error';
  started_at: string;
  finished_at: string | null;
  output: string;
  error: string | null;
}

export interface OsuStatus {
  osu_running: boolean;
  data_dir: string;
  data_exists: boolean;
  data_size_bytes: number;
  backup_dest: string;
  nas_available: boolean;
  snapshots: OsuSnapshot[];
  latest: string | null;
  last_backup: OsuSnapshot | null;
  retention_keep: number;
  schedule: string;
  script_available: boolean;
  job: OsuJob | null;
}
