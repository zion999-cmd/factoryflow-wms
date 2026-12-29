import { Alert, Button, Card, Form, Input, Typography } from 'antd';
import { useState } from 'react';
import { useSession } from '../app/session-context';
import { describeError } from '../api/errors';
import { t } from '../i18n';

import {Identity} from '../layout/Identity';

interface LoginForm {
  code: string;
  password: string;
}

export function LoginPage() {
  const { signIn, loading } = useSession();
  const [error, setError] = useState<string | null>(null);

  return (
    <div className="entryScreen">
      <Card className="entryForm" variant="outlined">
        <Identity/>
        <Typography.Title level={4} style={{ marginTop: 14, fontSize:24 }}>
          {t('app.name')}
        </Typography.Title>
        <Typography.Paragraph type="secondary" style={{ fontSize: 13 }}>
          {t('app.tagline')} · 使用岗位账号登录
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
            <Input autoComplete="username" placeholder="输入登录账号" />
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
