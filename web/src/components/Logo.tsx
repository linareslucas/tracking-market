import { useId } from "react";

/** Magnifier built from the agency's shapes: a ring, a diagonal capsule and its white dot. */
export function LogoMark({ size = 34, light = false }: { size?: number; light?: boolean }) {
  const id = useId();
  return (
    <svg width={size} height={size} viewBox="0 0 48 48" aria-hidden="true">
      <defs>
        <linearGradient id={`${id}h`} x1="26" y1="26" x2="45" y2="45" gradientUnits="userSpaceOnUse">
          <stop stopColor="#87d7f8" /><stop offset="1" stopColor="#5c89f7" />
        </linearGradient>
        <linearGradient id={`${id}r`} x1="4" y1="4" x2="34" y2="34" gradientUnits="userSpaceOnUse">
          <stop stopColor={light ? "#fff" : "#495dc5"} /><stop offset="1" stopColor={light ? "#dfe8ff" : "#15436d"} />
        </linearGradient>
      </defs>
      <path d="M31 31 40.5 40.5" stroke={`url(#${id}h)`} strokeWidth="11" strokeLinecap="round" />
      <circle cx="19.5" cy="19.5" r="17.5" fill={`url(#${id}r)`} />
      <circle cx="19.5" cy="19.5" r="10.5" fill="none" stroke={light ? "#495dc5" : "#fff"} strokeOpacity=".45" strokeWidth="1.8" />
      <path d="m14.5 24.5 9-9" stroke={light ? "#b658cb" : "#efa1e8"} strokeWidth="6.5" strokeLinecap="round" />
      <circle cx="23.7" cy="15.3" r="3.6" fill={light ? "#15436d" : "#fff"} />
    </svg>
  );
}

export default function Logo({ size = 34, light = false }: { size?: number; light?: boolean }) {
  return (
    <span className="logo" style={{ fontSize: size * 0.56 }}>
      <LogoMark size={size} light={light} />
      <span className="logo-word">tracking <em>market</em></span>
    </span>
  );
}
