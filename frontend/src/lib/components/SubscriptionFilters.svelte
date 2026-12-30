<script lang="ts">
	import { t } from '#lib/i18n.svelte.ts';
	import type { SubscriptionFilters } from '#lib/types.ts';

	let { filters = $bindable() }: { filters: SubscriptionFilters } = $props();
</script>

<div class="grid gap-3 sm:grid-cols-2">
	<label><span class="label text-xs">{t('Titel enthält eines von')}</span><input class="input" bind:value={filters.include} maxlength="300" placeholder={t('z. B. Folge, Interview')} /></label>
	<label><span class="label text-xs">{t('Titel enthält nicht')}</span><input class="input" bind:value={filters.exclude} maxlength="300" placeholder={t('z. B. Trailer, Werbung')} /></label>
	<label><span class="label text-xs">{t('Mindestens (Minuten)')}</span><input class="input" type="number" min="1" max="1440" bind:value={filters.min_minutes} placeholder={t('egal')} /></label>
	<label><span class="label text-xs">{t('Höchstens (Minuten)')}</span><input class="input" type="number" min="1" max="1440" bind:value={filters.max_minutes} placeholder={t('egal')} /></label>
</div>
<div class="mt-3 flex flex-wrap gap-x-5 gap-y-2 text-sm text-muted">
	<label class="flex items-center gap-2"><input type="checkbox" bind:checked={filters.skip_shorts} /> {t('Keine Shorts')}</label>
	<label class="flex items-center gap-2"><input type="checkbox" bind:checked={filters.skip_live} /> {t('Keine Livestreams')}</label>
</div>
<p class="hint mt-2">{t('Mehrere Wörter mit Komma trennen. Aussortierte Videos werden nicht nachgeladen, auch wenn du den Filter später änderst.')}</p>
