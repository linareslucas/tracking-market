// Small stroke icons (24 px grid), inherited colour.
const PATHS = {
  search: "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14ZM20 20l-4-4",
  target: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18ZM12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8Z",
  columns: "M5 4h3v16H5zM11 4h3v10h-3zM17 4h3v13h-3z",
  chart: "M4 20h16M7 16v-5M12 16V6M17 16v-8",
  settings: "M4 7h9M17 7h3M4 17h3M11 17h9M15 5v4M9 15v4",
  logout: "M10 4H5v16h5M14 8l4 4-4 4M18 12H9",
  plus: "M12 5v14M5 12h14",
  edit: "M4 20h4L19 9l-4-4L4 16v4ZM13 7l4 4",
  download: "M12 4v11M7 11l5 5 5-5M5 20h14",
  star: "m12 4 2.500 5.200 5.700.8-4.100 4 1 5.600-5.100-2.700-5.100 2.700 1-5.600-4.100-4 5.700-.8Z",
  up: "M7 11v9H4v-9h3ZM7 11l4-7c1.600 0 2.500 1.200 2.200 2.700L12.500 10H18a2 2 0 0 1 2 2.400l-1.200 6A2 2 0 0 1 16.800 20H7",
  down: "M7 13V4H4v9h3ZM7 13l4 7c1.600 0 2.500-1.200 2.200-2.700L12.500 14H18a2 2 0 0 0 2-2.400l-1.200-6A2 2 0 0 0 16.800 4H7",
  clock: "M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16ZM12 8v4l3 2",
  pin: "M12 21s7-6.200 7-11.500A7 7 0 0 0 5 9.500C5 14.800 12 21 12 21ZM12 7.500a2 2 0 1 0 0 4 2 2 0 0 0 0-4Z",
  euro: "M18 6.500A7 7 0 1 0 18 17.500M4 10.500h9M4 13.500h8",
  building: "M5 20V6l7-3 7 3v14M3 20h18M9 9h1M14 9h1M9 13h1M14 13h1M11 20v-3h2v3",
  alert: "M12 4 3 19h18L12 4ZM12 10v4M12 16.500v.1",
  back: "M19 12H5M11 6l-6 6 6 6",
  external: "M9 5H5v14h14v-4M13 5h6v6M19 5l-9 9",
  close: "M6 6l12 12M18 6 6 18",
  trash: "M5 7h14M10 7V4h4v3M7 7l1 13h8l1-13",
  keyboard: "M3 7h18v10H3zM7 10.500v.1M11 10.500v.1M15 10.500v.1M8 14h8",
  user: "M12 4a4 4 0 1 0 0 8 4 4 0 0 0 0-8ZM5 20c.7-3.600 3.400-5 7-5s6.300 1.400 7 5",
  trophy: "M8 4h8v6a4 4 0 0 1-8 0V4ZM8 6H4c0 3 1.500 5 4 5M16 6h4c0 3-1.500 5-4 5M12 14v4M8 20h8",
  users: "M9 5a3.500 3.500 0 1 0 0 7 3.500 3.500 0 0 0 0-7ZM3 19c.5-3 2.700-4.500 6-4.500s5.500 1.500 6 4.500M16 5.500a3.200 3.200 0 0 1 0 6M17.500 14.800c2 .6 3.200 2 3.500 4.200",
  mail: "M4 6h16v12H4zM4 7l8 6 8-6",
  check: "m5 12.500 4.500 4.500L19 7.500",
  spark: "M12 3v5M12 16v5M3 12h5M16 12h5M6 6l3 3M15 15l3 3M18 6l-3 3M9 15l-3 3",
  chevron: "m7 10 5 5 5-5",
};
export type IconName = keyof typeof PATHS;

export default function Icon({ name, size = 18, fill = false }: { name: IconName; size?: number; fill?: boolean }) {
  return (
    <svg className="icon-svg" width={size} height={size} viewBox="0 0 24 24" fill={fill ? "currentColor" : "none"}
         stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={PATHS[name]} />
    </svg>
  );
}
