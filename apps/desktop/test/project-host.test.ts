vi.mock("../../vscode-extension/src/runtime/backend-token.js",()=>({readBackendToken:()=>"token"}));
import{newOwner,registerOwner,forgetOwner}from"../../vscode-extension/src/runtime/project-owner.js";
import{healthBound,healthProof}from"../../vscode-extension/src/runtime/probe-health.js";
import{afterEach,expect,it,vi}from"vitest";import{mkdtempSync,mkdirSync,rmSync,readFileSync,writeFileSync}from"node:fs";import{realpath,stat}from"node:fs/promises";import{tmpdir,homedir}from"node:os";import{join}from"node:path";import{transformSync}from"esbuild";
import{createProjectHost}from"../src/host.js";import{ProjectPool}from"../src/project-pool.js";import{ProjectRegistry,projectId}from"../src/project-registry.js";import{CrucibleController}from"../../vscode-extension/src/controller.js";
const dirs:string[]=[];afterEach(()=>{vi.unstubAllGlobals();vi.restoreAllMocks();dirs.splice(0).forEach(d=>rmSync(d,{recursive:true,force:true}));});
function fixture(extra:Record<string,unknown>={}){const profile=mkdtempSync(join(tmpdir(),"cp9-host-"));dirs.push(profile);const root=join(profile,"root");mkdirSync(root);return createProjectHost({root,profile,resources:profile,runtimeDir:join(profile,"runtime"),draftPersistence:()=>false,encryption:{isEncryptionAvailable:()=>false,encryptString:()=>{throw Error("off")},decryptString:()=>{throw Error("off")}},post:vi.fn(),viewIdentity:()=>1,isOpen:()=>true,showChat(){},showSetup(){},showSettings(){},openExternal:async()=>{},revealFile:async()=>{},readTheme:()=>({appearance:"dark",accent:"blue"}),saveTheme:async()=>{},log(){},backendReady(){},...extra});}
it("actual host routes preparation/unknown admission as locked but lets accepted headers outlive A→B attachment without Stop",async()=>{
 let resolveBody!:()=>void,admit!:()=>void,unknown!:()=>void,known!:()=>void;const held=new Promise<void>(r=>resolveBody=r);
 vi.spyOn(CrucibleController.prototype,"sendChatMessage").mockImplementation(async function(this:CrucibleController,...args){const ui=(this as any).ui;admit=()=>ui.draftAccepted(args[6],"thread");unknown=()=>ui.renderChatAdmission({threadId:"thread",state:"unknown",checking:false});known=()=>ui.renderChatAdmission(null);await held;});
 const stop=vi.spyOn(CrucibleController.prototype,"stopActiveTurn");const a=fixture(),b=fixture(),pool=new ProjectPool();pool.add("a",a);pool.add("b",b);await pool.select("a",async()=>{},async()=>{});
 try{
  await a.handle({type:"draft/read",requestId:"r",threadId:"new"},false);
  await a.handle({type:"draft/begin",requestId:"b",threadId:"new",revision:1,draftId:"send",draft:{text:"unsent",imageAttachments:[],mentionedPaths:[]}},false);
  const sending=a.handle({type:"sendMessage",draftId:"send",text:"unsent"},false);await vi.waitFor(()=>expect(admit).toBeDefined());expect(a.canDetach()).toBe(false);
  admit();unknown();await expect(pool.select("b",async()=>{},async()=>{})).rejects.toThrow("pending");known();expect(a.canDetach()).toBe(true);
  await pool.select("b",async()=>{},async()=>{});expect(pool.selected).toBe("b");expect(stop).not.toHaveBeenCalled();resolveBody();await sending;
 }finally{resolveBody();await pool.dispose();}
});
it("host consumes exact attention target only after fresh matching readiness and retires stale mounts",async()=>{
 let finish!:()=>void,view=1;const open=vi.spyOn(CrucibleController.prototype,"openChat").mockImplementationOnce(()=>new Promise(r=>finish=r)).mockResolvedValue(undefined);
 const switchThread=vi.spyOn(CrucibleController.prototype,"switchChatThread").mockResolvedValue(undefined),target=vi.fn(()=>"B2");const h=fixture({viewIdentity:()=>view,takeThreadTarget:target});
 try{const old=h.handle({type:"webviewReady"},false);await vi.waitFor(()=>expect(open).toHaveBeenCalledOnce());view=2;finish();await old;expect(target).not.toHaveBeenCalled();
 await h.handle({type:"webviewReady"},false);expect(target).toHaveBeenCalledOnce();expect(switchThread).toHaveBeenCalledWith("B2");}finally{await h.dispose();}
});
it("registry-full actual open flow never retains hidden hosts, repeated refusals preserve existing slots",async()=>{
 const dir=mkdtempSync(join(tmpdir(),"cp9-full-"));dirs.push(dir);const root=join(dir,"new");mkdirSync(root);const file=join(dir,"registry.json");writeFileSync(file,JSON.stringify({version:1,projects:Array.from({length:32},(_,i)=>{const path=join(dir,"old"+i);return{id:projectId(path),root:path,name:"old"+i,openedAt:0};})}));const registry=new ProjectRegistry(file),pool=new ProjectPool<any>(),notices:string[]=[];
 const source=readFileSync(new URL("../src/main.ts",import.meta.url),"utf8"),original=source.slice(source.indexOf("async function openProject("),source.indexOf("async function selectRecent("));const code=transformSync(original,{loader:"ts",target:"es2022"}).code;
 const createProjectHost=vi.fn(()=>({canDetach:()=>true,detach(){},flush(){},activity:async()=>({state:"idle",attention:[]}),pause:async()=>true,dispose:async()=>{}}));const existing=createProjectHost();pool.add("kept",existing);const deps={provisioner:{busy:false,install:vi.fn()},window:{},pool,registry,app:{getPath:()=>dir,isPackaged:true},dialog:{},realpath,stat,projectId,mkdirSync,appendFileSync:()=>{},join,homedir,createNodeProcessDeps:()=>({}),assertProjectAvailable:async()=>{},randomUUID:()=>"uuid",createProjectHost,safeStorage:{},persistence:()=>false,slots:new Map(),notice:async(message:string)=>{notices.push(message);},publishProjects:async()=>{},flushDraft:async()=>{},attachProject:async()=>{},__dirname:dir};
 const run=new Function("d",`let opening=false,closing=false,closed=false,projectOpenGeneration=0,openingLease,host,driverId,screenWindows;const {${Object.keys(deps).join(",")}}=d;${code};return openProject;`)(deps);createProjectHost.mockClear();await run(root);await run(root);expect(notices).toHaveLength(2);expect(notices[0]).toContain("Recents is full");expect(createProjectHost).not.toHaveBeenCalled();expect(pool.summaries()).toHaveLength(1);expect(pool.get("kept")).toBe(existing);await pool.dispose();
});

it("same-port restart and superseded trust reads discard old success and failure instead of replacing current access",async()=>{
 const dir=mkdtempSync(join(tmpdir(),"cp9-access-"));dirs.push(dir);const root=join(dir,"root");mkdirSync(root);
 const port=55685,base=`http://127.0.0.1:${port}`,old=newOwner("old",root),next=newOwner("next",root);old.pid=42;next.pid=43;registerOwner(port,old);
 let current=old,release!:(r:Response)=>void;const held=new Promise<Response>(r=>release=r),post=vi.fn();
 const status=(o:typeof old,trusted:boolean)=>({protocol:1,workspace:root,process_id:o===old?"old-process":"next-process",pid:o.pid,client_id:o.clientId,client_name:o.name,role:"owner",trusted});
 const fetch=vi.fn(async(url:string,init?:RequestInit)=>{if(url.includes("/health?")){const nonce=new URL(url).searchParams.get("nonce")!;return new Response(JSON.stringify({pid:current.pid,proof:healthProof("token",nonce),bound:healthBound("token",nonce,current.pid,root)}));}return new Headers(init?.headers).get("x-crucible-owner")===old.key?held:new Response(JSON.stringify(status(next,false)));});vi.stubGlobal("fetch",fetch);
 const h=fixture({root,post});vi.spyOn(h.runtime,"backendUrl").mockReturnValue(base);
 try{(h.runtime as any).readyListeners[0](root);await vi.waitFor(()=>expect(fetch.mock.calls.some(c=>c[0].endsWith("/project/session"))).toBe(true));
 current=next;registerOwner(port,next);(h.runtime as any).readyListeners[0](root);await vi.waitFor(()=>expect(post).toHaveBeenCalledWith(expect.objectContaining({type:"desktop/access",pid:43,trusted:false})));post.mockClear();
 release(new Response(JSON.stringify(status(old,true))));await new Promise(r=>setTimeout(r,0));expect(post.mock.calls.map(c=>c[0])).not.toContainEqual(expect.objectContaining({type:"desktop/access",pid:42}));expect(post.mock.calls.map(c=>c[0])).not.toContainEqual(expect.objectContaining({type:"desktop/access",state:"unavailable"}));
 }finally{release(new Response("{}"));await h.dispose();forgetOwner(port,old);forgetOwner(port,next);}
});

it("god mode's passive ownership reads do not cancel each other",async()=>{
 const dir=mkdtempSync(join(tmpdir(),"cp9-passive-"));dirs.push(dir);const root=join(dir,"root");mkdirSync(root);
 const port=55686,base=`http://127.0.0.1:${port}`,owner=newOwner("solo",root);owner.pid=44;registerOwner(port,owner);
 const session=()=>new Response(JSON.stringify({protocol:1,workspace:root,process_id:"p",pid:owner.pid,client_id:owner.clientId,client_name:owner.name,role:"owner",trusted:true}));
 let reads=0,release!:()=>void;const held=new Promise<void>(r=>release=r);
 const fetch=vi.fn(async(url:string)=>{
  if(url.includes("/health?")){const nonce=new URL(url).searchParams.get("nonce")!;return new Response(JSON.stringify({pid:owner.pid,proof:healthProof("token",nonce),bound:healthBound("token",nonce,owner.pid,root)}));}
  // The second ownership read (the first passive one) is answered last.
  if(url.endsWith("/v1/project/session")){reads++;if(reads===2)await held;return session();}
  return new Response("{}");});
 vi.stubGlobal("fetch",fetch);
 const h=fixture({root});vi.spyOn(h.runtime,"backendUrl").mockReturnValue(base);
 vi.spyOn(h.runtime,"isInstalled").mockReturnValue(true);vi.spyOn(h.runtime,"getProviderSettings").mockResolvedValue({backend:"openai",model:"m"} as never);
 try{(h.runtime as any).readyListeners[0](root);await vi.waitFor(()=>expect(reads).toBe(1));
  const port_=h.driverPort(),first=port_.facts();await vi.waitFor(()=>expect(reads).toBe(2));
  expect(await port_.facts()).toEqual({setUp:true,role:"owner",trusted:true});
  release();expect(await first).toEqual({setUp:true,role:"owner",trusted:true});
 }finally{release();await h.dispose();forgetOwner(port,owner);}
});

it.each(["assert","registry","flush"])("an actual open held at %s is retired by quit and cannot revive after Cancel",async boundary=>{
 const source=readFileSync(new URL("../src/main.ts",import.meta.url),"utf8"),block=source.slice(source.indexOf("async function openProject("),source.indexOf("async function selectRecent(")),code=transformSync(block,{loader:"ts",target:"es2022"}).code;
 let release!:()=>void,reached!:()=>void;const held=new Promise<void>(r=>release=r),entered=new Promise<void>(r=>reached=r),start=vi.fn(async()=>{}),dispose=vi.fn(async()=>{}),pool=new ProjectPool<any>(),created=vi.fn(()=>({canDetach:()=>true,detach(){},flush(){},activity:async()=>({state:"idle",attention:[]}),pause:async()=>true,dispose,start}));
 const gate=async(name:string)=>{if(name===boundary){reached();await held;}};
 const deps={provisioner:{busy:false,install:vi.fn()},window:{isDestroyed:()=>false},pool,registry:{add:async(root:string)=>{await gate("registry");return{root,id:"p",name:"fixture"};}},app:{getPath:()=>"/private/tmp/unused",isPackaged:true},dialog:{},realpath:async(x:string)=>x,stat:async()=>({isDirectory:()=>true}),projectId:()=>"p",mkdirSync:vi.fn(),appendFileSync:vi.fn(),join,homedir:()=>"/private/tmp",createNodeProcessDeps:()=>({}),assertProjectAvailable:async()=>gate("assert"),randomUUID:()=>"v",createProjectHost:created,safeStorage:{},persistence:()=>false,slots:new Map(),notice:vi.fn(),publishProjects:vi.fn(async()=>{}),openExternal:vi.fn(),theme:()=>({appearance:"dark",accent:"blue"}),flushDraft:async()=>gate("flush"),attachProject:async(_e:unknown,h:any)=>h.start(),__dirname:"/private/tmp"};
 const run=new Function("d",`let opening=false,closing=false,closed=false,projectOpenGeneration=0,openingLease,host,driverId,screenWindows;const {${Object.keys(deps).join(",")}}=d;${code};return{openProject,fence:()=>{closing=true;projectOpenGeneration++;openingLease=undefined;opening=false;},cancel:()=>closing=false};`)(deps);
 deps.provisioner.busy=true;await run.openProject("/private/tmp/disposable");expect(created).not.toHaveBeenCalled();expect(deps.notice).toHaveBeenCalledOnce();deps.provisioner.busy=false;deps.notice.mockClear();
 const opening=run.openProject("/private/tmp/disposable");await entered;run.fence();await pool.dispose();run.cancel();release();await opening;expect(start).not.toHaveBeenCalled();expect(deps.notice).not.toHaveBeenCalled();if(boundary!=="flush")expect(created).not.toHaveBeenCalled();
 // Ordinary open is still allowed after the cancelled admission has retired.
 await run.openProject("/private/tmp/disposable");expect(start).toHaveBeenCalledOnce();await pool.dispose();
});

it("a packaged app whose installed runtime is older opens Setup instead of starting a backend, and Setup says why",async()=>{
 const dir=mkdtempSync(join(tmpdir(),"cp-upgrade-"));dirs.push(dir);const runtimeDir=join(dir,"runtime"),resources=join(dir,"app");
 mkdirSync(runtimeDir,{recursive:true});mkdirSync(join(resources,"resources"),{recursive:true});
 writeFileSync(join(runtimeDir,"runtime.json"),JSON.stringify({releaseTag:"v0.9.1",components:{}}));
 writeFileSync(join(resources,"resources","runtime-manifest.json"),JSON.stringify({manifestVersion:1,releaseTag:"v0.9.4",components:{}}));
 const showSetup=vi.fn(),showChat=vi.fn(),post=vi.fn();
 const host=fixture({runtimeDir,resources,provisionRuntime:vi.fn(),showSetup,showChat,post});
 await host.start();
 expect(showSetup).toHaveBeenCalledOnce();expect(showChat).not.toHaveBeenCalled();
 await host.handle({type:"setup/preferences"} as never,true);
 expect(post).toHaveBeenCalledWith(expect.objectContaining({type:"setup/preferences",runtimeUpdate:{installed:"v0.9.1",bundled:"v0.9.4"}}));
 await host.dispose();
});

it("Setup's own install request does not make its project look busy, so the install can pause it",async()=>{
 const dir=mkdtempSync(join(tmpdir(),"cp-install-self-"));dirs.push(dir);const runtimeDir=join(dir,"runtime"),resources=join(dir,"app");
 mkdirSync(join(resources,"resources"),{recursive:true});
 writeFileSync(join(resources,"resources","runtime-manifest.json"),JSON.stringify({manifestVersion:1,releaseTag:"v0.9.4",components:{}}));
 let seen:{detachable:boolean;state:string}|undefined;let host!:ReturnType<typeof fixture>;
 const provisionRuntime=vi.fn(async()=>{seen={detachable:host.canDetach(),state:(await host.activity()).state};return{ok:true,results:[]};});
 host=fixture({runtimeDir,resources,provisionRuntime,post:vi.fn()});
 await host.handle({type:"setup/install",localModels:false} as never,true);
 expect(provisionRuntime).toHaveBeenCalledOnce();
 expect(seen).toEqual({detachable:true,state:"idle"});
 await host.dispose();
});

it("a project's driver port reports what it knows and refuses requests while its backend is down",async()=>{
 const h=fixture();
 try{
  const port=h.driverPort();
  expect(port.running()).toBe(false);
  expect(await port.facts()).toEqual({setUp:false,role:"unknown",trusted:false});
  await expect(port.request("GET","/v1/chat/threads")).rejects.toThrow("not running");
  await expect(port.processId()).rejects.toThrow();
  expect(h.godModePolling()).toBe(false);
 }finally{await h.dispose();}
});
it("only god mode's own project polls for the driver's requests, from backend ready until it is disposed",async()=>{
 vi.stubGlobal("fetch",vi.fn(async()=>new Response("{}",{status:503})));
 const handle=vi.fn(async()=>({ok:true as const,result:{}}));
 const driver=fixture({driver:{handle}}),plain=fixture();
 try{
  expect(driver.godModePolling()).toBe(false);
  vi.spyOn(driver.runtime,"backendUrl").mockReturnValue("http://127.0.0.1:55701");vi.spyOn(plain.runtime,"backendUrl").mockReturnValue("http://127.0.0.1:55702");
  (driver.runtime as any).readyListeners[0]();(plain.runtime as any).readyListeners[0]();
  expect(driver.godModePolling()).toBe(true);expect(plain.godModePolling()).toBe(false);
 }finally{await driver.dispose();await plain.dispose();}
 expect(driver.godModePolling()).toBe(false);
});

it("god mode's screen requests are polled beside the driver's, and both stop before the helper closes",async()=>{
 const dir=mkdtempSync(join(tmpdir(),"gm-screen-"));dirs.push(dir);const root=join(dir,"root");mkdirSync(root);
 const port=55703,base=`http://127.0.0.1:${port}`;const owner=newOwner("first",root);owner.pid=63;registerOwner(port,owner);
 const events:string[]=[],results:unknown[]=[];let screenTakes=0;
 vi.stubGlobal("fetch",vi.fn(async(url:string,init?:RequestInit)=>{
  if(url.includes("/health?")){const nonce=new URL(url).searchParams.get("nonce")!;return new Response(JSON.stringify({pid:owner.pid,proof:healthProof("token",nonce),bound:healthBound("token",nonce,owner.pid,root)}));}
  const path=new URL(url).pathname;
  if(path.endsWith("/requests/take")){
   const lane=path.includes("/screen/")?"screen":"driver";events.push(`${lane} take`);
   if(lane==="screen"&&++screenTakes===1)return new Response(JSON.stringify({requests:[{id:"a1",op:"screen.apps",args:{}}]}));
   // The driver's poll stays open too: neither lane waits for the other.
   return new Promise<Response>((_resolve,reject)=>init!.signal!.addEventListener("abort",()=>{events.push(`${lane} stopped`);reject(new DOMException("aborted","AbortError"));},{once:true}));}
  if(path==="/v1/project/session")return new Response(JSON.stringify({protocol:1,workspace:root,process_id:"p",pid:owner.pid,client_id:owner.clientId,client_name:owner.name,role:"owner",trusted:true}));
  if(path==="/v1/chat/lifecycle")return new Response(JSON.stringify({version:1,supported:true,request_id:new URL(url).searchParams.get("request_id"),requested_workspace:root,workspace_path:root,process_id:"p",threads:[]}));
  if(path==="/v1/driver/screen/requests/a1/result"){results.push(JSON.parse(String(init?.body)));return new Response("{}");}
  return new Response("{}",{status:503});}));
 const helper={request:vi.fn(async(type:string)=>type==="permissions"?{type,accessibility:false}:{type:"apps",apps:[]}),close:vi.fn(async()=>{events.push("helper closed");})};
 const screenHelper=vi.fn(()=>helper);
 const h=fixture({root,driver:{handle:async()=>({ok:true as const,result:{}})},screenHelper});
 vi.spyOn(h.runtime,"backendUrl").mockReturnValue(base);
 const count=(event:string)=>events.filter(e=>e===event).length;
 try{
  expect(screenHelper).not.toHaveBeenCalled();
  (h.runtime as any).readyListeners[0](root);
  await vi.waitFor(()=>expect(results).toEqual([{ok:true,result:{type:"apps",apps:[]}}]));
  await vi.waitFor(()=>expect(count("screen take")).toBe(2));
  expect(count("driver take")).toBe(1);
  // Settings reads the permission through the same helper.
  expect(await h.screenAccess()).toBe("missing");
  // A pause stops both polls, and one that does not happen resumes both.
  const pause=vi.spyOn(h.runtime,"pause").mockImplementation(async()=>{events.push("pausing");return false;});
  expect(await h.pause()).toBe(false);
  expect(events.indexOf("driver stopped")).toBeLessThan(events.indexOf("pausing"));
  expect(events.indexOf("screen stopped")).toBeLessThan(events.indexOf("pausing"));
  expect(pause).toHaveBeenCalledOnce();
  await vi.waitFor(()=>{expect(count("driver take")).toBe(2);expect(count("screen take")).toBe(3);});
 }finally{await h.dispose();forgetOwner(port,owner);}
 expect(count("screen stopped")).toBe(2);expect(count("driver stopped")).toBe(2);
 expect(events.at(-1)).toBe("helper closed");expect(screenHelper).toHaveBeenCalledOnce();
 expect(await h.screenAccess()).toBe("unavailable");expect(screenHelper).toHaveBeenCalledOnce();
});

it("god mode's screen control: the helper's events reach the backend, and every way out switches the helper off",async()=>{
 const dir=mkdtempSync(join(tmpdir(),"gm-control-"));dirs.push(dir);const root=join(dir,"root");mkdirSync(root);
 const port=55704,base=`http://127.0.0.1:${port}`;const owner=newOwner("first",root);owner.pid=64;registerOwner(port,owner);
 const queue=[{id:"a1",op:"screen.drive",args:{state:"on"}},{id:"a2",op:"screen.status",args:{state:"driving",title:"Crucible is driving",detail:""}}];
 const sent:string[]=[],stops:string[]=[];let answered=0;
 vi.stubGlobal("fetch",vi.fn(async(url:string,init?:RequestInit)=>{
  if(url.includes("/health?")){const nonce=new URL(url).searchParams.get("nonce")!;return new Response(JSON.stringify({pid:owner.pid,proof:healthProof("token",nonce),bound:healthBound("token",nonce,owner.pid,root)}));}
  const path=new URL(url).pathname;
  if(path==="/v1/project/session")return new Response(JSON.stringify({protocol:1,workspace:root,process_id:"p",pid:owner.pid,client_id:owner.clientId,client_name:owner.name,role:"owner",trusted:true}));
  if(path.endsWith("/screen/requests/take")&&queue.length)return new Response(JSON.stringify({requests:queue.splice(0)}));
  if(path.endsWith("/requests/take"))return new Promise<Response>((_resolve,reject)=>init!.signal!.addEventListener("abort",()=>reject(new DOMException("aborted","AbortError")),{once:true}));
  if(path.endsWith("/result")){answered++;return new Response("{}");}
  if(path.startsWith("/v1/driver/screen/")){stops.push(`${path} ${String(init?.body)}`);return new Response("{}");}
  return new Response("{}",{status:503});}));
 let report!:(event:string)=>void;
 const helper={running:true,request:vi.fn(async(type:string,args:{state?:string})=>{sent.push(args.state?`${type} ${args.state}`:type);return{type};}),close:vi.fn(async()=>{sent.push("closed");})};
 const surface={status:vi.fn(),card:vi.fn()};
 const h=fixture({root,driver:{handle:async()=>({ok:true as const,result:{}})},screenSurface:surface,screenHelper:(onEvent:(event:string)=>void)=>{report=onEvent;return helper;}});
 vi.spyOn(h.runtime,"backendUrl").mockReturnValue(base);
 try{
  (h.runtime as any).readyListeners[0](root);
  await vi.waitFor(()=>expect(answered).toBe(2));
  expect(surface.status).toHaveBeenLastCalledWith(expect.objectContaining({state:"driving"}),null);
  report("user_input");
  await vi.waitFor(()=>expect(stops).toEqual(['/v1/driver/screen/pause {"reason":"user_input"}']));
  await h.stopScreen(); // leaving god mode
  expect(stops.at(-1)).toBe("/v1/driver/screen/stop {}");
  expect(sent).toEqual(["drive on","halt","clear","drive off"]);
  expect(surface.status).toHaveBeenLastCalledWith(expect.objectContaining({state:"idle"}),null);
  await h.screenControl.handle("screen.drive",{state:"on"}); // and the project closes while driving
 }finally{await h.dispose();forgetOwner(port,owner);}
 expect(sent.slice(4)).toEqual(["drive on","halt","clear","drive off","closed"]);expect(stops).toHaveLength(2);
});

it("the card can be approved by voice only while the app's setting is on",async()=>{
 const dir=mkdtempSync(join(tmpdir(),"gm-voice-"));dirs.push(dir);const root=join(dir,"root");mkdirSync(root);
 const card={id:"c1",kind:"send",title:"Send this message?",approve:"Send",reject:"Don't send",app:"Slack",facts:[],content:["Hi"],rect:null,note:"",needs_click:false};
 let approvals:"click"|"voice"|"never"="click";const surface={status:vi.fn(),card:vi.fn()};
 const voiced=()=>surface.card.mock.lastCall![2];
 const h=fixture({root,driver:{handle:async()=>({ok:true as const,result:{}})},screenSurface:surface,approvals:()=>approvals,userBackSince:()=>8e15});
 try{
  h.screenControl.listeningStarted();
  await h.screenControl.handle("screen.card",{card});expect(voiced()).toBe(false);
  approvals="voice";h.screenControl.voiceChoicesChanged();expect(voiced()).toBe(true);
  approvals="never";expect(await h.screenControl.handle("screen.approvals",{})).toEqual({ok:true,result:{mode:"never"}});expect(h.screenControl.cardShown()?.since).toBe(8e15);
 }finally{await h.dispose();}
 const other=fixture({root,driver:{handle:async()=>({ok:true as const,result:{}})},screenSurface:surface});
 try{expect(await other.screenControl.handle("screen.approvals",{})).toEqual({ok:true,result:{mode:"click"}});other.screenControl.listeningStarted();await other.screenControl.handle("screen.card",{card});expect(voiced()).toBe(false);}finally{await other.dispose();}
});

it("a stop from the backend interrupts a text being typed",async()=>{
 const dir=mkdtempSync(join(tmpdir(),"gm-overtake-"));dirs.push(dir);const root=join(dir,"root");mkdirSync(root);
 const port=55705,base=`http://127.0.0.1:${port}`;const owner=newOwner("first",root);owner.pid=65;registerOwner(port,owner);
 const takes=[[{id:"a1",op:"screen.drive",args:{state:"on"}},{id:"a2",op:"screen.act",args:{observation:1,action:"type",element:"e1",text:"long"}}],[{id:"a3",op:"screen.drive",args:{state:"off"}}]];
 const sent:string[]=[],results:Record<string,unknown>={};let typed!:(answer:object)=>void;
 vi.stubGlobal("fetch",vi.fn(async(url:string,init?:RequestInit)=>{
  if(url.includes("/health?")){const nonce=new URL(url).searchParams.get("nonce")!;return new Response(JSON.stringify({pid:owner.pid,proof:healthProof("token",nonce),bound:healthBound("token",nonce,owner.pid,root)}));}
  const path=new URL(url).pathname;
  if(path==="/v1/project/session")return new Response(JSON.stringify({protocol:1,workspace:root,process_id:"p",pid:owner.pid,client_id:owner.clientId,client_name:owner.name,role:"owner",trusted:true}));
  if(path.endsWith("/screen/requests/take")&&takes.length===1)await vi.waitFor(()=>expect(sent).toContain("act")); // the stop comes while it types
  if(path.endsWith("/screen/requests/take")&&takes.length)return new Response(JSON.stringify({requests:takes.shift()}));
  if(path.endsWith("/requests/take"))return new Promise<Response>((_resolve,reject)=>init!.signal!.addEventListener("abort",()=>reject(new DOMException("aborted","AbortError")),{once:true}));
  if(path.endsWith("/result")){results[path.split("/").at(-2)!]=JSON.parse(String(init?.body));return new Response("{}");}
  return new Response("{}",{status:503});}));
 // Like the real one: typing goes on until it is halted.
 const helper={running:true,request:vi.fn((type:string,args:{state?:string})=>{sent.push(args.state?`${type} ${args.state}`:type);
  if(type==="act")return new Promise<object>(resolve=>{typed=resolve;});
  if(type==="halt")typed({type:"acted",ok:false,reason:"paused"});
  return Promise.resolve({type});}),close:vi.fn(async()=>{})};
 const h=fixture({root,driver:{handle:async()=>({ok:true as const,result:{}})},screenHelper:()=>helper});
 vi.spyOn(h.runtime,"backendUrl").mockReturnValue(base);
 try{
  (h.runtime as any).readyListeners[0](root);
  await vi.waitFor(()=>expect(results).toMatchObject({a1:{ok:true},a2:{ok:false,error:"The task was stopped."},a3:{ok:true}}));
  expect(sent).toEqual(["drive on","act","halt","clear","drive off"]);
 }finally{await h.dispose();forgetOwner(port,owner);}
});

it("leaving god mode with no backend switches the helper off and asks nobody",async()=>{
 const fetch=vi.fn();vi.stubGlobal("fetch",fetch);
 const sent:string[]=[],helper={running:true,request:vi.fn(async(type:string,args:{state?:string})=>{sent.push(args.state?`${type} ${args.state}`:type);return{type};}),close:vi.fn(async()=>{})};
 const h=fixture({driver:{handle:async()=>({ok:true as const,result:{}})},screenHelper:()=>helper});
 try{
  await h.screenControl.handle("screen.drive",{state:"on"});
  await h.stopScreen();
  expect(sent).toEqual(["drive on","halt","clear","drive off"]);expect(fetch).not.toHaveBeenCalled();
 }finally{await h.dispose();}
});

it("an approval card is refused while the app has nothing to show it with",async()=>{
 const h=fixture({driver:{handle:async()=>({ok:true as const,result:{}})}});
 const card={id:"c1",kind:"send",title:"Send this message?",approve:"Send",reject:"Don't send",app:"Slack",facts:[],content:[],rect:null,note:"",needs_click:false};
 try{expect(await h.screenControl.handle("screen.card",{card})).toEqual({ok:false,error:"The approval card could not be shown."});}
 finally{await h.dispose();}
});

it("a disposed host starts no screen helper",async()=>{
 const screenHelper=vi.fn();const h=fixture({screenHelper});
 await h.dispose();
 expect(await h.screenAccess()).toBe("unavailable");expect(screenHelper).not.toHaveBeenCalled();
});

it("trust the user gave in this app run is applied again to a restarted backend, and only then",async()=>{
 const dir=mkdtempSync(join(tmpdir(),"cp-retrust-"));dirs.push(dir);const root=join(dir,"root");mkdirSync(root);
 const port=55687,base=`http://127.0.0.1:${port}`;let owner=newOwner("first",root);owner.pid=50;registerOwner(port,owner);
 let process="p1",trusted=false;const puts:Array<{process_id:string;trusted:boolean}>=[],post=vi.fn();
 const granted=vi.spyOn(CrucibleController.prototype,"approvalTrustGranted").mockResolvedValue(undefined as never);
 const fetch=vi.fn(async(url:string,init?:RequestInit)=>{
  if(url.includes("/health?")){const nonce=new URL(url).searchParams.get("nonce")!;return new Response(JSON.stringify({pid:owner.pid,proof:healthProof("token",nonce),bound:healthBound("token",nonce,owner.pid,root)}));}
  if(url.endsWith("/v1/project/trust")){const body=JSON.parse(String(init?.body));puts.push(body);if(body.process_id===process)trusted=body.trusted;return new Response("{}");}
  if(url.endsWith("/v1/project/session"))return new Response(JSON.stringify({protocol:1,workspace:root,process_id:process,pid:owner.pid,client_id:owner.clientId,client_name:owner.name,role:"owner",trusted}));
  return new Response("{}");});
 vi.stubGlobal("fetch",fetch);
 const h=fixture({root,post});vi.spyOn(h.runtime,"backendUrl").mockReturnValue(base);
 const restart=async(pid:number,id:string)=>{forgetOwner(port,owner);owner=newOwner(id,root);owner.pid=pid;registerOwner(port,owner);process=id;trusted=false;post.mockClear();
  (h.runtime as any).readyListeners[0](root);await vi.waitFor(()=>expect(post).toHaveBeenCalledWith(expect.objectContaining({type:"desktop/access",pid})));};
 try{
  // Never trusted: a restart applies nothing.
  (h.runtime as any).readyListeners[0](root);await vi.waitFor(()=>expect(post).toHaveBeenCalledWith(expect.objectContaining({type:"desktop/access",trusted:false})));
  await restart(51,"p2");expect(puts).toEqual([]);
  // The user trusts it; the next backend gets that trust without being asked.
  await h.handle({type:"desktop/trust",processId:"p2",trusted:true},false);expect(trusted).toBe(true);
  granted.mockClear();await restart(52,"p3");
  await vi.waitFor(()=>expect(post).toHaveBeenCalledWith(expect.objectContaining({type:"desktop/access",pid:52,trusted:true})));
  expect(puts.at(-1)).toEqual({process_id:"p3",trusted:true});expect(granted).toHaveBeenCalled();
  // The user takes it back; the next backend stays untrusted.
  await h.handle({type:"desktop/trust",processId:"p3",trusted:false},false);const before=puts.length;
  await restart(53,"p4");expect(puts.length).toBe(before);
  expect(post).toHaveBeenCalledWith(expect.objectContaining({type:"desktop/access",pid:53,trusted:false}));
 }finally{await h.dispose();forgetOwner(port,owner);}
});

it("god mode's conversation is asked for once per driver backend, and its voice thread outlives what the window shows",async()=>{
 const dir=mkdtempSync(join(tmpdir(),"gm-driver-thread-"));dirs.push(dir);const root=join(dir,"root");mkdirSync(root);
 const port=55689,base=`http://127.0.0.1:${port}`;let owner=newOwner("first",root);owner.pid=60;registerOwner(port,owner);
 let thread="chat-00000000aaaa",view=1,open=true;const asked:string[]=[];
 const fetch=vi.fn(async(url:string,init?:RequestInit)=>{
  if(url.includes("/health?")){const nonce=new URL(url).searchParams.get("nonce")!;return new Response(JSON.stringify({pid:owner.pid,proof:healthProof("token",nonce),bound:healthBound("token",nonce,owner.pid,root)}));}
  if(url.endsWith("/v1/project/session"))return new Response(JSON.stringify({protocol:1,workspace:root,process_id:"p",pid:owner.pid,client_id:owner.clientId,client_name:owner.name,role:"owner",trusted:true}));
  if(url.endsWith("/v1/driver/thread")){asked.push(String(init?.method));return new Response(JSON.stringify({thread_id:thread}));}
  return new Response("{}",{status:503});});
 vi.stubGlobal("fetch",fetch);
 const h=fixture({root,driver:{handle:async()=>({ok:true as const,result:{}})},viewIdentity:()=>view,isOpen:()=>open});
 try{
  await expect(h.driverThreadId()).rejects.toThrow("God mode's backend is not running.");
  vi.spyOn(h.runtime,"backendUrl").mockReturnValue(base);(h.runtime as any).readyListeners[0](root);
  expect(await h.driverThreadId()).toBe(thread);expect(await h.driverThreadId()).toBe(thread);
  expect(asked).toEqual(["POST"]);
  vi.spyOn(CrucibleController.prototype,"confirmedApprovalProcess").mockResolvedValue("approval-1");
  const voice=await h.driverVoiceThread();expect(voice.current()).toBe(true);
  // The window shows another project, another view: god mode's thread is still current.
  view=2;open=false;expect(voice.current()).toBe(true);
  // The driver backend restarts: the session's thread is no longer current, and the id is asked for again.
  forgetOwner(port,owner);owner=newOwner("second",root);owner.pid=61;registerOwner(port,owner);thread="chat-00000000bbbb";
  (h.runtime as any).readyListeners[0](root);
  expect(voice.current()).toBe(false);
  expect(await h.driverThreadId()).toBe("chat-00000000bbbb");expect(asked).toEqual(["POST","POST"]);
 }finally{forgetOwner(port,owner);await h.dispose();}
});
it("a typed or spoken request to god mode streams the driver's answer from its own conversation",async()=>{
 const dir=mkdtempSync(join(tmpdir(),"gm-driver-send-"));dirs.push(dir);const root=join(dir,"root");mkdirSync(root);
 const port=55690,base=`http://127.0.0.1:${port}`;const owner=newOwner("first",root);owner.pid=62;registerOwner(port,owner);
 const bodies:any[]=[];
 const sse=(events:Array<Record<string,unknown>>)=>new Response(events.map(event=>`data: ${JSON.stringify(event)}\n\n`).join(""),{headers:{"content-type":"text/event-stream"}});
 const fetch=vi.fn(async(url:string,init?:RequestInit)=>{
  if(url.includes("/health?")){const nonce=new URL(url).searchParams.get("nonce")!;return new Response(JSON.stringify({pid:owner.pid,proof:healthProof("token",nonce),bound:healthBound("token",nonce,owner.pid,root)}));}
  if(url.endsWith("/v1/project/session"))return new Response(JSON.stringify({protocol:1,workspace:root,process_id:"p",pid:owner.pid,client_id:owner.clientId,client_name:owner.name,role:"owner",trusted:true}));
  if(url.endsWith("/v1/driver/thread"))return new Response(JSON.stringify({thread_id:"chat-00000000aaaa"}));
  if(url.endsWith("/v1/chat/threads/chat-00000000aaaa/message")){bodies.push(JSON.parse(String(init?.body)));
   return sse([{type:"chat_response",payload:{chunk:"Nothing is "}},{type:"chat_response",payload:{chunk:"running."}},{type:"chat_done",payload:{}}]);}
  return new Response("{}",{status:503});});
 vi.stubGlobal("fetch",fetch);
 const send=vi.spyOn(CrucibleController.prototype,"sendChatMessage");
 const h=fixture({root,driver:{handle:async()=>({ok:true as const,result:{}})}});
 try{
  vi.spyOn(h.runtime,"backendUrl").mockReturnValue(base);(h.runtime as any).readyListeners[0](root);
  vi.spyOn(CrucibleController.prototype,"confirmedApprovalProcess").mockResolvedValue("approval-1");
  const voice=await h.driverVoiceThread(),chunks:string[]=[],finish=vi.fn(),recover=vi.fn();
  await voice.sendIdle("what is running?","status of every project",{chunk:text=>chunks.push(text),finish,recover});
  expect(chunks.join("")).toBe("Nothing is running.");expect(finish).toHaveBeenCalledOnce();expect(recover).not.toHaveBeenCalled();
  expect(bodies[0]).toMatchObject({content:"what is running?",voice_request:"status of every project",voice_requires_idle:true});
  // The window's controller is not involved: god mode's conversation is never the one on screen.
  expect(send).not.toHaveBeenCalled();
 }finally{forgetOwner(port,owner);await h.dispose();}
});

it("god mode's voice claims the approval mode of its own backend first (voice calls need it)",async()=>{
 // Found live 2026-11-16: god mode's project is never shown, so nothing claimed its approval
 // mode and every /voice/decide answered 409 approval_not_confirmed.
 const dir=mkdtempSync(join(tmpdir(),"gm-driver-approval-"));dirs.push(dir);const root=join(dir,"root");mkdirSync(root);
 const port=55691,base=`http://127.0.0.1:${port}`;const owner=newOwner("first",root);owner.pid=63;registerOwner(port,owner);
 const fetch=vi.fn(async(url:string)=>{
  if(url.includes("/health?")){const nonce=new URL(url).searchParams.get("nonce")!;return new Response(JSON.stringify({pid:owner.pid,proof:healthProof("token",nonce),bound:healthBound("token",nonce,owner.pid,root)}));}
  if(url.endsWith("/v1/project/session"))return new Response(JSON.stringify({protocol:1,workspace:root,process_id:"p",pid:owner.pid,client_id:owner.clientId,client_name:owner.name,role:"owner",trusted:true}));
  if(url.endsWith("/v1/driver/thread"))return new Response(JSON.stringify({thread_id:"chat-00000000aaaa"}));
  return new Response("{}",{status:503});});
 vi.stubGlobal("fetch",fetch);
 const claim=vi.spyOn(CrucibleController.prototype,"confirmedApprovalProcess").mockResolvedValueOnce(undefined).mockResolvedValueOnce("approval-1");
 const h=fixture({root,driver:{handle:async()=>({ok:true as const,result:{}})}});
 try{
  vi.spyOn(h.runtime,"backendUrl").mockReturnValue(base);(h.runtime as any).readyListeners[0](root);
  await expect(h.driverVoiceThread()).rejects.toThrow("God mode's approval mode is not confirmed.");
  const voice=await h.driverVoiceThread();expect(voice.current()).toBe(true);
  expect(claim).toHaveBeenCalledTimes(2);
 }finally{claim.mockRestore();forgetOwner(port,owner);await h.dispose();}
});

it("copying a provider to god mode carries the provider, model, key and plan sign-in, and nothing else",async()=>{
 const source=fixture(),driver=fixture({driver:{handle:async()=>({ok:true as const,result:{}})}});
 try{
  expect(await source.providerSetup()).toBeUndefined();
  await source.runtime.saveProvider("chatgpt","gpt-5.6-luna");
  await source.runtime.saveChatGPTRegistration("reg-1");
  (source.runtime as any).host.state.update("crucible.policy.shell","allow_all");
  const setup=await source.providerSetup();
  expect(setup).toEqual({backend:"chatgpt",model:"gpt-5.6-luna",fields:{},registration:{CRUCIBLE_CHATGPT_REGISTRATION:"reg-1"}});
  expect(JSON.stringify(setup)).not.toMatch(/MCP_SECRETS|SHELL_POLICY|allow_all/);
  const restart=vi.spyOn(driver.runtime,"restart").mockResolvedValue(undefined),start=vi.spyOn(driver.runtime,"startForWorkspace").mockResolvedValue({port:1,reused:false} as never);
  vi.spyOn(driver.runtime,"isInstalled").mockReturnValue(true);
  await driver.adoptProvider(setup!);
  expect(await driver.providerSetup()).toEqual(setup);
  expect(start).toHaveBeenCalledOnce();expect(restart).not.toHaveBeenCalled();
 }finally{await source.dispose();await driver.dispose();}
});
it("an API-key provider's key travels with the copy",async()=>{
 const plain={isEncryptionAvailable:()=>true,encryptString:(text:string)=>Buffer.from(text),decryptString:(data:Buffer)=>data.toString()};
 const source=fixture({encryption:plain});
 try{
  await source.runtime.saveProvider("anthropic","claude-fable-5-2","key-for-test",undefined);
  expect(await source.providerSetup()).toEqual({backend:"anthropic",model:"claude-fable-5-2",apiKey:"key-for-test",fields:{},registration:{}});
 }finally{await source.dispose();}
});
it("an OpenAI-compatible provider's Base URL travels with the copy, so god mode's backend can start",async()=>{
 const plain={isEncryptionAvailable:()=>true,encryptString:(text:string)=>Buffer.from(text),decryptString:(data:Buffer)=>data.toString()};
 const source=fixture({encryption:plain}),driver=fixture({encryption:plain,driver:{handle:async()=>({ok:true as const,result:{}})}});
 try{
  await source.runtime.saveProvider("openai_compatible","nvidia/nemotron-3-ultra-550b-a55b","nim-key",{CRUCIBLE_OPENAI_COMPAT_BASE_URL:"https://integrate.api.nvidia.com/v1"});
  (source.runtime as any).host.state.update("crucible.policy.shell","allow_all");
  const setup=await source.providerSetup();
  expect(setup).toEqual({backend:"openai_compatible",model:"nvidia/nemotron-3-ultra-550b-a55b",apiKey:"nim-key",
    fields:{CRUCIBLE_OPENAI_COMPAT_BASE_URL:"https://integrate.api.nvidia.com/v1"},registration:{}});
  expect(JSON.stringify(setup)).not.toMatch(/SHELL_POLICY|allow_all/);
  vi.spyOn(driver.runtime,"startForWorkspace").mockResolvedValue({port:1,reused:false} as never);
  vi.spyOn(driver.runtime,"isInstalled").mockReturnValue(true);
  await driver.adoptProvider(setup!);
  expect((await driver.runtime.getProviderSettings())?.extraEnv).toMatchObject({CRUCIBLE_OPENAI_COMPAT_BASE_URL:"https://integrate.api.nvidia.com/v1"});
  expect((await driver.driverPort().facts()).setUp).toBe(true);
  // Copying a provider without fields afterwards leaves none of the old ones behind.
  await driver.adoptProvider({backend:"openai_compatible",model:"m",fields:{},registration:{}});
  expect((await driver.runtime.getProviderSettings())?.extraEnv).not.toHaveProperty("CRUCIBLE_OPENAI_COMPAT_BASE_URL");
 }finally{await source.dispose();await driver.dispose();}
});
it("a provider missing a required field is not offered for the copy and does not count as set up",async()=>{
 const plain={isEncryptionAvailable:()=>true,encryptString:(text:string)=>Buffer.from(text),decryptString:(data:Buffer)=>data.toString()};
 const source=fixture({encryption:plain});
 try{
  await source.runtime.saveProvider("watsonx","openai/gpt-oss-120b","ibm-key",{WATSONX_SPACE_ID:"space-1"});
  vi.spyOn(source.runtime,"isInstalled").mockReturnValue(true);
  expect(await source.providerSetup()).toBeUndefined();
  expect((await source.driverPort().facts()).setUp).toBe(false);
  await source.runtime.saveProvider("watsonx","openai/gpt-oss-120b",undefined,{WATSONX_SPACE_ID:"space-1",WATSONX_URL:"https://us-south.ml.cloud.ibm.com"});
  expect((await source.providerSetup())?.fields).toEqual({WATSONX_SPACE_ID:"space-1",WATSONX_URL:"https://us-south.ml.cloud.ibm.com"});
 }finally{await source.dispose();}
});
