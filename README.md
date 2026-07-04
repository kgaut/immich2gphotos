# immich2gphotos

Outil auto-hébergé de **synchronisation à sens unique** de vos photos et albums depuis un serveur
[Immich](https://immich.app) **vers Google Photos**, avec un écran de configuration web.

- ✅ Envoi automatique de chaque **nouvelle photo/vidéo** importée dans Immich → Google Photos
- ✅ Synchronisation d'**albums** choisis (activation par album, désactivée par défaut)
- ✅ **Historique anti-doublon** (une photo n'est jamais envoyée deux fois) et **tombstones**
  (une photo supprimée dans Immich n'est jamais réimportée)
- ✅ **Propagation optionnelle des suppressions** (voir les limites ci-dessous)
- ✅ File de jobs persistante, reprise après redémarrage, respect des quotas Google

## ⚠️ Ce que l'API Google Photos permet (et ne permet plus)

Depuis le **31 mars 2025**, l'API Google Photos Library est restreinte : une application ne peut
gérer **que le contenu qu'elle a elle-même créé**. Conséquences directes sur cet outil :

| Fonction | Possible ? |
|---|---|
| Envoyer des photos/vidéos vers Google Photos | ✅ Oui (scope `photoslibrary.appendonly`) |
| Créer des albums et y ajouter les photos envoyées | ✅ Oui |
| Lister vos albums Google Photos **existants** | ❌ Non — seulement ceux **créés par l'app** |
| Lire/importer les photos prises au téléphone (**Google → Immich**) | ❌ Non — hors de portée de l'API |
| Synchroniser un **album partagé** (ajout d'un tiers → Immich) | ❌ Non — API de partage supprimée |
| **Supprimer** une photo de Google Photos | ❌ Non — l'API ne peut pas supprimer un média |

C'est pourquoi cet outil est **volontairement à sens unique (Immich → Google Photos)**.
La « propagation des suppressions » ne peut que **retirer** une photo d'un album créé par l'app ;
**la photo reste dans votre bibliothèque Google Photos**.

## Architecture

- **Backend** : FastAPI (Python 3.11+), worker asyncio + APScheduler, SQLite (SQLAlchemy).
- **Frontend** : React + Vite, servi en statique par le backend.
- **Intégrations** : API REST Immich (via `httpx`, header `x-api-key`) ; Google Photos Library API
  (`google-auth` + upload direct des octets).
- **Secrets** chiffrés au repos (AES-256-GCM, clé dérivée de `APP_SECRET`).

Voir `app/core/sync.py` pour les flux de synchronisation et `app/models.py` pour le schéma.

## Prérequis : projet Google Cloud

1. Créez un projet sur [Google Cloud Console](https://console.cloud.google.com/).
2. Activez **Photos Library API** (APIs & Services → Library).
3. **OAuth consent screen** : type *External*, statut *Testing*. Ajoutez votre adresse Google
   dans *Test users*. Ajoutez les scopes :
   - `.../auth/photoslibrary.appendonly`
   - `.../auth/photoslibrary.readonly.appcreateddata`
4. **Credentials → Create credentials → OAuth client ID → Web application**. Ajoutez l'URI de
   redirection autorisée : `${PUBLIC_BASE_URL}/api/google/callback`
   (ex. `http://localhost:8000/api/google/callback`).
5. Notez le **Client ID** et le **Client secret**.

> **Caveat important — expiration à 7 jours.** Tant que l'écran de consentement est en mode
> *Testing*, Google fait **expirer les refresh tokens au bout de 7 jours**. L'app affiche alors une
> bannière « reconnexion nécessaire » ; il suffit de recliquer sur *Connecter Google Photos*. Pour
> un token permanent il faut publier l'app en *Production* (politique de confidentialité + une
> évaluation de sécurité CASA pour les scopes *restricted*).

## Démarrage (Docker)

```bash
cp .env.example .env          # renseignez APP_SECRET, GOOGLE_CLIENT_ID/SECRET, PUBLIC_BASE_URL
cp docker/docker-compose.example.yml docker-compose.yml   # ajustez les variables
docker compose up -d --build
```

Ouvrez `http://localhost:8000` :

1. **Connexions** : saisissez l'URL de votre serveur Immich + une **clé API Immich**
   (Immich → Account Settings → API Keys), testez. Puis **Connecter Google Photos**.
2. **Réglages** : activez *Synchronisation automatique Immich → Google Photos* et les options
   voulues (vidéos, archivées, propagation des suppressions).
3. **Albums Immich** : activez la synchro des albums souhaités (un album Google est créé et peuplé).

## Développement local

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"

# Frontend (build servi par le backend)
cd web && npm install && npm run build && cd ..

# Variables d'env
export APP_SECRET=dev-secret
export GOOGLE_CLIENT_ID=... GOOGLE_CLIENT_SECRET=... PUBLIC_BASE_URL=http://localhost:8000

uvicorn app.main:app --reload
```

Pour le frontend en hot-reload : `cd web && npm run dev` (proxy `/api` → `:8000`).

### Tests & lint

```bash
pytest          # logique de sync : dedup, tombstones, quota, albums, suppression
ruff check .
```

## Fonctionnement interne (résumé)

- Un **scheduler** enfile périodiquement un job `poll_immich` (détection incrémentale par
  `updatedAt`) et, toutes les heures, `poll_albums`.
- Un **worker** unique draine la file : téléchargement de l'original depuis Immich → upload des
  octets vers Google → `mediaItems:batchCreate` (regroupé par 50) → ajout aux albums activés.
- Un **token-bucket** limite les appels Google (défaut 9000/jour, marge sous 10 000) ; en cas
  d'épuisement les jobs sont reportés au lendemain (minuit *Pacific*), ce qui **étale un gros
  import initial sur plusieurs jours** automatiquement.
- La table `asset_mapping` (`immich_asset_id` → `google_media_item_id`, `checksum`, `tombstoned`)
  garantit l'idempotence et l'historique.

## Limites connues

- Sens unique uniquement (voir le tableau plus haut).
- Les **Live Photos** sont envoyées comme deux éléments séparés (le ré-appariement par Google n'est
  pas garanti).
- La liste des albums Google ne montre que les albums **créés par l'app**.
- Perdre/modifier `APP_SECRET` rend les tokens stockés illisibles (il faudra reconnecter).
