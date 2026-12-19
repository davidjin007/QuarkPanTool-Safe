import {session} from './session.mjs';

let active;
chrome.action.onClicked.addListener(() => {
  if (active) {
    active.postMessage({focus:true});
    return;
  }
  const port=chrome.runtime.connectNative('com.quarkpantool.desktop');
  active=port;
  const run=session();
  let ready=false;
  port.onMessage.addListener(async m=>{
    if (m.op==='ready') {
      ready=true;
      chrome.action.setBadgeText({text:'ON'});
      return;
    }
    try {
      const result=m.op==='home'
        ? await chrome.tabs.create({url:'https://pan.quark.cn/'}).then(()=>({}))
        : await run(m);
      if (active===port) port.postMessage({id:m.id,result});
    } catch {
      if (active===port) port.postMessage({id:m.id,error:true});
    }
  });
  port.onDisconnect.addListener(()=>{
    void chrome.runtime.lastError;
    run.disconnect();
    active=null;
    chrome.action.setBadgeText({text:''});
    if (!ready) chrome.tabs.create({url:chrome.runtime.getURL('help.html')});
  });
});
