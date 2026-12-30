<script lang="ts">
	import { errorText } from '#lib/api.ts';
	import { t } from '#lib/i18n.svelte.ts';
	import Icon from '#lib/components/Icon.svelte';
	import { onMount } from 'svelte';

	let node: HTMLDivElement;
	let loading = $state(true);
	let error = $state('');

	onMount(async () => {
		try {
			// Comes from this server, so it also works offline; loaded only on this page.
			const [{ default: SwaggerUI }] = await Promise.all([
				import('swagger-ui-dist/swagger-ui-es-bundle.js'),
				import('swagger-ui-dist/swagger-ui.css')
			]);
			SwaggerUI({
				domNode: node,
				url: '/api/openapi.json',
				docExpansion: 'none',
				requestInterceptor: (req: { headers: Record<string, string> }) => {
					req.headers['X-Requested-With'] = 'Tubesy';
					return req;
				}
			});
		} catch (err) {
			error = errorText(err);
		} finally {
			loading = false;
		}
	});
</script>

<h1 class="text-2xl font-semibold tracking-tight">{t('API-Dokumentation')}</h1>
<p class="mt-1 text-sm text-muted">{t('Anfragen über „Try it out“ werden mit deinem Konto wirklich ausgeführt.')}</p>
{#if loading}<div class="flex justify-center py-10 text-muted"><Icon name="loader" /></div>{/if}
{#if error}<p class="mt-4 rounded-lg bg-danger-soft px-3 py-2 text-sm text-danger">{error}</p>{/if}
<!-- Swagger UI only knows a light theme. -->
<div bind:this={node} class="mt-4 overflow-x-auto rounded-xl bg-white text-black"></div>
