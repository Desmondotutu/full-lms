/**
 * Course banner with image, plus the code/title overlay shared by the
 * catalogue cards, the catalogue table and the course detail header.
 *
 * Extracted because "show the banner next to the course name" applies in
 * three places, and each had rolled its own gradient — so a course with a
 * banner set in Display Settings still looked banner-less in the list.
 *
 * The image is painted as a background (with a dark scrim) rather than an
 * <img>, matching how CourseDetail renders its header today; the accessible
 * name is therefore carried by an aria-label on the container.
 */
interface CourseBannerProps {
  /** Absolute or MEDIA_URL-relative banner; falls back to the gradient. */
  image?: string | null;
  /** Accessible description; ignored when `decorative` is true. */
  alt?: string;
  /** True hides the banner from assistive technology entirely. */
  decorative?: boolean;
  /** Rendered bottom-left over the image. */
  title?: string;
  subtitle?: string;
  /** Tailwind height class; cards are shorter than the detail header. */
  heightClass?: string;
  /** Absolutely positioned top-right (badges, star, edit button). */
  trailing?: React.ReactNode;
  /** Bottom-right, opposite the title block. */
  leading?: React.ReactNode;
  /** Grey lock overlay label for a closed course (§4.5). */
  closedLabel?: string;
  className?: string;
}

export function CourseBanner({
  image,
  alt,
  decorative = false,
  title,
  subtitle,
  heightClass = 'h-28',
  trailing,
  leading,
  closedLabel,
  className = '',
}: CourseBannerProps) {
  const label = decorative ? undefined : alt || title || undefined;

  return (
    <div
      role={label ? 'img' : undefined}
      aria-label={label}
      aria-hidden={decorative || undefined}
      className={`relative w-full ${heightClass} bg-gradient-to-br from-primary-800 via-primary-600 to-indigo-500 ${className}`}
      style={
        image
          ? {
              backgroundImage:
                `linear-gradient(to right, rgba(0,0,0,0.35), rgba(0,0,0,0.1)), url(${image})`,
              backgroundSize: 'cover',
              backgroundPosition: 'center',
            }
          : undefined
      }
    >
      {trailing && <div className="absolute top-2 end-2 z-10">{trailing}</div>}

      {closedLabel && (
        <div className="absolute inset-0 bg-neutral-500/70 flex flex-col items-center justify-center text-white">
          <svg className="w-6 h-6 mb-1" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M16.5 10.5V6.75a4.5 4.5 0 10-9 0v3.75m-.75 11.25h10.5a2.25 2.25 0 002.25-2.25v-6.75a2.25-2.25 0 00-2.25-2.25H6.75a2.25-2.25 0 00-2.25 2.25v6.75a2.25 2.25 0 002.25 2.25z" />
          </svg>
          <span className="text-xs font-semibold uppercase tracking-wide">{closedLabel}</span>
        </div>
      )}

      {(title || subtitle || leading) && (
        <div className="absolute bottom-0 inset-x-0 px-3 pb-2 pt-8 bg-gradient-to-t from-black/60 to-transparent flex items-end justify-between gap-2">
          <div className="min-w-0">
            {title && (
              <p className="text-sm font-semibold text-white drop-shadow-sm truncate">{title}</p>
            )}
            {subtitle && (
              <p className={`text-[11px] text-white/85 truncate ${title ? 'mt-0.5' : ''}`}>
                {subtitle}
              </p>
            )}
          </div>
          {leading}
        </div>
      )}
    </div>
  );
}
