// Leetify's public API guidelines require visible attribution wherever Leetify data is shown.
export function LeetifyAttribution({ compact = false }: { compact?: boolean }) {
  return (
    <a
      href="https://leetify.com"
      target="_blank"
      rel="noopener noreferrer"
      className="small muted"
      style={{ textDecoration: 'none', fontSize: compact ? '0.72rem' : undefined }}
    >
      Data Provided by Leetify
    </a>
  );
}
