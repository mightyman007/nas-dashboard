import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, test, vi } from 'vitest';
import { api } from '../api/client';
import type { ServiceLink, ServiceStatusResponse } from '../api/types';
import { ServicesPage } from './ServicesPage';

vi.mock('../api/client', () => ({
  api: { uiConfig: vi.fn(), serviceStatus: vi.fn() },
}));

const statusResponse: ServiceStatusResponse = {
  checked_at: '2026-01-01T00:00:00Z',
  cached: false,
  services: [
    { name: 'Plex', status: 'up', http_status: 200, latency_ms: 12, checked_at: '2026-01-01T00:00:00Z' },
    { name: 'Shoko', status: 'down', http_status: null, latency_ms: 30, checked_at: '2026-01-01T00:00:00Z' },
    { name: 'qBittorrent (NAS)', status: 'up', http_status: 200, latency_ms: 8, checked_at: '2026-01-01T00:00:00Z' },
  ],
};

const services: ServiceLink[] = [
  {
    name: 'Plex', group: 'Media', host: 'PC',
    local: 'http://192.168.0.49:32400/web',
    remote: 'http://jpeezy.tailfa3155.ts.net:32400/web',
  },
  {
    name: 'Shoko', group: 'Media', host: 'PC',
    local: 'http://192.168.0.49:8111/webui',
    remote: '',
  },
  {
    name: 'qBittorrent (NAS)', group: 'Automation', host: 'NAS',
    local: 'http://192.168.0.191:8080',
    remote: 'http://ugreen-nas-dns.tailfa3155.ts.net:8080',
  },
];

function renderPage(): void {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ServicesPage />
    </QueryClientProvider>
  );
}

describe('ServicesPage', () => {
  afterEach(() => cleanup());

  test('shows local and remote links with LAN-only badge and status dots', async () => {
    vi.mocked(api.uiConfig).mockResolvedValue({
      osu_enabled: true,
      services,
      agents: [],
      default_agent: 'nas',
    });
    vi.mocked(api.serviceStatus).mockResolvedValue(statusResponse);
    renderPage();
    expect(await screen.findByText('Plex')).toBeTruthy();
    const links = await screen.findAllByRole('link');
    const remote = links.find((a) => a.textContent?.includes('Remote (Tailscale)'));
    expect(remote?.getAttribute('href')).toBe('http://jpeezy.tailfa3155.ts.net:32400/web');
    expect(screen.getByText('LAN only')).toBeTruthy();
    expect(screen.getAllByLabelText('up').length).toBeGreaterThan(0);
    expect(screen.getAllByLabelText('down').length).toBeGreaterThan(0);
  });

  test('filters by group and search text', async () => {
    vi.mocked(api.uiConfig).mockResolvedValue({
      osu_enabled: true,
      services,
      agents: [],
      default_agent: 'nas',
    });
    vi.mocked(api.serviceStatus).mockResolvedValue(statusResponse);
    renderPage();
    await screen.findByText('Plex');
    await userEvent.click(screen.getByRole('button', { name: 'Automation' }));
    expect(screen.queryByText('Plex')).toBeNull();
    expect(screen.getByText('qBittorrent (NAS)')).toBeTruthy();
    await userEvent.type(screen.getByLabelText('Filter services'), 'qbittorrent');
    expect(screen.getByText('qBittorrent (NAS)')).toBeTruthy();
  });
});
