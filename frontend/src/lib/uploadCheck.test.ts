import { describe, expect, it } from 'vitest'
import { ACCEPT, MAX_UPLOAD_BYTES, checkFile, describeType, formatSize } from './uploadCheck'

const file = (name: string, type: string, size = 1000) => ({ name, type, size })

describe('checkFile', () => {
  it('accepts a PDF, PNG and JPG by extension and by MIME type', () => {
    expect(checkFile(file('invoice.pdf', 'application/pdf'))).toBeNull()
    expect(checkFile(file('scan.png', 'image/png'))).toBeNull()
    expect(checkFile(file('photo.jpg', 'image/jpeg'))).toBeNull()
    expect(checkFile(file('photo.jpeg', 'image/jpeg'))).toBeNull()
  })

  it('does not care about the case of the extension', () => {
    expect(checkFile(file('INVOICE.PDF', ''))).toBeNull()
    expect(checkFile(file('Photo.JPG', ''))).toBeNull()
  })

  it('accepts on the extension alone or the MIME type alone (systems often report none, or a wrong one, for a real PDF)', () => {
    expect(checkFile(file('invoice.pdf', ''))).toBeNull()
    expect(checkFile(file('invoice.pdf', 'application/octet-stream'))).toBeNull()
    expect(checkFile(file('scan', 'image/png'))).toBeNull()
  })

  it('refuses other types and names the file', () => {
    for (const [name, type] of [['notes.txt', 'text/plain'], ['sheet.xlsx', ''], ['photo.gif', 'image/gif'], ['archive.zip', 'application/zip'], ['noextension', ''], ['invoice.pdf.exe', 'application/x-msdownload']]) {
      expect(checkFile(file(name!, type!))).toBe(`"${name}" is not a PDF, PNG or JPG file. Only those three types are accepted.`)
    }
  })

  it('refuses an empty file', () => {
    expect(checkFile(file('invoice.pdf', 'application/pdf', 0))).toBe('"invoice.pdf" is empty.')
  })

  it('allows exactly 10 MB and refuses one byte more', () => {
    expect(checkFile(file('big.pdf', 'application/pdf', MAX_UPLOAD_BYTES))).toBeNull()
    expect(checkFile(file('big.pdf', 'application/pdf', MAX_UPLOAD_BYTES + 1))).toContain('over the 10 MB limit')
  })

  it('says how big the file is', () => {
    expect(checkFile(file('big.pdf', 'application/pdf', 25.4 * 1024 * 1024))).toBe('"big.pdf" is 25.4 MB, which is over the 10 MB limit.')
  })

  it('checks the type before the size', () => {
    expect(checkFile(file('huge.txt', 'text/plain', MAX_UPLOAD_BYTES * 3))).toContain('not a PDF, PNG or JPG')
  })
})

describe('describeType', () => {
  it('names the kind of file, with the MIME type when it agrees', () => {
    expect(describeType(file('invoice.pdf', 'application/pdf'))).toBe('PDF document (application/pdf)')
    expect(describeType(file('scan.png', 'image/png'))).toBe('PNG image (image/png)')
    expect(describeType(file('photo.jpeg', 'image/jpeg'))).toBe('JPEG image (image/jpeg)')
  })
  it('falls back to the extension when the browser reports no MIME type, or a different one', () => {
    expect(describeType(file('invoice.pdf', ''))).toBe('PDF document')
    expect(describeType(file('PHOTO.JPG', ''))).toBe('JPEG image')
    expect(describeType(file('invoice.pdf', 'application/octet-stream'))).toBe('PDF document')
  })
  it('uses the MIME type when the name has no extension', () => {
    expect(describeType(file('scan', 'image/png'))).toBe('PNG image (image/png)')
  })
})

describe('formatSize', () => {
  it('uses bytes, KB and MB', () => {
    expect(formatSize(512)).toBe('512 bytes')
    expect(formatSize(2048)).toBe('2 KB')
    expect(formatSize(1.5 * 1024 * 1024)).toBe('1.5 MB')
  })
})

describe('ACCEPT', () => {
  it('lists the extensions and MIME types for the file picker', () => {
    expect(ACCEPT.split(',')).toEqual(['.pdf', '.png', '.jpg', '.jpeg', 'application/pdf', 'image/png', 'image/jpeg'])
  })
})
