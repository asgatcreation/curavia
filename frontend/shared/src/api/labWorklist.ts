/**
 * The laboratory worklist: work arriving, blood being drawn, tubes booked in.
 *
 * Three things this side must not decide for itself.
 *
 * **How many tubes.** Ask `tubesFor(patient)`. Whether a full blood count and
 * a packed cell volume share one EDTA tube depends on the specimen recorded
 * on each panel, and a second implementation here would drift from the one
 * on the server the first time a supervisor edited the catalogue.
 *
 * **What is overdue.** `overdue` and `minutes_late` come from the server,
 * computed against its clock. A tablet on a ward with the wrong date must not
 * be the thing that decides a result is late.
 *
 * **Who may do what.** `may_collect` and `may_receive` are there to decide
 * what to draw, not what to allow. The server checks again on every action,
 * and the split matters: a ward may draw and label a sample, but only the
 * laboratory may say it has arrived or that it is unusable.
 */

import type { ApiClient } from "./client";
import type { Specimen } from "./laboratory";

export type SampleStatus = "collected" | "received" | "rejected";

export type RequestStatus =
  | "awaiting"
  | "collected"
  | "received"
  | "in_progress"
  | "resulted"
  | "verified"
  | "cancelled";

/** Why a sample was refused. The server requires one from this list. */
export type RejectionReason =
  | "haemolysed"
  | "clotted"
  | "insufficient"
  | "wrong_container"
  | "unlabelled"
  | "mislabelled"
  | "leaked"
  | "too_old"
  | "contaminated"
  | "wrong_patient"
  | "other";

export interface Sample {
  id: string;
  /** The number on the label and in the barcode: "L26-000147". */
  accession: string;
  patient: string;
  patient_name: string;
  mrn: string;
  specimen: Specimen;
  specimen_label: string;
  container: string;
  /** "FBC, PCV" - what this tube was drawn for, as it was at the time. */
  panel_names: string;
  status: SampleStatus;
  status_label: string;
  collected_at: string;
  collection_note: string;
  received_at: string | null;
  rejected_at: string | null;
  rejection_reason: RejectionReason | "";
  rejection_note: string;
  /** "Clotted - drawn through a 25G needle", formatted by the server. */
  rejection: string;
  /** Needle to bench, in minutes. Null until the sample is received. */
  minutes_in_transit: number | null;
  /** The accession number this tube replaces, where it is a redraw. */
  replaces: string;
  label_print_count: number;
}

export interface LabRequestRow {
  id: string;
  order: string;
  patient: string;
  patient_name: string;
  mrn: string;
  panel: string;
  code: string;
  name: string;
  specimen: Specimen;
  specimen_label: string;
  container: string;
  priority: string;
  status: RequestStatus;
  status_label: string;
  sample: string | null;
  accession: string;
  requested_at: string;
  due_at: string;
  /** Decided by the server. See the note above. */
  overdue: boolean;
  minutes_late: number;
  /** How many tubes have already been rejected for this test. */
  rejection_count: number;
  is_send_out: boolean;
  /** Null until a supervisor has released the report. */
  verified_at: string | null;
  verified_by_name: string;
  /** True when the person who released it had entered one of the numbers. */
  self_verified: boolean;
  amendment_count: number;
}

export interface Tube {
  specimen: Specimen;
  specimen_label: string;
  container: string;
  panels: { id: string; code: string; name: string }[];
}

export interface WorklistCounts {
  awaiting_collection: number;
  /** Tests waiting because a previous tube was rejected. */
  redraws: number;
  in_transit: number;
  in_laboratory: number;
  /** Reports typed up and waiting for a supervisor. */
  awaiting_verification: number;
  overdue: number;
}

export interface Worklist {
  awaiting_collection: LabRequestRow[];
  in_laboratory: LabRequestRow[];
  /** Numbers typed, nobody has stood behind them yet. */
  awaiting_verification: LabRequestRow[];
  /** Tubes drawn but not yet booked in. The laboratory's inbox. */
  in_transit: Sample[];
  rejections: Sample[];
  counts: WorklistCounts;
  may_collect: boolean;
  may_receive: boolean;
  may_enter_results: boolean;
  may_verify_results: boolean;
}

export interface CollectInput {
  /** The request ids being drawn for. One patient only. */
  requests: string[];
  note?: string;
  /** The sample this draw replaces, when redrawing after a rejection. */
  replaces?: string;
}


/**
 * What a value was, once judged against the band that applies to the patient.
 *
 * `unknown` is a real answer: the hospital has not set a range covering this
 * patient, so the number prints with no flag beside it rather than a guessed
 * one. See the server's `laboratory/ranges.py`.
 */
export type FlagLevel =
  | "normal"
  | "low"
  | "high"
  | "critical_low"
  | "critical_high"
  | "abnormal"
  | "critical"
  | "unknown";

export const CRITICAL_FLAGS: FlagLevel[] = ["critical_low", "critical_high", "critical"];

export const ABNORMAL_FLAGS: FlagLevel[] = [
  "low",
  "high",
  "abnormal",
  ...CRITICAL_FLAGS,
];

export interface LabResult {
  id: string;
  analyte: string;
  analyte_code: string;
  analyte_name: string;
  /** Already at the analyte's own precision. Print it, do not reformat it. */
  value: string;
  value_numeric: string | null;
  value_text: string;
  unit: string;
  flag_level: FlagLevel;
  /** "H", "LL", "" - what the report prints in the flag column. */
  flag_marker: string;
  range_label: string;
  note: string;
  entered_at: string;
  entered_by_name: string;
  /** Set when the ordering doctor was told. Null when nobody needed telling. */
  alerted_at: string | null;
  /** One until the report was released and then amended. */
  version: number;
  /** Earlier versions, oldest first. Empty for all but an amended result. */
  history: ResultVersion[];
}

/** What a released number used to say, and why it stopped saying it. */
export interface ResultVersion {
  id: string;
  version: number;
  value: string;
  unit: string;
  flag_level: FlagLevel;
  flag_marker: string;
  range_label: string;
  note: string;
  entered_at: string;
  entered_by_name: string;
  superseded_at: string;
  superseded_by_name: string;
  reason: string;
}

/** One box on the entry form, with the band that applies to this patient. */
export interface AnalyteForm {
  id: string;
  code: string;
  name: string;
  value_type: "numeric" | "text" | "coded";
  unit: string;
  decimal_places: number;
  options: string[];
  range_label: string;
  sort_order: number;
  current: string;
}

/** Who released a report, and anything unusual about how. */
export interface Verification {
  verified_at: string | null;
  verified_by_name: string;
  note: string;
  self_verified: boolean;
  self_verified_reason: string;
  amendment_count: number;
}

/**
 * Whether this caller is about to check their own work.
 *
 * `blocked` means they entered one of these numbers. `override_available`
 * means they are also the only person at this branch who could release it,
 * which is the only case where going ahead is offered. The server decides
 * again on the POST; this is what the screen may say beforehand.
 */
export interface SelfVerification {
  blocked: boolean;
  override_available: boolean;
  message: string;
}

export interface ResultForm {
  request: string;
  patient_name: string;
  patient_sex: string;
  panel_code: string;
  panel_name: string;
  accession: string;
  status: RequestStatus;
  status_label: string;
  may_enter: boolean;
  may_verify: boolean;
  may_amend: boolean;
  self_verification: SelfVerification;
  verification: Verification;
  analytes: AnalyteForm[];
  results: LabResult[];
}

export class LabWorklistApi {
  constructor(private readonly client: ApiClient) {}

  worklist(): Promise<Worklist> {
    return this.client.get<Worklist>("/lab/worklist/");
  }

  /** How many tubes to draw for this patient, and of what. */
  tubesFor(patientId: string): Promise<Tube[]> {
    return this.client.get<Tube[]>(`/lab/worklist/patient/${patientId}/tubes/`);
  }

  /** Draw the tubes. Returns one sample per specimen, numbered. */
  collect(input: CollectInput): Promise<{ samples: Sample[] }> {
    return this.client.post<{ samples: Sample[] }>("/lab/collect/", input);
  }

  receive(sampleId: string): Promise<Sample> {
    return this.client.post<Sample>(`/lab/samples/${sampleId}/receive/`, {});
  }

  reject(sampleId: string, reason: RejectionReason, note = ""): Promise<Sample> {
    return this.client.post<Sample>(`/lab/samples/${sampleId}/reject/`, { reason, note });
  }

  cancelRequest(requestId: string, reason: string): Promise<LabRequestRow> {
    return this.client.post<LabRequestRow>(`/lab/requests/${requestId}/cancel/`, { reason });
  }

  /**
   * The labels for these samples, as a PDF.
   *
   * By accession number rather than row id, so the address is one a
   * scientist can read and check against the tubes in their hand.
   */
  labels(accessions: string[]): Promise<Blob> {
    const query = encodeURIComponent(accessions.join(","));
    return this.client.blob(`/lab/labels.pdf?accessions=${query}`);
  }

  label(sampleId: string): Promise<Blob> {
    return this.client.blob(`/lab/samples/${sampleId}/label.pdf`);
  }

  /** What to fill in for one test, and what is already filled in. */
  resultForm(requestId: string): Promise<ResultForm> {
    return this.client.get<ResultForm>(`/lab/requests/${requestId}/results/`);
  }

  /**
   * Save the numbers. `values` maps analyte id to the value as typed.
   *
   * Answers with the whole form again, flags and status included, so the
   * bench sees a critical result marked as one without a second request.
   */
  enterResults(
    requestId: string,
    values: Record<string, string>,
    note = "",
  ): Promise<ResultForm> {
    return this.client.post<ResultForm>(`/lab/requests/${requestId}/results/enter/`, {
      values,
      note,
    });
  }

  /**
   * Release one report.
   *
   * `releaseWithoutSecondCheck` is the override for a laboratory with one
   * supervisor. Sending it where there is a second one is refused exactly as
   * though it had not been sent: the server asks the staff list, not this.
   *
   * A refusal because the caller entered these numbers comes back as 409
   * with `override_available` in the body. See `SelfVerification`.
   */
  verifyResults(
    requestId: string,
    note = "",
    releaseWithoutSecondCheck = false,
  ): Promise<ResultForm> {
    return this.client.post<ResultForm>(`/lab/requests/${requestId}/results/verify/`, {
      note,
      release_without_second_check: releaseWithoutSecondCheck,
    });
  }

  /**
   * Replace numbers on a released report. The reason is required.
   *
   * `values` maps analyte id to the new value. Anything submitted unchanged
   * is ignored rather than versioned.
   */
  amendResults(
    requestId: string,
    values: Record<string, string>,
    reason: string,
  ): Promise<ResultForm> {
    return this.client.post<ResultForm>(`/lab/requests/${requestId}/results/amend/`, {
      values,
      reason,
    });
  }

  /**
   * The released report, as a PDF on A4.
   *
   * Only for a released report: an unreleased one answers 409, because a
   * printout of unchecked numbers is indistinguishable from a real report
   * the moment it leaves the building. Every fetch counts as a copy.
   */
  reportPdf(requestId: string): Promise<Blob> {
    return this.client.blob(`/lab/requests/${requestId}/report.pdf`);
  }

  /** Every result this patient has, newest first, grouped by test. */
  resultsFor(patientId: string): Promise<ResultForm[]> {
    return this.client.get<ResultForm[]>(`/lab/patients/${patientId}/results/`);
  }
}

/** What the reasons are called on screen. The server holds the same list. */
export const REJECTION_REASONS: { value: RejectionReason; label: string }[] = [
  { value: "haemolysed", label: "Haemolysed" },
  { value: "clotted", label: "Clotted" },
  { value: "insufficient", label: "Not enough sample" },
  { value: "wrong_container", label: "Wrong container" },
  { value: "unlabelled", label: "No label" },
  { value: "mislabelled", label: "Label does not match the request" },
  { value: "leaked", label: "Leaked or broken in transit" },
  { value: "too_old", label: "Too long since collection" },
  { value: "contaminated", label: "Contaminated" },
  { value: "wrong_patient", label: "Taken from the wrong patient" },
  { value: "other", label: "Something else" },
];

/**
 * The two reasons that are a patient-safety matter rather than a redraw.
 *
 * The screen asks for a second confirmation on these, because a tube from
 * the wrong patient means somebody was mis-identified at the bedside and the
 * rejection is the smallest part of what has to happen next.
 */
export const SERIOUS_REJECTIONS: RejectionReason[] = ["wrong_patient", "mislabelled"];
