import { Injectable } from '@angular/core';
import {
  DateAlert,
  DateAlertIn,
  DateAlertList,
  DateAlertPatch,
  DateAlertPreview,
  DateAlertPreviewIn,
  Delivery,
  DeliveryPage,
  ListEventsData,
  NotifyEventPage,
  NotifyTrigger,
  NotifyTriggerList,
  TriggerIn,
  TriggerPatch,
  Webhook,
  WebhookDeliveriesData,
  WebhookIn,
  WebhookList,
  WebhookPatch,
} from './api';
import { addDateAlert } from './api/sdk/addDateAlert.gen';
import { addTrigger } from './api/sdk/addTrigger.gen';
import { addWebhook } from './api/sdk/addWebhook.gen';
import { deleteDateAlert } from './api/sdk/deleteDateAlert.gen';
import { deleteTrigger } from './api/sdk/deleteTrigger.gen';
import { deleteWebhook } from './api/sdk/deleteWebhook.gen';
import { listDateAlerts } from './api/sdk/listDateAlerts.gen';
import { listEvents } from './api/sdk/listEvents.gen';
import { listTriggers } from './api/sdk/listTriggers.gen';
import { listWebhooks } from './api/sdk/listWebhooks.gen';
import { previewDateAlert } from './api/sdk/previewDateAlert.gen';
import { retryDelivery } from './api/sdk/retryDelivery.gen';
import { testWebhook } from './api/sdk/testWebhook.gen';
import { updateDateAlert } from './api/sdk/updateDateAlert.gen';
import { updateTrigger } from './api/sdk/updateTrigger.gen';
import { updateWebhook } from './api/sdk/updateWebhook.gen';
import { webhookDeliveries } from './api/sdk/webhookDeliveries.gen';
import { Change, changeHeaders, unwrap } from './api.service';

/** The filters of `GET /events`. */
export type EventQuery = NonNullable<ListEventsData['query']>;

/** The filters of `GET /webhooks/{code}/deliveries`. */
export type DeliveryQuery = NonNullable<WebhookDeliveriesData['query']>;

/**
 * The calls of the module notify (roadmap 7.2, ADR 0070, ADR 0071): the events, the webhooks and their triggers and
 * deliveries. Only the pages "Events", "Webhooks" and "Triggers" use them, and they load on first use, so this file is not in the
 * first download.
 */
@Injectable({ providedIn: 'root' })
export class NotifyApi {
  /** A page of the events the person reads, newest first. */
  events(query: EventQuery): Promise<NotifyEventPage> {
    return unwrap(() => listEvents({ query }));
  }

  /** The webhooks, by name, with their triggers and the count of their deliveries (administrators). */
  webhooks(): Promise<WebhookList> {
    return unwrap(() => listWebhooks());
  }

  addWebhook(body: WebhookIn, change: Change): Promise<Webhook> {
    return unwrap(() => addWebhook({ body, headers: changeHeaders(change) }));
  }

  updateWebhook(code: string, body: WebhookPatch, change: Change): Promise<Webhook> {
    return unwrap(() => updateWebhook({ path: { code }, body, headers: changeHeaders(change) }));
  }

  removeWebhook(code: string, change: Change): Promise<void> {
    return unwrap(() => deleteWebhook({ path: { code }, headers: changeHeaders(change) })).then(() => undefined);
  }

  /** Queue a test call (one event test.ping); the job worker sends it within about a minute. */
  testWebhook(code: string, change: Change): Promise<Delivery> {
    return unwrap(() => testWebhook({ path: { code }, headers: changeHeaders(change) }));
  }

  deliveries(code: string, query: DeliveryQuery): Promise<DeliveryPage> {
    return unwrap(() => webhookDeliveries({ path: { code }, query }));
  }

  /** Queue again a delivery that failed. */
  retry(code: string, id: number, change: Change): Promise<Delivery> {
    return unwrap(() => retryDelivery({ path: { code }, query: { id }, headers: changeHeaders(change) }));
  }

  /** The triggers, by name (administrators). */
  triggers(): Promise<NotifyTriggerList> {
    return unwrap(() => listTriggers());
  }

  removeTrigger(code: string, change: Change): Promise<void> {
    return unwrap(() => deleteTrigger({ path: { code }, headers: changeHeaders(change) })).then(() => undefined);
  }

  addTrigger(body: TriggerIn, change: Change): Promise<NotifyTrigger> {
    return unwrap(() => addTrigger({ body, headers: changeHeaders(change) }));
  }

  updateTrigger(code: string, body: TriggerPatch, change: Change): Promise<NotifyTrigger> {
    return unwrap(() => updateTrigger({ path: { code }, body, headers: changeHeaders(change) }));
  }

  /** The alerts before a date, by name (administrators; ADR 0076). */
  dateAlerts(): Promise<DateAlertList> {
    return unwrap(() => listDateAlerts());
  }

  addDateAlert(body: DateAlertIn, change: Change): Promise<DateAlert> {
    return unwrap(() => addDateAlert({ body, headers: changeHeaders(change) }));
  }

  updateDateAlert(code: string, body: DateAlertPatch, change: Change): Promise<DateAlert> {
    return unwrap(() => updateDateAlert({ path: { code }, body, headers: changeHeaders(change) }));
  }

  removeDateAlert(code: string, change: Change): Promise<void> {
    return unwrap(() => deleteDateAlert({ path: { code }, headers: changeHeaders(change) })).then(() => undefined);
  }

  previewDateAlert(body: DateAlertPreviewIn): Promise<DateAlertPreview> {
    return unwrap(() => previewDateAlert({ body }));
  }
}
