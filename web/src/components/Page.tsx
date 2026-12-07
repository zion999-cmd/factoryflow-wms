import { Breadcrumb, Typography } from 'antd';
import type { ReactNode } from 'react';

export interface PageProps {
  title: string;
  breadcrumb?: string[];
  description?: string;
  extra?: ReactNode;
  children: ReactNode;
}

/** Every screen shares the same header shape: breadcrumb, title, optional actions. */
export function Page({ title, breadcrumb, description, extra, children }: PageProps) {
  return (
    <div className="ffwms-page">
      {breadcrumb && breadcrumb.length > 0 && (
        <Breadcrumb
          style={{ marginBottom: 8 }}
          items={breadcrumb.map((item) => ({ title: item }))}
        />
      )}
      <div className="ffwms-toolbar" style={{ justifyContent: 'space-between' }}>
        <div>
          <Typography.Title level={4} style={{ margin: 0 }}>
            {title}
          </Typography.Title>
          {description && (
            <Typography.Text type="secondary" style={{ fontSize: 13 }}>
              {description}
            </Typography.Text>
          )}
        </div>
        <div className="ffwms-toolbar">{extra}</div>
      </div>
      {children}
    </div>
  );
}
