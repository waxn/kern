// How the home page shows a search result and the day: pure helpers, tested in present.test.ts.

/** "en.wikipedia.org" from a result's URL (no "www."). */
export function host(u: string): string {
	try {
		return new URL(u).host.replace(/^www\./, '');
	} catch {
		return u;
	}
}

/** The path of a result as breadcrumbs: "wiki › Hen" (at most three, decoded, no query). */
export function crumbs(u: string): string[] {
	try {
		return new URL(u).pathname
			.split('/')
			.filter(Boolean)
			.slice(0, 3)
			.map((p) => {
				try {
					return decodeURIComponent(p).replace(/[-_]+/g, ' ').replace(/\.(html?|php|aspx?)$/i, '');
				} catch {
					return p;
				}
			})
			.filter((p) => p && p.length <= 40);
	} catch {
		return [];
	}
}

/** A stable hue (0–359) for a site's letter badge, so a site looks the same in every search. Kern never
 *  fetches a site's own icon: that would tell a third party every result you were shown. */
export function hueOf(s: string): number {
	let h = 0;
	for (const c of s) h = (h * 31 + c.charCodeAt(0)) >>> 0;
	return h % 360;
}

/** "now", "in 25 min", "in 2 h", or "" once it has passed. */
export function until(at: Date, now: Date): string {
	const min = Math.round((at.getTime() - now.getTime()) / 60000);
	if (min < -1) return '';
	if (min <= 1) return 'now';
	if (min < 60) return `in ${min} min`;
	const h = Math.floor(min / 60);
	return h < 24 ? `in ${h} h${min % 60 >= 30 ? ' 30' : ''}`.replace(' h 30', '½ h') : '';
}
