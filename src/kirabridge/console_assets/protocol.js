"use strict";
const $=id=>document.getElementById(id);let entries=[],last=0,paused=false,loading=false;
let logState={kind:"loading"},lastObservedAt=null,renderedErrorSignature=null;
const NAMES={de:{local:"Du",chatgpt:"Kira · ChatGPT",grok_app:"Grok Chat",codex:"Codex",grok:"Grok Build (CLI)"},en:{local:"You",chatgpt:"Kira · ChatGPT",grok_app:"Grok Chat",codex:"Codex",grok:"Grok Build (CLI)"}};
const TEXT={
  de:{pause:"Anhalten",resume:"Fortsetzen",filterLabel:"Protokoll filtern",filterAll:"Alles",filterMessages:"Kommunikation",filterTerminal:"Terminal & Antworten",filterErrors:"Fehler",loading:"Wird geladen …",paused:"Angehalten",live:"Live",checkedAt:"geprüft um",unauthorized:"Bitte das Protokoll aus der angemeldeten KiraBridge öffnen.",outputUnavailable:"Gespeicherte Ausgabe nicht verfügbar. Der Auftragsstatus bleibt erhalten.",outputTruncated:"Die gespeicherte Ausgabe ist durch das Speicherlimit gekürzt.",networkError:"Verbindung zum Protokoll fehlgeschlagen.",retry:"Erneut versuchen",fieldHandoff:"Übergabe",fieldInput:"Eingabe",fieldResult:"Ergebnis",fieldError:"Fehler",fieldEvidence:"Belege",emptyLog:"Noch keine Einträge.",emptyFilter:"Keine Einträge für diesen Filter."},
  en:{pause:"Pause",resume:"Resume",filterLabel:"Filter log",filterAll:"All",filterMessages:"Messages",filterTerminal:"Terminal & replies",filterErrors:"Errors",loading:"Loading …",paused:"Paused",live:"Live",checkedAt:"checked at",unauthorized:"Please open the activity log from a signed-in KiraBridge.",outputUnavailable:"Stored output not available. The job status is preserved.",outputTruncated:"The stored output was shortened by the storage limit.",networkError:"Connection to the activity log failed.",retry:"Try again",fieldHandoff:"Handoff",fieldInput:"Input",fieldResult:"Result",fieldError:"Error",fieldEvidence:"Evidence",emptyLog:"No entries yet.",emptyFilter:"No entries match this filter."}
};
function locale(){return document.documentElement.lang==="en"?"en":"de";}
function t(key){return TEXT[locale()][key];}
function n(tag,text,cls){const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e;}
async function get(query){
  const token=localStorage.getItem("kirabridge.session")||"";
  let r;
  try{r=await fetch("/api/control/protocol"+query,{headers:{Authorization:"Bearer "+token},credentials:"omit",cache:"no-store",redirect:"error"});}
  catch{throw Object.assign(Error("network"),{code:"network"});}
  if(r.status===401)window.dispatchEvent(new Event("kirabridge-protocol-session-ended"));
  let d;
  try{d=await r.json();}catch{throw Object.assign(Error("network"),{code:"network"});}
  if(!r.ok)throw Object.assign(Error(d.error||"server"),{code:d.error==="unauthorized"?"unauthorized":"server",raw:d.error});
  return d;
}
function errorText(code,raw){return code==="network"?t("networkError"):code==="unauthorized"?t("unauthorized"):raw;}
function isError(e){return /fail|error|reject|unknown|blocked/.test(e.kind)||(e.task&&["failed","unknown","blocked"].includes(e.task.state));}
function meaningful(e){return e.message||e.task||e.kind.startsWith("control.")||e.kind==="connection.checked"||e.kind==="terminal.output"||e.kind.startsWith("console.")||isError(e);}
function applyStaticLanguage(){
  $("save-log").textContent=locale()==="de"?"Auswahl speichern …":"Save selection …";
  $("save-help").textContent=locale()==="de"
    ?"Speichert die geladenen Einträge des aktuellen Filters als Text. Sie können private Nachrichten und Eingaben enthalten."
    :"Saves the loaded entries matching this filter as text. They may include private messages and input.";
  const texts={pause:t("pause"),resume:t("resume"),filterLabel:t("filterLabel"),filterAll:t("filterAll"),filterMessages:t("filterMessages"),filterTerminal:t("filterTerminal"),filterErrors:t("filterErrors"),loading:t("loading")};
  document.querySelectorAll("[data-kb-protocol]").forEach(el=>{
    const key=el.dataset.kbProtocol;
    if(key==="pause")el.textContent=paused?texts.resume:texts.pause;
    else if(key==="loading"){if(!entries.length)el.textContent=texts.loading;}
    else if(texts[key])el.textContent=texts[key];
  });
}
function render(){const filter=$("filter").value;const names=NAMES[locale()];const shown=entries.filter(e=>meaningful(e)&&(filter==="all"||filter==="errors"&&isError(e)||filter==="messages"&&(e.message||e.kind==="connection.checked")||filter==="terminal"&&(e.kind==="terminal.output"||e.task&&["terminal.execute","session.input","session.open","agent.execute"].includes(e.task.operation))));const target=$("entries");$("save-log").disabled=!shown.length||saving;if(!shown.length){target.replaceChildren(n("p",filter==="all"?t("emptyLog"):t("emptyFilter"),"protocol-empty"));return;}const bottom=target.scrollHeight-target.scrollTop-target.clientHeight<50;target.replaceChildren(...shown.map(e=>{const item=n("article",undefined,"protocol-entry"+(isError(e)?" error":""));const header=n("header");header.append(n("time",new Date(e.at*1000).toLocaleString(locale()==="en"?"en-GB":"de-DE")),n("strong",e.kind),n("span",names[e.principal]||e.principal));item.append(header);const output=e.task?.result||e.details;if(output?.output_available===false)item.append(n("p",t("outputUnavailable"),"route"));else if(output?.output_truncated||output?.output_ref?.truncated)item.append(n("p",t("outputTruncated"),"route"));if(e.message)item.append(n("p",(names[e.message.sender]||e.message.sender)+" → "+(names[e.message.recipient]||e.message.recipient),"route"),n("pre",e.message.body));if(e.task){item.append(n("p",e.task.operation+" · "+e.task.state,"route"),n("pre",JSON.stringify({[t("fieldHandoff")]:e.details,[t("fieldInput")]:e.task.args,[t("fieldResult")]:e.task.result,[t("fieldError")]:e.task.error,[t("fieldEvidence")]:e.task.evidence},null,2)));}else if(!e.message)item.append(n("pre",JSON.stringify(e.details,null,2)));return item;}));if(bottom)target.scrollTop=target.scrollHeight;}
function renderLogState(force){
  const el=$("log-state");
  if(logState.kind==="error"){
    const sig=logState.code+":"+(logState.retryOlder?1:0);
    if(!force&&sig===renderedErrorSignature)return;
    renderedErrorSignature=sig;
    el.replaceChildren(n("span",errorText(logState.code,logState.raw)));
    if(logState.code==="network"){const btn=n("button",t("retry"));btn.type="button";btn.addEventListener("click",()=>load(logState.retryOlder));el.append(btn);}
    return;
  }
  renderedErrorSignature=null;
  if(logState.kind==="loading"){el.replaceChildren(n("span",t("loading")));return;}
  const label=logState.kind==="paused"?t("paused"):t("live");
  const timeText=logState.observedAt?new Date(logState.observedAt*1000).toLocaleTimeString(locale()==="en"?"en-GB":"de-DE"):"";
  el.replaceChildren(n("span",label+(timeText?" · "+t("checkedAt")+" "+timeText:"")));
}
let saving=false,revoked=false;
function revoke(){
  revoked=true;
  entries=[];
  render();
  $("save-result").textContent="";
}
window.addEventListener("kirabridge-protocol-session-ended",revoke);
window.addEventListener("storage",event=>{
  if(event.storageArea===localStorage&&(event.key===null||event.key==="kirabridge.session"))revoke();
});
$("save-log").addEventListener("click",async()=>{
  if(saving||revoked)return;
  const rows=Array.from($("entries").querySelectorAll("article"),item=>
    Array.from(item.children,part=>part.tagName==="HEADER"
      ?Array.from(part.children,field=>field.textContent).join(" · "):part.textContent).join("\n"));
  if(!rows.length)return;
  const text=rows.join("\n\n")+"\n";
  const de=locale()==="de",result=$("save-result");
  saving=true;
  $("save-log").disabled=true;
  result.textContent="";
  try{
    const bridge=window.webkit?.messageHandlers?.saveProtocol;
    if(bridge){
      const answer=await bridge.postMessage(text);
      if(!revoked)result.textContent=answer==="saved"?(de?"Gespeichert.":"Saved."):(de?"Abgebrochen.":"Cancelled.");
    }else{
      const url=URL.createObjectURL(new Blob([text],{type:"text/plain;charset=utf-8"}));
      try{
        const link=document.createElement("a");
        link.href=url;
        link.download="KiraBridge.txt";
        link.click();
        result.textContent=de?"Download angefordert.":"Download requested.";
      }finally{setTimeout(()=>URL.revokeObjectURL(url),30000);}
    }
  }catch{
    result.textContent=de?"Speichern fehlgeschlagen. Prüfe den Speicherort und die Größe der Auswahl.":"Save failed. Check the destination and selection size.";
  }finally{
    saving=false;
    $("save-log").disabled=revoked||!$("entries").querySelector("article");
  }
});
async function load(older=false){if(loading||revoked)return;loading=true;try{const first=entries.length?Math.min(...entries.map(e=>e.seq)):0;const d=await get(older&&first?"?before="+first:last&&!older?"?after="+last:"");if(revoked)return;const map=new Map(entries.map(e=>[e.seq,e]));for(const e of d.entries)map.set(e.seq,e);entries=[...map.values()].sort((a,b)=>a.seq-b.seq);last=Math.max(last,d.last_seq);render();lastObservedAt=d.observed_at;logState={kind:paused?"paused":"live",observedAt:lastObservedAt};renderLogState();}catch(e){logState={kind:"error",code:e.code||"server",raw:e.raw,retryOlder:older};renderLogState();}finally{loading=false;}}
$("older").addEventListener("click",()=>load(true));
$("pause").addEventListener("click",()=>{paused=!paused;applyStaticLanguage();if(paused){logState={kind:"paused",observedAt:lastObservedAt};renderLogState(true);}else{load();}});
$("filter").addEventListener("change",render);
window.addEventListener("np-kirabridge-language",()=>{applyStaticLanguage();renderLogState(true);render();});
setInterval(()=>{if(!paused&&!document.hidden&&!(logState.kind==="error"&&logState.retryOlder))load();},2000);
applyStaticLanguage();
load();
