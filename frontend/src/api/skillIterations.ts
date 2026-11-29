import type {
  CreateSkillIterationPayload,
  SkillFilePayload,
  SkillIteration,
  SkillIterationComparison,
  SkillIterationDetail,
  SkillIterationsListResponse,
  SkillTestBatch,
  SkillTestCase,
  SkillTestSet,
  SkillTestsListResponse,
  SkillVersion,
  SkillVersionFile,
  SkillZipExtract,
} from '@/types'
import request, { del, get, post, put } from '@/utils/request'

const base = '/skill-iterations'

export interface IterationRunFilters {
  version_id?: string
  test_set_id?: string
  batch_id?: string
}

export const skillIterationApi = {
  list: () => get<SkillIterationsListResponse>(base),
  get: (id: string) => get<SkillIterationDetail>(`${base}/${id}`),
  create: (payload: CreateSkillIterationPayload) => post<SkillIteration>(base, payload),
  update: (id: string, fields: Partial<SkillIteration>) => put<SkillIteration>(`${base}/${id}`, fields),
  addParamKeys: (id: string, keys: string[]) => put<SkillIteration>(`${base}/${id}/param-keys`, { keys }),
  remove: (id: string) => del<void>(`${base}/${id}`),

  listVersions: (id: string) => get<{ items: SkillVersion[]; total: number }>(`${base}/${id}/versions`),
  addVersion: (id: string, payload: { skill_text: string; change_note?: string; files?: SkillFilePayload[] | null; copy_from_version_id?: string }) =>
    post<SkillVersion>(`${base}/${id}/versions`, payload),
  deleteVersion: (id: string, versionId: string) => del<void>(`${base}/${id}/versions/${versionId}`),

  extractZip: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return request.post(`${base}/extract-zip`, fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
    }) as Promise<SkillZipExtract>
  },
  listVersionFiles: (id: string, versionId: string) =>
    get<{ items: SkillVersionFile[]; total: number }>(`${base}/${id}/versions/${versionId}/files`),
  addVersionFile: (id: string, versionId: string, payload: SkillFilePayload) =>
    post<SkillVersionFile>(`${base}/${id}/versions/${versionId}/files`, payload),
  deleteVersionFile: (id: string, versionId: string, path: string) =>
    del<void>(`${base}/${id}/versions/${versionId}/files?path=${encodeURIComponent(path)}`),
  versionPackageZipUrl: (id: string, versionId: string) =>
    `/api${base}/${id}/versions/${versionId}/package.zip`,

  listSets: (id: string) => get<{ items: SkillTestSet[]; total: number }>(`${base}/${id}/test-sets`),
  addSet: (id: string, payload: { name: string; description?: string }) =>
    post<SkillTestSet>(`${base}/${id}/test-sets`, payload),
  updateSet: (id: string, setId: string, fields: { name?: string; description?: string }) =>
    put<SkillTestSet>(`${base}/${id}/test-sets/${setId}`, fields),
  deleteSet: (id: string, setId: string) => del<void>(`${base}/${id}/test-sets/${setId}`),

  listCases: (id: string, setId: string) =>
    get<{ items: SkillTestCase[]; total: number }>(`${base}/${id}/test-sets/${setId}/cases`),
  addCase: (id: string, setId: string, payload: { name?: string; params: Record<string, string>; expected?: string }) =>
    post<SkillTestCase>(`${base}/${id}/test-sets/${setId}/cases`, payload),
  updateCase: (id: string, setId: string, caseId: string, payload: { name?: string; params?: Record<string, string>; expected?: string }) =>
    put<SkillTestCase>(`${base}/${id}/test-sets/${setId}/cases/${caseId}`, payload),
  deleteCase: (id: string, setId: string, caseId: string) =>
    del<void>(`${base}/${id}/test-sets/${setId}/cases/${caseId}`),

  startBatch: (id: string, payload: { version_id: string; test_set_id: string; provider_id?: string; model?: string; context_window?: number | null; timeout_seconds?: number }) =>
    post<SkillTestBatch>(`${base}/${id}/runs`, payload),
  listRuns: (id: string, filters?: IterationRunFilters) =>
    get<SkillTestsListResponse>(`${base}/${id}/runs`, filters),
  listBatches: (id: string) => get<{ items: SkillTestBatch[]; total: number }>(`${base}/${id}/batches`),
  stopBatch: (id: string, batchId: string) => post<SkillTestBatch>(`${base}/${id}/batches/${batchId}/stop`),

  comparison: (id: string, params: { test_set_id: string; base_version_id?: string; target_version_id?: string }) =>
    get<SkillIterationComparison>(`${base}/${id}/comparison`, params),
}