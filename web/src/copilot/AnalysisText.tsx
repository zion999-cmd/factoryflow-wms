/** Model output stays inert text. Pair values with headers even on narrow screens. */
function cells(line: string) {
  return line.trim().slice(1,-1).split('|').map(value=>value.trim());
}

export function AnalysisText({ text }: { text: string }) {
  const lines=text.split('\n');
  const parts: React.ReactNode[]=[];
  const isRow=(line="")=>/^\s*\|.+\|\s*$/.test(line) && !line.includes('\\|');
  for(let i=0;i<lines.length;){
    const start=i;
    if(!isRow(lines[i])) {
      parts.push(lines[i++],i<lines.length?'\n':'');
      continue;
    }
    while(i<lines.length && isRow(lines[i])) i++;
    const group=lines.slice(start,i);
    const [headers=[],divider=[],...rows]=group.map(cells);
    if(!rows.length || headers.length<2 || headers.some(h=>!h) ||
       divider.length!==headers.length || !divider.every(d=>/^:?-{3,}:?$/.test(d)) ||
       rows.some(row=>row.length!==headers.length)){
      parts.push(group.join('\n'),i<lines.length?'\n':'');
      continue;
    }
    parts.push(<div key={start} className="analysisRows">
      {rows.map((row,r)=><dl key={r}>{row.map((value,c)=>
        <div key={c}><dt>{headers[c]}</dt><dd>{value}</dd></div>)}</dl>)}
    </div>);
  }
  return <>{parts}</>;
}
