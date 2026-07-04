export interface ConnectionStatus {
  immich_status: string;
  immich_base_url: string | null;
  immich_last_error: string | null;
  google_connected: boolean;
  google_email: string | null;
  google_reauth_needed: boolean;
  google_configured: boolean;
}

export interface SettingsData {
  auto_sync_enabled: boolean;
  sync_videos: boolean;
  include_archived: boolean;
  propagate_deletions: boolean;
  poll_interval_sec: number;
  daily_quota_limit: number;
}

export interface AlbumData {
  immich_album_id: string;
  immich_album_name: string | null;
  asset_count: number;
  enabled: boolean;
  google_album_id: string | null;
  last_membership_sync: string | null;
}

export interface GoogleAlbum {
  id: string;
  title: string | null;
  media_items_count: string | null;
  is_writeable: boolean | null;
}

export interface EventData {
  ts: string;
  level: string;
  message: string;
  immich_asset_id: string | null;
  immich_album_id: string | null;
}

export interface StatusData {
  connections: ConnectionStatus;
  settings: SettingsData;
  queue: { queued: number; running: number; dead: number };
  assets: {
    total: number;
    created: number;
    pending: number;
    uploading: number;
    tombstoned: number;
    failed: number;
  };
  quota_used_today: number;
  quota_limit: number;
  last_sync_cursor: string | null;
  recent_events: EventData[];
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* ignore */
    }
    throw new Error(detail);
  }
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T);
}

export const api = {
  status: () => req<StatusData>("/api/status"),
  getSettings: () => req<SettingsData>("/api/settings"),
  updateSettings: (patch: Partial<SettingsData>) =>
    req<SettingsData>("/api/settings", { method: "PUT", body: JSON.stringify(patch) }),
  setImmich: (base_url: string, api_key: string) =>
    req<ConnectionStatus>("/api/immich", {
      method: "PUT",
      body: JSON.stringify({ base_url, api_key }),
    }),
  googleDisconnect: () => req<ConnectionStatus>("/api/google/disconnect", { method: "POST" }),
  immichAlbums: () => req<AlbumData[]>("/api/immich-albums"),
  toggleAlbum: (id: string, enabled: boolean) =>
    req<AlbumData>(`/api/immich-albums/${id}`, {
      method: "PUT",
      body: JSON.stringify({ enabled }),
    }),
  googleAlbums: () => req<GoogleAlbum[]>("/api/google-albums"),
  syncNow: () => req<{ status: string }>("/api/sync-now", { method: "POST" }),
};
