<script lang="ts">
	import { locale, t, tServer } from '#lib/i18n.svelte.ts';
	import { api, errorText } from '#lib/api.ts';
	import { bytes, duration, eta, percent, relative } from '#lib/format.ts';
	import { masked, reveal, shown } from '#lib/hidden.svelte.ts';
	import { toast } from '#lib/toast.svelte.ts';
	import type { Download } from '#lib/types.ts';
	import { session } from '#lib/session.svelte.ts';
	import HumanCheck from './HumanCheck.svelte';
	import Icon from './Icon.svelte';
	import StatusBadge from './StatusBadge.svelte';
	import Thumb from './Thumb.svelte';

	let { d: raw, showUser = false }: { d: Download; showUser?: boolean } = $props();
	let busy = $state(false);
	// For hidden videos: the revealed fields once "Show" was tapped.
	const d = $derived(shown(raw));
	const veiled = $derived(masked(raw));

	// Until the title is known (or if there is none) the address stands in for it.
	const name = $derived(veiled ? t('Ausgeblendetes Video') : d.title || d.url);
	const numbers = $derived(
		[
			(d.progress > 0 || d.total_bytes) && percent(d.progress),
			d.speed && `${bytes(d.speed)}/s`,
			d.eta && t('noch {time}', { time: eta(d.eta) })
		]
			.filter(Boolean)
			.join(' · ')
	);

	// Long errors are cut to two lines; only then there is something to unfold.
	let errorBox: HTMLElement | undefined = $state();
	let errorSize = $state({ width: 0, height: 0 });
	let unfolded = $state(false);
	let cut = $state(false);
	$effect(() => {
		void [d.error, errorSize.width, errorSize.height];
		// Measured only while folded, so the button stays (and keeps the focus) when it is pressed.
		if (!unfolded && errorBox) cut = errorBox.scrollHeight > errorBox.clientHeight + 1;
	});

	const active = $derived(d.status === 'downloading' || d.status === 'processing');

	async function run(action: () => Promise<unknown>) {
		busy = true;
		try {
			await action();
		} catch (e) {
			toast(errorText(e), 'error');
		} finally {
			busy = false;
		}
	}

	// Only whoever started the download may answer the check; the window opens by itself.
	const mine = $derived(d.user_id === session.user?.id);
	let checkOpen = $state(false);
	$effect(() => {
		checkOpen = d.assist && mine;
	});
</script>

{#snippet actions()}
	<button
		class="btn-icon"
		title={d.hidden ? t('Einblenden') : t('Ausblenden')}
		aria-label="{d.hidden ? t('Einblenden') : t('Ausblenden')}: {name}"
		disabled={busy}
		onclick={() => run(() => api.patch(`/api/downloads/${d.id}`, { hidden: !d.hidden }))}
	>
		<Icon name={d.hidden ? 'eye' : 'eye-off'} size={16} />
	</button>
	{#if d.status === 'queued' || active}
		<button class="btn-icon" title={t('Abbrechen')} aria-label="{t('Abbrechen')}: {name}" disabled={busy} onclick={() => run(() => api.post(`/api/downloads/${d.id}/cancel`))}>
			<Icon name="x" />
		</button>
	{:else if d.status === 'failed' || d.status === 'canceled'}
		<button class="btn-icon" title={t('Erneut versuchen')} aria-label="{t('Erneut versuchen')}: {name}" disabled={busy} onclick={() => run(() => api.post(`/api/downloads/${d.id}/retry`))}>
			<Icon name="retry" />
		</button>
		<button class="btn-icon" title={t('Aus Liste entfernen')} aria-label="{t('Aus Liste entfernen')}: {name}" disabled={busy} onclick={() => run(() => api.del(`/api/downloads/${d.id}?delete_file=false`))}>
			<Icon name="trash" />
		</button>
	{/if}
{/snippet}

<!-- Follows its own width, not that of the window: narrow it puts the buttons below the title. -->
<div class="@container w-full min-w-0">
	<div class="card flex gap-3 p-3">
		<Thumb src={d.thumbnail} mode={d.mode} masked={veiled} class="aspect-video w-28 self-start @lg:w-36" />
		<div class="min-w-0 flex-1">
			<div class="flex items-start justify-between gap-2">
				<div class="min-w-0">
					{#if veiled}
						<p class="flex flex-wrap items-center gap-2 font-medium text-muted">
							{t('Ausgeblendetes Video')}
							<button class="btn-ghost h-6 px-2 py-0 text-xs" onclick={() => run(() => reveal(d.id))}><Icon name="eye" size={13} />{t('Anzeigen')}</button>
						</p>
					{:else}
						<p dir="auto" class="line-clamp-2 font-medium wrap-anywhere @lg:line-clamp-1 @lg:break-all" title={name}>{name}</p>
					{/if}
					<p class="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-muted">
						{#if showUser && d.username}<span class="font-medium text-text">@{d.username}</span>{/if}
						{#if d.uploader}<bdi class="max-w-full truncate" title={d.uploader}>{d.uploader}</bdi>{/if}
						{#if d.duration}<span>{duration(d.duration)}</span>{/if}
						{#if d.preset_name}<bdi class="max-w-full truncate" title={d.preset_name}>{d.preset_name}</bdi>{/if}
						{#if d.playlist_title}<span class="inline-flex max-w-full items-center gap-1"><Icon name="folder" size={12} class="shrink-0" /><bdi class="truncate" title={d.playlist_title}>{d.playlist_title}</bdi></span>{/if}
					</p>
				</div>
				<div class="hidden shrink-0 items-center gap-0.5 @lg:flex">{@render actions()}</div>
			</div>

			<div class="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
				<StatusBadge status={d.status} />
				{#if active}
					<span class="text-muted">{tServer(d.stage ?? '')}</span>
					<span class="tabular-nums text-muted @lg:ml-auto">
						{#if d.status === 'downloading'}{numbers}{/if}
					</span>
				{:else if d.status === 'queued'}
					<span class="text-muted">{t('hinzugefügt {when}', { when: relative(d.created_at) })}</span>
				{:else if d.status === 'completed'}
					<span class="text-muted">{bytes(d.file_size)} · {relative(d.finished_at)}</span>
				{/if}
				<span class="-my-1 ml-auto flex items-center @lg:hidden">{@render actions()}</span>
			</div>

			{#if d.assist && mine}
				<div class="mt-2 flex flex-wrap items-center gap-2 rounded-lg bg-warn-soft px-3 py-2 text-sm">
					<span class="flex-1 basis-48">{t('Die Seite fragt, ob du ein Mensch bist.')}</span>
					<button class="btn-primary h-8 px-3 py-1 text-xs" onclick={() => (checkOpen = true)}>{t('Fenster öffnen')}</button>
				</div>
			{/if}
			{#if active}
				<div class="mt-2 h-1.5 overflow-hidden rounded-full bg-surface-2">
					<div
						class="h-full rounded-full transition-[width] duration-500 {d.status === 'processing' ? 'animate-pulse bg-warn' : 'bg-accent'}"
						style="width: {d.status === 'processing' ? 100 : d.progress}%"
					></div>
				</div>
			{/if}
			{#if d.status === 'failed'}
				<p bind:this={errorBox} bind:clientWidth={errorSize.width} bind:clientHeight={errorSize.height} class="mt-2 text-xs text-danger wrap-anywhere {unfolded ? '' : 'line-clamp-2'}">
					{d.error ? tServer(d.error) : t('Der Grund ist nicht bekannt. Versuche es noch einmal.')}
				</p>
				{#if cut}
					<button class="tap py-1 text-xs font-medium text-accent hover:underline" aria-expanded={unfolded} onclick={() => (unfolded = !unfolded)}>
						{unfolded ? t('Meldung kürzen') : t('Ganze Meldung anzeigen')}
					</button>
				{/if}
				{#if d.retry_at}
					<p class="mt-1 flex items-center gap-1.5 text-xs text-muted">
						<Icon name="retry" size={12} />{t('Neuer Versuch von selbst: {when}', { when: new Date(d.retry_at).toLocaleString(locale(), { dateStyle: 'short', timeStyle: 'short' }) })}
					</p>
				{/if}
			{/if}
		</div>
	</div>
</div>

{#if d.assist && mine}<HumanCheck id={d.id} bind:open={checkOpen} />{/if}
