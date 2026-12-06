# PRD §21 — Admin Permissions

Role-based access for the Spot TA Bot admin panel.

## Roles

| Role | Capabilities |
|---|---|
| **Super Admin** | Complete system control; strategy config; risk config; API management; security settings; emergency controls |
| **Trading Manager** | Strategy management; signal monitoring; paper trading control; trade analytics |
| **Viewer** | Read-only dashboard; signal history; performance reports |

Legacy aliases: `admin` → Super Admin, `operator` → Trading Manager.

Header: `X-Admin-Role: super_admin | trading_manager | viewer`

## High-risk settings

High-risk mutations require:

1. **Super Admin** authorization
2. Additional confirmation header: `X-Confirm-High-Risk: CONFIRM`

| Action | Permission |
|---|---|
| Emergency kill switch | `bot.emergency` |
| Risk configuration | `risk.write` |
| Security settings mutation | `security.write` |
| Exchange API credentials | `api.credentials.write` |
| Live trading gate change | `live.unlock` |
| Destructive system control | `system.destructive` |

## Surfaces

- Admin: `/api/admin/admin-permissions/` (+ catalog, roles, high-risk, me, probe)
- Engine: `admin_permissions_engine`
- Workflow stage: `admin_permissions` (before `admin_dashboard`)
