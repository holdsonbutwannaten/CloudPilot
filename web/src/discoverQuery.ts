import type { LocationQuery } from 'vue-router'

function firstQueryValue(value: LocationQuery[string]): string {
  if (Array.isArray(value)) return String(value[0] ?? '')
  return value == null ? '' : String(value)
}

export function getDiscoverSectionKey(query: LocationQuery): string {
  return firstQueryValue(query.sec).trim()
}

export function getDiscoverSectionTitle(query: LocationQuery): string {
  return firstQueryValue(query.title).trim()
}

export function getDiscoverSearchKw(query: LocationQuery): string {
  const kw = firstQueryValue(query.kw).trim()
  if (kw) return kw
  // When `sec` is present, `title` is the expanded section heading rather than a search keyword.
  if (getDiscoverSectionKey(query)) return ''
  return firstQueryValue(query.title).trim()
}
