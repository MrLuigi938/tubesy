<script lang="ts">
	import { t } from '#lib/i18n.svelte.ts';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import Icon, { type IconName } from '#lib/components/Icon.svelte';
	import { session } from '#lib/session.svelte.ts';

	let { children } = $props();

	const tabs: { href: string; label: string; icon: IconName }[] = [
		{ href: '/admin/users', label: 'Benutzer', icon: 'users' },
		{ href: '/admin/invites', label: 'Einladungen', icon: 'mail' },
		{ href: '/admin/downloads', label: 'Alle Downloads', icon: 'list' },
		{ href: '/admin/sso', label: 'Anmeldedienste', icon: 'key' },
		{ href: '/admin/settings', label: 'Einstellungen', icon: 'settings' }
	];

	$effect(() => {
		if (session.user && session.user.role !== 'admin') goto('/', { replace: true });
	});
</script>

{#if session.user?.role === 'admin'}
	<h1 class="text-2xl font-semibold tracking-tight">{t('Verwaltung')}</h1>
	<nav aria-label={t('Verwaltung')} class="mt-4 mb-6 flex flex-wrap gap-x-1 border-b border-border">
		{#each tabs as tab (tab.href)}
			<a
				href={tab.href}
				aria-current={page.url.pathname.startsWith(tab.href) ? 'page' : undefined}
				class="tap flex items-center gap-2 border-b-2 px-2.5 py-2.5 text-sm font-medium whitespace-nowrap sm:px-3 {page.url.pathname.startsWith(tab.href)
					? 'border-accent text-text'
					: 'border-transparent text-muted hover:text-text'}"
			>
				<Icon name={tab.icon} size={16} />{t(tab.label)}
			</a>
		{/each}
	</nav>
	{@render children()}
{/if}
