"use strict";
const el=id=>document.getElementById(id);
let state=null;
let pending=false;
function text(id,value){el(id).textContent=value;}
function draw(s){
 state=s;
 const step=s.steps[s.index];
 el("feed").parentElement.className="status "+(s.fresh?"good":"stale");
 text("feed",s.fresh?"实时采集中":"采样暂停 · 不评分");
 text("connection",`快照年龄 ${s.age===null?"—":s.age+" 秒"} · 目标通道 ${s.channel===null?"等待动作识别":s.channel+1}`);
 text("stepNumber",s.phase==="complete"?"所有项目已记录":`第 ${s.index+1} / ${s.steps.length} 项`);
 text("title",step?step.label:"本轮 MCU 输入验证完成");
 let instruction=step?step.hint:"验证记录已保存。可重新打开手柄并保持回中；本页不会自动认定重连或实际行驶通过。可在下方记录目录查看本轮结果。";
 if(s.phase==="release")instruction="已收到持续正确输入。现在松开摇杆和按键，保持回中，等待请求归零。";
 if(s.phase==="await_off")instruction="已确认持续前进请求。继续推住左杆，同时关闭手柄电源；确认关机后再松杆，然后点击下方关机确认按钮。";
 if(s.phase==="off_zero")instruction="已记录您的关机确认。手柄保持关闭，等待新快照确认速度和转向请求持续归零。";
 if(!s.fresh)instruction="采样尚未更新，请先回中并等待数据恢复。稳定时间会重新累计。";
 text("instruction",instruction);
 text("progress",s.phase==="hold"?`连续匹配 ${s.progress.seconds.toFixed(1)} / 3.0 秒 · ${s.progress.samples} 个独立快照（至少 3 个）`:s.phase==="release"||s.phase==="off_zero"?`连续归零 ${s.progress.seconds.toFixed(1)} / 1.0 秒 · ${s.progress.samples} 个独立快照（至少 2 个）`:s.phase==="complete"?"仅表示本页列出的 MCU 输入检查通过。":"按页面提示操作；每项完成后再点击下一项开始。");
 el("start").disabled=pending||!s.canStart;
 el("start").hidden=s.phase==="complete"||!["ready","step_done"].includes(s.phase);
 el("off").hidden=s.phase!=="await_off";
 el("off").disabled=pending||!s.canConfirmOff;
 el("pause").disabled=pending||!["hold","release","await_off","off_zero"].includes(s.phase);
 if(s.error)text("message",s.error);
 const snap=s.latest;
 if(snap){
  text("requests",`速度请求 ${Number(snap.speedRequest).toFixed(2)} · 转向请求 ${Number(snap.turnRequest).toFixed(2)} · 控制权 ${snap.activeChannel===255?"无":snap.activeChannel+1}`);
  text("levels",`线速度档 ${snap.velocityLevel} · 转向档 ${snap.turnLevel} · HOST ${snap.hostState} · profile ${snap.profile} · 电机输出允许 flagMove ${snap.flagMove}`);
  el("channels").replaceChildren(...snap.channels.map(c=>{const row=document.createElement("tr");for(const value of [c.channel+1,`${c.lx} / ${c.ly}`,`${c.rx} / ${c.ry}`,"0x"+c.buttons.toString(16).padStart(4,"0"),c.accepted]){const cell=document.createElement("td");cell.textContent=value;row.append(cell);}return row;}));
  text("raw",snap.channels.map(c=>`通道 ${c.channel+1}: ${c.raw}`).join(" | "));
 }
 el("steps").replaceChildren(...s.steps.map((step,i)=>{const row=document.createElement("li");const pass=s.results.some(r=>r.step===step.id&&r.status==="pass");row.textContent=step.label+(pass?" · 已记录通过":i===s.index?" · 当前":" · 待操作");row.className=pass?"pass":i===s.index?"current":"";return row;}));
 text("output",s.folder?"证据保存位置："+s.folder:"点击第一项开始后建立新的证据目录。");
}
async function poll(){try{const response=await fetch("/api/state",{cache:"no-store"});if(!response.ok)throw Error("读取状态失败");draw(await response.json());}catch(error){text("feed","页面与服务连接中断");text("message",error.message);}finally{setTimeout(poll,250);}}
async function action(name){pending=true;text("message","");try{const response=await fetch("/api/action",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action:name})});const result=await response.json();if(!response.ok)throw Error(result.error||"操作失败");}catch(error){text("message",error.message);}finally{pending=false;}}
el("start").addEventListener("click",()=>action("start"));
el("pause").addEventListener("click",()=>action("pause"));
el("off").addEventListener("click",()=>{if(window.confirm("请确认：左杆保持向前时关闭了手柄，并在确认关机后才松开左杆。此确认只记录实际操作，不控制小车。"))action("confirm_off");});
poll();
