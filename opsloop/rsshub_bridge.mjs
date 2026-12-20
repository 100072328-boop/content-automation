import { createServer } from 'node:http';
import { readFileSync } from 'node:fs';
import { init, request } from 'rsshub';

const accounts = new Set(JSON.parse(readFileSync(new URL('./accounts.json', import.meta.url), 'utf8')));
const port = 18763;
const xml = (value) => String(value ?? '').replace(/[&<>"']/g, (character) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&apos;',
})[character]).replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/g, '');

await init({ CACHE_TYPE: 'memory', CACHE_EXPIRE: 300, REQUEST_RETRY: 0, REQUEST_TIMEOUT: 12000 });

let busy = false;
let providerHoldUntil = 0;
let transientFailures = [];

createServer(async (req, res) => {
    const started = Date.now();
    const respond = (status, body, type = 'text/plain; charset=utf-8', headers = {}) => {
        res.writeHead(status, { 'Content-Type': type, 'Cache-Control': 'no-store', ...headers });
        res.end(body);
        if (req.url !== '/health') console.log(`${new Date().toISOString()} status=${status} elapsed_ms=${Date.now() - started}`);
    };
    if (req.method === 'GET' && req.url === '/health') {
        return respond(200, 'RSSHub local bridge ready');
    }
    const handle = /^\/twitter\/user\/([A-Za-z0-9_]{1,15})$/.exec(req.url)?.[1];
    if (req.method !== 'GET' || !accounts.has(handle)) return respond(404, 'Unknown account');
    if (Date.now() < providerHoldUntil) {
        return respond(429, 'X provider cooling down', undefined, {
            'Retry-After': String(Math.ceil((providerHoldUntil - Date.now()) / 1000)),
        });
    }
    if (busy) return respond(503, 'RSSHub request in progress');

    busy = true;
    try {
        const feed = await request(`/twitter/user/${handle}`);
        if (feed.error) {
            throw new Error(String(feed.error.message ?? feed.error));
        }
        if (typeof feed.link !== 'string' || feed.link.toLowerCase() !== `https://x.com/${handle.toLowerCase()}`
            || !Array.isArray(feed.item)) return respond(502, 'RSSHub did not return a verified account timeline');
        const items = [];
        for (const item of feed.item.slice(0, 30)) {
            const date = new Date(item.pubDate);
            let link;
            try { link = new URL(item.link); } catch { continue; }
            const match = link && /^\/([A-Za-z0-9_]{1,15})\/status\/([0-9]+)$/.exec(link.pathname);
            if (!link || link.protocol !== 'https:' || !['x.com', 'twitter.com'].includes(link.hostname)
                || !match || match[1].toLowerCase() !== handle.toLowerCase()
                || !Number.isFinite(date.getTime()) || !item.title) continue;
            const canonical = `https://x.com/${handle.toLowerCase()}/status/${match[2]}`;
            items.push(`<item><guid>${xml(match[2])}</guid><title>${xml(item.title)}</title>`
                + `<link>${xml(canonical)}</link><pubDate>${xml(date.toUTCString())}</pubDate>`
                + `<dc:creator>${xml(handle)}</dc:creator><description>${xml(item.description ?? '')}</description></item>`);
        }
        if (feed.item.length && !items.length) return respond(502, 'RSSHub returned no verifiable original posts');
        transientFailures = [];
        return respond(200, `<?xml version="1.0" encoding="UTF-8"?><rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">`
            + `<channel><title>${xml(feed.title)}</title><link>${xml(feed.link)}</link>`
            + `<description>Public X timeline for ${xml(handle)}</description>${items.join('')}</channel></rss>`,
        'application/rss+xml; charset=utf-8');
    } catch (error) {
        const message = String(error?.message ?? '');
        if (/\b(401|403|429)\b|rate.limit|forbidden|unauthorized/i.test(message)) {
            providerHoldUntil = Date.now() + 3600_000;
            return respond(429, 'X provider refused requests; cooling down', undefined, { 'Retry-After': '3600' });
        }
        const now = Date.now();
        transientFailures = transientFailures.filter((time) => now - time < 600_000);
        transientFailures.push(now);
        if (transientFailures.length >= 3) {
            providerHoldUntil = now + 1800_000;
            return respond(429, 'RSSHub repeated upstream failures; cooling down', undefined, { 'Retry-After': '1800' });
        }
        return respond(502, 'RSSHub upstream request failed');
    } finally {
        busy = false;
    }
}).listen(port, '127.0.0.1');
