// All network access is initiated here, in the Chrome profile chosen by the user.
const API = 'https://drive-pc.quark.cn/1/clouddrive/';
const SAVE = 'https://drive.quark.cn/1/clouddrive/share/sharepage/save';
const methods = new Map([
  [API+'file/sort','GET'], [API+'file/download','POST'],
  [API+'share/sharepage/token','POST'], [API+'share/sharepage/detail','GET'],
  [SAVE,'POST'], [API+'task','GET']
]);

function check(ok) {
  if (!ok) throw Error('invalid');
}

function safeURL(raw) {
  check(typeof raw === 'string' && !/[\s\\]/.test(raw));
  const u = new URL(raw);
  check(u.protocol === 'https:' && !u.port && !u.username && !u.password && !u.hash &&
        /^(?:[a-z0-9-]+\.)*quark\.cn$/.test(u.hostname));
  return u;
}

function pick(obj, keys) {
  return Object.fromEntries(keys.filter(k=>Object.hasOwn(obj,k)).map(k=>[k,obj[k]]));
}

function base64(bytes) {
  if (bytes.toBase64) return bytes.toBase64();
  let data = '';
  for (let i=0; i<bytes.length; i+=8192) data += String.fromCharCode(...bytes.subarray(i,i+8192));
  return btoa(data);
}

export function session(send=fetch) {
  const links = new Map();
  const streams = new Map();

  function filtered(endpoint, body) {
    const result = pick(body,['code','status']);
    if (!body.data || body.code || (body.status && body.status !== 200)) return result;
    const data = body.data;
    if (endpoint === API+'file/download') {
      check(Array.isArray(data) && data.length === 1);
      const item = data[0];
      const url = safeURL(item.download_url);
      const alias = url.origin+'/qpt/'+crypto.randomUUID();
      links.clear(); // The desktop queue transfers one file at a time.
      links.set(alias,url.href);
      result.data = [{...pick(item,['fid','dir','size','file_name','md5']),download_url:alias}];
    } else if (endpoint === API+'file/sort' || endpoint === API+'share/sharepage/detail') {
      result.data = {...pick(data,['is_owner']), list:data.list.map(item=>pick(item,[
        'fid','file_name','file_type','dir','size','md5','updated_at','pdir_fid',
        'include_items','share_fid_token','status']))};
      result.metadata = pick(body.metadata || {},['_size','_total']);
    } else if (endpoint === SAVE) result.data = pick(data,['task_id']);
    else if (endpoint === API+'task') result.data = pick(data,['status']);
    else result.data = pick(data,['stoken']);
    return result;
  }

  async function open(m) {
    const u = safeURL(m.url);
    const endpoint = u.origin+u.pathname;
    const link = links.get(u.href);
    const headers = {};
    const init = {method:m.method, credentials:'include', cache:'no-store',
                  redirect:'error', referrerPolicy:'no-referrer', headers};
    if (link) {
      check(m.method==='GET' && streams.size<10);
      if (m.range) {
        check(/^bytes=\d+-\d+$/.test(m.range));
        headers.Range = m.range;
        if (m.etag) {
          check(/^"[!#-~]+"$/.test(m.etag));
          headers['If-Range']=m.etag;
        }
      }
    } else {
      check(methods.has(endpoint) && methods.get(endpoint) === m.method);
      if (m.method==='POST') {
        headers['Content-Type']='application/json';
        init.body=JSON.stringify(m.body);
      }
    }
    const controller = new AbortController();
    init.signal=controller.signal;
    const timer=setTimeout(()=>controller.abort(),30000);
    try {
      const response=await send(link || u.href,init);
      if (!link) {
        if (response.status===401) return {status:401,json:{code:31001}};
        return {status:response.status,json:filtered(endpoint,await response.json())};
      }
      const stream=crypto.randomUUID();
      const safeHeaders={};
      for (const name of ['content-length','content-range','content-encoding','content-type','etag']) {
        if (response.headers.has(name)) safeHeaders[name]=response.headers.get(name);
      }
      if (/^attachment/i.test(response.headers.get('content-disposition') || ''))
        safeHeaders['content-disposition']='attachment';
      streams.set(stream,{reader:response.body?.getReader(),controller,tail:null});
      return {status:response.status,headers:safeHeaders,stream};
    } finally { clearTimeout(timer); }
  }

  async function run(m) {
    if (m.op==='open') return open(m);
    const entry=streams.get(m.stream);
    if (m.op==='close') {
      entry?.controller.abort();
      streams.delete(m.stream);
      return {};
    }
    check(m.op==='read' && entry);
    const timer=setTimeout(()=>entry.controller.abort(),30000);
    try {
      const bytes=entry.tail || (await entry.reader?.read())?.value;
      if (!bytes?.length) return {chunk:''};
      const limit=128*1024;
      entry.tail=bytes.length>limit ? bytes.subarray(limit) : null;
      return {chunk:base64(bytes.subarray(0,limit))};
    } finally { clearTimeout(timer); }
  }
  run.disconnect = () => {
    for(const entry of streams.values()) entry.controller.abort();
    streams.clear();
    links.clear();
  };
  return run;
}
