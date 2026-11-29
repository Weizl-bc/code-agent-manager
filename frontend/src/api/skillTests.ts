import type {
  CreateSkillTestPayload,
  SkillTest,
  SkillTestsListResponse,
  SkillTestTrace,
} from '@/types'
import { del, get, post, put } from '@/utils/request'

export interface SkillTestListFilters {
  iteration_id?: string
  version_id?: string
  test_set_id?: string
  batch_id?: string
  legacy?: boolean
}

export const skillTestApi = {
  list: (filters?: SkillTestListFilters) => get<SkillTestsListResponse>('/skill-tests', filters),

  get: (id: string, lite = false) =>
    get<SkillTest>(`/skill-tests/${id}`, lite ? { lite: 1 } : undefined),

  create: (payload: CreateSkillTestPayload) => post<SkillTest>('/skill-tests', payload),

  trace: (id: string) => get<SkillTestTrace>(`/skill-tests/${id}/trace`),

  stop: (id: string) => post<SkillTest>(`/skill-tests/${id}/stop`),

  rerun: (id: string) => post<SkillTest>(`/skill-tests/${id}/rerun`),

  setVerdict: (id: string, verdict: string, note = '') =>
    put<SkillTest>(`/skill-tests/${id}/verdict`, { verdict, note }),

  setScore: (id: string, score: number, reason = '') =>
    put<SkillTest>(`/skill-tests/${id}/score`, { score, reason }),

  judge: (id: string) => post<{ run_id: string; status: string }>(`/skill-tests/${id}/judge`),

  remove: (id: string) => del<void>(`/skill-tests/${id}`),

  artifacts: (id: string) =>
    get<{ items: { path: string; size: number; kind: 'text' | 'image' | 'binary' }[]; exists: boolean }>(
      `/skill-tests/${id}/artifacts`,
    ),

  artifactText: (id: string, path: string) =>
    get<{ path: string; content: string; truncated: boolean; language: string; size: number }>(
      `/skill-tests/${id}/artifacts/text`,
      { path },
    ),

  artifactRawUrl: (id: string, path: string, download = false) =>
    `/api/skill-tests/${id}/artifacts/raw?path=${encodeURIComponent(path)}${download ? '&download=1' : ''}`,

  artifactZipUrl: (id: string) => `/api/skill-tests/${id}/artifacts/zip`,
}