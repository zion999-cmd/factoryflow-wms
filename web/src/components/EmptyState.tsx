import { Empty } from 'antd';

/** A real empty state: it says there is nothing, not that something failed. */
export function EmptyState({ text }: { text: string }) {
  return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={text} />;
}
