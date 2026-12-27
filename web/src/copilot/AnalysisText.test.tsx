import { render } from '@testing-library/react';
import { expect, test } from 'vitest';
import { AnalysisText } from './AnalysisText';

test('分析表格按实绩行对应列名，模型内容不会产生可交互元素',()=>{
  const text='查询结果\n| 物料 | 在库 | 预占 |\n|---|---:|---:|\n| 甲 | 6 | 0 |\n| <a>乙</a> | 6 | 2 |\n合计 12';
  const {container}=render(<AnalysisText text={text}/>);
  const rows=container.querySelectorAll('dl');
  expect(rows).toHaveLength(2);
  expect(Array.from(rows.item(1).querySelectorAll('dd'),x=>x.textContent)).toEqual(['<a>乙</a>','6','2']);
  expect(Array.from(rows.item(1).querySelectorAll('dt'),x=>x.textContent)).toEqual(['物料','在库','预占']);
  expect(container.querySelector('a')).toBeNull();
  expect(container.textContent).toContain('合计 12');
});

test('尚未流完或列数不符时保留文本',()=>{
  for(const text of ['|甲|乙|\n|---|---|','|甲|乙|\n|---|---|\n|X|','|甲|乙|\n|---|---|\n|X|Y']){
    expect(render(<AnalysisText text={text}/>).container.textContent).toBe(text);
  }
});
