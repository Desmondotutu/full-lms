import apiClient from '@/api/client';

/**
 * Web Push registration + subscription (P1 item 12).
 *
 * Flow: register /sw.js, ask the API for the VAPID public key, subscribe
 * via pushManager, and POST the subscription to the server. When the
 * server has no VAPID keys (configured: false) or the notifications.push
 * flag is off (403), callers get a clear status instead of an exception —
 * the UI hides the opt-in rather than offering a broken button.
 */

export type WebPushStatus =
  | 'unsupported'
  | 'unconfigured'
  | 'disabled'
  | 'denied'
  | 'subscribed'
  | 'unsubscribed';

export function webPushSupported(): boolean {
  return (
    'serviceWorker' in navigator &&
    'PushManager' in window &&
    'Notification' in window
  );
}

function urlBase64ToUint8Array(base64String: string): Uint8Array {
  const padding = '='.repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/');
  const raw = window.atob(base64);
  const output = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i += 1) {
    output[i] = raw.charCodeAt(i);
  }
  return output;
}

export async function registerServiceWorker(): Promise<ServiceWorkerRegistration | null> {
  if (!('serviceWorker' in navigator)) return null;
  try {
    return await navigator.serviceWorker.register('/sw.js');
  } catch {
    return null;
  }
}

async function fetchVapidKey(): Promise<{ public_key: string; configured: boolean } | null> {
  try {
    const res = await apiClient.get<{ public_key: string; configured: boolean }>(
      '/collaboration/push/vapid-public-key/',
    );
    return res.data;
  } catch {
    return null; // flag off / not signed in — treated as unavailable
  }
}

export async function currentWebPushStatus(): Promise<WebPushStatus> {
  if (!webPushSupported()) return 'unsupported';
  const key = await fetchVapidKey();
  if (!key) return 'disabled';
  if (!key.configured || !key.public_key) return 'unconfigured';
  if (Notification.permission === 'denied') return 'denied';
  const registration = await registerServiceWorker();
  const subscription = await registration?.pushManager.getSubscription();
  return subscription ? 'subscribed' : 'unsubscribed';
}

export async function subscribeWebPush(): Promise<WebPushStatus> {
  if (!webPushSupported()) return 'unsupported';
  const key = await fetchVapidKey();
  if (!key) return 'disabled';
  if (!key.configured || !key.public_key) return 'unconfigured';

  const permission = await Notification.requestPermission();
  if (permission !== 'granted') return 'denied';

  const registration = await registerServiceWorker();
  if (!registration) return 'unsupported';
  const subscription = await registration.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: urlBase64ToUint8Array(key.public_key) as BufferSource,
  });
  await apiClient.post('/collaboration/push/subscriptions/', subscription.toJSON());
  return 'subscribed';
}

export async function unsubscribeWebPush(): Promise<WebPushStatus> {
  if (!webPushSupported()) return 'unsupported';
  const registration = await registerServiceWorker();
  const subscription = await registration?.pushManager.getSubscription();
  if (subscription) {
    await apiClient.delete('/collaboration/push/subscriptions/', {
      data: { endpoint: subscription.endpoint },
    });
    await subscription.unsubscribe();
  }
  return 'unsubscribed';
}
