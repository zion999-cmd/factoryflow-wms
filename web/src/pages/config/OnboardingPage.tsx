/**
 * Warehouse onboarding (P0007): initialisation templates and the readiness check.
 *
 * The screen is honest about what a template does: it creates functional **zones** only. Real
 * locations, capacity and stock come from the Designer and from real business operations. The
 * check panel answers "can this warehouse operate yet?" with blockers and warnings instead of a
 * green badge, and it never fills a physical fact that nobody measured.
 */
import { Alert, Button, Card, Select, Space, Table, Tag, Typography, message } from 'antd';
import { useEffect, useState } from 'react';
import { MasterImport } from './MasterImport';
import { Page } from '../../components/Page';
import { useSession } from '../../app/session-context';
import { useSubmission } from '../../api/submission';
import { describeError } from '../../api/errors';
import {
  checkWarehouse, loadTemplates, previewTemplate,
  type OnboardingTemplate, type TemplatePreview, type WarehouseCheckReport,
} from '../../api/config';
import { grantRole, listPrincipals, listRoles, type PrincipalRow, type RoleRow }
  from '../../api/client';

const STATUS_LABEL: Record<string, { text: string; colour: string }> = {
  pass: { text: '通过', colour: 'green' },
  warning: { text: '警告', colour: 'gold' },
  unknown: { text: '未知', colour: 'orange' },
  not_applicable: { text: '不适用', colour: 'default' },
  blocker: { text: '阻断', colour: 'red' },
};

export function OnboardingPage() {
  const { token, session, scope, warehouses } = useSession();
  const submit = useSubmission();
  const canApply = (session?.permissions ?? []).includes('config.manage');
  const [templates, setTemplates] = useState<OnboardingTemplate[]>([]);
  const [templateCode, setTemplateCode] = useState<string | null>(null);
  const [preview, setPreview] = useState<TemplatePreview | null>(null);
  const [report, setReport] = useState<WarehouseCheckReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const warehouseId = scope.warehouseId;

  useEffect(() => {
    if (!token) return;
    void loadTemplates(token)
      .then((result) => {
        setTemplates(result.result.templates);
        setTemplateCode(result.result.templates[0]?.code ?? null);
      })
      .catch((cause) => setError(describeError(cause)));
  }, [token]);

  useEffect(() => {
    setPreview(null);
    if (!token || !warehouseId) { setReport(null); return; }
    void checkWarehouse(token, warehouseId, scope.ownerId)
      .then((result) => setReport(result.result))
      .catch((cause) => setError(describeError(cause)));
  }, [token, warehouseId, scope.ownerId]);

  const runPreview = async () => {
    if (!token || !warehouseId || !templateCode) return;
    setBusy(true);
    try {
      const result = await previewTemplate(token, templateCode, warehouseId);
      setPreview(result.result);
      setError(null);
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  };

  const apply = async () => {
    if (!preview || preview.warehouse.id !== warehouseId || preview.template.code !== templateCode) return;
    const outcome = await submit.write('CAP-CFG-006', {
      template_code: preview.template.code, warehouse_id: preview.warehouse.id,
      expected_digest: preview.digest, area_codes: preview.objects.map((item) => item.code),
    });
    if (outcome.kind === 'duplicate') {
      message.info('正在提交，请等待原操作结果。');
      return;
    }
    if (outcome.kind === 'done') {
      message.success('已按预览创建功能区：已完成');
      setPreview(null);
      if (token && warehouseId) {
        const result = await checkWarehouse(token, warehouseId, scope.ownerId);
        setReport(result.result);
      }
      return;
    }
    if (outcome.kind === 'refused') message.error(describeError(outcome.error));
  };

  const current = templates.find((item) => item.code === templateCode);

  // ---- ④ 岗位授权: the same roles and principals the system-management page uses. The wizard
  // guides the step; it does not build a second IAM.
  const canAdmin = (session?.permissions ?? []).includes('admin.identity');
  const [principals, setPrincipals] = useState<PrincipalRow[]>([]);
  const [roles, setRoles] = useState<RoleRow[]>([]);
  const [assignee, setAssignee] = useState<string | null>(null);
  const [assignRoleCode, setAssignRoleCode] = useState<string | null>(null);

  useEffect(() => {
    if (!token || !canAdmin) return;
    void listPrincipals(token).then(setPrincipals).catch(() => setPrincipals([]));
    void listRoles(token).then(setRoles).catch(() => setRoles([]));
  }, [token, canAdmin]);

  const refreshReport = async () => {
    if (!token || !warehouseId) return;
    try {
      const result = await checkWarehouse(token, warehouseId, scope.ownerId);
      setReport(result.result);
    } catch (cause) {
      setError(describeError(cause));
    }
  };

  const grant = async () => {
    if (!token || !assignee || !assignRoleCode) return;
    try {
      await grantRole(token, assignee, assignRoleCode);
      message.success('岗位授权：已完成');
      setPrincipals(await listPrincipals(token));
      await refreshReport();
    } catch (cause) {
      message.error(describeError(cause));
    }
  };

  return (
    <Page title="初始化向导" breadcrumb={['基础配置', '初始化向导']}
      description="按仓库建立功能区结构，并在开始运营前检查配置完整性。模板只建立库区；真实库位、容量与库存仍由仓库设计器和实际业务产生。">
      {error && <Alert type="warning" showIcon message={error} style={{ marginBottom: 12 }} />}
      {!warehouseId && (
        <Alert type="info" showIcon style={{ marginBottom: 12 }}
          message="请先在页面顶部选择仓库" description="初始化模板与配置检查都针对具体仓库。" />
      )}

      <Card size="small" title="① 选择结构模板" style={{ marginBottom: 12 }}>
        <Space wrap align="start">
          <Select style={{ width: 260 }} value={templateCode ?? undefined}
            placeholder="选择模板" onChange={(code) => { setPreview(null); setTemplateCode(code); }}
            options={templates.map((item) => ({ value: item.code, label: item.name }))} />
          <Button type="primary" loading={busy} disabled={!warehouseId || !templateCode}
            onClick={() => void runPreview()}>预览变更</Button>
        </Space>
        {current && (
          <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginTop: 8 }}>
            {current.description}
          </Typography.Paragraph>
        )}
      </Card>

      {preview && preview.warehouse.id === warehouseId && preview.template.code === templateCode && (
        <Card size="small" title="② 预览结果" style={{ marginBottom: 12 }}
          extra={<Button type="primary" disabled={!canApply || preview.conflicts.length > 0}
            onClick={() => void apply()}>应用（需全局配置权限）</Button>}>
          {preview.conflicts.length > 0 && (
            <Alert type="error" showIcon style={{ marginBottom: 8 }}
              message="与现有配置冲突，未应用"
              description={preview.conflicts.map((item) =>
                `${item.area}：${item.reason}`).join('；')} />
          )}
          <Table size="small" rowKey={(row) => `${row.entity}:${row.code}`}
            pagination={false} dataSource={preview.objects}
            columns={[
              { title: '功能区', dataIndex: 'name', width: 180 },
              { title: '代码', dataIndex: 'code', width: 160 },
              { title: '类型', dataIndex: 'kind', width: 140 },
              { title: '处理', dataIndex: 'action', width: 120,
                render: (value: string) => <Tag color={value === 'create' ? 'blue' : 'default'}>
                  {value === 'create' ? '将创建' : '已存在'}</Tag> },
            ]} />
          {!canApply && (
            <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginTop: 8 }}>
              应用模板需要共享配置权限；预览不写入任何数据。
            </Typography.Paragraph>
          )}
        </Card>
      )}

      {session?.permissions.includes('masterdata.write') && (
        <MasterImport key={scope.ownerId ?? 'all'} onDone={refreshReport} />
      )}

      <Card size="small" title="③ 岗位授权" style={{ marginBottom: 12 }}>
        <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
          仓库要能运作，必须有人被授权收货、上架、维护配置和处理审批。这里只做引导，
          角色与账号仍在「系统管理」中维护，不另设一套账号体系。
        </Typography.Paragraph>
        {!canAdmin && (
          <Alert type="info" showIcon
            message="当前账号没有身份管理权限"
            description="请由平台管理员在「系统管理」中完成岗位授权，完成后回到本页重新检查。" />
        )}
        {canAdmin && (
          <Space wrap>
            <Select style={{ width: 220 }} placeholder="选择账号" value={assignee ?? undefined}
              showSearch optionFilterProp="label" onChange={setAssignee}
              options={principals.map((row) => ({
                value: row.code, label: `${row.code}${row.display_name ? ` · ${row.display_name}` : ''}`,
              }))} />
            <Select style={{ width: 220 }} placeholder="选择岗位角色"
              value={assignRoleCode ?? undefined} onChange={setAssignRoleCode}
              options={roles.filter((row) => row.active).map((row) => ({
                value: row.code, label: `${row.code} · ${row.name}`,
              }))} />
            <Button type="primary" disabled={!assignee || !assignRoleCode}
              onClick={() => void grant()}>授权</Button>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              授权后下方检查会重新判定岗位是否齐备。
            </Typography.Text>
          </Space>
        )}
      </Card>

      <Card size="small" title="④ 上线前配置检查"
        extra={report && (
          <Tag color={report.summary.ready ? 'green' : 'red'}>
            {report.summary.ready ? '可以开始运营'
              : `${report.summary.blockers} 项阻断`}
          </Tag>
        )}>
        {!report && <Typography.Text type="secondary">选择仓库后显示检查结果。</Typography.Text>}
        {report && (
          <>
            <Table size="small" rowKey="code" pagination={false} dataSource={report.checks}
              columns={[
                { title: '检查项', dataIndex: 'name', width: 180 },
                { title: '结果', dataIndex: 'status', width: 100,
                  render: (value: string) => {
                    const meta = STATUS_LABEL[value] ?? { text: value, colour: 'default' };
                    return <Tag color={meta.colour}>{meta.text}</Tag>;
                  } },
                { title: '说明', dataIndex: 'detail' },
                { title: '处理方向', dataIndex: 'fix',
                  render: (value: string | null) => value ?? '—' },
              ]} />
            <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginTop: 8 }}>
              检查只读取现有事实：物理容量未知时显示"未知"而不是填 0；没有库位的仓库不能开始运营。
            </Typography.Paragraph>
          </>
        )}
        <Space style={{ marginTop: 8 }}>
          <Typography.Text type="secondary">
            当前仓库：{warehouses.find((row) => row.id === warehouseId)?.name ?? '未选择'}
          </Typography.Text>
          <Button size="small" disabled={!warehouseId} onClick={() => {
            if (!token || !warehouseId) return;
            void checkWarehouse(token, warehouseId, scope.ownerId)
              .then((result) => setReport(result.result))
              .catch((cause) => setError(describeError(cause)));
          }}>重新检查</Button>
        </Space>
      </Card>
    </Page>
  );
}
