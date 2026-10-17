import { useQuery } from '@tanstack/react-query'
import { useParams } from 'react-router-dom'
import { api } from './api'

export function useProjectId(): string {
  const { pid } = useParams()
  return pid ?? ''
}

export function useAudits(pid: string) {
  return useQuery({ queryKey: ['audits', pid], queryFn: () => api.audits(pid), enabled: !!pid })
}

/** Most recent completed run (audits are returned newest first). */
export function useLatestRun(pid: string) {
  const q = useAudits(pid)
  const latest = q.data?.find(r => r.status === 'completed') ?? null
  return { ...q, latest }
}

export function useFindings(pid: string, runId?: string | null) {
  return useQuery({
    queryKey: ['findings', pid, runId],
    queryFn: () => api.findings(pid, runId!),
    enabled: !!pid && !!runId,
  })
}

export function useStatus() {
  return useQuery({ queryKey: ['status'], queryFn: api.status, staleTime: 60_000 })
}
