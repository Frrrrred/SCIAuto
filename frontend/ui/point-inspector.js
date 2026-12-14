import {n as react} from "./sciauto-jsx-runtime.js";
import {cloudParts, markerPosition, pickPoint, pointGesture, pointPalette} from "./sciauto-point-cloud.js";
const R=react(), h=R.createElement;

function swatch(color) {
  return h("span",{key:color,title:color,"aria-label":color,style:{
    width:11,height:11,display:"inline-block",backgroundColor:color,border:"1px solid #aaa",borderRadius:2
  }});
}

function colorKey(palette) {
  if (!palette) return "逐点 sRGB";
  if (!palette.length) return "无逐点颜色";
  return ["sRGB ",...palette.map(swatch)];
}

function pointValue(hit) {
  if (!hit) return "点击点查看坐标和颜色";
  const rgb = hit.color ? "RGB " + hit.color.slice(1).match(/../g).map(v=>parseInt(v,16)).join(", ") : "无逐点颜色";
  return "点 "+hit.number+" · XYZ ("+hit.xyz.join(", ")+") · "+rgb;
}

function trackMarker(marker, hit, controls) {
  if (!hit) return;
  const canvas=controls.domElement;
  function place() {
    const xy=markerPosition(hit,controls.object,canvas.getBoundingClientRect());
    marker.hidden=!xy;
    if (xy) { marker.style.left=xy[0]+"px"; marker.style.top=xy[1]+"px"; }
  }
  const resize=new ResizeObserver(place);
  resize.observe(canvas);controls.addEventListener("change",place);place();
  return ()=>{resize.disconnect();controls.removeEventListener("change",place);};
}

export function PointInspector({root,controls}) {
  const clouds=R.useMemo(()=>cloudParts(root),[root]);
  const palette=R.useMemo(()=>pointPalette(clouds),[clouds]);
  const [hit,select]=R.useState(null),marker=R.useRef(null);
  R.useEffect(()=>{
    const canvas=controls.domElement;
    return pointGesture(canvas,(x,y)=>select(pickPoint(clouds,controls.object,canvas.getBoundingClientRect(),x,y)));
  },[clouds,controls]);
  R.useLayoutEffect(()=>trackMarker(marker.current,hit,controls),[hit,controls]);
  return h(R.Fragment,null,
    h("div",{className:"pointer-events-none absolute left-3 top-3 z-10 rounded-md bg-black/70 px-2 py-1 text-xs text-white"},
      h("div",{"aria-label":"点云色标",className:"flex items-center gap-1"},colorKey(palette)),
      h("output",{"aria-label":"选中点读数","aria-live":"polite"},pointValue(hit))),
    h("span",{ref:marker,hidden:!hit,"aria-label":"选中点位置",style:{
      position:"absolute",pointerEvents:"none",zIndex:1,width:14,height:14,border:"2px solid white",
      borderRadius:"50%",boxShadow:"0 0 0 1px #111",transform:"translate(-50%, -50%)"
    }}));
}
