const exitLock="sciauto.instruction-drafts";

export function enableEditing(locks,ready){
  let release,active=true;
  const closed=new Promise(resolve=>{release=resolve;});
  locks.request(exitLock,{mode:"shared",ifAvailable:true},async lock=>{
    if(!active||!lock)return;
    ready();
    await closed;
  });
  return ()=>{active=false;release();};
}

export function protectDraft(editor,locks){
  let release;
  editor.subscribe(()=>{
    if(editor.dirty()||editor.saving){
      if(release)return;
      const saved=new Promise(resolve=>{release=resolve;});
      editor.unlocking=locks.request(exitLock,{mode:"shared"},()=>saved);
    }else if(release){
      release();release=null;
    }
  });
}

export async function flushForExit(editors){
  await Promise.all([...editors.values()].map(editor=>editor.flush()));
  for(const [key,editor] of editors){
    if(editor.dirty()||editor.state.conflict){
      const [project,chat]=key ? key.split("/") : [null];
      throw Object.assign(new Error("请先处理未保存的指令草稿。"+editor.state.error),{project,chat});
    }
    await editor.unlocking;
  }
}

export async function quitWithDrafts(editors,locks,quit){
  await flushForExit(editors);
  return locks.request(exitLock,{ifAvailable:true},lock=>{
    if(!lock)throw new Error("另一窗口正在编辑指令或仍有未保存的草稿。请先在该窗口保存并关闭编辑面板。");
    return quit();
  });
}

// The same editor survives closing the dialog while a save is completing.
export class InstructionEditor {
  constructor(request){
    this.request=request;
    this.state={data:null,text:"",busy:false,error:"",conflict:false};
    this.queue=Promise.resolve();
    this.listeners=new Set();
    this.edits=0;
  }

  update(fields){
    this.state={...this.state,...fields};
    for(const listener of this.listeners)listener();
  }

  subscribe=listener=>{
    this.listeners.add(listener);
    return ()=>this.listeners.delete(listener);
  };

  dirty(){
    return this.state.data!==null && this.state.text!==this.state.data.content;
  }

  change(text){
    if(!this.state.data?.version||this.state.readFailed||this.state.data.canWrite===false)return;
    this.edits++;
    this.update({text});
    clearTimeout(this.timer);
    if(!this.state.conflict)this.timer=setTimeout(()=>this.flush(),800);
  }

  enqueue(action){
    clearTimeout(this.timer);
    this.queue=this.queue.then(async()=>{
      this.update({busy:true});
      try{await action();}
      catch(error){this.update({error:error.message,conflict:this.state.conflict||error.status===409});}
      finally{this.update({busy:false});}
    });
    return this.queue;
  }

  async save(){
    if(!this.dirty()||this.state.conflict||this.state.readFailed||this.state.data?.canWrite===false)return;
    const {data,text}=this.state;
    this.saving=true;
    try{
      const saved=await this.request("save-agent-file",{version:data.version,content:text});
      if(typeof saved?.version!=="string"||!saved.version.trim()||saved.version==="absent"||
        saved.version===data.version||saved.content!==text)throw Error("写入回执与草稿不符，已保留草稿");
      this.update({data:saved,text:this.state.text===text?saved.content:this.state.text,error:""});
    }finally{this.saving=false;}
  }

  async read(discard){
    const edits=this.edits;
    let latest;
    try{
      latest=await this.request("agent-file",{});
      if(typeof latest?.version!=="string"||!latest.version.trim()||typeof latest.content!=="string")
        throw Error("未收到完整规则，请重新读取");
      this.update({readFailed:false});
    }catch(error){
      this.update({readFailed:true});
      throw error;
    }
    if(this.edits!==edits || (!discard && this.dirty())){
      if(latest.version!==this.state.data?.version){
        throw Object.assign(new Error("磁盘版本已改变，可复制草稿后重新载入。"),{status:409});
      }
      return;
    }
    this.update({data:latest,text:latest.content,error:"",conflict:false});
  }

  flush(){return this.enqueue(()=>this.save());}

  async beforeSend(){
    await this.flush();
    if(this.dirty() || this.state.conflict){
      throw new Error("请在「人格与指令」确认保存后再发送。"+this.state.error);
    }
  }

  refresh(){
    return this.enqueue(async()=>{
      if(this.state.conflict)return;
      await this.save();
      await this.read(false);
    });
  }

  reloadDisk(){return this.enqueue(()=>this.read(true));}
}
