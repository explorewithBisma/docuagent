import { screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { json, makeDoc, mockFetch, renderApp } from '../test/utils'

/** Answers just enough for the pages these tests open. */
function backend() {
  return mockFetch((url) => {
    if (url.pathname === '/health') return json({ status: 'ok' })
    if (url.pathname === '/documents') return json([])
    const match = /^\/documents\/(\d+)$/.exec(url.pathname)
    return match ? json(makeDoc({ id: Number(match[1]) })) : json({ detail: 'not found' }, 404)
  })
}
const nav = () => screen.getByRole('navigation', { name: 'Main' })
const link = (name: string) => within(nav()).getByRole('link', { name })

// jsdom does no layout, so these tests cannot measure widths. They keep what the narrow-screen fix relies on (checked in real Chrome at 375px:
// all four links on screen, no page wider than the screen) and the desktop behaviour that must not change.
describe('Layout', () => {
  it('has all four links, each going to its page', () => {
    backend()
    renderApp('/')
    expect(['Home', 'Documents', 'Upload', 'Agent'].map((name) => link(name).getAttribute('href'))).toEqual(['/', '/documents', '/upload', '/agent'])
  })

  it('lets the header wrap, so the links drop under the logo on a narrow screen instead of running off the edge', () => {
    backend()
    renderApp('/')
    expect(nav()).toHaveClass('flex-wrap')
    expect(within(nav()).getByRole('list')).toHaveClass('flex-wrap') // and the links wrap among themselves on an even narrower screen
  })

  it('lets a long word with no spaces wrap instead of stretching the page', () => {
    backend()
    renderApp('/')
    expect(screen.getByRole('main')).toHaveClass('break-words')
  })

  describe('the active link keeps its highlight', () => {
    const highlighted = () => ['Home', 'Documents', 'Upload', 'Agent'].filter((name) => link(name).className.includes('bg-slate-900'))

    it('on the home page only Home is highlighted', async () => {
      backend()
      renderApp('/')
      await screen.findByRole('heading', { name: 'DocuAgent' })
      expect(highlighted()).toEqual(['Home'])
      expect(link('Home')).toHaveAttribute('aria-current', 'page')
    })

    it('on the documents list Documents is highlighted', async () => {
      backend()
      renderApp('/documents')
      await screen.findByRole('heading', { name: 'Documents' })
      expect(highlighted()).toEqual(['Documents'])
      expect(link('Documents')).toHaveAttribute('aria-current', 'page')
    })

    it('on a document page Documents stays highlighted, and Home does not', async () => {
      backend()
      renderApp('/documents/5')
      await screen.findByRole('heading', { name: /Document #5/ })
      expect(highlighted()).toEqual(['Documents'])
    })

    it.each([
      ['/upload', 'Upload'],
      ['/agent', 'Agent'],
    ])('on %s, %s is highlighted', async (path, name) => {
      backend()
      renderApp(path)
      await screen.findByRole('heading', { name })
      expect(highlighted()).toEqual([name])
    })
  })
})
