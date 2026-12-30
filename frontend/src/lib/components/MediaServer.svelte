<script lang="ts">
	import { api, errorText } from '#lib/api.ts';
	import { t } from '#lib/i18n.svelte.ts';
	import { toast } from '#lib/toast.svelte.ts';
	import { onMount } from 'svelte';

	interface Server {
		kind: '' | 'jellyfin' | 'emby' | 'plex';
		url: string;
		token_set: boolean;
	}

	let s = $state<Server>({ kind: '', url: '', token_set: false });
	let token = $state('');
	let busy = $state(false);

	onMount(async () => {
		try {
			s = await api.get<Server>('/api/admin/media-server');
		} catch (err) {
			toast(errorText(err), 'error');
		}
	});

	async function save(e: SubmitEvent) {
		e.preventDefault();
		busy = true;
		try {
			s = await api.put<Server>('/api/admin/media-server', { kind: s.kind, url: s.url, token: token || null });
			token = '';
			if (s.kind) await api.post('/api/admin/media-server/test');
			toast(s.kind ? t('Gespeichert – der Medienserver sucht jetzt nach neuen Videos') : t('Gespeichert'));
		} catch (err) {
			toast(errorText(err), 'error');
		} finally {
			busy = false;
		}
	}
</script>

<form class="card p-5" onsubmit={save}>
	<h2 class="font-semibold">{t('Medienserver')}</h2>
	<p class="mt-1 text-xs text-muted">{t('Nach fertigen Downloads sucht der Medienserver von selbst nach neuen Videos. Er muss die Medienordner oder den Download-Ordner von Tubesy als Bibliothek haben.')}</p>
	<div class="mt-4 space-y-3">
		<select class="input" bind:value={s.kind} aria-label={t('Medienserver')}>
			<option value="">{t('keiner')}</option>
			<option value="jellyfin">Jellyfin</option>
			<option value="emby">Emby</option>
			<option value="plex">Plex</option>
		</select>
		{#if s.kind}
			<label class="block"><span class="label">{t('Adresse')}</span><input class="input" bind:value={s.url} required inputmode="url" placeholder={s.kind === 'plex' ? 'http://192.168.1.10:32400' : 'http://192.168.1.10:8096'} /></label>
			<label class="block">
				<span class="label">{s.kind === 'plex' ? t('Plex-Token') : t('API-Schlüssel')}</span>
				<input class="input" type="password" bind:value={token} autocomplete="new-password" placeholder={s.token_set ? t('gespeichert – leer lassen zum Behalten') : ''} />
				{#if s.kind !== 'plex'}<span class="hint">{t('Anlegen im Medienserver unter Dashboard → API-Schlüssel.')}</span>{/if}
			</label>
		{/if}
	</div>
	<button class="btn-primary mt-4" disabled={busy}>{t('Speichern')}</button>
</form>
