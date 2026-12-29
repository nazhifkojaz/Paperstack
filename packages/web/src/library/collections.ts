import type { CollectionInfo } from 'api-client'

/** The collections in the order to show them, each below the one it is in. */
export function asTree(
  collections: readonly CollectionInfo[],
): (CollectionInfo & { depth: number })[] {
  const known = new Set(collections.map(({ id }) => id))
  const inside = Map.groupBy(collections, ({ parent_id }) =>
    parent_id !== null && known.has(parent_id) ? parent_id : null,
  )
  const rows = (parent: string | null, depth: number): (CollectionInfo & { depth: number })[] =>
    (inside.get(parent) ?? []).flatMap((collection) => [
      { ...collection, depth },
      ...rows(collection.id, depth + 1),
    ])
  return rows(null, 0)
}

/** This collection and everything in it, at any depth. */
export function withInner(collections: readonly CollectionInfo[], id: string): string[] {
  const inner = collections.filter(({ parent_id }) => parent_id === id)
  return [id, ...inner.flatMap((collection) => withInner(collections, collection.id))]
}
