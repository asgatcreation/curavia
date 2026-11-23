/**
 * Things addressed to the signed-in person that they have to acknowledge.
 *
 * Not a notification feed. These are the few events where somebody being
 * told is part of the safety of the thing — the first is a critical
 * laboratory result — so each one is addressed to a named person and stays
 * open until that person says they have seen it.
 *
 * There is no permission to check before calling these: the server filters
 * to the signed-in user, and "mine" needs no role.
 */

import type { ApiClient } from "./client";

export type AlertKind = "critical_result";

export type AlertSeverity = "critical" | "warning" | "info";

export interface Alert {
  id: string;
  kind: AlertKind;
  kind_label: string;
  severity: AlertSeverity;
  severity_label: string;
  /** One line, already written for a person. Print it as it comes. */
  title: string;
  body: string;
  patient: string | null;
  patient_name: string;
  /** Where to take the recipient. Relative, so it survives a host change. */
  route: string;
  raised_at: string;
  acknowledged_at: string | null;
  acknowledgement_note: string;
}

/**
 * What arrives on the websocket when one is raised.
 *
 * Carries the alert's own fields rather than a bare re-read signal, so the
 * bell can speak the first time it rings — a doctor halfway through a
 * consultation should not wait for a round trip to learn what it is.
 */
export interface AlertEvent {
  event: "alert.raised" | "alert.acknowledged";
  alert: {
    id: string;
    kind: AlertKind;
    severity: AlertSeverity;
    title: string;
    body: string;
    route: string;
    patient: string | null;
    raised_at: string;
    acknowledged: boolean;
  };
}

export class AlertsApi {
  constructor(private readonly client: ApiClient) {}

  /** Everything open and addressed to me, worst first. */
  mine(): Promise<Alert[]> {
    return this.client.get<Alert[]>("/alerts/");
  }

  acknowledge(alertId: string, note = ""): Promise<Alert> {
    return this.client.post<Alert>(`/alerts/${alertId}/acknowledge/`, { note });
  }
}
