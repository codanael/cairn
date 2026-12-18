import { Injectable } from '@angular/core';
import { NotificationChannels, NotificationSettings, NotificationSettingsIn, TestEmail } from './api';
import { getNotificationSettings } from './api/sdk/getNotificationSettings.gen';
import { notificationChannels } from './api/sdk/notificationChannels.gen';
import { setNotificationSettings } from './api/sdk/setNotificationSettings.gen';
import { testEmail } from './api/sdk/testEmail.gen';
import { unwrap } from './api.service';

/**
 * The calls of the page "Notification settings" (ADR 0074): the email settings of the person signed in, and, for an
 * administrator, the channels the deployer set up and the test mail. The page loads on first use, so this file is not
 * in the first download.
 */
@Injectable({ providedIn: 'root' })
export class NotificationSettingsApi {
  /** The person's own email settings, and whether email is set up and Cairn has an address for them. */
  mine(): Promise<NotificationSettings> {
    return unwrap(() => getNotificationSettings());
  }

  /** Saves the person's own email settings (all of them). */
  save(body: NotificationSettingsIn): Promise<NotificationSettings> {
    return unwrap(() => setNotificationSettings({ body }));
  }

  /** What the deployer set up: the mail server and the hosts webhooks may call (administrators). */
  channels(): Promise<NotificationChannels> {
    return unwrap(() => notificationChannels());
  }

  /** Queues a test mail to the administrator's own address. */
  testMail(): Promise<TestEmail> {
    return unwrap(() => testEmail());
  }
}
