/** Hands a downloaded file to the browser's "save" flow: a temporary object URL and a click on a hidden link. Nothing is sent anywhere. */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.hidden = true
  document.body.appendChild(link)
  link.click()
  link.remove()
  // not revoked at once: some browsers start the download after the click handler returns
  setTimeout(() => URL.revokeObjectURL(url), 10_000)
}
