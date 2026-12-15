import { api } from '../api.ts';
import { streamPost } from '../stream.ts';
import { refreshDoc, releaseDoc } from '../editor/doc.svelte.ts';
import { ws } from '../state/workspace.svelte.ts';

export interface ChatAction { verb: string; detail: string; page?: { id: string; title: string; icon: string } }
export interface ChatSource { url: string; title: string }
export interface ChatMessage {
	role: 'user' | 'assistant'; text: string; actions?: ChatAction[]; sources?: ChatSource[]; at?: string;
	/** How the answer went: the model, seconds spent, tokens written, their speed, and the price (estimated from list prices for Anthropic). */
	model?: string; seconds?: number; tokens?: number; tps?: number; cost?: number; costEstimated?: boolean; local?: boolean;
}
/** Called with the answer as it is being written: the whole text of the current round so far. */
export type OnLive = (text: string, round: number) => void;
export interface ChatSummary { id: string; title: string; updated_at: string }
/** Permission scopes the server knows (backend notes/agent_access.py). */
export type ChatScope = 'mail.read' | 'bookmarks.write';
/** A turn paused until the user allows or refuses what the assistant wants to do. */
export interface ChatPending { id: string; asks: { scope: ChatScope; title: string; detail: string }[]; scopes: ChatScope[] }
/** A chat's own model choice; an empty one means the workspace's (backend notes/ai.py config_for_chat). */
export interface ChatModel { provider?: string; model?: string; base_url?: string; private_id?: string }
export interface Chat extends ChatSummary { messages: ChatMessage[]; pending?: ChatPending | null; granted?: ChatScope[]; ai?: ChatModel; resolved?: { provider: string; model: string; base_url: string; private_id?: string; name?: string } }
export type PermissionAnswer = 'once' | 'chat' | 'deny';

export const SCOPE_LABELS: Record<ChatScope, string> = {
	'mail.read': 'Read your email',
	'bookmarks.write': 'Change your bookmarks'
};

/** Pages the last reply changed reload in place wherever they are open. */
function afterTurn(updated: Chat): Chat {
	const last = updated.messages[updated.messages.length - 1];
	if (!updated.pending && last?.role === 'assistant' && last.actions?.length) {
		for (const a of last.actions) if (a.page) refreshDoc(a.page.id);
		ws.load().catch(() => {});
	}
	return updated;
}

/** Send one message (creating the chat first if needed); refreshes whatever the assistant changed. */
export async function sendChat(chat: Chat | null, text: string, page?: string | null, onCreated?: (c: Chat) => void, mailThread?: number | null, model?: ChatModel | null, onLive?: OnLive): Promise<Chat> {
	// Save the open page first, so the assistant reads (and snapshots) what is on screen.
	if (page) await releaseDoc(page, true);
	let target = chat;
	if (!target) {
		// A model picked before the first message sticks to the new chat.
		// With none, the server starts it on the private model chosen for Intelligence or for questions about an email.
		target = await api.post<Chat>('/chats', model ? { ai: model } : { purpose: mailThread ? 'mail' : '' });
		onCreated?.(target);
	}
	const body = mailThread ? { text, page: null, mail_thread: mailThread } : { text, page: page ?? null };
	return afterTurn(await streamed(`/chats/${target.id}/message`, body, onLive));
}

/** Answer the waiting permission request; the turn then carries on on the server. */
export async function answerPermission(chat: Chat, answer: PermissionAnswer, onLive?: OnLive): Promise<Chat> {
	if (!chat.pending) return chat;
	return afterTurn(await streamed(`/chats/${chat.id}/permission`, { id: chat.pending.id, decision: answer }, onLive));
}

/** POST to an endpoint's streamed twin, passing the answer being written to onLive. */
async function streamed(path: string, body: unknown, onLive?: OnLive): Promise<Chat> {
	const done = await streamPost(`/api${path}/stream`, body, (ev) => {
		if (ev.type === 'live') onLive?.(ev.text, ev.round);
	});
	return (done.chat ?? done) as Chat;
}

/** Take back an "allow in this chat" permission. */
export async function revokeGrant(chat: Chat, scope: ChatScope): Promise<Chat> {
	return api.del<Chat>(`/chats/${chat.id}/grants/${encodeURIComponent(scope)}`);
}

/** Set this chat's own model, or pass null to go back to the workspace's. The server checks the provider is set up. */
export async function setChatModel(chat: Chat, model: ChatModel | null): Promise<Chat> {
	return api.patch<Chat>(`/chats/${chat.id}`, { ai: model });
}
