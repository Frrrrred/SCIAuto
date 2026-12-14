function QualityPanel({projects,initialProject,request}){
  const [picked,setPicked]=React.useState("");
  const [path,setPath]=React.useState(".");
  const [includeMutations,setIncludeMutations]=React.useState(false);
  const [result,setResult]=React.useState(null),[error,fail]=React.useState(""),[busy,setBusy]=React.useState(false);
  const target=picked||initialProject||projects?.[0]?.id||"";
  async function run(run_tests){
    setBusy(true);fail("");setResult(null);
    try{
      const data=await request("lab-resources",{project:target,op:"ub-quality",args:{path,run_tests,include_mutations:includeMutations}});
      if(!data.ok)throw Error(data.error||"质量检查失败");
      setResult(data);
    }catch(err){fail(err.message);}finally{setBusy(false);}
  }
  const h=React.createElement,t=result?.unitTests;
  const highCrap=Array.isArray(result?.highCrapFunctions)?result.highCrapFunctions:[];
  const dups=Array.isArray(result?.duplicateFunctions)?result.duplicateFunctions:[];
  const muts=Array.isArray(result?.mutationCandidates)?result.mutationCandidates:[];
  return h("details",{className:"mx-6 mt-2 rounded-xl border p-2 text-xs","aria-label":"UB 工程质量检查"},
    h("summary",null,"UB 工程质量检查"),
    h(StudioSelect,{"aria-label":"质量检查工程",value:target,disabled:busy,onChange:e=>{setPicked(e.target.value);setResult(null);}},
      (projects||[]).map(p=>h("option",{key:p.id,value:p.id},p.title))),
    h("input",{"aria-label":"质量检查路径",value:path,disabled:busy,onChange:e=>{setPath(e.target.value);setResult(null);}}),
    h("label",{className:"mx-2 inline-flex items-center gap-1"},
      h("input",{type:"checkbox","aria-label":"启用轻量 AST 算子变异检测",checked:includeMutations,disabled:busy,onChange:e=>setIncludeMutations(e.target.checked)}),
      "启用轻量 AST 算子变异检测"),
    h("button",{type:"button",disabled:busy||!target,onClick:()=>run(false)},"扫描 Python 源码"),
    h("button",{type:"button",disabled:busy||!target,onClick:()=>run(true)},"扫描并运行工程 unittest"),
    error&&h("p",{role:"alert"},error),
    result&&h("div",{"aria-label":"UB 实测结果",className:"space-y-1.5 pt-1"},
      h("p",null,"已扫描 "+result.scan.scannedFiles+"/"+result.scan.eligibleFiles+" 个文件 · "+(result.passedGate?"已通过":"未通过验收")),
      h("p",null,t?"执行 "+(t.executed??"未知")+"，通过 "+(t.passedCount??"未知")+"，跳过 "+(t.skipped??"未知")+"，失败 "+(t.failed??"未知")+"，错误 "+(t.errors??"未知"):"未运行测试"),
      h("p",null,result.coverageMethod),
      highCrap.length>0&&h("details",null,h("summary",null,`高复杂度 CRAP 函数明细 (${highCrap.length})`),
        highCrap.map((f,i)=>h("p",{key:i,className:"font-mono"},`${f.file}:${f.line} ${f.function} · CC=${f.cyclomatic} · CRAP=${f.crap??"未知"}`))),
      dups.length>0&&h("details",null,h("summary",null,`重复代码块明细 (${dups.length})`),
        dups.map((d,i)=>h("p",{key:i,className:"font-mono"},`${d.left} ≈ ${d.right} (${Math.round((d.similarity||0)*100)}%)`))),
      result.mutationSummary&&h("p",null,"候选 "+result.mutationSummary.total+"，基线命中 "+(t?result.mutationSummary.covered:"未测")+"，实际运行 "+result.mutationSummary.executed+"，检出 "+result.mutationSummary.killed+"，存活 "+result.mutationSummary.survived+"，未执行 "+result.mutationSummary.not_executed+"，无结论 "+result.mutationSummary.inconclusive),
      muts.length>0&&h("details",null,h("summary",null,`AST 算子变异探测点 (${muts.length})`),
        muts.map((m,i)=>h("p",{key:i,className:"font-mono"},`${m.file}:${m.line}:${m.column} · ${m.function} ${m.originalOp} → ${m.mutatedOp} · ${m.status} (${m.reason}) · ${t?(m.covered?"基线已命中":"基线未命中"):"覆盖未测"}`))),
      [...result.scan.errors,...result.numericalWarnings.map(v=>v.file+":"+v.line+" · "+v.detail)].map((s,i)=>h("p",{key:i},s)),
      h("details",null,h("summary",null,"扫描文件与函数覆盖"),h("pre",null,result.scan.files.join("\n")),
        result.functions.map(f=>h("p",{key:f.file+":"+f.line},f.file+":"+f.line+" "+f.function+" · "+(f.coverageRatio==null?"覆盖未知":Math.round(f.coverageRatio*100)+"% 执行行"))))));
}
