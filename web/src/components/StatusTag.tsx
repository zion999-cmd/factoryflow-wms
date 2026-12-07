import { Tag } from 'antd';

const COLOURS: Record<string, string> = {
  posted: 'green', closed: 'green', completed: 'green', shipped: 'green', approved: 'green',
  confirmed: 'blue', staged: 'blue', allocated: 'blue', in_progress: 'blue', picking: 'blue',
  reserved: 'geekblue', partially_posted: 'gold', partially_allocated: 'gold',
  pending: 'gold', requested: 'gold', paused: 'orange', exception: 'orange',
  variance_pending: 'orange', partially_received: 'orange', partially_confirmed: 'orange',
  cancelled: 'default', abandoned: 'red', rejected: 'red', resolved: 'green',
  verified: 'gold', consumed: 'purple', revoked: 'red', expired: 'red', LOST: 'red',
  PENDING_TRANSIT: 'gold',
};

/** One place decides how a business state looks; screens never invent their own colours. */
export function StatusTag({ state }: { state?: string | null }) {
  if (!state) return <Tag>—</Tag>;
  return <Tag color={COLOURS[state] ?? 'default'}>{state}</Tag>;
}
