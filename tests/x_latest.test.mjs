// Exercise the browser scheduling decisions without opening X or using a logged-in profile.
import {readFileSync} from 'node:fs';
import {test} from "node:test";
import assert from "node:assert/strict";
import vm from "node:vm";

const source = readFileSync(new URL("../scripts/x_latest.mjs", import.meta.url),"utf8");
const start="2026-12-16T17:00:00Z", end="2026-12-16T18:00:00Z";
const item={id:"123",handle:"Sam",kind:"original",text:"plain",photos:[],videos:[],at:"2026-12-16T17:55:00Z",countsKnown:true};
const boundary={...item,id:"1",at:"2026-12-16T16:00:00Z"};
async function run(rows, {error="", errors=null, latest=true, detail=rows, empty=false}={}) {
  let report, handoff=false, inPost=false, gotoCount=0, guardCalls=0;
  const page={
    goto:async url=>{gotoCount++; inPost=url.includes("/status/")},
    waitForFunction:async ()=>true,
    mouse:{move:async()=>{},wheel:async()=>{}},
    evaluate:async (fn,arg)=>{
      const src=String(fn);
      if(src.includes("unexpected host")){
        const idx = guardCalls++;
        return errors ? (errors[idx] ?? "") : error;
      }
      if(src.includes("aria-selected"))return {latest,query:"q"};
      if(src.includes("No results for"))return empty;
      if(src.includes("const rows = []"))return inPost?detail:rows;
      throw Error("unexpected DOM read");
    }
  };
  const context={
    SPACE:"fixture",JOB:{kind:"feed",queries:["q"],max_pages:2,seconds:10,targets:["Sam","Bob"],start_at:start,end_at:end},
    listTaskSpaces:async()=>[],createTaskSpace:async()=>({page:()=>page,handOff:async()=>{handoff=true}}),
    setTimeout:fn=>fn(),
    console:{log:s=>{report=JSON.parse(s.slice("OCTP_RESULT ".length))}}
  };
  await vm.runInNewContext("(async () => {"+source+"})()", context);
  return {...report,handoff,gotoCount};
}
test("full detail replaces folded preview, time boundary excludes old posts",async ()=>{
  const result=await run([{...item,truncated:true},boundary],{detail:[{...item,text:"full text"}]});
  assert.equal(result.complete,true);
  assert.equal(result.items.length,1);
  assert.equal(result.items[0].text,"full text");
});
test("no cursor advancement for blank, unordered, stalled or mismatched search",async ()=>{
  for(const rows of [[],[item],[boundary,item],[{...item,handle:"unknown"},boundary]]){
    assert.equal((await run(rows)).complete,false);
  }
  assert.equal((await run([item,boundary],{latest:false})).complete,false);
  assert.equal((await run([],{empty:true})).complete,true);
});
test("a video post keeps its text and cover poster without dropping the author",async ()=>{
  const poster = "https://pbs.twimg.com/amplify_video_thumb/1/img/poster.jpg";
  const result=await run([{...item,video:true,videos:[poster]}, {...item,id:"2",handle:"Bob"},boundary]);
  assert.equal(result.complete,true);
  assert.deepEqual(result.failed,[]);
  assert.deepEqual(result.items.map(r=>r.id),["123","2"]);
  assert.deepEqual(result.items[0].videos,[poster]);
});
test("a login page or challenge pauses and hands control to the owner",async ()=>{
  const result=await run([],{error:"manual check"});
  assert.equal(result.complete,false);
  assert.equal(result.manual,true);
  assert.equal(result.handoff,true);
  assert.equal(result.gotoCount,1);
});
test("transient page failure reloads once and recovers without pausing",async ()=>{
  const recovered=await run([item,boundary],{errors:["page failure",""]});
  assert.equal(recovered.complete,true);
  assert.equal(recovered.handoff,false);
  assert.equal(recovered.gotoCount,2);
  assert.equal(recovered.items.length,1);

  const failed=await run([item,boundary],{errors:["page failure","page failure"]});
  assert.equal(failed.complete,false);
  assert.equal(failed.manual,false);
  assert.equal(failed.handoff,false);
  assert.equal(failed.reason,"page failure");
  assert.equal(failed.gotoCount,2);
});
