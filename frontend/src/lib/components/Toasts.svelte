<script lang="ts">
	import { t } from '#lib/i18n.svelte.ts';
	import { closeToast, toasts } from '#lib/toast.svelte.ts';
	import Icon from './Icon.svelte';

	/** inline: inside a dialog, above its buttons instead of over them. */
	let { inline = false }: { inline?: boolean } = $props();

	const styles = {
		ok: 'border-ok/40 text-ok',
		error: 'border-danger/40 text-danger',
		info: 'border-info/40 text-info'
	};
	const icons = { ok: 'check', error: 'alert', info: 'download' } as const;
</script>

<div class={inline ? 'flex flex-col gap-2 px-5 pb-3 empty:hidden' : 'pointer-events-none fixed inset-x-4 bottom-4 z-50 flex flex-col items-end gap-2 sm:left-auto'} aria-live="polite">
	{#each toasts as item (item.id)}
		<div class="card pointer-events-auto flex items-start gap-2.5 px-4 py-3 text-sm {inline ? '' : 'max-w-sm shadow-lg'} {styles[item.kind]}">
			<Icon name={icons[item.kind]} class="mt-0.5" />
			<span class="min-w-0 flex-1 text-text wrap-anywhere">{item.text}</span>
			<button class="btn-icon -my-2 -mr-3" onclick={() => closeToast(item.id)} aria-label={t('Schließen')}><Icon name="x" size={16} /></button>
		</div>
	{/each}
</div>
