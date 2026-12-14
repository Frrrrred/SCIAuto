import {n as react} from "./sciauto-jsx-runtime.js";
import {MemberAction} from "./sciauto-host-move.js";
const R=react();

export function DeleteForm({target,request,done,close}){
  const destination=target.item.directory?"工程回收目录，包含该目录的全部内容":"工程回收目录";
  return R.createElement(MemberAction,{target,request,done,close,operation:"delete-member",
    title:"删除工程成员",command:"确认删除",progress:"正在移入回收目录…",destination});
}
