function rgbValue(part, index) {
  return part.ink.fromBufferAttribute(part.color, index).getHex();
}

function cssColor(value) {
  return "#" + value.toString(16).padStart(6, "0");
}

export function pointColor(part, index) {
  return part.color ? cssColor(rgbValue(part, index)) : null;
}

export function pointPalette(clouds) {
  const unique = new Set();
  for (const part of clouds) {
    if (!part.color) continue;
    for (let index = 0; index < part.color.count; index++) {
      unique.add(rgbValue(part, index));
      if (unique.size > 8) return null;
    }
  }
  return [...unique].map(cssColor);
}

export function cloudParts(root) {
  let start = 0;
  const clouds = [];
  root.traverseVisible(object => {
    if (!object.isPoints) return;
    const {position, color} = object.geometry.attributes;
    clouds.push({object, position, color, start, ink:object.material.color.clone()});
    start += position.count;
  });
  return clouds;
}

export function inView(point) {
  return Math.max(Math.abs(point.x), Math.abs(point.y), Math.abs(point.z)) <= 1;
}

export function nearer(distance, depth, best) {
  if (distance > 25) return false;
  const order = distance - best.distance || depth - best.depth;
  return order < 0;
}

function projection(object, camera) {
  object.updateWorldMatrix(true, false);
  return camera.projectionMatrix.clone().multiply(camera.matrixWorldInverse).multiply(object.matrixWorld);
}

function screenPoint(point, rect) {
  return [(1 + point.x) * rect.width / 2, (1 - point.y) * rect.height / 2];
}

function scanPart(part, camera, target, rect, best) {
  const matrix = projection(part.object, camera);
  const p = camera.position.clone();
  for (let index = 0; index < part.position.count; index++) {
    p.fromBufferAttribute(part.position, index).applyMatrix4(matrix);
    if (!inView(p)) continue;
    const dx = (1 + p.x) * rect.width / 2 - target[0];
    const dy = (1 - p.y) * rect.height / 2 - target[1];
    const distance = dx * dx + dy * dy;
    if (nearer(distance, p.z, best)) Object.assign(best, {part, index, distance, depth:p.z});
  }
}

export function pickPoint(clouds, camera, rect, clientX, clientY) {
  const best = {distance:Infinity, depth:Infinity};
  const target = [clientX - rect.left, clientY - rect.top];
  camera.updateMatrixWorld();
  for (const part of clouds) scanPart(part, camera, target, rect, best);
  if (!best.part) return null;
  const {part, index} = best;
  const xyz = camera.position.clone().fromBufferAttribute(part.position, index).toArray();
  return {part, index, number:part.start + index + 1, xyz, color:pointColor(part, index)};
}

export function markerPosition(selection, camera, rect) {
  camera.updateMatrixWorld();
  const p = camera.position.clone().fromArray(selection.xyz).applyMatrix4(projection(selection.part.object, camera));
  return inView(p) ? screenPoint(p, rect) : null;
}

export function pointGesture(canvas, pick) {
  let start = null;
  function down(e) { start = e.isPrimary && e.button === 0 ? e : null; }
  function move(e) {
    if (start && Math.hypot(e.clientX - start.clientX, e.clientY - start.clientY) > 4) start = null;
  }
  function up(e) {
    move(e);
    if (start && e.pointerId === start.pointerId) pick(e.clientX, e.clientY);
    start = null;
  }
  const handlers = {pointerdown:down, pointermove:move, pointerup:up, pointercancel:() => {start = null;}};
  for (const [type, handler] of Object.entries(handlers)) canvas.addEventListener(type, handler);
  return () => { for (const [type, handler] of Object.entries(handlers)) canvas.removeEventListener(type, handler); };
}
