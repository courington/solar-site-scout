// One sequential hue for ranks, darkest for rank 1 (SPEC.md, Frontend Behavior: no red, amber or green).
// Shared by the candidate list and the map so a rank has the same color in both.

export const RANK_COLORS = [
  '#08306b',
  '#0b4285',
  '#13559c',
  '#2166ac',
  '#3a7bbd',
  '#5691c9',
  '#73a6d4',
  '#90badf',
  '#accde8',
  '#c6dbef',
] as const

/** The fill for a rank, 1-10; anything past 10 takes the lightest. */
export function rankColor(rank: number): string {
  const i = Math.min(Math.max(Math.round(rank), 1), RANK_COLORS.length) - 1
  return RANK_COLORS[i] ?? '#c6dbef'
}

/** Text that reads on a rank's fill: white on the dark half, near-black on the light half. */
export function rankTextColor(rank: number): string {
  return rank <= 6 ? '#ffffff' : '#0b1f33'
}

export const ACCENT = '#1f4e79'
export const HOVER_OUTLINE = '#0b1f33'
