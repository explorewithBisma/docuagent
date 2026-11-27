/** The browser-side check of a chosen file, before anything is sent. It only saves a round trip: the BACKEND is the real check
 *  (it reads the file's first bytes, counts PDF pages against the 5-page limit, and so on), and its messages are shown too. */

export const MAX_UPLOAD_MB = 10 // the backend's MAX_UPLOAD_MB default
export const MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
export const MAX_PDF_PAGES = 5 // enforced by the backend only: counting pages here would mean reading the PDF in the browser

/** The file kinds the app accepts: one place for the extensions, the MIME type and the name shown to the user. */
const KINDS = [
  { label: 'PDF document', extensions: ['pdf'], mime: 'application/pdf' },
  { label: 'PNG image', extensions: ['png'], mime: 'image/png' },
  { label: 'JPEG image', extensions: ['jpg', 'jpeg'], mime: 'image/jpeg' },
]
const EXTENSIONS = KINDS.flatMap((kind) => kind.extensions)
const MIME_TYPES = KINDS.map((kind) => kind.mime)

/** For the file picker's `accept` attribute. */
export const ACCEPT = [...EXTENSIONS.map((extension) => `.${extension}`), ...MIME_TYPES].join(',')

export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} bytes`
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

function extensionOf(name: string): string {
  const dot = name.lastIndexOf('.')
  return dot === -1 ? '' : name.slice(dot + 1).toLowerCase()
}

/** What kind of file this is, for the selected-file card: "PDF document (application/pdf)". The MIME type is shown only when it agrees with the kind. */
export function describeType(file: Pick<File, 'name' | 'type'>): string {
  const kind = KINDS.find((k) => k.mime === file.type) ?? KINDS.find((k) => k.extensions.includes(extensionOf(file.name)))
  if (!kind) return file.type || 'Unknown type'
  return file.type === kind.mime ? `${kind.label} (${kind.mime})` : kind.label
}

/** Why this file must not be uploaded, in words for the user, or null when it may be.
 *  The type passes on EITHER the extension or the browser's MIME type (some systems report no MIME type, or a wrong one, for a real PDF). */
export function checkFile(file: Pick<File, 'name' | 'type' | 'size'>): string | null {
  if (!EXTENSIONS.includes(extensionOf(file.name)) && !MIME_TYPES.includes(file.type)) {
    return `"${file.name}" is not a PDF, PNG or JPG file. Only those three types are accepted.`
  }
  if (file.size === 0) return `"${file.name}" is empty.`
  if (file.size > MAX_UPLOAD_BYTES) return `"${file.name}" is ${formatSize(file.size)}, which is over the ${MAX_UPLOAD_MB} MB limit.`
  return null
}
