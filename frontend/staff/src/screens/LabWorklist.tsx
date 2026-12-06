/**
 * The laboratory worklist — live.
 *
 * Five lists, and which one you look at depends on what you do. A nurse
 * works the **collection** list: who needs blood taking, and how many tubes.
 * The laboratory works the **inbox**: tubes that have been drawn and are on
 * their way, which it books in or refuses. A supervisor works **to check**:
 * reports whose numbers are typed and which nobody has yet released.
 * Everyone can see what is **on the bench** and the **rejection log**.
 *
 * "To check" is its own list rather than part of the bench because it is
 * somebody else's job. The bench has finished with those tests; a report
 * sitting there is waiting on a person who is not standing at an analyser,
 * and mixed into the bench list it would read as work still being done.
 *
 * Three things this screen deliberately does not decide.
 *
 * **How many tubes to draw.** The server groups the tests by specimen and
 * says "two tubes: one EDTA, one plain". A patient should be stuck as few
 * times as the tests allow, and working that out in the browser would drift
 * from the catalogue the moment a supervisor edited it.
 *
 * **What is late.** `overdue` comes from the server, computed against its
 * own clock. A tablet on a ward with the wrong date must not be what decides
 * a result is late.
 *
 * **What a role may do.** The buttons follow `may_collect` and `may_receive`,
 * but the server checks again on every action. The split is the point: a ward
 * may draw and label a sample, and only the laboratory may say it arrived.
 *
 * **On the connection.** A worklist that has silently stopped updating is
 * worse than none, because people believe it — a nurse glances at a quiet
 * screen and concludes there is nothing to draw. So the state is in the
 * header, the age of the data is shown in words, and every nudge from the
 * server makes the screen re-read the whole list rather than patch it.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Badge,
  Button,
  Card,
  CardHeader,
  EmptyState,
  Field,
  SectionTitle,
  Stat,
  cn,
  inputClass,
  useNow,
} from "@curavia/shared";
import type {
  AnalyteForm,
  FlagLevel,
  LabRequestRow,
  LabResult,
  LiveState,
  RejectionReason,
  ResultForm,
  ResultVersion,
  Sample,
  StatusTone,
  Tube,
  Worklist,
} from "@curavia/shared";
import {
  CRITICAL_FLAGS,
  LabWorklistApi,
  LiveConnection,
  REJECTION_REASONS,
  SERIOUS_REJECTIONS,
  connectLabWorklist,
} from "@curavia/shared";

import { api } from "../api";
import { useAuth } from "../auth/useAuth";
import { IconTube, IconWarning } from "../icons";

const lab = new LabWorklistApi(api);

/** Data older than this is called stale in the header, loudly. */
const STALE_SECONDS = 60;

const STATE_TONE: Record<LiveState, StatusTone> = {
  live: "stable",
  connecting: "warning",
  offline: "critical",
};

const STATE_LABEL: Record<LiveState, string> = {
  live: "Live",
  connecting: "Connecting…",
  offline: "Not connected",
};

/**
 * How a flagged number is drawn.
 *
 * `unknown` is neutral and silent, not a warning: it means this hospital has
 * not set a band covering this patient, and a yellow badge saying so would
 * read as though something were wrong with the patient rather than with the
 * catalogue.
 */
const FLAG_TONE: Record<FlagLevel, StatusTone> = {
  normal: "stable",
  low: "warning",
  high: "warning",
  abnormal: "warning",
  critical_low: "critical",
  critical_high: "critical",
  critical: "critical",
  unknown: "neutral",
};

const PRIORITY_TONE: Record<string, StatusTone> = {
  stat: "critical",
  urgent: "urgent",
  routine: "neutral",
};

const PRIORITY_LABEL: Record<string, string> = {
  stat: "Now",
  urgent: "Urgent",
  routine: "Routine",
};

type TabKey = "collect" | "inbox" | "bench" | "check" | "rejected";

const TABS: { key: TabKey; label: string; short: string }[] = [
  { key: "collect", label: "To collect", short: "Collect" },
  { key: "inbox", label: "On the way", short: "Inbox" },
  { key: "bench", label: "At the laboratory", short: "Bench" },
  { key: "check", label: "To check", short: "Check" },
  { key: "rejected", label: "Rejected", short: "Rejected" },
];

export function LabWorklist() {
  const { me } = useAuth();
  const [data, setData] = useState<Worklist | null>(null);
  const [state, setState] = useState<LiveState>("connecting");
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const [denied, setDenied] = useState(false);
  const [tab, setTab] = useState<TabKey>("collect");
  const [error, setError] = useState("");
  /** The patient whose collection drawer is open. */
  const [drawing, setDrawing] = useState<string | null>(null);
  /** The sample being rejected. */
  const [rejecting, setRejecting] = useState<Sample | null>(null);
  //: The test whose results are being typed. One at a time: the bench
  //: works a tube at a time, and two open forms would invite a number
  //: being typed under the wrong patient.
  const [resulting, setResulting] = useState<LabRequestRow | null>(null);
  const connection = useRef<LiveConnection | null>(null);
  const now = useNow(15_000);

  const reload = useCallback(() => {
    void lab
      .worklist()
      .then((result) => {
        setData(result);
        setUpdatedAt(new Date());
      })
      .catch(() => setDenied(true));
  }, []);

  useEffect(() => {
    reload();

    const live = connectLabWorklist(api, {
      onState: (next) => {
        setState(next);
        // Coming back from a drop: re-read rather than trust what is drawn.
        if (next === "live") reload();
      },
      // Every message is a nudge. See the consumer for why.
      onMessage: (message) => {
        if (message["type"] === "changed") reload();
      },
    });
    connection.current = live;
    return () => {
      live.close();
      connection.current = null;
    };
  }, [reload]);

  const staleSeconds = updatedAt
    ? Math.max(Math.floor((now.getTime() - updatedAt.getTime()) / 1000), 0)
    : null;
  const isStale = state !== "live" || (staleSeconds !== null && staleSeconds > STALE_SECONDS);

  /**
   * The collection list, one entry per patient rather than per test.
   *
   * A nurse walks to a person, not to a test. Three tests on one patient is
   * one trip with two tubes, and a list that showed three rows would be
   * three trips as far as anybody reading it could tell.
   */
  const byPatient = useMemo(() => {
    const map = new Map<string, LabRequestRow[]>();
    for (const row of data?.awaiting_collection ?? []) {
      map.set(row.patient, [...(map.get(row.patient) ?? []), row]);
    }
    return [...map.entries()];
  }, [data]);

  if (denied) {
    return (
      <div className="mx-auto w-full max-w-3xl p-4 sm:p-6">
        <Card>
          <EmptyState
            title="The laboratory worklist is not shown to your role."
            hint="Ask whoever administers Curavia here if you need it."
          />
        </Card>
      </div>
    );
  }

  const counts = data?.counts;

  return (
    <div className="mx-auto w-full max-w-7xl space-y-5 p-4 sm:p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <SectionTitle>Laboratory worklist</SectionTitle>
          <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
            {me?.organisation?.name ?? "This hospital"} — what has to be drawn, what is on its
            way, and what the bench is working on.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Badge tone={STATE_TONE[state]}>{STATE_LABEL[state]}</Badge>
          {staleSeconds !== null && (
            <span
              className={cn(
                "text-xs",
                isStale
                  ? "font-semibold text-critical"
                  : "text-slate-500 dark:text-slate-400",
              )}
            >
              {isStale ? "Last updated " : "Updated "}
              {staleSeconds < 60
                ? `${staleSeconds}s ago`
                : `${Math.floor(staleSeconds / 60)} min ago`}
            </span>
          )}
          <Button size="sm" onClick={reload}>
            Refresh
          </Button>
        </div>
      </div>

      {error && (
        <Card className="border-l-4 border-critical p-3">
          <p className="flex items-start gap-2 text-sm text-critical-ink dark:text-critical">
            <IconWarning className="mt-0.5 size-4 shrink-0" />
            <span>{error}</span>
          </p>
        </Card>
      )}

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
        {/* The tile counts tests and the list below counts people, so the
         * tile says which is which. Without it "5" above a list of four
         * names reads as a bug. */}
        <Stat
          label="To collect"
          value={String(counts?.awaiting_collection ?? 0)}
          sub={collectSub(counts?.awaiting_collection ?? 0, byPatient.length, counts?.redraws ?? 0)}
          tone={counts?.awaiting_collection ? "warning" : "stable"}
        />
        <Stat label="On the way" value={String(counts?.in_transit ?? 0)} tone="info" />
        <Stat label="At the laboratory" value={String(counts?.in_laboratory ?? 0)} tone="info" />
        {/* Its own tile rather than folded into "At the laboratory": these
         * are finished on the bench and waiting on a person who is not at
         * the bench, which is a different thing to be two hours old. */}
        <Stat
          label="To check"
          value={String(counts?.awaiting_verification ?? 0)}
          sub={counts?.awaiting_verification ? "waiting for a supervisor" : undefined}
          tone={counts?.awaiting_verification ? "warning" : "stable"}
        />
        <Stat
          label="Past due"
          value={String(counts?.overdue ?? 0)}
          tone={counts?.overdue ? "critical" : "stable"}
        />
      </div>

      <div
        role="tablist"
        aria-label="Worklist sections"
        className="flex gap-1 overflow-x-auto rounded-[var(--radius-card)] bg-slate-100 p-1 dark:bg-slate-900"
      >
        {TABS.map((entry) => (
          <button
            key={entry.key}
            type="button"
            role="tab"
            aria-selected={tab === entry.key}
            onClick={() => setTab(entry.key)}
            className={cn(
              "min-h-10 flex-1 rounded-[var(--radius-control)] px-3 text-sm font-semibold whitespace-nowrap",
              tab === entry.key
                ? "bg-white text-slate-900 shadow-sm dark:bg-slate-800 dark:text-white"
                : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white",
            )}
          >
            <span className="hidden sm:inline">{entry.label}</span>
            <span className="sm:hidden">{entry.short}</span>
          </button>
        ))}
      </div>

      {tab === "collect" && (
        <Card>
          <CardHeader title="Waiting for a sample" count={byPatient.length} />
          {byPatient.length === 0 ? (
            <EmptyState
              title="Nothing to draw."
              hint="Tests appear here the moment a doctor signs the order."
            />
          ) : (
            <ul className="divide-y divide-slate-200 dark:divide-slate-800">
              {byPatient.map(([patientId, rows]) => (
                <CollectionRow
                  key={patientId}
                  rows={rows}
                  mayCollect={data?.may_collect ?? false}
                  open={drawing === patientId}
                  onToggle={() => setDrawing(drawing === patientId ? null : patientId)}
                  onDone={() => {
                    setDrawing(null);
                    setError("");
                    reload();
                  }}
                  onError={setError}
                />
              ))}
            </ul>
          )}
        </Card>
      )}

      {tab === "inbox" && (
        <Card>
          <CardHeader title="Drawn, not yet received" count={data?.in_transit.length} />
          {(data?.in_transit.length ?? 0) === 0 ? (
            <EmptyState
              title="No tubes on the way."
              hint="A sample appears here as soon as it is collected on a ward."
            />
          ) : (
            <ul className="divide-y divide-slate-200 dark:divide-slate-800">
              {data?.in_transit.map((sample) => (
                <InboxRow
                  key={sample.id}
                  sample={sample}
                  mayReceive={data.may_receive}
                  mayPrint={data.may_collect}
                  onReceive={() => {
                    setError("");
                    void lab
                      .receive(sample.id)
                      .then(reload)
                      .catch((exc: unknown) => setError(messageFrom(exc)));
                  }}
                  onReject={() => setRejecting(sample)}
                  onError={setError}
                />
              ))}
            </ul>
          )}
        </Card>
      )}

      {tab === "bench" && (
        <Card>
          <CardHeader title="At the laboratory" count={data?.in_laboratory.length} />
          {(data?.in_laboratory.length ?? 0) === 0 ? (
            <EmptyState
              title="Nothing on the bench."
              hint="Tests appear here once their tube has been booked in."
            />
          ) : (
            <ul className="divide-y divide-slate-200 dark:divide-slate-800">
              {data?.in_laboratory.map((row) => (
                <BenchRow
                  key={row.id}
                  row={row}
                  action={data.may_enter_results ? "Enter results" : ""}
                  onOpen={() => setResulting(row)}
                />
              ))}
            </ul>
          )}
        </Card>
      )}

      {tab === "check" && (
        <Card>
          <CardHeader
            title="Typed up, not yet released"
            count={data?.awaiting_verification.length}
          />
          {(data?.awaiting_verification.length ?? 0) === 0 ? (
            <EmptyState
              title="Nothing waiting to be checked."
              hint="A test arrives here once every number on it has been typed."
            />
          ) : (
            <ul className="divide-y divide-slate-200 dark:divide-slate-800">
              {data?.awaiting_verification.map((row) => (
                <BenchRow
                  key={row.id}
                  row={row}
                  action={
                    data.may_verify_results
                      ? "Check and release"
                      : data.may_enter_results
                        ? "Open"
                        : ""
                  }
                  onOpen={() => setResulting(row)}
                />
              ))}
            </ul>
          )}
        </Card>
      )}

      {tab === "rejected" && (
        <Card>
          <CardHeader title="Rejection log" count={data?.rejections.length} />
          {(data?.rejections.length ?? 0) === 0 ? (
            <EmptyState
              title="No rejections."
              hint="The pattern over a month is what this list is for."
            />
          ) : (
            <ul className="divide-y divide-slate-200 dark:divide-slate-800">
              {data?.rejections.map((sample) => (
                <RejectionRow key={sample.id} sample={sample} />
              ))}
            </ul>
          )}
        </Card>
      )}

      {resulting && (
        <ResultDialog
          row={resulting}
          onClose={() => setResulting(null)}
          onSaved={() => {
            setError("");
            reload();
          }}
          onError={setError}
        />
      )}

      {rejecting && (
        <RejectDialog
          sample={rejecting}
          onClose={() => setRejecting(null)}
          onDone={() => {
            setRejecting(null);
            setError("");
            reload();
          }}
          onError={setError}
        />
      )}
    </div>
  );
}

// --------------------------------------------------------------------------
// The collection list
// --------------------------------------------------------------------------

function CollectionRow({
  rows,
  mayCollect,
  open,
  onToggle,
  onDone,
  onError,
}: {
  rows: LabRequestRow[];
  mayCollect: boolean;
  open: boolean;
  onToggle: () => void;
  onDone: () => void;
  onError: (message: string) => void;
}) {
  // The answer is stored with the patient it is about, rather than cleared
  // and refilled. Two people are opened one after the other on a slow phone
  // and the first reply can land second; tying the tubes to a patient means
  // a late answer for somebody else is ignored instead of being drawn under
  // the wrong name.
  const [loaded, setLoaded] = useState<{ patient: string; tubes: Tube[] } | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const first = rows[0];
  const patientId = first?.patient ?? "";

  // Every hook before the early return below: React matches hooks up by the
  // order they are called in, so a render that skipped one would shift the
  // state of every hook after it.
  useEffect(() => {
    if (!open || !patientId) return;
    void lab
      .tubesFor(patientId)
      .then((rows_) => setLoaded({ patient: patientId, tubes: rows_ }))
      .catch(() => setLoaded({ patient: patientId, tubes: [] }));
  }, [open, patientId]);

  if (!first) return null;

  const tubes = loaded && loaded.patient === patientId ? loaded.tubes : null;

  const redraws = rows.filter((row) => row.rejection_count > 0);
  const late = rows.filter((row) => row.overdue);

  const collect = () => {
    setBusy(true);
    void lab
      .collect({ requests: rows.map((row) => row.id), note })
      .then(async ({ samples }) => {
        // Straight to the labels: the tube has to be labelled at the
        // bedside, before the nurse walks away from the patient.
        await openLabels(samples.map((sample) => sample.accession));
        onDone();
      })
      .catch((exc: unknown) => onError(messageFrom(exc)))
      .finally(() => setBusy(false));
  };

  return (
    <li className="px-4 py-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="flex flex-wrap items-center gap-2 font-semibold text-slate-900 dark:text-white">
            {first.patient_name}
            <span className="numeric text-xs font-normal text-slate-500 dark:text-slate-400">
              {first.mrn}
            </span>
            {redraws.length > 0 && <Badge tone="warning">Redraw</Badge>}
            {late.length > 0 && <Badge tone="critical">Past due</Badge>}
          </p>
          <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
            {rows.map((row) => row.code).join(", ")}
            {" — "}
            {tubeCount(rows)}
          </p>
        </div>
        <Button size="sm" variant={open ? "secondary" : "primary"} onClick={onToggle}>
          {open ? "Close" : "Collect"}
        </Button>
      </div>

      {open && (
        <div className="mt-3 space-y-3 rounded-[var(--radius-card)] bg-slate-50 p-3 dark:bg-slate-950/40">
          {tubes === null ? (
            <p className="text-sm text-slate-500 dark:text-slate-400">Working out the tubes…</p>
          ) : (
            <ol className="space-y-2">
              {tubes.map((tube, index) => (
                <li
                  key={tube.specimen}
                  className="flex items-start gap-3 rounded-[var(--radius-control)] bg-white p-3 ring-1 ring-slate-200 dark:bg-slate-900 dark:ring-slate-800"
                >
                  <span className="numeric mt-0.5 inline-flex size-6 shrink-0 items-center justify-center rounded-full bg-brand-100 text-xs font-bold text-brand-800 dark:bg-brand-900 dark:text-brand-100">
                    {index + 1}
                  </span>
                  <span className="min-w-0">
                    <span className="block font-semibold text-slate-900 dark:text-white">
                      {tube.specimen_label}
                    </span>
                    {tube.container && (
                      <span className="block text-sm text-slate-600 dark:text-slate-400">
                        {tube.container}
                      </span>
                    )}
                    <span className="block text-xs text-slate-500 dark:text-slate-400">
                      {tube.panels.map((panel) => panel.code).join(", ")}
                    </span>
                  </span>
                </li>
              ))}
            </ol>
          )}

          {rows.some((row) => row.is_send_out) && (
            <p className="text-xs text-slate-500 dark:text-slate-400">
              One of these is sent away to another laboratory.
            </p>
          )}

          <Field label="Note for the laboratory" hint="Optional. Difficult draw, on a drip, fasting.">
            <input
              className={inputClass}
              value={note}
              onChange={(event) => setNote(event.target.value)}
              maxLength={300}
            />
          </Field>

          {mayCollect ? (
            <Button variant="primary" onClick={collect} disabled={busy || tubes === null}>
              <IconTube className="size-4" />
              {busy ? "Recording…" : `Collected — print ${tubes?.length ?? 0} label${(tubes?.length ?? 0) === 1 ? "" : "s"}`}
            </Button>
          ) : (
            <p className="text-sm text-slate-500 dark:text-slate-400">
              Your role does not collect samples.
            </p>
          )}
        </div>
      )}
    </li>
  );
}

// --------------------------------------------------------------------------
// The laboratory's inbox
// --------------------------------------------------------------------------

function InboxRow({
  sample,
  mayReceive,
  mayPrint,
  onReceive,
  onReject,
  onError,
}: {
  sample: Sample;
  mayReceive: boolean;
  mayPrint: boolean;
  onReceive: () => void;
  onReject: () => void;
  onError: (message: string) => void;
}) {
  return (
    <li className="px-4 py-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="flex flex-wrap items-center gap-2">
            <span className="numeric font-bold text-slate-900 dark:text-white">
              {sample.accession}
            </span>
            {sample.replaces && <Badge tone="warning">Replaces {sample.replaces}</Badge>}
          </p>
          <p className="mt-0.5 text-sm font-semibold text-slate-800 dark:text-slate-100">
            {sample.patient_name}{" "}
            <span className="numeric text-xs font-normal text-slate-500 dark:text-slate-400">
              {sample.mrn}
            </span>
          </p>
          <p className="text-sm text-slate-600 dark:text-slate-400">
            {sample.specimen_label}
            {sample.container ? ` — ${sample.container}` : ""} · {sample.panel_names}
          </p>
          {sample.collection_note && (
            <p className="mt-1 text-xs text-slate-500 italic dark:text-slate-400">
              “{sample.collection_note}”
            </p>
          )}
        </div>
        <div className="flex flex-wrap gap-2">
          {mayPrint && (
            <Button
              size="sm"
              onClick={() => {
                void openLabels([sample.accession]).catch((exc: unknown) =>
                  onError(messageFrom(exc)),
                );
              }}
            >
              Label
            </Button>
          )}
          {mayReceive ? (
            <>
              <Button size="sm" variant="primary" onClick={onReceive}>
                Receive
              </Button>
              <Button size="sm" variant="danger" onClick={onReject}>
                Reject
              </Button>
            </>
          ) : (
            <span className="self-center text-xs text-slate-500 dark:text-slate-400">
              The laboratory receives this
            </span>
          )}
        </div>
      </div>
    </li>
  );
}

// --------------------------------------------------------------------------
// The bench, and the log
// --------------------------------------------------------------------------

/**
 * One test, on the bench or waiting to be released.
 *
 * One component for both lanes because the row is the same row: the same
 * patient, the same panel, the same promise to the ward. What differs is the
 * button, so the button is a prop - and an empty `action` means this role
 * may look but not act, which is the doctor's view of both lanes.
 */
function BenchRow({
  row,
  action,
  onOpen,
}: {
  row: LabRequestRow;
  action: string;
  onOpen: () => void;
}) {
  return (
    <li className="flex flex-wrap items-start justify-between gap-3 px-4 py-3">
      <div className="min-w-0">
        <p className="flex flex-wrap items-center gap-2 font-semibold text-slate-900 dark:text-white">
          {row.code}
          <span className="font-normal text-slate-600 dark:text-slate-400">{row.name}</span>
          {row.priority !== "routine" && (
            <Badge tone={PRIORITY_TONE[row.priority] ?? "neutral"}>
              {PRIORITY_LABEL[row.priority] ?? row.priority}
            </Badge>
          )}
          {row.overdue && <Badge tone="critical">{lateLabel(row.minutes_late)}</Badge>}
        </p>
        <p className="mt-0.5 text-sm text-slate-600 dark:text-slate-400">
          {row.patient_name}{" "}
          <span className="numeric text-xs">{row.mrn}</span>
          {row.accession && <span className="numeric"> · {row.accession}</span>}
        </p>
      </div>
      <div className="flex items-center gap-2">
        <Badge
          tone={
            row.status === "resulted"
              ? "warning"
              : row.status === "in_progress"
                ? "info"
                : "neutral"
          }
        >
          {row.status_label}
        </Badge>
        {action !== "" && (
          <Button size="sm" variant="primary" onClick={onOpen}>
            {action}
          </Button>
        )}
      </div>
    </li>
  );
}

function RejectionRow({ sample }: { sample: Sample }) {
  const serious = SERIOUS_REJECTIONS.includes(sample.rejection_reason as RejectionReason);
  return (
    <li className="px-4 py-3">
      <p className="flex flex-wrap items-center gap-2">
        <span className="numeric font-bold text-slate-900 dark:text-white">{sample.accession}</span>
        <Badge tone={serious ? "critical" : "warning"}>{sample.rejection}</Badge>
      </p>
      <p className="mt-0.5 text-sm text-slate-600 dark:text-slate-400">
        {sample.patient_name} · {sample.panel_names} · {sample.specimen_label}
      </p>
      {serious && (
        <p className="mt-1 flex items-start gap-1.5 text-xs font-semibold text-critical-ink dark:text-critical">
          <IconWarning className="mt-0.5 size-3.5 shrink-0" />
          A mis-identified sample. The ward has to be told, not just the tube redrawn.
        </p>
      )}
    </li>
  );
}

// --------------------------------------------------------------------------
// Entering results
// --------------------------------------------------------------------------

/**
 * One test's numbers: typing them, releasing them, and replacing them.
 *
 * One dialogue rather than three, because they are three things done to the
 * same eight numbers and a supervisor releasing a report has to be looking
 * at exactly what the bench typed. A separate "verify" screen would be a
 * second rendering of the same values, and the two would differ the first
 * time one of them was changed.
 *
 * Five things about its shape are deliberate.
 *
 * **The reference band sits beside the box, not behind a tooltip.** A
 * scientist should not have to remember that a newborn's haemoglobin band is
 * not an adult's; the server has already worked out which band applies to
 * this patient, so the screen shows it.
 *
 * **Nothing is flagged until it is saved.** Flagging as you type would need
 * the ranges in the browser, which means two implementations of the rule
 * that decides whether a potassium is critical. There is one, on the server,
 * and the form re-reads itself from the save.
 *
 * **A critical result is announced on the form, not only in a badge.** The
 * person who typed it is the person who knows the tube is real, and they are
 * told plainly that the ordering doctor has been alerted - so they neither go
 * looking for somebody to ring nor assume nobody was told.
 *
 * **Checking your own work is refused before it is attempted.** The form
 * arrives knowing whether this person entered these numbers and whether
 * anybody else at the branch could release them, so the button says what
 * will happen instead of failing when pressed. The server decides again
 * either way.
 *
 * **An amendment looks like what it is.** The old value stays on screen,
 * struck through with the reason beside it, because the doctor reading this
 * tomorrow needs to know a number changed - not to find a tidy report that
 * happens to disagree with the one they acted on.
 */
function ResultDialog({
  row,
  onClose,
  onSaved,
  onError,
}: {
  row: LabRequestRow;
  onClose: () => void;
  onSaved: () => void;
  onError: (message: string) => void;
}) {
  const [form, setForm] = useState<ResultForm | null>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  const [note, setNote] = useState("");
  const [releaseNote, setReleaseNote] = useState("");
  const [reason, setReason] = useState("");
  const [amending, setAmending] = useState(false);
  /** Ticked by a lone supervisor agreeing to release their own work. */
  const [confirmSelf, setConfirmSelf] = useState(false);
  const [busy, setBusy] = useState(false);
  const [justSaved, setJustSaved] = useState(false);
  const [justReleased, setJustReleased] = useState(false);

  /**
   * Take a form from the server and make it the state of this screen.
   *
   * Every call that writes answers with the whole form, so this is the only
   * place the boxes are filled. Patching them from what was typed would let
   * the screen disagree with the record it has just written.
   */
  const load = useCallback((loaded: ResultForm) => {
    setForm(loaded);
    setValues(Object.fromEntries(loaded.analytes.map((item) => [item.id, item.current])));
  }, []);

  useEffect(() => {
    let cancelled = false;
    void lab
      .resultForm(row.id)
      .then((loaded) => {
        if (!cancelled) load(loaded);
      })
      .catch((exc: unknown) => {
        if (!cancelled) onError(messageFrom(exc));
      });
    return () => {
      cancelled = true;
    };
  }, [row.id, onError, load]);

  const save = () => {
    // Only what was actually typed. Sending the empty boxes as well would
    // have the server refuse the whole panel because one analyser has not
    // reported yet, when saving half a panel is ordinary work.
    const filled = Object.fromEntries(
      Object.entries(values).filter(([, value]) => value.trim() !== ""),
    );
    if (Object.keys(filled).length === 0) {
      onError("Type at least one result before saving.");
      return;
    }
    setBusy(true);
    void lab
      .enterResults(row.id, filled, note)
      .then((saved) => {
        load(saved);
        setNote("");
        setJustSaved(true);
        onSaved();
      })
      .catch((exc: unknown) => onError(messageFrom(exc)))
      .finally(() => setBusy(false));
  };

  const release = () => {
    setBusy(true);
    void lab
      .verifyResults(row.id, releaseNote, confirmSelf)
      .then((saved) => {
        load(saved);
        setReleaseNote("");
        setConfirmSelf(false);
        setJustReleased(true);
        onSaved();
      })
      .catch((exc: unknown) => onError(messageFrom(exc)))
      .finally(() => setBusy(false));
  };

  /**
   * Open the released report in a tab, where the print dialogue is the
   * browser's own.
   *
   * Only offered once the report is released: the server answers 409 for
   * anything else, and a button that is there to be refused teaches the
   * ward that the laboratory's screens are unreliable rather than that an
   * unchecked report is not a report.
   */
  const print = () => {
    setBusy(true);
    void openReport(row.id)
      .catch((exc: unknown) => onError(messageFrom(exc)))
      .finally(() => setBusy(false));
  };

  const saveAmendment = () => {
    // Only what differs from what is on the report. The server skips
    // unchanged values too, but asking it to version "180 became 180" and
    // then being told there was nothing to do is a worse way to find out.
    const onReport = new Map((form?.analytes ?? []).map((item) => [item.id, item.current]));
    const changed = Object.fromEntries(
      Object.entries(values).filter(
        ([id, value]) => value.trim() !== "" && value.trim() !== onReport.get(id),
      ),
    );
    if (Object.keys(changed).length === 0) {
      onError("Change a value before saving the amendment.");
      return;
    }
    if (reason.trim() === "") {
      onError("Say what is being corrected and why.");
      return;
    }
    setBusy(true);
    void lab
      .amendResults(row.id, changed, reason)
      .then((saved) => {
        load(saved);
        setReason("");
        setAmending(false);
        onSaved();
      })
      .catch((exc: unknown) => onError(messageFrom(exc)))
      .finally(() => setBusy(false));
  };

  const criticals = (form?.results ?? []).filter((result) =>
    CRITICAL_FLAGS.includes(result.flag_level),
  );
  const blocked = form?.self_verification.blocked ?? false;
  const overridable = form?.self_verification.override_available ?? false;
  const mayPressRelease = (form?.may_verify ?? false) && (!blocked || (overridable && confirmSelf));
  const editable = amending || (form?.may_enter ?? false);
  const released = Boolean(form?.verification.verified_at);

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-slate-950/50 p-0 sm:items-center sm:p-6">
      <Card className="max-h-[90vh] w-full max-w-2xl overflow-y-auto">
        <CardHeader
          title={
            row.accession
              ? `${row.code} - ${row.patient_name} - ${row.accession}`
              : `${row.code} - ${row.patient_name}`
          }
        />

        {form === null ? (
          <p className="px-4 py-6 text-sm text-slate-500 dark:text-slate-400">
            Opening the form&hellip;
          </p>
        ) : (
          <div className="space-y-4 px-4 pb-4">
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone={form.status === "verified" ? "stable" : "warning"}>
                {form.status_label}
              </Badge>
              {form.verification.amendment_count > 0 && (
                <Badge tone="critical">
                  Amended {form.verification.amendment_count}{" "}
                  {form.verification.amendment_count === 1 ? "time" : "times"}
                </Badge>
              )}
            </div>

            {form.verification.verified_at !== null && (
              <div className="rounded-[var(--radius-card)] bg-slate-50 p-3 dark:bg-slate-950/40">
                <p className="text-sm text-slate-700 dark:text-slate-300">
                  Released by{" "}
                  <span className="font-semibold">
                    {form.verification.verified_by_name || "the laboratory"}
                  </span>{" "}
                  on {new Date(form.verification.verified_at).toLocaleString()}.
                </p>
                {form.verification.note && (
                  <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
                    {form.verification.note}
                  </p>
                )}
                {/* Said out loud on the report rather than left in an audit
                 * log. A single-handed release is not misconduct, but the
                 * next person to read this is entitled to know. */}
                {form.verification.self_verified && (
                  <p className="mt-1 flex items-start gap-1.5 text-xs font-semibold text-warning-ink dark:text-warning">
                    <IconWarning className="mt-0.5 size-3.5 shrink-0" />
                    Released by the person who entered it.{" "}
                    {form.verification.self_verified_reason}
                  </p>
                )}
              </div>
            )}

            {justReleased && (
              <div className="rounded-[var(--radius-card)] bg-stable-soft p-3 ring-1 ring-stable/40 dark:bg-stable/15">
                <p className="text-sm font-semibold text-stable-ink dark:text-stable">
                  Released. The ward can read this report now.
                </p>
              </div>
            )}

            {justSaved && criticals.length > 0 && (
              <div className="rounded-[var(--radius-card)] bg-critical-soft p-3 ring-1 ring-critical/40 dark:bg-critical/15">
                <p className="flex items-start gap-1.5 text-sm font-semibold text-critical-ink dark:text-critical">
                  <IconWarning className="mt-0.5 size-4 shrink-0" />
                  {criticals.length === 1
                    ? "A critical result. The doctor who ordered it has been alerted."
                    : `${criticals.length} critical results. The doctor who ordered them has been alerted.`}
                </p>
                <p className="mt-1 text-xs text-critical-ink/80 dark:text-critical/80">
                  They were told before a supervisor checked these, which is why the alert says
                  so. Ring the ward as well if you cannot see it acknowledged.
                </p>
              </div>
            )}

            <ul className="space-y-2">
              {form.analytes.map((analyte) => (
                <AnalyteBox
                  key={analyte.id}
                  analyte={analyte}
                  value={values[analyte.id] ?? ""}
                  result={form.results.find((item) => item.analyte === analyte.id)}
                  disabled={!editable || busy}
                  onChange={(next) => {
                    setJustSaved(false);
                    setValues((held) => ({ ...held, [analyte.id]: next }));
                  }}
                />
              ))}
            </ul>

            {form.may_enter && !amending && (
              <Field
                label="Note for the report"
                hint="Optional. Haemolysed sample, repeat run, and so on."
              >
                <input
                  className={inputClass}
                  value={note}
                  maxLength={300}
                  onChange={(event) => setNote(event.target.value)}
                />
              </Field>
            )}

            {amending && (
              <Field
                label="What is being corrected, and why"
                hint="Printed on the amended report and sent to the doctor who ordered it."
              >
                <input
                  className={inputClass}
                  value={reason}
                  maxLength={300}
                  placeholder="Run on the wrong dilution; repeated."
                  onChange={(event) => setReason(event.target.value)}
                />
              </Field>
            )}

            {form.may_verify && blocked && (
              <div
                className={cn(
                  "rounded-[var(--radius-card)] p-3 ring-1",
                  overridable
                    ? "bg-warning-soft ring-warning/40 dark:bg-warning/15"
                    : "bg-critical-soft ring-critical/40 dark:bg-critical/15",
                )}
              >
                <p
                  className={cn(
                    "flex items-start gap-1.5 text-sm font-semibold",
                    overridable
                      ? "text-warning-ink dark:text-warning"
                      : "text-critical-ink dark:text-critical",
                  )}
                >
                  <IconWarning className="mt-0.5 size-4 shrink-0" />
                  {form.self_verification.message}
                </p>
                {overridable && (
                  <label className="mt-2 flex items-start gap-2 text-sm text-warning-ink dark:text-warning">
                    <input
                      type="checkbox"
                      className="mt-0.5 size-4"
                      checked={confirmSelf}
                      disabled={busy}
                      onChange={(event) => setConfirmSelf(event.target.checked)}
                    />
                    <span>
                      I am releasing results I entered myself, because there is no other
                      supervisor here to check them.
                    </span>
                  </label>
                )}
              </div>
            )}

            {form.may_verify && !blocked && (
              <Field label="Note on release" hint="Optional. Seen by anyone reading the report.">
                <input
                  className={inputClass}
                  value={releaseNote}
                  maxLength={300}
                  onChange={(event) => setReleaseNote(event.target.value)}
                />
              </Field>
            )}

            <div className="flex flex-wrap justify-end gap-2">
              <Button
                variant="secondary"
                onClick={amending ? () => setAmending(false) : onClose}
                disabled={busy}
              >
                {amending ? "Cancel amendment" : "Close"}
              </Button>
              {form.may_enter && !amending && (
                <Button variant="primary" onClick={save} disabled={busy}>
                  {busy ? "Saving…" : "Save results"}
                </Button>
              )}
              {form.may_verify && (
                <Button variant="primary" onClick={release} disabled={busy || !mayPressRelease}>
                  {busy ? "Releasing…" : "Release report"}
                </Button>
              )}
              {released && !amending && (
                <Button variant="secondary" onClick={print} disabled={busy}>
                  {busy ? "Opening…" : "Print report"}
                </Button>
              )}
              {form.may_amend && !amending && (
                <Button variant="secondary" onClick={() => setAmending(true)} disabled={busy}>
                  Amend
                </Button>
              )}
              {amending && (
                <Button variant="primary" onClick={saveAmendment} disabled={busy}>
                  {busy ? "Saving…" : "Save amendment"}
                </Button>
              )}
            </div>

            {!editable && !form.may_verify && !form.may_amend && (
              <p className="text-sm text-slate-500 dark:text-slate-400">
                {form.status === "verified"
                  ? "This report has been released. Correcting a number now needs an amendment, which only a supervisor can make."
                  : "Your role can read these results but not enter them."}
              </p>
            )}
          </div>
        )}
      </Card>
    </div>
  );
}

/** One analyte: the box, the band it is judged against, and the last verdict. */
function AnalyteBox({
  analyte,
  value,
  result,
  disabled,
  onChange,
}: {
  analyte: AnalyteForm;
  value: string;
  result: LabResult | undefined;
  disabled: boolean;
  onChange: (next: string) => void;
}) {
  const flagged = result !== undefined && result.flag_level !== "unknown";
  return (
    <li className="rounded-[var(--radius-control)] bg-slate-50 p-3 dark:bg-slate-950/40">
      <div className="flex flex-wrap items-end gap-3">
        <div className="min-w-0 flex-1">
          <label
            className="block text-sm font-semibold text-slate-900 dark:text-white"
            htmlFor={`analyte-${analyte.id}`}
          >
            {analyte.name}
            {analyte.unit && (
              <span className="ml-1 font-normal text-slate-500 dark:text-slate-400">
                ({analyte.unit})
              </span>
            )}
          </label>
          <p className="numeric mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            {analyte.range_label || "No reference range set for this patient"}
          </p>
        </div>

        {analyte.value_type === "coded" && analyte.options.length > 0 ? (
          <select
            id={`analyte-${analyte.id}`}
            className={cn(inputClass, "w-40")}
            value={value}
            disabled={disabled}
            onChange={(event) => onChange(event.target.value)}
          >
            <option value="">&mdash;</option>
            {analyte.options.map((option) => (
              <option key={option} value={option}>
                {option}
              </option>
            ))}
          </select>
        ) : (
          <input
            id={`analyte-${analyte.id}`}
            className={cn(inputClass, "numeric w-32")}
            // "decimal" rather than "numeric": a phone keypad with a decimal
            // point, which half of these values need.
            inputMode={analyte.value_type === "numeric" ? "decimal" : "text"}
            value={value}
            disabled={disabled}
            onChange={(event) => onChange(event.target.value)}
          />
        )}

        {flagged && result !== undefined && (
          <Badge tone={FLAG_TONE[result.flag_level]}>
            {result.flag_marker || result.flag_level}
          </Badge>
        )}
      </div>

      {result !== undefined && result.history.length > 0 && (
        <ol className="mt-2 space-y-1 border-t border-slate-200 pt-2 dark:border-slate-800">
          {result.history.map((version) => (
            <SupersededValue key={version.id} version={version} />
          ))}
        </ol>
      )}
    </li>
  );
}

/**
 * What this analyte used to say.
 *
 * Struck through rather than hidden behind a "history" link. A doctor who
 * prescribed against the old number has to see that it was the old number,
 * and a link is a thing nobody clicks.
 */
function SupersededValue({ version }: { version: ResultVersion }) {
  return (
    <li className="text-xs text-slate-500 dark:text-slate-400">
      <span className="numeric line-through">
        {version.value} {version.unit}
      </span>{" "}
      {version.flag_marker && <span className="font-semibold">{version.flag_marker}</span>}{" "}
      <span>
        &mdash; version {version.version}, entered by{" "}
        {version.entered_by_name || "the laboratory"}. Replaced by{" "}
        {version.superseded_by_name || "the laboratory"} on{" "}
        {new Date(version.superseded_at).toLocaleString()}: {version.reason}
      </span>
    </li>
  );
}

// --------------------------------------------------------------------------
// Rejecting
// --------------------------------------------------------------------------

function RejectDialog({
  sample,
  onClose,
  onDone,
  onError,
}: {
  sample: Sample;
  onClose: () => void;
  onDone: () => void;
  onError: (message: string) => void;
}) {
  const [reason, setReason] = useState<RejectionReason | "">("");
  const [note, setNote] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);

  const serious = reason !== "" && SERIOUS_REJECTIONS.includes(reason);
  const needsNote = reason === "other";
  const blocked =
    reason === "" || (needsNote && !note.trim()) || (serious && !confirmed) || busy;

  const submit = () => {
    if (reason === "") return;
    setBusy(true);
    void lab
      .reject(sample.id, reason, note)
      .then(onDone)
      .catch((exc: unknown) => onError(messageFrom(exc)))
      .finally(() => setBusy(false));
  };

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-slate-950/50 p-0 sm:items-center sm:p-6">
      <Card className="max-h-[90vh] w-full max-w-lg overflow-y-auto">
        <CardHeader title={`Reject ${sample.accession}`} />
        <div className="space-y-4 p-4">
          <p className="text-sm text-slate-600 dark:text-slate-400">
            {sample.patient_name} · {sample.panel_names}. The tests go back on the collection
            list and the ward will see that this is a second attempt.
          </p>

          <Field label="Why" hint="Chosen from this list so the pattern over a month can be read.">
            <select
              className={inputClass}
              value={reason}
              onChange={(event) => {
                setReason(event.target.value as RejectionReason | "");
                setConfirmed(false);
              }}
            >
              <option value="">Choose a reason…</option>
              {REJECTION_REASONS.map((entry) => (
                <option key={entry.value} value={entry.value}>
                  {entry.label}
                </option>
              ))}
            </select>
          </Field>

          <Field
            label="Note"
            hint={needsNote ? "Required: say what was wrong with it." : "Optional."}
          >
            <input
              className={inputClass}
              value={note}
              onChange={(event) => setNote(event.target.value)}
              maxLength={300}
            />
          </Field>

          {serious && (
            <label className="flex items-start gap-2 rounded-[var(--radius-control)] bg-critical-soft p-3 text-sm dark:bg-critical/15">
              <input
                type="checkbox"
                className="mt-0.5 size-4"
                checked={confirmed}
                onChange={(event) => setConfirmed(event.target.checked)}
              />
              <span className="text-critical-ink dark:text-critical">
                This is a patient-identification error, not a spoiled tube. I will tell the ward
                that drew it.
              </span>
            </label>
          )}

          <div className="flex flex-wrap justify-end gap-2">
            <Button onClick={onClose}>Cancel</Button>
            <Button variant="danger" onClick={submit} disabled={blocked}>
              {busy ? "Rejecting…" : "Reject the sample"}
            </Button>
          </div>
        </div>
      </Card>
    </div>
  );
}

// --------------------------------------------------------------------------
// Helpers
// --------------------------------------------------------------------------

/**
 * Open the labels in a new tab, so the print dialogue is the browser's own.
 *
 * Fetched as a blob rather than linked, because the endpoint is behind the
 * bearer token and a plain navigation does not carry it. The object URL is
 * revoked on a timer: revoking it immediately cancels the load in the tab
 * that was just opened, and holding it forever leaks the PDF — which carries
 * a patient's name — into the tab's memory for as long as the app is open.
 */
/** The released report, opened the same way and revoked on the same timer. */
async function openReport(requestId: string): Promise<void> {
  const blob = await lab.reportPdf(requestId);
  const url = URL.createObjectURL(blob);
  window.open(url, "_blank", "noopener");
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

async function openLabels(accessions: string[]): Promise<void> {
  const blob = await lab.labels(accessions);
  const url = URL.createObjectURL(blob);
  window.open(url, "_blank", "noopener");
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

/** "5 tests · 4 patients · 1 to redraw", or as much of it as applies. */
function collectSub(tests: number, patients: number, redraws: number): string | undefined {
  if (tests === 0) return undefined;
  const parts = [`${patients} patient${patients === 1 ? "" : "s"}`];
  if (redraws) parts.push(`${redraws} to redraw`);
  return parts.join(" · ");
}

/** "Two tubes: EDTA, plain" is the server's job; this is just the count. */
function tubeCount(rows: LabRequestRow[]): string {
  const specimens = new Set(rows.map((row) => row.specimen));
  const n = specimens.size;
  return `${n} tube${n === 1 ? "" : "s"}`;
}

function lateLabel(minutes: number): string {
  if (minutes < 60) return `${minutes} min late`;
  const hours = Math.floor(minutes / 60);
  return `${hours} h late`;
}

function messageFrom(error: unknown): string {
  if (error && typeof error === "object" && "body" in error) {
    const body = (error as { body?: { detail?: string } }).body;
    if (body?.detail) return body.detail;
  }
  return "That did not work. Try again.";
}
