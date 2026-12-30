/**
 * The weather pill in the Home page's top bar and the panel it opens.
 * The data comes from Open-Meteo, through /api/weather.
 */

(function() {
	'use strict';

	// Weather code mapping (WMO Weather interpretation codes)
	const weatherCodes = {
		0: { desc: tc('weather', 'Clear'), icon: 'fa-sun', color: 'text-yellow-400' },
		1: { desc: t('Mainly Clear'), icon: 'fa-cloud-sun', color: 'text-yellow-400' },
		2: { desc: t('Partly Cloudy'), icon: 'fa-cloud', color: 'text-gray-400' },
		3: { desc: t('Overcast'), icon: 'fa-cloud', color: 'text-gray-500' },
		45: { desc: t('Fog'), icon: 'fa-smog', color: 'text-gray-400' },
		48: { desc: t('Freezing Fog'), icon: 'fa-smog', color: 'text-cyan-200' },
		51: { desc: t('Light Drizzle'), icon: 'fa-cloud-rain', color: 'text-blue-400' },
		53: { desc: t('Drizzle'), icon: 'fa-cloud-rain', color: 'text-blue-500' },
		55: { desc: t('Heavy Drizzle'), icon: 'fa-cloud-showers-heavy', color: 'text-blue-600' },
		61: { desc: t('Light Rain'), icon: 'fa-cloud-rain', color: 'text-blue-400' },
		63: { desc: t('Rain'), icon: 'fa-cloud-rain', color: 'text-blue-500' },
		65: { desc: t('Heavy Rain'), icon: 'fa-cloud-showers-heavy', color: 'text-blue-600' },
		71: { desc: t('Light Snow'), icon: 'fa-snowflake', color: 'text-cyan-300' },
		73: { desc: t('Snow'), icon: 'fa-snowflake', color: 'text-cyan-400' },
		75: { desc: t('Heavy Snow'), icon: 'fa-snowflake', color: 'text-cyan-500' },
		77: { desc: t('Snow Grains'), icon: 'fa-snowflake', color: 'text-cyan-400' },
		80: { desc: t('Light Showers'), icon: 'fa-cloud-sun-rain', color: 'text-blue-400' },
		81: { desc: t('Showers'), icon: 'fa-cloud-showers-heavy', color: 'text-blue-500' },
		82: { desc: t('Heavy Showers'), icon: 'fa-cloud-showers-heavy', color: 'text-blue-600' },
		85: { desc: t('Snow Showers'), icon: 'fa-snowflake', color: 'text-cyan-300' },
		86: { desc: t('Heavy Snow Showers'), icon: 'fa-snowflake', color: 'text-cyan-400' },
		95: { desc: t('Thunderstorm'), icon: 'fa-bolt', color: 'text-yellow-500' },
		96: { desc: t('Thunderstorm + Hail'), icon: 'fa-cloud-bolt', color: 'text-yellow-600' },
		99: { desc: t('Thunderstorm + Hail'), icon: 'fa-cloud-bolt', color: 'text-yellow-600' }
	};

	function getWeatherIcon(code) {
		return weatherCodes[code] || { desc: t('Unknown'), icon: 'fa-question', color: 'text-gray-500' };
	}

	const TTL_MS = 15 * 60 * 1000; // fixed 15 minutes cache window
	const widget = document.getElementById('weather');
	const pill = widget && widget.querySelector('.weather-pill');
	const panel = widget && widget.querySelector('.weather-panel');
	const esc = window.I18N.escape;

	// The pill stays small; what went wrong is written in the panel it opens
	function displayError(message) {
		pill.innerHTML = '<i class="fa-solid fa-cloud-sun" aria-hidden="true"></i>';
		panel.innerHTML = `<p class="text-sm">${message}</p>`;
		widget.hidden = false;
	}

	function compass(degrees) {
		if (typeof degrees !== 'number') return '';
		const names = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW'];
		return names[Math.round(degrees / 22.5) % 16];
	}

	// Open-Meteo gives times as "2026-12-26T06:49" in the place's own time zone, without saying which: the clock
	// time in it is what should be shown, whatever zone this browser is in
	function clock(value) {
		const match = /T(\d\d):(\d\d)/.exec(value || '');
		return match ? new Date(2000, 0, 1, match[1], match[2]).toLocaleTimeString(window.I18N.locale, { hour: 'numeric', minute: '2-digit' }) : '';
	}

	function displayWeather(data, cfg) {
		const now = data.current;
		if (!now || typeof now.temperature_2m !== 'number') {
			displayError(th('Invalid weather data received'));
			return;
		}
		const imperial = cfg.units === 'imperial';
		const degrees = (value) => typeof value === 'number' ? Math.round(value) + (imperial ? '°F' : '°C') : '';
		const speed = (value) => typeof value === 'number' ? Math.round(value) + (imperial ? ' mph' : ' km/h') : '';
		const percent = (value) => typeof value === 'number' ? Math.round(value) + '%' : '';
		const daily = cfg.view === 'detailed' && data.daily ? data.daily : {};
		const today = (field) => daily[field] ? daily[field][0] : undefined;
		const code = now.weather_code || 0;
		const weather = now.is_day === 0 && code <= 1
			? { desc: tc('weather', 'Clear'), icon: 'fa-moon', color: 'text-indigo-300' }
			: getWeatherIcon(code);
		const high = today('temperature_2m_max'), low = today('temperature_2m_min');
		const range = typeof high === 'number' && typeof low === 'number'
			? th('H {high}° · L {low}°', { high: Math.round(high), low: Math.round(low) }) : '';
		const rain = now.rain ?? now.precipitation ?? 0;

		pill.innerHTML = `<i class="fa-solid ${weather.icon} ${weather.color}" aria-hidden="true"></i><b>${degrees(now.temperature_2m)}</b>
			<span class="weather-desc">${esc(weather.desc)}</span>${range ? `<span class="weather-range">${range}</span>` : ''}
			<i class="fa-solid fa-chevron-down" aria-hidden="true"></i>`;

		const facts = [
			['fa-wind', th('Wind'), [speed(now.wind_speed_10m), compass(now.wind_direction_10m)].join(' ').trim()],
			['fa-wind', th('Gusts'), speed(now.wind_gusts_10m)],
			['fa-droplet', th('Humidity'), percent(now.relative_humidity_2m)],
			['fa-cloud-rain', th('Rain now'), rain > 0 ? Number(rain).toFixed(1) + ' mm' : th('No rain')],
			['fa-umbrella', th('Chance of rain'), percent(today('precipitation_probability_max'))],
			['fa-sun', th('UV index'), typeof today('uv_index_max') === 'number' ? String(today('uv_index_max')) : ''],
			['fa-sun', th('Sunrise'), clock(today('sunrise'))],
			['fa-moon', th('Sunset'), clock(today('sunset'))],
		].filter((fact) => fact[2]);
		const feels = degrees(now.apparent_temperature);
		panel.innerHTML = `
			<div class="flex items-center gap-3.5">
				<i class="fa-solid ${weather.icon} ${weather.color} text-4xl" aria-hidden="true"></i>
				<div class="flex-1 min-w-0">
					<p class="text-3xl font-bold leading-none">${degrees(now.temperature_2m)}</p>
					<p class="meta mt-1">${esc(weather.desc)}${feels ? ' · ' + th('Feels like {temperature}', { temperature: feels }) : ''}</p>
				</div>
				<div class="meta self-start text-right">${cfg.label ? `<p><i class="fa-solid fa-location-dot" aria-hidden="true"></i> ${esc(String(cfg.label))}</p>` : ''}${range ? `<p>${range}</p>` : ''}</div>
			</div>
			<dl class="weather-facts">${facts.map(([icon, name, value]) => `<div><i class="fa-solid ${icon}" aria-hidden="true"></i><dt>${name}</dt><dd>${esc(value)}</dd></div>`).join('')}</dl>
			<p class="meta">${th('Last updated: {time}', { time: clock(now.time) })} · Open-Meteo</p>`;
		widget.hidden = false;
	}

	const CACHE_VERSION = 'v2'; // Increment to invalidate old caches

	async function fetchWeather(lat, lon, config, cache, retryCount = 0) {
		const now = Date.now();
		// cross-session cache via localStorage with version migration
		// Round coordinates to 3 decimal places (~100m precision) to prevent cache bloat from geolocation variance
		const latKey = lat.toFixed(3);
		const lonKey = lon.toFixed(3);
		const tzKey = config.timezone ? config.timezone : 'auto';
		const viewKey = config.view || 'compact';
		const unitsKey = (config.units || 'metric');
		const storageKey = `weatherCache:${CACHE_VERSION}:${latKey},${lonKey}:${unitsKey}:${viewKey}:${tzKey}`;
		
		// Clear old cache versions
		try {
			const allKeys = Object.keys(localStorage);
			allKeys.forEach(k => {
				if (k.startsWith('weatherCache:') && !k.startsWith(`weatherCache:${CACHE_VERSION}:`)) {
					localStorage.removeItem(k);
				}
			});
		} catch(_) {}
		
		try{
			const raw = localStorage.getItem(storageKey);
			if (raw) {
				const obj = JSON.parse(raw);
				if (obj && obj.data && obj.data.current && obj.data.current.time) {
					// Use API's timestamp instead of cache storage time
					const apiTime = new Date(obj.data.current.time).getTime();
					const ageMs = now - apiTime;
					
					if (ageMs < TTL_MS && ageMs >= 0) { // ageMs >= 0 prevents future timestamps
						cache.data = obj.data; 
						cache.time = apiTime; // Store API time, not cache time
						return obj.data;
					}
				}
			}
		}catch(_){}

		const params = new URLSearchParams({
			latitude: lat,
			longitude: lon,
			current: 'is_day,apparent_temperature,relative_humidity_2m,temperature_2m,precipitation,rain,weather_code,wind_gusts_10m,wind_speed_10m,wind_direction_10m',
			temperature_unit: config.units === 'imperial' ? 'fahrenheit' : 'celsius',
			windspeed_unit: config.units === 'imperial' ? 'mph' : 'kmh',
			precipitation_unit: 'mm'
		});

		if ((config.view || 'compact') === 'detailed') {
			params.append('daily', 'sunrise,sunset,uv_index_max,precipitation_probability_max,temperature_2m_max,temperature_2m_min');
		}

		params.append('timezone', config.timezone ? config.timezone : 'auto');

		try {
			// Use server-side proxy to avoid CORS issues. For the place in the settings the server asks
			// Open-Meteo itself and shares its 15-minute cache with the API, so no parameters are sent.
			const url = config.fromConfig ? '/api/weather' : `/api/weather?${params}`;
			const response = await fetch(url);
			if (!response.ok) {
				throw new Error(`Weather API returned ${response.status}`);
			}

			const data = await response.json();
			// Use API's timestamp for cache management
			const apiTime = data.current && data.current.time ? new Date(data.current.time).getTime() : now;
			cache.data = data;
			cache.time = apiTime;
			try{ localStorage.setItem(storageKey, JSON.stringify({ data })); }catch(_){ /* ignore quota */ }
			return data;
		} catch (error) {
			// Retry with exponential backoff (max 3 attempts)
			if (retryCount < 2) {
				const delay = Math.pow(2, retryCount) * 1000; // 1s, 2s
				console.warn(`Weather fetch failed, retrying in ${delay}ms...`, error);
				await new Promise(resolve => setTimeout(resolve, delay));
				return fetchWeather(lat, lon, config, cache, retryCount + 1);
			}
			throw error; // Final failure after retries
		}
	}

	async function start(config, lat, lon) {
		if (!(Math.abs(lat) <= 90 && Math.abs(lon) <= 180)) {
			displayError(th('Invalid coordinates. Latitude must be -90 to 90, longitude -180 to 180.'));
			return;
		}
		const cache = { data: null, time: null };
		const load = async () => {
			try {
				displayWeather(await fetchWeather(lat, lon, config, cache), config);
			} catch (error) {
				console.error('Weather fetch error:', error);
				// Weather from a moment ago is better than an error in its place
				if (!cache.data) displayError(th('Failed to load weather data'));
			}
		};
		await load();
		setInterval(load, TTL_MS);
	}

	if (!widget) return;
	let config = {};
	try { config = JSON.parse(document.getElementById('weatherConfigData').textContent) || {}; } catch (e) {}
	config.units = config.units || 'metric';
	config.view = config.view || 'compact';
	if (config.latitude && config.longitude) {
		config.fromConfig = true;
		start(config, parseFloat(config.latitude), parseFloat(config.longitude));
	} else if ('geolocation' in navigator && window.isSecureContext) {
		navigator.geolocation.getCurrentPosition(
			(position) => start(config, position.coords.latitude, position.coords.longitude),
			() => displayError(th('Unable to get your location. Please fill in coordinates in the settings'))
		);
	} else {
		displayError(th('Geolocation is not available in this context. This may be because the site is not served over HTTPS, or your browser does not support it. Please fill in coordinates in the settings'));
	}
})();
