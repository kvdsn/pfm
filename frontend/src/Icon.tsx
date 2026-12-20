/**
 * An icon from the design-system sprite (frontend/public/ds/icons/sprite.svg).
 * Names come from frontend/public/ds/icons/icons.txt. Decorative: hidden from assistive tech,
 * so a button's accessible name stays exactly what its aria-label or text says.
 */
export function Icon({ name, className }: { name: string; className?: string }) {
  return (
    <svg className={className ? `icon ${className}` : "icon"} aria-hidden="true">
      <use href={`/ds/icons/sprite.svg#${name}`} />
    </svg>
  );
}
