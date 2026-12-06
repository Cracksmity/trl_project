export default function LoadingSpinner({ label = 'Loading', size = 'sm' }) {
  return (
    <progress
      aria-label={label}
      className={`loading-spinner${size === 'lg' ? ' loading-spinner--lg' : ''}`}
    />
  );
}
