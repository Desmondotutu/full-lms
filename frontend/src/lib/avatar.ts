// White initials on these shades meet WCAG AA (4.5:1); the 500 shades of
// green, amber, teal, rose and pink do not.
const AVATAR_COLORS = [
  'bg-blue-600', 'bg-green-700', 'bg-purple-600', 'bg-amber-700',
  'bg-rose-600', 'bg-teal-700', 'bg-indigo-600', 'bg-pink-600',
];

export function getAvatarColor(id: number): string {
  return AVATAR_COLORS[id % AVATAR_COLORS.length];
}

export function getInitials(firstName: string, lastName: string): string {
  const first = firstName?.charAt(0)?.toUpperCase() || '';
  const last = lastName?.charAt(0)?.toUpperCase() || '';
  return first + last || '?';
}
