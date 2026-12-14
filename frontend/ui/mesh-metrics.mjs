export function meshSummary(root, size) {
  let vertices = 0;
  root.traverse(node => {
    if (node.isMesh) vertices += node.geometry.getAttribute("position").count;
  });
  const extent = size.map(length => Number(length.toPrecision(7))).join(" × ");
  return "渲染顶点 " + vertices.toLocaleString() + " · XYZ 跨度 " + extent;
}
