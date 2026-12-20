# Vite SPA route manifest

Tracks SPA route coverage in `src/router.tsx` (page components under `src/pages/**`).  
**Last updated:** Vite SPA on `main` (Next removed).

## Legend

| Status | Meaning |
|--------|---------|
| ✅ | Wired in `router.tsx` |
| 🔶 | Partial (e.g. team `*` placeholder for rare nested URLs) |
| ❌ | Not in Vite router |

## Auth & marketing

| Path | Vite | Notes |
|-----------|------|-------|
| `/` | ✅ | Marketing home in `Layout` |
| `/auth/signin` | ✅ | |
| `/auth/complete` | ✅ | |
| `/auth/accept-invitation` | ✅ | |
| `/auth/verify-email` | ✅ | |
| `/verify-email` | ✅ | Legacy alias |
| `/dashboard` | ✅ | Team redirect |
| `/feedback` | ✅ | |
| `/admin/feedback` | ✅ | Sysadmin |
| `/system` | ✅ | About / system info |

## Teams (`/teams/:teamId/…`)

| Segment | Status |
|---------|--------|
| `dashboard` | ✅ |
| `docs`, `docs/:id` | ✅ |
| `upload`, `models` | ✅ |
| `cases`, `cases/:caseId`, `…/update` | ✅ |
| `tags`, `tags/:tagId` | ✅ |
| `schemas`, `schemas/:schemaRevId`, `schemas/by-id/:schemaId` | ✅ |
| `prompts`, `prompts/:promptRevId`, `prompts/by-id/:promptId` | ✅ |
| `forms`, `forms/:formId`, `forms/by-id/:formId` | ✅ |
| `knowledge-bases` | ✅ |
| `flows`, `flows/:flowId` | ✅ |
| Other nested URLs | 🔶 | `TeamPlaceholderPage` |

## Settings (`/settings/…`)

All listed `src/pages/settings/**` routes are ✅ (including `account/development/**`).

| `/oauth/flow-callback` | ✅ | Flow credential OAuth popup (`BroadcastChannel`) |

## Maintenance

When adding a page, create it under `src/pages/`, register the path in `router.tsx` (or lazy team/settings modules), and update this file.
