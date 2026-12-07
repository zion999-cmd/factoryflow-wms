import { Alert, Button, Card, Form, Input, Typography } from 'antd';
import { useState } from 'react';
import { useSession } from '../app/session-context';
import { describeError } from '../api/errors';
import { t } from '../i18n';

interface LoginForm {
  code: string;
  password: string;
}

export function LoginPage() {
  const { signIn, loading } = useSession();
  const [error, setError] = useState<string | null>(null);

  return (
    <div
      style={{
        minHeight: '100vh',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        background: '#f5f6f8',
      }}
    >
      <Card style={{ width: 380 }} variant="outlined">
        <Typography.Title level={4} style={{ marginTop: 0 }}>
          {t('app.name')}
        </Typography.Title>
        <Typography.Paragraph type="secondary" style={{ fontSize: 13 }}>
          {t('app.tagline')} · 使用你在系统中被授予的账号登录。权限与业务作用域由服务端决定。
        </Typography.Paragraph>
        {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}
        <Form<LoginForm>
          layout="vertical"
          onFinish={async (values) => {
            setError(null);
            try {
              await signIn(values.code.trim(), values.password);
            } catch (cause) {
              setError(describeError(cause));
            }
          }}
        >
          <Form.Item name="code" label={t('auth.code')} rules={[{ required: true }]}>
            <Input autoComplete="username" placeholder="例如 admin" />
          </Form.Item>
          <Form.Item name="password" label={t('auth.password')} rules={[{ required: true }]}>
            <Input.Password autoComplete="current-password" />
          </Form.Item>
          <Button type="primary" htmlType="submit" block loading={loading}>
            {t('auth.login')}
          </Button>
        </Form>
      </Card>
    </div>
  );
}
