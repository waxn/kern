// WMO weather codes (Open-Meteo, backend/home/views.py) as words and a Lucide icon name.
import { Cloud, CloudDrizzle, CloudFog, CloudLightning, CloudRain, CloudSnow, CloudSun, Moon, Sun } from '@lucide/svelte';

export function describe(code: number | null | undefined, day = true) {
	const c = code ?? -1;
	if (c === 0) return { text: 'Clear', icon: day ? Sun : Moon };
	if (c === 1 || c === 2) return { text: c === 1 ? 'Mostly clear' : 'Partly cloudy', icon: day ? CloudSun : Moon };
	if (c === 3) return { text: 'Overcast', icon: Cloud };
	if (c === 45 || c === 48) return { text: 'Fog', icon: CloudFog };
	if (c >= 51 && c <= 57) return { text: 'Drizzle', icon: CloudDrizzle };
	if ((c >= 61 && c <= 67) || (c >= 80 && c <= 82)) return { text: c >= 80 ? 'Showers' : 'Rain', icon: CloudRain };
	if ((c >= 71 && c <= 77) || c === 85 || c === 86) return { text: 'Snow', icon: CloudSnow };
	if (c >= 95) return { text: 'Thunderstorm', icon: CloudLightning };
	return { text: '—', icon: Cloud };
}
