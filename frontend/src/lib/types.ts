export type Role = 'admin' | 'user';

export interface User {
	id: number;
	username: string;
	email: string | null;
	role: Role;
	is_active: boolean;
	quota_bytes: number | null;
	default_preset_id: number | null;
	auto_hide_adult: boolean;
	cleanup_days: number | null;
	created_at: string | null;
	last_login_at: string | null;
	/** False for accounts that only sign in through an identity provider. */
	has_password: boolean;
}

export type DownloadStatus = 'queued' | 'downloading' | 'processing' | 'completed' | 'failed' | 'canceled';

export interface Download {
	id: number;
	user_id: number;
	username: string | null;
	url: string;
	video_id: string | null;
	title: string | null;
	uploader: string | null;
	thumbnail: string | null;
	duration: number | null;
	preset_name: string | null;
	mode: 'video' | 'audio';
	playlist_title: string | null;
	playlist_index: number | null;
	status: DownloadStatus;
	progress: number;
	error: string | null;
	filename: string | null;
	file_size: number | null;
	created_at: string | null;
	started_at: string | null;
	finished_at: string | null;
	speed: number | null;
	eta: number | null;
	downloaded_bytes: number | null;
	total_bytes: number | null;
	stage: string | null;
	/** The page waits for the user to answer a human check. */
	assist: boolean;
	/** Hidden videos come without title, thumbnail, link and file name until revealed. */
	hidden: boolean;
	age_limit: number | null;
	folder_id: number | null;
	folder_name: string | null;
	/** Never deleted by the clean-up rules. */
	protected: boolean;
	/** Failed, but tried again on its own at this time. */
	retry_at: string | null;
}

/** A folder of a media server that downloads can be filed into. */
export interface MediaFolder {
	id: number;
	name: string;
	kind: 'movies' | 'series' | 'videos' | 'music';
}

/** An identity provider for single sign-on. */
export interface SsoProvider {
	slug: string;
	name: string;
	kind: string;
}

export interface PresetOptions {
	mode: 'video' | 'audio';
	quality: string;
	container: string;
	audio_format: string;
	audio_quality: string;
	subtitles: boolean;
	auto_subtitles: boolean;
	sub_langs: string;
	embed_thumbnail: boolean;
	embed_metadata: boolean;
	embed_chapters: boolean;
	media_server: boolean;
	sponsorblock_remove: string[];
	output_template: string;
}

export interface Preset {
	id: number;
	name: string;
	options: PresetOptions;
	is_global: boolean;
}

export interface ProbeEntry {
	/** Already in the library or in the queue. */
	known?: boolean;
	index: number;
	url: string;
	video_id: string | null;
	title: string;
	duration: number | null;
	thumbnail: string | null;
	uploader: string | null;
	age_limit?: number | null;
}

export interface VideoFormat {
	id: string;
	height: number;
	fps: number | null;
	codec: string;
	ext: string | null;
	size: number | null;
}

export interface ProbeResult {
	/** Single videos only, best first. */
	formats?: VideoFormat[];
	/** Already in the library or in the queue (single videos). */
	known?: boolean;
	type: 'video' | 'playlist';
	url: string;
	title: string | null;
	uploader: string | null;
	thumbnail: string | null;
	extractor: string | null;
	video_id?: string | null;
	duration?: number | null;
	age_limit?: number | null;
	count?: number;
	entries?: ProbeEntry[];
}

export interface PlaylistGroup {
	title: string;
	count: number;
	pending: number;
	total_size: number;
	finished_at: string | null;
	thumbnail: string | null;
	uploader: string | null;
}

export interface SubscriptionFilters {
	include: string;
	exclude: string;
	min_minutes: number | null;
	max_minutes: number | null;
	skip_shorts: boolean;
	skip_live: boolean;
}

export interface Subscription {
	folder_id: number | null;
	folder_name: string | null;
	series: string | null;
	/** A YouTube playlist, not a channel. */
	playlist: boolean;
	filters: SubscriptionFilters;
	id: number;
	url: string;
	title: string;
	thumbnail: string | null;
	preset_id: number | null;
	preset_name: string | null;
	own_folder: boolean;
	hidden: boolean;
	interval_hours: number;
	enabled: boolean;
	downloads: number;
	last_error: string | null;
	last_checked_at: string | null;
	created_at: string | null;
}
