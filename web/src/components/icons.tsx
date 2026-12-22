// The bar's and menus' icons: one component, so every SVG has an explicit size (an unsized SVG fills its container).
const PATHS = {
  library: <path d="M5 4h3v16H5zM10 4h3v16h-3zM15.5 5l3-.8 3.5 15-3 .8z" />,
  add: <path d="M12 5v14M5 12h14" />,
  gear: <><circle cx="12" cy="12" r="3" /><path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1" /></>,
  chat: <path d="M4 5h16v11H9l-5 4z" />,
  more: <><circle cx="5" cy="12" r="1.3" /><circle cx="12" cy="12" r="1.3" /><circle cx="19" cy="12" r="1.3" /></>,
  scope: <><circle cx="12" cy="12" r="8" /><circle cx="12" cy="12" r="3" /></>,
  explore: <><circle cx="6" cy="17" r="2.2" /><circle cx="12" cy="6" r="2.2" /><circle cx="18" cy="16" r="2.2" /><path d="M7.2 15.2 10.8 7.9M13.9 7.4l3 6.8M8.2 17.4l7.6-1" /></>,
  read: <><path d="M4 5c3-1 6-1 8 1 2-2 5-2 8-1v13c-3-1-6-1-8 1-2-2-5-2-8-1z" /><path d="M12 6v13" /></>,
  history: <><circle cx="12" cy="12" r="8" /><path d="M12 7v5l3 2" /></>,
  compose: <path d="M5 19l1-4L16.5 4.5l3 3L9 18zM14.5 6.5l3 3" />,
  back: <path d="M19 12H5M11 6l-6 6 6 6" />,
  contents: <path d="M9 6h11M9 12h11M9 18h11M4.5 6h.01M4.5 12h.01M4.5 18h.01" />,
  close: <path d="M6 6l12 12M18 6L6 18" />,
  menu: <path d="M4 7h16M4 12h16M4 17h16" />,
  out: <path d="M10 4H5v16h5M15 8l4 4-4 4M19 12H9" />,
  grid: <><rect x="4" y="4" width="7" height="7" rx="1" /><rect x="13" y="4" width="7" height="7" rx="1" /><rect x="4" y="13" width="7" height="7" rx="1" /><rect x="13" y="13" width="7" height="7" rx="1" /></>,
  list: <path d="M9 6h11M9 12h11M9 18h11M4 6h2M4 12h2M4 18h2" />,
  search: <><circle cx="11" cy="11" r="6" /><path d="M20 20l-4.5-4.5" /></>,
  filter: <path d="M4 6h16M7 12h10M10 18h4" />,
  check: <path d="M5 12.5l4.5 4.5L19 7.5" />,
};
export type IconName = keyof typeof PATHS;

export const Icon = ({ name, size = 18 }: { name: IconName; size?: number }) => (
  <svg className="icon" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{PATHS[name]}</svg>
);
