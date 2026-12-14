// The original plane viewer squeezes singleton axes and omits its RGB channel axis.
export function sourceIndex(shape, planeIndex) {
  const coordinates = planeIndex.values();
  const index = [];
  for (const length of shape) {
    const value = length === 1 ? 0 : coordinates.next().value;
    if (value !== undefined) index.push(value);
  }
  return index;
}
