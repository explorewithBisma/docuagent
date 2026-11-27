import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { MAX_UPLOAD_BYTES } from '../lib/uploadCheck'
import { json, makeDoc, mockFetch, renderApp } from '../test/utils'

/** A File with a chosen size, without allocating that many bytes. */
function makeFile(name = 'invoice.pdf', type = 'application/pdf', size?: number): File {
  const file = new File(['%PDF-1.4 test'], name, { type })
  if (size !== undefined) Object.defineProperty(file, 'size', { value: size })
  return file
}

/** The file in an upload request's multipart body (fails the test if the request is not multipart). */
function fileOf(init: RequestInit | undefined): File {
  const body = init?.body
  if (!(body instanceof FormData)) throw new Error('the request body is not multipart form data')
  return body.get('file') as File
}

type UploadAnswer = (file: File) => Response | Promise<Response>
const created = (id = 7) => json({ document: makeDoc({ id, filename: 'invoice.pdf' }), file_duplicate: false, message: '' })

/** A fake backend: POST /documents/upload is answered by `answer`; reading a document or the list works too (for the page we navigate to). */
function backend(answer: UploadAnswer = () => created()) {
  return mockFetch((url, init) => {
    if (url.pathname === '/documents/upload' && init?.method === 'POST') return answer(fileOf(init))
    if (url.pathname === '/documents') return json([])
    const match = /^\/documents\/(\d+)$/.exec(url.pathname)
    if (match) return json(makeDoc({ id: Number(match[1]) }))
    return json({ detail: 'not found' }, 404)
  })
}
const posts = (fetchMock: ReturnType<typeof backend>) => fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST')
/** Lets any request that was (wrongly) started get as far as fetch, so "nothing was sent" is a real check and not a race. */
const settle = () => new Promise((resolve) => setTimeout(resolve, 40))

function open() {
  const app = renderApp('/upload')
  // applyAccept: false = a browser where the user chose "All files" in the picker, so a wrong file can reach our own check
  const user = userEvent.setup({ applyAccept: false })
  return { ...app, user }
}
const picker = () => screen.getByLabelText('Choose an invoice or receipt file')
const chooseFileButton = () => screen.getByRole('button', { name: 'Choose file' })
const uploadButton = () => screen.getByRole('button', { name: 'Upload' })
const chooseAnotherButton = () => screen.getByRole('button', { name: 'Choose another' })
const removeButton = () => screen.getByRole('button', { name: 'Remove' })
const selectedCard = () => screen.getByRole('group', { name: 'Selected file' })
const dropZone = () => screen.getByRole('group', { name: 'Upload area' })
const noUploadOffered = () => expect(screen.queryByRole('button', { name: /^Upload|Uploading/ })).not.toBeInTheDocument()

/** Choose a file and wait until the page shows it as selected (nothing has been sent yet). */
async function select(user: ReturnType<typeof userEvent.setup>, file = makeFile()) {
  await user.upload(picker(), file)
  await screen.findByRole('group', { name: 'Selected file' })
}

describe('Upload page', () => {
  it('starts with the drop area and a Choose file button, and no Upload button', () => {
    backend()
    open()
    expect(screen.getByRole('heading', { name: 'Upload' })).toBeInTheDocument()
    expect(within(dropZone()).getByText('Drag and drop an invoice or receipt here')).toBeInTheDocument()
    expect(chooseFileButton()).toBeEnabled()
    expect(screen.getByText('PDF, PNG or JPG · up to 10 MB · PDFs up to 5 pages')).toBeInTheDocument()
    expect(picker()).toHaveAttribute('accept', '.pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg')
    noUploadOffered()
    expect(screen.queryByRole('group', { name: 'Selected file' })).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('the Choose file button opens the file picker', async () => {
    backend()
    const { user } = open()
    const click = vi.spyOn(HTMLInputElement.prototype, 'click')
    await user.click(chooseFileButton())
    expect(click).toHaveBeenCalledTimes(1)
  })

  describe('choosing a valid file only selects it', () => {
    it('shows its name, size and type with Upload, Choose another and Remove, and sends nothing', async () => {
      const fetchMock = backend()
      const { user, router } = open()

      await select(user, makeFile('march.pdf', 'application/pdf', 250 * 1024))
      await settle()

      const card = selectedCard()
      expect(within(card).getByText('march.pdf')).toBeInTheDocument()
      expect(card).toHaveTextContent('250 KB')
      expect(card).toHaveTextContent('PDF document (application/pdf)')
      expect(uploadButton()).toBeEnabled()
      expect(chooseAnotherButton()).toBeEnabled()
      expect(removeButton()).toBeEnabled()
      expect(screen.queryByRole('button', { name: 'Choose file' })).not.toBeInTheDocument() // "Choose another" takes its place
      expect(screen.queryByRole('status')).not.toBeInTheDocument() // nothing is being read
      expect(fetchMock).not.toHaveBeenCalled() // not one request: the AI is not called until Upload is pressed
      expect(router.state.location.pathname).toBe('/upload')
    })

    it('a dropped file is selected the same way, and sends nothing', async () => {
      const fetchMock = backend()
      open()
      fireEvent.dragOver(dropZone(), { dataTransfer: { files: [] } })
      expect(screen.getByText('Drop the file to select it')).toBeInTheDocument()
      expect(dropZone()).toHaveClass('border-blue-500')
      fireEvent.dragLeave(dropZone())
      expect(screen.getByText('Drag and drop an invoice or receipt here')).toBeInTheDocument()

      fireEvent.drop(dropZone(), { dataTransfer: { files: [makeFile('dropped.png', 'image/png', 2048)] } })
      expect(await screen.findByRole('group', { name: 'Selected file' })).toHaveTextContent('dropped.png')
      expect(selectedCard()).toHaveTextContent('PNG image (image/png)')
      await settle()
      expect(fetchMock).not.toHaveBeenCalled()
    })

    it('a file of exactly 10 MB is allowed (and still not sent)', async () => {
      const fetchMock = backend()
      const { user } = open()
      await select(user, makeFile('limit.pdf', 'application/pdf', MAX_UPLOAD_BYTES))
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
      expect(uploadButton()).toBeEnabled()
      await settle()
      expect(fetchMock).not.toHaveBeenCalled()
    })

    it('Remove puts the page back to the start, and sends nothing', async () => {
      const fetchMock = backend()
      const { user } = open()
      await select(user)
      await user.click(removeButton())
      expect(screen.queryByRole('group', { name: 'Selected file' })).not.toBeInTheDocument()
      expect(chooseFileButton()).toBeEnabled()
      noUploadOffered()
      await select(user, makeFile('again.pdf')) // the same page works again
      expect(selectedCard()).toHaveTextContent('again.pdf')
      expect(fetchMock).not.toHaveBeenCalled()
    })

    it('Choose another opens the picker, and the new file replaces the old one', async () => {
      const fetchMock = backend()
      const { user } = open()
      await select(user, makeFile('first.pdf'))
      const click = vi.spyOn(HTMLInputElement.prototype, 'click')
      await user.click(chooseAnotherButton())
      expect(click).toHaveBeenCalledTimes(1)

      await user.upload(picker(), makeFile('second.pdf'))
      await waitFor(() => expect(selectedCard()).toHaveTextContent('second.pdf'))
      expect(selectedCard()).not.toHaveTextContent('first.pdf')

      await user.click(uploadButton())
      await waitFor(() => expect(posts(fetchMock)).toHaveLength(1))
      expect(fileOf(posts(fetchMock)[0]?.[1]).name).toBe('second.pdf') // only the file that is shown is sent
    })
  })

  describe('a file the browser refuses', () => {
    it('an unsupported type shows its message, with no card and no Upload button, and sends nothing', async () => {
      const fetchMock = backend()
      const { user } = open()
      await user.upload(picker(), makeFile('notes.txt', 'text/plain'))
      expect(await screen.findByRole('alert')).toHaveTextContent('"notes.txt" is not a PDF, PNG or JPG file. Only those three types are accepted.')
      expect(screen.queryByRole('group', { name: 'Selected file' })).not.toBeInTheDocument()
      noUploadOffered()
      expect(chooseFileButton()).toBeEnabled() // pick something else
      await settle()
      expect(fetchMock).not.toHaveBeenCalled()
    })

    it('a file over 10 MB shows its size and the limit', async () => {
      const fetchMock = backend()
      const { user } = open()
      await user.upload(picker(), makeFile('big.pdf', 'application/pdf', 11 * 1024 * 1024))
      expect(await screen.findByRole('alert')).toHaveTextContent('"big.pdf" is 11.0 MB, which is over the 10 MB limit.')
      noUploadOffered()
      expect(fetchMock).not.toHaveBeenCalled()
    })

    it('an empty file is refused', async () => {
      const fetchMock = backend()
      const { user } = open()
      await user.upload(picker(), makeFile('empty.pdf', 'application/pdf', 0))
      expect(await screen.findByRole('alert')).toHaveTextContent('"empty.pdf" is empty.')
      noUploadOffered()
      expect(fetchMock).not.toHaveBeenCalled()
    })

    it('several dropped files are refused: one at a time', () => {
      const fetchMock = backend()
      open()
      fireEvent.drop(dropZone(), { dataTransfer: { files: [makeFile('a.pdf'), makeFile('b.pdf')] } })
      expect(screen.getByRole('alert')).toHaveTextContent('Please choose one file at a time.')
      noUploadOffered()
      expect(fetchMock).not.toHaveBeenCalled()
    })

    it('a dropped file is checked the same way', () => {
      const fetchMock = backend()
      open()
      fireEvent.drop(dropZone(), { dataTransfer: { files: [makeFile('movie.mp4', 'video/mp4')] } })
      expect(screen.getByRole('alert')).toHaveTextContent('"movie.mp4" is not a PDF, PNG or JPG file')
      noUploadOffered()
      expect(fetchMock).not.toHaveBeenCalled()
    })

    it('a refused file replaces an earlier selection: the Upload button goes away', async () => {
      const fetchMock = backend()
      const { user } = open()
      await select(user, makeFile('good.pdf'))
      expect(uploadButton()).toBeEnabled()

      await user.click(chooseAnotherButton())
      await user.upload(picker(), makeFile('notes.txt', 'text/plain'))

      expect(await screen.findByRole('alert')).toHaveTextContent('"notes.txt" is not a PDF')
      expect(screen.queryByRole('group', { name: 'Selected file' })).not.toBeInTheDocument()
      noUploadOffered() // good.pdf is no longer waiting to be sent
      await settle()
      expect(fetchMock).not.toHaveBeenCalled()
    })

    it('the message goes away when a good file is chosen next', async () => {
      backend()
      const { user } = open()
      await user.upload(picker(), makeFile('notes.txt', 'text/plain'))
      expect(await screen.findByRole('alert')).toBeInTheDocument()
      await select(user, makeFile('good.pdf'))
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
      expect(uploadButton()).toBeEnabled()
    })
  })

  describe('pressing Upload', () => {
    it('sends the selected file once, as multipart form data to POST /documents/upload', async () => {
      const fetchMock = backend()
      const { user } = open()
      await select(user, makeFile('march.pdf'))
      expect(posts(fetchMock)).toHaveLength(0) // selected, not sent

      await user.click(uploadButton())

      await waitFor(() => expect(posts(fetchMock)).toHaveLength(1))
      const [url, init] = posts(fetchMock)[0]!
      expect(String(url)).toBe('http://localhost:8000/documents/upload')
      expect(init?.body).toBeInstanceOf(FormData)
      expect(fileOf(init).name).toBe('march.pdf')
      expect(init?.headers).toBeUndefined() // no JSON Content-Type: the browser adds the multipart boundary itself
    })

    it('shows the extracting state and blocks everything else while the AI works', async () => {
      const fetchMock = backend(() => new Promise<Response>(() => {})) // never answers
      const { user } = open()
      await select(user, makeFile('slow.pdf'))
      await user.click(uploadButton())

      expect(await screen.findByRole('status')).toHaveTextContent('Reading slow.pdf…')
      expect(screen.getByRole('status')).toHaveTextContent('extracting the data')
      expect(screen.getByRole('button', { name: 'Uploading…' })).toBeDisabled()
      expect(chooseAnotherButton()).toBeDisabled()
      expect(removeButton()).toBeDisabled()
      expect(picker()).toBeDisabled()

      fireEvent.drop(dropZone(), { dataTransfer: { files: [makeFile('second.pdf')] } }) // a drop is ignored while busy
      expect(selectedCard()).toHaveTextContent('slow.pdf')
      expect(posts(fetchMock)).toHaveLength(1)
    })

    it('on success opens the new document, which is already there, and marks the Documents list out of date', async () => {
      backend(() => created(7))
      const { user, router, queryClient } = open()
      queryClient.setQueryData(['documents', 'all'], [])
      await select(user)

      await user.click(uploadButton())

      await waitFor(() => expect(router.state.location.pathname).toBe('/documents/7'))
      expect(await screen.findByRole('heading', { name: /Document #7/ })).toBeInTheDocument()
      expect(queryClient.getQueryState(['documents', 'all'])?.isInvalidated).toBe(true)
      expect(queryClient.getQueryData(['document', 7])).toMatchObject({ id: 7 }) // the review page did not have to wait for a second request
    })
  })

  describe('the same file uploaded before', () => {
    const duplicate = () =>
      json({ document: makeDoc({ id: 3, status: 'confirmed', filename: 'old-name.pdf' }), file_duplicate: true, message: 'This exact file was already uploaded (document #3). Showing that record.' })

    it('says so and links to the existing document, without navigating by itself', async () => {
      backend(duplicate)
      const { user, router, queryClient } = open()
      queryClient.setQueryData(['documents', 'all'], [])
      await select(user, makeFile('copy.pdf'))

      await user.click(uploadButton())

      const notice = await screen.findByRole('status')
      expect(notice).toHaveTextContent('This file was already uploaded.')
      expect(notice).toHaveTextContent('document #3')
      expect(notice).toHaveTextContent('Confirmed')
      expect(notice).toHaveTextContent('old-name.pdf')
      expect(notice).toHaveTextContent('Nothing new was read.')
      expect(within(notice).getByRole('link', { name: 'Open document #3' })).toHaveAttribute('href', '/documents/3')
      expect(router.state.location.pathname).toBe('/upload')
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
      expect(screen.queryByRole('group', { name: 'Selected file' })).not.toBeInTheDocument() // this file is dealt with
      noUploadOffered()
      expect(chooseFileButton()).toBeEnabled() // another file can be chosen
    })

    it('the link opens that document', async () => {
      backend(duplicate)
      const { user, router } = open()
      await select(user)
      await user.click(uploadButton())
      await user.click(await screen.findByRole('link', { name: 'Open document #3' }))
      await waitFor(() => expect(router.state.location.pathname).toBe('/documents/3'))
      expect(await screen.findByRole('heading', { name: /Document #3/ })).toBeInTheDocument()
    })

    it('the notice goes away when another file is chosen', async () => {
      const fetchMock = backend((file) => (file.name === 'copy.pdf' ? duplicate() : created(9)))
      const { user, router } = open()
      await select(user, makeFile('copy.pdf'))
      await user.click(uploadButton())
      await screen.findByText('This file was already uploaded.')

      await select(user, makeFile('new.pdf'))
      expect(screen.queryByText('This file was already uploaded.')).not.toBeInTheDocument()
      expect(posts(fetchMock)).toHaveLength(1) // choosing the new file sent nothing
      await user.click(uploadButton())
      await waitFor(() => expect(router.state.location.pathname).toBe('/documents/9'))
    })
  })

  describe('when the backend refuses', () => {
    const REFUSED: [string, number, unknown, string, string, boolean][] = [
      // [case, status, backend body, heading, text from the backend, a Try again button?]
      ['empty file', 400, { detail: 'The file is empty.' }, 'The file could not be used.', 'The file is empty.', false],
      ['over the size limit', 413, { detail: 'The file is larger than 10 MB.' }, 'The file is too large.', 'The file is larger than 10 MB.', false],
      ['not really a PDF/PNG/JPG (magic bytes)', 415, { detail: 'Only PDF, PNG and JPG files are accepted (the file content is not one of them).' }, 'This file type is not supported.', 'the file content is not one of them', false],
      ['too many pages', 422, { detail: 'The PDF has 7 pages; the limit is 5.' }, 'This document cannot be read.', 'The PDF has 7 pages; the limit is 5.', false],
      ['damaged or protected PDF', 422, { detail: 'The PDF could not be opened (it may be damaged).' }, 'This document cannot be read.', 'it may be damaged', false],
      ['too long for the free tier', 422, { detail: { message: 'Document too long for the free tier, try fewer pages.', errors: [] } }, 'This document cannot be read.', 'Document too long for the free tier, try fewer pages.', false],
      [
        'every AI provider failed',
        503,
        { detail: { message: 'Could not read the document: groq, gemini both failed or are busy. Please try again in a minute.', errors: ['groq: rate limited', 'gemini: no answer in time'] } },
        'The AI could not read the document right now.',
        'groq, gemini both failed or are busy',
        true,
      ],
      ['the AI answered with unusable data', 502, { detail: { message: 'Could not read the document: groq failed or is busy. Please try again in a minute.', errors: ['groq: the answer was not valid JSON'] } }, 'The AI could not read the document right now.', 'groq failed or is busy', true],
    ]

    it.each(REFUSED)('%s (HTTP %i)', async (_case, status, body, heading, text, canRetry) => {
      backend(() => json(body, status))
      const { user, router, queryClient } = open()
      queryClient.setQueryData(['documents', 'all'], [])
      await select(user, makeFile('refused.pdf'))

      await user.click(uploadButton())

      const alert = await screen.findByRole('alert')
      expect(alert).toHaveTextContent(heading)
      expect(alert).toHaveTextContent(text)
      expect(within(alert).queryByRole('button', { name: 'Try again' }) !== null).toBe(canRetry) // retrying only helps when the service failed, not the file
      expect(router.state.location.pathname).toBe('/upload') // stays here
      expect(queryClient.getQueryState(['documents', 'all'])?.isInvalidated).toBe(false) // nothing was created, so the list is untouched
      expect(selectedCard()).toHaveTextContent('refused.pdf') // the file that failed is still shown ...
      noUploadOffered() // ... with Try again (or another file) as the way forward
      expect(chooseAnotherButton()).toBeEnabled()
      expect(removeButton()).toBeEnabled()
    })

    it('lists the provider errors the backend sent', async () => {
      backend(() => json({ detail: { message: 'Could not read the document: groq, gemini both failed or are busy.', errors: ['groq: rate limited', 'gemini: no answer in time'] } }, 503))
      const { user } = open()
      await select(user)
      await user.click(uploadButton())
      const alert = await screen.findByRole('alert')
      expect(alert).toHaveTextContent('- groq: rate limited')
      expect(alert).toHaveTextContent('- gemini: no answer in time')
    })

    it('says plainly when the backend cannot be reached, with the command to start it', async () => {
      mockFetch(() => {
        throw new TypeError('Failed to fetch')
      })
      const { user } = open()
      await select(user)
      await user.click(uploadButton())
      const alert = await screen.findByRole('alert')
      expect(alert).toHaveTextContent('Could not reach the backend at http://localhost:8000')
      expect(alert).toHaveTextContent('uvicorn backend.main:app --reload --timeout-graceful-shutdown 2')
      expect(alert).toHaveTextContent('CORS_ORIGINS')
      expect(within(alert).getByRole('button', { name: 'Try again' })).toBeInTheDocument()
    })

    it('Try again sends the same file again, without choosing it again', async () => {
      let attempt = 0
      const fetchMock = backend(() => (++attempt === 1 ? json({ detail: { message: 'Could not read the document: groq failed or is busy.', errors: [] } }, 503) : created(7)))
      const { user, router } = open()
      await select(user, makeFile('retry-me.pdf'))
      await user.click(uploadButton())
      await user.click(await screen.findByRole('button', { name: 'Try again' }))

      await waitFor(() => expect(router.state.location.pathname).toBe('/documents/7'))
      expect(posts(fetchMock).map(([, init]) => fileOf(init).name)).toEqual(['retry-me.pdf', 'retry-me.pdf'])
    })

    it('the error goes away while Try again runs', async () => {
      let attempt = 0
      backend(() => (++attempt === 1 ? json({ detail: 'The AI is busy.' }, 503) : new Promise<Response>(() => {})))
      const { user } = open()
      await select(user)
      await user.click(uploadButton())
      await user.click(await screen.findByRole('button', { name: 'Try again' }))
      expect(await screen.findByRole('status')).toHaveTextContent('Reading invoice.pdf…')
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    })

    it('Remove clears the error and starts over', async () => {
      backend(() => json({ detail: 'The file is larger than 10 MB.' }, 413))
      const { user } = open()
      await select(user)
      await user.click(uploadButton())
      await screen.findByRole('alert')

      await user.click(removeButton())

      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
      expect(screen.queryByRole('group', { name: 'Selected file' })).not.toBeInTheDocument()
      expect(chooseFileButton()).toBeEnabled()
    })

    it('choosing another file clears the old error and offers Upload for the new one', async () => {
      let attempt = 0
      const fetchMock = backend(() => (++attempt === 1 ? json({ detail: 'The file is larger than 10 MB.' }, 413) : new Promise<Response>(() => {})))
      const { user } = open()
      await select(user, makeFile('first.pdf'))
      await user.click(uploadButton())
      await screen.findByRole('alert')

      await user.click(chooseAnotherButton())
      await user.upload(picker(), makeFile('second.pdf'))

      await waitFor(() => expect(selectedCard()).toHaveTextContent('second.pdf'))
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
      expect(uploadButton()).toBeEnabled()
      expect(posts(fetchMock)).toHaveLength(1) // choosing it sent nothing

      await user.click(uploadButton())
      expect(await screen.findByRole('status')).toHaveTextContent('Reading second.pdf…')
      expect(fileOf(posts(fetchMock)[1]?.[1]).name).toBe('second.pdf')
    })
  })
})
