<script lang="ts">
	import { api } from '#lib/api.ts';
	import { t } from '#lib/i18n.svelte.ts';
	import type { MediaFolder } from '#lib/types.ts';
	import { onMount } from 'svelte';

	// Shows nothing as long as no media folder is set up.
	let {
		folderId = $bindable(),
		series = $bindable(),
		seriesHint = '',
		class: klass = ''
	}: { folderId: number | null; series: string; seriesHint?: string; class?: string } = $props();

	let folders = $state<MediaFolder[]>([]);
	const isSeries = $derived(folders.find((f) => f.id === folderId)?.kind === 'series');

	onMount(async () => {
		folders = await api.get<MediaFolder[]>('/api/folders').catch(() => []);
	});
</script>

{#if folders.length}
	<label class={klass}><span class="label text-xs">{t('Ablegen in')}</span>
		<select class="input" bind:value={folderId}>
			<option value={null}>{t('Meine Downloads')}</option>
			{#each folders as f (f.id)}<option value={f.id}>{f.name}</option>{/each}
		</select>
	</label>
	{#if isSeries}
		<label class={klass}><span class="label text-xs">{t('Name der Serie')}</span>
			<input class="input" bind:value={series} maxlength="200" placeholder={seriesHint || t('wie Playlist oder Kanal')} />
		</label>
	{/if}
{/if}
