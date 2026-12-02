/** The sidebar's Search box grows into the search palette: the palette starts as the box (its place and size)
 *  and eases open to its own. Opened from a shortcut or a button elsewhere, it just appears. */
let from: DOMRect | null = null;

/** Remember the box that was pressed (call from its click handler). */
export function searchFromBox(e: Event) {
	const el = e.currentTarget as Element | null;
	from = el?.getBoundingClientRect() ?? null;
}

/** Svelte action for the palette: animates from the remembered box once. */
export function growFromBox(node: HTMLElement) {
	const box = from;
	from = null;
	if (!box || matchMedia('(prefers-reduced-motion: reduce)').matches || innerWidth <= 760) return;
	const to = node.getBoundingClientRect();
	if (!to.width || !to.height) return;
	node.animate(
		[
			{ transformOrigin: 'top left', transform: `translate(${box.left - to.left}px, ${box.top - to.top}px) scale(${box.width / to.width}, ${Math.max(0.05, box.height / to.height)})`, opacity: 0.5 },
			{ transformOrigin: 'top left', transform: 'none', opacity: 1 }
		],
		{ duration: 190, easing: 'cubic-bezier(0.2, 0.8, 0.2, 1)' }
	);
}
