import { useId } from "react";
import { LIBPAGE } from "../messages";
import { clearFilters, isFiltered, PROCESSING_STATES, READING_STATES, worldCounts, type Facets, type LibraryQuery } from "../libraryFilters";
import type { LibraryEntry } from "../libraryModel";
import type { World } from "../types";
import { WorldList, type WorldActions } from "./WorldList";

function CheckGroup<T extends string>({ legend, options, labels, selected, onChange }:
  { legend: string; options: T[]; labels: Record<string, string>; selected: T[]; onChange: (next: T[]) => void }) {
  return (
    <fieldset className="filter-group">
      <legend>{legend}</legend>
      {options.map((o) => (
        <label key={o} className="check">
          <input type="checkbox" checked={selected.includes(o)} onChange={() => onChange(selected.includes(o) ? selected.filter((x) => x !== o) : [...selected, o])} />
          <span>{labels[o]}</span>
        </label>
      ))}
    </fieldset>
  );
}

function Pick({ label, value, options, onChange }: { label: string; value: string | null; options: string[]; onChange: (v: string | null) => void }) {
  const id = useId();
  return (
    <div className="filter-group">
      <label htmlFor={id}><h3>{label}</h3></label>
      <select id={id} value={value ?? ""} onChange={(e) => onChange(e.target.value || null)}>
        <option value="">{LIBPAGE.any}</option>
        {options.map((o) => <option key={o} value={o}>{o}</option>)}
      </select>
    </div>
  );
}

/** Every filter the page has, as one component: the side column on a wide screen and the sheet on a phone both render it. */
export function LibraryFilters({ entries, worlds, facets, query, onQuery, worldActions }:
  { entries: LibraryEntry[]; worlds: World[]; facets: Facets; query: LibraryQuery; onQuery: (patch: Partial<LibraryQuery>) => void; worldActions: WorldActions }) {
  return (
    <div className="filters">
      <WorldList worlds={worlds} counts={worldCounts(entries)} total={entries.length} selected={query.world} onSelect={(world) => onQuery({ world })} actions={worldActions} />
      <CheckGroup legend={LIBPAGE.reading} options={READING_STATES} labels={LIBPAGE.readingStates} selected={query.reading} onChange={(reading) => onQuery({ reading })} />
      <CheckGroup legend={LIBPAGE.processingHeading} options={PROCESSING_STATES} labels={LIBPAGE.processingStates} selected={query.processing} onChange={(processing) => onQuery({ processing })} />
      {facets.series.length > 0 && <Pick label={LIBPAGE.series} value={query.series} options={facets.series} onChange={(series) => onQuery({ series })} />}
      {facets.authors.length > 0 && <Pick label={LIBPAGE.author} value={query.author} options={facets.authors} onChange={(author) => onQuery({ author })} />}
      <button type="button" className="tbtn" disabled={!isFiltered(query)} onClick={() => onQuery(clearFilters(query))}>{LIBPAGE.clear}</button>
    </div>
  );
}
