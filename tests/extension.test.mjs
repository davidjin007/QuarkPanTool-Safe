import test from 'node:test';
import assert from 'node:assert/strict';
import { session } from '../chrome/session.mjs';

const API = 'https://drive-pc.quark.cn/1/clouddrive/';
const get = url => ({op:'open',method:'GET',url});
const download = {...get(API+'file/download'),method:'POST',body:{fids:['file1']}};

test('rejects non-Quark, unintended API methods and unknown file URLs',async () => {
  let count=0;
  const run=session(()=>{count++;});
  for (const request of [get('https://evil.test/'),get(API+'file/delete'),
    get('https://dl.quark.cn/user-file'),get(API+'file/download'),
    get('https://drive-pc.quark.cn.evil.test/1/clouddrive/file/sort')]) {
    await assert.rejects(()=>run(request));
  }
  assert.equal(count,0);
});

test('uses browser session, keeps signed URL private and fetches bounded ranges',async () => {
  const target='https://dl.quark.cn/data?sig=secret';
  let calls=0;
  const run=session(async (url,init)=>{
    calls++;
    assert.equal(init.credentials,'include');
    assert.equal(init.redirect,'error');
    assert.ok(!init.headers.cookie);
    if(calls===1) return Response.json({data:[{fid:'file1',download_url:target,extra:'secret'}]});
    assert.equal(url,target);
    assert.equal(init.headers.Range,'bytes=0-2');
    return new Response('123',{status:206,headers:{'Content-Range':'bytes 0-2/3','X-Test':'secret'}});
  });
  const info=await run(download);
  assert.ok(!JSON.stringify(info).includes('secret'));
  const alias=info.json.data[0].download_url;
  const response=await run({...get(alias),range:'bytes=0-2'});
  assert.ok(!JSON.stringify(response).includes('secret'));
  assert.equal(response.status,206);
  assert.equal((await run({op:'read',stream:response.stream})).chunk,'MTIz');
  await run({op:'close',stream:response.stream});
  await assert.rejects(()=>run({op:'read',stream:response.stream}));
});

test('rejects off-domain signed destinations',async()=>{
  for(const target of ['https://quark.cn.evil.test/file','http://dl.quark.cn/file','https://u:p@dl.quark.cn/file']){
    const run=session(async()=>Response.json({data:[{fid:'file1',download_url:target}]}));
    await assert.rejects(()=>run(download));
  }
});
