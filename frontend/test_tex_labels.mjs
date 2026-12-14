import assert from 'node:assert/strict';
import {labelIndex,targetAt} from './ui/tex-labels.js';
const docs={'parts/fig.tex':'\\label{ast:fig}', 'parts/table.tex':'\\label{ast:table}', 'unused.tex':'\\label{fake}'};
const main=String.raw`\input{parts/fig}\input{./parts/table.tex}
\cref{ast:fig, ast:table} % \label{lie}
\verb!\label{fake}! \begin{verbatim}
\label{other}
\end{verbatim} \label{end}
\% \label{percent} \\label{slash}
\ref{absent}\label{ab}\label{abc}\ref{abc}\ref{ab}
\ref{toString}\label{toString}
`;
const x=labelIndex('main.tex',main,docs);
assert.deepEqual(x.keys.sort(),['ab','abc','ast:fig','ast:table','end','percent','toString'].sort());
let hit=targetAt(x,'main.tex',main.indexOf('ast:table')+3);
assert.equal(hit.key,'ast:table');assert.deepEqual(hit.targets.map(x=>[x.file,x.line]),[['parts/table.tex',1]]);
assert.equal(x.issues.length,1);assert.equal(x.issues[0].type,'missing');assert.equal(x.issues[0].key,'absent');assert.equal(x.issues[0].locations[0].line,7);
assert.equal(targetAt(x,'main.tex',0),undefined);
const dupe=labelIndex('main.tex',main,{...docs,'parts/table.tex':'\n\\label{ast:fig}\n\\label{ast:table}'});
assert(!dupe.keys.includes('ast:fig'));
assert.deepEqual(dupe.issues.find(e=>e.type==='duplicate').locations.map(e=>[e.file,e.line]),[['parts/fig.tex',1],['parts/table.tex',2]]);
const recursive=labelIndex('root.tex','\\input{x}\\input{root}',{'x.tex':'\\input{root}\\label{x}'});
assert.deepEqual(recursive.keys,['x']);
assert.equal(labelIndex('root.tex','\\input{x}\\input{x}',{'x.tex':'\\label{x}'}).issues[0].type,'duplicate');
console.log('label index: reachable sources, duplicate, missing, comments, literal regions, offsets, cycles, prototype keys verified');

// Distinguish the two edges of a reference from its neighbouring punctuation.
const rangeSource=String.raw`See \ref{k-1}, \ref{k-1}\label{k-1}`;
const indexed=labelIndex('r.tex',rangeSource);
for(const occurrence of indexed.references){
  assert.equal(occurrence.file,'r.tex');assert.equal(occurrence.line,1);
  assert.equal(rangeSource.slice(occurrence.start,occurrence.end),'k-1');
  assert.equal(targetAt(indexed,'r.tex',occurrence.start).key,'k-1');
  assert.equal(targetAt(indexed,'r.tex',occurrence.end).key,'k-1');
  assert.equal(targetAt(indexed,'r.tex',occurrence.end+1),undefined);
  assert.equal(targetAt(indexed,'r.tex',occurrence.start-1),undefined);
  assert.equal(targetAt(indexed,'other.tex',occurrence.start),undefined);
}
assert.equal(targetAt(x,'main.tex',main.indexOf('absent')).targets.length,0);
assert.deepEqual(labelIndex('r.tex','',{}).keys,[]);

const spaced=String.raw`\cref{ abc,  def }\label{abc}\label{def}`;
for(const ref of labelIndex('s.tex',spaced).references)assert.equal(spaced.slice(ref.start,ref.end),ref.key);
const many=labelIndex('r.tex',String.raw`\input{x}\input{x}\input{x}`,{'x.tex':'\\label{x}'});
assert.equal(many.issues.length,1);assert.equal(many.issues[0].locations.length,2);
