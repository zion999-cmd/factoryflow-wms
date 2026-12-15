/** Business errors, network errors and "we do not know" are three different things. */
export type ApiFailureKind =
  | 'network' // the request never produced a response
  | 'auth' // 401/403: not signed in or not allowed
  | 'validation' // 400/409/422: the business refused this request
  | 'server' // 5xx: the server failed
  | 'unknown'; // anything else

export class ApiError extends Error {
  readonly kind: ApiFailureKind;
  readonly status: number;
  readonly code?: string;
  readonly traceId?: string;
  readonly retryable: boolean;
  /** the server's own refusal detail (e.g. `{reason: "confirmation_required"}`) */
  readonly details?: unknown;

  constructor(
    message: string,
    options: {
      kind: ApiFailureKind;
      status: number;
      code?: string;
      traceId?: string;
      retryable?: boolean;
      details?: unknown;
    },
  ) {
    super(message);
    this.name = 'ApiError';
    this.kind = options.kind;
    this.status = options.status;
    this.code = options.code;
    this.traceId = options.traceId;
    this.retryable = options.retryable ?? false;
    this.details = options.details;
  }

  /** A network failure is *not* a business failure: the outcome is unknown. */
  get outcomeUnknown(): boolean {
    return this.kind === 'network';
  }
}

export function classifyStatus(status: number): ApiFailureKind {
  if (status === 401 || status === 403) return 'auth';
  if (status === 400 || status === 404 || status === 409 || status === 422) return 'validation';
  if (status >= 500) return 'server';
  return 'unknown';
}

/** Human message in Chinese, never leaking internals. */
export function describeError(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.kind) {
      case 'network':
        return '网络中断，结果未确认：请先查询本次提交的结果，再决定是否重试。';
      case 'auth':
        return error.status === 401 ? '会话已失效，请重新登录。' : '没有权限执行该操作。';
      case 'validation':
        if (error.code === 'EQUIPMENT_RULE_VIOLATION') {
          return '容器或载具不符合要求，请核对混放规则、皮重、承重、容量和实际装载。';
        }
        return error.message;
      case 'server':
        // the reference is what support needs to find the request; it is a number the
        // operator can quote, not a stack trace
        return `系统暂时无法完成该操作（${error.status}）${
          error.traceId ? `。如需协助，请提供编号 ${error.traceId}` : ''}。`;
      default:
        return error.message;
    }
  }
  return error instanceof Error ? error.message : '未知错误';
}
