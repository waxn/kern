import type { Component } from 'svelte';

export interface MenuItem {
	label?: string;
	icon?: Component<any>;
	hint?: string;
	danger?: boolean;
	checked?: boolean;
	separator?: boolean;
	heading?: string;
	onSelect?: () => void;
}

interface Toast {
	id: number;
	message: string;
	kind: 'info' | 'error';
	action?: { label: string; run: () => void };
}

interface ConfirmOptions {
	title: string;
	message?: string;
	confirmLabel?: string;
	danger?: boolean;
}

/** A file in Kern's viewer; `back` is what closing it returns to (an archive it was opened from). */
interface Preview { file: import('../files/kind.ts').FileRef; onchange?: () => void; back?: Preview }

class UI {
	searchOpen = $state(false);
	searchQuery = $state('');
	menu = $state<{ x: number; y: number; items: MenuItem[] } | null>(null);
	toasts = $state<Toast[]>([]);
	confirmState = $state<(ConfirmOptions & { resolve: (ok: boolean) => void }) | null>(null);
	mobileNav = $state(false);
	/** Distraction-free writing: hides the sidebar, tabs and page chrome. */
	focusMode = $state(false);
	capturingShortcut = $state(false);
	/** The flashcard editor dialog: an existing note, or initial values for a new one. */
	cardEditor = $state<{ note?: import('../types.ts').Note; init?: Partial<import('../types.ts').Note>; onsaved?: () => void } | null>(null);
	/** The file open in Kern's viewer (mounted once in AppShell), from anywhere in the app. */
	preview = $state<Preview | null>(null);
	private seq = 0;

	/** Show a file in Kern's own viewer (audio and video go to the app-wide player) instead of the browser's. */
	openFile(file: import('../files/kind.ts').FileRef, onchange?: () => void) {
		this.preview = { file, onchange };
	}

	openSearch(query = '') {
		this.searchQuery = query;
		this.searchOpen = true;
	}

	openMenu(at: MouseEvent | { x: number; y: number }, items: MenuItem[]) {
		if (at instanceof MouseEvent) {
			at.preventDefault();
			at.stopPropagation();
			this.menu = { x: at.clientX, y: at.clientY, items };
		} else this.menu = { ...at, items };
	}

	/** Open a menu anchored under an element (for buttons). */
	menuBelow(el: Element, items: MenuItem[]) {
		const r = el.getBoundingClientRect();
		this.menu = { x: r.left, y: r.bottom + 4, items };
	}

	confirm(options: ConfirmOptions): Promise<boolean> {
		// A dialog already open is answered "no" rather than left waiting forever.
		this.confirmState?.resolve(false);
		return new Promise((resolve) => {
			this.confirmState = { ...options, resolve };
		});
	}

	toast(message: string, opts: { kind?: 'info' | 'error'; action?: Toast['action']; timeout?: number } = {}): number {
		const id = ++this.seq;
		this.toasts.push({ id, message, kind: opts.kind ?? 'info', action: opts.action });
		const ms = opts.timeout ?? (opts.action ? 7000 : 4000);
		if (ms) setTimeout(() => this.dismiss(id), ms);
		return id;
	}

	/** Change a toast that is still showing (e.g. "Sending…" → "Message sent"). */
	update(id: number, patch: { message?: string; kind?: 'info' | 'error'; action?: Toast['action'] | null; timeout?: number }) {
		const t = this.toasts.find((x) => x.id === id);
		if (!t) return;
		if (patch.message !== undefined) t.message = patch.message;
		if (patch.kind) t.kind = patch.kind;
		if (patch.action !== undefined) t.action = patch.action ?? undefined;
		if (patch.timeout) setTimeout(() => this.dismiss(id), patch.timeout);
	}

	error(e: unknown) {
		this.toast(e instanceof Error ? e.message : String(e), { kind: 'error' });
	}

	dismiss(id: number) {
		this.toasts = this.toasts.filter((t) => t.id !== id);
	}
}

export const ui = new UI();
