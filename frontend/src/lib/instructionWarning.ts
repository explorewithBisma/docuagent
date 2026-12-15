import type { Issue } from '../api/documents'

/** The backend refuses to save a document with this warning until the user says they checked the original (the other warnings never block). */
export const instructionWarnings = (issues: Issue[]): Issue[] => issues.filter((issue) => issue.code === 'looks_like_instruction')
