<script lang="ts">
	import { api, errorText } from '#lib/api.ts';
	import { bytes } from '#lib/format.ts';
	import { t } from '#lib/i18n.svelte.ts';
	import { toast } from '#lib/toast.svelte.ts';
	import type { MediaFolder } from '#lib/types.ts';
	import Icon from './Icon.svelte';
	import Modal from './Modal.svelte';
	import { onMount } from 'svelte';

	interface Folder extends MediaFolder {
		path: string;
		for_users: boolean;
		ok: boolean;
		free_bytes: number | null;
		downloads: number;
	}

	const KINDS: [Folder['kind'], string, string][] = [
		['series', 'Serien', 'Serie/Season 2026/Serie - S2026E529 - Titel.mp4'],
		['movies', 'Filme', 'Titel (2026)/Titel (2026).mp4'],
		['videos', 'Videos', 'Kanal/Titel.mp4'],
		['music', 'Musik', 'Kanal/Titel.mp3']
	];

	let items = $state<Folder[]>([]);
	let open = $state(false);
	let busy = $state(false);
	let id = $state<number | null>(null);
	let form = $state({ name: '', kind: 'series' as Folder['kind'], path: '', for_users: false });

	async function load() {
		try {
			items = await api.get<Folder[]>('/api/admin/folders');
		} catch (err) {
			toast(errorText(err), 'error');
		}
	}
	onMount(load);

	function edit(f?: Folder) {
		id = f?.id ?? null;
		form = f ? { name: f.name, kind: f.kind, path: f.path, for_users: f.for_users } : { name: '', kind: 'series', path: '', for_users: false };
		open = true;
	}

	async function save(e: SubmitEvent) {
		e.preventDefault();
		busy = true;
		try {
			if (id == null) await api.post('/api/admin/folders', form);
			else await api.put(`/api/admin/folders/${id}`, form);
			open = false;
			await load();
		} catch (err) {
			toast(errorText(err), 'error');
		} finally {
			busy = false;
		}
	}

	async function remove(f: Folder) {
		if (!confirm(t('„{name}“ aus Tubesy entfernen? {n} Einträge verschwinden aus der Bibliothek von Tubesy. Die Dateien bleiben im Ordner.', { name: f.name, n: f.downloads }))) return;
		try {
			await api.del(`/api/admin/folders/${f.id}`);
			await load();
		} catch (err) {
			toast(errorText(err), 'error');
		}
	}
</script>

<section class="card p-5">
	<h2 class="font-semibold">{t('Medienordner')}</h2>
	<p class="mt-1 text-xs text-muted">{t('Fertige Downloads werden in den gewählten Ordner verschoben und passend für Jellyfin, Emby und Plex benannt.')}</p>
	{#if items.length}
		<ul class="mt-4 space-y-2">
			{#each items as f (f.id)}
				<li class="flex items-center gap-2 rounded-lg border border-border px-3 py-2">
					<div class="min-w-0 flex-1">
						<p class="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm font-medium">{f.name} <span class="badge bg-surface-2 text-muted">{t(KINDS.find(([k]) => k === f.kind)?.[1] ?? '')}</span></p>
						<p class="text-xs text-muted wrap-anywhere">{f.path}</p>
						<p class="text-xs {f.ok ? 'text-muted' : 'text-danger'}">{f.ok ? t('{size} frei · {n} Videos von Tubesy', { size: bytes(f.free_bytes), n: f.downloads }) : t('nicht erreichbar oder nicht beschreibbar')}</p>
					</div>
					<button class="btn-icon" title={t('Bearbeiten')} aria-label="{t('Bearbeiten')}: {f.name}" onclick={() => edit(f)}><Icon name="edit" size={16} /></button>
					<button class="btn-icon hover:text-danger" title={t('Entfernen')} aria-label="{t('Entfernen')}: {f.name}" onclick={() => remove(f)}><Icon name="trash" size={16} /></button>
				</li>
			{/each}
		</ul>
	{/if}
	<button class="btn-secondary mt-4" onclick={() => edit()}><Icon name="plus" size={16} />{t('Ordner hinzufügen')}</button>
</section>

<Modal bind:open title={id == null ? t('Ordner hinzufügen') : t('Ordner bearbeiten')}>
	<form id="media-folder" class="space-y-4" onsubmit={save}>
		<label class="block"><span class="label">{t('Name')}</span><input class="input" bind:value={form.name} maxlength="64" required placeholder={t('z. B. Serien')} /></label>
		<label class="block">
			<span class="label">{t('Art')}</span>
			<select class="input" bind:value={form.kind}>{#each KINDS as [value, label] (value)}<option {value}>{t(label)}</option>{/each}</select>
			<span class="hint break-words">{KINDS.find(([k]) => k === form.kind)?.[2]}</span>
		</label>
		<label class="block">
			<span class="label">{t('Pfad')}</span>
			<input class="input font-mono text-xs" bind:value={form.path} required placeholder="/media/serien" />
			<span class="hint">{t('Bei Docker den Pfad im Container angeben. Der Ordner muss dafür als Volume eingebunden sein.')}</span>
		</label>
		<label class="flex items-start gap-2 text-sm"><input type="checkbox" class="mt-0.5" bind:checked={form.for_users} />
			<span>{t('Auch für normale Benutzer')}<span class="hint">{t('Wenn ausgeschaltet, können nur Administratoren diesen Ordner auswählen.')}</span></span></label>
	</form>
	{#snippet footer()}
		<button class="btn-ghost" onclick={() => (open = false)}>{t('Abbrechen')}</button>
		<button class="btn-primary" form="media-folder" disabled={busy}>{t('Speichern')}</button>
	{/snippet}
</Modal>
