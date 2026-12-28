import { useEffect,useId,useRef,useState } from "react";
import { CardShell } from "../components/shared/CardShell";
import { BtnGhost, BtnPrimary } from "../components/shared/buttons";
import { CrucibleLogo } from "../components/shared/CrucibleLogo";
import { vscode } from "../vscodeApi";
import { Projects } from "./Projects";
import { useGodModeFrame } from "./useGodMode";
const NO_COMPOSER=()=>[];
/** The existing projectless document, composed from the same React/theme system. */
export function DesktopWelcome(){
 // null until the app says god mode exists; reason is set while it cannot be entered yet.
 const [notice,setNotice]=useState(""),[godMode,setGodMode]=useState<{reason:string}|null>(null),mainArea=useRef<HTMLElement>(null),reasonId=useId();
 // God mode's Stage covers this main area, leaving Recents usable, as it does in a project.
 useGodModeFrame(mainArea,NO_COMPOSER);
 useEffect(()=>{const receive=(event:MessageEvent)=>{if(event.data?.type==="desktop/status"&&typeof event.data.text==="string")setNotice(event.data.text);if(event.data?.type==="desktop/godMode")setGodMode({reason:event.data.available===true?"":String(event.data.reason||"")});};window.addEventListener("message",receive);return()=>window.removeEventListener("message",receive);},[]);
 return <div className="desktop-welcome"><aside className="desktop-welcome-sidebar" aria-label="Recent projects"><header className="desktop-welcome-brand"><CrucibleLogo size={36}/><strong>Crucible</strong><small>Desktop</small></header><Projects/><p className="desktop-welcome-sidebar-note">Your projects and conversations stay together.</p></aside>
  <main ref={mainArea} className="desktop-welcome-main"><div className="desktop-welcome-intro"><span className="desktop-section-title">YOUR WORKSPACE</span><h1>Your project. Your conversation.</h1><p>Open a local folder to continue a conversation, inspect files and review changes.</p></div>
   <CardShell icon="folder" title="Open a workspace"><div className="desktop-welcome-card"><p>Choose a project to use Crucible’s chat, composer and workspace tools. Each project keeps its own conversations and drafts.</p><div className="desktop-welcome-actions"><BtnPrimary icon="plus" onClick={()=>vscode.postMessage({type:"desktop/openProject"} as never)}>Open project…</BtnPrimary>{godMode&&<BtnGhost aria-describedby={godMode.reason?reasonId:undefined} onClick={()=>vscode.postMessage({type:"desktop/godModeEnter"} as never)}>God mode</BtnGhost>}</div>
    {godMode?.reason&&<p id={reasonId}>{godMode.reason}</p>}</div></CardShell>
   <p role="status" className="desktop-welcome-notice">{notice||"Select a recent project, or open a folder to get started."}</p>
  </main></div>;
}
