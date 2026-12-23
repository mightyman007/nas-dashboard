import { describe, expect, test } from 'vitest';
import {
  containerDisplayVersion,
  formatDuration,
  policyLabel,
  shortDigest,
  updateBadgeLabel,
  updateBadgeTone,
} from './format';
import type { ContainerSummary, UpdateInfo } from './api/types';

function makeUpdate(overrides: Partial<UpdateInfo> = {}): UpdateInfo {
  return {
    status: 'up_to_date',
    available: false,
    auto_ready: false,
    soak_pending: false,
    current_version: 'v4.0.1',
    latest_version: 'v4.0.1',
    local_digest: null,
    remote_digest: null,
    checked_at: null,
    error: null,
    note: null,
    ...overrides,
  };
}

describe('format helpers', () => {
  test('should shorten digest when sha256 provided', () => {
    // Precondition.
    const digest = 'sha256:0123456789abcdef0123456789abcdef';

    // Under test.
    const result = shortDigest(digest);

    // Postcondition.
    expect(result).toBe('0123456789ab');
  });

  test('should label soak-pending update as soaking', () => {
    // Precondition.
    const update = makeUpdate({ status: 'update_available', available: true, soak_pending: true });

    // Under test.
    const label = updateBadgeLabel(update);
    const tone = updateBadgeTone(update);

    // Postcondition.
    expect(label).toBe('Update available (soaking)');
    expect(tone).toBe('warn');
  });

  test('should format duration when started in past', () => {
    // Precondition.
    const start = new Date(Date.now() - 65_000).toISOString();

    // Under test.
    const result = formatDuration(start, null);

    // Postcondition.
    expect(result).toMatch(/1m/);
  });

  test('should render policy labels for each mode', () => {
    // Precondition / Under test / Postcondition.
    expect(policyLabel('auto')).toBe('Auto');
    expect(policyLabel('notify')).toBe('Notify');
    expect(policyLabel('pinned')).toBe('Pinned');
    expect(policyLabel('ignored')).toBe('Ignored');
  });

  test('should prefer update current version when displaying container version', () => {
    // Precondition.
    const container = {
      image: 'ghcr.io/immich-app/immich-server:v4.0.1',
      version_label: 'v4.0.1',
      update: makeUpdate({ current_version: 'v4.0.2' }),
    } as ContainerSummary;

    // Under test.
    const result = containerDisplayVersion(container);

    // Postcondition.
    expect(result).toBe('v4.0.2');
  });
});
