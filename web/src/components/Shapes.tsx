/** Decorative capsules and scribbles of the agency's identity. Purely visual. */
export default function Shapes() {
  return (
    <svg className="shapes" viewBox="0 0 520 420" aria-hidden="true">
      <defs>
        <linearGradient id="sh-a" x1="0" y1="1" x2="1" y2="0"><stop stopColor="#efa1e8" /><stop offset="1" stopColor="#b658cb" /></linearGradient>
        <linearGradient id="sh-b" x1="0" y1="1" x2="1" y2="0"><stop stopColor="#87d7f8" /><stop offset="1" stopColor="#5c89f7" /></linearGradient>
      </defs>
      <g strokeLinecap="round" fill="none">
        <path d="M230 270 390 110" stroke="url(#sh-a)" strokeWidth="62" />
        <path d="M80 350 190 240" stroke="url(#sh-b)" strokeWidth="46" />
        <path d="M330 350 400 280" stroke="#fff" strokeOpacity=".9" strokeWidth="34" />
        <rect x="70" y="122" width="190" height="52" rx="26" transform="rotate(-45 165 148)" stroke="#fff" strokeOpacity=".7" strokeWidth="2" />
        <path d="M420 330c10-16 20-16 24 0s14 16 24 0 20-16 24 0" stroke="#efa1e8" strokeWidth="4" />
        <path d="M60 60c8-14 16-14 20 0s12 14 20 0 16-14 20 0 12 14 20 0" stroke="#fff" strokeWidth="4" />
      </g>
      <circle cx="390" cy="110" r="17" fill="#fff" />
      <circle cx="80" cy="350" r="12" fill="#fff" />
      <circle cx="455" cy="200" r="24" fill="none" stroke="#fff" strokeOpacity=".6" strokeWidth="2" />
      <circle cx="300" cy="60" r="8" fill="#ffc900" />
    </svg>
  );
}
