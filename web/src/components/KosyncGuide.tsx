import { KOSYNC_GUIDE as G } from "../messages";

// Settings → Reading progress sync: "How do I set this up?", the KOReader side included, for someone who has never
// synced. Open until sync is set up (`open`), then folded away.
export function KosyncGuide({ open }: { open: boolean }) {
  const external = (href: string, text: string) => (
    <><a href={href} target="_blank" rel="noopener noreferrer">{text}</a><span className="visually-hidden"> {G.newTab}</span></>
  );
  return (
    <details className="key-guide kosync-guide" open={open}>
      <summary>{G.toggle}</summary>
      <ol aria-label={G.stepsLabel}>
        <li>{G.installPre}{external(G.koreaderUrl, G.koreader)} {G.install}</li>
        <li>{G.sameFile}</li>
        <li>{G.register}</li>
        <li>{G.push}</li>
        <li>{G.connect}</li>
        <li>{G.check}</li>
      </ol>
      <p className="hint">{G.notFound}</p>
      <p className="hint">{external(G.fullUrl, G.full)}{G.fullRest}</p>
    </details>
  );
}
