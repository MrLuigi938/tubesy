<script lang="ts">
	import { api, errorText } from '#lib/api.ts';
	import { t } from '#lib/i18n.svelte.ts';
	import { toast } from '#lib/toast.svelte.ts';
	import Icon from './Icon.svelte';
	import Modal from './Modal.svelte';

	let { id, open = $bindable(false) }: { id: number; open: boolean } = $props();

	interface Action {
		type: 'move' | 'down' | 'up' | 'wheel' | 'text' | 'key' | 'reload' | 'done';
		x?: number;
		y?: number;
		text?: string;
	}

	const KEYS = ['Enter', 'Backspace', 'Delete', 'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'];
	let src = $state('');
	let text = $state('');
	let waiting: Action[] = [];
	let sending = false;

	// One picture after the other, as fast as the server delivers them.
	$effect(() => {
		if (!open) return;
		let stop = false;
		(async () => {
			while (!stop) {
				try {
					const r = await fetch(`/api/downloads/${id}/assist`, { headers: { 'X-Requested-With': 'Tubesy' } });
					if (r.status === 404) return void (open = false);
					if (r.status === 200 && !stop) {
						const next = URL.createObjectURL(await r.blob());
						if (src) URL.revokeObjectURL(src);
						src = next;
					}
				} catch {
					/* connection gone for a moment */
				}
				await new Promise((done) => setTimeout(done, 250));
			}
		})();
		return () => {
			stop = true;
		};
	});

	async function send(...actions: Action[]) {
		waiting.push(...actions);
		if (sending) return;
		sending = true;
		try {
			while (waiting.length) await api.post(`/api/downloads/${id}/assist`, { events: waiting.splice(0, 200) });
		} catch (err) {
			waiting = [];
			toast(errorText(err), 'info');
		} finally {
			sending = false;
		}
	}

	function pointer(e: PointerEvent, type: 'move' | 'down' | 'up') {
		const box = (e.currentTarget as HTMLElement).getBoundingClientRect();
		const part = (v: number) => Math.min(1, Math.max(0, v));
		send({ type, x: part((e.clientX - box.left) / box.width), y: part((e.clientY - box.top) / box.height) });
	}

	/**
	 * Fingers: a tap clicks, up and down scrolls the page. Holding first, or moving
	 * sideways, drags with the button down (sliders and "press and hold" checks).
	 * Sideways only pushes the picture where it is wider than the screen.
	 */
	function touch(node: HTMLElement) {
		let from = { x: 0, y: 0 };
		let last = 0;
		let mode: '' | 'scroll' | 'drag' | 'push' = '';
		let hold: ReturnType<typeof setTimeout>;
		const at = (p: { x: number; y: number }, ...types: ('move' | 'down' | 'up')[]) => {
			const box = node.getBoundingClientRect();
			const part = (v: number) => Math.min(1, Math.max(0, v));
			send(...types.map((type) => ({ type, x: part((p.x - box.left) / box.width), y: part((p.y - box.top) / box.height) })));
		};
		const point = (e: TouchEvent) => ({ x: e.changedTouches[0].clientX, y: e.changedTouches[0].clientY });
		const drag = () => {
			mode = 'drag';
			at(from, 'move', 'down');
		};
		const listeners = {
			touchstart(e: TouchEvent) {
				clearTimeout(hold);
				if (mode === 'drag') at(from, 'up');
				from = point(e);
				last = from.y;
				mode = e.touches.length > 1 ? 'push' : '';
				if (!mode) hold = setTimeout(drag, 300);
			},
			touchmove(e: TouchEvent) {
				if (mode === 'push') return;
				const p = point(e);
				if (!mode) {
					const [dx, dy] = [Math.abs(p.x - from.x), Math.abs(p.y - from.y)];
					if (Math.max(dx, dy) < 8) return;
					clearTimeout(hold);
					if (dy > dx) mode = 'scroll';
					else if (node.parentElement!.scrollWidth > node.parentElement!.clientWidth) return void (mode = 'push');
					else drag();
				}
				e.preventDefault();
				if (mode === 'drag') return at(p, 'move');
				const way = ((last - p.y) * 720) / node.getBoundingClientRect().height;
				last = p.y;
				send({ type: 'wheel', y: Math.max(-2000, Math.min(2000, way)) });
			},
			touchend(e: TouchEvent) {
				clearTimeout(hold);
				if (mode === 'drag') at(point(e), 'move', 'up');
				else if (!mode) at(from, 'move', 'down', 'up');
				if (mode !== 'push') e.preventDefault();
				mode = '';
			},
			touchcancel() {
				clearTimeout(hold);
				if (mode === 'drag') at(from, 'up');
				mode = '';
			}
		};
		for (const [name, fn] of Object.entries(listeners)) node.addEventListener(name, fn as EventListener, { passive: false });
		return { destroy: () => clearTimeout(hold) };
	}

	function key(e: KeyboardEvent) {
		if (e.ctrlKey || e.metaKey || e.altKey) return;
		if (KEYS.includes(e.key)) send({ type: 'key', text: e.key });
		else if (e.key.length === 1) send({ type: 'text', text: e.key });
		else return;
		e.preventDefault();
	}

	function sendText(e: SubmitEvent) {
		e.preventDefault();
		if (text) send({ type: 'text', text });
		text = '';
	}
</script>

<Modal bind:open title={t('Bist du ein Mensch?')} size="xl">
	<p class="mb-3 text-sm text-muted">{t('Die Webseite verlangt eine Bestätigung, bevor sie das Video zeigt. Klicke sie unten im Bild an, danach geht der Download automatisch weiter.')}</p>
	<div class="overflow-auto rounded-lg border border-border bg-surface-2">
		{#if src}
			<!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
			<div role="application" tabindex="0" aria-label={t('Seite im Browser von Tubesy')} use:touch class="min-w-160 cursor-pointer touch-pan-x select-none"
				onpointerdown={(e) => e.pointerType !== 'touch' && (e.currentTarget.focus(), e.currentTarget.setPointerCapture(e.pointerId), pointer(e, 'down'))}
				onpointerup={(e) => e.pointerType !== 'touch' && pointer(e, 'up')} onpointercancel={(e) => e.pointerType !== 'touch' && pointer(e, 'up')}
				onpointermove={(e) => e.pointerType !== 'touch' && pointer(e, 'move')} onwheel={(e) => (e.preventDefault(), send({ type: 'wheel', y: Math.max(-2000, Math.min(2000, e.deltaY)) }))} onkeydown={key}>
				<img {src} alt="" draggable="false" class="block aspect-video w-full" />
			</div>
		{:else}
			<div class="flex aspect-video items-center justify-center text-muted"><Icon name="loader" /></div>
		{/if}
	</div>
	<form class="mt-3 flex gap-2" onsubmit={sendText}>
		<input class="input" bind:value={text} maxlength="200" autocomplete="off" placeholder={t('Text für das angeklickte Feld')} aria-label={t('Text für das angeklickte Feld')} />
		<button class="btn-secondary" disabled={!text}>{t('Eingeben')}</button>
	</form>
	{#snippet footer()}
		<button class="btn-ghost sm:mr-auto" onclick={() => send({ type: 'reload' })}><Icon name="retry" size={16} />{t('Seite neu laden')}</button>
		<button class="btn-ghost" onclick={() => (open = false)}>{t('Schließen')}</button>
		<button class="btn-primary" onclick={() => send({ type: 'done' })}>{t('Fertig, weiter')}</button>
	{/snippet}
</Modal>
