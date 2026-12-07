import { Alert, Button, Card, Form, Input, message } from 'antd';
import { useState } from 'react';
import { useSession } from '../../app/session-context';
import { changePassword } from '../../api/client';
import { describeError } from '../../api/errors';
import { Page } from '../../components/Page';

export function PasswordPage() {
  const { token, signOut } = useSession();
  const [error, setError] = useState<string | null>(null);

  return (
    <Page title="修改密码" breadcrumb={['账号', '修改密码']}>
      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}
      <Card variant="outlined" style={{ maxWidth: 420 }}>
        <Form layout="vertical" onFinish={async (values: { current: string; next: string }) => {
          setError(null);
          try {
            await changePassword(token, values.current, values.next);
            message.success('密码已修改，所有会话已失效，请重新登录');
            await signOut();
          } catch (cause) {
            setError(describeError(cause));
          }
        }}>
          <Form.Item name="current" label="当前密码" rules={[{ required: true }]}>
            <Input.Password autoComplete="current-password" />
          </Form.Item>
          <Form.Item name="next" label="新密码（至少 8 位）"
            rules={[{ required: true, min: 8 }]}>
            <Input.Password autoComplete="new-password" />
          </Form.Item>
          <Button type="primary" htmlType="submit">保存</Button>
        </Form>
      </Card>
    </Page>
  );
}
