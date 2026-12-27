/** Reading the document list: GET /documents?status=.... */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { DocumentPatch } from '../lib/documentForm'
import { saveBlob } from '../lib/saveBlob'
import { apiDownload, apiGet, apiPatch, apiPost } from './client'
import type { components } from './schema'

export type DocumentSummary = components['schemas']['DocumentSummary']
export type DocumentStatus = components['schemas']['DocumentStatus']
export type DocumentDetail = components['schemas']['DocumentOut']
export type Issue = components['schemas']['Issue']
export type DuplicateMatch = components['schemas']['DuplicateMatch']
export type UploadResult = components['schemas']['UploadResponse']

export type ExportStatus = components['schemas']['ExportStatus']

export const DOCUMENT_STATUSES: readonly DocumentStatus[] = ['draft', 'confirmed']

/** A value from the URL (?status=...) as a status, or undefined for "all" and for anything unknown. */
export function parseStatus(value: string | null): DocumentStatus | undefined {
  return DOCUMENT_STATUSES.find((status) => status === value)
}

/** One document: GET /documents/{id}. Pass undefined (e.g. a bad id in the URL) to not ask at all. */
export const documentKey = (id: number) => ['document', id] as const

export function useDocument(id: number | undefined) {
  return useQuery({
    queryKey: documentKey(id ?? -1),
    queryFn: ({ signal }) => apiGet('/documents/{document_id}', { params: { document_id: id as number }, signal }),
    enabled: id !== undefined,
  })
}

/** After a save or a confirm: keep the fresh document and mark every Documents-list query out of date, so the list is fresh next time it is shown. */
function useRefreshAfterChange(id: number) {
  const queryClient = useQueryClient()
  return {
    onChanged: (doc: DocumentDetail) => {
      queryClient.setQueryData(documentKey(id), doc)
      void queryClient.invalidateQueries({ queryKey: ['documents'] })
    },
    // a refused request can still have changed the document on the server (it re-checks everything), so read it again
    onRefused: () => void queryClient.invalidateQueries({ queryKey: documentKey(id) }),
  }
}

/** PATCH /documents/{id}: send the changed fields; the answer is the document with its re-validated issues. */
export function useSaveDocument(id: number) {
  const { onChanged, onRefused } = useRefreshAfterChange(id)
  return useMutation({
    mutationFn: (patch: DocumentPatch) => apiPatch('/documents/{document_id}', { params: { document_id: id }, body: patch }),
    onSuccess: onChanged,
    onError: onRefused,
  })
}

export interface ConfirmChoices {
  /** true only when the user ticked "I checked the original document" (instruction-like text) */
  acknowledged: boolean
  /** true only when the user ticked "Save anyway" for the errors; it never covers an exact duplicate or the acknowledgement (the backend enforces both) */
  saveAnyway: boolean
}

/** POST /documents/{id}/confirm, with exactly what the user ticked. */
export function useConfirmDocument(id: number) {
  const { onChanged, onRefused } = useRefreshAfterChange(id)
  return useMutation({
    mutationFn: ({ acknowledged, saveAnyway }: ConfirmChoices) =>
      apiPost('/documents/{document_id}/confirm', {
        params: { document_id: id },
        body: { override_issues: saveAnyway, acknowledge_instruction_warning: acknowledged },
      }),
    onSuccess: onChanged,
    onError: onRefused,
  })
}

/** POST /documents/upload (multipart). The AI reads the file during this call, so it can take several seconds.
 *  `file_duplicate` is true when the backend recognised the same file (SHA-256) and returned the EXISTING record without reading it again. */
export function useUploadDocument() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (file: File) => {
      const body = new FormData()
      body.append('file', file)
      return apiPost('/documents/upload', { body })
    },
    onSuccess: ({ document }) => {
      queryClient.setQueryData(documentKey(document.id), document) // the review page can show it at once
      void queryClient.invalidateQueries({ queryKey: ['documents'] }) // and the list will include it
    },
  })
}

/** The export's status for the list's current filter: no filter means ALL (the API itself defaults to confirmed only, so the page must say so). */
export const exportStatusFor = (status: DocumentStatus | undefined): ExportStatus => status ?? 'all'

/** The name used when the backend does not suggest one (e.g. a proxy removed the header): same pattern, the user's local date. */
export function fallbackExportName(now = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, '0')
  return `docuagent-export-${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}.xlsx`
}

/** GET /documents/export.xlsx for the given status, then the browser's save dialog. Read-only on the server; no AI. */
export function useExportDocuments() {
  return useMutation({
    mutationFn: async (status: ExportStatus) => {
      const { blob, filename } = await apiDownload('/documents/export.xlsx', { query: { status } })
      const name = filename ?? fallbackExportName()
      saveBlob(blob, name)
      return name
    },
  })
}

export function useDocuments(status: DocumentStatus | undefined) {
  return useQuery({
    queryKey: ['documents', status ?? 'all'],
    queryFn: ({ signal }) => apiGet('/documents', { query: status ? { status } : {}, signal }),
  })
}
