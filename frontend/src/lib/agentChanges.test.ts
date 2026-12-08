import { describe, expect, it } from 'vitest'
import type { ChatMessage, FieldChange, ToolStep } from '../api/agent'
import { changesSinceLastRequest } from './agentChanges'

const update = (changes: FieldChange[], ok = true): ToolStep => ({ step: 1, tool: 'update_fields', args: {}, ok, summary: '', changes })
const request = (ok = true): ToolStep => ({ step: 2, tool: 'request_confirmation', args: {}, ok, summary: '' })
const turn = (index: number, ...trace: ToolStep[]): ChatMessage => ({ index, role: 'assistant', content: 'x', tool_trace: trace, limit_reached: false })
const change = (field: string, old: string | null, now: string | null): FieldChange => ({ field, old, new: now })

describe('changesSinceLastRequest', () => {
  it('is empty when the agent changed nothing', () => {
    expect(changesSinceLastRequest([])).toEqual([])
    expect(changesSinceLastRequest([turn(1, request())])).toEqual([])
  })

  it('lists the changes from the start when this is the first request', () => {
    const messages = [turn(1, update([change('invoice_number', null, 'INV-1')])), turn(3, request())]
    expect(changesSinceLastRequest(messages)).toEqual([change('invoice_number', null, 'INV-1')])
  })

  it('keeps only the changes made after the PREVIOUS request', () => {
    const messages = [
      turn(1, update([change('vendor_name', 'Acme', 'Acme Ltd')]), request()), // request 1: covered earlier
      turn(3, update([change('total', '100', '120')])),
      turn(5, request()), // request 2 (the pending one)
    ]
    expect(changesSinceLastRequest(messages)).toEqual([change('total', '100', '120')])
  })

  it('folds repeated edits of one field into first old -> last new, and drops a field changed back', () => {
    const messages = [
      turn(1, update([change('total', '100', '110')]), update([change('total', '110', '120'), change('tax', '5', '6')])),
      turn(3, update([change('tax', '6', '5')]), request()),
    ]
    expect(changesSinceLastRequest(messages)).toEqual([change('total', '100', '120')])
  })

  it('ignores a request that failed (it did not ask the user anything)', () => {
    const messages = [turn(1, update([change('total', '1', '2')]), request(false)), turn(3, request())]
    expect(changesSinceLastRequest(messages)).toEqual([change('total', '1', '2')])
  })

  it('copes with messages that have no trace', () => {
    const plain: ChatMessage = { index: 0, role: 'user', content: 'hi', limit_reached: false }
    expect(changesSinceLastRequest([plain, turn(1, update([change('currency', null, 'EUR')]))])).toEqual([change('currency', null, 'EUR')])
  })
})
