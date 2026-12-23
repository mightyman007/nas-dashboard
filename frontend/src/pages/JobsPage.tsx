import { useQuery } from '@tanstack/react-query';
import { Link, useSearchParams } from 'react-router-dom';
import { api } from '../api/client';
import type { Job } from '../api/types';
import { Badge } from '../components/Badge';
import {
  formatDuration,
  formatRelativeTime,
  formatTimestamp,
  jobStatusTone,
  jobSummary,
} from '../format';

export function JobsPage(): React.ReactElement {
  const [params, setParams] = useSearchParams();
  const selectedId = params.get('job');
  const jobsQuery = useQuery({
    queryKey: ['jobs'],
    queryFn: api.jobs,
    refetchInterval: 3000,
  });
  const jobQuery = useQuery({
    queryKey: ['job', selectedId],
    queryFn: () => api.job(selectedId ?? ''),
    enabled: Boolean(selectedId),
    refetchInterval: (query) => {
      const status = query.state.data?.job.status;
      return status === 'running' || status === 'queued' ? 1200 : 5000;
    },
  });

  const jobs: Job[] = jobsQuery.data?.jobs ?? [];
  const active = jobs.filter((j) => j.status === 'running' || j.status === 'queued');
  const selectedJob = jobQuery.data?.job;

  function selectJob(id: string): void {
    setParams({ job: id });
  }

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Updates &amp; Jobs</h1>
          <p className="muted">Serialized update jobs, live progress, and history.</p>
        </div>
      </div>

      {jobsQuery.isError && (
        <div className="error-banner">Failed to load jobs: {(jobsQuery.error as Error).message}</div>
      )}
      {active.length > 0 && (
        <div className="info-banner">{active.length} job(s) queued or running.</div>
      )}

      <div className="jobs-layout">
        <section className="panel jobs-list-panel">
          <div className="panel-header">Job history</div>
          {jobs.length === 0 && <p className="muted">No update jobs yet.</p>}
          {jobs.map((job) => (
            <button
              key={job.id}
              type="button"
              className={job.id === selectedId ? 'job-row selected' : 'job-row'}
              onClick={() => selectJob(job.id)}
            >
              <div className="job-row-top">
                <Badge tone={jobStatusTone(job.status)}>{job.status}</Badge>
                <span className="job-title">{job.title}</span>
              </div>
              <div className="job-row-meta">
                <span>{formatRelativeTime(job.created_at)}</span>
                <span>{formatDuration(job.started_at, job.finished_at)}</span>
                <span className="muted">{jobSummary(job)}</span>
              </div>
            </button>
          ))}
        </section>

        <section className="panel job-detail-panel">
          {!selectedId && (
            <div className="empty-panel">
              <p className="muted">Select a job to see its output and result.</p>
              {active[0] && (
                <button type="button" className="btn btn-primary" onClick={() => selectJob(active[0].id)}>
                  Open active job: {active[0].title}
                </button>
              )}
            </div>
          )}
          {selectedId && jobQuery.isLoading && <p className="muted">Loading job…</p>}
          {selectedJob && (
            <>
              <div className="job-detail-header">
                <div>
                  <h2>{selectedJob.title}</h2>
                  <div className="detail-sub">
                    <Badge tone={jobStatusTone(selectedJob.status)}>{selectedJob.status}</Badge>
                    <span className="mono">{selectedJob.id}</span>
                    <span className="muted">target: {selectedJob.target}</span>
                  </div>
                </div>
                <Link to="/jobs" className="btn btn-secondary btn-small">
                  Active / list
                </Link>
              </div>
              <div className="kv-grid job-meta-grid">
                <div>
                  <span className="kv-label">Created</span>
                  <span>{formatTimestamp(selectedJob.created_at)}</span>
                </div>
                <div>
                  <span className="kv-label">Started</span>
                  <span>{formatTimestamp(selectedJob.started_at)}</span>
                </div>
                <div>
                  <span className="kv-label">Finished</span>
                  <span>{formatTimestamp(selectedJob.finished_at)}</span>
                </div>
                <div>
                  <span className="kv-label">Duration</span>
                  <span>{formatDuration(selectedJob.started_at, selectedJob.finished_at)}</span>
                </div>
              </div>
              {selectedJob.error && <div className="error-banner">{selectedJob.error}</div>}
              {selectedJob.result && (
                <div className="result-box">
                  <span className="kv-label">Result</span>
                  <pre className="log-output small-pre">{JSON.stringify(selectedJob.result, null, 2)}</pre>
                </div>
              )}
              <div className="panel-header">Output</div>
              <pre className="log-output">{selectedJob.output || '(no output yet)'}</pre>
            </>
          )}
          {selectedId && jobQuery.isError && (
            <div className="error-banner">Failed to load job: {(jobQuery.error as Error).message}</div>
          )}
        </section>
      </div>
    </div>
  );
}
