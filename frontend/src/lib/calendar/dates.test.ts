import { describe, expect, it } from 'vitest';
import { addDays, blankForm, bodyFor, formFor, localKey, parseLocal, type CalEvent } from './dates.ts';

describe('calendar dates', () => {
	it('keeps the local day, whatever the time zone', () => {
		const d = parseLocal('2026-12-31T23:30')!;
		expect(localKey(d)).toBe('2026-12-31');
		expect(localKey(addDays(d, 1))).toBe('2027-01-01');
	});

	it('sends repeats the way the server names them', () => {
		const f = { ...blankForm(new Date(2026, 11, 10)), title: 'Standup', freq: 'week' as const, interval: 2 };
		expect(bodyFor(f).body?.recurrence).toEqual({ freq: 'week', interval: 2 });
	});

	it('stores an all-day end as the midnight after the last day and shows it back as the last day', () => {
		const f = { ...blankForm(new Date(2026, 11, 10)), title: 'Trip', all_day: true, start: '2026-12-10', end: '2026-12-12' };
		const body = bodyFor(f).body!;
		const ev = { id: 1, title: 'Trip', all_day: true, start: String(body.start), end: String(body.end), location: '', notes: '', recurrence: null, occurrence_start: String(body.start), occurrence_end: null } as CalEvent;
		expect(formFor(ev)).toMatchObject({ start: '2026-12-10', end: '2026-12-12', all_day: true });
	});

	it('explains what is wrong', () => {
		expect(bodyFor({ ...blankForm(), title: ' ' }).error).toMatch(/title/i);
		expect(bodyFor({ ...blankForm(), title: 'x', start: '2026-12-10T10:00', end: '2026-12-10T09:00' }).error).toMatch(/end/i);
	});

	it('opens a new event at the slot clicked in a time grid', () => {
		const f = blankForm(new Date(2026, 11, 10), 14 * 60 + 30);
		expect([f.start, f.end]).toEqual(['2026-12-10T14:30', '2026-12-10T15:30']);
	});
});
