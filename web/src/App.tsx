import { useCallback, useEffect, useState } from "react";
import {
  AlbumData,
  GoogleAlbum,
  SettingsData,
  StatusData,
  api,
} from "./api";

type Tab = "dashboard" | "connections" | "settings" | "immichAlbums" | "googleAlbums";

const TABS: { key: Tab; label: string }[] = [
  { key: "dashboard", label: "Tableau de bord" },
  { key: "connections", label: "Connexions" },
  { key: "settings", label: "Réglages" },
  { key: "immichAlbums", label: "Albums Immich" },
  { key: "googleAlbums", label: "Albums Google" },
];

export function App() {
  const [tab, setTab] = useState<Tab>("dashboard");
  const [status, setStatus] = useState<StatusData | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      setStatus(await api.status());
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 5000);
    return () => clearInterval(t);
  }, [refresh]);

  const conn = status?.connections;

  return (
    <div className="app">
      <header>
        <h1>immich2gphotos</h1>
        <span className="subtitle">Synchronisation Immich → Google Photos</span>
      </header>

      {conn?.google_reauth_needed && (
        <div className="banner warn">
          ⚠️ La connexion Google a expiré (les refresh tokens expirent tous les 7 jours en mode
          « Testing »). Reconnectez votre compte Google dans l'onglet Connexions.
        </div>
      )}
      {conn && !conn.google_configured && (
        <div className="banner warn">
          ⚠️ GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET ne sont pas définis. Voir le README.
        </div>
      )}
      {error && <div className="banner error">Erreur: {error}</div>}

      <nav className="tabs">
        {TABS.map((t) => (
          <button
            key={t.key}
            className={t.key === tab ? "active" : ""}
            onClick={() => setTab(t.key)}
          >
            {t.label}
          </button>
        ))}
      </nav>

      <main>
        {tab === "dashboard" && <Dashboard status={status} onSync={refresh} />}
        {tab === "connections" && <Connections status={status} onChange={refresh} />}
        {tab === "settings" && <SettingsView onChange={refresh} />}
        {tab === "immichAlbums" && <ImmichAlbums />}
        {tab === "googleAlbums" && <GoogleAlbums />}
      </main>
    </div>
  );
}

function Dashboard({ status, onSync }: { status: StatusData | null; onSync: () => void }) {
  const [busy, setBusy] = useState(false);
  if (!status) return <p>Chargement…</p>;
  const a = status.assets;
  const syncNow = async () => {
    setBusy(true);
    try {
      await api.syncNow();
      await onSync();
    } finally {
      setBusy(false);
    }
  };
  return (
    <section>
      <div className="row">
        <button className="primary" onClick={syncNow} disabled={busy}>
          {busy ? "…" : "Synchroniser maintenant"}
        </button>
      </div>
      <div className="cards">
        <Card label="Photos synchronisées" value={a.created} />
        <Card label="En attente" value={a.pending + a.uploading} />
        <Card label="Supprimées (tombstone)" value={a.tombstoned} />
        <Card label="En file" value={status.queue.queued} />
        <Card label="En cours" value={status.queue.running} />
        <Card label="Échecs (dead)" value={status.queue.dead} highlight={status.queue.dead > 0} />
      </div>
      <p className="muted">
        Quota Google aujourd'hui : {status.quota_used_today} / {status.quota_limit} appels · Curseur :{" "}
        {status.last_sync_cursor ? new Date(status.last_sync_cursor).toLocaleString() : "—"}
      </p>
      <h3>Événements récents</h3>
      <div className="events">
        {status.recent_events.length === 0 && <p className="muted">Aucun événement.</p>}
        {status.recent_events.map((e, i) => (
          <div key={i} className={`event ${e.level}`}>
            <span className="ts">{new Date(e.ts).toLocaleString()}</span>
            <span>{e.message}</span>
          </div>
        ))}
      </div>
    </section>
  );
}

function Card({ label, value, highlight }: { label: string; value: number; highlight?: boolean }) {
  return (
    <div className={`card ${highlight ? "danger" : ""}`}>
      <div className="card-value">{value}</div>
      <div className="card-label">{label}</div>
    </div>
  );
}

function Connections({ status, onChange }: { status: StatusData | null; onChange: () => void }) {
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const conn = status?.connections;

  useEffect(() => {
    if (conn?.immich_base_url) setBaseUrl(conn.immich_base_url);
  }, [conn?.immich_base_url]);

  const saveImmich = async () => {
    setMsg(null);
    try {
      const r = await api.setImmich(baseUrl, apiKey);
      setMsg(r.immich_status === "ok" ? "Connexion Immich OK ✓" : `Erreur: ${r.immich_last_error}`);
      setApiKey("");
      await onChange();
    } catch (e) {
      setMsg((e as Error).message);
    }
  };

  return (
    <section>
      <h3>Immich</h3>
      <p className="muted">
        Statut : <b>{conn?.immich_status ?? "?"}</b>
        {conn?.immich_last_error ? ` — ${conn.immich_last_error}` : ""}
      </p>
      <label>URL du serveur Immich</label>
      <input
        value={baseUrl}
        placeholder="https://immich.mondomaine.tld"
        onChange={(e) => setBaseUrl(e.target.value)}
      />
      <label>Clé API Immich</label>
      <input
        type="password"
        value={apiKey}
        placeholder="(saisir pour (re)configurer)"
        onChange={(e) => setApiKey(e.target.value)}
      />
      <div className="row">
        <button className="primary" onClick={saveImmich} disabled={!baseUrl || !apiKey}>
          Enregistrer &amp; tester
        </button>
        {msg && <span className="muted">{msg}</span>}
      </div>

      <hr />
      <h3>Google Photos</h3>
      {conn?.google_connected ? (
        <>
          <p className="muted">
            Connecté {conn.google_email ? `(${conn.google_email})` : ""}
            {conn.google_reauth_needed ? " — reconnexion nécessaire" : ""}
          </p>
          <div className="row">
            <a className="button" href="/api/google/authorize">
              Reconnecter
            </a>
            <button
              onClick={async () => {
                await api.googleDisconnect();
                await onChange();
              }}
            >
              Déconnecter
            </button>
          </div>
        </>
      ) : (
        <>
          <p className="muted">Non connecté.</p>
          <a className="button primary" href="/api/google/authorize">
            Connecter Google Photos
          </a>
        </>
      )}
      <p className="hint">
        Portée : upload + albums créés par l'app (append-only). L'API Google ne permet pas de lire
        votre bibliothèque existante ni de supprimer des médias.
      </p>
    </section>
  );
}

function Toggle({
  checked,
  onChange,
  label,
  hint,
}: {
  checked: boolean;
  onChange: (v: boolean) => void;
  label: string;
  hint?: string;
}) {
  return (
    <div className="toggle-row">
      <label className="switch">
        <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
        <span className="slider" />
      </label>
      <div>
        <div>{label}</div>
        {hint && <div className="hint">{hint}</div>}
      </div>
    </div>
  );
}

function SettingsView({ onChange }: { onChange: () => void }) {
  const [s, setS] = useState<SettingsData | null>(null);
  useEffect(() => {
    api.getSettings().then(setS);
  }, []);
  const patch = async (p: Partial<SettingsData>) => {
    const updated = await api.updateSettings(p);
    setS(updated);
    await onChange();
  };
  if (!s) return <p>Chargement…</p>;
  return (
    <section>
      <Toggle
        label="Synchronisation automatique Immich → Google Photos"
        hint="Envoie automatiquement chaque nouvelle photo importée dans Immich."
        checked={s.auto_sync_enabled}
        onChange={(v) => patch({ auto_sync_enabled: v })}
      />
      <Toggle
        label="Synchroniser les vidéos"
        checked={s.sync_videos}
        onChange={(v) => patch({ sync_videos: v })}
      />
      <Toggle
        label="Inclure les photos archivées"
        checked={s.include_archived}
        onChange={(v) => patch({ include_archived: v })}
      />
      <Toggle
        label="Propager les suppressions"
        hint="Retire une photo supprimée dans Immich des albums Google créés par l'app. Attention : l'API Google ne peut PAS supprimer la photo elle-même — elle reste dans Google Photos."
        checked={s.propagate_deletions}
        onChange={(v) => patch({ propagate_deletions: v })}
      />
      <div className="field">
        <label>Intervalle de polling (secondes)</label>
        <input
          type="number"
          value={s.poll_interval_sec}
          min={30}
          onChange={(e) => patch({ poll_interval_sec: Number(e.target.value) })}
        />
      </div>
      <div className="field">
        <label>Limite quotidienne d'appels Google (marge sous 10 000)</label>
        <input
          type="number"
          value={s.daily_quota_limit}
          min={100}
          onChange={(e) => patch({ daily_quota_limit: Number(e.target.value) })}
        />
      </div>
    </section>
  );
}

function ImmichAlbums() {
  const [albums, setAlbums] = useState<AlbumData[] | null>(null);
  const load = useCallback(() => api.immichAlbums().then(setAlbums), []);
  useEffect(() => {
    load();
  }, [load]);
  const toggle = async (id: string, enabled: boolean) => {
    await api.toggleAlbum(id, enabled);
    await load();
  };
  if (!albums) return <p>Chargement…</p>;
  return (
    <section>
      <p className="muted">
        Activez un album pour le recréer dans Google Photos et y envoyer ses photos. Désactivé par
        défaut. Lancez « Synchroniser maintenant » si la liste est vide.
      </p>
      <table>
        <thead>
          <tr>
            <th>Album</th>
            <th>Photos</th>
            <th>Album Google</th>
            <th>Sync</th>
          </tr>
        </thead>
        <tbody>
          {albums.map((a) => (
            <tr key={a.immich_album_id}>
              <td>{a.immich_album_name ?? a.immich_album_id}</td>
              <td>{a.asset_count}</td>
              <td>{a.google_album_id ? "✓ créé" : "—"}</td>
              <td>
                <Toggle
                  label=""
                  checked={a.enabled}
                  onChange={(v) => toggle(a.immich_album_id, v)}
                />
              </td>
            </tr>
          ))}
          {albums.length === 0 && (
            <tr>
              <td colSpan={4} className="muted">
                Aucun album connu.
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </section>
  );
}

function GoogleAlbums() {
  const [albums, setAlbums] = useState<GoogleAlbum[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    api
      .googleAlbums()
      .then(setAlbums)
      .catch((e) => setErr((e as Error).message));
  }, []);
  return (
    <section>
      <p className="muted">
        L'API Google ne renvoie que les albums <b>créés par cette application</b> (pas vos albums
        Google Photos existants).
      </p>
      {err && <div className="banner error">{err}</div>}
      {!albums && !err && <p>Chargement…</p>}
      {albums && (
        <table>
          <thead>
            <tr>
              <th>Titre</th>
              <th>Éléments</th>
            </tr>
          </thead>
          <tbody>
            {albums.map((a) => (
              <tr key={a.id}>
                <td>{a.title ?? "(sans titre)"}</td>
                <td>{a.media_items_count ?? "0"}</td>
              </tr>
            ))}
            {albums.length === 0 && (
              <tr>
                <td colSpan={2} className="muted">
                  Aucun album créé par l'app pour l'instant.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      )}
    </section>
  );
}
