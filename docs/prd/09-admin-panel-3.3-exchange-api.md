# Admin Panel — §3.3 Exchange API Management

Dedicated Binance API settings page (`/api/admin/exchange-api/`).

## Fields

- API Name
- API Key (hint only after save: `****last4`)
- API Secret (never re-displayed; UI shows `••••••••`)
- Connection Status
- Last Successful Connection
- Permission Status
- IP Restriction Status
- Last API Error

## Actions

- Connect API — encrypt + store + verify
- Verify Connection — signed account ping + apiRestrictions
- Test Account Access — spot account check (no balance amounts returned)
- Disconnect API — wipe stored credentials
- Rotate Credentials — replace encrypted key/secret

## Security

- Secrets encrypted at rest (Fernet)
- Full secret never returned in API responses or UI state
- Withdrawal permission forbidden / rejected if enabled on key
- Minimum permissions: reading + spot trading
- Live execution remains gated until legal authorization is verified
- Public market data works without private credentials
