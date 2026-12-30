<script lang="ts">
	import { t } from '#lib/i18n.svelte.ts';
	import { page } from '$app/state';
	import { api, errorText } from '#lib/api.ts';
	import DownloadCard from '#lib/components/DownloadCard.svelte';
	import SupportedSites from '#lib/components/SupportedSites.svelte';
	import TargetPicker from '#lib/components/TargetPicker.svelte';
	import Icon from '#lib/components/Icon.svelte';
	import Thumb from '#lib/components/Thumb.svelte';
	import { masked, reveal, shown } from '#lib/hidden.svelte.ts';
	import { bytes, duration } from '#lib/format.ts';
	import { applyEvent, onResync, subscribe } from '#lib/live.svelte.ts';
	import { session } from '#lib/session.svelte.ts';
	import { toast } from '#lib/toast.svelte.ts';
	import type { Download, Preset, ProbeResult } from '#lib/types.ts';
	import { onMount } from 'svelte';

	const QUEUE = new Set(['queued', 'downloading', 'processing', 'failed', 'canceled']);

	let url = $state('');
	let probing = $state(false);
	let probeError = $state('');
	let result = $state<ProbeResult | null>(null);
	let selected = $state<Set<number>>(new Set());
	let ownFolder = $state(true);
	// Hide the download (privacy mode); preset for 18+ when the account wants that.
	let hideIt = $state(false);
	let forcing = $state(false);
	let filter = $state('');

	let presets = $state<Preset[]>([]);
	let presetId = $state<number | null>(null);
	let submitting = $state(false);
	// Only a part of a single video, or one of the formats the site offers.
	let from = $state('');
	let to = $state('');
	let formatId = $state('');
	let folderId = $state<number | null>(null);
	let series = $state('');

	/** "1:02:03", "2:30" or "45" in seconds; null when empty, NaN when it is no time. */
	function seconds(text: string): number | null {
		const value = text.trim().replace(',', '.');
		if (!value) return null;
		if (!/^(\d+:){0,2}\d+(\.\d+)?$/.test(value)) return NaN;
		return value.split(':').reduce((sum, part) => sum * 60 + Number(part), 0);
	}

	let queue = $state<Download[]>([]);
	let recent = $state<Download[]>([]);
	let loaded = $state(false);

	const activeCount = $derived(queue.filter((d) => d.status !== 'failed' && d.status !== 'canceled').length);
	const finishedCount = $derived(queue.length - activeCount);
	const entries = $derived(result?.entries ?? []);
	const knownCount = $derived(entries.filter((e) => e.known).length);
	const visibleEntries = $derived(
		filter ? entries.filter((e) => e.title.toLowerCase().includes(filter.toLowerCase())) : entries
	);

	onMount(() => {
		load();
		const unsub = subscribe((e) => {
			// Administrators also hear about the downloads of others.
			queue = applyEvent(queue, e, (d) => QUEUE.has(d.status) && d.user_id === session.user?.id);
			if (e.event === 'download' && e.data.status === 'completed' && e.data.user_id === session.user?.id) {
				recent = [e.data, ...recent.filter((d) => d.id !== e.data.id)].slice(0, 6);
			}
			if (e.event === 'download_removed') recent = recent.filter((d) => d.id !== e.data.id);
		});
		// Opened via the PWA share sheet or a bookmarklet: /?url=...
		const shared = page.url.searchParams.get('url') ?? page.url.searchParams.get('text');
		const match = shared?.match(/https?:\/\/\S+/);
		if (match) {
			url = match[0];
			probe();
		}
		const unsync = onResync(load);
		return () => {
			unsub();
			unsync();
		};
	});

	async function load() {
		try {
			await fetchLists();
		} catch (err) {
			toast(errorText(err), 'error');
		} finally {
			loaded = true;
		}
	}

	async function fetchLists() {
		const [p, q, r] = await Promise.all([
			api.get<{ items: Preset[] }>('/api/presets'),
			api.get<{ items: Download[] }>('/api/downloads?view=queue&limit=500'),
			api.get<{ items: Download[] }>('/api/downloads?view=library&limit=6')
		]);
		presets = p.items;
		const preferred = session.user?.default_preset_id;
		// Keep what was picked when the lists are only refreshed.
		presetId = presets.find((x) => x.id === presetId)?.id ?? presets.find((x) => x.id === preferred)?.id ?? presets[0]?.id ?? null;
		queue = q.items;
		recent = r.items;
	}

	async function probe(e?: SubmitEvent) {
		e?.preventDefault();
		if (!url.trim()) return;
		probing = true;
		probeError = '';
		result = null;
		filter = from = to = formatId = series = '';
		folderId = null; // a media folder is picked for each download anew
		try {
			result = await api.post<ProbeResult>('/api/probe', { url: url.trim() });
			// Pasting a playlist again is usually about its new videos.
			const all = result.entries ?? [];
			const fresh = all.filter((x) => !x.known);
			selected = new Set((fresh.length ? fresh : all).map((x) => x.index));
			hideIt = !!session.user?.auto_hide_adult && (result.age_limit ?? 0) >= 18;
		} catch (err) {
			probeError = errorText(err);
		} finally {
			probing = false;
		}
	}

	function toggle(index: number) {
		const next = new Set(selected);
		if (next.has(index)) next.delete(index);
		else next.add(index);
		selected = next;
	}

	function selectAll(on: boolean) {
		const next = new Set(selected);
		for (const e of visibleEntries) {
			if (on) next.add(e.index);
			else next.delete(e.index);
		}
		selected = next;
	}

	async function submit() {
		if (!result || presetId == null) return;
		const isList = result.type === 'playlist';
		const items = isList
			? entries.filter((e) => selected.has(e.index)).map((e) => ({ ...e, video_id: e.video_id ?? null }))
			: [
					{
						url: result.url,
						video_id: result.video_id,
						title: result.title,
						uploader: result.uploader,
						thumbnail: result.thumbnail,
						duration: result.duration,
						age_limit: result.age_limit ?? null
					}
				];
		if (!items.length) return;
		const [start, end] = isList ? [null, null] : [seconds(from), seconds(to)];
		if (Number.isNaN(start) || Number.isNaN(end)) return toast(t('Bitte Zeiten wie 1:30 oder 1:02:03 angeben'), 'error');
		submitting = true;
		try {
			await api.post('/api/downloads', {
				preset_id: presetId,
				items,
				playlist_title: isList ? result.title : null,
				own_folder: ownFolder,
				hidden: hideIt,
				start,
				end,
				format_id: isList ? null : formatId || null,
				folder_id: folderId,
				series: series || null
			});
			toast(items.length === 1 ? t('Zur Warteschlange hinzugefügt') : t('{n} Videos zur Warteschlange hinzugefügt', { n: items.length }));
			result = null;
			url = '';
		} catch (err) {
			toast(errorText(err), 'error');
		} finally {
			submitting = false;
		}
	}

	// The check failed, but the download itself may still work (timeouts,
	// listings that fail while single videos work, after a yt-dlp update).
	async function downloadAnyway() {
		if (presetId == null || !url.trim()) return;
		forcing = true;
		try {
			await api.post('/api/downloads', { preset_id: presetId, items: [{ url: url.trim() }], hidden: hideIt, force: true, folder_id: folderId });
			toast(t('Zur Warteschlange hinzugefügt – Tubesy sucht notfalls selbst nach dem Video auf der Seite.'));
			probeError = '';
			url = '';
		} catch (err) {
			toast(errorText(err), 'error');
		} finally {
			forcing = false;
		}
	}

	async function clearFinished() {
		try {
			await api.post('/api/downloads/clear', { statuses: ['failed', 'canceled'] });
		} catch (err) {
			toast(errorText(err), 'error');
		}
	}
</script>

<section class="mx-auto max-w-3xl">
	<h1 class="text-2xl font-semibold tracking-tight">{t('Neuer Download')}</h1>
	<p class="mt-1 text-sm text-muted">{t('YouTube-Videos, Playlists und Kanäle sowie viele weitere Seiten.')}</p>

	<form class="mt-5 flex flex-col gap-2 sm:flex-row" onsubmit={probe}>
		<div class="relative flex-1">
			<Icon name="link" size={16} class="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-muted" />
			<input
				class="input h-11 pl-9 text-base sm:text-sm"
				placeholder="https://www.youtube.com/watch?v=…"
				aria-label={t('Link zum Video, zur Playlist oder zum Kanal')}
				bind:value={url}
				type="url"
				inputmode="url"
				required
			/>
		</div>
		<button class="btn-primary h-11 px-5" disabled={probing || !url.trim()}>
			{#if probing}<Icon name="loader" size={16} />{t('Wird geprüft…')}{:else}<Icon name="search" size={16} />{t('Prüfen')}{/if}
		</button>
	</form>

	<SupportedSites />

	{#if probeError}
		<div role="alert" class="mt-3 rounded-lg bg-danger-soft px-3 py-2.5 text-sm text-danger">
			<div class="flex items-start gap-2"><Icon name="alert" size={16} class="mt-0.5 shrink-0" /><span class="min-w-0 break-words">{probeError}</span></div>
			<div class="mt-2.5 flex flex-wrap items-center gap-2 border-t border-danger/20 pt-2.5 text-text">
				<span class="text-xs text-muted">{t('Tubesy kann selbst auf der Seite nach dem Video suchen.')}</span>
				<span class="ml-auto"></span>
				<select class="input h-8 w-auto max-w-full min-w-0 py-0.5 text-xs" bind:value={presetId} aria-label={t('Preset')}>
					{#each presets as p (p.id)}<option value={p.id}>{p.name}</option>{/each}
				</select>
				<label class="flex items-center gap-1.5 text-xs"><input type="checkbox" bind:checked={hideIt} /> {t('Ausblenden')}</label>
				<button class="btn-secondary h-8 px-3 py-1 text-xs" disabled={forcing || presetId == null} onclick={downloadAnyway}>
					{#if forcing}<Icon name="loader" size={14} />{:else}<Icon name="download" size={14} />{/if}{t('Trotzdem herunterladen')}
				</button>
			</div>
		</div>
	{/if}

	{#if result}
		<div class="card mt-4 overflow-hidden">
			<div class="flex gap-3 p-4 sm:gap-4">
				<Thumb src={result.thumbnail ?? entries[0]?.thumbnail ?? null} class="aspect-video w-28 self-start sm:w-44" />
				<div class="min-w-0 flex-1">
					<span class="badge bg-surface-2 text-muted">
						{result.type === 'playlist' ? t('Playlist · {n} Videos', { n: result.count ?? 0 }) : (result.extractor ?? 'Video')}
					</span>
					{#if (result.age_limit ?? 0) >= 18}<span class="badge ml-1 bg-danger-soft text-danger">18+</span>{/if}
					<p class="mt-1.5 line-clamp-2 font-semibold">{result.title ?? result.url}</p>
					<p class="mt-0.5 text-sm text-muted">
						{result.uploader ?? ''}{#if result.duration}{result.uploader ? ' · ' : ''}{duration(result.duration)}{/if}
					</p>
					{#if result.known}
						<p class="mt-2 flex items-center gap-1.5 text-sm text-warn"><Icon name="check" size={14} />{t('Dieses Video hast du schon. Ein weiterer Download wird als eigene Datei gespeichert.')}</p>
					{:else if knownCount}
						<p class="mt-2 flex items-center gap-1.5 text-sm text-muted"><Icon name="check" size={14} />{t('{n} davon hast du schon.', { n: knownCount })}</p>
					{/if}
				</div>
			</div>

			{#if result.type === 'playlist'}
				<div class="border-t border-border">
					<div class="flex flex-wrap items-center gap-2 px-4 py-2.5">
						<input class="input h-8 max-w-56 py-1" placeholder={t('Filtern…')} aria-label={t('Playlist filtern')} bind:value={filter} />
						<button class="btn-ghost h-8 px-2.5 py-1" onclick={() => selectAll(true)}>{t('Alle')}</button>
						<button class="btn-ghost h-8 px-2.5 py-1" onclick={() => selectAll(false)}>{t('Keine')}</button>
						<span class="ml-auto text-sm text-muted">{t('{n} von {total} ausgewählt', { n: selected.size, total: entries.length })}</span>
					</div>
					<ul class="max-h-80 overflow-y-auto border-t border-border">
						{#each visibleEntries as entry (entry.index)}
							<li>
								<label class="flex cursor-pointer items-center gap-3 px-4 py-2 hover:bg-surface-2">
									<input type="checkbox" checked={selected.has(entry.index)} onchange={() => toggle(entry.index)} />
									<span class="w-8 text-right text-xs text-muted tabular-nums">{entry.index}</span>
									<span class="min-w-0 flex-1 line-clamp-2 wrap-anywhere sm:line-clamp-1 text-sm {entry.known ? 'text-muted' : ''}">{entry.title}</span>
									{#if entry.known}<span class="badge bg-surface-2 text-muted">{t('schon da')}</span>{/if}
									<span class="text-xs text-muted tabular-nums">{duration(entry.duration)}</span>
								</label>
							</li>
						{/each}
					</ul>
				</div>
			{/if}

			{#if result.type !== 'playlist'}
				<details class="border-t border-border px-4 py-3 text-sm">
					<summary class="cursor-pointer font-medium text-muted hover:text-text">{t('Ausschnitt oder Format wählen')}{from || to || formatId ? ' ●' : ''}</summary>
					<div class="mt-3 grid gap-3 sm:grid-cols-4">
						<label><span class="label text-xs">{t('Von')}</span><input class="input" bind:value={from} placeholder="0:00" inputmode="numeric" /></label>
						<label><span class="label text-xs">{t('Bis')}</span><input class="input" bind:value={to} placeholder={result.duration ? duration(result.duration) : t('Ende')} inputmode="numeric" /></label>
						{#if result.formats?.length && presets.find((p) => p.id === presetId)?.options.mode !== 'audio'}
							<label class="sm:col-span-2"><span class="label text-xs">{t('Format')}</span>
								<select class="input" bind:value={formatId}>
									<option value="">{t('wie im Preset')}</option>
									{#each result.formats as f (f.id)}<option value={f.id}>{f.height}p{f.fps && f.fps > 30 ? f.fps : ''} · {f.codec} · {f.ext}{f.size ? ` · ${bytes(f.size)}` : ''}</option>{/each}
								</select>
							</label>
						{/if}
					</div>
					<p class="hint mt-2">{t('Ein Ausschnitt wird neu kodiert, damit er genau dort beginnt. Das dauert etwas länger.')}</p>
				</details>
			{/if}

			<div class="grid gap-3 border-t border-border px-4 py-3 empty:hidden sm:grid-cols-2">
				<TargetPicker bind:folderId bind:series seriesHint={(result.type === 'playlist' ? result.title : result.uploader) ?? ''} />
			</div>

			<!-- Wraps as a whole: the card is never wide enough for all of it in every language. -->
			<div class="flex flex-wrap items-center gap-x-5 gap-y-3 border-t border-border bg-surface-2/50 px-4 py-3">
				<label class="flex max-w-full items-center gap-2 text-sm">
					<span class="text-muted">{t('Preset')}</span>
					<select class="input h-9 w-auto min-w-0 py-1" bind:value={presetId}>
						{#each presets as p (p.id)}<option value={p.id}>{p.name}</option>{/each}
					</select>
				</label>
				{#if result.type === 'playlist'}
					<label class="flex items-center gap-2 text-sm whitespace-nowrap text-muted">
						<input type="checkbox" bind:checked={ownFolder} /> {t('Eigener Ordner')}
					</label>
				{/if}
				<label class="flex items-center gap-2 text-sm whitespace-nowrap text-muted" title={t('Verdeckt anzeigen und nie an Dashboards wie Heimdeck geben')}>
					<input type="checkbox" bind:checked={hideIt} /> <Icon name="eye-off" size={14} />{t('Ausblenden')}
				</label>
				<div class="ml-auto flex flex-wrap justify-end gap-2 max-sm:w-full">
					<button class="btn-ghost" onclick={() => (result = null)}>{t('Verwerfen')}</button>
					{#if result.type === 'playlist'}
						<a class="btn-secondary" href="/subscriptions?url={encodeURIComponent(result.url)}" title={t('Neue Videos künftig von selbst herunterladen')}>
							<Icon name="rss" size={16} />{t('Abonnieren')}
						</a>
					{/if}
					<button class="btn-primary max-sm:w-full" disabled={submitting || (result.type === 'playlist' && !selected.size)} onclick={submit}>
						{#if submitting}<Icon name="loader" size={16} />{:else}<Icon name="download" size={16} />{/if}
						{result.type === 'playlist' ? t('{n} herunterladen', { n: selected.size }) : t('Herunterladen')}
					</button>
				</div>
			</div>
		</div>
	{/if}
</section>

<section class="mx-auto mt-10 max-w-3xl">
	<div class="mb-3 flex flex-wrap items-center gap-x-3 gap-y-1">
		<h2 class="text-lg font-semibold">{t('Warteschlange')}</h2>
		{#if activeCount}<span class="badge bg-info-soft whitespace-nowrap text-info">{t('{n} aktiv', { n: activeCount })}</span>{/if}
		{#if finishedCount}
			<button class="btn-ghost ml-auto h-8 px-2.5 py-1 text-xs" onclick={clearFinished}>{t('Fehler & Abbrüche entfernen')}</button>
		{/if}
	</div>
	{#if !loaded}
		<div class="flex justify-center py-10 text-muted"><Icon name="loader" /></div>
	{:else if queue.length === 0}
		<div class="card flex flex-col items-center px-6 py-10 text-center">
			<div class="mb-3 flex size-11 items-center justify-center rounded-full bg-surface-2 text-muted"><Icon name="download" /></div>
			<p class="font-medium">{t('Keine laufenden Downloads')}</p>
			<p class="mt-1 text-sm text-muted">{t('Füge oben eine URL ein, um loszulegen.')}</p>
		</div>
	{:else}
		<div class="space-y-2">
			{#each queue as d (d.id)}<DownloadCard {d} />{/each}
		</div>
	{/if}
</section>

{#if recent.length}
	<section class="mx-auto mt-10 max-w-3xl">
		<div class="mb-3 flex items-center">
			<h2 class="text-lg font-semibold">{t('Zuletzt fertig')}</h2>
			<a href="/library" class="tap ml-auto text-sm font-medium text-accent hover:underline">{t('Zur Bibliothek')}</a>
		</div>
		<div class="space-y-2">
			{#each recent as raw (raw.id)}
				{@const d = shown(raw)}
				<div class="card flex items-center gap-3 p-2.5">
					<Thumb src={d.thumbnail} mode={d.mode} masked={masked(raw)} class="aspect-video w-20" />
					<div class="min-w-0 flex-1">
						{#if masked(raw)}
							<p class="truncate text-sm font-medium text-muted">{t('Ausgeblendetes Video')}</p>
							<button class="tap py-1 text-xs font-medium text-accent hover:underline" onclick={() => reveal(d.id).catch((err) => toast(errorText(err), 'error'))}>
								{t('Antippen zum Anzeigen')}
							</button>
						{:else}
							<p class="truncate text-sm font-medium">{d.title}</p>
							<p class="truncate text-xs text-muted">{d.filename}</p>
						{/if}
					</div>
					<a class="btn-icon" href="/api/downloads/{d.id}/file" title={t('Herunterladen')} aria-label="{t('Herunterladen')}: {masked(raw) ? t('Ausgeblendetes Video') : d.title}"><Icon name="download" /></a>
				</div>
			{/each}
		</div>
	</section>
{/if}
