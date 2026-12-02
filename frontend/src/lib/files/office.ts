/** Reading spreadsheets and slide decks in the browser: CSV/TSV text and the XML inside .xlsx and .pptx files. */

export interface Sheet { name: string; rows: string[][]; truncated: boolean }
export interface Slide { n: number; title: string; lines: string[] }

export const MAX_ROWS = 2000;
export const MAX_COLS = 60;

/** RFC 4180-ish CSV: quotes, doubled quotes, newlines inside quotes. `sep` is "," or a tab. */
export function parseDelimited(text: string, sep = ','): string[][] {
	const rows: string[][] = [];
	let row: string[] = [];
	let cell = '';
	let quoted = false;
	for (let i = 0; i < text.length; i++) {
		const c = text[i];
		if (quoted) {
			if (c === '"') {
				if (text[i + 1] === '"') (cell += '"', i++);
				else quoted = false;
			} else cell += c;
		} else if (c === '"' && cell === '') quoted = true;
		else if (c === sep) (row.push(cell), (cell = ''));
		else if (c === '\n' || c === '\r') {
			if (c === '\r' && text[i + 1] === '\n') i++;
			row.push(cell);
			rows.push(row);
			row = [];
			cell = '';
			if (rows.length > MAX_ROWS) return rows;
		} else cell += c;
	}
	if (cell !== '' || row.length) (row.push(cell), rows.push(row));
	return rows;
}

/** "AB12" -> 27 (zero-based column). */
function colIndex(ref: string): number {
	let n = 0;
	for (const ch of ref.replace(/[^A-Z]/gi, '').toUpperCase()) n = n * 26 + ch.charCodeAt(0) - 64;
	return n - 1;
}

const xml = (s: string) => new DOMParser().parseFromString(s, 'application/xml');
const kids = (el: Element | Document, tag: string): Element[] => [...el.getElementsByTagName(tag)];
/** Text of every <t> under an element (shared strings, inline strings, slide runs). */
const tText = (el: Element) => kids(el, 't').map((t) => t.textContent ?? '').join('');

export async function readXlsx(buf: ArrayBuffer): Promise<Sheet[]> {
	const { default: JSZip } = await import('jszip');
	const zip = await JSZip.loadAsync(buf);
	const text = async (path: string) => (await zip.file(path)?.async('string')) ?? '';

	const shared = kids(xml(await text('xl/sharedStrings.xml')), 'si').map(tText);
	const wb = xml(await text('xl/workbook.xml'));
	const rels = new Map<string, string>();
	for (const r of kids(xml(await text('xl/_rels/workbook.xml.rels')), 'Relationship')) rels.set(r.getAttribute('Id') ?? '', r.getAttribute('Target') ?? '');

	const out: Sheet[] = [];
	for (const s of kids(wb, 'sheet')) {
		const rid = s.getAttribute('r:id') ?? s.getAttributeNS('http://schemas.openxmlformats.org/officeDocument/2006/relationships', 'id') ?? '';
		let target = rels.get(rid) ?? '';
		target = target.startsWith('/') ? target.slice(1) : 'xl/' + target;
		const doc = xml(await text(target));
		const rows: string[][] = [];
		let truncated = false;
		for (const r of kids(doc, 'row')) {
			const at = Number(r.getAttribute('r')) - 1;
			if (at >= MAX_ROWS) { truncated = true; break; }
			const row: string[] = [];
			for (const c of kids(r, 'c')) {
				const ref = c.getAttribute('r') ?? '';
				const col = ref ? colIndex(ref) : row.length;
				if (col >= MAX_COLS) continue;
				const t = c.getAttribute('t');
				const v = c.getElementsByTagName('v')[0]?.textContent ?? '';
				let val = v;
				if (t === 's') val = shared[Number(v)] ?? '';
				else if (t === 'inlineStr') val = tText(c);
				else if (t === 'b') val = v === '1' ? 'TRUE' : 'FALSE';
				row[col] = val;
			}
			while (rows.length < at) rows.push([]);
			rows[at] = Array.from(row, (x) => x ?? '');
		}
		out.push({ name: s.getAttribute('name') ?? `Sheet ${out.length + 1}`, rows, truncated });
	}
	return out;
}

export async function readPptx(buf: ArrayBuffer): Promise<Slide[]> {
	const { default: JSZip } = await import('jszip');
	const zip = await JSZip.loadAsync(buf);
	const names = Object.keys(zip.files)
		.map((n) => /^ppt\/slides\/slide(\d+)\.xml$/.exec(n))
		.filter((m): m is RegExpExecArray => !!m)
		.sort((a, b) => Number(a[1]) - Number(b[1]));
	const slides: Slide[] = [];
	for (const m of names) {
		const doc = xml((await zip.file(m[0])?.async('string')) ?? '');
		const lines: string[] = [];
		let title = '';
		for (const sp of kids(doc, 'p:sp')) {
			const isTitle = kids(sp, 'p:ph').some((p) => /title|ctrTitle/i.test(p.getAttribute('type') ?? ''));
			const paras = kids(sp, 'a:p').map((p) => tText(p).trim()).filter(Boolean);
			if (isTitle && !title) title = paras.join(' ');
			else lines.push(...paras);
		}
		slides.push({ n: slides.length + 1, title, lines });
	}
	return slides;
}
