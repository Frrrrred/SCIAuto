import test from 'node:test';
import assert from 'node:assert/strict';
import {Builds,SaveTimers} from './ui/save-build.js';
function gate(){let resolve,reject;const wait=new Promise((ok,err)=>{resolve=ok;reject=err;});return {resolve,reject,wait};}
function setup(){
 const q=new Builds(),pending=[],events=[];
 const io={start(rev){const g=gate();pending.push({rev,...g});return g.wait;},async finish(v,result,current,display){if(current())events.push([v,result,display()]);},fail(v,e){events.push([v,e.message]);}};
 return {q,io,pending,events};
}
test('slower first build cannot restore its status or PDF after a later save',async()=>{
 const {q,io,pending,events}=setup();
 q.saved(1);const old=q.compile(1,false,io);q.saved(2);const newest=q.compile(2,false,io);
 pending[1].resolve('new failure');await newest;pending[0].resolve('old PDF');await old;
 assert.deepEqual(events,[[2,'new failure',true]]);
});
test('a manual history selection is respected even by the current result',async()=>{
 const {q,io,pending,events}=setup();q.saved(3);const running=q.compile(3,false,io);q.inspect();pending[0].resolve('pdf');await running;
 assert.deepEqual(events,[[3,'pdf',false]]);
});
test('same revision joins the active compile; only explicit rebuild retries afterward',async()=>{
 const {q,io,pending}=setup();q.saved(1);const a=q.compile(1,false,io);q.compile(1,true,io);assert.equal(pending.length,1);
 pending[0].resolve('ok');await a;await q.compile(1,false,io);assert.equal(pending.length,1);
 const b=q.compile(1,true,io);assert.equal(pending.length,2);pending[1].resolve('again');await b;
});
test('old transport errors are silent; latest transport error is attributed; stale request cannot regress head',async()=>{
 const {q,io,pending,events}=setup();q.saved(2);const a=q.compile(2,false,io);q.saved(4);q.saved(1);const b=q.compile(4,false,io);
 pending[0].reject(Error('old'));await a;pending[1].reject(Error('new'));await b;assert.deepEqual(events,[[4,'new']]);
});
test('idle save, format delay and replacing an edit or explicit save',t=>{
  t.mock.timers.enable({apis:['setTimeout']});
  const clock=new SaveTimers(),calls=[],act=name=>calls.push(name);
  clock.edit(act,true,2000);t.mock.timers.tick(750);clock.edit(act,true,2000);
  t.mock.timers.tick(799);assert.deepEqual(calls,[]);t.mock.timers.tick(1);assert.deepEqual(calls,['save']);
  t.mock.timers.tick(1199);assert.deepEqual(calls,['save']);t.mock.timers.tick(1);assert.deepEqual(calls,['save','auto']);
  clock.edit(act,false,1000);t.mock.timers.tick(2000);assert.deepEqual(calls,['save','auto','save']);
  clock.edit(act,true,1000);clock.ready(()=>act('retry'));clock.clear();t.mock.timers.tick(2000);assert.equal(calls.length,3);
  clock.ready(()=>act('obsolete'));clock.ready(()=>act('retry'));t.mock.timers.tick(39);assert.equal(calls.length,3);
  t.mock.timers.tick(1);assert.deepEqual(calls.slice(3),['retry']);
});

test('an uncommitted revision never launches a compiler',async()=>{
  const {q,io,pending}=setup();await q.compile(1,false,io);assert.deepEqual(pending,[]);
});
