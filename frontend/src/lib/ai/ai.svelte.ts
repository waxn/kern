import { goto } from '$app/navigation';
import { api, ApiError } from '../api.ts';
import { ui } from '../state/ui.svelte.ts';

/** One model the workspace knows about; `default` marks the one new chats use. */
export interface AiModel {
	id: string;
	provider: string;
	model: string;
	base_url: string;
	label: string;
	default: boolean;
	/** False when its provider has no key yet, so calling it would fail. */
	ready: boolean;
	/** A private model (Settings → Mail → Private models): picked by its id, shown by its name. */
	private?: boolean;
	private_id?: string;
	name?: string;
	/** The model a new chat starts with, and a new chat about an email (backend ai.new_chat_override). */
	newChats?: boolean;
	mailChats?: boolean;
	/** The private model Ask mail answers with unless a chat picks another. */
	askMail?: boolean;
}

export interface AiConfig {
	provider: string;
	model: string;
	base_url: string;
	configured: boolean;
	has_key: boolean;
	key_hint: string;
	web_search?: boolean;
	/** Only on an app's own config: true when no app override is saved. */
	inherited?: boolean;
	/** Only on an app's own config: a key saved for the app itself. */
	own_key?: boolean;
	providers: Record<string, { label: string; base_url: string; model: string; needs_key: boolean }>;
	/** Only on the workspace config: every saved model, the default first. */
	models?: AiModel[];
	/** Only on the workspace config: the providers that have a key saved. */
	keys?: string[];
	/** Only on the workspace config: chats can run (a provider here, or a private model). */
	chat_ready?: boolean;
}

class AiState {
	config = $state<AiConfig | null>(null);
	/** The Intelligence popup over the current page. */
	popupOpen = $state(false);
	private loading: Promise<void> | null = null;

	async load(force = false) {
		if (this.loading && !force) return this.loading;
		this.loading = api.get<AiConfig>('/ai/config').then((c) => {
			this.config = c;
		}).catch(() => {});
		return this.loading;
	}

	/** True when a provider is set up; otherwise send the user to the AI settings. */
	async ready(): Promise<boolean> {
		if (!this.config) await this.load();
		if (this.config?.configured) return true;
		ui.toast('Set up an AI provider first.');
		goto('/settings?s=ai');
		return false;
	}

	/** Like ready(), for chats: a private model (Settings → Mail) is enough for those. */
	async chatReady(): Promise<boolean> {
		if (!this.config) await this.load();
		if (this.config?.configured || this.config?.chat_ready) return true;
		ui.toast('Set up an AI provider first.');
		goto('/settings?s=ai');
		return false;
	}

	/** Call an AI endpoint; a missing setup sends the user to settings. */
	async run<T>(path: string, body: Record<string, unknown>): Promise<T | null> {
		try {
			return await api.post<T>(path, body);
		} catch (e) {
			if (e instanceof ApiError && e.data?.setup) {
				goto('/settings?s=ai');
			}
			ui.error(e);
			return null;
		}
	}
}

export const ai = new AiState();

/** What a chat stores to use model `m` (backend ai.chat_override). */
export function choiceFor(m: AiModel): { provider: string; model: string; base_url: string; private_id?: string } {
	return m.private
		? { provider: m.provider, model: m.model, base_url: m.base_url, private_id: m.private_id }
		: { provider: m.provider, model: m.model, base_url: m.base_url };
}
