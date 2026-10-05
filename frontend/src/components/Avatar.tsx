import { useState } from 'react';
import { getAvatarColor, getInitials } from '@/lib/avatar';

export type AvatarSize = 'xs' | 'sm' | 'md' | 'lg' | 'xl';

const SIZE_CLASSES: Record<AvatarSize, string> = {
  xs: 'w-5 h-5 text-[9px]',
  sm: 'w-7 h-7 text-[11px]',
  md: 'w-8 h-8 text-xs',
  lg: 'w-10 h-10 text-sm',
  xl: 'w-16 h-16 text-xl',
};

interface AvatarProps {
  /** Absolute or media-relative URL of the user's photo, if they have one. */
  src?: string | null;
  firstName?: string | null;
  lastName?: string | null;
  /** Stable id — picks the deterministic fallback color. */
  userId?: number;
  size?: AvatarSize;
  className?: string;
  /** Accessible name; falls back to the user's full name. */
  alt?: string;
}

/**
 * Profile photo with initials fallback (Blackboard Ultra parity).
 * Renders the uploaded avatar when available; on load error or when
 * absent, renders deterministic color + initials instead.
 */
export function Avatar({
  src,
  firstName,
  lastName,
  userId = 0,
  size = 'md',
  className = '',
  alt,
}: AvatarProps) {
  const [failed, setFailed] = useState(false);
  const initials = getInitials(firstName || '', lastName || '');
  const showImage = src && !failed;

  return (
    <span
      aria-hidden={!alt}
      aria-label={alt}
      role={alt ? 'img' : undefined}
      className={`inline-flex items-center justify-center rounded-full flex-shrink-0 overflow-hidden ${
        showImage
          ? 'bg-neutral-100'
          : `${getAvatarColor(userId)} text-white font-semibold`
      } ${SIZE_CLASSES[size]} ${className}`}
    >
      {showImage ? (
        <img
          src={src}
          alt=""
          className="w-full h-full object-cover"
          onError={() => setFailed(true)}
          loading="lazy"
        />
      ) : (
        initials
      )}
    </span>
  );
}
