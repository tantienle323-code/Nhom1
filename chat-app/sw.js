// KaratChat service worker — nhận thông báo đẩy (Web Push) và mở đúng
// chỗ khi bấm thông báo. Không cache app để tránh bản cũ sau triển khai.
"use strict";

self.addEventListener("install", () => {
    self.skipWaiting();
});

self.addEventListener("activate", (event) => {
    event.waitUntil(self.clients.claim());
});

self.addEventListener("push", (event) => {
    let payload = {};
    try {
        payload = event.data ? event.data.json() : {};
    } catch {
        payload = { body: event.data ? event.data.text() : "" };
    }
    const title = payload.title || "KaratChat";
    const isCall = payload.kind === "call";
    const options = {
        body: payload.body || "Bạn có thông báo mới.",
        icon: "/icon-192.png",
        badge: "/icon-192.png",
        tag: payload.tag || "karatchat",
        renotify: true,
        requireInteraction: isCall,
        vibrate: isCall ? [300, 150, 300, 150, 500] : [120, 60, 120],
        data: { url: payload.url || "/", kind: payload.kind || "message" },
    };
    event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener("notificationclick", (event) => {
    event.notification.close();
    const targetPath = (event.notification.data && event.notification.data.url) || "/";
    const targetUrl = new URL(targetPath, self.location.origin).href;
    event.waitUntil((async () => {
        const windowClients = await self.clients.matchAll({
            type: "window",
            includeUncontrolled: true,
        });
        for (const client of windowClients) {
            if (new URL(client.url).origin === self.location.origin) {
                // App đang mở: báo cho app điều hướng tới đúng chỗ rồi focus.
                client.postMessage({ type: "karatchat-open", url: targetPath });
                if ("focus" in client) await client.focus();
                return;
            }
        }
        await self.clients.openWindow(targetUrl);
    })());
});
