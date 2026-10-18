import { useQuery } from '@tanstack/react-query'
import { Camera } from 'lucide-react'
import { Link } from 'react-router-dom'
import { visionApi } from '@/lib/vision'

/** Engine B needs product photos (and then a trained model). Explains the next step instead of an empty page. */
export function VisionSetupNote({ pid, need }: { pid: string; need: 'images' | 'model' }) {
  const images = useQuery({ queryKey: ['images', pid], queryFn: () => visionApi.images(pid) })
  const models = useQuery({ queryKey: ['models', pid], queryFn: () => visionApi.models(pid), enabled: need === 'model' })
  if (images.isLoading || (need === 'model' && models.isLoading)) return null
  const nImages = images.data?.length ?? 0
  const ready = (models.data ?? []).filter(m => m.status === 'ready').length
  let title = '', body = '', to = '', cta = ''
  if (nImages === 0) {
    title = 'This project has no product images yet'
    body = 'Camera inspection needs photos of the product: normal parts to generate and train from, and real defect ' +
      'photos kept aside to test the models honestly. Documents alone are enough for the risk audit, graph and 3D twin.'
    to = `/p/${pid}/studio`; cta = 'Upload images in Defect Studio'
  } else if (need === 'model' && ready === 0) {
    title = 'No trained inspection model yet'
    body = 'Create a dataset and train a model in Model Lab first; it is then evaluated on the held-out real defects.'
    to = `/p/${pid}/models`; cta = 'Open Model Lab'
  } else return null
  return (
    <div className="mb-4 flex flex-wrap items-start gap-3 rounded-xl border border-info/40 bg-info-bg/60 p-4 text-sm">
      <Camera className="mt-0.5 h-5 w-5 shrink-0 text-info" />
      <div className="min-w-0 flex-1">
        <div className="font-medium text-text">{title}</div>
        <p className="mt-1 text-muted">{body}</p>
      </div>
      <Link to={to} className="self-center whitespace-nowrap text-brand hover:underline">{cta} →</Link>
    </div>
  )
}
