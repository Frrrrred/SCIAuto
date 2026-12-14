const limit=256*1024*1024;
const structureKinds=new Set(["molecule","sequence","volume"]);

export function tryStructurePreview(request,args,signal,fileKind){
  const bcif=/\.bcif$/i.test(args.item.name);
  const kind=bcif?"molecule":fileKind;
  if(kind==="array")return structurePreview(request,args,signal,true,kind);
  if(kind==="mesh")return meshPreview(request,args,signal);
  if(structureKinds.has(kind))return structurePreview(request,args,signal,bcif||kind==="volume",kind);
}

async function meshPreview(request,args,signal){
  const view=await structurePreview(request,args,signal,true,"mesh");
  const metadata=await request("host-preview",args,signal);
  return {...view,editable:metadata.editable};
}

function structureText(bytes,label){
  const [first,second]=new Uint8Array(bytes,0,Math.min(bytes.byteLength,2));
  const encoding=first===255&&second===254?"utf-16le":first===254&&second===255?"utf-16be":"utf-8";
  try{return new TextDecoder(encoding,{fatal:true}).decode(bytes);}
  catch{throw Error("无法读取"+label+"文本，请检查文件编码");}
}

export async function structurePreview(request,args,signal,binary,kind="molecule"){
  const label=kind==="sequence"?"序列":"分子结构";
  if(args.item.size>limit)throw Error("结构文件超过 256 MiB 预览上限，可下载原件");
  if(!binary){
    const preview=await request("host-preview",args,signal);
    if(preview.kind!=="text")throw Error("无法读取"+label+"文本");
    if(!preview.truncated)return {kind,data:preview.text,editable:preview.editable};
  }
  const {blob}=await request("host-download",args,signal);
  const bytes=await blob.arrayBuffer();
  return {kind,data:binary?bytes:structureText(bytes,label)};
}
