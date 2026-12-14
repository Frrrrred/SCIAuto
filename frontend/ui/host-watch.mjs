export async function readDirectories(keys,project,request,active){
  const next={};
  for(const key of keys){
    if(!active())break;
    try{
      const result=await request("members",{project,path:key.slice(project.length+1)});
      if(active())next[key]=result;
    }catch(error){
      if(active())next[key]={error:error.message};
      break;
    }
  }
  return next;
}

export function observedPath(data,project,parts){
  let folder="",item;
  for(const part of parts){
    const listing=data[project+"/"+folder];
    if(!listing)return null;
    if(listing.error)return {error:listing.error};
    item=listing.items.find(entry=>entry.name===part);
    if(!item)return {missing:folder};
    if(!item.directory&&item.path!==parts.join("/"))return {missing:folder};
    folder=item.path;
  }
  return {item};
}

export function reconcileSelection(status,previous,removed,update){
  if(!status)return;
  if(status.missing===undefined){
    previous.current=null;update(status);return;
  }
  // Enumeration temporarily skips a file while another process holds it exclusively.
  if(previous.current===status.missing){previous.current=null;removed(status.missing);}
  else previous.current=status.missing;
}
