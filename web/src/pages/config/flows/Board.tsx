import { Button, Select, Slider, Space } from 'antd';
import type { ElementRef } from 'react';
import { useRef, useState } from 'react';
import { insert, kinds, type Graph, type Step, type Kind, type Topic } from './model';
import './board.css';

type Props={topic:Topic;graph:Graph;selected:Step;select:(s:string)=>void;path:string[];update:(g:Graph)=>void};
export function Board({topic,graph,selected,select,path,update}:Props) {
  const [scale,zoom]=useState(0.8);
  const [kind,choose]=useState<Kind>(topic==='receipt'?'suggest':'approval');
  const drag=useRef<{x:number;y:number;n:Step}|undefined>(undefined);
  const viewport=useRef<ElementRef<'div'>>(null);
  const width=Math.max(1200,...graph.nodes.map(n=>n.x+375));
  const height=Math.max(540,...graph.nodes.map(n=>n.y+170));
  const choices=(Object.keys(kinds) as Kind[]).filter(k=>!['start','end',topic==='receipt'?'approval':'suggest'].includes(k));
  function add() {
    const id='n'+crypto.randomUUID();
    const role=kind==='approval'||kind==='manual';
    const n:Step={id,title:kinds[kind],kind,x:selected.x,y:Math.min(10000,selected.y+120),
      ...(role?{seats:[],join:'all',minutes:60}:{}),
      ...(topic!=='receipt'&&['execute','wait'].includes(kind)?{target:graph.nodes.find(t=>t.kind===kind)?.target}:{})};
    while(graph.nodes.some(t=>Math.abs(n.x-t.x)<170 && Math.abs(n.y-t.y)<88)&&n.y<9850)n.y+=110;
    update(insert(graph,selected,n));select(id);
    window.requestAnimationFrame(()=>viewport.current?.scrollTo({left:Math.max(0,n.x*scale-90),top:Math.max(0,n.y*scale-140)}));
  }
  return <div style={{minWidth:0}}>
    <Space wrap style={{marginBottom:10}}>
      <Select aria-label="添加节点类型" value={kind} onChange={choose} style={{width:135}} options={choices.map(value=>({value,label:kinds[value]}))}/>
      <Button disabled={selected.kind==='end'||graph.nodes.length>=64} onClick={add}>在选中节点后插入</Button>
      <Slider aria-label="画布缩放" min={0.4} max={1.5} step={0.1} value={scale} style={{width:110}} onChange={zoom}/>
      <Button type="text" onClick={()=>zoom(1)}>{Math.round(scale*100)}%</Button>
    </Space>
    <div className="ff-flow-board" ref={viewport}>
      <div style={{width:width*scale,height:height*scale,overflow:'hidden'}}>
        <div style={{position:'relative',transform:'scale('+scale+')',transformOrigin:'0 0',width,height}}>
          <svg width={width} height={height} aria-hidden="true">
            <defs><marker id="ff-edge" markerWidth="7" markerHeight="7" refX="6" refY="3" orient="auto">
              <path d="M0,0 L6,3 L0,6 Z" fill="#637891"/></marker></defs>
            {graph.edges.map(e=>{
              const a=graph.nodes.find(n=>n.id===e.from);
              const b=graph.nodes.find(n=>n.id===e.to);
              if(!a||!b)return null;
              const x=a.x+164,y=a.y+(e.port==='yes'?18:e.port==='no'?57:38);
              const w=b.x-3,h=b.y+38;
              const d=Math.max(30,Math.abs(x-w)/2);
              return <g key={e.from+':'+e.port}>
                <path d={['M',x,y,'C',x+d,y,w-d,h,w,h].join(' ')} stroke="#637891" strokeWidth={2} fill="none" markerEnd="url(#ff-edge)"/>
                {e.port!=='next'&&<text x={x+4} y={y-5} fill="#30445e">{e.port==='yes'?'是':'否'}</text>}
              </g>;
            })}
          </svg>
          {graph.nodes.map(n=><button key={n.id} className="ff-flow-node" aria-pressed={n.id===selected.id}
            data-route={path.includes(n.id)} style={{left:n.x,top:n.y}} title={n.title} onClick={()=>select(n.id)}
            onPointerDown={e=>{if(e.button!==0)return;e.currentTarget.setPointerCapture(e.pointerId);
              drag.current={n,x:e.clientX,y:e.clientY};select(n.id);}}
            onPointerMove={e=>{
              const start=drag.current;if(!start||start.n.id!==n.id)return;
              const bound=(v:number)=>Math.max(0,Math.min(10000,Math.round(v)));
              const x=bound(start.n.x+(e.clientX-start.x)/scale);
              const y=bound(start.n.y+(e.clientY-start.y)/scale);
              if(n.x!==x||n.y!==y)update({...graph,nodes:graph.nodes.map(t=>t.id===n.id?{...t,x,y}:t)});
            }} onLostPointerCapture={()=>{drag.current=undefined;}}>
            <small>{kinds[n.kind]} {n.seats && ' · '+n.seats.length+' 岗位'}</small>
            <b>{n.title||'待命名'}</b>
          </button>)}
        </div>
      </div>
    </div>
  </div>;
}
