import { useEffect, useRef, useState } from 'react';
import { api, websocketUrl } from '../api/client';

interface LogsPanelProps {
  containerId: string;
}

export function LogsPanel({ containerId }: LogsPanelProps): React.ReactElement {
  const [tail, setTail] = useState(300);
  const [follow, setFollow] = useState(false);
  const [reloadToken, setReloadToken] = useState(0);
  const [text, setText] = useState('');
  const [status, setStatus] = useState<'loading' | 'ready' | 'streaming' | 'closed' | 'error'>('loading');
  const [error, setError] = useState<string | null>(null);
  const outputRef = useRef<HTMLPreElement | null>(null);

  useEffect(() => {
    let cancelled = false;
    setError(null);
    if (!follow) {
      setStatus('loading');
      api
        .logs(containerId, tail)
        .then((res) => {
          if (!cancelled) {
            setText(res.text || '(no log output)');
            setStatus('ready');
          }
        })
        .catch((err: Error) => {
          if (!cancelled) {
            setStatus('error');
            setError(err.message);
          }
        });
      return () => {
        cancelled = true;
      };
    }

    setStatus('streaming');
    setText('');
    const socket = new WebSocket(
      websocketUrl(`/ws/logs/${encodeURIComponent(containerId)}?tail=${tail}`),
    );
    socket.onopen = () => {
      if (!cancelled) {
        setStatus('streaming');
      }
    };
    socket.onmessage = (event) => {
      if (!cancelled) {
        setText((prev) => prev + String(event.data));
      }
    };
    socket.onerror = () => {
      if (!cancelled) {
        setStatus('error');
        setError('log stream connection failed');
      }
    };
    socket.onclose = () => {
      if (!cancelled) {
        setStatus('closed');
      }
    };
    return () => {
      cancelled = true;
      socket.close();
    };
  }, [containerId, tail, follow, reloadToken]);

  useEffect(() => {
    if (follow && outputRef.current) {
      outputRef.current.scrollTop = outputRef.current.scrollHeight;
    }
  }, [text, follow]);

  async function copyLogs(): Promise<void> {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      setError('clipboard unavailable');
    }
  }

  function downloadLogs(): void {
    const blob = new Blob([text], { type: 'text/plain' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${containerId}-logs.txt`;
    a.click();
    URL.revokeObjectURL(url);
  }

  return (
    <div className="logs-panel">
      <div className="toolbar">
        <label className="field-inline">
          Tail
          <select className="select" value={tail} onChange={(e) => setTail(Number(e.target.value))}>
            <option value={100}>100 lines</option>
            <option value={300}>300 lines</option>
            <option value={1000}>1000 lines</option>
            <option value={3000}>3000 lines</option>
          </select>
        </label>
        <label className="checkbox-label">
          <input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} />
          Follow live
        </label>
        <span className={`conn conn-${status === 'error' ? 'error' : status === 'streaming' ? 'connected' : 'closed'}`}>
          {status}
        </span>
        <div className="toolbar-spacer" />
        <button type="button" className="btn btn-secondary btn-small" onClick={() => setReloadToken((n) => n + 1)}>
          Refresh
        </button>
        <button type="button" className="btn btn-secondary btn-small" onClick={copyLogs} disabled={!text}>
          Copy
        </button>
        <button type="button" className="btn btn-secondary btn-small" onClick={downloadLogs} disabled={!text}>
          Download
        </button>
      </div>
      {error && <div className="error-banner">{error}</div>}
      <pre className="log-output" ref={outputRef}>
        {text || (status === 'loading' ? 'Loading logs…' : '(no log output)')}
      </pre>
    </div>
  );
}
