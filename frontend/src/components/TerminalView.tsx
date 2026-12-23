import { useEffect, useRef, useState } from 'react';
import { Terminal } from '@xterm/xterm';
import { FitAddon } from '@xterm/addon-fit';
import '@xterm/xterm/css/xterm.css';
import { websocketUrl } from '../api/client';

interface TerminalViewProps {
  containerId: string;
  containerName: string;
}

type ConnectionState = 'connecting' | 'connected' | 'closed' | 'error';

export function TerminalView({ containerId, containerName }: TerminalViewProps): React.ReactElement {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const [connection, setConnection] = useState<ConnectionState>('connecting');
  const [generation, setGeneration] = useState(0);

  useEffect(() => {
    const host = hostRef.current;
    if (!host) {
      return undefined;
    }
    setConnection('connecting');
    const term = new Terminal({
      cursorBlink: true,
      fontSize: 13,
      fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace',
      theme: {
        background: '#0b0f16',
        foreground: '#dbe4f0',
        cursor: '#7aa2f7',
      },
    });
    const fitAddon = new FitAddon();
    term.loadAddon(fitAddon);
    term.open(host);
    fitAddon.fit();

    const socket = new WebSocket(websocketUrl(`/ws/terminal/${encodeURIComponent(containerId)}`));
    let disposed = false;

    function send(message: unknown): void {
      if (socket.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify(message));
      }
    }

    socket.onopen = () => {
      if (disposed) {
        return;
      }
      setConnection('connected');
      fitAddon.fit();
      send({ type: 'resize', cols: term.cols, rows: term.rows });
    };
    socket.onmessage = (event) => {
      try {
        const message = JSON.parse(String(event.data)) as {
          type?: string;
          data?: string;
          code?: number;
        };
        if (message.type === 'output' && message.data) {
          term.write(message.data);
        } else if (message.type === 'exit') {
          term.writeln(`\r\n[process exited with code ${message.code ?? 'unknown'}]`);
          setConnection('closed');
        }
      } catch {
        term.write(String(event.data));
      }
    };
    socket.onerror = () => {
      if (!disposed) {
        setConnection('error');
      }
    };
    socket.onclose = () => {
      if (!disposed) {
        setConnection('closed');
      }
    };

    const dataListener = term.onData((data) => send({ type: 'input', data }));
    const resizeListener = term.onResize(({ cols, rows }) => send({ type: 'resize', cols, rows }));
    const observer = new ResizeObserver(() => {
      try {
        fitAddon.fit();
      } catch {
        // ignore transient fit errors while hidden
      }
    });
    observer.observe(host);

    return () => {
      disposed = true;
      observer.disconnect();
      dataListener.dispose();
      resizeListener.dispose();
      if (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING) {
        socket.close();
      }
      term.dispose();
    };
  }, [containerId, generation]);

  return (
    <div className="terminal-panel">
      <div className="terminal-toolbar">
        <span className={`conn conn-${connection}`}>
          {connection === 'connected' && `Connected — ${containerName} (root-equivalent)`}
          {connection === 'connecting' && 'Connecting…'}
          {connection === 'closed' && 'Session closed'}
          {connection === 'error' && 'Connection error'}
        </span>
        <button
          type="button"
          className="btn btn-secondary btn-small"
          onClick={() => setGeneration((g) => g + 1)}
        >
          Reconnect
        </button>
      </div>
      <div className="terminal-host" ref={hostRef} />
      <p className="terminal-warning">
        Commands run inside the container as its default user with the container&apos;s full privileges.
        Terminal open/close events are logged to the audit trail.
      </p>
    </div>
  );
}
