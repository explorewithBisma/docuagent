/** Only a real http(s) address may become a link: no javascript:, data:, vbscript:, mailto:, relative or malformed targets. */
export function isWebUrl(href: string | undefined | null): href is string {
  if (!href) return false
  try {
    const { protocol } = new URL(href) // the URL parser ignores case, tabs and newlines inside the scheme, so "JaVa\tScript:" is read as javascript:
    return protocol === 'http:' || protocol === 'https:'
  } catch {
    return false
  }
}
