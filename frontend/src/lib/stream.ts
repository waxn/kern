import { ApiError, hooks } from './api.ts';

/** One event of a streamed answer (backend kern/streaming.py). The last is "done" or "error". */
export type StreamEvent = { type: string; [k: string]: any };

/**
 * POST a JSON body and read the answer as server-sent events as they arrive, calling `onEvent` for each
 * one before "done". Resolves with the "done" event; rejects with an ApiError for an error status or an
 * "error" event. `path` is the full path, e.g. `/api/chats/1/message/stream`.
 */
export async function streamPost(path: string, body: unknown, onEvent: (ev: StreamEvent) => void): Promise<StreamEvent> {
	let res: Response;
	try {
		res = await fetch(path, {
			method: 'POST',
			headers: { 'X-Kern': '1', 'Content-Type': 'application/json' }, // no Accept: text/event-stream, which the API's content negotiation refuses
			credentials: 'same-origin',
			cache: 'no-store',
			body: JSON.stringify(body)
		});
	} catch {
		throw new ApiError(0, 'Cannot reach the server. Check your connection.');
	}
	if (res.status === 401) hooks.onSignedOut?.();
	if (!res.ok) {
		let data: any = null;
		try {
			data = await res.json();
		} catch {
			/* not json */
		}
		throw new ApiError(res.status, data?.detail || data?.error || res.statusText || 'Request failed', data);
	}
	if (!(res.headers.get('content-type') || '').includes('text/event-stream') || !res.body) {
		return { type: 'done', ...(await res.json()) }; // a server that answered all at once
	}
	const reader = res.body.getReader();
	const decoder = new TextDecoder();
	let buf = '';
	for (;;) {
		let chunk;
		try {
			chunk = await reader.read();
		} catch {
			throw new ApiError(0, 'The connection was lost while the answer was being written. It is still saved in the chat when it finishes.');
		}
		buf += decoder.decode(chunk.value || new Uint8Array(), { stream: !chunk.done });
		let cut;
		while ((cut = buf.indexOf('\n\n')) >= 0) {
			const block = buf.slice(0, cut);
			buf = buf.slice(cut + 2);
			const data = block
				.split('\n')
				.filter((l) => l.startsWith('data: '))
				.map((l) => l.slice(6))
				.join('\n');
			if (!data) continue; // a comment that keeps the connection open
			const ev: StreamEvent = JSON.parse(data);
			if (ev.type === 'done') return ev;
			if (ev.type === 'error') throw new ApiError(ev.status || 502, ev.message || 'Something went wrong.', ev);
			onEvent(ev);
		}
		if (chunk.done) throw new ApiError(0, 'The answer stopped before it finished. Try again.');
	}
}
