import { describe,expect,it } from 'vitest';
import { connect,insert,type Graph,type Step } from './model';

const start:Step={id:'start',x:0,y:0,kind:'start',title:'开始'};
const sign:Step={id:'step',x:80,y:0,kind:'approval',title:'审批'};
const graph:Graph={nodes:[start,sign],edges:[{from:'start',port:'next',to:'step'}]};

describe('企业流程编辑',()=>{
  it('插入分支时保留旧路径，另一出口必须由实施人明确连接',()=>{
    const decision:Step={id:'risk',kind:'decision',x:20,y:0,title:'风险'};
    const draft=insert(graph,start,decision);
    expect(draft.edges).toEqual([{from:'start',port:'next',to:'risk'},{from:'risk',port:'yes',to:'step'}]);
    expect(graph.nodes).toEqual([start,sign]);
    expect(graph.edges).toEqual([{from:'start',port:'next',to:'step'}]);
  });
  it('改接或断开一个出口不能改变另一出口',()=>{
    const g=connect(graph,'risk','yes','step');
    const no=connect(g,'risk','no','check');
    const changed=connect(no,'risk','no','inspect');
    expect(changed.edges.slice(-2)).toEqual([{from:'risk',port:'yes',to:'step'},{from:'risk',port:'no',to:'inspect'}]);
    expect(connect(changed,'risk','no')).toEqual(g);
  });
});
