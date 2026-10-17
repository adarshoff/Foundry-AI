/* Minimal shadcn-style primitives built on Tailwind tokens. */
import { cva, type VariantProps } from 'class-variance-authority'
import { Loader2 } from 'lucide-react'
import type { ButtonHTMLAttributes, HTMLAttributes, InputHTMLAttributes, ReactNode, SelectHTMLAttributes, TextareaHTMLAttributes } from 'react'
import { cn } from '@/lib/utils'

const buttonVariants = cva(
  'inline-flex items-center justify-center gap-2 rounded-full text-sm font-medium transition-all active:scale-[0.97] disabled:pointer-events-none disabled:opacity-50 whitespace-nowrap cursor-pointer',
  {
    variants: {
      variant: {
        primary: 'bg-brand text-brand-fg shadow-[0_1px_3px_rgba(0,0,0,.25)] hover:shadow-[0_4px_14px_-2px_var(--glow)] hover:brightness-105',
        secondary: 'bg-transparent text-brand border border-border hover:bg-brand/8 hover:border-brand/50',
        ghost: 'text-muted hover:text-text hover:bg-surface-2',
        danger: 'bg-bad text-white dark:text-black hover:brightness-110',
        success: 'bg-ok text-white dark:text-black hover:brightness-110',
      },
      size: { sm: 'h-8 px-3.5', md: 'h-10 px-5', icon: 'h-8 w-8' },
    },
    defaultVariants: { variant: 'secondary', size: 'md' },
  },
)

export function Button({
  className, variant, size, loading, children, ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & VariantProps<typeof buttonVariants> & { loading?: boolean }) {
  return (
    <button className={cn(buttonVariants({ variant, size }), className)} disabled={loading || props.disabled} {...props}>
      {loading && <Loader2 className="h-4 w-4 animate-spin" aria-hidden />}
      {children}
    </button>
  )
}

export function Card({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn('panel', className)} {...props} />
}

export function CardHeader({ title, description, actions, className }: { title: ReactNode; description?: ReactNode; actions?: ReactNode; className?: string }) {
  return (
    <div className={cn('flex flex-wrap items-start justify-between gap-3 border-b border-border px-4 py-3', className)}>
      <div className="min-w-0">
        <h2 className="text-[13px] font-semibold tracking-wide text-text">{title}</h2>
        {description && <p className="mt-0.5 text-xs text-muted">{description}</p>}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </div>
  )
}

const badgeVariants = cva('inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap', {
  variants: {
    tone: {
      neutral: 'bg-surface-2 text-muted border border-border',
      ok: 'bg-ok-bg text-ok',
      warn: 'bg-warn-bg text-warn',
      bad: 'bg-bad-bg text-bad',
      info: 'bg-info-bg text-info',
      brand: 'bg-brand/15 text-brand',
    },
  },
  defaultVariants: { tone: 'neutral' },
})

export function Badge({ className, tone, ...props }: HTMLAttributes<HTMLSpanElement> & VariantProps<typeof badgeVariants>) {
  return <span className={cn(badgeVariants({ tone }), className)} {...props} />
}

const field = 'w-full rounded-lg border border-border bg-surface-2 px-3 py-1.5 text-sm text-text placeholder:text-subtle transition-colors focus:border-brand'

export function Input({ className, ...props }: InputHTMLAttributes<HTMLInputElement>) {
  return <input className={cn(field, 'h-9', className)} {...props} />
}

export function Textarea({ className, ...props }: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea className={cn(field, 'min-h-20', className)} {...props} />
}

export function Select({ className, ...props }: SelectHTMLAttributes<HTMLSelectElement>) {
  return <select className={cn(field, 'h-9 pr-8', className)} {...props} />
}

export function Stat({ label, value, hint, tone, meter }: { label: string; value: ReactNode; hint?: ReactNode; tone?: 'ok' | 'warn' | 'bad' | 'info'; meter?: number }) {
  const color = tone ? { ok: 'text-ok', warn: 'text-warn', bad: 'text-bad', info: 'text-info' }[tone] : 'text-text'
  const bar = tone ? { ok: 'bg-ok', warn: 'bg-warn', bad: 'bg-bad', info: 'bg-info' }[tone] : 'bg-brand'
  return (
    <Card className="flex flex-col justify-between overflow-hidden px-4 py-3">
      <span className={cn('absolute inset-y-3 left-0 w-[3px] rounded-r', bar)} aria-hidden />
      <div>
        <div className="font-mono text-[10px] font-medium uppercase tracking-[0.12em] text-muted">{label}</div>
        <div className={cn('font-display mt-1 text-[28px] font-semibold leading-none tabular-nums', color)}>{value}</div>
      </div>
      <div>
        {hint && <div className="mt-1.5 text-xs text-subtle">{hint}</div>}
        {meter != null && (
          <div className="mt-2.5 flex gap-[3px]" role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(meter * 100)} aria-label={label}>
            {Array.from({ length: 20 }, (_, i) => (
              <span key={i} className={cn('h-1.5 flex-1 rounded-[1px]', i < Math.round(meter * 20) ? bar : 'bg-surface-2')} />
            ))}
          </div>
        )}
      </div>
    </Card>
  )
}

export function Empty({ icon, title, children }: { icon?: ReactNode; title: string; children?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 px-6 py-12 text-center">
      {icon && <div className="text-subtle">{icon}</div>}
      <div className="text-sm font-medium text-text">{title}</div>
      {children && <div className="max-w-md text-sm text-muted">{children}</div>}
    </div>
  )
}

export function Spinner({ label }: { label?: string }) {
  return (
    <div className="flex items-center gap-2 p-6 text-sm text-muted" role="status">
      <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> {label ?? 'Loading…'}
    </div>
  )
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null
  return (
    <div role="alert" className="rounded-lg border border-bad/40 bg-bad-bg px-3 py-2 text-sm text-bad">
      {error instanceof Error ? error.message : String(error)}
    </div>
  )
}

export function PageHeader({ title, description, actions, eyebrow }: { title: string; description?: ReactNode; actions?: ReactNode; eyebrow?: string }) {
  return (
    <div className="fade-in mb-5 flex flex-wrap items-end justify-between gap-3">
      <div>
        {eyebrow && <div className="mb-1 font-mono text-[11px] uppercase tracking-[0.2em] text-muted">{eyebrow}</div>}
        <h1 className="font-display text-2xl font-semibold text-text sm:text-[28px]">{title}</h1>
        {description && <p className="mt-1 max-w-3xl text-sm text-muted">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  )
}
