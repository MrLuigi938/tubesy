<script lang="ts">
	import { t, tServer } from '#lib/i18n.svelte.ts';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api, errorText } from '#lib/api.ts';
	import AuthShell from '#lib/components/AuthShell.svelte';
	import Icon from '#lib/components/Icon.svelte';
	import { session } from '#lib/session.svelte.ts';
	import type { SsoProvider, User } from '#lib/types.ts';
	import { onMount } from 'svelte';

	let username = $state('');
	let password = $state('');
	let remember = $state(true);
	let error = $state('');
	let busy = $state(false);
	let canRegister = $state(false);
	let providers = $state<SsoProvider[]>([]);
	let passwordLogin = $state(true);
	let showPassword = $state(false);

	onMount(async () => {
		error = tServer(page.url.searchParams.get('sso_error') ?? '');
		const s = await api.get<{ registration_mode: string; providers: SsoProvider[]; password_login: boolean }>('/api/status');
		canRegister = s.registration_mode === 'open' && s.password_login;
		providers = s.providers;
		passwordLogin = s.password_login || !s.providers.length;
	});

	const ssoLink = (p: SsoProvider) =>
		`/api/auth/oidc/${p.slug}/login?${new URLSearchParams({ remember: String(remember), next: page.url.searchParams.get('next') ?? '/' })}`;

	async function submit(e: SubmitEvent) {
		e.preventDefault();
		busy = true;
		error = '';
		try {
			session.user = await api.post<User>('/api/auth/login', { username, password, remember });
			const next = page.url.searchParams.get('next');
			await goto(next?.startsWith('/') && !next.startsWith('//') ? next : '/');
		} catch (err) {
			error = errorText(err);
		} finally {
			busy = false;
		}
	}
</script>

<AuthShell title={t('Bei Tubesy anmelden')}>
	{#if providers.length}
		<div class="space-y-2">
			{#each providers as p (p.slug)}
				<!-- A real navigation: the server redirects to the provider. -->
				<a class="{passwordLogin ? 'btn-secondary' : 'btn-primary'} w-full" href={ssoLink(p)} data-sveltekit-reload>
					<Icon name="key" size={16} /><span class="truncate">{t('Mit {name} anmelden', { name: p.name })}</span>
				</a>
			{/each}
		</div>
		{#if passwordLogin}
			<div class="my-5 flex items-center gap-3 text-xs text-muted"><span class="h-px flex-1 bg-border"></span>{t('oder')}<span class="h-px flex-1 bg-border"></span></div>
		{:else}
			{#if error && !showPassword}<p role="alert" class="mt-4 rounded-lg bg-danger-soft px-3 py-2 text-sm text-danger">{error}</p>{/if}
			{#if !showPassword}
				<button class="mt-5 w-full text-center text-xs text-muted hover:text-text hover:underline" onclick={() => (showPassword = true)}>{t('Als Administrator mit Passwort anmelden')}</button>
			{:else}
				<div class="my-5 h-px bg-border"></div>
			{/if}
		{/if}
	{/if}
	{#if passwordLogin || showPassword}
	<form class="space-y-4" onsubmit={submit}>
		<label class="block">
			<span class="label">{t('Benutzername')}</span>
			<input class="input" bind:value={username} autocomplete="username" autocapitalize="none" required />
		</label>
		<label class="block">
			<span class="label">{t('Passwort')}</span>
			<input class="input" type="password" bind:value={password} autocomplete="current-password" required />
		</label>
		<label class="flex items-center gap-2 text-sm text-muted">
			<input type="checkbox" bind:checked={remember} /> {t('Angemeldet bleiben')}
		</label>
		{#if error}<p role="alert" class="rounded-lg bg-danger-soft px-3 py-2 text-sm text-danger">{error}</p>{/if}
		<button class="btn-primary w-full" disabled={busy}>
			{#if busy}<Icon name="loader" size={16} />{/if}{t('Anmelden')}
		</button>
	</form>
	{/if}
	{#if canRegister}
		<p class="mt-5 text-center text-sm text-muted">{t('Noch kein Konto?')} <a class="font-medium text-accent hover:underline" href="/register">{t('Registrieren')}</a></p>
	{/if}
</AuthShell>
