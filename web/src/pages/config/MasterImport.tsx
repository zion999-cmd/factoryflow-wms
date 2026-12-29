import { Alert, Button, Card, Select, Space, Table, Tag, Typography } from 'antd';
import { useState } from 'react';
import { invokeRead } from '../../api/commands';
import { useSubmission } from '../../api/submission';
import { describeError } from '../../api/errors';
import type { ImportPreview } from '../../api/config';
import { fileToBase64, saveBlob } from '../../api/workbook';
import { useSession } from '../../app/session-context';
import { ObjectPicker } from '../../components/console/ObjectPicker';

type Batch = ImportPreview & { input_rows: Record<string, unknown>[] };
const datasets = { product: '物料', partner: '业务伙伴', category: '物料分类', uom: '计量单位' };
const labels = { create: '新增', update: '更新', invalid: '无效', conflict: '冲突' };

export function MasterImport({ onDone, dictionary }: {
  onDone: () => Promise<void>; dictionary?: { code:string; name:string };
}) {
  const { session, can, token, scope } = useSession();
  const submit = useSubmission();
  const [choice, setDataset] = useState<keyof typeof datasets>('product');
  const dataset = dictionary?.code ?? choice;
  const [owner, setOwner] = useState<number | null>(scope.ownerId);
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<Batch>();
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const shared = !!dictionary || dataset === 'uom' || dataset === 'category';
  const reset = () => { setPreview(undefined); setError(''); setNotice(''); };

  async function run(action: () => Promise<void>) {
    setBusy(true);
    reset();
    try { await action(); }
    catch (cause) { setError(describeError(cause)); }
    finally { setBusy(false); }
  }
  async function download() {
    const file = await invokeRead<{ workbook: string }>(token, 'CAP-CFG-008', { dataset, template: true });
    saveBlob(file.result.workbook, (dictionary?.name ?? datasets[choice]) + '导入模板.xlsx');
  }
  async function inspect(file: File) {
    if (file.size > 1024 * 1024) { setError('文件超过 1 MiB，请拆分后预览。'); return; }
    const answer = await invokeRead<Batch>(token, 'CAP-CFG-008', {
      dataset, workbook: await fileToBase64(file), ...(!shared && { owner_id: owner }),
    });
    setPreview(answer.result);
  }
  async function apply() {
    if (!preview) return;
    const response = await submit.write('CAP-CFG-009', {
      dataset, rows: preview.input_rows, expected_digest: preview.digest,
    });
    if (response.kind === 'refused') { setError(describeError(response.error)); return; }
    if (response.kind !== 'done') {
      setError('提交结果待核实，请到提交记录查询，勿重复导入。');
      return;
    }
    const result = response.record.result as { created: number; updated: number };
    setNotice(`已导入，新增 ${result.created} 条，更新 ${result.updated} 条。`);
    await onDone();
  }
  return <Card size="small" title="主数据批量导入" style={{ marginBottom: 12 }}>
    <Space direction="vertical" style={{ width: '100%' }}>
      <Typography.Text type="secondary">
        单表 Excel，最多 500 行。编码列使用文本。更新已有记录请明确填“是”，空白字段保留原值。
        {dataset === 'partner' && '角色填写 SUPPLIER、CUSTOMER 或 CARRIER，多项用英文逗号分隔。'}
      </Typography.Text>
      <Space wrap>
        {dictionary ? <strong>导入至 {dictionary.name}</strong> :
        <Select aria-label="导入类型" value={choice} disabled={busy} style={{ width: 130 }}
          options={Object.entries(datasets).filter(([key]) =>
            ['product', 'partner'].includes(key) || (can('config.manage') && session?.global_scope))
            .map(([value, label]) => ({ value, label }))}
          onChange={(next) => { setDataset(next); reset(); }} />}
        {!shared && <ObjectPicker kind="owner" placeholder="选择导入货主" value={owner}
          disabled={busy || !!scope.ownerId} style={{ width: 240 }}
          onChange={(id) => { setOwner(id); reset(); }} />}
        <Button disabled={busy} onClick={() => void run(download)}>下载导入模板</Button>
        <input aria-label="选择导入工作簿" type="file" accept=".xlsx" disabled={busy || (!shared && !owner)}
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = '';
            if (file) void run(() => inspect(file));
          }} />
      </Space>
      {busy && <Typography.Text>正在处理，请稍候…</Typography.Text>}
      {error && <Alert showIcon type="warning" message={error} />}
      {notice && <Alert showIcon type="success" message={notice} />}
      {preview && <>
        <Space wrap>
          <strong>预览共 {preview.summary.total} 条</strong>
          <span>新增 {preview.summary.create} · 更新 {preview.summary.update} · 冲突 {preview.summary.conflict} · 无效 {preview.summary.invalid}</span>
          <Button type="primary" disabled={!!(preview.summary.invalid || preview.summary.conflict)}
            onClick={() => void run(apply)}>确认整批导入</Button>
        </Space>
        <Table rowKey="row" size="small" pagination={{ pageSize: 15, hideOnSinglePage: true }}
          dataSource={preview.rows} columns={[
            { title: '序号', dataIndex: 'row' },
            { title: '编码', render: (_, r) => String(preview.input_rows[r.row - 1]?.code ?? '—') },
            { title: '名称', render: (_, r) => String(preview.input_rows[r.row - 1]?.name ?? '—') },
            { title: '判定', render: (_, r) => <Tag>{labels[r.action]}</Tag> },
            { title: '核对说明', render: (_, r) => r.reason || '可导入' },
          ]} />
      </>}
    </Space>
  </Card>;
}
