import { expect, test } from 'vitest';
import { parseFile, template } from './openingFile';

test('来源行和序列保留前导零，重量不经浮点转换', () => {
  const cells = ['0001','B','001','KG','0.1234','0','0','','','00099','','隔离','Q','','','','',''];
  const rows = parseFile('rows', '\uFEFF' + template('rows') + '\r\n' + cells.join('\t') + '\r\n');
  expect(rows[0]).toMatchObject({ line:'0001',sku:'001',qty:'0.1234',serial:'00099',quality:'QUARANTINE' });
});
test('列错位、编码错误和截断不能当作完整旧账', () => {
  for (const data of [template('rows'),template('controls'),template('controls')+'\nA\tEA\t2\t0',
    template('controls')+'\nA\tEA\t2\t0\t0'.repeat(2001)]) {
    expect(() => parseFile('controls', data)).toThrow();
  }
});
