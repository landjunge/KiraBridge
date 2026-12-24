"""Conservative proof for a Claude single-line composer scrolled by soft wrapping.

A visible suffix is never permission to submit. A head view and a tail view must
cover all rows with a consistent overlap, exact hidden-row counts and unchanged
permission mode. Unsupported renderings remain unverified.
"""

import json

from ._legacy_readiness import _DIALOG

CLIPPED_SOURCE = r"""
function clippedView(screen, side) {
 const rows=screen.replace(/\r\n/g,'\n').split('\n');
 const plain=/^[ \t]*─{3,}[ \t]*$/;
 const up=/^[ \t]*─{3,} ↑ ([1-9][0-9]*) more ─+[ \t]*$/;
 const down=/^[ \t]*─{3,} ↓ ([1-9][0-9]*) more ─+[ \t]*$/;
 let end=-1;
 for(let i=rows.length-1;i>=0;i--){
  if((side==='tail'?plain:down).test(rows[i])){end=i;break;}
 }
 if(end<2)return null;
 let start=end-1;
 while(start>=0&&!plain.test(rows[start])&&!up.test(rows[start])&&!down.test(rows[start]))start--;
 if(start<0)return null;
 const marker=side==='tail'?up.exec(rows[start]):down.exec(rows[end]);
 if(!marker||(side==='head'&&!plain.test(rows[start])))return null;
 const hidden=Number(marker[1]);
 if(!Number.isSafeInteger(hidden)||hidden>256)return null;
 const body=rows.slice(start+1,end);
 const footer=rows.slice(end+1);
 // Never accept a prior view left in terminal scrollback as the current input.
 if(footer.some(line=>plain.test(line)||up.test(line)||down.test(line)||
    /^\s*❯(?:[ \u00a0]|$)/.test(line)))return null;
 // Permission modes and overlays must not change during the proof.
 const mode=footer.find(line=>/^[ \t]*(?:⏵⏵|⏸) /.test(line));
 const modal=new RegExp(__DIALOG__,'im');
 const pre=rows.slice(0,start).join('\n').trimEnd().split(/\n[ \t]*\n/).pop();
 if(!mode||modal.test(pre)||modal.test(footer.join('\n'))||
    footer.some(line=>/esc to interrupt/i.test(line)))return null;
 const stable=mode.trim().split(' · ')[0].replace(' (shift+tab to cycle)','');
 if(!body.length||body.some((line,i)=>
    !(side==='head'&&i===0?/^\s*❯[ \u00a0]/:/^  \S|^ {2,}\S/).test(line)))return null;
 const content=body.map((line,i)=>(side==='head'&&i===0?
    line.replace(/^\s*❯[ \u00a0]/,''):line.slice(2)).trimEnd());
 if(content.some(line=>!line||/[\x00-\x1f\x7f]/.test(line)))return null;
 return {side,hidden,rows:content,mode:stable};
}
function clippedPayloadMatches(rows,payload){
 // Single-line literal only. At a soft-wrap boundary the renderer can omit
 // one separating space, but words and whitespace inside each row must match.
 if(!payload||payload!==payload.trim()||/[\r\n\t]/.test(payload))return false;
 let positions=[0];
 for(let i=0;i<rows.length;i++){
  const next=[];
  for(const p of positions){
   for(const at of (i&&payload[p]===' '?[p,p+1]:[p])){
    if(payload.startsWith(rows[i],at))next.push(at+rows[i].length);
   }
  }
  positions=[...new Set(next)];
  if(!positions.length||positions.length>32)return false;
 }
 return positions.includes(payload.length);
}
function clippedTailCandidate(screen,payload){
 const tail=clippedView(screen,'tail');
 if(!tail||!payload||payload!==payload.trim()||/[\r\n\t]/.test(payload))return false;
 // This is only a candidate, never proof. Check the visible suffix's chars.
 const compact=s=>s.replace(/\s+/g,'');
 return compact(payload).endsWith(compact(tail.rows.join(''))) &&
        compact(payload).length>compact(tail.rows.join('')).length;
}
function clippedProves(headScreen,tailScreen,payload){
 const head=clippedView(headScreen,'head'),tail=clippedView(tailScreen,'tail');
 if(!head||!tail||head.mode!==tail.mode)return false;
 const total=head.rows.length+head.hidden;
 if(total!==tail.rows.length+tail.hidden||tail.hidden>=head.rows.length)return false;
 const overlap=head.rows.length-tail.hidden;
 if(overlap>tail.rows.length)return false;
 for(let i=0;i<overlap;i++){
  if(head.rows[tail.hidden+i]!==tail.rows[i])return false;
 }
 return clippedPayloadMatches(head.rows.concat(tail.rows.slice(overlap)),payload);
}
""".replace("__DIALOG__", json.dumps(_DIALOG.pattern))
