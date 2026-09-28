// Shared loading skeleton components for consistent UX across all pages.

export function PageSkeleton() {
  return (
    <div className="space-y-6 animate-pulse">
      <div className="h-8 w-48 bg-neutral-200 rounded" />
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <div className="h-24 bg-white border border-neutral-200 rounded-lg" />
        <div className="h-24 bg-white border border-neutral-200 rounded-lg" />
        <div className="h-24 bg-white border border-neutral-200 rounded-lg" />
        <div className="h-24 bg-white border border-neutral-200 rounded-lg" />
      </div>
    </div>
  );
}

export function TableSkeleton({ rows = 5, cols = 4 }: { rows?: number; cols?: number }) {
  return (
    <div className="bg-white border border-neutral-200 rounded-lg overflow-hidden animate-pulse">
      {/* header */}
      <div className="bg-neutral-50 border-b border-neutral-200 px-4 py-3 grid gap-4" style={{ gridTemplateColumns: `repeat(${cols}, 1fr)` }}>
        {Array.from({ length: cols }).map((_, i) => (
          <div key={`h-${i}`} className="h-3 bg-neutral-200 rounded w-3/4" />
        ))}
      </div>
      {/* rows */}
      {Array.from({ length: rows }).map((_, r) => (
        <div key={`r-${r}`} className="border-b border-neutral-100 px-4 py-3 grid gap-4" style={{ gridTemplateColumns: `repeat(${cols}, 1fr)` }}>
          {Array.from({ length: cols }).map((_, c) => (
            <div key={`c-${c}`} className="h-4 bg-neutral-100 rounded" />
          ))}
        </div>
      ))}
    </div>
  );
}

export function CardsSkeleton({ count = 6 }: { count?: number }) {
  return (
    <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4 animate-pulse">
      {Array.from({ length: count }).map((_, i) => (
        <div key={i} className="h-36 bg-white border border-neutral-200 rounded-lg" />
      ))}
    </div>
  );
}

export function DetailSkeleton() {
  return (
    <div className="space-y-4 animate-pulse">
      <div className="h-6 w-64 bg-neutral-200 rounded" />
      <div className="h-4 w-48 bg-neutral-100 rounded" />
      <div className="space-y-2">
        <div className="h-4 bg-neutral-100 rounded w-full" />
        <div className="h-4 bg-neutral-100 rounded w-3/4" />
        <div className="h-4 bg-neutral-100 rounded w-1/2" />
      </div>
    </div>
  );
}
