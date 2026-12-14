// A stored manuscript revision owns its result, regardless of completion order.
export class Builds{
  constructor(){this.head=0;this.selection=Symbol();this.active=new Map();this.last=null;}
  saved(rev){this.head=Math.max(this.head,rev);}
  inspect(){this.selection=Symbol();}
  compile(rev,manual,io){
    if(rev!==this.head)return;
    if(this.active.has(rev))return this.active.get(rev);
    if(!manual&&rev===this.last)return;
    this.last=rev;
    const task=this.execute(rev,io,this.selection).finally(()=>this.active.delete(rev));
    this.active.set(rev,task);return task;
  }
  async execute(rev,io,selection){
    const current=()=>rev===this.head,display=()=>selection===this.selection;
    try{
      const value=await io.start(rev);
      if(current())await io.finish(rev,value,current,display);
    }catch(e){if(current())io.fail(rev,e);}
  }
}
export class SaveTimers{
  save;
  build;
  retry;
  clear(){clearTimeout(this.save);clearTimeout(this.build);clearTimeout(this.retry);}
  edit(commit,enabled,delay){
    this.clear();
    this.save=setTimeout(()=>commit("save"),800);
    if(enabled)this.build=setTimeout(()=>commit("auto"),delay);
  }
  ready(commit){clearTimeout(this.retry);this.retry=setTimeout(commit,40);}
}
