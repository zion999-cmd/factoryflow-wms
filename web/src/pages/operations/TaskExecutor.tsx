import { Alert, Pagination, Select } from 'antd';
import { useState } from 'react';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';

type Account = { id: number; code: string; name: string };
type Props = { taskId: number; id?: string; value?: Account; onChange?: (choice?: Account) => void };
const label = (user: Account) => user.name ? user.name + ' · ' + user.code : user.code;

export function TaskExecutor({ taskId, id, value, onChange }: Props) {
  const [term, search] = useState('');
  const [page, setPage] = useState(1);
  const limit = 15;
  const list = useCapabilityRead<{ rows: Account[]; total: number }>('CAP-OPS-003',
    { task_id: taskId, search: term, limit, offset: (page - 1) * limit });
  const rows = list.loading ? [] : list.data?.rows ?? [];
  const total = list.data?.total ?? 0;
  return <>
    <Select id={id} showSearch filterOption={false} allowClear value={value?.id}
      placeholder="按账号或姓名查找" loading={list.loading} notFoundContent={list.loading ? '查询中' : '没有匹配此任务的人员'}
      options={rows.map(row => ({ value: row.id, label: label(row) }))}
      onSearch={text => { search(text); setPage(1); }}
      onChange={next => { onChange?.(rows.find(r => r.id === next)); search(''); setPage(1); }}
      labelRender={() => value ? label(value) : ''}
      dropdownRender={menu => <>{menu}
        {total > limit && <div onMouseDown={event => event.preventDefault()}>
          <Pagination size="small" simple current={page} total={total} pageSize={limit}
            showSizeChanger={false} onChange={setPage} />
        </div>}
      </>} />
    {list.error && <Alert type="error" message={list.error} />}
  </>;
}

export function accountPayload(choice: unknown, current?: string | null) {
  const account = choice as Account;
  if (!account?.id || !account.code) throw new Error('请重新选择执行人');
  return { account_id: account.id, expected_assignee: current ?? null, code: account.code };
}
