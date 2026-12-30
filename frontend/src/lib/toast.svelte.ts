export interface Toast {
	id: number;
	kind: 'ok' | 'error' | 'info';
	text: string;
}

export const toasts = $state<Toast[]>([]);
let next = 1;

export function closeToast(id: number) {
	const i = toasts.findIndex((t) => t.id === id);
	if (i !== -1) toasts.splice(i, 1);
}

/** Errors stay long enough to read them, longer texts longer. */
export function toast(text: string, kind: Toast['kind'] = 'ok', ms = kind === 'error' ? 8000 + text.length * 60 : 4000) {
	const id = next++;
	toasts.push({ id, kind, text });
	setTimeout(() => closeToast(id), ms);
}
