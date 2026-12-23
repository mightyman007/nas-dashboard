import type { BadgeTone } from '../format';

export function Badge({ tone, children }: { tone: BadgeTone; children: React.ReactNode }): React.ReactElement {
  return <span className={`badge badge-${tone}`}>{children}</span>;
}
