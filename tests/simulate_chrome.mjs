// Simulates only Chrome's message pipe and the Quark server, no browser installation.
import {session} from '../chrome/session.mjs';
const file = Buffer.alloc(2*1024*1024 + 17,0x2a);
const item={fid:'f1',file_name:'demo.bin',size:file.length,dir:false};
let reads=0;
const run=session(async (url,init)=>{
  if (url.includes('/file/sort?')) return Response.json({data:{list:[item]}});
  if (url.includes('/file/download?'))
    return Response.json({data:[{...item,download_url:'https://dl.quark.cn/example?test=private'}]});
  if (url !== 'https://dl.quark.cn/example?test=private') throw Error('invalid');
  const [a,b]=init.headers.Range.slice(6).split('-').map(Number);
  reads++;
  return new Response(file.subarray(a,b+1),{status:206,headers:{
    'ETag':'"sample"','Content-Range': 'bytes '+a+'-'+b+'/'+file.length
  }});
});
let pending=Buffer.alloc(0);
async function handle(m){
  if(m.op==='ready') return;
  if(m.op==='disconnect') process.exit(0);
  let response;
  try{
    const result=await run(m);
    if (JSON.stringify(result).includes('private')) process.exit(3);
    response={id:m.id,result};
  }catch{response={id:m.id,error:true};}
  const payload=Buffer.from(JSON.stringify(response));
  const prefix=Buffer.alloc(4);
  prefix.writeUInt32LE(payload.length);
  process.stdout.write(Buffer.concat([prefix,payload]));
}
process.stdin.on('data',chunk=>{
  pending=Buffer.concat([pending,chunk]);
  while(pending.length>=4){
    const size=pending.readUInt32LE();
    if(pending.length<size+4) return;
    const m=JSON.parse(pending.subarray(4,4+size));
    pending=pending.subarray(4+size);
    handle(m);
  }
});
