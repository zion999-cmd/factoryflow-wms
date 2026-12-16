export const followUpReasons: Record<string, string> = {
  customer: '客户要求暂缓', material: '缺料', quality: '质量待处理', transport: '运输延误',
  operations: '仓内作业待处理', other: '其他', resolved: '已解除',
};

export const reasonOptions = (current: string | null) => Object.entries(followUpReasons)
  .filter(([value]) => value !== 'resolved' || !!current)
  .map(([value, label]) => ({ value, label }));

export function duration(seconds: number | null) {
  if (seconds === null) return '无占用';
  if (seconds < 60) return '不足 1 分钟';
  const minutes = Math.floor(seconds / 60);
  return (minutes >= 60 ? Math.floor(minutes / 60) + ' 小时 ' : '') + minutes % 60 + ' 分钟';
}
