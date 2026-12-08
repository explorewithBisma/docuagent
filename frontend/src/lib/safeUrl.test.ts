import { describe, expect, it } from 'vitest'
import { isWebUrl } from './safeUrl'

describe('isWebUrl', () => {
  it('accepts http and https', () => {
    expect(isWebUrl('https://example.com/a?b=1')).toBe(true)
    expect(isWebUrl('http://example.com')).toBe(true)
    expect(isWebUrl('HTTPS://EXAMPLE.COM')).toBe(true)
  })

  it('refuses every other scheme, however it is written', () => {
    for (const href of ['javascript:alert(1)', 'JaVaScRiPt:alert(1)', ' javascript:alert(1)', 'java\tscript:alert(1)', 'data:text/html,<b>x</b>', 'vbscript:x', 'mailto:a@b.c', 'file:///etc/passwd', 'ftp://example.com']) {
      expect(isWebUrl(href), href).toBe(false)
    }
  })

  it('refuses relative, empty and malformed targets', () => {
    for (const href of ['/documents/5', '#top', '//example.com', 'example.com', '', undefined, null]) expect(isWebUrl(href), String(href)).toBe(false)
  })
})
