import { freeTierLine } from "../freeTier";
import { ProcessOffer } from "./ProcessOffer";
import { LIBRARY, PROVIDERS } from "../messages";
import type { LibraryBook, StepPlan } from "../types";

const clock = (d: Date) => d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
const stageName = (stage: string, provider?: string | null) =>
  provider ? LIBRARY.stageOn(stage, PROVIDERS.names[provider] ?? provider) : LIBRARY.stage(stage);

// Why a book stopped: cut to two lines, the whole of it on hover.
const reason = (text: string, role?: "alert") => <span className="hint clamp" role={role} title={text}>{text}</span>;

/** A book's processing: a progress bar while it runs, when and why it paused, why it failed, or that it is ready, with
 *  the button that moves it on (Continue, Retry, Process). The one place this is drawn, in the grid and in the list. */
export function BookStatus({ book, now, busy, onGo }: { book: LibraryBook; now: number; busy: boolean; onGo: () => void }) {
  const job = book.job;
  const btn = (verb: string, disabled = false) => (
    <button className="tbtn" type="button" disabled={disabled || busy} aria-label={LIBRARY.action(verb, book.title)} onClick={onGo}>{verb}</button>
  );
  let body: React.ReactNode;
  if (job?.state === "running" && job.total <= 1) {
    // No real count (a one-step stage, or a load that hasn't counted its mentions yet): an indeterminate bar, never a
    // frozen 0 / 1. Reduce-motion stops the animation (theme.css).
    body = (<>
      <span className="lib-state">{stageName(job.stage, job.provider)}</span>
      <div className="lib-bar indeterminate" role="progressbar" aria-label={LIBRARY.progressLabel(job.stage)} aria-busy="true"><span /></div>
      <span className="hint">{LIBRARY.slowStep}</span>
    </>);
  } else if (job?.state === "running") {
    const pct = job.total > 0 ? Math.min(100, Math.round((job.done / job.total) * 100)) : 0;
    body = (<>
      <span className="lib-state">{stageName(job.stage, job.provider)}</span>
      <div className="lib-bar" role="progressbar" aria-label={LIBRARY.progressLabel(job.stage)} aria-valuemin={0} aria-valuemax={job.total} aria-valuenow={job.done}>
        <span style={{ width: `${pct}%` }} />
      </div>
      <span className="hint">{LIBRARY.progress(job.done, job.total)}</span>
    </>);
  } else if (job?.state === "waiting_quota" || job?.state === "idle" || job?.state === "waiting_key") {
    const at = job.resumable_at ? new Date(job.resumable_at) : null;
    const left = at ? Math.max(0, Math.ceil((at.getTime() - now) / 60000)) : 0;
    const waiting = at !== null && now < at.getTime();
    // A short pause can be continued now (can_continue); a daily one once its time has passed.
    const enabled = job.can_continue || (at !== null && !waiting);
    const until = !waiting ? null
      : !job.auto_resume ? (!enabled && LIBRARY.continuesAfter(clock(at), LIBRARY.inHM(left)))
      : enabled ? LIBRARY.resumesSoon(LIBRARY.inHM(left)) : LIBRARY.resumesAfter(clock(at), LIBRARY.inHM(left));
    body = (<>
      <span className="lib-state">{LIBRARY.paused}</span>
      {reason(job.stopped_reason || (job.state === "waiting_key" ? LIBRARY.pausedKey : LIBRARY.pausedDefault))}
      {until && <span className="hint">{until}</span>}
      {btn(LIBRARY.continue, !enabled)}
    </>);
  } else if (job?.state === "failed") {
    body = (<>
      <span className="lib-state">{LIBRARY.failed}</span>
      {reason(job.stopped_reason || LIBRARY.failedDefault, "alert")}
      {btn(LIBRARY.retry)}
    </>);
  } else if (job?.state === "done" || (!job && book.status === "graphed")) {
    body = <span className="lib-state">{LIBRARY.ready}</span>;
  } else {
    body = (<><span className="lib-state">{LIBRARY.unprocessed}</span>
      <ProcessOffer context="library" book={{ id: book.id, title: book.title }} busy={busy} /></>);
  }
  return (
    <>
      <div className="book-status">{body}</div>
      {job?.state === "running" && job.plan && <Steps plan={job.plan} />}
      {job && job.state !== "done" && job.plan?.free_tier && (
        <p className="hint lib-free-tier clamp" title={freeTierLine(job.plan.free_tier, job.plan.seconds_left, now)}>{freeTierLine(job.plan.free_tier, job.plan.seconds_left, now)}</p>
      )}
    </>
  );
}

// The whole pipeline under a running book, collapsed to "Step 4 of 6 · Writing entity profiles · ~50 min left"; the
// disclosure lists every step: done ones ticked, the current one with its live count, upcoming ones greyed out.
// The list comes from the server (the stages it will really run); only the labels live here. No animation.
function Steps({ plan }: { plan: StepPlan }) {
  const current = plan.steps.find((s) => s.state === "current");
  const label = current ? LIBRARY.stage(current.stage) : "";
  return (
    <details className="lib-steps">
      <summary>{LIBRARY.stepOf(plan.step, plan.of, label, LIBRARY.left(plan.seconds_left, plan.unknown_left))}</summary>
      <ol aria-label={LIBRARY.stepsLabel}>
        {plan.steps.map((s) => (
          <li key={s.stage} className={`step ${s.state}`} aria-current={s.state === "current" ? "step" : undefined}>
            <span className="tick" aria-hidden="true">{s.state === "done" ? "\u2713" : s.state === "current" ? "\u25B8" : s.state === "skipped" ? "\u2013" : "\u00B7"}</span>
            <span>{LIBRARY.stage(s.stage)}</span>
            {s.state === "done" && <span className="hint">{LIBRARY.stepDone}</span>}
            {s.state === "current" && (s.total ?? 0) > 1 && <span className="hint">{LIBRARY.stepCount(s.done ?? 0, s.total ?? 0)}</span>}
            {s.state === "skipped" && <span className="hint">{s.note ?? LIBRARY.stepSkipped}</span>}
            {s.state !== "done" && s.state !== "skipped" && <span className="hint">{LIBRARY.duration(s.seconds_left)}</span>}
          </li>
        ))}
      </ol>
    </details>
  );
}
