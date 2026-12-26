interface BrandMarkProps {
  className?: string;
}

export function BrandMark({ className = "size-10" }: BrandMarkProps) {
  return (
    <svg viewBox="0 0 40 40" className={className} aria-hidden="true" focusable="false">
      <rect width="40" height="40" rx="11" fill="#0e3431" />
      <path
        d="M10.5 29V15.5C10.5 12.2 13.2 9.5 16.5 9.5H29"
        fill="none"
        stroke="#f5f2ea"
        strokeWidth="2.8"
        strokeLinecap="round"
      />
      <path d="M17 29V17.5" fill="none" stroke="#e2a15b" strokeWidth="2.8" strokeLinecap="round" />
      <circle cx="27.5" cy="24.5" r="3.4" fill="#83d4c8" />
    </svg>
  );
}
