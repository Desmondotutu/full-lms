/**
 * Notification titles/bodies are stored server-side from announcement
 * HTML, so they can arrive entity-escaped ("&amp;", "&#39;",
 * "&lt;p&gt;…"). Render them as plain text: strip any real tags, then
 * decode entities — never dangerouslySetInnerHTML.
 */
export function plainText(value: string | null | undefined): string {
  if (!value) return '';
  const withoutTags = value.replace(/<[^>]*>/g, ' ');
  const textarea = document.createElement('textarea');
  textarea.innerHTML = withoutTags;
  return textarea.value.replace(/\s+/g, ' ').trim();
}
