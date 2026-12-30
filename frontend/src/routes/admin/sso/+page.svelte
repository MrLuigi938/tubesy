<script lang="ts">
	import { i18n, t } from '#lib/i18n.svelte.ts';
	import { api, errorText } from '#lib/api.ts';
	import { REPO } from '#lib/appinfo.svelte.ts';
	import { copyText } from '#lib/clipboard.ts';
	import Icon from '#lib/components/Icon.svelte';
	import Modal from '#lib/components/Modal.svelte';
	import { toast } from '#lib/toast.svelte.ts';
	import { onMount } from 'svelte';

	interface Provider {
		id: number;
		slug: string;
		name: string;
		kind: string;
		issuer: string;
		client_id: string;
		client_secret_set: boolean;
		scopes: string;
		enabled: boolean;
		auto_create: boolean;
		allowed_groups: string;
		admin_group: string;
		groups_claim: string;
		redirect_uri: string;
		users: number;
	}

	// Example addresses; what is in <> has to be replaced.
	const KINDS: { kind: string; name: string; issuer: string; scopes?: string; claim?: string }[] = [
		{ kind: 'authentik', name: 'Authentik', issuer: 'https://auth.example.com/application/o/<slug>/' },
		{ kind: 'authelia', name: 'Authelia', issuer: 'https://auth.example.com', scopes: 'openid profile email groups' },
		{ kind: 'keycloak', name: 'Keycloak', issuer: 'https://auth.example.com/realms/<realm>' },
		{ kind: 'pocketid', name: 'Pocket ID', issuer: 'https://id.example.com', scopes: 'openid profile email groups' },
		{ kind: 'zitadel', name: 'Zitadel', issuer: 'https://<instance>.zitadel.cloud' },
		{ kind: 'google', name: 'Google', issuer: 'https://accounts.google.com' },
		{ kind: 'microsoft', name: 'Microsoft Entra ID', issuer: 'https://login.microsoftonline.com/<tenant>/v2.0' },
		{ kind: 'generic', name: 'OpenID Connect', issuer: 'https://…' }
	];

	let items = $state<Provider[]>([]);
	let baseUrl = $state('');
	let loaded = $state(false);
	let publicUrl = $state('');
	let passwordLogin = $state(true);
	let savingBase = $state(false);

	let open = $state(false);
	let busy = $state(false);
	let id = $state<number | null>(null);
	let form = $state(empty('authentik'));
	let removing = $state<Provider | null>(null);
	let removeOpen = $state(false);

	const example = $derived(KINDS.find((k) => k.kind === form.kind) ?? KINDS[KINDS.length - 1]);
	const slugOf = (name: string) => name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 28) || 'sso';
	const redirect = $derived(items.find((p) => p.id === id)?.redirect_uri ?? `${baseUrl}/api/auth/oidc/${slugOf(form.name)}/callback`);

	function empty(kind: string) {
		const k = KINDS.find((x) => x.kind === kind)!;
		return {
			kind, name: k.name, issuer: '', client_id: '', client_secret: '', scopes: k.scopes ?? 'openid profile email',
			enabled: true, auto_create: true, allowed_groups: '', admin_group: '', groups_claim: k.claim ?? 'groups'
		};
	}

	async function load() {
		try {
			const [res, s] = await Promise.all([
				api.get<{ base_url: string; items: Provider[] }>('/api/admin/oidc'),
				api.get<{ public_url: string; password_login: boolean }>('/api/admin/settings')
			]);
			items = res.items;
			baseUrl = res.base_url;
			publicUrl = s.public_url;
			passwordLogin = s.password_login;
		} catch (err) {
			toast(errorText(err), 'error');
		} finally {
			loaded = true;
		}
	}
	onMount(load);

	function add() {
		id = null;
		form = empty('authentik');
		open = true;
	}

	function edit(p: Provider) {
		id = p.id;
		const { kind, name, issuer, client_id, scopes, enabled, auto_create, allowed_groups, admin_group, groups_claim } = p;
		form = { kind, name, issuer, client_id, client_secret: '', scopes, enabled, auto_create, allowed_groups, admin_group, groups_claim };
		open = true;
	}

	function pick(kind: string) {
		if (id == null) form = { ...empty(kind), issuer: form.issuer, client_id: form.client_id, client_secret: form.client_secret };
		else form.kind = kind;
	}

	async function save(e: SubmitEvent) {
		e.preventDefault();
		busy = true;
		// An empty secret keeps the stored one.
		const body = { ...form, client_secret: form.client_secret || null };
		try {
			const p = id == null ? await api.post<Provider>('/api/admin/oidc', body) : await api.put<Provider>(`/api/admin/oidc/${id}`, body);
			open = false;
			await load();
			await test(p);
		} catch (err) {
			toast(errorText(err), 'error');
		} finally {
			busy = false;
		}
	}

	async function test(p: Provider) {
		try {
			const res = await api.post<{ missing_scopes: string[] }>(`/api/admin/oidc/${p.id}/test`);
			if (res.missing_scopes.length) toast(t('{name} antwortet, kennt aber diese Scopes nicht: {scopes}', { name: p.name, scopes: res.missing_scopes.join(', ') }), 'info', 9000);
			else toast(t('{name} ist erreichbar und richtig eingetragen', { name: p.name }));
		} catch (err) {
			toast(`${p.name}: ${errorText(err)}`, 'error', 9000);
		}
	}

	async function remove() {
		if (!removing) return;
		try {
			await api.del(`/api/admin/oidc/${removing.id}`);
			removeOpen = false;
			await load();
		} catch (err) {
			toast(errorText(err), 'error');
		}
	}

	async function saveBase(e: SubmitEvent) {
		e.preventDefault();
		savingBase = true;
		try {
			await api.put('/api/admin/settings', { public_url: publicUrl, password_login: passwordLogin });
			toast(t('Einstellungen gespeichert'));
			await load();
		} catch (err) {
			toast(errorText(err), 'error');
		} finally {
			savingBase = false;
		}
	}

	async function copy(text: string) {
		if (await copyText(text)) toast(t('Kopiert'));
		else toast(t('Kopieren nicht möglich, bitte manuell markieren'), 'info');
	}
</script>

<div class="mb-4 flex flex-wrap items-center gap-3">
	<p class="max-w-2xl flex-1 basis-72 text-sm text-muted">
		{t('Anmelden über Authentik, Authelia, Keycloak, Pocket ID und jeden anderen Dienst mit OpenID Connect. Zwei-Faktor-Codes und Passkeys übernimmt dann der Dienst.')}
		<a class="text-accent hover:underline" href="{REPO}/blob/main/docs/{i18n.lang}/sso.md" target="_blank" rel="noopener">{t('Anleitung')}</a>
	</p>
	<button class="btn-primary" onclick={add}><Icon name="plus" size={16} />{t('Dienst hinzufügen')}</button>
</div>

{#if !loaded}
	<div class="flex justify-center py-10 text-muted"><Icon name="loader" /></div>
{:else if !items.length}
	<div class="card flex flex-col items-center px-6 py-10 text-center">
		<div class="mb-3 flex size-11 items-center justify-center rounded-full bg-surface-2 text-muted"><Icon name="key" /></div>
		<p class="font-medium">{t('Noch kein Anmeldedienst')}</p>
		<p class="mt-1 text-sm text-muted">{t('Alle melden sich mit Benutzername und Passwort an.')}</p>
	</div>
{:else}
	<ul class="space-y-2">
		{#each items as p (p.id)}
			<li class="card flex flex-wrap items-center gap-3 p-4">
				<div class="min-w-0 flex-1 basis-60">
					<p class="flex flex-wrap items-center gap-2 font-medium">
						{p.name}
						{#if !p.enabled}<span class="badge bg-surface-2 text-muted">{t('aus')}</span>{/if}
						<span class="badge bg-surface-2 text-muted">{t('{n} verknüpft', { n: p.users })}</span>
					</p>
					<p class="truncate text-xs text-muted" title={p.issuer}>{p.issuer}</p>
				</div>
				<button class="btn-secondary" onclick={() => test(p)}>{t('Testen')}</button>
				<button class="btn-icon" title={t('Bearbeiten')} aria-label="{t('Bearbeiten')}: {p.name}" onclick={() => edit(p)}><Icon name="edit" size={16} /></button>
				<button class="btn-icon hover:text-danger" title={t('Löschen')} aria-label="{t('Löschen')}: {p.name}" onclick={() => ((removing = p), (removeOpen = true))}><Icon name="trash" size={16} /></button>
			</li>
		{/each}
	</ul>
{/if}

{#if loaded}
	<form class="card mt-6 p-5" onsubmit={saveBase}>
		<h2 class="font-semibold">{t('Allgemein')}</h2>
		<label class="mt-4 block max-w-xl">
			<span class="label">{t('Öffentliche Adresse von Tubesy')}</span>
			<input class="input" bind:value={publicUrl} placeholder={location.origin} inputmode="url" />
			<span class="hint">{t('Nur nötig, wenn die Weiterleitungs-Adresse nicht stimmt, zum Beispiel http statt https hinter einem Reverse Proxy.')}</span>
		</label>
		<label class="mt-4 flex items-start gap-2 text-sm">
			<input type="checkbox" class="mt-0.5" bind:checked={passwordLogin} />
			<span>{t('Anmeldung mit Passwort erlauben')}<span class="hint">{t('Wenn ausgeschaltet, melden sich Benutzer nur noch über einen Anmeldedienst an. Administratoren können weiterhin ihr Passwort nutzen.')}</span></span>
		</label>
		<button class="btn-primary mt-5" disabled={savingBase}>{t('Speichern')}</button>
	</form>
{/if}

<Modal bind:open title={id == null ? t('Dienst hinzufügen') : t('Dienst bearbeiten')} size="lg">
	<form id="provider" class="grid gap-4 sm:grid-cols-2" onsubmit={save}>
		<label>
			<span class="label">{t('Dienst')}</span>
			<select class="input" value={form.kind} onchange={(e) => pick(e.currentTarget.value)}>
				{#each KINDS as k (k.kind)}<option value={k.kind}>{k.kind === 'generic' ? t('Anderer (OpenID Connect)') : k.name}</option>{/each}
			</select>
		</label>
		<label>
			<span class="label">{t('Name auf dem Anmeldeknopf')}</span>
			<input class="input" bind:value={form.name} maxlength="64" required />
		</label>
		<div class="sm:col-span-2">
			<span class="label">{t('1. Diese Weiterleitungs-Adresse beim Dienst eintragen')}</span>
			<div class="flex gap-2">
				<input class="input font-mono text-xs" value={redirect} readonly aria-label={t('Weiterleitungs-Adresse')} onfocus={(e) => e.currentTarget.select()} />
				<button type="button" class="btn-secondary" title={t('Kopieren')} aria-label={t('Kopieren')} onclick={() => copy(redirect)}><Icon name="copy" size={16} /></button>
			</div>
		</div>
		<label class="sm:col-span-2">
			<span class="label">{t('2. Issuer-URL des Dienstes')}</span>
			<input class="input" bind:value={form.issuer} placeholder={example.issuer} inputmode="url" required />
			<span class="hint">{t('Beispiel: {url}', { url: example.issuer })}</span>
		</label>
		<label><span class="label">{t('3. Client-ID')}</span><input class="input" bind:value={form.client_id} autocomplete="off" required /></label>
		<label>
			<span class="label">{t('Client-Secret')}</span>
			<input class="input" type="password" bind:value={form.client_secret} autocomplete="new-password" placeholder={id != null && items.find((p) => p.id === id)?.client_secret_set ? t('gespeichert – leer lassen zum Behalten') : ''} />
		</label>
		<label class="flex items-start gap-2 text-sm sm:col-span-2">
			<input type="checkbox" class="mt-0.5" bind:checked={form.auto_create} />
			<span>{t('Neue Benutzer automatisch anlegen')}<span class="hint">{t('Wenn ausgeschaltet, können sich nur Benutzer anmelden, die ihr Tubesy-Konto vorher mit dem Dienst verknüpft haben.')}</span></span>
		</label>
		<label>
			<span class="label">{t('Nur diese Gruppen')}</span>
			<input class="input" bind:value={form.allowed_groups} placeholder={t('alle')} />
			<span class="hint">{t('Mehrere mit Komma trennen.')}</span>
		</label>
		<label>
			<span class="label">{t('Gruppe der Administratoren')}</span>
			<input class="input" bind:value={form.admin_group} placeholder={t('Rollen in Tubesy verwalten')} />
			<span class="hint">{t('Wird bei jeder Anmeldung abgeglichen.')}</span>
		</label>
		<details class="text-sm sm:col-span-2">
			<summary class="cursor-pointer font-medium text-muted hover:text-text">{t('Weitere Einstellungen')}</summary>
			<div class="mt-3 grid gap-4 sm:grid-cols-2">
				<label><span class="label">Scopes</span><input class="input" bind:value={form.scopes} /></label>
				<label><span class="label">{t('Feld mit den Gruppen (Claim)')}</span><input class="input" bind:value={form.groups_claim} required /></label>
			</div>
		</details>
		<label class="flex items-center gap-2 text-sm sm:col-span-2"><input type="checkbox" bind:checked={form.enabled} /> {t('Auf der Anmeldeseite anbieten')}</label>
	</form>
	{#snippet footer()}
		<button class="btn-ghost" onclick={() => (open = false)}>{t('Abbrechen')}</button>
		<button class="btn-primary" form="provider" disabled={busy}>{#if busy}<Icon name="loader" size={16} />{/if}{t('Speichern')}</button>
	{/snippet}
</Modal>

<Modal bind:open={removeOpen} title={t('Dienst löschen')} size="sm">
	<p class="text-sm">{t('„{name}“ löschen? {n} Verknüpfungen gehen verloren. Benutzer ohne Passwort kommen dann erst wieder herein, wenn du ihnen eines setzt.', { name: removing?.name ?? '', n: removing?.users ?? 0 })}</p>
	{#snippet footer()}
		<button class="btn-ghost" onclick={() => (removeOpen = false)}>{t('Abbrechen')}</button>
		<button class="btn-danger" onclick={remove}>{t('Löschen')}</button>
	{/snippet}
</Modal>
