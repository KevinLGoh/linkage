const labelGap = 12;

/** Choose a regular cadence over the slider stops, using calendar years when they are consecutive. */
export function timelineLabelIndices(last: number, width: number, labelWidth: number, firstYear = 0): number[] {
  if (width <= 0 || labelWidth <= 0) return [];

  const spacing = labelWidth + labelGap;
  if (last === 0 || width < spacing) return [0];

  const minimum = Math.max(1, spacing * last / width);
  const decade = 10 ** Math.floor(Math.log10(minimum));
  const interval = ([1, 2, 5].find((step) => step * decade >= minimum) ?? 10) * decade;
  const offset = (interval - firstYear % interval) % interval;
  const labels = [];
  for (let i = offset; i <= last; i += interval) labels.push(i);

  // When a regular cadence leaves fewer than two labels, the ends show the extent of the ruler.
  return labels.length < 2 ? [0, last] : labels;
}
