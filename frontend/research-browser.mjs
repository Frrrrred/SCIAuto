// Observe only a DOI selected from the project's public search receipt across publisher layouts.
function headings(args){
  const section=typeof args==="string"?args:(args?.section||"");
  const queryTerms=((typeof args==="object"&&args?.query)||section||"").toLowerCase().split(/\s+/).filter(w=>w.length>=3);
  const headingSel=".toc-section h2, article h2, main h2, section > h2";
  const nodes=[...document.querySelectorAll(headingSel)];
  const match=nodes.find(h=>h.textContent.trim().toLowerCase()===section.toLowerCase())
    || nodes.find(h=>h.textContent.trim().toLowerCase().includes(section.toLowerCase()));
  if(!match)return {available:nodes.map(h=>h.textContent.trim()).slice(0,24),paragraphs:[]};
  const container=(typeof match.closest==="function"&&match.closest("section,.toc-section"))||match.parentElement||document.body;
  const paragraphs=[...container.querySelectorAll("p")].filter(p=>!(typeof p.closest==="function"&&p.closest("figure,table,.fig,.table-wrap"))).map((p,i)=>{
    const anchor=p.previousElementSibling;
    const text=p.innerText.trim().slice(0,2000);
    const low=text.toLowerCase();
    const termHits=queryTerms.reduce((acc,t)=>acc+(low.includes(t)?2:0),0)+( /\d/.test(text)?1:0 );
    return {index:i+1,anchor:anchor?.id||p.id||`p-${i+1}`,text,score:termHits};
  }).filter(p=>p.text.length>=20);
  paragraphs.sort((a,b)=>b.score-a.score||a.index-b.index);
  return {heading:match.innerText.trim(),paragraphs:paragraphs.slice(0,12).map(({score,...rest})=>rest)};
}

export async function observe(doi,section,cancel,options={}){
  const {existsSync}=await import("node:fs");
  const guard=()=>{if(existsSync(cancel))throw Error("工程已停止本次浏览");};
  guard();
  const space=await taskSpace("SCIAuto · "+doi),page=space.page("p1");
  try{
    const isPlos=/^10\.1371\/journal\./i.test(doi);
    if(isPlos){
      const article="https://journals.plos.org/plosone/article?id="+doi;
      guard();
      await page.goto("https://journals.plos.org/plosone/article/metrics?id="+doi);
      const selector='a.article-tab-1';
      await page.waitForSelector(selector,{timeout:20000});
      const before=await page.evaluate(sel=>{const link=document.querySelector(sel);return {
        url:location.href,label:link.innerText.trim(),target:link.href,
        headings:[...document.querySelectorAll(".toc-section h2")].map(h=>h.innerText.trim()).slice(0,20)
      }},selector);
      if(before.target!==article)throw Error("出版页 Article 标签目的地已改变");
      const prefs="loc=role:button[name='Save Selected Preferences and Close']";
      if(await page.evaluate(()=>[...document.querySelectorAll("button")].some(b=>b.offsetWidth && b.innerText.trim()==="Save Selected Preferences and Close"))){
        await page.focus(prefs);
        await page.keyboard.press("Enter");
      }
      guard();
      await page.focus(selector);
      await page.keyboard.press("Enter");
      await page.waitForSelector(".toc-section h2",{timeout:20000});
      const after=await page.evaluate(()=>({url:location.href,title:document.title}));
      if(after.url!==article)throw Error("出版页 DOI 与所选论文不符");
      return {space:space.spaceId,page:page.label,before, ...after, ...await page.evaluate(headings,{section,query:options?.query||""})};
    }
    const landing=options?.landingUrl||("https://doi.org/"+encodeURIComponent(doi));
    await page.goto(landing);
    await page.waitForSelector("article h2, main h2, section > h2, h1",{timeout:20000});
    const after=await page.evaluate(()=>({url:location.href,title:document.title}));
    return {space:space.spaceId,page:page.label, ...after, ...await page.evaluate(headings,{section,query:options?.query||""})};
  }finally{await space.finish({keep:[]});}
}
