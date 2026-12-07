import { describe, it, expect, vi } from 'vitest';
vi.mock('#lib/api.ts', () => ({ api: { get: vi.fn(), post: vi.fn() }, ApiError: class extends Error {} }));
import { EditorDoc } from './doc.svelte.ts';

function mk() {
	const d: any = new EditorDoc('d1');
	d.status = 'ready';
	d.setBlocks([
		{ id: 'a', parent: null, position: 1, type: 'paragraph', html: 'one', collapsed: false, props: {} },
		{ id: 'b', parent: null, position: 2, type: 'paragraph', html: 'two', collapsed: false, props: {} }
	]);
	return d;
}
describe('undo', () => {
	it('undoes typing', () => {
		const d = mk();
		d.setHtml('a', 'one!');
		expect(d.blocks.a.html).toBe('one!');
		d.undo();
		expect(d.blocks.a.html).toBe('one');
		d.redo();
		expect(d.blocks.a.html).toBe('one!');
	});
	it('undoes structure', () => {
		const d = mk();
		d.remove(['b']);
		expect(d.blocks.b).toBeUndefined();
		d.undo();
		expect(d.blocks.b.html).toBe('two');
	});
	it('keeps history when a reload brings nothing new', () => {
		const d = mk();
		d.setHtml('a', 'one!');
		d.setBlocks([
			{ id: 'a', parent: null, position: 1, type: 'paragraph', html: 'one!', collapsed: false, props: {} },
			{ id: 'b', parent: null, position: 5, type: 'paragraph', html: 'two', collapsed: false, props: { noise: 1 } }
		]);
		// Props from the server are taken (another device may have changed them), history is kept.
		expect(d.blocks.b.props).toEqual({ noise: 1 });
		d.undo();
		expect(d.blocks.a.html).toBe('one');
	});
});

describe('heading sections', () => {
	const blocks = [
		['a', 'h1'], ['b', 'paragraph'], ['c', 'h2'], ['d', 'paragraph'], ['e', 'h3'], ['f', 'bullet'],
		['g', 'h2'], ['h', 'paragraph'], ['i', 'h1'], ['j', 'paragraph']
	].map(([id, type], i) => ({ id, parent: null, position: i + 1, type, html: id, collapsed: false, props: {} }));
	const mkDoc = () => { const d: any = new EditorDoc('d2'); d.status = 'ready'; d.setBlocks(blocks); return d; };
	it('an h2 takes its h3s and text until the next h2 or h1', () => {
		expect(mkDoc().withSections(['c']).sort()).toEqual(['c', 'd', 'e', 'f']);
	});
	it('an h1 takes everything until the next h1', () => {
		expect(mkDoc().withSections(['a']).sort()).toEqual(['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h']);
	});
	it('an h3 stops at the next heading of any level it is not above', () => {
		expect(mkDoc().withSections(['e']).sort()).toEqual(['e', 'f']);
	});
	it('plain blocks drag alone and moving carries the section', () => {
		const d = mkDoc();
		expect(d.withSections(['b'])).toEqual(['b']);
		d.moveBlocks(d.withSections(['c']), 'j', 'after');
		expect(d.kids.root).toEqual(['a', 'b', 'g', 'h', 'i', 'j', 'c', 'd', 'e', 'f']);
	});
});
