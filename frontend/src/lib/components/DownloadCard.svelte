<script lang="ts">
	import { locale, t, tServer } from '#lib/i18n.svelte.ts';
	import { api, errorText } from '#lib/api.ts';
	import { bytes, duration, eta, relative } from '#lib/format.ts';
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

<div class="card flex gap-3 p-3">
	<Thumb src={d.thumbnail} mode={d.mode} masked={veiled} class="aspect-video w-28 self-start sm:w-36" />
	<div class="min-w-0 flex-1">
		<div class="flex items-start justify-between gap-2">
			<div class="min-w-0">
				{#if veiled}
					<p class="flex flex-wrap items-center gap-2 font-medium text-muted">
						{t('Ausgeblendetes Video')}
						<button class="btn-ghost h-6 px-2 py-0 text-xs" onclick={() => run(() => reveal(d.id))}><Icon name="eye" size={13} />{t('Anzeigen')}</button>
					</p>
				{:else}
					<p class="truncate font-medium" title={d.title ?? d.url}>{d.title ?? d.url}</p>
				{/if}
				<p class="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-muted">
					{#if showUser && d.username}<span class="font-medium text-text">@{d.username}</span>{/if}
					{#if d.uploader}<span class="truncate">{d.uploader}</span>{/if}
					{#if d.duration}<span>{duration(d.duration)}</span>{/if}
					{#if d.preset_name}<span>{d.preset_name}</span>{/if}
					{#if d.playlist_title}<span class="inline-flex items-center gap-1"><Icon name="folder" size={12} />{d.playlist_title}</span>{/if}
				</p>
			</div>
			<div class="flex shrink-0 items-center gap-0.5">
				<button
					class="btn-icon"
					title={d.hidden ? t('Einblenden') : t('Ausblenden')}
					disabled={busy}
					onclick={() => run(() => api.patch(`/api/downloads/${d.id}`, { hidden: !d.hidden }))}
				>
					<Icon name={d.hidden ? 'eye' : 'eye-off'} size={16} />
				</button>
				{#if d.status === 'queued' || active}
					<button class="btn-icon" title={t('Abbrechen')} disabled={busy} onclick={() => run(() => api.post(`/api/downloads/${d.id}/cancel`))}>
						<Icon name="x" />
					</button>
				{:else if d.status === 'failed' || d.status === 'canceled'}
					<button class="btn-icon" title={t('Erneut versuchen')} disabled={busy} onclick={() => run(() => api.post(`/api/downloads/${d.id}/retry`))}>
						<Icon name="retry" />
					</button>
					<button class="btn-icon" title={t('Aus Liste entfernen')} disabled={busy} onclick={() => run(() => api.del(`/api/downloads/${d.id}?delete_file=false`))}>
						<Icon name="trash" />
					</button>
				{/if}
			</div>
		</div>

		<div class="mt-2 flex items-center gap-2 text-xs">
			<StatusBadge status={d.status} />
			{#if active}
				<span class="text-muted">{tServer(d.stage ?? '')}</span>
				<span class="ml-auto tabular-nums text-muted">
					{#if d.status === 'downloading'}
						{#if d.progress > 0 || d.total_bytes}{d.progress.toFixed(1)} %{/if}
						{#if d.speed} · {bytes(d.speed)}/s{/if}
						{#if d.eta} · {t('noch {time}', { time: eta(d.eta) })}{/if}
					{/if}
				</span>
			{:else if d.status === 'queued'}
				<span class="text-muted">{t('hinzugefügt {when}', { when: relative(d.created_at) })}</span>
			{:else if d.status === 'completed'}
				<span class="text-muted">{bytes(d.file_size)} · {relative(d.finished_at)}</span>
			{/if}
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
		{#if d.status === 'failed' && d.error}
			<p class="mt-2 line-clamp-2 text-xs break-words text-danger" title={tServer(d.error)}>{tServer(d.error)}</p>
			{#if d.retry_at}
				<p class="mt-1 flex items-center gap-1.5 text-xs text-muted">
					<Icon name="retry" size={12} />{t('Neuer Versuch von selbst: {when}', { when: new Date(d.retry_at).toLocaleString(locale(), { dateStyle: 'short', timeStyle: 'short' }) })}
				</p>
			{/if}
		{/if}
	</div>
</div>

{#if d.assist && mine}<HumanCheck id={d.id} bind:open={checkOpen} />{/if}
