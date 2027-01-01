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
  host_id?: string;
  host_label?: string;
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
  host_id?: string;
  host_label?: string;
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

export interface ServiceLink {
  name: string;
  group: string;
  host: string;
  local: string;
  remote: string;
  description?: string;
}

export type ServiceStatusKind = 'up' | 'down' | 'unknown';

export interface ServiceStatusEntry {
  name: string;
  status: ServiceStatusKind;
  http_status?: number | null;
  latency_ms?: number | null;
  checked_at?: string | null;
}

export interface ServiceStatusResponse {
  checked_at: string;
  cached: boolean;
  services: ServiceStatusEntry[];
}

export interface MediaUnrecognizedItem {
  id: number;
  path: string;
  folder: string;
  is_staging: boolean;
  exists: boolean;
  ignored: boolean;
  size: number;
}

export interface MediaUnrecognizedList {
  total: number;
  total_bytes: number;
  items: MediaUnrecognizedItem[];
}

export interface MediaUnrecognizedSeries {
  series_id: number;
  anidb_id: number;
  title: string;
  year?: number | null;
}

export interface MediaUnrecognizedEpisode {
  episode_id: number;
  number: number;
  type: number;
  air_date?: string | null;
  title: string;
}

export interface UiConfig {
  osu_enabled: boolean;
  grafana_url?: string | null;
  services?: ServiceLink[];
  agents: AgentInfo[];
  default_agent: string;
}

export interface CpuMetrics {
  percent: number;
  cores: number;
  load: number[];
}

export interface MemoryMetrics {
  total_bytes: number;
  used_bytes: number;
  available_bytes: number;
  percent: number;
}

export interface GpuMetrics {
  index: number;
  name: string;
  utilization_percent: number | null;
  memory_used_bytes: number | null;
  memory_total_bytes: number | null;
  memory_percent: number | null;
  temperature_c: number | null;
  power_w: number | null;
  power_limit_w: number | null;
}

export interface TopConsumer {
  id: string;
  name: string;
  cpu_percent: number;
  memory_bytes: number;
  memory_percent: number;
}

export interface HostProcessInfo {
  id: string;
  name: string;
  running: boolean;
  shards?: number;
  workers?: number;
  detail?: string;
}

export interface HostResources {
  id: string;
  label: string;
  reachable: boolean;
  error?: string;
  hostname?: string;
  timestamp?: string;
  cpu?: CpuMetrics;
  memory?: MemoryMetrics;
  gpus?: GpuMetrics[];
  gpu_available?: boolean;
  gpu_error?: string;
  top_consumers?: TopConsumer[];
  processes?: HostProcessInfo[];
}

export interface ResourcesResponse {
  hosts: HostResources[];
  timestamp: string;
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

export interface MediaSettings {
  auto_search: boolean;
  min_seeders: number;
  include_batches: boolean;
  include_specials: boolean;
  qb_category: string;
  desktop_auto_import: boolean;
  qb_auto_import: boolean;
  duplicate_alert_threshold: number;
  auto_approve: boolean;
  auto_approve_dry_run: boolean;
  auto_approve_min_seeders: number;
  auto_approve_trusted_only: boolean;
  auto_approve_batches: boolean;
  auto_approve_max_per_run: number;
  auto_approve_daily_cap: number;
  auto_approve_min_size_mb: number;
  auto_approve_max_size_mb: number;
  auto_approve_min_free_gb: number;
  auto_fix_unrecognized: boolean;
  auto_fix_dry_run: boolean;
  auto_fix_keep_english_audio: boolean;
  auto_fix_delete_duplicates: boolean;
  auto_fix_ignore_extras: boolean;
}

export interface MediaAutoFixStatus {
  enabled: boolean;
  dry_run: boolean;
  keep_english_audio: boolean;
  delete_duplicates: boolean;
  ignore_extras: boolean;
  last_run?: number | null;
  last_summary?: Record<string, unknown>;
  last_report?: MediaFixEverythingReport | null;
}

export interface MediaFixEverythingNote {
  ts?: number;
  level?: string;
  action?: string;
  target?: string;
  message?: string;
  detail?: unknown;
}

export interface MediaFixEverythingSummary {
  enabled?: boolean;
  dry_run?: boolean;
  purged_missing?: number;
  ignored_staging?: number;
  ignored_extras?: number;
  ignored?: number;
  linked?: number;
  duplicates_removed?: number;
  duplicates_flagged?: number;
  purge_errors?: number;
  staging_ignore_errors?: number;
  [key: string]: unknown;
}

export interface MediaFixEverythingReport {
  run_at?: string;
  dry_run?: boolean;
  summary?: MediaFixEverythingSummary;
  notes?: MediaFixEverythingNote[];
  issue_count?: number;
}

export interface MediaFixEverythingResponse {
  dry_run: boolean;
  summary: MediaFixEverythingSummary;
  notes: MediaFixEverythingNote[];
  report?: MediaFixEverythingReport;
}

export interface MediaAutoApproveStatus {
  enabled: boolean;
  dry_run: boolean;
  paused: boolean;
  failures: number;
  approved_today: number;
  day: string;
  watermark?: number | null;
  daily_cap: number;
  max_per_run: number;
}

export interface MediaDuplicateSummary {
  count: number;
  total_bytes: number;
  threshold: number;
  alert: boolean;
  error?: string;
}

export interface AniDbBanStatus {
  http_banned: boolean;
  udp_banned: boolean;
  banned: boolean;
  paused: boolean;
  prefetch_held: boolean;
  checked_at: number | null;
  http_ban_duration?: string | null;
  clear_pending?: boolean;
  stale?: boolean;
  queue_waiting?: number;
  queue_blocked?: number;
  queue_total?: number;
  error?: string;
}

export interface PrefetchSimilarResult {
  ok: boolean;
  queued: number;
  returncode?: number;
  aborted?: string | null;
  error?: string;
  output?: string;
}

export interface MediaStatus {
  anidb_ban: AniDbBanStatus;
  shoko_db: string;
  shoko_db_exists: boolean;
  library_root: string;
  library_root_exists: boolean;
  staging_dir: string;
  staging_dir_exists: boolean;
  ugreen_anime_root: string;
  ugreen_anime_root_exists: boolean;
  desktop_downloads_dir: string;
  desktop_downloads_dir_exists: boolean;
  qb_url: string;
  qb: { ok: boolean; version?: string; error?: string };
  auto_approve?: MediaAutoApproveStatus;
  auto_fix?: MediaAutoFixStatus;
  settings: MediaSettings;
}

export interface MediaReleaseFolder {
  folder: string;
  video_count: number;
}

export interface MediaReleaseSeries {
  series_id: number;
  title: string;
  linked_files: number;
}

export interface MediaReleaseSwapPreview {
  ok: boolean;
  dry_run: boolean;
  folder: string;
  series_id: number;
  series_title: string;
  target: { folder: string; subdir: string; library_root: string };
  new_file_count: number;
  mapped_count: number;
  unmatched: string[];
  duplicate_episode_numbers: Record<string, string[]>;
  old_file_count: number;
  destination_conflicts: string[];
  backup?: string;
  holding?: string;
  moved_new?: { src: string; dest: string }[];
  moved_old?: number;
  deleted_shoko_records?: number;
  delete_errors?: string[];
}

export interface MediaVfsSeries {
  series_id: number;
  title: string;
  year: number | null;
  episode_count: number;
  file_count: number;
}

export interface MediaVfsBuildReport {
  path: string;
  modified_at?: number;
  generated_at?: string;
  series_processed?: number;
  links_created?: number;
  links_skipped?: number;
  errors?: number;
}

export interface MediaVfsHealth {
  vfs_root: string;
  vfs_root_exists: boolean;
  shoko_series_with_files: number;
  series_with_links: number;
  missing_count: number;
  empty_count: number;
  missing: MediaVfsSeries[];
  empty: MediaVfsSeries[];
  vfs_series_dirs: number;
  total_symlinks: number;
  last_build: MediaVfsBuildReport | null;
}

export interface MediaDuplicateFile {
  file_id: number;
  path: string;
  series_id: number;
}

export interface MediaDuplicate {
  file_id: number;
  path: string;
  size_bytes: number;
  series_id: number;
  series_title: string;
  episode_key: string;
  episode_number: number;
  existing_files: MediaDuplicateFile[];
}

export interface MediaMissingSeries {
  series_id: number;
  anidb_id: number;
  title: string;
  year: number | null;
  end_date: string | null;
  missing_count: number;
  missing_regular: number[];
  missing_specials: number[];
  missing_specials_count: number;
  search_titles: string[];
  target: { folder: string; subdir: string; library_root: string };
}

export interface MediaLog {
  id: number;
  ts: number;
  level: string;
  action: string;
  target: string;
  message: string;
  detail: string | null;
}

export interface MediaSearchNowResult {
  ok: boolean;
  completions: {
    checked?: number;
    imported?: number;
    imported_torrents?: number;
    unmatched?: number;
    duplicates?: number;
    no_video?: number;
    errors?: number;
    disabled?: boolean;
    throttled?: boolean;
    error?: string;
  };
  desktop: {
    ok?: boolean;
    moved?: { src: string; dest: string }[];
    duplicates?: string[];
    unmatched?: string[];
    errors?: string[];
    error?: string;
  };
  search: {
    searched: number;
    added: number;
    candidates: number;
    series: { series_id: number; title: string; added: number; results: number }[];
    errors: string[];
  };
}

export interface MediaReview {
  id: string;
  series_id: number;
  series_title: string;
  episode_key: string;
  episode_numbers: number[];
  result_title: string;
  magnet: string;
  torrent_url: string;
  info_hash: string;
  size_text: string;
  size_bytes: number | null;
  seeders: number;
  leechers: number;
  trusted: boolean;
  is_batch: boolean;
  category: string;
  published: string;
  status: string;
  created_at?: number;
  updated_at?: number;
  approved_at?: number | null;
  qb_hash?: string;
  progress?: number;
  torrent_state?: string;
  error?: string | null;
  imported_paths?: string[];
  created?: boolean;
}

export interface SkillsPluginStatus {
  name: string;
  install_path: string;
  repo_exists: boolean;
  installed: boolean;
  is_symlink: boolean;
  target: string | null;
  in_sync: boolean;
}

export interface SkillsLastSync {
  timestamp?: string | null;
  host?: string | null;
  mode?: string | null;
  commit?: string | null;
  checker_ok?: boolean | null;
  checker_summary?: string | null;
  model?: string | null;
}

export interface SkillsStatus {
  configured: boolean;
  repo_path: string;
  opencode_dir: string;
  status_file: string;
  last_sync: SkillsLastSync | null;
  git_error?: string;
  error?: string;
  branch?: string | null;
  commit?: string | null;
  commit_short?: string | null;
  commit_subject?: string | null;
  commit_date?: string | null;
  upstream?: string | null;
  ahead?: number | null;
  behind?: number | null;
  dirty_count?: number;
  dirty_files?: string[];
  plugins?: SkillsPluginStatus[];
}

export interface SkillsHostStatus extends SkillsStatus {
  id: string;
  label: string;
  reachable: boolean;
}

export interface SkillsHostsResponse {
  hosts: SkillsHostStatus[];
}

export interface SkillsTroubleshootJob {
  id: string;
  status: 'running' | 'success' | 'error';
  started_at: string;
  finished_at: string | null;
  model: string;
  output: string;
  error: string | null;
}
