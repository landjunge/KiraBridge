"use strict";
// Native shell embedding: the desktop app draws the family header, the process sidebar and
// the details column itself, so the console keeps only its middle part.
const nativeConsole=typeof location!=="undefined"&&new URLSearchParams(location.search).get("shell")==="native";
if(nativeConsole)document.documentElement.classList.add("native-shell");
const consoleViews=new Set(["overview","status","inbox","kiros","terminals","agents","keyboard","doctor","permissions","settings","appcards","appleapps"]);
function reportWorkspace(event){
 const bridge=nativeConsole&&window.webkit?.messageHandlers?.workspace;
 if(!bridge)return false;
 bridge.postMessage(event);
 return true;
}
const $=id=>document.getElementById(id);
function localized(de,en){return document.documentElement?.lang==="en"?en:de;}
function renderVersion(data){
 const tag=$("header-version"),release=data.release||{};
 const version=data.bridge?.runtime?.version||data.bridge?.version||release.version;
 if(nativeConsole||!version){tag.hidden=true;return;}
 const commit=release.source_commit?String(release.source_commit).slice(0,7):"";
 tag.textContent=String(version).replace(/^v?/,"v");
 tag.title=localized("Installierte Version ","Installed version ")+tag.textContent+(commit?" · "+commit:"");
 tag.hidden=false;
}
let statusData=null,connections=null,sessions=[],activeView="overview",busy=false,agentCatalog=null,coordinatorSnapshot=null,coordinatorPrincipal=null,coordinatorTeamId=null,coordinatorBusy=false;
let displayedTerminal=null,terminalIntent=null,terminalLastIntent=null,terminalDraftVersion=0,terminalComposing=false,terminalComposeEnter=false,terminalSelected=false;
let terminalCatalogStatus="unknown",terminalLastCompleteAt=null,terminalCatalogReceivedAt=null,terminalCatalogLoad=null,terminalOutputRefresh=null;
let terminalTransportObservations={},terminalObserved=new Set(),terminalReadGeneration=0;
let serviceFingerprint="";
let statusError=false,connectionsError=false,voiceFingerprint="",refreshPromise=null,connectionsLoad=null,agentLoad=null,agentError=false,teamMembers={};
let teamProfilePrincipals=new Map();
let agentInventoryLoading=false,agentRecoveryPending=false,teamLoad=null;
let workspaceTeam=nativeConsole?null:{selected:false,id:null};
let doctorResult=null,doctorBusy=false,doctorError=false;
let selectedAgent=null,detailsFingerprint="",propertiesOpen=false,propertyTab="summary",agentMessages=null;
const propertyTabs={
 summary:["Übersicht","Overview"],
 configuration:["Konfiguration","Configuration"],
 sessions:["Sitzungen","Sessions"],
 communication:["Kommunikation","Communication"],
 permissions:["Berechtigungen","Permissions"],
};
const selectedCLIProfiles=new Map();
const launchChoices=new Map(),startingAgents=new Set(),uncertainLaunches=new Set(),approvingConnections=new Set();
const names={local:"Du",chatgpt:"Kira · ChatGPT",grok_app:"Grok Chat",codex:"Codex",grok:"Grok Build (CLI)",claude:"Claude",qwen:"Qwen",gemini:"Gemini",opencode:"OpenCode"};
function node(tag,text,cls){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;}
function notice(text,error=false){$("notice").textContent=text;$("notice").classList.toggle("error",error);}
async function api(path,options={}){
 let token;
 try{token=localStorage.getItem("kirabridge.session")||"";}catch(_){throw Error(localized("Öffne KiraBridge über den lokalen Starter.","Open KiraBridge from the local launcher."));}
 const response=await fetch(path,{...options,headers:{"Authorization":"Bearer "+token,"Content-Type":"application/json",...(options.headers||{})}}).catch(()=>{
  const failure=Error(localized("Die lokale Konsole ist gerade nicht erreichbar.","The local console is currently unreachable."));
  failure.transport=true;
  throw failure;
 });
 const data=await response.json().catch(()=>null);
 const error=data?.error;
 if(error==="unauthorized"||response.status===401){
  const failure=Error(localized("Nicht angemeldet. Öffne die Konsole mit „kirabridge approvals“.","Signed out. Open the console with “kirabridge approvals”."));
  failure.unauthorized=true;
  throw failure;
 }
 if(!response.ok||error||!data){
  const failure=Error(typeof error==="object"&&error?(error.message||error.code):error||localized("Die Konsole konnte keine Daten laden.","The console could not load data."));
  failure.code=typeof error==="object"?error?.code:error;
  failure.state=data?.state;
  throw failure;
 }
 return data;
}
async function observe(path,options={}){
 const controller=new AbortController();
 // Terminal inventory can take 29 s plus the local RPC and transport margin.
 const deadline=setTimeout(()=>controller.abort(),path.split("?")[0]==="/api/cli"?35000:12000);
 try{return await api(path,{...options,signal:controller.signal});}
 finally{clearTimeout(deadline);}
}
function uuid(){return crypto.randomUUID().replaceAll("-","");}
async function loadInbox(){
 const button=$("inbox-refresh"),state=$("inbox-state"),items=$("inbox-items");
 if(button.disabled)return;
 button.disabled=true;
 items.replaceChildren();
 state.textContent=localized("Nachrichten werden geladen …","Loading messages …");
 try{
  const {teams}=await observe("/api/team",{cache:"no-store"});
  const team=teams.find(item=>item.id==="kirabridge-team")||teams[0];
  if(!teams.length){state.textContent=localized("Kein Team eingerichtet.","No team configured.");return;}
  if(!team?.id)throw Error();
  const {messages}=await observe("/api/team/"+encodeURIComponent(team.id)+"/messages?latest=1&limit=30",{cache:"no-store"});
  state.textContent=team.id+" · "+(messages.length?localized("Letzte Nachrichten (maximal 30)","Latest messages (up to 30)"):localized("Keine Nachrichten.","No messages."));
  items.replaceChildren(...messages.slice().reverse().map(message=>{
   const row=node("article",undefined,"np-card");
   const receipt=message.acknowledged==null?localized("Offen","Pending"):localized("Bestätigt","Acknowledged");
   row.append(node("strong",message.sender+" → "+message.recipient+" · "+receipt),node("p",message.body));
   return row;
  }));
 }catch{
  state.textContent=localized("Postfach nicht erreichbar. Bitte aktualisieren.","Inbox unavailable. Please refresh.");
 }finally{button.disabled=false;}
}
function showView(name, fromHost=false){
 // Status is a native page; the Mac app switches to it itself.
 if(nativeConsole&&!fromHost&&name==="status")return reportWorkspace({type:"view",view:name});
 if(nativeConsole&&(name==="status"||name==="inbox"))return false;
 if(!consoleViews.has(name)||!$(name))return false;
 if(!fromHost&&reportWorkspace({type:"view",view:name}))return true;
 activeView=name;
 if(!nativeConsole&&(name==="overview"||name==="kiros")){
  const product=name==="kiros"?"kiros":"kirabridge", workspace=$("family-workspace");
  if(workspace.dataset.familyWorkspaceApp!==product){
   workspace.dataset.familyWorkspaceApp=product;
   const address=new URL(location.href);
   if(product==="kiros")address.searchParams.set("workspace","kiros");
   else address.searchParams.delete("workspace");
   history.replaceState(null,"",address);
   window.dispatchEvent(new CustomEvent("np-kirabridge-workspace",{detail:product}));
  }
 }
 document.querySelectorAll(".view").forEach(n=>n.hidden=n.id!==name);
 document.querySelectorAll("[data-view]").forEach(n=>n.setAttribute("aria-selected",String(n.dataset.view===(name==="doctor"?"status":name))));
 if(name==="keyboard")window.dispatchEvent(new Event("kb-keyboard-open"));
 if(name==="appcards")window.dispatchEvent(new Event("kb-cards-open"));
 if(name==="appleapps")window.dispatchEvent(new Event("kb-apple-open"));
 if(name==="doctor")$("doctor-back").textContent=localized("‹ Zurück zum Status","‹ Back to status");
 if(name==="status")refresh();
 if(name==="inbox")loadInbox();
 if(name==="terminals")loadTerminals();
 if(name==="doctor")doctor(false);
 if(name==="permissions")loadApprovals();
 return true;
}
if(nativeConsole)window.kbShowWorkspace=(name,section,focus)=>{
 if((section!==""&&(name!=="overview"||section!=="cli-cards"))||!showView(name,true))return false;
 const target=name==="overview"&&propertiesOpen&&!$("inline-agent-details").hidden?
  $("inline-agent-heading"):section?$(section):$(name).querySelector("h2");
 if(section&&target)target.scrollIntoView({block:"start"});
 if(focus&&target){target.setAttribute("tabindex","-1");target.focus({preventScroll:Boolean(section)});}
 return !$(name).hidden;
};
async function act(service,action){notice((action==="restart"?"Neustart":"Start")+" wird angefordert …");const result=await api("/api/control/action",{method:"POST",body:JSON.stringify({service,action,action_id:uuid()})});if(result.error)throw Error(result.error.message);notice(result.message||"Aktion angefordert. Der tatsächliche Zustand wird geprüft.");await refresh(true);return result;}
const serviceLabels={Aktiv:"Active",Inaktiv:"Inactive","Nicht verfügbar":"Unavailable","Nicht installiert":"Not installed",Neustart:"Restart"};
function serviceLabel(value){return localized(value,serviceLabels[value]||value);}
function serviceCard(item){
 const card=node("article",undefined,"process-card np-card "+(statusError?"warning":item.state));
 card.dataset.service=item.id;
 const row=node("div",undefined,"process-compact-row"),name=node("span",item.name,"name"),state=node("span",undefined,"process-state np-status");
 const detail=statusError?localized("Zuletzt beobachtet","Last observed"):serviceLabel(item.detail);
 state.title=detail;state.append(node("span",undefined,"dot np-status-dot"),node("span",detail));
 const actions=node("div",undefined,"process-actions");
 for(const action of ["start","restart"]){
  const button=node("button",action==="start"?"Start":serviceLabel(item.restart_label||"Neustart"),action+" np-button");
  button.type="button";
  button.disabled=statusError||(action==="start"?item.active||item.installed===false:!item.restart_available);
  button.title=item.name+": "+button.textContent;
  button.addEventListener("click",()=>perform(()=>act(item.id,action)));
  actions.append(button);
 }
 row.append(name,state,actions);card.append(row);return card;
}
function mobileControls(){
 const item=statusData?.services?.find(service=>service.id===$("mobile-process").value);
 $("mobile-start").disabled=statusError||!item||item.active||item.installed===false;
 $("mobile-restart").disabled=statusError||!item||!item.restart_available;
 $("mobile-restart").textContent=serviceLabel(item?.restart_label||"Neustart");
}
function renderServices(){
 const services=statusData?.services||[];
 const fingerprint=JSON.stringify([services,document.documentElement.lang,statusError]);
 if(fingerprint!==serviceFingerprint){
  $("processes").replaceChildren(...services.map(serviceCard));
  if(!services.length)$("processes").append(node("p",localized("Kein Dienststatus verfügbar.","No service status available."),"small"));
  const select=$("mobile-process"),previous=select.value;
  select.replaceChildren(...services.map(item=>{const option=node("option",item.name);option.value=item.id;return option;}));
  if(services.some(item=>item.id===previous))select.value=previous;
  select.disabled=!services.length;
  serviceFingerprint=fingerprint;
 }
 mobileControls();
}
function renderStatusTime(){
 const checkedAt=Number.isFinite(statusData?.observed_at)?new Intl.DateTimeFormat(localized("de-DE","en-US"),{timeStyle:"short"}).format(statusData.observed_at*1000):"";
 $("observed-at").textContent=checkedAt?(statusError?localized("Zuletzt beobachtet um ","Last observed at "):localized("Geprüft um ","Checked at "))+checkedAt:"";
}
function renderHeaderStatus(state,label,restartAvailable=false){
 const indicator=$("bridge-indicator"),restart=$("header-restart");
 $("status-current").textContent=label;
 $("status-services").replaceChildren(...(statusError?[]:(statusData?.services||[]).map(service=>
  node("p",service.name+" · "+serviceLabel(service.detail)))));
 indicator.dataset.state=state;
 indicator.title=label;
 if($("bridge-status-text").textContent!==label)$("bridge-status-text").textContent=label;
 restart.disabled=!restartAvailable;
 const restartLabel=localized("KiraBridge-Dienst neu starten","Restart the KiraBridge service");
 restart.title=restartLabel;
 restart.setAttribute("aria-label",restartLabel);
}
function renderStatus(data){
 window.dispatchEvent(new CustomEvent("np-kirabridge-status",{detail:data}));
 statusData=data;
 statusError=false;
 renderServices();
 const live=data.bridge?.dispatcher_active===true;
 const bridge=data.services?.find(item=>item.id==="bridge");
 const working=live&&["tasks","message_jobs","team_work"].some(key=>data.busy?.[key]>0);
 const state=data.maintenance?"maintenance":data.bridge?.error?"failed":working?"working":live?"ready":data.bridge?.dispatcher_active===false?"paused":"unknown";
 const labels={
  maintenance:localized("Wartung läuft","Maintenance in progress"),
  failed:localized("KiraBridge antwortet nicht","KiraBridge is not responding"),
  working:localized("KiraBridge verarbeitet Aufträge","KiraBridge is processing work"),
  ready:localized("KiraBridge läuft","KiraBridge is running"),
  paused:localized("KiraBridge nimmt keine Aufträge an","KiraBridge is not accepting requests"),
  unknown:localized("Dienststatus nicht verfügbar","Service status unavailable")
 };
 const label=labels[state];
 renderHeaderStatus(state,label,bridge?.restart_available===true);
 renderStatusTime();
 $("footer-state").textContent=label;
 renderVersion(data);
 const levels={full:localized("Voll erlaubt","Full access"),medium:localized("Mittel","Medium"),ask:localized("Nur mit Erlaubnis","Approval required")};
 const level=levels[data.level]||localized("Unbekannt","Unknown");
 $("permission-summary").textContent=!data.settings_loaded?localized("Noch nicht geladen","Not loaded yet"):
  data.permissions_consistent?level:localized("Unterschiedliche Freigaben","Different access levels");
 $("permission-detail").textContent=!data.settings_loaded?localized("Die geänderten Einstellungen wurden noch nicht geladen.","Changed settings have not been loaded yet."):
  data.permissions_consistent?localized("Aktiv: ","Active: ")+level:
  localized("Die Zugänge haben unterschiedliche Freigaben.","Accounts use different access levels.");
 const permissionInputs=[...document.querySelectorAll('input[name="permission"]')];
 if(!permissionInputs.some(input=>input.dataset.edited)){
  // The selector applies to every account. Never preselect one account as the global grant.
  const activeLevel=data.settings_loaded&&data.permissions_consistent?data.level:null;
  permissionInputs.forEach(input=>{input.checked=input.value===activeLevel;});
 }
 if(data.bridge?.terminal_access){
  $("permission-detail").textContent+=" "+(data.bridge.terminal_access.policy_authorized?
   localized("Terminalzugriff ist erlaubt.","Terminal access is allowed."):
   localized("Terminalrechte fehlen. Prüfe die Freigaben.","Terminal permissions are missing. Check access."));
 }
 renderPermissionExceptions(data);
 $("peer-summary").textContent=data.team_enabled===false?localized("Teamfunktion deaktiviert","Team feature disabled"):
  localized("Teamrechte im Doktor prüfen","Check team permissions in Doctor");
 const pending=$("pending-summary"),count=data.pending?.length||0;
 pending.replaceChildren();
 if(count){
  const text=count===1?localized("Ein Auftrag wartet auf deine Freigabe","One request is awaiting approval"):
   count+localized(" Aufträge warten auf deine Freigabe"," requests are awaiting approval");
  const next=node("button",text);next.type="button";next.addEventListener("click",()=>showView("permissions"));pending.append(next);
 }
}
function renderPermissionExceptions(data){
 if(Object.hasOwn(data,"keyboard_permissions"))renderMacOSPermissions(data.keyboard_permissions);
 const area=$("permission-exceptions");area.replaceChildren();
 const entries=Object.entries(data.permission_details||{}).flatMap(([principal,detail])=>(detail.exceptions||[]).map(item=>({principal,...item})));
 if(!entries.length){area.textContent=localized("Keine dauerhaften Ausnahmen.","No permanent exceptions.");return;}
 $("permission-detail").textContent+=" "+localized("Dauerhafte Ausnahmen gelten auch bei erforderlicher Erlaubnis.","Permanent exceptions also apply when approval is required.");
 for(const item of entries){
  const row=node("div"),button=node("button",localized("Ausnahme widerrufen","Revoke exception"));
  row.append(node("span",(names[item.principal]||item.principal)+": "+(item.authorized?localized("Terminaleingabe dauerhaft erlaubt. ","Terminal input is always allowed. "):localized("Terminalrechte fehlen. ","Terminal permissions are missing. "))));
  button.addEventListener("click",()=>perform(async()=>{
   await api("/api/control/permissions",{method:"POST",body:JSON.stringify({revoke_operations:{[item.principal]:[item.operation]}})});
   await refresh(true);notice(localized("Dauerhafte Ausnahme widerrufen.","Permanent exception revoked."));
  }));row.append(button);area.append(row);
 }
}
function renderMacOSPermissions(guidance){
 const host=$("permission-exceptions")?.parentElement;if(!host)return;
 let area=$("macos-keyboard-permissions");
 if(!area){area=node("section");area.id="macos-keyboard-permissions";area.setAttribute("aria-live","polite");host.append(area);}
 area.replaceChildren();area.hidden=!guidance||!Array.isArray(guidance.checks);if(area.hidden)return;
 area.append(node("h3","macOS-Freigaben für die Tastatur"),node("p",guidance.summary||"Noch nicht geprüft."));
 const links={accessibility:"x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",post_events:"x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",input_monitoring:"x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent",screen_capture:"x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",automation:"x-apple.systempreferences:com.apple.preference.security?Privacy_Automation"};
 for(const check of guidance.checks){
  if(!check||!Object.hasOwn(links,check.resource))continue;
  const row=node("div",undefined,"doctor-check"),content=node("div");
  const label=check.required_for_keyboard?(check.state==="granted"?"Freigegeben":check.state==="not_granted"?"Freigabe fehlt":"Noch nicht geprüft"):"Für Tastatureingaben nicht erforderlich";
  content.append(node("strong",(check.label||"")+": "+label),node("p",check.reason||""));
  if(check.required_for_keyboard&&check.state!=="granted"){
   const link=node("a","In Systemeinstellungen prüfen");link.href=links[check.resource];content.append(link,node("p",check.manual_steps||"Systemeinstellungen → Datenschutz & Sicherheit"));
  }
  row.append(content);area.append(row);
 }
 area.append(node("p",guidance.instructions||"macOS entscheidet über diese Freigaben."));
}
function connectionObservation(item){
 const checks=(Array.isArray(connections?.checks)?connections.checks:[])
  .filter(check=>!item.device||check?.device===item.device);
 const voice=checks.find(check=>check?.principal===item.id&&check.mode==="voice");
 const text=checks.find(check=>check?.principal===item.id&&check.mode==="text");
 if(connectionsError)return ["warning",localized("Verbindung derzeit nicht überprüfbar","Connection cannot be checked right now")];
 if(item.id==="grok_app"&&connections?.grok?.enabled===false)return ["neutral",localized("Verbindung deaktiviert","Connection disabled")];
 if(voice)return ["success",localized("Sprachzugriff zuletzt bestätigt","Last voice access confirmed")];
 if(text)return ["neutral",localized("Textzugriff bestätigt · Sprache ungeprüft","Text access confirmed · voice not checked")];
 return ["neutral",localized("Sprachstatus noch nicht geprüft","Voice status not checked yet")];
}
function renderConnections(){
 const host=$("voice-cards"), status=$("voice-status"), retry=$("voice-retry");
 host.setAttribute("aria-busy",String(!connections&&!connectionsError));
 retry.hidden=!connectionsError;
 status.hidden=Boolean(connections)&&!connectionsError;
 status.textContent=connectionsError?localized("Sprachassistenten konnten nicht geprüft werden.","Voice assistants could not be checked."):localized("Verbindungen werden geprüft …","Checking connections …");
 const fingerprint=JSON.stringify([connections,connectionsError,document.documentElement.lang,[...approvingConnections]]);
 if(fingerprint===voiceFingerprint)return;
 voiceFingerprint=fingerprint;
 const providers=[
  {id:"chatgpt",device:"browser",name:"ChatGPT · Browser",url:"https://chatgpt.com/"},
  {id:"chatgpt",device:"desktop",name:localized("ChatGPT · Desktop-App","ChatGPT · Desktop app"),url:nativeConsole?"chatgpt://":null},
  {id:"grok_app",name:names.grok_app,url:connections?.grok_url}
 ];
 host.replaceChildren(...providers.map(item=>{
  const card=node("article",undefined,"voice-card np-card");
  card.append(node("h3",item.name,"provider-name"));
  if(typeof item.url==="string"&&(item.device||item.url.startsWith("https://"))){
   const link=node("a",localized("Gespräch öffnen","Open conversation"),"provider-link np-button");
   link.href=item.url;
   if(item.device)link.dataset.chatgptLaunch=item.device;
   if(!nativeConsole||!item.device){link.target="_blank";link.rel="noopener noreferrer";}
   link.setAttribute("aria-label",item.name+": "+link.textContent);
   card.append(link);
  }
  const [tone,label]=connectionObservation(item);
  const state=node("div",undefined,"voice-state np-status");
  state.dataset.state=tone;
  state.append(node("span",undefined,"dot np-status-dot"),node("span",label));
  card.append(state);
  if(item.device){
   const setup=node("button",localized("Rückkanal prüfen","Check return channel"),"np-button");
   setup.type="button";
   setup.setAttribute("aria-controls","return-help");
   setup.addEventListener("click",()=>{
    const help=$("return-help");
    help.open=true;
    help.querySelector("summary").focus();
    help.scrollIntoView({block:"nearest"});
    readChannel();
   });
   card.append(setup,node("span",item.device==="browser"
    ?localized("Cloud-Chat mit MCP Events erforderlich","Requires a cloud chat with MCP Events")
    :localized("ChatGPT-App öffnen und Work Cloud wählen","Open the ChatGPT app and select Work Cloud"),"small"));
  }
  if(item.id==="grok_app"&&connections&&!connectionsError){
   for(const pending of Array.isArray(connections.grok?.pending)?connections.grok.pending:[]){
    if(!pending?.id)continue;
    const approve=node("button",localized("Verbindung freigeben","Approve connection"),"np-button");
    approve.type="button";approve.disabled=approvingConnections.has(pending.id);
    approve.addEventListener("click",()=>{
     if(approvingConnections.has(pending.id))return;
     approvingConnections.add(pending.id);approve.disabled=true;
     perform(async()=>{
      try{
       await api("/api/control/consent/"+encodeURIComponent(pending.id),{method:"POST",body:JSON.stringify({allow:true})});
       notice(localized("Verbindung für Grok Chat freigegeben.","Grok Chat connection approved."));
       await refreshConnections();
      }finally{approvingConnections.delete(pending.id);renderConnections();}
     });
    });
    card.append(approve);
   }
  }
  return card;
 }));
}
function setTheme(theme){const selected=theme==="light"?"light":"dark";document.documentElement.dataset.theme=selected;try{localStorage.setItem("kirabridge.theme",selected);}catch(_){/* Appearance preference is optional. */}document.querySelectorAll("[data-theme-choice]").forEach(button=>button.setAttribute("aria-pressed",String(button.dataset.themeChoice===selected)));window.dispatchEvent(new CustomEvent("np-kirabridge-theme",{detail:selected}));reportWorkspace({type:"theme",theme:selected});}
window.kbSetTheme=setTheme;
function initTheme(){let theme="dark";try{theme=localStorage.getItem("kirabridge.theme")||theme;}catch(_){/* Appearance preference is optional. */}setTheme(theme);document.querySelectorAll("[data-theme-choice]").forEach(button=>button.addEventListener("click",()=>setTheme(button.dataset.themeChoice)));}
function addOption(select,value,label){const option=node("option",label);option.value=value;select.append(option);}
function compatibilityText(agent){
 const status=agent.compatibility?.status;
 if(status==="compatible")return localized("Version kompatibel","Version compatible");
 if(status==="unsupported")return localized("Kompatibilität nicht bestätigt","Compatibility not confirmed");
 if(!agent.version)return localized("Version nicht ermittelt","Version not available");
 return localized("Kompatibilität unbekannt","Compatibility unknown");
}
function agentActivity(agent){
 if(!agent.configured||agent.retired)return false;
 if(agentError||statusError)return null;
 const observation=!statusData||agentCatalog?.observed_at>statusData.observed_at?agent:
  statusData.services?.find(item=>item.id===agent.id);
 if(typeof observation?.active!=="boolean")return null;
 if(observation.state!==undefined&&observation.state!==(observation.active?"active":"inactive"))return null;
 return observation.active;
}
function agentStatus(agent){
 if(agentError)return ["warning",localized("Zuvor beobachtet","Previously observed")];
 if(agent.retired)return ["neutral",localized("Außer Betrieb","Retired")];
 if(!agent.configured)return ["neutral",agent.installed?
  localized("Installiert · kein Profil","Installed · no profile"):localized("Nicht eingerichtet","Not configured")];
 if(statusError)return ["warning",localized("Zuvor beobachtet","Previously observed")];
 const active=agentActivity(agent);
 if(active===null)return ["warning",localized("Status nicht bestätigt","Status unconfirmed")];
 if(active)return agent.cli==="kiros"?
  ["neutral",localized("KirOS-Prozess beobachtet","KirOS process observed")]:
  ["success",localized("Sitzung aktiv","Session active")];
 if(agent.installed)return ["neutral",localized("Installiert","Installed")];
 return ["neutral",localized("Nicht verfügbar","Unavailable")];
}
function kirosProcessNotice(){
 return localized("KirOS läuft. Prüfe den KirOS-Tab oder eine bereits sichtbare Sitzung.",
  "KirOS is running. Check the KirOS tab or an existing visible session.");
}
function launchReason(agent){
 if(startingAgents.has(agent.id))return localized("Start wird geprüft …","Checking launch …");
 if(uncertainLaunches.has(agent.id))return localized("Start unklar. Prüfe Terminals und lade den Status neu.","Launch unconfirmed. Check Terminals and reload the status.");
 if(agentInventoryLoading)return localized("Agentenstatus wird geladen …","Loading agent status …");
 if(agentError||statusError)return localized("Agentenstatus neu laden, bevor du startest.","Reload the agent status before starting.");
 if(agent.retired)return localized("Dieser Agent wird nicht mehr gestartet.","This agent has been retired.");
 if(!agent.configured)return localized("Für diesen Agenten fehlt die Einrichtung.","This agent has not been configured.");
 if(!agent.installed)return localized("Das Terminalprogramm ist nicht verfügbar.","The terminal program is unavailable.");
 if(agent.launch_block==="visible_target_ambiguous")return localized("Mehrere Profile verwenden dasselbe Programm. Ein sichtbarer Start ist hier nicht eindeutig.","Several profiles use the same executable. A visible launch is ambiguous here.");
 if(!agent.launch_choices?.model?.length)return localized("Für dieses Profil ist kein sichtbarer Start hinterlegt.","This profile has no supported visible launch.");
 const active=agentActivity(agent);
 if(active===null)return localized("Der Status dieses Profils ist nicht bestätigt. Lade die Agentenkarten neu.","This profile's status is unconfirmed. Reload the agent cards.");
 if(active)return agent.cli==="kiros"?kirosProcessNotice():
  localized("Die Sitzung läuft bereits. Öffne sie unter Terminals.","The session is already running. Open it under Terminals.");
 return "";
}
function profileTeamBinding(agent){
 const principals=teamProfilePrincipals.get(agent.id);
 if(principals?.size===1){
  const [principal]=principals;
  return {principal,member:teamMembers[principal]};
 }
 return {reason:principals?.size>1?
  localized("Mehrere Teammitglieder nutzen dieses Profil. Wähle das Mitglied in der Teamansicht.",
   "Several team members use this profile. Select the member in the team view."):
  localized("Dieses Profil ist im angezeigten Team keinem aktiven Mitglied zugeordnet.",
   "This profile is not assigned to an active member of the displayed team.")};
}
function coordinatorAction(agent,binding=profileTeamBinding(agent)){
 const availability=propertyTeamStatus(coordinatorSnapshot);
 if(availability)return {reason:availability};
 const {principal,reason}=binding;
 if(!principal)return {reason};
 if(coordinatorPrincipal===principal)return {current:true,reason:localized("Aktueller Koordinator","Current coordinator")};
 const blocked=reason=>({reason});
 if(!coordinatorSnapshot||!Number.isSafeInteger(coordinatorSnapshot.revision)||agentError)return blocked(localized("Teamstatus ist nicht verfügbar.","Team status is unavailable."));
 if(!coordinatorSnapshot.can_manage)return blocked(localized("Dein Zugang darf Teamrollen nicht ändern.","Your access cannot change team roles."));
 if(coordinatorSnapshot.pending||coordinatorBusy)return blocked(localized("Ein Rollenwechsel ist bereits in Prüfung.","A role change is already being checked."));
 if(coordinatorSnapshot.lifecycle_enabled===true){
  const candidates=(coordinatorSnapshot.candidates||[]).filter(session=>
   session.principal===principal&&(!session.agent||session.agent===agent.id));
  if(candidates.length===1)return {type:"handoff",principal,candidate:candidates[0]};
  if(candidates.length>1)return blocked(localized("Wähle die genaue Sitzung in der Teamansicht.","Select the exact session in the team view."));
  return blocked(localized("Für diesen Agenten fehlt eine bestätigte Sitzung.","This agent has no confirmed eligible session."));
 }
 if(coordinatorSnapshot.lifecycle_enabled===false)return {type:"role",principal};
 return blocked(localized("Dieser Agent ist kein aktives Teammitglied.","This agent is not an active team member."));
}
function updateCard(card,agent){
 const [tone,status]=agentStatus(agent);
 card.querySelector(".agent-state").dataset.state=tone;
 card.querySelector(".agent-state span:last-child").textContent=status;
 const play=card.querySelector(".play"), startReason=launchReason(agent);
 const showTerminals=agent.cli!=="kiros"&&agentActivity(agent)===true;
 play.hidden=showTerminals;
 card.querySelector(".show-terminals").hidden=!showTerminals;
 play.disabled=Boolean(startReason);
 play.title=startReason||localized("Sichtbares Terminal öffnen","Open a visible terminal");
 card.querySelectorAll(".cli-controls select").forEach(select=>select.disabled=Boolean(startReason)||select.options.length<2);
 const binding=profileTeamBinding(agent),role=coordinatorAction(agent,binding);
 const mark=card.querySelector(".coordinator");
 mark.disabled=!role.type;
 mark.setAttribute("aria-pressed",String(Boolean(role.current)));
 mark.hidden=soloWorkspace();
 mark.textContent=role.current?localized("Aktueller Koordinator","Current coordinator"):
  role.type==="role"?localized("Als Koordinator festlegen","Set as coordinator"):
  localized("Koordination übergeben","Hand over coordination");
 mark.title=role.reason||mark.textContent;
 mark.setAttribute("aria-label",mark.title);
 const member=propertyTeamStatus(coordinatorSnapshot)?null:binding.member;
 const worker=member?.active===true&&member.role==="worker"&&!role.current;
 const workerButton=card.querySelector(".worker-role");
 workerButton.dataset.active=String(worker);
 workerButton.textContent=worker?localized("Worker-Eigenschaften","Worker properties"):
  localized("Eigenschaften","Properties");
 workerButton.title=localized("Eigenschaften und Berechtigungen öffnen","Open properties and permissions");
 const cardReason=card.querySelector(".cli-action-status");
 cardReason.textContent=showTerminals?"":startReason;
 const details=card.querySelector(".agent-details-trigger");
 details.setAttribute("aria-controls","inline-agent-details");
 details.setAttribute("aria-expanded",String(propertiesOpen&&selectedAgent===agent.id));
}
function wakeOption(agent){
 const label=node("label",undefined,"cli-wake");
 const check=node("input");
 check.type="checkbox";
 check.checked=agent.wake_kira_on_completion===true;
 check.disabled=agent.configured!==true||agent.retired===true;
 label.append(check,node("span",localized("Kira bei Abschluss wecken","Wake Kira on completion")));
 label.title=check.disabled
  ?localized("Erfordert ein eingerichtetes Agentenprofil.","Requires a configured agent profile.")
  :localized("Die Antwort geht an den Chat, aus dem der Auftrag kam.","Replies go to the chat that issued the task.");
 check.addEventListener("change",async()=>{
  const enabled=check.checked;
  check.disabled=true;
  try{
   const result=await api("/api/cli/wake",{method:"POST",body:JSON.stringify({agent_id:agent.id,enabled})});
   if(result.agent_id!==agent.id||result.enabled!==enabled)throw Error();
   agent.wake_kira_on_completion=enabled;
   notice(enabled&&channelSnapshot?.wake_capable!==true
    ?localized("Weckoption gespeichert. Weckkanal nicht verbunden.","Preference saved. Wake channel disconnected.")
    :localized("Weckoption gespeichert.","Wake preference saved."));
  }catch{
   check.checked=agent.wake_kira_on_completion===true;
   notice(localized("Weckoption unbestätigt. Profil wird neu geladen.","Wake preference unconfirmed. Reloading profile."));
   await loadAgentCards(true);
  }finally{check.disabled=false;}
 });
 return label;
}
function agentCard(agent,group){
 const profiles=group?.profiles||[];
 const card=node("article",undefined,"cli-card np-card");
 card.dataset.agent=agent.cli;card.dataset.agentId=agent.id;
 const kindNames={codex:"OpenAI Codex",claude_code:"Claude Code",qwen_acp:"Qwen Code",kiros:localized("Modelle über KiraBridge","Models through KiraBridge")};
 const identity=node("div",undefined,"provider-lockup"), names=node("div");
 const heading=node("h3",undefined,"cli-card-title");
 const details=node("button",agent.name,"agent-details-trigger");
 details.type="button";
 details.setAttribute("aria-label",localized("Eigenschaften: ","Properties: ")+agent.name);
 details.addEventListener("click",()=>selectAgent(agent));
 heading.append(details);names.append(heading);
 if(kindNames[agent.kind]&&kindNames[agent.kind]!==agent.name)names.append(node("div",kindNames[agent.kind],"cli-card-subtitle"));
 identity.append(names);
 const head=node("div",undefined,"cli-card-header"), state=node("div",undefined,"agent-state np-status");
 state.append(node("span",undefined,"dot np-status-dot"),node("span"));
 head.append(identity,state);
 card.addEventListener("click",event=>{
  if(!event.target.closest("button,select,label,a"))selectAgent(agent);
 });
 card.append(head);
 if(profiles.length>1){
  const select=node("select",undefined,"np-dropdown");
  select.setAttribute("aria-label",localized("Ausführungsprofil","Execution profile"));
  for(const id of profiles)addOption(select,id,id);
  select.value=agent.id;
  select.addEventListener("change",()=>{
   selectedCLIProfiles.set(group.cli,select.value);
   renderAgentCards();
   [...$("cli-cards").children].find(item=>item.dataset.agentId===select.value)
    ?.querySelector("select").focus({preventScroll:true});
  });
  const field=node("label",undefined,"cli-profile");
  field.append(node("span",localized("Profil","Profile")),select);card.append(field);
 }
 const {controls,model,effort,permission}=agentLaunchControls(agent);
 if(controls.children.length&&!agent.retired){
  controls.prepend(node("strong",localized("Nächster Start","Next launch"),"small"));
  card.append(controls);
 }
 card.append(wakeOption(agent));
 const actions=node("div",undefined,"cli-card-actions");
 const play=node("button",localized("Starten","Start"),"play np-button");
 const terminals=node("button",localized("Terminal wählen","Select terminal"),"show-terminals np-button");
 terminals.addEventListener("click",()=>showView("terminals"));
 const worker=node("button",undefined,"role-indicator worker-role np-button");
 const coordinator=node("button",undefined,"role-indicator coordinator np-button");
 for(const button of [play,terminals,worker,coordinator])button.type="button";
 play.addEventListener("click",()=>startAgent(agent,{
  model:model.value,effort:effort.value,permission:permission.value,
 }));
 worker.addEventListener("click",()=>{
  selectAgent(agent);
  selectPropertyTab("permissions",true);
 });
 coordinator.addEventListener("click",()=>requestCoordinatorHandoff(agent));
 actions.append(play,terminals,worker,coordinator);
 card.append(node("p",undefined,"cli-action-status small"),actions);
 updateCard(card,agent);
 return card;
}
function agentLaunchControls(agent,keys=["model","effort","permission"]){
 const controls=node("div",undefined,"cli-controls");
 const selected=launchChoices.get(agent.id)||{};
 function control(key,label,choices){
  const select=node("select",undefined,"np-dropdown");
  select.dataset.choiceKey=key;
  select.setAttribute("aria-label",label);
  for(const [value,caption] of choices)addOption(select,value,caption);
  if(choices.some(([value])=>value===selected[key]))select.value=selected[key];
  select.addEventListener("change",()=>{
   launchChoices.set(agent.id,{...launchChoices.get(agent.id),[key]:select.value});
   for(const other of document.querySelectorAll(".cli-controls select")){
    if(other.dataset.choiceKey===key&&other.closest("[data-agent-id]")?.dataset.agentId===agent.id){
     other.value=select.value;
    }
   }
  });
  if(keys.includes(key)&&choices.length>1){
   const field=node("label");field.append(node("span",label),select);controls.append(field);
  }
  return select;
 }
 const standard=localized("CLI-Standard","CLI default");
 const choices=agent.launch_choices||{};
 const model=control("model",localized("Startmodell","Launch model"),
  (choices.model||[]).map(value=>[value,value==="configured"?agent.model:value==="cli-default"?standard:value]));
 if(keys.includes("model")&&choices.model?.length===1&&choices.model[0]==="cli-default")controls.append(node("span",
  localized("Startmodell folgt dem CLI-Standard","Launch model follows CLI default"),"small"));
 const effort=control("effort",localized("Denkstufe","Reasoning effort"),
  (choices.effort||[]).map(value=>[value,value==="default"?standard:value]));
 const codexSandbox=agent.cli==="codex";
 const kiros=agent.cli==="kiros";
 const permission=control("permission",localized("Rechte","Permissions"),
  (choices.permission||[]).map(value=>[value,value==="plan"?
   (codexSandbox?localized("Nur lesen","Read-only"):localized("Plan-Modus","Plan mode")):
   value==="tools"?localized("Dateiwerkzeuge im Arbeitsordner","File tools in the work folder"):
   kiros?localized("Ohne Werkzeuge","Without tools"):
   localized("Gemäß CLI und Profil","From CLI and profile")]));
 const permissionHelp=kiros?
  localized("Dateiwerkzeuge lesen und schreiben nur im KirOS-Arbeitsordner.","File tools read and write only in the KirOS work folder."):
  codexSandbox?
  localized("„Nur lesen“ startet Codex mit einer schreibgeschützten Sandbox.","“Read-only” starts Codex in a read-only sandbox."):
  localized("Der Plan-Modus verwendet die Regeln der jeweiligen CLI.","Plan mode uses the rules of the selected CLI.");
 permission.title=permissionHelp;
 permission.setAttribute("aria-description",permissionHelp);
 return {controls,model,effort,permission};
}
function agentFacts(values){
 const list=node("dl",undefined,"agent-facts");
 for(const [label,value] of values)list.append(node("dt",label),node("dd",value==null||value===""?
  localized("Nicht ermittelt","Not available"):String(value)));
 return list;
}
function sandboxText(mode){
 return {"read-only":localized("Nur lesen","Read-only"),
  "workspace-write":localized("Schreiben im Arbeitsbereich","Workspace writes"),
  "danger-full-access":localized("Ohne CLI-Sandbox","No CLI sandbox")}[mode];
}
function valueList(values){
 const list=node("ul",undefined,"small agent-property-list");
 for(const value of values)list.append(node("li",value));
 return list;
}
// What KiraBridge itself allows the accounts bound to this profile.
function appendAccess(panel,agent,principal){
 const names=[...new Set([principal,...(agent.worker_principals||[])])]
  .filter(name=>name&&agentCatalog?.access?.[name]);
 if(!names.length){
  panel.append(node("p",localized("Diesem Profil ist kein KiraBridge-Zugang fest zugeordnet.",
   "No KiraBridge account is bound to this profile."),"small"));
  return;
 }
 for(const name of names){
  const access=agentCatalog.access[name];
  panel.append(node("h3",localized("Zugang ","Account ")+name),agentFacts([
   [localized("Freigabestufe","Approval level"),{full:localized("Voll erlaubt","Full access"),
    medium:localized("Mittel: Lesen ohne Nachfrage","Medium: reads without asking"),
    ask:localized("Nur mit Erlaubnis","Approval required")}[access.level]],
  ]));
  for(const [values,de,en] of [[access.capabilities,"Fähigkeiten","Capabilities"],
   [access.roots,"Ordner","Folders"],[access.read_roots,"Nur lesbare Ordner","Read-only folders"]]){
   if(!values.length)continue;
   const group=node("details");
   group.append(node("summary",localized(de,en)+" ("+values.length+")"),valueList(values));
   panel.append(group);
  }
 }
}
function agentPropertyAction(label,action){
 const button=node("button",label,"np-button");
 button.type="button";button.addEventListener("click",action);return button;
}
function agentTeamSessions(agent,team,principal){
 if(!principal)return [];
 const sessions=new Map();
 for(const entry of [...(team?.inventory||[]),...(team?.candidates||[]),team?.session]){
  if(entry?.principal===principal&&entry.session_id&&entry.lifecycle!=="archived"&&
     (!entry.agent||entry.agent===agent.id)){
   sessions.set(entry.session_id,{...sessions.get(entry.session_id),...entry});
  }
 }
 return [...sessions.values()];
}
function describeTeamRole(role){
 const labels={coordinator:localized("Koordinator","Coordinator"),worker:localized("Worker","Worker"),
  reviewer:localized("Prüfung","Reviewer"),observer:localized("Beobachtung","Observer")};
 return labels[role];
}
function soloWorkspace(){
 return nativeConsole&&workspaceTeam?.selected===false;
}
function propertyTeamStatus(team){
 if(soloWorkspace())return localized("Einzelmodus · kein Team gewählt","Solo mode · no team selected");
 if(workspaceTeam?.selected&&!workspaceTeam.id)return localized(
  "Dieses KirOS-Team ist mit keinem KiraBridge-Team verknüpft.","This KirOS team is not linked to a KiraBridge team.");
 if(!workspaceTeam||teamLoad)return localized("Teamstatus wird geladen …","Loading team status …");
 return !team?localized("Teamstatus nicht verfügbar","Team status unavailable"):"";
}
function renderAgentDetails(){
 const agent=agentCatalog?.agents.find(item=>item.id===selectedAgent);
 const team=teamLoad?null:coordinatorSnapshot;
 const binding=agent&&team?profileTeamBinding(agent):{};
 const {principal,member,reason}=binding;
 const sessions=agent?agentTeamSessions(agent,team,principal):[];
 const session=sessions.length===1?sessions[0]:null;
 const group=agentCatalog?.cli_cards?.find(item=>item.cli===agent?.cli);
 const role=principal&&team?.coordinator===principal?"coordinator":member?.role;
 const open=Boolean(agent&&propertiesOpen);
 const startReason=agent?launchReason(agent):"";
 const fingerprint=JSON.stringify([document.documentElement.lang,agent,team?.revision,sessions,binding,group,agentError,
  agent&&agentStatus(agent),propertyTeamStatus(team),coordinatorTeamId,role,open,propertyTab,agentMessages,startReason]);
 if(fingerprint===detailsFingerprint)return;
 detailsFingerprint=fingerprint;
 $("inline-agent-details").hidden=!open;
 $("overview-home").hidden=open;
 if(agent)reportWorkspace({
  type:"context",id:agent.id,role:role||"",session:session?.session_id||"",
  host:session?.host_label||"",effort:agent.effort||""
 });
 const summary=document.querySelector("[data-agent-inspector]");
 if(agent){
  summary.replaceChildren(node("h3",agent.name),agentFacts([
   [localized("Status","Status"),agentStatus(agent)[1]],
   [localized("Eingerichtetes Modell","Configured model"),agent.model],
   [localized("Teamrolle","Team role"),describeTeamRole(role)],
  ]));
 }else summary.replaceChildren(node("p",localized("Öffne die Eigenschaften einer Agentenkarte.",
  "Open properties on an agent card."),"small"));
 if(!open)return;
 $("inline-agent-heading").textContent=localized("Eigenschaften: ","Properties: ")+agent.name;
 $("agent-properties-back").textContent=localized("‹ Zurück zur Übersicht","‹ Back to overview");
 const tabs=$("inline-agent-details").querySelector('[role="tablist"]');
 tabs.setAttribute("aria-label",localized("Agenteneigenschaften","Agent properties"));
 for(const tab of tabs.querySelectorAll("[data-agent-tab]")){
  const selected=tab.dataset.agentTab===propertyTab;
  tab.textContent=localized(...propertyTabs[tab.dataset.agentTab]);
  tab.setAttribute("aria-selected",String(selected));tab.tabIndex=selected?0:-1;
  $(tab.getAttribute("aria-controls")).hidden=!selected;
 }
 const panel=$("agent-panel-"+propertyTab);
 const focusedControl=document.activeElement.closest?.("[role=tabpanel]")===panel?
  document.activeElement.dataset.choiceKey:null;
 panel.dataset.agentId=agent.id;
 panel.removeAttribute("aria-busy");
 panel.replaceChildren();
 const message=(de,en)=>panel.append(node("p",localized(de,en),"small"));
 const appendLaunchOptions=keys=>{
  const {controls}=agentLaunchControls(agent,keys);
  if(agent.retired||!controls.childElementCount)return;
  for(const select of controls.querySelectorAll("select"))select.disabled=Boolean(startReason);
  panel.append(controls);
  if(startReason)panel.append(node("p",startReason,"small"));
  else message("Diese Auswahl gilt für den nächsten Start.","These choices apply to the next launch.");
 };
 switch(propertyTab){
 case "summary": {
  panel.append(agentFacts([
   [localized("Status","Status"),agentStatus(agent)[1]],
   [localized("Version","Version"),agent.version],
   [localized("Kompatibilität","Compatibility"),compatibilityText(agent)],
   [localized("Schnittstelle","Interface"),agent.kind],
   [localized("Teamrolle","Team role"),describeTeamRole(role)],
  ]));
  const actions=node("div",undefined,"agent-actions");
  actions.append(agentPropertyAction(localized("Terminal öffnen","Open terminal"),()=>showView("terminals")),
   agentPropertyAction(localized("Einstellungen","Settings"),()=>selectPropertyTab("configuration",true)),
   agentPropertyAction(localized("Rechte & Fähigkeiten","Rights & capabilities"),()=>selectPropertyTab("permissions",true)));
  panel.append(actions);
  const installations=group?.installations||[];
  if(installations.length){
   const paths=node("ul",undefined,"small agent-property-list");
   for(const item of installations)paths.append(node("li",item.executable+(item.version?" · v"+item.version:"")));
   panel.append(node("h3",localized("Beobachtete Installationen","Observed installations")),paths);
  }
  break;
 }
 case "configuration":
  panel.append(agentFacts([
   [localized("Eingerichtetes Modell","Configured model"),agent.model],
   [localized("Eingerichtete Denkstufe","Configured reasoning effort"),agent.effort],
   [localized("CLI-Sandbox","CLI sandbox"),sandboxText(agent.sandbox_mode)],
   [localized("Programm","Program"),agent.executable],
  ]));
  for(const [kind,values] of Object.entries(agent.tool_grants||{}))panel.append(
   node("h3",{tools:localized("Freigegebene Werkzeuge","Granted tools"),
    operations:localized("Freigegebene Vorgänge","Granted operations"),
    read_roots:localized("Lesbare Ordner","Readable folders")}[kind]),valueList(values));
  appendLaunchOptions(["model","effort"]);
  message("Dauerhafte Werte stehen in der KiraBridge-Konfiguration und werden hier nur angezeigt.",
   "Permanent values live in the KiraBridge configuration and are only shown here.");
  break;
 case "sessions": {
  const availability=propertyTeamStatus(team)||reason;
  if(availability)panel.append(node("p",availability,"small"));
  else if(!sessions.length)message("Für dieses Profil wurde keine Teamsitzung ermittelt.",
   "No team session was found for this profile.");
  else{
   const states={active:localized("Aktiv","Active"),idle:localized("Bereit","Idle"),unknown:localized("Ungeklärt","Unconfirmed")};
   for(const entry of sessions)panel.append(agentFacts([
    [localized("Sitzung","Session"),entry.session_id],
    [localized("Status","Status"),states[entry.state||entry.workspace_state]],
    [localized("Rechner","Host"),entry.host_label],
   ]));
  }
  if(group?.cli_process_observed===true)message("CLI-Prozess beobachtet.","CLI process observed.");
  panel.append(agentPropertyAction(localized("Terminals öffnen","Open terminals"),()=>showView("terminals")));
  break;
 }
 case "communication":
  renderAgentCommunication(panel,binding,sessions,team);
  break;
 case "permissions":
  panel.append(agentFacts([
   [localized("Teamrolle","Team role"),describeTeamRole(role)],
   [localized("CLI-Sandbox","CLI sandbox"),sandboxText(agent.sandbox_mode)],
  ]));
  appendAccess(panel,agent,binding.principal);
  appendLaunchOptions(["permission"]);
  message("Die Teamrolle legt keine Systemfreigaben fest.","System permissions are configured separately from team roles.");
  panel.append(agentPropertyAction(localized("KiraBridge-Rechte öffnen","Open KiraBridge permissions"),()=>showView("permissions")));
  break;
 }
 if(focusedControl)[...panel.querySelectorAll("select")].find(select=>select.dataset.choiceKey===focusedControl)?.focus();
}
function renderAgentCommunication(panel,binding,sessions,team){
 const availability=propertyTeamStatus(team)||binding.reason;
 if(availability){panel.append(node("p",availability,"small"));return;}
 const {principal}=binding,teamId=coordinatorTeamId;
 const key=JSON.stringify([teamId,principal,team.revision,sessions.map(entry=>entry.session_id)]);
 const refresh=()=>{
  const read={key,state:"pending"};agentMessages=read;renderAgentDetails();
  observe("/api/team/"+encodeURIComponent(teamId)+"/messages?latest=1&limit=50",{cache:"no-store"}).then(data=>{
   const ids=new Set(sessions.map(entry=>entry.session_id));
   const matches=(member,session)=>member===principal&&(!session||ids.has(session));
   read.messages=data.messages.flatMap(item=>{
    const incoming=matches(item.recipient,item.recipient_session);
    if(!incoming&&!matches(item.sender,item.sender_session))return [];
    return [{incoming,seq:item.seq,acknowledged:item.acknowledged}];
   }).slice(-10).reverse();
   read.state="ready";
  }).catch(()=>{read.state="unavailable";}).finally(()=>{if(agentMessages===read)renderAgentDetails();});
 };
 if(agentMessages?.key!==key){refresh();return;}
 if(agentMessages.state==="pending"){
  panel.setAttribute("aria-busy","true");
  panel.append(node("p",localized("Teamnachrichten werden geprüft …","Checking team messages …"),"small"));
  return;
 }
 if(agentMessages.state==="unavailable"){
  panel.append(node("p",localized("Teamnachrichten konnten für diesen Zugang nicht gelesen werden.",
   "Team messages are unavailable for this account."),"small"));
 }else if(agentMessages.messages.length){
  const list=node("ul",undefined,"agent-property-list");
  for(const entry of agentMessages.messages){
   const direction=entry.incoming?localized("Eingang","Received"):localized("Ausgang","Sent");
   const acknowledged=entry.acknowledged!=null?localized("Bestätigt","Acknowledged"):localized("Unbestätigt","Unacknowledged");
   list.append(node("li",direction+" #"+entry.seq+" · "+acknowledged));
  }
  panel.append(list);
 }else panel.append(node("p",localized("Keine zugeordneten Nachrichten unter den letzten 50 Teamnachrichten.",
  "No matching messages among the latest 50 team messages."),"small"));
 panel.append(agentPropertyAction(localized("Nachrichten aktualisieren","Refresh messages"),()=>{
  panel.focus();refresh();
 }));
}
function selectPropertyTab(tab,focus=false){
 propertyTab=tab;renderAgentDetails();
 if(focus)$("agent-tab-"+tab).focus();
}
function selectAgent(agent){
 if(propertiesOpen&&selectedAgent===agent.id)return;
 propertiesOpen=true;propertyTab="summary";agentMessages=null;
 reportWorkspace({type:"selection",id:agent.id});
 if(agentCatalog?.cli_cards?.some(group=>group.cli===agent.cli&&group.profiles.includes(agent.id))){
  selectedCLIProfiles.set(agent.cli,agent.id);
 }
 selectedAgent=agent.id;updateAgentCardStatuses();
 $("inline-agent-heading").focus();
}
function closeAgentProperties(){
 const previous=selectedAgent;
 propertiesOpen=false;selectedAgent=null;agentMessages=null;
 updateAgentCardStatuses();
 const card=[...$("cli-cards").children].find(item=>item.dataset.agentId===previous);
 (card?.querySelector(".agent-details-trigger")||$("agents-reload")).focus();
}
function clearDetails(){
 reportWorkspace({type:"selection",id:null});
 closeAgentProperties();
}
if(nativeConsole)window.kbSetWorkspaceAgent=(id,inspectorVisible,focus,open)=>{
 const wasInspectorVisible=document.documentElement.classList.contains("native-inspector-visible");
 document.documentElement.classList.toggle("native-inspector-visible",inspectorVisible===true);
 const previous=selectedAgent;
 selectedAgent=typeof id==="string"?id:null;
 if(selectedAgent!==previous){
  propertiesOpen=Boolean(selectedAgent&&!inspectorVisible);
  propertyTab="summary";agentMessages=null;
 }else if(selectedAgent&&wasInspectorVisible&&!inspectorVisible){
  propertiesOpen=true;
 }
 if(open&&selectedAgent){propertiesOpen=true;propertyTab="configuration";}
 const group=agentCatalog?.cli_cards?.find(item=>item.profiles.includes(selectedAgent));
 if(group&&selectedCLIProfiles.get(group.cli)!==selectedAgent){
  selectedCLIProfiles.set(group.cli,selectedAgent);
  renderAgentCards();
 }else updateAgentCardStatuses();
 if(!focus)return;
 if(selectedAgent&&propertiesOpen&&activeView==="overview"&&!$("inline-agent-details").hidden){
  $("inline-agent-heading").focus();
 }else if(!selectedAgent&&previous)closeAgentProperties();
};
if(nativeConsole)window.kbSetWorkspaceTeam=(bridgeTeamID,hasSelectedTeam)=>{
 const selected=hasSelectedTeam===true;
 const id=selected&&typeof bridgeTeamID==="string"&&bridgeTeamID.length<=128?bridgeTeamID||null:null;
 if(workspaceTeam?.id===id&&workspaceTeam.selected===selected)return;
 workspaceTeam={selected,id};
 teamLoad=null;coordinatorSnapshot=null;coordinatorPrincipal=null;coordinatorTeamId=null;
 coordinatorBusy=false;teamMembers={};teamProfilePrincipals=new Map();agentMessages=null;
 if(soloWorkspace()||!id){renderCoordinatorSummary();updateAgentCardStatuses();}
 else loadCoordinator();
};
function renderCoordinatorSummary(){
 $("coordinator-summary").textContent=propertyTeamStatus(coordinatorSnapshot)||
  (coordinatorPrincipal?localized("Koordinator: ","Coordinator: ")+coordinatorPrincipal:localized("Kein Koordinator festgelegt","No coordinator selected"));
}
function renderKirOSStatus(){
 const agent=agentCatalog?.agents.find(item=>item.cli==="kiros");
 let status=localized("Keine KirOS-Sitzung bestätigt.","No KirOS session confirmed.");
 if(agentInventoryLoading)status=localized("Der KirOS-Status wird geprüft.","KirOS status is being checked.");
 else if(agentError)status=localized("Der KirOS-Status ist nicht verfügbar.","KirOS status is unavailable.");
 else if(agent)status=agentStatus(agent)[1];
 const statusNode=$("kiros-web-status");
 if(statusNode)statusNode.textContent=status;
 window.dispatchEvent(new CustomEvent("np-kiros-catalog",{detail:status}));
}
function renderAgentCards(keepCards=false){
 renderKirOSStatus();
 const host=$("cli-cards"),status=$("cli-status");
 $("cli-mode-note").textContent=localized(
  "Einzelworker starten ohne Team. Der Hausmeister ist ein globaler Dienst und wird separat eingerichtet.",
  "Individual workers can start without a team. The housekeeper is a global service configured separately.");
 const lastFocus=document.activeElement;
 const focusCard=lastFocus.closest?.(".cli-card")?.dataset.agentId;
 const focusKey=["play","show-terminals","worker-role","coordinator","agent-details-trigger"].find(key=>lastFocus.classList?.contains(key));
 const focusField=lastFocus.matches?.(".cli-controls select")?lastFocus.dataset.choiceKey:null;
 const focusProfile=lastFocus.matches?.(".cli-profile select");
 const agents=agentCatalog?.agents||[], groups=agentCatalog?.cli_cards;
 if(!keepCards)host.replaceChildren(...(groups||[]).flatMap(group=>{
  const preferred=selectedCLIProfiles.get(group.cli);
  const id=group.profiles.includes(preferred)?preferred:group.fallback;
  const profile=agents.find(agent=>agent.id===id);
  if(!profile)return [];
  return [agentCard(profile,group)];
 }));
 const newFocusCard=[...host.children].find(card=>card.dataset.agentId===focusCard);
 if(focusProfile)newFocusCard?.querySelector(".cli-profile select")?.focus({preventScroll:true});
 if(focusKey)newFocusCard?.querySelector("."+focusKey)?.focus({preventScroll:true});
 if(focusField)[...(newFocusCard?.querySelectorAll("select")||[])].find(select=>select.dataset.choiceKey===focusField)?.focus({preventScroll:true});
 status.textContent=agentError?(agentCatalog?
  localized("Agentenstatus nicht verfügbar. Zuletzt beobachtete Karten werden angezeigt.","Agent status is unavailable. Showing the last observed cards."):
  localized("Agentenstatus nicht verfügbar. Nutze „Neu laden“.","Agent status is unavailable. Use Reload to try again.")):
  !agentCatalog?localized("Agentenstatus wird geladen …","Loading agent status …"):
  !agentCatalog.agents.length?localized("Keine lokalen CLIs gefunden.","No local CLIs found."):"";
 status.hidden=!status.textContent;
 if(keepCards&&agentCatalog)updateAgentCardStatuses();
 else renderAgentDetails();
}
async function readCoordinator(scope){
 const data=await observe("/api/team",{cache:"no-store"});
 if(scope!==workspaceTeam)return null;
 const teams=data.teams||[];
 const team=scope.selected?teams.find(item=>item.id===scope.id):
  (teams.find(item=>item.id==="kirabridge-team")||teams[0]);
 if(!team?.id)return null;
 const path="/api/team/"+encodeURIComponent(team.id);
 const [snapshot,members]=await Promise.all([
  observe(path+"/coordinator",{cache:"no-store"}),
  team.members?Promise.resolve(team.members):observe(path,{cache:"no-store"}).then(value=>value.members),
 ]);
 const profilePrincipals=new Map();
 for(const {principal,agent} of data.roster||[]){
  if(!agent||members?.[principal]?.active!==true)continue;
  const principals=profilePrincipals.get(agent)||new Set();
  principals.add(principal);
  profilePrincipals.set(agent,principals);
 }
 return {id:team.id,snapshot,members,profilePrincipals};
}
function loadCoordinator(){
 if(teamLoad)return teamLoad;
 const scope=workspaceTeam;
 if(!scope||soloWorkspace()||(scope.selected&&!scope.id))return null;
 const pending=readCoordinator(scope).catch(()=>null).then(value=>{
  if(scope!==workspaceTeam)return;
  coordinatorTeamId=value?.id||null;coordinatorSnapshot=value?.snapshot||null;
  coordinatorPrincipal=coordinatorSnapshot?.coordinator||null;teamMembers=value?.members||{};
  teamProfilePrincipals=value?.profilePrincipals||new Map();
 }).finally(()=>{
  if(teamLoad!==pending)return;
  teamLoad=null;renderCoordinatorSummary();updateAgentCardStatuses();
 });
 teamLoad=pending;
 renderCoordinatorSummary();updateAgentCardStatuses();
 return pending;
}
function validAgentCatalog(value){
 if(value?.cli_inventory_available!==true||!Array.isArray(value.agents)||!Array.isArray(value.cli_cards))return false;
 const profiles=new Map(),groups=new Set();
 for(const agent of value.agents){
  if(typeof agent?.id!=="string"||!agent.id||profiles.has(agent.id))return false;
  profiles.set(agent.id,agent.cli);
 }
 const covered=new Set();
 for(const group of value.cli_cards){
  if(typeof group?.cli!=="string"||!group.cli||groups.has(group.cli)||!Array.isArray(group.profiles))return false;
  groups.add(group.cli);
  if(profiles.get(group.fallback)!==group.cli)return false;
  if(group.profiles.length&&!group.profiles.includes(group.fallback))return false;
  for(const id of group.profiles.length?group.profiles:[group.fallback]){
   if(profiles.get(id)!==group.cli||covered.has(id))return false;
   covered.add(id);
  }
 }
 return covered.size===profiles.size;
}
// One recovery read after a successful regular status poll. Never replay a launch.
function recoverAgentCards(){
 if(agentRecoveryPending&&!agentLoad&&!document.hidden&&activeView==="overview")return loadAgentCards(false,false,true);
}
function loadAgentCards(fresh=false,checkStatus=false,recovery=false){
 if(agentLoad)return agentLoad;
 const host=$("cli-cards"),reload=$("agents-reload");
 reload.setAttribute("aria-disabled","true");host.setAttribute("aria-busy","true");
 agentInventoryLoading=true;agentRecoveryPending=false;
 const status=checkStatus||(fresh&&statusError)?refresh(true):null;
 const catalog=observe("/api/cli"+(fresh?"?fresh=1":""),{cache:"no-store"}).then(value=>{
  agentError=!validAgentCatalog(value);
  if(agentError){agentRecoveryPending=!recovery;return;}
  agentCatalog=value;
  if(fresh)uncertainLaunches.clear();
 },error=>{agentError=true;agentRecoveryPending=!recovery&&!error?.unauthorized;}).finally(()=>{
  agentInventoryLoading=false;host.setAttribute("aria-busy","false");
  renderAgentCards(agentError);
 });
 agentLoad=Promise.allSettled([catalog,recovery?null:loadCoordinator(),status]).finally(()=>{
  agentLoad=null;reload.removeAttribute("aria-disabled");
 });
 updateAgentCardStatuses();
 return agentLoad;
}
function startAgent(agent,options){
 if(launchReason(agent))return;
 startingAgents.add(agent.id);updateAgentCardStatuses();
 return perform(async()=>{
  try{
   notice(localized("Sichtbares Terminal wird angefordert …","Requesting a visible terminal …"));
   const result=await api("/api/control/action",{method:"POST",body:JSON.stringify({service:agent.id,action:"start",action_id:uuid(),launch_options:options})});
   if(result.state==="failed")throw Error(result.error?.message||localized("Terminalstart fehlgeschlagen.","The terminal could not be started."));
   if(result.state==="unknown"){
    uncertainLaunches.add(agent.id);
    throw Error(localized("Start unklar. Prüfe Terminals und lade den Status neu.","Launch unconfirmed. Check Terminals and reload the status."));
   }
   await refresh(true);await agentLoad;await loadAgentCards(true);
   notice(result.existing_session_preserved?
    (agent.cli==="kiros"?kirosProcessNotice():
     localized("Die vorhandene Sitzung läuft weiter. Öffne sie unter Terminals.","The existing session is still running. Open it under Terminals.")):
    localized("Terminalstart angefordert. Prüfe den aktuellen Status unter Terminals.","Launch requested. Check the current state under Terminals."));
  }catch(error){
   if(error.transport||error.state==="unknown")uncertainLaunches.add(agent.id);
   throw error;
  }finally{startingAgents.delete(agent.id);updateAgentCardStatuses();}
 });
}
function requestCoordinatorHandoff(agent){
 const action=coordinatorAction(agent);
 if(!action.type||!coordinatorTeamId)return;
 const scope=workspaceTeam,teamId=coordinatorTeamId,revision=coordinatorSnapshot.revision;
 const {principal}=action;
 coordinatorBusy=true;updateAgentCardStatuses();
 return perform(async()=>{
  try{
   if(scope!==workspaceTeam||profileTeamBinding(agent).principal!==principal)return;
   const path="/api/team/"+encodeURIComponent(teamId);
   const request={expected_revision:revision,idempotency_key:uuid()};
   if(action.type==="handoff"){
    const {session_id,generation}=action.candidate;
    await api(path+"/coordinator/handoff",{method:"POST",body:JSON.stringify({...request,principal,session_id,generation})});
   }else await api(path+"/roles",{method:"POST",body:JSON.stringify({...request,member:principal,role:"coordinator",active:true})});
   await teamLoad;
   if(scope!==workspaceTeam)return;
   await loadCoordinator();
   if(scope!==workspaceTeam)return;
   notice(coordinatorTeamId===teamId&&coordinatorPrincipal===principal?
    localized("Koordinatorrolle bestätigt.","Coordinator role confirmed."):
    localized("Rollenwechsel angefordert. Die Übernahme ist noch nicht bestätigt.","Role change requested. The handoff is not confirmed yet."));
  }catch(error){
   if(scope!==workspaceTeam)return;
   await teamLoad;
   if(scope!==workspaceTeam)return;
   await loadCoordinator();
   if(scope===workspaceTeam)throw error;
  }finally{
   if(scope===workspaceTeam){coordinatorBusy=false;updateAgentCardStatuses();}
  }
 });
}
function updateAgentCardStatuses(){
 if(!agentCatalog)return;
 for(const card of document.querySelectorAll(".cli-card[data-agent-id]")){
  const agent=agentCatalog.agents.find(item=>item.id===card.dataset.agentId);
  if(!agent)continue;
  updateCard(card,agent);
 }
 renderAgentDetails();
}
// The host owns chat identity and login. Only server-observed pairings appear here.
const channelPath="/api/control/return-channel";
let channelSnapshot=null,channelFingerprint="",channelRead=null,channelWriting=false;
function renderChannel(data){
 const lang=document.documentElement.lang;
 const fingerprint=JSON.stringify([lang,data]);
 if(fingerprint===channelFingerprint)return;
 channelSnapshot=data;
 channelFingerprint=fingerprint;
 const {platform,state,pairing_id,target,targets=[]}=data;
 const host=platform==="macos"?"macOS":platform==="debian"?"Debian":"";
 const status={
  unsupported:localized("Nur auf macOS und Debian verfügbar.","Available on macOS and Debian only."),
  unavailable:localized("Kein zugänglicher Events-Anschluss.","No accessible events connector."),
  offline:data.reason==="sender_pulse_missing"?
   localized("Verbindung unterbrochen. Seit mindestens 20 Sekunden fehlt das Lebenszeichen des lokalen Senders. Prüfe den Dienst chat-events.",
    "Connection interrupted. No local sender heartbeat for at least 20 seconds. Check the chat-events service."):
   localized("Verbindung unterbrochen. KiraBridge prüft die Verbindung automatisch.","Connection interrupted. KiraBridge checks the connection automatically."),
  idle:localized("Noch nicht eingerichtet.","Not set up."),
  pairing:localized("Zielchat in ChatGPT freigeben.","Authorize the target chat in ChatGPT."),
  pending:localized("Empfangsprobe angefordert. Zustellung offen.","Probe requested. Delivery pending."),
  awaiting_receipt:localized("Warte auf die Empfangsquittung im Chat.","Waiting for the chat receipt."),
  awaiting_code:localized("Quittung eingegangen. Code aus dem Zielchat eingeben.","Receipt received. Enter the code from the target chat."),
  connected:localized("Empfang für diesen Zielchat bestätigt.","Receipt confirmed for this target chat."),
  probe_confirmed:localized("Nur Empfangsprobe bestätigt. Kein Dauerabo.","Probe confirmed only. No persistent subscription."),
  expired:localized("Abo abgelaufen. Warte auf Erneuerung durch ChatGPT.","Subscription expired. Waiting for ChatGPT to renew it."),
  failed:localized("Empfang unbestätigt. Kein automatischer Neuversand.","Receipt unconfirmed. No automatic resend."),
  revoked:localized("Zielchat nicht mehr freigegeben.","Target chat access withdrawn.")
 };
 if(data.reason==="ambiguous_target")status.failed=localized("Mehrere Zielabos erkannt. Im Zielchat prüfen.","Multiple subscriptions detected. Check the target chat.");
 if(data.reason==="wake_unavailable")status.offline=localized("Weckkanal nicht verfügbar. Sender und team.read prüfen.","Wake channel unavailable. Check sender and team.read.");
 $("return-help").querySelector("summary").textContent=localized("Einrichtung und Reparatur","Setup and repair");
 $("return-guide").textContent=localized(
  "Browser und Desktop teilen eine Kopplung. Öffne denselben Cloud-Chat mit dem angezeigten KiraBridge-Anschluss. Prüfe in ChatGPT die Plugin-Freigabe und die Berechtigung für ereignisgesteuerte Aufgaben. Aktualisiere nach Änderungen die Werkzeuge. Fehlt events/subscribe, kann dieser Chat kein Abo anlegen. Bei abgelaufenem Abo bitte im Zielchat dasselbe Abo erneuern. Bei einer Unterbrechung wird die Verbindung automatisch geprüft. Lass die Kopplung bestehen.",
  "Browser and desktop share one pairing. Open the same cloud chat with the indicated KiraBridge connector. Check plugin access and permission for event-triggered tasks in ChatGPT. Rescan tools after changes. Without events/subscribe the chat cannot subscribe. Renew an expired subscription in the same chat. Keep the pairing in place during automatic reconnection.");
 $("return-check").textContent=localized("Verbindung erneut prüfen","Recheck connection");
 $("return-check").onclick=async event=>{
  const button=event.currentTarget;
  button.disabled=true;
  try{await readChannel();}finally{button.disabled=false;}
 };
 $("return-title").textContent=localized("ChatGPT-Rückkanal","ChatGPT return channel");
 $("return-status").textContent=[host,status[state]||localized("Status unbekannt.","Status unknown."),target?"…"+target.slice(-10):""].filter(Boolean).join(" · ");
 const controls=$("return-controls");
 controls.replaceChildren();
 $("return-error").hidden=true;
 function button(label,click){
  const b=node("button",label,"np-button");
  b.type="button";b.addEventListener("click",click);controls.append(b);return b;
 }
 const blocked=data.wake_available===false&&["idle","pairing"].includes(state);
 if(blocked)controls.append(node("p",localized("Für den Weckruf fehlen Senderunterstützung oder team.read. Bestehende Kopplung behalten.","The sender or team.read does not support wake notifications. Keep your pairing.")));
 if(state==="idle"&&!blocked){
  button(localized("Weckruf einrichten","Set up notifications"),()=>changeChannel({action:"connect"}));
 }
 if(state==="pairing"&&pairing_id){
  if(!targets.length&&!blocked){
   const tip=node("p",localized("1. Öffne deinen Cloud-Zielchat mit KiraBridge","1. Open your cloud chat with KiraBridge")+" · "+host);
   const prompt=node("textarea",undefined,"np-input");
   prompt.readOnly=true;
   prompt.rows=5;
   prompt.setAttribute("aria-label",localized("Nachricht für den Zielchat","Message for the target chat"));
   prompt.value=localized(
    `Richte den dauerhaften KiraBridge-Weckkanal für die Empfangsprobe und Antworten ausgewählter Agenten in diesem Chat ein. Nutze nur den KiraBridge-Anschluss für ${host} und die Cloud-Funktion subscribe_to_events. Verwende ein passendes bestehendes Abo oder abonniere einmalig das Ereignis kirabridge.kira.completion mit task_id ${pairing_id}. Zeige mir die letzten zehn Zeichen der Abo-ID. Wenn die Probe eintrifft, quittiere sie mit completion_chat_receipt anhand der tatsächlich gelieferten Werte und zeige mir den achtstelligen Prüfcode. Erneuere das Abo bei Bedarf. Starte keinen Auftrag und zeige keine Empfangstokens.`,
    `Set up the persistent KiraBridge channel for a delivery test and selected agents’ replies in this chat. Use only the ${host} KiraBridge connector and cloud function subscribe_to_events. Reuse an existing match or subscribe once to kirabridge.kira.completion with task_id ${pairing_id}. Show me the last ten characters of the subscription ID. When the test arrives, acknowledge it with completion_chat_receipt using the actual event values and show me the eight-digit verification code. Renew the subscription as needed. Do not start a task or show receipt tokens.`);
   const copyStatus=node("p",undefined,"small");
   copyStatus.setAttribute("role","status");
   controls.append(tip,node("p",localized("2. Nachricht kopieren, in den Zielchat einfügen und absenden.","2. Copy the message, paste it into the target chat, and send it.")),prompt);
   button(localized("Chat-Nachricht kopieren","Copy chat message"),async ()=>{
    try{
     await navigator.clipboard.writeText(prompt.value);
     copyStatus.textContent=localized("Kopiert.","Copied.");
    }catch(_){
     prompt.focus();
     prompt.select();
     copyStatus.textContent=localized("Text markiert. Drücke ⌘C oder Strg+C.","Text selected. Press Command+C or Ctrl+C.");
    }
   });
   controls.append(copyStatus);
   controls.append(node("p",localized(
    "Der lokale Sender läuft. Noch kein passendes Abo. Der Zielchat muss MCP Events abonnieren können (events/subscribe). Die Werkzeugliste allein genügt nicht.",
    "The local sender is running. No matching subscription yet. The target chat must support MCP Events subscriptions (events/subscribe). The tool list alone is insufficient."),"small"));
  }
  if(targets.length){
   const label=node("label",localized("3. Wähle die Endung, die dir der Chat zeigt.","3. Choose the suffix shown in the chat."));
   const select=node("select",undefined,"np-dropdown");
   select.append(new Option(localized("Bitte wählen","Choose a chat"),""));
   const kind=id=>data.target_kinds?.[id];
   for(const id of targets){
    const option=new Option("…"+id.slice(-10)+" · "+(kind(id)==="probe"?localized("Nur Probe","Probe only"):localized("Dauerabo","Persistent")),id);
    option.disabled=(blocked&&kind(id)!=="probe")||targets.some(other=>other!==id&&other.slice(-10)===id.slice(-10));
    select.append(option);
   }
   label.append(select);
   const agree=node("input");agree.type="checkbox";agree.disabled=true;
   const consent=node("label");
   consent.append(agree,localized("Diesem Chat einen Prüfcode senden und das Dauerabo für Antworten der ausgewählten Agenten freigeben.","Send a verification code and authorize the persistent subscription for replies from selected agents."));
   controls.append(label,consent);
   const send=button(localized("Empfangsprobe senden","Send probe"),()=>changeChannel({action:"probe",pairing_id,target:select.value,consent:agree.checked}));
   send.disabled=true;
   const wakeConsent=consent.lastChild.textContent;
   select.onchange=()=>{
    agree.checked=false;agree.disabled=!select.value;send.disabled=true;
    consent.lastChild.textContent=kind(select.value)==="probe"
     ?localized("Einmalig einen Prüfcode senden. Kein Dauerabo.","Send one verification code only. No persistent subscription."):wakeConsent;
   };
   agree.onchange=()=>{send.disabled=!select.value||!agree.checked;};
  }
 }
 if(state==="awaiting_code"){
  const label=node("label",localized("4. Achtstelligen Prüfcode aus dem Chat eingeben","4. Enter the eight-digit code from the chat"));
  const code=node("input");code.type="text";code.inputMode="numeric";code.maxLength=8;code.autocomplete="off";
  label.append(code);controls.append(label);
  const confirm=button(localized("Empfang bestätigen","Confirm receipt"),()=>changeChannel({action:"confirm",pairing_id,target,code:code.value}));
  confirm.disabled=true;
  code.oninput=()=>{confirm.disabled=!/^[0-9]{8}$/.test(code.value);};
  code.onkeydown=event=>{if(event.key==="Enter"&&!confirm.disabled)confirm.click();};
 }
 if(state==="connected")controls.append(node("p",data.wake_capable===true?localized(
  "Dauerabo aktiv. Ausgewählte Agenten antworten nach Abschluss ihres Auftrags in diesem Chat.",
  "KiraBridge recognizes this subscription automatically on reconnect. Selected agents reply to this chat on completion."):localized("Nur Empfangsprobe bestätigt. Weckkanal nicht verbunden.","Probe only. Wake channel disconnected."),"small"));
 if(pairing_id)button(localized("Lokale Kopplung lösen","Forget local pairing"),()=>{
  controls.replaceChildren(node("p",localized("Kopplung lösen und zugehörige Zielabos stoppen? Aufgaben-Abos bleiben erhalten.","Forget pairing and stop associated chat subscriptions? Task subscriptions remain active.")));
  button(localized("Abbrechen","Cancel"),()=>{channelFingerprint="";renderChannel(channelSnapshot);}).focus();
  button(localized("Lösen bestätigen","Confirm disconnection"),()=>changeChannel({action:"disconnect",pairing_id}));
 });
 controls.hidden=!controls.childElementCount;
}
function readChannel(){
 if(channelWriting||channelRead)return channelRead;
 channelRead=observe(channelPath).then(renderChannel,()=>renderChannel({state:"unknown"})).finally(()=>{channelRead=null;});
 return channelRead;
}
async function changeChannel(body){
 if(channelWriting)return;
 channelWriting=true;
 const controls=$("return-controls"), error=$("return-error"),before=channelFingerprint;
 controls.disabled=true;error.hidden=true;
 try{
  if(channelRead)await channelRead;
  if(before!==channelFingerprint)return;
  renderChannel(await observe(channelPath,{method:"POST",body:JSON.stringify(body)}));
 }catch(_){
  error.textContent=localized("Änderung unbestätigt. Prüfe den aktuellen Zustand und gegebenenfalls den Code im Zielchat.","Change unconfirmed. Check the current state and, if applicable, the code in the target chat.");
  error.hidden=false;
 }finally{
  controls.disabled=false;channelWriting=false;
 }
}
function refreshConnections(){
 if(!connectionsLoad)connectionsLoad=observe("/api/control/connections").then(data=>{
  connectionsError=false;connections=data;
 },()=>{connectionsError=true;}).finally(()=>{connectionsLoad=null;renderConnections();});
 return connectionsLoad;
}
function refresh(announce=false){
 if(busy&&!announce)return;
 if(refreshPromise)return refreshPromise;
 if(activeView==="overview")readChannel();
 if(workersVisible())refreshConnections();
 refreshPromise=observe("/api/control/status").then(data=>{
  renderStatus(data);renderKirOSStatus();updateAgentCardStatuses();
  if(!announce)recoverAgentCards();
  if(announce)notice($("bridge-status-text").textContent,Boolean(data.bridge?.error));
 },error=>{
  statusError=true;
  renderServices();renderStatusTime();renderKirOSStatus();updateAgentCardStatuses();
  window.dispatchEvent(new Event("np-kirabridge-unreachable"));
  const label=error.unauthorized?localized("Nicht angemeldet","Signed out"):localized("Dienststatus nicht verfügbar","Service status unavailable");
  renderHeaderStatus("unknown",label);
  $("footer-state").textContent=label;
  if(announce)notice(label,true);
 }).finally(()=>{refreshPromise=null;});
 return refreshPromise;
}
$("inbox-refresh").addEventListener("click",loadInbox);
$("status-refresh").addEventListener("click",()=>refresh(true));
$("header-restart").addEventListener("click",()=>perform(()=>act("bridge","restart")));
let actionQueue=Promise.resolve();function perform(callback){const pending=actionQueue.then(async()=>{busy=true;try{await callback();}catch(e){notice(e.message,true);}finally{busy=false;}});actionQueue=pending.catch(()=>{});return pending;}
function renderDoctor(){
 const repairButton=$("doctor-repair");
 repairButton.disabled=doctorBusy||doctorError||doctorResult?.repair_available!==true;
 $("doctor-check").disabled=doctorBusy;
 const summary=$("doctor-summary");
 if(!doctorResult){
  if(doctorError)$("doctor-checks").replaceChildren(node("p",localized("Prüfung nicht verfügbar.","Checks unavailable.")));
  summary.textContent=doctorBusy?localized("Prüfung läuft …","Checking …"):"";
  return;
 }
 let attention=0;
 $("doctor-checks").replaceChildren(...doctorResult.checks.map(check=>{
  const state=check.status||(check.ok?"ok":"attention");
  const row=node("div",undefined,"doctor-check");
  if(check.id)row.dataset.check=check.id;
  if(state==="attention")attention++;
  const icon=node("span",state==="attention"?"!":state==="ok"?"✓":"–",state);
  icon.setAttribute("aria-hidden","true");
  const content=node("div");
  content.append(node("strong",localized(check.name,check.name_en||check.name)),
   node("p",localized(check.message,check.message_en||check.message)));
  row.append(icon,content);
  return row;
 }));
 summary.textContent=doctorBusy?localized("Prüfung läuft …","Checking …"):
  doctorError?localized("Prüfung nicht verfügbar. Zuletzt bestätigte Ergebnisse werden angezeigt.","Checks unavailable. Showing the last confirmed results."):
  attention===1?localized("1 Punkt braucht Aufmerksamkeit.","1 item needs attention."):
  attention?localized(`${attention} Punkte brauchen Aufmerksamkeit.`,`${attention} items need attention.`):
  localized("Kein Handlungsbedarf bei den geprüften Punkten.","No action needed for the checks shown.");
}
async function doctor(repair){
 if(doctorBusy||(repair&&(doctorError||doctorResult?.repair_available!==true)))return;
 doctorBusy=true;
 renderDoctor();
 notice(repair?localized("Dienste werden wiederhergestellt …","Restoring services …"):localized("Prüfung läuft …","Checking …"));
 try{
  const result=repair?await api("/api/control/doctor",{method:"POST",body:"{}"}):await observe("/api/control/doctor");
  if(!Array.isArray(result.checks))throw Error(localized("Prüfung nicht verfügbar.","Checks unavailable."));
  doctorResult=result;
  doctorError=false;
  const actions=localized(doctorResult.repaired,doctorResult.repaired_en||doctorResult.repaired)||[];
  notice(actions.length?actions.join(" · "):localized("Prüfung abgeschlossen.","Check complete."));
  if(repair)await refresh();
 }catch(error){
  doctorError=true;
  notice(error.message,true);
 }finally{
  doctorBusy=false;
  renderDoctor();
 }
}
const terminalPlaceholderText=()=>localized("Wähle eine erreichbare Sitzung aus.","Select an available session.");
const terminalCatalogLabels={
 loading:["Sitzungskatalog wird geprüft …","Checking the session catalog …"],
 complete:["Sitzungskatalog vollständig","Session catalog complete"],
 incomplete:["Sitzungskatalog unvollständig","Session catalog incomplete"],
 stale:["Sitzungskatalog veraltet","Session catalog out of date"],
 unavailable:["Sitzungskatalog nicht verfügbar","Session catalog unavailable"],
 unknown:["Status der Erfassung unbekannt","Session catalog status unknown"],
};
const terminalSourceNames={terminal_app:"Terminal.app",linux:"Linux PTY",tmux:"tmux"};
const terminalSourceLabels={
 complete:["Erfassung vollständig","Check complete"],
 incomplete:["Erfassung unvollständig","Check incomplete"],
 stale:["Erfassung veraltet","Check out of date"],
 unavailable:["Erfassung nicht verfügbar","Check unavailable"],
 unknown:["Erfassung unbekannt","Check unknown"],
};
const terminalCatalogMaxAge=30000;
const terminalCatalogExpired=()=>terminalCatalogReceivedAt!==null&&performance.now()-terminalCatalogReceivedAt>=terminalCatalogMaxAge;
const terminalCatalogInputHint=()=>localized("Eingaben sind nach einer vollständigen Prüfung der gewählten Sitzung möglich.","Input is available after a complete check of the selected session.");
function terminalCatalogTime(value){
 return typeof value==="string"&&/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)$/.test(value)&&Number.isFinite(Date.parse(value))?value:null;
}
function terminalObservationStatus(observation){
 const status=observation?.catalog_status;
 return terminalCatalogTime(observation?.observed_at)&&["complete","incomplete","stale","unavailable"].includes(status)?status:"unknown";
}
function terminalSource(selected){
 const pane=selected?.pane_id||"";
 const transport=pane.startsWith("terminal:")?"terminal_app":pane.startsWith("linux:")?"linux":/^%\d+$/.test(pane)?"tmux":null;
 return selected?.transport&&selected.transport!==transport?null:transport;
}
function terminalSourceStatus(selected){
 const transport=terminalSource(selected);
 if(!transport)return "unknown";
 const status=terminalObservationStatus(terminalTransportObservations[transport]);
 if(status==="complete"&&(!terminalObserved.has(selected)||terminalCatalogExpired()))return "stale";
 return status;
}
function terminalCatalogAllowsInput(selected){
 return ["complete","incomplete"].includes(terminalCatalogStatus)&&terminalSourceStatus(selected)==="complete";
}
function renderTerminalCatalog(){
 const state=$("terminal-state");
 const status=terminalCatalogStatus==="complete"&&terminalCatalogExpired()?"stale":terminalCatalogStatus;
 state.replaceChildren(localized(...terminalCatalogLabels[status]));
 if(status==="complete"){
  const count=sessions.length===1?localized("Eine erreichbare Sitzung","One available session"):
   sessions.length+localized(" erreichbare Sitzungen"," available sessions");
  state.append(" · ",count);
 }
 const selected=selectedTerminal();
 const source=terminalSource(selected);
 const observation=status!=="loading"?terminalTransportObservations[source]:null;
 if(status==="incomplete"&&selected&&terminalSourceStatus(selected)==="complete"){
  state.append(localized(" (alle Quellen) · Gewählte Quelle"," (all sources) · Selected source"));
 }
 if(selected&&status!=="loading"){
  const label=terminalSourceLabels[terminalSourceStatus(selected)];
  if(source)state.append(" · ",terminalSourceNames[source]," – ",localized(...label));
  else state.append(" · ",localized("Erfassung der gewählten Sitzung unbekannt","Selected session observation unknown"));
 }
 if(status==="incomplete"){
  for(const [key,name] of Object.entries(terminalSourceNames)){
   if(key===source||!Object.hasOwn(terminalTransportObservations,key))continue;
   const sourceState=terminalObservationStatus(terminalTransportObservations[key]);
   if(sourceState!=="complete")state.append(" · ",name," – ",localized(...terminalSourceLabels[sourceState]));
  }
 }
 const value=terminalCatalogTime(observation?observation.last_complete_at:terminalLastCompleteAt);
 state.append(" · ",observation?localized("Letzte vollständige Erfassung ","Last complete source check "):
  localized("Letzte vollständige Gesamterfassung ","Last complete catalog check "));
 if(value){
  const time=node("time",new Intl.DateTimeFormat(localized("de-DE","en-US"),{dateStyle:"short",timeStyle:"medium"}).format(new Date(value)));
  time.dateTime=value;
  state.append(time);
 }else state.append(localized("unbekannt","unknown"));
 if(status!=="loading"&&(selected?!terminalCatalogAllowsInput(selected):status!=="complete"))state.append(". ",terminalCatalogInputHint());
}
function renderTerminalSessions(paneId=""){
 const select=$("terminal-select");
 const placeholder=sessions.length?localized("Bitte Sitzung auswählen","Select a session"):
  terminalCatalogStatus==="complete"?localized("Keine erreichbare Sitzung","No session available"):localized("Keine Sitzung bestätigt","No session confirmed");
 const choices=[[placeholder,""],...sessions.map(session=>{
  const label=session.busy===true?localized("Programm läuft","Program is running"):
   session.busy===false?localized("Terminal wartet","Terminal is idle"):
   localized("Prozess erkannt","Process observed");
  return [session.pane_id+" · "+(terminalObserved.has(session)&&terminalSourceStatus(session)==="complete"?label:localized("Stand unbestätigt","Status unconfirmed")),session.pane_id];
 })];
 if(select.options.length!==choices.length||choices.some((choice,i)=>select.options[i].value!==choice[1])){
  select.replaceChildren(...choices.map(([text,value])=>new Option(text,value)));
 }else choices.forEach(([text],i)=>{if(select.options[i].text!==text)select.options[i].text=text;});
 select.disabled=!sessions.length;
 select.value=paneId;
}
function loadTerminals(refreshOutput=true){
 if(terminalCatalogLoad)return terminalCatalogLoad;
 if(refreshOutput){
  terminalCatalogStatus="loading";
  displayedTerminal=null;
 }
 renderTerminalCatalog();
 updateTerminalInputControls();
 terminalCatalogLoad=(terminalOutputRefresh||Promise.resolve()).then(()=>refreshTerminalCatalog(refreshOutput)).finally(()=>{terminalCatalogLoad=null;});
 return terminalCatalogLoad;
}
async function refreshTerminalCatalog(refreshOutput){
 const previousObservations=terminalTransportObservations;
 let result;
 try{
  result=await api("/api/control/terminals",{cache:"no-store"});
 }catch(_){result=null;}
 ++terminalReadGeneration;
 terminalCatalogReceivedAt=performance.now();
 terminalCatalogStatus=result?terminalObservationStatus(result):"unavailable";
 const rows=result?.sessions;
 const ids=new Set();
 if(result&&(!Array.isArray(rows)||rows.some(row=>{
  if(typeof row?.pane_id!=="string"||!row.pane_id||ids.has(row.pane_id)||
   !Number.isSafeInteger(row.expected_pid)||row.expected_pid<=0)return true;
  ids.add(row.pane_id);
  return false;
 })))terminalCatalogStatus="unknown";
 if(result?.truncated&&terminalCatalogStatus==="complete")terminalCatalogStatus="incomplete";
 if(result)terminalLastCompleteAt=terminalCatalogTime(result.last_complete_at);
 const usable=["complete","incomplete"].includes(terminalCatalogStatus);
 terminalTransportObservations=usable?{...result.transport_observations}:{};
 for(const [name,old] of Object.entries(previousObservations)){
  if(!terminalTransportObservations[name]&&old?.last_complete_at)
   terminalTransportObservations[name]={last_complete_at:old.last_complete_at};
 }
 const previous=selectedTerminal();
 terminalObserved=new Set(usable?rows:[]);
 if(terminalCatalogStatus==="complete"){
  // Native z-order changes after focus. Keep surviving options in place.
  const pending=new Map(rows.map(row=>[row.pane_id,row]));
  const stable=[];
  for(const old of sessions){
   const next=pending.get(old.pane_id);
   if(next&&next.expected_pid===old.expected_pid){stable.push(next);pending.delete(old.pane_id);}
  }
  sessions=stable.concat([...pending.values()]);
 }
 else if(usable){
  // A partial scan cannot establish absence or silently rebind a selected pane.
  const pending=new Map(rows.map(row=>[row.pane_id,row]));
  sessions=sessions.map(old=>{
   const next=pending.get(old.pane_id);
   pending.delete(old.pane_id);
   return next&&old.expected_pid===next.expected_pid?next:old;
  }).concat([...pending.values()]);
 }
 const found=terminalSelected&&sessions.find(s=>s.pane_id===previous?.pane_id&&s.expected_pid===previous?.expected_pid);
 terminalSelected=Boolean(found);
 if(!found||!terminalCatalogAllowsInput(found))displayedTerminal=null;
 renderTerminalSessions(found?.pane_id);
 renderTerminalCatalog();
 updateTerminalInputControls();
 if(found&&!terminalCatalogAllowsInput(found)){
  $("terminal-output").textContent=localized("Keine Sitzung bestätigt. Auswahl bleibt erhalten.","No session confirmed. Selection retained.");
 }else if(found&&refreshOutput){
  await readTerminal(found).catch(()=>{
   $("terminal-output").textContent=localized("Ausgabe nicht verfügbar. Prüfe die Sitzung erneut.","Output unavailable. Check the session again.");
  });
 }else if(!found){
  $("terminal-output").textContent=sessions.length?terminalPlaceholderText():
   terminalCatalogStatus==="complete"?localized("Keine Terminals gefunden. Öffne ein Terminal oder prüfe erneut.","No terminals found. Open a terminal or check again."):
   localized("Keine Sitzung bestätigt. Wähle „Prüfen“.","No session confirmed. Select Check to try again.");
 }
}
function selectedTerminal(){return sessions.find(s=>s.pane_id===$("terminal-select").value);}
async function readTerminal(selected=selectedTerminal()){
 if(!selected||!terminalCatalogAllowsInput(selected))return;
 const {pane_id,expected_pid}=selected;
 const generation=++terminalReadGeneration;
 const matchesSelection=()=>generation===terminalReadGeneration&&selectedTerminal()===selected&&terminalCatalogAllowsInput(selected);
 let result;
 try{
  result=await api("/api/control/terminal/read",{method:"POST",body:JSON.stringify({pane_id,expected_pid})});
  if(!matchesSelection())return;
  if((result.pane_id!==undefined&&result.pane_id!==pane_id)||
     (result.expected_pid!==undefined&&result.expected_pid!==expected_pid)||typeof result.text!=="string"){
   throw Object.assign(Error(terminalCatalogInputHint()),{code:"session_observation_invalid"});
  }
 }catch(error){
  if(!matchesSelection())return;
  displayedTerminal=null;
  terminalObserved.delete(selected);
  renderTerminalSessions(pane_id);
  renderTerminalCatalog();
  updateTerminalInputControls();
  throw error;
 }
 const output=$("terminal-output");
 output.textContent=result.text;
 output.scrollTop=output.scrollHeight;
 const agent=result.input_readiness?.binding?.agent_pid;
 displayedTerminal=typeof result.next_cursor==="string"&&result.next_cursor?{
  pane_id,expected_pid,cursor:result.next_cursor,agent_pid:Number.isSafeInteger(agent)&&agent>0?agent:null,
 }:null;
 updateTerminalInputControls();
}
function displayedTerminalFor(selected=selectedTerminal()){
 return selected&&displayedTerminal?.pane_id===selected.pane_id&&displayedTerminal?.expected_pid===selected.expected_pid?displayedTerminal:null;
}
function updateTerminalInputControls(){
 const waiting=!!terminalIntent;
 const selected=selectedTerminal();
 const blocked=waiting||terminalComposing||!terminalCatalogAllowsInput(selected);
 $("terminal-send").disabled=blocked||!selected;
 $("terminal-return").disabled=blocked||!displayedTerminalFor();
 $("terminal-form").setAttribute("aria-busy",String(waiting));
}
function terminalDeliveryConfirmed(intent,delivery){
 if(delivery.state!=="completed")return false;
 const result=delivery.result;
 if(intent.kind==="text"&&result?.draft_preserved===true&&result.insertion_verified===true&&result.return_sent===false&&result.submitted===false)return true;
 return result?.return_sent===true||(intent.kind==="text"&&result?.input_handed_to_transport===true&&result?.submitted===true&&result?.return_sent!==false);
}
function terminalDeliveryMessage(intent,delivery){
 const label=intent.kind==="key"?localized("Tastendruck","Keystroke"):localized("Eingabe","Input");
 if(delivery.ui_completion?.pending)return localized("Die Rückmeldung wird noch abgeglichen. Deine Eingabe bleibt erhalten.","KiraBridge is still checking the result. Your input is kept.");
 if(delivery.state==="completed"){
  if(!terminalDeliveryConfirmed(intent,delivery))return localized("Der Auftrag ist beendet, die Übergabe aber noch nicht bestätigt. Eingabe und Auftrag bleiben erhalten.","The request ended and delivery is still unconfirmed. Your input and request are kept.");
  if(delivery.result?.draft_preserved&&delivery.result?.requires_explicit_return)return localized("Text eingefügt. Bitte den gesamten Entwurf prüfen und mit Return absenden.","Text inserted. Review the entire draft and press Return to send it.");
  const confirmed=intent.kind==="key"?localized("Return zugestellt.","Return sent."):
   localized("Eingabe an das Terminal übergeben.","Input sent to the terminal.");
  return confirmed+localized(" Die Terminalausgabe zeigt das Ergebnis."," See the terminal output for the result.");
 }
 if(delivery.state==="unknown")return localized("Die Zustellung ist unklar. Eingabe und Auftrag bleiben erhalten. Bitte das Protokoll prüfen; nicht erneut senden.","Delivery is unconfirmed. Your input and request are kept. Check the activity log before sending again.");
 if(["failed","rejected","blocked","cancelled"].includes(delivery.state)){
  const error=localized(delivery.error?.message||delivery.error?.code,delivery.error?.code);
  return label+localized(" wurde nicht bestätigt"," could not be confirmed")+(error?" ("+error+")":"")+
   localized(". Deine Eingabe bleibt erhalten.",". Your input is kept.");
 }
 return delivery.state==="created"?localized("Der Auftrag wartet unter Rechte auf deine Erlaubnis.","The request is waiting for your approval under Permissions."):
  label+localized(" wird zugestellt. Deine Eingabe bleibt bis zur Bestätigung erhalten."," is being sent. Your input is kept until delivery is confirmed.");
}
async function applyTerminalDelivery(intent,value){
 const delivery=value.task||value;
 if(terminalIntent!==intent)return;
 if(delivery.id!=="input-"+intent.actionId)throw Error(localized("Die Rückmeldung konnte dem Eingabeauftrag nicht zugeordnet werden.","The response did not match this input request."));
 intent.delivery=delivery;
 if(delivery.state==="not_submitted"&&delivery.accepted===false&&delivery.started===false){
  terminalIntent=null;updateTerminalInputControls();
  notice(localized("Die Eingabe wurde vor der Ausführung abgelehnt. Dein Text bleibt erhalten.","Input was rejected before execution. Your text is preserved.")+" ("+delivery.error_code+")",true);
  return;
 }
 const finished=["completed","failed","rejected","unknown","cancelled","blocked"].includes(delivery.state);
 if(!finished||delivery.ui_completion?.pending||delivery.state==="unknown"||(delivery.state==="completed"&&!terminalDeliveryConfirmed(intent,delivery))){notice(terminalDeliveryMessage(intent,delivery),!!delivery.ui_completion?.error||delivery.state==="unknown"||(delivery.state==="completed"&&!terminalDeliveryConfirmed(intent,delivery)));return;}
 intent.settling=true;
 const selected=selectedTerminal(),same=selected?.pane_id===intent.body.pane_id&&selected?.expected_pid===intent.body.expected_pid;
 let readError=null;
 if(same){try{await readTerminal(selected);}catch(e){displayedTerminal=null;readError=e;}}
 if(terminalIntent!==intent)return;
 if(terminalDeliveryConfirmed(intent,delivery)&&intent.kind==="text"&&same&&
    selectedTerminal()?.pane_id===intent.body.pane_id&&selectedTerminal()?.expected_pid===intent.body.expected_pid&&
    terminalDraftVersion===intent.draftVersion&&$("terminal-text").value===intent.draft){
  $("terminal-text").value="";terminalDraftVersion++;
 }
 terminalIntent=null;updateTerminalInputControls();
 notice(terminalDeliveryMessage(intent,delivery)+(readError?localized(" Die Terminalausgabe konnte noch nicht aktualisiert werden."," The terminal output could not be refreshed yet."):""),delivery.state!=="completed"||!!readError);
}
async function pollTerminalInput(intent=terminalIntent){
 if(!intent||terminalIntent!==intent||intent.polling||intent.settling)return;
 intent.polling=true;
 try{await applyTerminalDelivery(intent,await api("/api/control/terminal/input/"+encodeURIComponent(intent.actionId),{cache:"no-store"}));}
 catch(e){if(terminalIntent===intent)notice(localized("Der Zustellstatus ist noch unklar. Eingabe und Auftrag bleiben erhalten. ","Delivery is still unconfirmed. Your input and request are kept. ")+e.message,true);}
 finally{intent.polling=false;}
}
function sendTerminalInput(kind){
 if(terminalIntent||terminalComposing||terminalComposeEnter)return;
 const selected=selectedTerminal();
 if(!selected){notice(localized("Bitte zuerst eine Sitzung wählen.","Select a session first."),true);return;}
 if(!terminalCatalogAllowsInput(selected)){notice(terminalCatalogInputHint(),true);return;}
 const draft=$("terminal-text").value;
 if(kind==="text"&&draft===""){notice(localized("Text eingeben oder Return verwenden.","Enter text or press Return."),true);return;}
 const body={pane_id:selected.pane_id,expected_pid:selected.expected_pid,text:kind==="key"?"":draft,action_id:uuid()};
 if(kind==="key"){
  const observed=displayedTerminalFor(selected);
  if(!observed){notice(localized("Bitte zuerst die aktuelle Terminalansicht prüfen.","Check the current terminal output first."),true);return;}
  body.key="enter";body.expected_cursor=observed.cursor;
  if(observed.agent_pid!==null)body.expected_agent_pid=observed.agent_pid;
 }
 // Freeze the displayed view and identity at the physical intent, before the
 // shared action queue can run another refresh or selection change.
 const intent={kind,body:Object.freeze(body),actionId:body.action_id,draft,draftVersion:terminalDraftVersion,polling:false,settling:false};
 terminalIntent=intent;terminalLastIntent=intent;updateTerminalInputControls();notice(localized("Eingabe wird zugestellt …","Sending input …"));
 perform(async()=>{
  const current=sessions.find(session=>session.pane_id===body.pane_id&&session.expected_pid===body.expected_pid);
  if(!current||!terminalCatalogAllowsInput(current)){
   terminalIntent=null;updateTerminalInputControls();notice(terminalCatalogInputHint(),true);return;
  }
  try{await applyTerminalDelivery(intent,await api("/api/control/terminal/input",{method:"POST",body:JSON.stringify(intent.body)}));}
  catch(e){if(terminalIntent===intent)notice(localized("Die Zustellung ist noch unklar. Eingabe und Auftrag bleiben erhalten. ","Delivery is still unconfirmed. Your input and request are kept. ")+e.message,true);}
  if(terminalIntent===intent)pollTerminalInput(intent);
 });
}
function bindTerminalInput(){
 const form=$("terminal-form");
 $("terminal-text").addEventListener("input",()=>{terminalDraftVersion++;});
 form.addEventListener("compositionstart",()=>{terminalComposing=true;updateTerminalInputControls();});
 form.addEventListener("compositionend",()=>{terminalComposing=false;updateTerminalInputControls();});
 form.addEventListener("keydown",event=>{
  if(event.key!=="Enter")return;
  if(event.isComposing||terminalComposing||event.keyCode===229){terminalComposeEnter=true;setTimeout(()=>{terminalComposeEnter=false;},0);return;}
  event.preventDefault();
  if(event.repeat||terminalIntent)return;
  sendTerminalInput(event.target===$("terminal-return")||(event.target===$("terminal-text")&&$("terminal-text").value==="")?"key":"text");
 });
 form.addEventListener("submit",event=>{event.preventDefault();sendTerminalInput("text");});
 $("terminal-return").addEventListener("click",()=>sendTerminalInput("key"));
 $("terminal-output").addEventListener("keydown",event=>{
  if(event.key!=="Enter")return;
  event.preventDefault();
  if(event.repeat||event.isComposing||event.keyCode===229||terminalComposing||terminalIntent)return;
  sendTerminalInput("key");
 });
 updateTerminalInputControls();
}
const decidingTasks=new Set();
let approvalRead=0,approvalLoading=false;
async function loadApprovals(){
  const read=++approvalRead;
  approvalLoading=true;
  try{
    const data=await observe("/api/tasks");
    const approvals=$("approvals"),pending=(data.tasks||[]).filter(t=>t.state==="created");
    if(read!==approvalRead)return;
    const items=document.createDocumentFragment();
    for(const task of pending){
      const detail=await observe("/api/tasks/"+encodeURIComponent(task.id));
      if(read!==approvalRead)return;
      if(detail.task.state!=="created")continue;
      const item=node("div",undefined,"approval"),buffer=detail.task.input_buffer;
      const waiting=buffer?.state==="waiting";
      item.append(node("p",(names[task.principal]||task.principal)+" · "+task.operation+" · "+JSON.stringify(detail.task.args||{})));
      if(waiting)item.append(node("p",localized("Noch nicht zugestellt · verfällt um ","Not yet delivered · expires at ")+
       new Date(buffer.expires*1000).toLocaleTimeString(localized("de-DE","en-US"))));
      for(const decision of ["approve","deny"]){
        const b=node("button",decision==="approve"?(waiting?localized("Jetzt senden","Send now"):localized("Erlauben","Approve")):localized("Ablehnen","Deny"));
        b.disabled=decidingTasks.has(task.id);
        b.addEventListener("click",()=>{
          if(decidingTasks.has(task.id))return;
          decidingTasks.add(task.id);
          item.querySelectorAll("button").forEach(button=>button.disabled=true);
          perform(async()=>{
            let message;
            try{
              await api("/api/tasks/"+encodeURIComponent(task.id)+"/"+decision,{method:"POST",body:JSON.stringify({request_hash:detail.request_hash})});
            }catch(error){
              message=error.code==="state_conflict"?
                localized("Der Auftragsstatus hat sich geändert.","The task state changed."):
                error.transport||(!error.code&&!error.unauthorized)?
                localized("Antwort fehlt. Der Ausgang ist unklar. Prüfe den Auftragsstatus.","No response. The outcome is unknown. Check the task status."):error.message;
            }finally{decidingTasks.delete(task.id);}
            await loadApprovals();
            if(message)notice(message,true);
            else await refresh(true);
          }).catch(async error=>{
            decidingTasks.delete(task.id);
            await loadApprovals();
            notice(error.message,true);
          });
        });
        item.append(b);
      }
      items.append(item);
    }
    if(!items.childElementCount)items.append(node("p",localized("Keine offenen Freigaben.","No approvals waiting."),"small"));
    approvals.replaceChildren(items);
  }catch(e){if(read===approvalRead)notice(e.message,true);}
  finally{if(read===approvalRead)approvalLoading=false;}
}
const workerLabels={
 working:["Arbeitet","Working"],ready:["Bereit","Ready"],blocked:["Blockiert","Blocked"],
 done:["Fertig","Done"],unknown:["Zustand nicht erkannt","State not recognised"]
};
const workerCards=new Map();
let workerComplete=false,workerRequest=null,workerExpiry=null,workerFocusPending=false;
const WORKER_INTERVAL=12000,WORKER_RETRY_MAX=60000;
let workerNextPoll=0,workerRetry=WORKER_INTERVAL;
function workersVisible(){
 return !document.hidden&&activeView==="overview"&&!$("overview-home").hidden;
}
async function focusWorker(pid){
 const worker=workerCards.get(pid);
 // The server checks this exact process generation again before it switches tabs.
 if(workerFocusPending||!worker?.generation||!workersVisible())return;
 const {pane_id,expected_pid,agent_pid,cli}=worker;
 const target={pane_id,expected_pid,agent_pid,cli,generation:worker.generation};
 workerFocusPending=true;
 const error=$("worker-error");
 error.hidden=true;
 try{
  const result=await observe("/api/control/workers/focus",{method:"POST",body:JSON.stringify(target)});
  if(result.focused!==true)throw Error();
 }catch{
  error.textContent=localized("Tabwechsel nicht bestätigt. Bitte prüfe die Sitzung.","Tab switch unconfirmed. Check the session.");
  error.hidden=false;
 }finally{
  workerFocusPending=false;
  if(!error.hidden)loadWorkers();
 }
}
function reconcileWorkers(data){
 const current=new Set();
 for(const item of data.workers){
  const pid=item.agent_pid;
  if(current.has(pid))continue;
  current.add(pid);
  let old=workerCards.get(pid);
  if(old?.generation&&item.generation&&old.generation!==item.generation){
   // A new kernel birth proves that the previous process has ended.
   old.card?.remove();
   old=null;
  }
  if(old?.generation&&!item.generation){
   old.live=false;
   continue;
  }
  // A proven process is a confirmed session, also when its screen could not be read.
  const live=Boolean(item.generation);
  const known=live&&item.state!=="unknown"&&Object.hasOwn(workerLabels,item.state);
  // Never transfer a previous assignment to a different shell or CLI.
  const same=old&&old.expected_pid===item.expected_pid&&old.cli===item.cli;
  workerCards.set(pid,{...item,live,card:old?.card,
   state:known?item.state:!live&&same?old.state:"unknown",
   assignment:!known&&same?old.assignment:item.assignment});
 }
 const ended=new Set(data.ended);
 for(const [pid,worker] of workerCards){
  if(current.has(pid))continue;
  if(ended.has(pid)){
   worker.card?.remove();
   workerCards.delete(pid);
  }else worker.live=false;
 }
 workerComplete=true;
}
function renderWorkers(){
 const host=$("worker-cards"),status=$("worker-status");
 $("worker-heading").textContent=localized("Einzel-Worker","Individual workers");
 const message=!workerComplete?localized("Sitzungsstand unbestätigt","Session status unconfirmed"):
  workerCards.size?"":localized("Keine lokalen CLI-Sitzungen","No local CLI sessions");
 if(status.textContent!==message)status.textContent=message;
 for(const worker of workerCards.values()){
  const {pane_id,agent_pid,cli,state,assignment}=worker;
  const live=workerComplete&&worker.live;
  let card=worker.card;
  if(!card){
   card=worker.card=node("button",undefined,"np-button worker-card");
   card.type="button";
   card.append(node("span","W","worker-badge"),node("strong"),
    node("span",undefined,"worker-light"),node("span",undefined,"worker-state"),
    node("span",undefined,"worker-freshness"),node("span",undefined,"worker-assignment"));
   card.addEventListener("click",()=>focusWorker(agent_pid));
   host.append(card);
  }
  // Native disabled blurs the selected button. Guard activation in focusWorker instead.
  card.setAttribute("aria-disabled",String(!worker.generation));
  const stale=localized("Stand unbestätigt","Status unconfirmed");
  card.title=worker.generation?localized("Terminal-Tab öffnen","Open Terminal tab"):stale;
  card.dataset.state=live?state:"unknown";
  const update=(selector,value)=>{
   const field=card.querySelector(selector);
   if(field.textContent!==value)field.textContent=value;
  };
  update("strong",cli+" · "+pane_id);
  update(".worker-state",localized(...workerLabels[state]));
  update(".worker-freshness",live?localized("Bestätigt","Confirmed"):stale);
  update(".worker-assignment",localized("Auftrag: ","Assignment: ")+
   (assignment||localized("unbekannt","unknown")));
 }
}
function invalidateWorkers(){
 clearTimeout(workerExpiry);
 workerComplete=false;
 renderWorkers();
}
async function loadWorkers(automatic=false){
 // The main four-second timer is not a request cadence for native sweeps.
 // Leave a gap after completion and back off if the Core is busy/unavailable.
 if(!workersVisible()||workerRequest||workerFocusPending||
    (automatic&&performance.now()<workerNextPoll))return;
 const request=new AbortController();
 workerRequest=request;
 let success=false;
 // Allow the Mac catalog (29 s), local RPC margin (2 s) and HTTP response (1 s).
 const deadline=setTimeout(()=>request.abort(),32000);
 try{
  const data=await api("/api/control/workers",{cache:"no-store",signal:request.signal});
  if(request.signal.aborted||!Array.isArray(data.workers))throw Error();
  if(!workersVisible())return;
  // A partial inventory cannot prove that a previously observed tab has closed.
  if(data.complete!==true){invalidateWorkers();return;}
  reconcileWorkers(data);
  success=true;
  clearTimeout(workerExpiry);
  // Longer than the request deadline: one slow read must not void the cards.
  workerExpiry=setTimeout(invalidateWorkers,40000);
  renderWorkers();
 }catch{if(workerRequest===request)invalidateWorkers();}
 finally{
  clearTimeout(deadline);
  if(workerRequest===request){
   workerRequest=null;
   workerRetry=success?WORKER_INTERVAL:Math.min(WORKER_RETRY_MAX,workerRetry*2);
   workerNextPoll=performance.now()+workerRetry;
  }
 }
}
let overviewVisible=workersVisible();
function workerVisibilityChanged(){
 const visible=workersVisible(),changed=visible!==overviewVisible;
 overviewVisible=visible;
 if(visible){
  if(changed)refreshConnections();
  if(changed||!workerComplete)loadWorkers();
 }else if(changed){
  workerRequest?.abort();
  workerRequest=null;
  invalidateWorkers();
 }
}
// A language or details update can write the same hidden attribute again.
const workerViews=new MutationObserver(()=>{
 if(workersVisible()!==overviewVisible)workerVisibilityChanged();
});
for(const id of ["overview","overview-home"])workerViews.observe($(id),{attributeFilter:["hidden"]});
document.addEventListener("visibilitychange",workerVisibilityChanged);

function initFamilyLayout(){
 const workspace=$("family-workspace"),key="kirabridge.family-layout.v1",compact=matchMedia("(max-width:1180px)");
 const root=document.documentElement;
 let saved={};try{saved=JSON.parse(localStorage.getItem(key)||"{}")||{};}catch(_){/* Existing preference may be unreadable. */}
 const state={leftCollapsed:typeof saved.leftCollapsed==="boolean"?saved.leftCollapsed:null,
  rightCollapsed:typeof saved.rightCollapsed==="boolean"?saved.rightCollapsed:null};
 const compactDefault=()=>root.dataset.nativeFamilyLayout
  ? root.dataset.nativeFamilyLayout==="compact" : compact.matches;
 const collapsed=side=>state[side+"Collapsed"]??compactDefault();
 const toggles=[...document.querySelectorAll("[data-panel-toggle]")];
 if(!nativeConsole)$("agent-sidebar").append(document.querySelector(".cli-section"));
 function update(save=false){
  for(const side of ["left","right"])workspace.classList.toggle(side+"-collapsed",collapsed(side));
  for(const button of toggles){
   const side=button.dataset.panelToggle;
   const replaced=root.hasAttribute("data-native-showbox-"+side);
   button.disabled=replaced;
   button.setAttribute("aria-expanded",String(!replaced&&!collapsed(side)));
  }
  if(save)try{localStorage.setItem(key,JSON.stringify(state));}catch(_){/* Layout preference is optional. */}
 }
 update();compact.addEventListener("change",()=>update());
 new MutationObserver(()=>update()).observe(root,{attributeFilter:[
  "data-native-family-layout","data-native-showbox-left","data-native-showbox-right",
 ]});
 for(const button of toggles)button.addEventListener("click",()=>{
  const side=button.dataset.panelToggle;
  state[side+"Collapsed"]=!collapsed(side);update(true);
 });
}
document.querySelectorAll("[data-view]").forEach(b=>b.addEventListener("click",()=>showView(b.dataset.view)));document.querySelectorAll("[data-go]").forEach(b=>b.addEventListener("click",()=>showView(b.dataset.go)));document.querySelectorAll('input[name="permission"]').forEach(n=>n.addEventListener("change",()=>{document.querySelectorAll('input[name="permission"]').forEach(r=>delete r.dataset.edited);n.dataset.edited="true";}));
$("reset-family-layout").addEventListener("click",()=>{try{localStorage.removeItem("kirabridge.family-layout.v1");}catch(_){/* Layout preference is optional. */}location.reload();});
$("permissions-save").addEventListener("click",()=>{
 const chosen=document.querySelector('input[name="permission"]:checked');
 perform(async()=>{
  if(!chosen)throw Error(localized("Wähle eine Rechtestufe.","Select an access level."));
  await api("/api/control/permissions",{method:"POST",body:JSON.stringify({level:chosen.value})});
  document.querySelectorAll('input[name="permission"]').forEach(n=>delete n.dataset.edited);
  await refresh(true);
 });
});
$("refresh").addEventListener("click",()=>refresh(true));
$("voice-retry").addEventListener("click",refreshConnections);
$("doctor-check").addEventListener("click",()=>doctor(false));
$("doctor-repair").addEventListener("click",()=>perform(()=>doctor(true)));
$("protocol-open").addEventListener("click",()=>window.open("/protocol","kirabridge-protocol","width=1000,height=750,resizable=yes,scrollbars=yes"));
$("terminal-refresh").addEventListener("click",()=>perform(async()=>{await loadTerminals();await pollTerminalInput();}));
$("terminal-select").addEventListener("change",()=>{
 displayedTerminal=null;terminalDraftVersion++;terminalReadGeneration++;
 $("terminal-output").textContent=terminalPlaceholderText();
 const selection=selectedTerminal();terminalSelected=Boolean(selection);
 renderTerminalCatalog();updateTerminalInputControls();
 if(!selection)return;
 perform(async()=>{
  if(terminalCatalogLoad)await terminalCatalogLoad;
  if(selectedTerminal()?.pane_id===selection.pane_id&&selectedTerminal()?.expected_pid===selection.expected_pid)await readTerminal();
 });
});
$("terminal-new-codex").addEventListener("click",()=>perform(async()=>{
 await act("codex","start");
 await loadTerminals();
}));
for(const button of document.querySelectorAll("[data-details-clear]"))button.addEventListener("click",clearDetails);
const properties=$("inline-agent-details"),tabButtons=[...properties.querySelectorAll("[data-agent-tab]")];
for(const tab of tabButtons)tab.addEventListener("click",()=>selectPropertyTab(tab.dataset.agentTab));
properties.addEventListener("keydown",event=>{
 if(event.key==="Escape"){
  event.preventDefault();clearDetails();return;
 }
 const index=tabButtons.indexOf(event.target);
 if(index<0)return;
 const next={ArrowLeft:(index-1+tabButtons.length)%tabButtons.length,
  ArrowRight:(index+1)%tabButtons.length,Home:0,End:tabButtons.length-1}[event.key];
 if(next===undefined)return;
 event.preventDefault();selectPropertyTab(tabButtons[next].dataset.agentTab,true);
});
bindTerminalInput();initTheme();if(!nativeConsole){
 initFamilyLayout();
 if(new URLSearchParams(location.search).get("workspace")==="kiros")showView("kiros");
}
$("agents-reload").addEventListener("click",()=>loadAgentCards(true,true));
window.addEventListener("np-kirabridge-language",()=>{
 if(activeView==="permissions")loadApprovals();
 renderTerminalSessions($("terminal-select").value);
 renderTerminalCatalog();
 renderWorkers();
 $("terminal-text").placeholder=localized("Text eingeben und mit Enter senden …","Enter text and press Enter …");
 $("terminal-return").title=localized("Return an die angezeigte Sitzung senden","Send Return to the displayed session");
 if(!selectedTerminal()&&!$("terminal-select").disabled)$("terminal-output").textContent=terminalPlaceholderText();
 renderConnections();
 if(channelSnapshot)renderChannel(channelSnapshot);
 if(statusData&&!statusError)renderStatus(statusData);else{
  renderHeaderStatus("unknown",statusError?localized("Dienststatus nicht verfügbar","Service status unavailable"):localized("Dienststatus wird geprüft","Checking service status"));
  renderServices();renderStatusTime();
 }
 renderDoctor();
 renderCoordinatorSummary();
 if(agentCatalog||agentError)renderAgentCards();
});
setInterval(()=>{
 if(document.hidden)return;
 loadWorkers(true);
 if(terminalIntent)pollTerminalInput();
 refresh();
 if(activeView==="permissions"&&!busy&&!approvalLoading)loadApprovals();
 if(activeView==="terminals"&&!busy&&!terminalCatalogLoad&&!terminalOutputRefresh){
  if(terminalCatalogExpired()||terminalCatalogStatus==="unavailable"||selectedTerminal()&&!terminalCatalogAllowsInput(selectedTerminal()))loadTerminals(false);
  else if(selectedTerminal())terminalOutputRefresh=readTerminal().catch(error=>notice(error.message,true)).finally(()=>{terminalOutputRefresh=null;});
 }
},4000);
loadWorkers();
loadAgentCards();
refresh();

$("mobile-process").addEventListener("change",mobileControls);$("mobile-start").addEventListener("click",()=>{const service=$("mobile-process").value;perform(()=>act(service,"start"));});$("mobile-restart").addEventListener("click",()=>{const service=$("mobile-process").value;perform(()=>act(service,"restart"));});

// The inventory is never part of periodic status refreshes. Catalog entries are
// observations, not commands. Render all bundle and action data as plain text.
function bindAppleCatalog(){
 const root=$("apple-catalog");
 if(!root)return;
 const search=$("apple-search"),filter=$("apple-filter"),reload=$("apple-reload");
 const results=$("apple-results"),status=$("apple-status");
 let apps=null,busy=false,error=false,labels;
 function badge(key){
  const mark=node("span",labels[key],"apple-mark");
  mark.dataset.proof=key;
  return mark;
 }
 function render(){
  if(!apps){
   status.textContent=error?localized("Katalog nicht verfügbar. Bitte neu laden.","Catalog unavailable. Try reloading."):
    busy?localized("Apple-Apps werden erfasst …","Reading Apple apps …"):"";
   return;
  }
  const query=search.value.trim().toLocaleLowerCase(),selected=filter.value;
  const rows=document.createDocumentFragment();
  let count=0;
  for(const app of apps){
   const actions=app.actions.filter(action=>!selected||action.status===selected);
   const blocked=app.blocker||!app.actions.length;
   if(!actions.length&&!(blocked&&(!selected||selected==="blocked")))continue;
   const terms=[app.name,app.bundle,app.version,app.build,app.blocker,
    ...actions.flatMap(a=>[a.title,a.id,a.version,a.language,a.evidence,a.limit])];
   if(query&&!terms.join(" ").toLocaleLowerCase().includes(query))continue;
   count++;
   const row=node("details"),summary=node("summary"),meta=node("span",undefined,"apple-meta");
   meta.append(node("strong",app.name||app.bundle),node("span",[app.version,app.build&&"("+app.build+")"].filter(Boolean).join(" "),"small"));
   summary.append(meta);
   const states=new Set(actions.map(a=>a.status));
   if(blocked&&(!selected||selected==="blocked"))states.add("blocked");
   for(const state of states)summary.append(badge(state));
   row.append(summary,node("p",app.bundle,"small"));
   if(app.blocker)row.append(node("p",app.blocker,"apple-limit"));
   for(const action of actions){
    const section=node("section"),title=node("h3",action.title||action.id);
    title.append(badge(action.status));
    section.append(title,node("p",[action.id,action.version,action.language].filter(Boolean).join(" · "),"small"));
    if(action.evidence)section.append(node("p",action.evidence));
    if(action.limit)section.append(node("p",action.limit,"apple-limit"));
    row.append(section);
   }
   rows.append(row);
  }
  results.replaceChildren(rows);
  status.textContent=!apps.length?localized("Keine Apple-Apps erfasst.","No Apple apps recorded."):
   count?localized(count+" von "+apps.length+" Apps",count+" of "+apps.length+" apps"):
   localized("Keine Treffer. Suche oder Filter ändern.","No matches. Change the search or filter.");
 }
 function translate(){
  labels={live:localized("Live geprüft","Live check"),adapter:localized("Adaptertest","Adapter test"),
   resources:localized("Ressourcen","Resources"),blocked:localized("Blockiert","Blocked")};
  $("apple-tab").textContent=localized("Apple-Apps","Apple apps");
  $("apple-heading").textContent=localized("Apple-Apps","Apple apps");
  $("apple-hint").textContent=localized("Aktionen und Nachweise auf diesem Mac","Actions and evidence on this Mac");
  $("apple-search-label").textContent=localized("App oder Aktion suchen","Find an app or action");
  $("apple-filter-label").textContent=localized("Nachweis","Evidence");
  reload.textContent=localized("Neu laden","Reload");
  const current=filter.value;
  filter.replaceChildren(new Option(localized("Alle","All"),""),...Object.entries(labels).map(([id,label])=>new Option(label,id)));
  filter.value=current;
  render();
 }
 async function load(){
  if(busy)return;
  busy=true;error=false;apps=null;
  reload.disabled=true;
  results.setAttribute("aria-busy","true");
  results.replaceChildren();
  render();
  try{
   const data=await observe("/api/apple-apps",{cache:"no-store"});
   if(!Array.isArray(data.apps)||!data.apps.every(app=>Array.isArray(app?.actions)&&
      app.actions.every(action=>Object.hasOwn(labels,action?.status))))throw Error();
   apps=data.apps;
  }catch(_){error=true;}
  finally{
   busy=false;reload.disabled=false;
   results.setAttribute("aria-busy","false");
   render();
  }
 }
 translate();
 window.addEventListener("kb-apple-open",()=>{root.open=true;if(!apps)load();});
 reload.addEventListener("click",load);
 search.addEventListener("input",render);
 filter.addEventListener("change",render);
 window.addEventListener("np-kirabridge-language",translate);
}
bindAppleCatalog();

// App cards: find an action, read what it needs, check it, run it. Search and descriptions
// come from the same index MCP clients use. Running is an explicit click and goes through
// the normal task, permission and root checks. All card text is plain text.
function bindAppCards(){
 const root=$("app-cards");
 if(!root)return;
 const search=$("cards-search"),apps=$("cards-app"),effects=$("cards-effect");
 const file=$("cards-file"),reload=$("cards-reload");
 const results=$("cards-results"),status=$("cards-status"),more=$("cards-more");
 const view=$("appcards");
 let data=null,rows=[],ticket=0,message="",delay=null;
 let icons={},pictures=[],asked=false;
 function glyph(kind,name){
  const shape=(tag,values)=>{const n=document.createElementNS("http://www.w3.org/2000/svg",tag);
   for(const [key,value] of Object.entries(values))n.setAttribute(key,value);return n;};
  const svg=shape("svg",{viewBox:"0 0 32 32"});
  svg.append(shape("rect",{x:1.5,y:1.5,width:29,height:29,rx:7}));
  if(kind==="tool")svg.append(shape("path",{d:"M8 11l6 5-6 5M16 22h8"}));
  else{const text=shape("text",{x:16,y:21.5});text.textContent=(name.match(/[\p{L}\p{N}]/u)||["?"])[0].toUpperCase();svg.append(text);}
  return svg;
 }
 async function paint(slot){
  const icon=icons[slot.dataset.card],kind=icon?.kind||"missing";
  if(slot.dataset.shown===kind)return;
  slot.dataset.shown=kind;
  if(kind!=="app"){slot.replaceChildren(glyph(kind,slot.dataset.name));return;}
  try{
   // Drawn on a canvas: the console policy allows no data: or blob: images.
   const bytes=Uint8Array.from(atob(icon.png),c=>c.charCodeAt(0));
   const image=await createImageBitmap(new Blob([bytes],{type:"image/png"}));
   const canvas=node("canvas");canvas.width=image.width;canvas.height=image.height;
   canvas.getContext("2d").drawImage(image,0,0);
   slot.replaceChildren(canvas);
  }catch(_){slot.replaceChildren(glyph("missing",slot.dataset.name));}
 }
 function picture(cardId,name){
  const slot=node("span",undefined,"cards-icon");
  // The app name stands next to it, so the picture is decoration for screen readers.
  slot.setAttribute("aria-hidden","true");
  slot.dataset.card=cardId;slot.dataset.name=name;
  pictures.push(slot);paint(slot);
  return slot;
 }
 async function loadIcons(){
  if(asked)return;
  asked=true;
  try{
   icons=(await observe("/api/app-cards/icons",{cache:"no-store"})).icons||{};
   pictures.forEach(paint);
  }catch(_){asked=false;} // Placeholders stay; the next search tries again.
 }
 const statusText=key=>({
  reported:localized("Belegt, unsigniert","Evidence, unsigned"),
  carried:localized("Übernommen, nicht neu geprüft","Carried over, not re-tested"),
  tested_once:localized("Einmal geprüft","Tested once"),
  native_verified:localized("Signiert belegt","Signed evidence"),
  approved:localized("Freigegeben","Approved"),
  unverified:localized("Ohne passenden Beleg","No matching evidence"),
  recheck:localized("Anderer App-Stand","Different app build"),
  incompatible:localized("Nicht passend","Incompatible"),
  blocked:localized("Gesperrt","Revoked"),
 }[key]||localized("Unbekannt","Unknown"));
 const effectText=key=>({read:localized("liest","reads"),write:localized("ändert","changes"),
  destructive:localized("löscht","deletes")}[key]||key);
 const reasonText=key=>({
  app_not_installed:localized("App ist nicht installiert","App is not installed"),
  tool_runner_missing:localized("Werkzeug-Ausführer fehlt","Tool runner is missing"),
  adapter_library_missing:localized("Adapterbibliothek fehlt","Adapter library is missing"),
  adapter_library_outdated:localized("Adapterbibliothek ist zu alt für Fotos",
   "Adapter library is too old for Photos"),
  photos_runner_missing:localized("App Atlas ist zu alt für Fotos","App Atlas is too old for Photos"),
  logic_runner_missing:localized("App Atlas ist zu alt für Logic-Projekte","App Atlas is too old for Logic projects"),
  macos_too_old:localized("macOS 13 oder neuer nötig","macOS 13 or newer required"),
  helper_missing:localized("Fotos-Hilfs-App ist nicht eingerichtet","Photos helper app is not set up"),
  helper_outdated:localized("Fotos-Hilfs-App muss neu gebaut werden","Photos helper app needs a rebuild"),
  helper_invalid:localized("Signatur der Fotos-Hilfs-App ist ungültig",
   "Photos helper app has an invalid signature"),
 }[key]||key);
 function outcome(reply){
  if(reply.state==="completed"){
   const value=reply.result?.value;
   if(reply.result&&reply.result.success===false)
    return localized("Nicht ausgeführt","Not done")+": "+(reply.result.error||"");
   return localized("Ausgeführt","Done")+(value===null||value===undefined?"":": "+
    (typeof value==="string"?value:JSON.stringify(value)))+" · "+
    localized("Rückmeldung der App, nicht nachgeprüft","Reported by the app, not re-checked");
  }
  if(reply.state==="pending_approval")return localized("Wartet auf deine Freigabe.","Waiting for your approval.");
  if(reply.state==="unknown")return localized("Ausgang unklar. In der App prüfen, nicht wiederholen.",
   "Outcome unknown. Check the app; do not repeat.");
  if(reply.state==="failed")return localized("Nicht ausgeführt","Not done")+": "+(reply.error||reply.result?.error||"");
  return localized("Auftrag läuft","Task running")+": "+reply.task_id;
 }
 function checked(reply){
  if(reply.error)return reply.error.message||reply.error.code;
  if(!reply.ready)return localized("Noch nicht ausführbar","Not ready")+": "+
   reply.problems.map(p=>p.message).join(" · ");
  const targets=reply.targets.map(t=>t.parameter+": "+(t.checked?
   (t.exists?(t.kind==="directory"?localized("Ordner vorhanden","folder exists"):
    localized("Datei vorhanden","file exists")):localized("noch nicht vorhanden","does not exist yet")):
   localized("erst die App kennt das Objekt","only the app knows this object")));
  return [localized("Werte passen. Nichts wurde ausgeführt.","Values fit. Nothing was run."),...targets].join(" · ");
 }
 function form(action){
  const box=node("form"),fields={};
  for(const spec of action.parameters){
   const label=node("label",undefined,"np-field");
   const input=node(spec.type==="choice"?"select":"input");
   input.name=spec.name;
   if(spec.type==="choice"){
    for(const choice of spec.choices){const option=node("option",choice);option.value=choice;input.append(option);}
   }else{
    input.type=spec.type==="integer"?"number":spec.type==="boolean"?"checkbox":"text";
    input.required=spec.type!=="boolean"&&spec.type!=="text";
    if(spec.min!==undefined)input.min=spec.min;
    if(spec.max!==undefined)input.max=spec.max;
   }
   const folder=spec.kind==="directory"&&(spec.type==="input_file"||spec.type==="output_file");
   const hint=[spec.hint,folder?localized("Ordner","folder"):"",spec.unit,
    spec.min!==undefined&&spec.max!==undefined?spec.min+"–"+spec.max:""].filter(Boolean).join(", ");
   label.append(node("span",spec.label+(hint?" ("+hint+")":"")),input);
   if(spec.values_from_action){
    const from=node("button",localized("Werte über die passende Aktion ansehen",
     "Look up values with the matching action"),"np-button quiet");
    from.type="button";
    from.addEventListener("click",()=>{apps.value="";effects.value="";search.value=spec.values_from_action;load();});
    label.append(from);
   }
   fields[spec.name]={input,type:spec.type};
   box.append(label);
  }
  const values=()=>{
   const params={};
   for(const [name,field] of Object.entries(fields))params[name]=field.type==="integer"?
    Number(field.input.value):field.type==="boolean"?field.input.checked:field.input.value;
   return {card_id:action.card_id,action_id:action.action_id,params};
  };
  const buttons=node("div",undefined,"cards-buttons");
  const check=node("button",localized("Prüfen","Check"),"np-button quiet");
  check.type="button";
  const run=node("button",localized("Ausführen","Run"),"np-button");
  run.type="submit";
  if(action.examples.length){
   const example=node("button",localized("Beispiel einsetzen","Fill in example"),"np-button quiet");
   example.type="button";
   example.addEventListener("click",()=>{
    for(const [name,value] of Object.entries(action.examples[0])){
     const field=fields[name];
     if(!field)continue;
     if(field.type==="boolean")field.input.checked=value===true||value==="true";else field.input.value=value;
    }
   });
   buttons.append(example);
  }
  buttons.append(check,run);
  const note=node("p",undefined,"small");
  note.setAttribute("role","status");
  box.append(buttons,note);
  check.addEventListener("click",async()=>{
   check.disabled=true;
   note.textContent=localized("Wird geprüft …","Checking …");
   try{note.textContent=checked(await api("/api/app-cards/preflight",{method:"POST",body:JSON.stringify(values())}));}
   catch(error){note.textContent=error.message;}
   finally{check.disabled=false;}
  });
  box.addEventListener("submit",async event=>{
   event.preventDefault();
   run.disabled=true;
   note.textContent=localized("Wird ausgeführt …","Running …");
   try{
    note.textContent=outcome(await api("/api/app-cards/run",{method:"POST",body:JSON.stringify(
     {request_id:uuid(),...values()})}));
   }catch(error){
    // A lost reply does not prove that nothing happened.
    note.textContent=error.transport?localized("Keine Antwort. In der App prüfen, nicht wiederholen.",
     "No reply. Check the app; do not repeat."):error.message;
   }finally{run.disabled=false;}
  });
  return box;
 }
 async function open(item,row){
  const body=node("div",localized("Wird geladen …","Loading …"),"small");
  item.append(body);
  try{
   const action=await observe("/api/app-cards/describe?"+new URLSearchParams(
    {card_id:row.card_id,action_id:row.action_id,language:localized("de","en")}));
   const facts=[action.app+(action.app_version?" "+action.app_version:""),effectText(action.effect),
    action.on_existing==="fail"?localized("überschreibt nicht","never overwrites"):
    action.on_existing==="replace"?localized("ersetzt Vorhandenes","replaces existing"):"",
    action.available?"":reasonText(action.unavailable_reason),
    action.permissions.some(p=>p.startsWith("automation:"))?
     localized("macOS kann nach der Automationsfreigabe für die App fragen",
      "macOS may ask to allow automation of the app"):""];
   const technical=node("details");
   technical.append(node("summary",localized("Technische Angaben","Technical details")),
    node("p",[action.card_id,"v"+action.card_version,action.action_id,
     action.routes.map(r=>r.kind).join(", ")].join(" · "),"small"));
   body.className="";
   body.replaceChildren(...[action.description?node("p",action.description):null,
    node("p",facts.filter(Boolean).join(" · "),"small"),form(action),technical].filter(Boolean));
  }catch(error){body.textContent=error.message;}
 }
 function render(){
  pictures=[];
  more.hidden=!data||data.next_offset===null||data.next_offset===undefined;
  if(!data){status.textContent=message;results.replaceChildren();return;}
  const list=document.createDocumentFragment();
  if(!rows.length&&!search.value.trim()&&!apps.value&&!effects.value){
   for(const app of data.apps){
    const pick=node("button",app.app+" · "+app.actions+" "+localized("Aktionen","actions"),"np-button quiet cards-app");
    pick.type="button";
    pick.prepend(picture(app.card_id,app.app));
    pick.addEventListener("click",()=>{apps.value=app.card_id;load();});
    list.append(pick);
   }
  }
  for(const row of rows){
   const item=node("details"),head=node("summary",row.title);
   head.prepend(picture(row.card_id,row.app));
   head.append(node("span",row.app+" · "+effectText(row.effect),"small cards-context"),
    node("span",statusText(row.status),"apple-mark"));
   item.append(head);
   // Described on first opening; a catalog has many actions.
   item.addEventListener("toggle",()=>{if(item.open&&item.childElementCount===1)open(item,row);});
   list.append(item);
  }
  for(const problem of data.problems||[])list.append(node("p",problem,"apple-limit"));
  results.replaceChildren(list);
  const found=data.results.length||rows.length?
   data.total+" "+localized("Treffer","matches")+(data.partial_match?" · "+
    localized("nur teilweise passend","partial matches only"):""):
   (search.value.trim()||apps.value||effects.value)?localized("Keine App-Aktion gefunden.","No app action found."):
   data.apps.length?data.total+" "+localized("Aktionen. Suche oder wähle eine App.",
    "actions. Search or pick an app."):localized("Noch keine Karte importiert.","No card imported yet.");
  status.textContent=message||found;
 }
 function choices(){
  const chosen=apps.value,effect=effects.value;
  const all=node("option",localized("Alle Apps","All apps"));all.value="";
  apps.replaceChildren(all,...(data?.known||[]).map(app=>{const o=node("option",app.app);o.value=app.card_id;return o;}));
  apps.value=chosen;
  effects.replaceChildren(...[["",localized("Alles","Anything")],["read",localized("Nur lesen","Read only")],
   ["write",localized("Ändern","Change")],["destructive",localized("Löschen","Delete")]]
   .map(([value,text])=>{const o=node("option",text);o.value=value;return o;}));
  effects.value=effect;
 }
 // Websites stand under headings, each once; the search goes through all of them.
 const headings=[["Social Media","Social media"],["Kommunikation","Communication"],["Marktplätze","Marketplaces"],
  ["Kreativ & Medien","Creative & media"],["KI & Entwicklung","AI & development"],["Weitere","More"]];
 const websites=$("cards-websites");
 let siteTicket=0;
 async function loadWebsites(){
  const own=++siteTicket,query=search.value.trim(),effect=effects.value;
  if(apps.value){websites.hidden=true;return;}
  let sites=[];
  try{sites=(await observe("/api/website-cards?"+new URLSearchParams({query}),{cache:"no-store"})).websites||[];}
  catch(_){/* An older service has no websites; the app cards stay usable. */}
  if(own!==siteTicket)return;
  const effectOf=item=>item.wirkung==="lesen"?"read":"write";
  sites=sites.map(site=>({...site,funktionen:site.funktionen.filter(item=>!effect||effectOf(item)===effect)}))
   .filter(site=>site.funktionen.length);
  const heading=node("h3",localized("Websites","Websites"));heading.id="cards-websites-heading";
  const list=[heading,node("p",localized("Ausgeführt wird über deinen Assistenten, zum Beispiel ChatGPT.",
   "Your assistant, for example ChatGPT, runs these."),"small")];
  for(const [de,en] of headings){
   const here=sites.filter(site=>(headings.some(([key])=>key===site.rubrik)?site.rubrik:"Weitere")===de);
   if(!here.length)continue;
   list.push(node("h4",localized(de,en)));
   for(const site of here){
    const item=node("details"),head=node("summary",site.name),rows=node("ul");
    head.append(node("span",site.funktionen.length+" "+(site.funktionen.length===1?localized("Funktion","function"):
     localized("Funktionen","functions")),"small cards-context"));
    for(const entry of site.funktionen){
     const row=node("li",localized(entry.titel.de,entry.titel.en));
     row.append(node("span",(entry.wirkung==="freigabe"?localized("erst nach deinem Klick","only after your click"):
      effectOf(entry)==="read"?localized("liest","reads"):localized("bedient","operates"))+" · "+
      ({chatgpt:localized("in ChatGPT abgenommen","accepted in ChatGPT"),live:localized("echt geprüft","tested for real"),
       uebungsseite:localized("nur geübt","practice only")}[entry.geprueft]||localized("ungeprüft","not tested")),"small cards-context"));
     rows.append(row);
    }
    item.open=Boolean(query);item.append(head,rows);list.push(item);
   }
  }
  websites.replaceChildren(...list);websites.hidden=!sites.length;
 }
 let known=[];
 async function load(append){
  if(append!==true)loadWebsites();
  const own=++ticket,query={language:localized("de","en"),limit:"15",
   offset:append===true&&data?String(data.next_offset):"0",query:search.value.trim()};
  if(apps.value)query.app=apps.value;
  if(effects.value)query.effect=effects.value;
  if(append!==true){rows=[];data=null;message=localized("Wird gesucht …","Searching …");render();}
  try{
   const reply=await observe("/api/app-cards/find?"+new URLSearchParams(query),{cache:"no-store"});
   if(own!==ticket)return;
   if(!Array.isArray(reply.results))throw Error();
   if(!query.app&&Array.isArray(reply.apps))known=reply.apps;
   data={...reply,known};
   rows=append===true?rows.concat(reply.results):reply.results;
   const missing=[];
   if(!reply.adapters)missing.push(localized("Adapterbibliothek fehlt: App-Aktionen lassen sich nicht ausführen.",
    "Adapter library missing: app actions cannot run."));
   if(!reply.runner)missing.push(localized("Werkzeug-Ausführer fehlt: Systemwerkzeuge lassen sich nicht ausführen.",
    "Tool runner missing: system tools cannot run."));
   message=missing.join(" ");
   choices();render();
   loadIcons();
  }catch(_){
   if(own!==ticket)return;
   message=localized("Karten nicht verfügbar. Bitte neu laden.","Cards unavailable. Try reloading.");
   render();
  }
 }
 function translate(){
  $("cards-heading").textContent=localized("App-Karten","App cards");
  $("cards-tab").textContent=localized("App-Karten","App cards");
  $("cards-hint").textContent=localized("Aktion finden, prüfen, ausführen","Find, check and run an action");
  $("cards-search-label").textContent=localized("Was willst du tun?","What do you want to do?");
  search.placeholder=localized("z. B. Notiz Text lesen","e.g. read note text");
  $("cards-app-label").textContent=localized("App","App");
  $("cards-effect-label").textContent=localized("Wirkung","Effect");
  $("cards-file-label").textContent=localized("Karte importieren","Import card");
  reload.textContent=localized("Neu laden","Reload");
  more.textContent=localized("Mehr anzeigen","Show more");
  choices();
  if(!view.hidden)load();
 }
 translate();
 window.addEventListener("kb-cards-open",()=>{root.open=true;if(!data)load();});
 reload.addEventListener("click",()=>{asked=false;load();});
 more.addEventListener("click",()=>load(true));
 search.addEventListener("input",()=>{clearTimeout(delay);delay=setTimeout(load,250);});
 apps.addEventListener("change",()=>load());
 effects.addEventListener("change",()=>load());
 file.addEventListener("change",async()=>{
  const chosen=file.files[0];
  if(!chosen)return;
  let note="";
  try{
   const reply=await api("/api/app-cards/import",{method:"POST",body:chosen,
    headers:{"Content-Type":"application/octet-stream"}});
   note=reply.imported?localized("Karte importiert.","Card imported."):
    localized("Karte war schon vorhanden.","Card was already stored.");
  }catch(error){note=error.message;}
  file.value="";asked=false;
  await load();
  status.textContent=note;
 });
 window.addEventListener("np-kirabridge-language",translate);
}
bindAppCards();
