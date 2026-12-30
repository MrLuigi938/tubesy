<script lang="ts">
	import { t, tServer } from '#lib/i18n.svelte.ts';
	import { toast } from '#lib/toast.svelte.ts';
	import Icon from './Icon.svelte';
	import Modal from './Modal.svelte';

	let file = $state<File | null>(null);
	let open = $state(false);
	let busy = $state(false);

	function pick(e: Event) {
		const input = e.currentTarget as HTMLInputElement;
		file = input.files?.[0] ?? null;
		input.value = '';
		open = !!file;
	}

	async function restore() {
		if (!file) return;
		busy = true;
		try {
			const r = await fetch('/api/admin/restore', { method: 'POST', headers: { 'X-Requested-With': 'Tubesy', 'Content-Type': 'application/zip' }, body: file });
			if (!r.ok) throw new Error((await r.json().catch(() => null))?.detail ?? `HTTP ${r.status}`);
			location.href = '/login';
		} catch (err) {
			toast(tServer((err as Error).message), 'error');
			busy = false;
		}
	}
</script>

<section class="card p-5">
	<h2 class="font-semibold">{t('Backup')}</h2>
	<p class="mt-1 text-xs text-muted">{t('Sichert Konten, Einstellungen, Presets, Abos und die Einträge der Bibliothek, aber nicht die Videos selbst.')}</p>
	<div class="mt-4 flex flex-wrap gap-2">
		<a class="btn-secondary" href="/api/admin/backup" download data-sveltekit-reload><Icon name="download" size={16} />{t('Backup herunterladen')}</a>
		<label class="btn-secondary cursor-pointer"><Icon name="retry" size={16} />{t('Wiederherstellen…')}<input type="file" accept=".zip,application/zip" class="sr-only" onchange={pick} /></label>
	</div>
	<p class="hint mt-3">{t('Die Datei enthält auch gespeicherte Cookies und API-Schlüssel samt dem Schlüssel dazu. Bewahre sie auf wie ein Passwort.')}</p>
</section>

<Modal bind:open title={t('Backup wiederherstellen?')} size="sm">
	<p class="text-sm">{t('Alles, was jetzt in Tubesy steht, wird durch „{name}“ ersetzt: Konten, Einstellungen, Abos und Bibliothek. Alle werden abgemeldet. Videodateien bleiben unberührt. Lade vorher ein Backup des jetzigen Stands herunter, wenn du ihn noch brauchst.', { name: file?.name ?? '' })}</p>
	{#snippet footer()}
		<button class="btn-ghost" onclick={() => (open = false)}>{t('Abbrechen')}</button>
		<button class="btn-danger" disabled={busy} onclick={restore}>{#if busy}<Icon name="loader" size={16} />{/if}{t('Ersetzen')}</button>
	{/snippet}
</Modal>
