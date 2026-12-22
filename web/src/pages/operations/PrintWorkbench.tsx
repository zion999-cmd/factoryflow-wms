/// <reference types="vite/client" />
import { Alert, Button, Card, Col, Input, QRCode, Row, Select, Space, Table, Typography } from 'antd';
import { useRef, useState, type ElementRef } from 'react';
import { useSession } from '../../app/session-context';
import { useSubmission } from '../../api/submission';
import { describeError } from '../../api/errors';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { stateLabel } from '../../components/StatusTag';
import './printing.css';
import sheetStyles from './printing.css?inline';

const types = ([
  ['location', '库位标签', 'masterdata.read'], ['product', '物料标签', 'masterdata.read'],
  ['hu', '装载单元标签', 'stock.read'], ['carrier', '载具标签', 'stock.read'],
  ['package', '包装标签', 'outbound.read'], ['task', '拣货与作业单', 'task.read'],
  ['receipt', '收货单', 'inbound.read'], ['shipment', '发运单', 'outbound.read'],
  ['count', '盲盘单', 'count.read'],
] as const).map(([value, label, permission]) => ({ value, label, permission }));

type Source = { id: number; code: string; name?: string };
type Sheet = Source & { scan: string; digest: string; lines: string[][]; warehouse: string;
  kind: string; previous: number; state?: string };
type View = { warehouse_id: number; kind: string };

export function PrintWorkbench() {
  const { scope, scopeGeneration, can } = useSession();
  const options = types.filter(o => can(o.permission));
  const [kind, choose] = useState(options[0]?.value);
  const choice = options.find(item => item.value === kind) ?? options[0];
  if (!scope.warehouseId || !choice) return <Alert message="请先选择有权限的仓库。" />;
  return <>
    <Space wrap style={{ marginBottom: 16 }}>
      <Typography.Text strong>打印内容</Typography.Text>
      <Select aria-label="打印内容" options={options} value={choice.value} onChange={choose} style={{ width: 180 }} />
      <Typography.Text type="secondary">按业务编号检索，或选择标签类型后用扫码枪输入并回车。</Typography.Text>
    </Space>
    <Sources key={[scopeGeneration, scope.warehouseId, choice.value].join('-')}
      view={{ warehouse_id: scope.warehouseId, kind: choice.value }} title={choice.label} />
  </>;
}

function Sources({ view, title }: { view: View; title: string }) {
  const [filters, update] = useState({ search: '', offset: 0, limit: 10 });
  const [id, select] = useState<number>();
  const list = useCapabilityRead<{ rows: Source[]; total: number }>('CAP-OPS-001', { ...view, ...filters });
  return <Row gutter={[16, 16]}>
    <Col xs={24} xl={10}>
      <Card title="查找业务对象" size="small">
        <Input.Search allowClear placeholder="扫码或输入业务编号" enterButton="查询"
          onSearch={search => { select(undefined); update({ ...filters, search: search.trim(), offset: 0 }); }} />
        {list.error && <Alert type="error" message={list.error} />}
        <Table<Source> rowKey="id" size="small" loading={list.loading} dataSource={list.data?.rows ?? []}
          pagination={{ current: filters.offset / filters.limit + 1, total: list.data?.total ?? 0,
            pageSize: filters.limit, showSizeChanger: false, onChange: page => {
              select(undefined); update({ ...filters, offset: (page - 1) * filters.limit });
            } }}
          columns={[
            { title: '业务编号', dataIndex: 'code', render: (code, row) => <>{code}
              {row.name && <div><Typography.Text type="secondary">{row.name}</Typography.Text></div>}</> },
            { title: '操作', width: 80, render: (_, row) => <Button size="small"
              onClick={() => select(row.id)}>预览</Button> },
          ]} />
      </Card>
    </Col>
    <Col xs={24} xl={14}>
      {id ? <Preview key={id} view={view} id={id} title={title} /> :
        <Alert showIcon message="选择一项预览。打印前请核对仓库、编号及业务内容。" />}
    </Col>
  </Row>;
}

function Preview({ view, id, title }: { view: View; id: number; title: string }) {
  const { can } = useSession();
  const [reason, setReason] = useState('');
  const [notice, show] = useState<{ type: 'error' | 'warning' | 'info'; message: string }>();
  const { write, busy } = useSubmission();
  const source = useCapabilityRead<{ rows: Sheet[] }>('CAP-OPS-001', { ...view, object_id: id });
  const sheet = source.data?.rows[0];
  const paper = useRef<ElementRef<'article'>>(null);
  const request = async () => {
    if (!sheet || !paper.current || busy) return;
    show(undefined);
    const result = await write('CAP-OPS-002', { ...view, object_id: id, digest: sheet.digest, reason: reason.trim() });
    if (result.kind === 'refused') {
      show({ type: 'error', message: describeError(result.error) });
      return;
    }
    if (result.kind !== 'done') {
      show({ type: 'warning', message: '尚未确认本次登记，请在提交记录核对。未再次调用打印机。' });
      return;
    }
    const receipt = result.record.result as { digest: string; ordinal: number; requested: boolean };
    if (!paper.current || paper.current.dataset.digest !== receipt.digest || !receipt.requested) return;
    // A job gets a separate document so page chrome and other business data
    // never enter the print layout. Clone rendered nodes, never interpolate HTML.
    const frame = document.createElement('iframe');
    frame.title = '本次打印内容';
    frame.style.cssText = 'position:fixed;width:1px;height:1px;left:-10000px;top:0;border:none';
    document.body.append(frame);
    let opened = false;
    try {
      const job = frame.contentDocument;
      if (!job || !frame.contentWindow) throw new Error('print unavailable');
      const style = job.createElement('style');
      style.textContent = sheetStyles;
      job.head.append(style);
      job.title = sheet.code;
      const copy = paper.current.cloneNode(true) as ElementRef<'article'>;
      copy.classList.add('ff-print-job');
      job.body.append(copy);
      frame.contentWindow.addEventListener('beforeprint', () => { opened = true; }, { once: true });
      frame.contentWindow.print();
    } catch {
      opened = false;
    } finally {
      frame.remove();
      show(opened ? { type: 'info', message: '已打开打印流程。请核对实际出纸情况，缺失时按原因补打。' }
        : { type: 'warning', message: '已登记，但未确认浏览器打开打印流程。请检查浏览器设置及打印设备后再补打。' });
      setReason('');
      void source.reload();
    }
  };
  return <Card title="核对打印内容" size="small" extra={<Button size="small" loading={source.loading}
    disabled={busy} onClick={() => void source.reload()}>刷新预览</Button>}>
    {source.error && <Alert type="error" message={source.error} />}
    {sheet && <>
      <article className="ff-print-sheet" data-digest={sheet.digest} ref={paper}>
        <header>
          <div>
            <div>{title} · {sheet.warehouse}</div>
            <h2>{sheet.code}</h2>
            <div>{sheet.state && stateLabel(sheet.state)} {sheet.previous ? '补打' : '首印'} · 第 {sheet.previous + 1} 次请求</div>
          </div>
          <QRCode bordered={false} type="svg" size={158} value={sheet.scan} />
        </header>
        <table><tbody>{sheet.lines.map((line, i) =>
          <tr key={i}>{line.map((value, j) => <td key={j}>{value}</td>)}</tr>)}</tbody></table>
      </article>
      {can('task.print') ? <Space.Compact style={{ width: '100%', marginBlock: 14 }}>
        <Input value={reason} onChange={e => setReason(e.target.value)} maxLength={160}
          placeholder={sheet.previous ? '填写补打原因' : '填写打印用途'} />
        <Button type="primary" loading={busy} disabled={source.loading || !reason.trim()}
          onClick={() => void request()}>{sheet.previous ? '登记并补打' : '登记并打印'}</Button>
      </Space.Compact> : <Alert message="当前岗位仅可预览，打印需另行授权。" />}
    </>}
    {notice && <Alert {...notice} showIcon />}
  </Card>;
}
