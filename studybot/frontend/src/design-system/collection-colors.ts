/** The fixed, accessible palette a collection's color is chosen from (design principle: never let
 * a student pick an arbitrary color that might not read well as text-on-tint or fail contrast —
 * offer a curated set instead). Values live in tokens.css as --collection-*; this just names them
 * for a color picker and maps a name to its Tailwind class. */
export const COLLECTION_COLORS = [
  "indigo",
  "violet",
  "pink",
  "rose",
  "orange",
  "amber",
  "emerald",
  "teal",
  "sky",
  "slate",
] as const

export type CollectionColor = (typeof COLLECTION_COLORS)[number]

export const DEFAULT_COLLECTION_COLOR: CollectionColor = "indigo"

export function collectionColorVar(color: CollectionColor): string {
  return `var(--collection-${color})`
}

export function isCollectionColor(value: string): value is CollectionColor {
  return (COLLECTION_COLORS as readonly string[]).includes(value)
}
