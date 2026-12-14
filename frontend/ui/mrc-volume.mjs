// NIfTI-1 adapter for the WebGL reader. Source voxels stay in column/row/section order.
export function mrcVolume(bytes, geometry){
  const source=new DataView(bytes);
  if(source.byteLength<1024)throw Error("MRC 文件头不完整");
  const little=!(source.getUint8(212)===17&&source.getUint8(213)===17);
  const i32=at=>source.getInt32(at,little);
  const dims=[i32(0),i32(4),i32(8)],mode=i32(12),axes=[i32(64)-1,i32(68)-1,i32(72)-1];
  const types={0:[256,1],1:[4,2],2:[16,4],6:[512,2],12:[16,2]};
  if(!types[mode]||dims.some(x=>x<=0||x>32767)||[...axes].sort().join()!=="0,1,2")
    throw Error("此 MRC 体素类型或维度无法送入三维查看器");
  const [dtype,inSize]=types[mode],outSize=mode===12?4:inSize;
  const n=dims.reduce((a,b)=>a*b,1),offset=1024+i32(92);
  if(offset<1024||offset+n*inSize>bytes.byteLength)throw Error("MRC 体素数据不完整");
  const out=new ArrayBuffer(352+n*outSize),header=new DataView(out);
  header.setInt32(0,348,true);
  [3,...dims,1,1,1,1].forEach((x,i)=>header.setInt16(40+2*i,x,true));
  header.setInt16(70,dtype,true); header.setInt16(72,outSize*8,true);
  header.setFloat32(76,1,true);
  // The source transform uses angstroms. NIfTI unit code 3 denotes micrometres.
  const affine=geometry.affine;
  for(let j=0;j<3;j++)header.setFloat32(80+4*j,geometry.spacing?.[axes[j]]?geometry.spacing[axes[j]]*1e-4:1,true);
  header.setFloat32(108,352,true); header.setFloat32(112,1,true);
  if(affine){
    header.setUint8(123,3);
    header.setInt16(254,1,true);
    for(let i=0;i<3;i++)for(let j=0;j<4;j++)
      header.setFloat32(280+16*i+4*j,affine[i][j===3?3:axes[j]]*1e-4,true);
  }
  new Uint8Array(out,344,4).set([110,43,49,0]);
  const data=new Uint8Array(bytes,offset,n*inSize),dest=new Uint8Array(out,352);
  if(mode===12){
    for(let i=0;i<n;i++){
      const v=source.getUint16(offset+i*2,little),e=(v>>10)&31,m=v&1023;
      const value=e===31?(m?NaN:Infinity):e===0?m*2**-24:(1+m/1024)*2**(e-15);
      header.setFloat32(352+i*4,v&32768?-value:value,true);
    }
  }else if(little||inSize===1)dest.set(data);
  else for(let i=0;i<n;i++)for(let j=0;j<inSize;j++)dest[i*inSize+j]=data[(i+1)*inSize-1-j];
  return out;
}
