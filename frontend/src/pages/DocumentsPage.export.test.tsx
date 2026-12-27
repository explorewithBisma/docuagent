import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fallbackExportName } from '../api/documents'
import { json, mockFetch, renderDocuments, summary } from '../test/utils'

const XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'

function file(name: string | null = 'docuagent-export-2030-01-02.xlsx'): Response {
  const headers: Record<string, string> = { 'Content-Type': XLSX }
  if (name) headers['Content-Disposition'] = `attachment; filename="${name}"`
  return new Response(new Blob(['PK-fake-workbook']), { status: 200, headers })
}

/** The list answers normally; the export answers with `onExport`. */
function backend(onExport: (url: URL) => Response | Promise<Response>) {
  return mockFetch((url) => (url.pathname === '/documents/export.xlsx' ? onExport(url) : json([summary({ id: 1, vendor_name: 'Acme', status: 'confirmed' })])))
}

const exportCalls = (fetchMock: ReturnType<typeof mockFetch>) =>
  fetchMock.mock.calls.map(([input]) => new URL(String(input))).filter((url) => url.pathname === '/documents/export.xlsx')

let downloads: { name: string; href: string }[]

beforeEach(() => {
  downloads = []
  URL.createObjectURL = vi.fn(() => 'blob:fake') // jsdom has neither
  URL.revokeObjectURL = vi.fn()
  // jsdom cannot download: record what the hidden link would have saved instead
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    downloads.push({ name: this.download, href: this.href })
  })
})

afterEach(() => vi.restoreAllMocks())

const button = () => screen.getByRole('button', { name: /export to excel|exporting/i })

describe('Export to Excel button', () => {
  it('is there, enabled, and sends nothing until it is pressed', async () => {
    const fetchMock = backend(() => file())
    renderDocuments()
    await screen.findByText('Acme')
    expect(button()).toBeEnabled()
    expect(exportCalls(fetchMock)).toHaveLength(0)
  })

  it('exports ALL (draft and confirmed) when no status filter is chosen, and saves the file under the name the backend gave', async () => {
    const user = userEvent.setup()
    const fetchMock = backend(() => file('docuagent-export-2030-01-02.xlsx'))
    renderDocuments()
    await screen.findByText('Acme')

    await user.click(button())

    expect(await screen.findByText(/Exported docuagent-export-2030-01-02\.xlsx/)).toBeInTheDocument()
    const calls = exportCalls(fetchMock)
    expect(calls).toHaveLength(1)
    expect(calls[0]?.searchParams.get('status')).toBe('all') // the API alone would default to confirmed
    expect(downloads).toEqual([{ name: 'docuagent-export-2030-01-02.xlsx', href: 'blob:fake' }])
    expect(button()).toHaveTextContent('Export to Excel')
    expect(button()).toBeEnabled()
  })

  it.each([
    ['/documents?status=draft', 'draft'],
    ['/documents?status=confirmed', 'confirmed'],
    ['/documents?status=nonsense', 'all'], // an unknown value in the URL is "no filter", so that is what the list shows and what is exported
  ])('exports what the list is filtered to (%s)', async (url, expected) => {
    const user = userEvent.setup()
    const fetchMock = backend(() => file())
    renderDocuments(url)
    await screen.findByText('Acme')
    await user.click(button())
    await waitFor(() => expect(exportCalls(fetchMock)).toHaveLength(1))
    expect(exportCalls(fetchMock)[0]?.searchParams.get('status')).toBe(expected)
  })

  it('follows the filter when it is changed', async () => {
    const user = userEvent.setup()
    const fetchMock = backend(() => file())
    renderDocuments()
    await screen.findByText('Acme')
    await user.selectOptions(screen.getByLabelText('Status'), 'confirmed')
    await user.click(button())
    await waitFor(() => expect(exportCalls(fetchMock)).toHaveLength(1))
    expect(exportCalls(fetchMock)[0]?.searchParams.get('status')).toBe('confirmed')
  })

  it('shows a busy state while the file is made, blocks a second click, then recovers', async () => {
    const user = userEvent.setup()
    let release: (r: Response) => void = () => {}
    const fetchMock = backend(() => new Promise<Response>((resolve) => (release = resolve)))
    renderDocuments()
    await screen.findByText('Acme')

    await user.click(button())
    expect(button()).toHaveTextContent('Exporting…')
    expect(button()).toBeDisabled()
    await user.click(button()) // ignored: still one request
    expect(exportCalls(fetchMock)).toHaveLength(1)
    expect(downloads).toHaveLength(0)

    release(file())
    await waitFor(() => expect(button()).toHaveTextContent('Export to Excel'))
    expect(button()).toBeEnabled()
    expect(downloads).toHaveLength(1)
  })

  it('shows the backend message in an alert when the export fails, saves nothing, and can be tried again', async () => {
    const user = userEvent.setup()
    let fail = true
    backend(() => (fail ? json({ detail: 'date_from is after date_to.' }, 422) : file()))
    renderDocuments()
    await screen.findByText('Acme')

    await user.click(button())
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Could not export to Excel.')
    expect(alert).toHaveTextContent('date_from is after date_to.')
    expect(downloads).toHaveLength(0)
    expect(button()).toBeEnabled()

    fail = false
    await user.click(button())
    await waitFor(() => expect(downloads).toHaveLength(1))
    expect(screen.queryByRole('alert')).not.toBeInTheDocument() // the old error is gone
  })

  it('says so when the backend cannot be reached', async () => {
    const user = userEvent.setup()
    mockFetch((url) => {
      if (url.pathname === '/documents/export.xlsx') throw new TypeError('Failed to fetch')
      return json([summary({ id: 1, vendor_name: 'Acme' })])
    })
    renderDocuments()
    await screen.findByText('Acme')
    await user.click(button())
    expect(await screen.findByRole('alert')).toHaveTextContent(/Could not reach the backend/)
    expect(downloads).toHaveLength(0)
  })

  it('uses a dated fallback name when the backend sends no file name', async () => {
    const user = userEvent.setup()
    backend(() => file(null))
    renderDocuments()
    await screen.findByText('Acme')
    await user.click(button())
    await waitFor(() => expect(downloads).toHaveLength(1))
    expect(downloads[0]?.name).toMatch(/^docuagent-export-\d{4}-\d{2}-\d{2}\.xlsx$/)
    expect(fallbackExportName(new Date(2026, 11, 7))).toBe('docuagent-export-2026-12-07.xlsx')
  })

  it('never takes a path from the header as the file name', async () => {
    const user = userEvent.setup()
    backend(() => file('..\\..\\evil.xlsx'))
    renderDocuments()
    await screen.findByText('Acme')
    await user.click(button())
    await waitFor(() => expect(downloads).toHaveLength(1))
    expect(downloads[0]?.name).toMatch(/^docuagent-export-\d{4}-\d{2}-\d{2}\.xlsx$/)
  })
})
