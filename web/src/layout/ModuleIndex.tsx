import {useRef,useEffect,useState} from 'react';
import {Input, Menu, type InputRef} from 'antd';
import {SearchOutlined} from '@ant-design/icons';
import {useLocation,useNavigate} from 'react-router-dom';
import {useSession} from '../app/session-context';
import {workspaces} from './workspaces';
import {Identity} from './Identity';

export function ModuleIndex({close,focus}:{close:()=>void;focus:number}){
  const navigate=useNavigate();
  const {session}=useSession();
  const location=useLocation();
  const [term,setTerm]=useState('');
  const field=useRef<InputRef>(null);
  const groups=workspaces(session?.permissions??[],!!session?.global_scope,term);
  const matches=groups.flatMap(g=>g.items);
  const current=matches.find(i=>i.path===location.pathname+location.search)
    ??matches.find(i=>i.path===location.pathname)
    ??matches.find(i=>i.path!=='/'&&location.pathname.startsWith(i.path+'/'));
  useEffect(()=>{
    if(focus)field.current?.focus({cursor:'all'});
  },[focus]);
  function visit(path:string){
    setTerm('');close();navigate(path);
  }
  return <nav className="moduleIndex" aria-label="岗位导航">
    <div className="wordmark"><Identity/><span>FactoryFlow <small>WMS</small></span></div>
    <div className="moduleFilter">
      <Input ref={field} allowClear prefix={<SearchOutlined/>} aria-label="查找功能" value={term}
        placeholder="查找功能" suffix={!term&&<kbd>⌘ K</kbd>}
        onChange={e=>setTerm(e.target.value)}
        onKeyDown={e=>{
          if(e.nativeEvent.isComposing)return;
          if(e.key==='Escape'){setTerm('');field.current?.blur()}
          if(e.key==='Enter'&&term.trim()&&matches.length===1&&matches[0])visit(matches[0].path);
        }}/>
    </div>
    {matches.length?<Menu theme="dark" mode="inline" inlineIndent={20}
      selectedKeys={current?[current.path]:[]} onClick={({key})=>visit(key)}
      items={groups.map(g=>({type:'group',key:g.label,label:g.label,
        children:g.items.map(i=>({key:i.path,label:i.label}))}))}/>
    :<p role="status">当前岗位没有匹配的功能</p>}
  </nav>;
}
