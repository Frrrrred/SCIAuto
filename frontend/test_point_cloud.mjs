import test from "node:test";
import assert from "node:assert/strict";
import {pointColor,pointPalette,inView,nearer,pointGesture} from "./ui/point-cloud.mjs";
const attr=(rows)=>({count:rows.length,getX:i=>rows[i][0],getY:i=>rows[i][1],getZ:i=>rows[i][2]});
const linear=x=>x/255<=.04045?x/255/12.92:((x/255+.055)/1.055)**2.4;
const ink={clone(){return Object.create(this);}, fromBufferAttribute(a,i){const byte=v=>Math.round(255*(v<=.0031308?12.92*v:1.055*v**(1/2.4)-.055));this.rgb=byte(a.getX(i))*65536+byte(a.getY(i))*256+byte(a.getZ(i));return this;},getHex(){return this.rgb;}};
test("color values and palette reflect source sRGB, optional color and overflow",()=>{
 const rows=[[0,6,15],[32,184,96],[0,6,15]],color=attr(rows.map(a=>a.map(linear)));
 assert.equal(pointColor({color,ink},0),"#00060f");assert.equal(pointColor({color,ink},1),"#20b860");assert.equal(pointColor({},0),null);
 assert.deepEqual(pointPalette([{color,ink},{color:undefined}]),["#00060f","#20b860"]);
 for(const n of [8,9]){const c=attr(Array.from({length:n},(_,i)=>[linear(i),0,0]));assert.equal(pointPalette([{color:c,ink}])?.length,n===8?8:undefined);}
});
test("clipping, radius and competition between candidate points",()=>{
 for(const axis of ["x","y","z"]){for(const val of [-1,1,-1.01,1.01])assert.equal(inView({x:0,y:0,z:0,[axis]:val}),Math.abs(val)<=1);}
 assert.equal(inView({x:NaN,y:0,z:0}),false);
 assert.equal(nearer(25,0,{distance:Infinity,depth:Infinity}),true);assert.equal(nearer(25.01,0,{distance:Infinity,depth:Infinity}),false);
 assert.equal(nearer(1,.1,{distance:1,depth:.5}),true);assert.equal(nearer(1,.5,{distance:1,depth:.1}),false);
 assert.equal(nearer(1,.1,{distance:1,depth:.1}),false);assert.equal(nearer(2,.1,{distance:1,depth:.5}),false);assert.equal(nearer(0,.9,{distance:1,depth:.5}),true);
});
test("tap selects, orbit, secondary pointer and cancellation do not",()=>{
 const handlers=new Map(),clicks=[];const canvas={addEventListener:(k,h)=>handlers.set(k,h),removeEventListener:(k,h)=>{assert.equal(handlers.get(k),h);handlers.delete(k);}};
 const off=pointGesture(canvas,(x,y)=>clicks.push([x,y]));const emit=(k,x,y,props={})=>handlers.get(k)({clientX:x,clientY:y,button:0,isPrimary:true,pointerId:1,...props});
 emit("pointerup",0,0);emit("pointerdown",0,0);emit("pointerup",4,0);
 emit("pointerdown",0,0);emit("pointermove",3,4);emit("pointermove",0,0);emit("pointerup",0,0);
 emit("pointerdown",0,0);emit("pointercancel",0,0);emit("pointerup",0,0);
 for(const p of [{button:2},{isPrimary:false}]){emit("pointerdown",0,0,p);emit("pointerup",0,0,p);}
 emit("pointerdown",1,1);emit("pointerup",2,2,{pointerId:2});
 emit("pointerdown",1,1);emit("pointerup",9,1);
 emit("pointerdown",40,50);emit("pointermove",41,51);emit("pointerup",42,50);assert.deepEqual(clicks,[[4,0],[42,50]]);off();assert.equal(handlers.size,0);
});

test("projection picks the front point, keeps source XYZ, and follows a moved camera", async()=>{
 const {pickPoint,cloudParts,markerPosition}=await import("./ui/point-cloud.mjs");
 // Translation-only matrices suffice to distinguish object, camera and projection transforms.
 class Matrix{
  constructor(x=0,y=0,z=0){Object.assign(this,{x,y,z});}
  clone(){return new Matrix(this.x,this.y,this.z);}
  multiply(m){this.x+=m.x;this.y+=m.y;this.z+=m.z;return this;}
 }
 class Vec{
  clone(){return new Vec();}
  fromArray([x,y,z]){Object.assign(this,{x,y,z});return this;}
  fromBufferAttribute(a,i){return this.fromArray([a.getX(i),a.getY(i),a.getZ(i)]);}
  toArray(){return [this.x,this.y,this.z];}
  applyMatrix4(m){this.x+=m.x;this.y+=m.y;this.z+=m.z;return this;}
 }
 const camera={position:new Vec(),projectionMatrix:new Matrix(.25,.5,0),matrixWorldInverse:new Matrix(-.5,0,0),updateMatrixWorld(){}};
 const part=(coords,colors)=>({isPoints:true,material:{color:ink},geometry:{attributes:{position:attr(coords),color:colors&&attr(colors)}},updateWorldMatrix(parents,children){assert.equal(parents,true);assert.equal(children,false);},matrixWorld:new Matrix(-2,-2,0)});
 const far=part([[2.25,1.5,.75],[5,1.5,0]],null),front=part([[2.25,1.5,-.5],[2.75,1.75,.125]],[[1,0,0],[0,1,0]]);
 const clouds=cloudParts({traverseVisible:visit=>[{},far,front].forEach(visit)}),rect={left:20,top:40,width:200,height:80};
 assert.deepEqual(clouds.map(c=>c.start),[0,2]);
 const hit=pickPoint(clouds,camera,rect,120,80);
 assert.equal(hit.number,3);assert.equal(hit.color,"#ff0000");assert.deepEqual(hit.xyz,[2.25,1.5,-.5]);
 const side=pickPoint(clouds,camera,rect,171,72);
 assert.equal(side.number,4);assert.deepEqual(markerPosition(side,camera,rect),[150,30]);
 assert.equal(pickPoint(clouds,camera,rect,176,71),null);assert.equal(pickPoint(clouds,camera,rect,174,74),null);
 camera.matrixWorldInverse=new Matrix(-.75,-.25,0);
 assert.deepEqual(markerPosition(side,camera,rect),[125,40]);
 camera.matrixWorldInverse=new Matrix(4,0,0);
 assert.equal(markerPosition(hit,camera,rect),null);
});
